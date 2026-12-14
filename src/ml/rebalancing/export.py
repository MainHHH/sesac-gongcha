"""Export a bounded Silver training set with Athena UNLOAD."""
import argparse
from datetime import date, timedelta
from pathlib import Path
import re
import time


def date_arg(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Dates must be YYYY-MM-DD")
    return parsed


def build_query(start, end, output_uri):
    if start > end:
        raise ValueError("from-date must be <= to-date")
    if not re.fullmatch(r"s3://[A-Za-z0-9.\-_]+/[A-Za-z0-9/_\-.]+/", output_uri):
        raise ValueError("output-uri must be an S3 directory ending in /")
    template = Path(__file__).with_name("export.sql").read_text(encoding="utf-8")
    for key, value in {"from_date": start.isoformat(), "to_date": end.isoformat(),
                       "return_lookback": (start - timedelta(days=7)).isoformat(),
                       "output_uri": output_uri}.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-date", type=date_arg, required=True)
    parser.add_argument("--to-date", type=date_arg, required=True)
    parser.add_argument("--output-uri", required=True)
    parser.add_argument("--workgroup", default="gongcha-dev")
    parser.add_argument("--region", default="ap-northeast-2")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    query = build_query(args.from_date, args.to_date, args.output_uri)
    if args.dry_run:
        print(query)
        return
    import boto3
    athena = boto3.client("athena", region_name=args.region)
    qid = athena.start_query_execution(QueryString=query, WorkGroup=args.workgroup)["QueryExecutionId"]
    print(f"Athena query: {qid}", flush=True)
    while True:
        status = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if status["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(3)
    if status["State"] != "SUCCEEDED":
        raise RuntimeError(f"Athena {status['State']}: {status.get('StateChangeReason', '')}")
    print(f"Exported to {args.output_uri}")


if __name__ == "__main__":
    main()
