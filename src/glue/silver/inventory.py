"""Read-only S3 inventory for all seven preprocessing specs and their references."""
import argparse
import gzip
import json
from datetime import date
import boto3


def inventory(s3,bucket):
    names=["rent","stock_hourly","work","kma_aws_daily","bus_monthly","metro_monthly","kbo",
           "station","bus_stop_locations","metro_station_master","kma_station_info","dong_boundaries"]
    report=[]
    for name in names:
        prefix=f"raw/batch/{name}/"
        keys=[]
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket,Prefix=prefix):
            keys.extend(x["Key"] for x in page.get("Contents",[]) if x["Key"].endswith(("data.jsonl.gz","data.geojson")))
        keys.sort()
        item=dict(source=name,objects=len(keys),first=keys[0] if keys else None,last=keys[-1] if keys else None,samples=[])
        # JSON field names only; avoids exposing raw records in the shared report.
        if name in ("rent","stock_hourly","station","kma_station_info","kma_aws_daily") and keys:
            eligible=[k for k in keys if "/dt=" not in k or k.split("/dt=")[1][:10]>="2023-07-01"]
            chosen=sorted(set((eligible or keys)[:1]+keys[-1:]))
            for key in chosen:
                body=s3.get_object(Bucket=bucket,Key=key)["Body"]
                try:
                    with gzip.GzipFile(fileobj=body) as stream:
                        line=stream.readline(2_000_000)
                    fields=sorted(json.loads(line).keys()) if line else []
                finally:body.close()
                item["samples"].append(dict(key=key,fields=fields))
        report.append(item)
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--raw-bucket",default="gongcha-dev-raw-786221173318")
    parser.add_argument("--output")
    args=parser.parse_args()
    result=inventory(boto3.client("s3",region_name="ap-northeast-2"),args.raw_bucket)
    output=json.dumps(result,ensure_ascii=False,indent=2)
    if args.output:
        from pathlib import Path
        Path(args.output).write_text(output+"\n",encoding="utf-8")
    print(output)


if __name__=="__main__":main()
