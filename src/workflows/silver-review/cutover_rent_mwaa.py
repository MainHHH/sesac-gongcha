"""Replace the legacy rent publisher with the shared Glue job in live MWAA.

Reads the active S3 YAML version; dry-run prints the diff. --apply publishes
the replacement workflow version. The old Glue job must be deleted only after
the first new scheduled publication succeeds.
"""
import argparse
import difflib
import re

import boto3

WORKFLOW_ARN=("arn:aws:airflow-serverless:ap-northeast-2:786221173318:"
              "workflow/gongcha-dev-batch-daily-yLlvdyBiZo")
CUTOVER_KEY = "workflows/gongcha-dev-batch-daily-rent-cutover.yaml"
TASK = r"(?ms)^    {name}:\n.*?(?=^    [a-z][a-z0-9_]*:\n|^  catchup:|\Z)"


def patch_daily(source):
    old=list(re.finditer(TASK.format(name="silver_rent"),source))
    shadow=list(re.finditer(TASK.format(name="silver_rent_common_validate"),source))
    if len(old)!=1 or len(shadow)!=1:
        raise ValueError("Expected one legacy rent publisher and one shared validation task")
    block=old[0].group()
    if not re.search(r"(?m)^      job_name: gongcha-dev-silver-rent-test$",block):
        raise ValueError("Legacy rent task changed; inspect active YAML")
    if not re.search(r"(?m)^      job_name: gongcha-dev-silver-batch$",shadow[0].group()):
        raise ValueError("Shared rent validation job changed; inspect active YAML")
    block=block.replace("job_name: gongcha-dev-silver-rent-test",
                        "job_name: gongcha-dev-silver-batch",1)
    arguments=("      script_args:\n"
               "        --source: rent\n"
               "        --mode: publish\n"
               "        --partition: auto\n"
               "        --station_snapshot: auto\n")
    block,count=re.subn(r"(?m)^      script_args:\n(?:^        --[^\n]*\n)+",arguments,block)
    if count!=1:raise ValueError("Expected one legacy rent script_args block")
    # Remove the shadow first so original match offsets stay correct.
    source=source[:shadow[0].start()]+source[shadow[0].end():]
    replaced,count=re.subn(TASK.format(name="silver_rent"),lambda _:block,source)
    if count!=1:raise ValueError("Could not replace legacy publisher")
    return replaced


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    mwaa=boto3.client("mwaa-serverless",region_name="ap-northeast-2")
    s3=boto3.client("s3",region_name="ap-northeast-2")
    current=mwaa.get_workflow(WorkflowArn=WORKFLOW_ARN)
    if current.get("WorkflowStatus")!="READY":raise ValueError("Workflow is not READY")
    location=current["DefinitionS3Location"]
    source=s3.get_object(Bucket=location["Bucket"],Key=location["ObjectKey"],
                         VersionId=location["VersionId"])["Body"].read().decode()
    revised=patch_daily(source)
    print("".join(difflib.unified_diff(source.splitlines(True),revised.splitlines(True),
                                      fromfile="live daily YAML",tofile="single shared rent publisher")))
    if not args.apply:
        print("Preview only; pass --apply to switch the daily schedule")
        return
    latest=mwaa.get_workflow(WorkflowArn=WORKFLOW_ARN)
    if latest["WorkflowVersion"]!=current["WorkflowVersion"]:
        raise ValueError("Workflow version changed; generate a fresh diff")
    uploaded=s3.put_object(Bucket=location["Bucket"],Key=CUTOVER_KEY,
                           Body=revised.encode(),ContentType="text/yaml")
    definition={"Bucket":location["Bucket"],"ObjectKey":CUTOVER_KEY}
    if uploaded.get("VersionId"):definition["VersionId"]=uploaded["VersionId"]
    request={"WorkflowArn":WORKFLOW_ARN,"DefinitionS3Location":definition,
             "RoleArn":current["RoleArn"]}
    for field in ("Code","Description","LoggingConfiguration","EngineVersion",
                  "NetworkConfiguration","Environment","TriggerMode"):
        if field in current:request[field]=current[field]
    updated=mwaa.update_workflow(**request)
    print("Updated workflow:",updated.get("WorkflowVersion",updated))
    print("Only silver_rent remains; it runs gongcha-dev-silver-batch in publish mode")


if __name__=="__main__":main()
