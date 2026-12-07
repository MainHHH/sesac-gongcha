"""Upload/register the new generic Silver Glue job. Read-only plan unless --apply.

Run from the repository: python src/glue/silver/deploy.py [--apply]
Does not modify IAM policies, the working rent job, or MWAA schedules.
"""
import argparse
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import boto3
from botocore.exceptions import ClientError


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[3]
    account=boto3.client("sts").get_caller_identity()["Account"]
    if account!="786221173318":raise SystemExit("Unexpected AWS account; deployment stopped")
    ops=f"gongcha-dev-ops-{account}";analytics=f"gongcha-dev-analytics-{account}"
    job="gongcha-dev-silver-batch"
    script=f"s3://{ops}/glue-scripts/silver/batch.py"
    archive=io.BytesIO()
    with ZipFile(archive,"w",ZIP_DEFLATED) as zipped:
        for name in ("transforms.py","kbo_parser.py","rent_transform.py","catalog.py"):
            zipped.write(root/"src/glue/silver"/name,arcname=name)
    uploads={"glue-scripts/silver/batch.py":(root/"src/glue/silver/batch.py").read_bytes(),
             "glue-scripts/silver/silver_lib.zip":archive.getvalue(),
             "glue-scripts/silver/config/metro_station_map.json":(root/"config/silver/metro_station_map.json").read_bytes()}
    config={"Role":f"arn:aws:iam::{account}:role/gongcha-dev-glue-silver-role",
        "Command":{"Name":"glueetl","ScriptLocation":script,"PythonVersion":"3"},
        "GlueVersion":"5.0","WorkerType":"G.1X","NumberOfWorkers":2,"Timeout":120,"MaxRetries":0,
        "ExecutionProperty":{"MaxConcurrentRuns":2},
        "DefaultArguments":{"--source":"stock_hourly","--mode":"validate","--partition":"auto",
            "--job-bookmark-option":"job-bookmark-disable",
            "--TempDir":f"s3://{analytics}/cleaned/_tmp/silver/",
            "--extra-py-files":f"s3://{ops}/glue-scripts/silver/silver_lib.zip",
            "--additional-python-modules":"shapely==2.0.7,pyproj==3.7.1"}}
    print(json.dumps({"job":job,"upload_keys":list(uploads),"job_config":config,
                      "apply":args.apply},ensure_ascii=False,indent=2))
    if not args.apply:return
    s3=boto3.client("s3",region_name="ap-northeast-2")
    for key,body in uploads.items():s3.put_object(Bucket=ops,Key=key,Body=body)
    glue=boto3.client("glue",region_name="ap-northeast-2")
    try:glue.get_job(JobName=job)
    except ClientError as error:
        if error.response["Error"]["Code"]!="EntityNotFoundException":raise
        glue.create_job(Name=job,**config)
    else:glue.update_job(JobName=job,JobUpdate=config)
    print(f"Registered {job}. Default mode is validate; no Silver data has been published.")


if __name__=="__main__":main()
