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


def build_query(start, end, output_uri, dataset_end=None):
    if start > end:
        raise ValueError("from-date must be <= to-date")
    if not re.fullmatch(r"s3://[A-Za-z0-9.\-_]+/[A-Za-z0-9/_=\-.]+/", output_uri):
        raise ValueError("output-uri must be an S3 directory ending in /")
    template = Path(__file__).with_name("export.sql").read_text(encoding="utf-8")
    dataset_end = dataset_end or end
    for key, value in {"from_date": start.isoformat(), "to_date": end.isoformat(),
                       "dataset_end": dataset_end.isoformat(),
                       "next_date": (end + timedelta(days=1)).isoformat(),
                       "rent_lookback": (start - timedelta(days=1)).isoformat(),
                       "return_lookback": (start - timedelta(days=7)).isoformat(),
                       "output_uri": output_uri}.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def monthly_chunks(start, end, base_uri):
    cursor = start
    while cursor <= end:
        next_month = (cursor.replace(day=1) + timedelta(days=32)).replace(day=1)
        chunk_end = min(end, next_month - timedelta(days=1))
        yield cursor, chunk_end, f"{base_uri.rstrip('/')}/month={cursor:%Y-%m}/"
        cursor = chunk_end + timedelta(days=1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-date", type=date_arg, required=True)
    parser.add_argument("--to-date", type=date_arg, required=True)
    parser.add_argument("--output-uri", required=True)
    parser.add_argument("--workgroup", default="gongcha-dev")
    parser.add_argument("--region", default="ap-northeast-2")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    chunks = list(monthly_chunks(args.from_date, args.to_date, args.output_uri))
    if args.dry_run:
        for start, end, uri in chunks:
            print(f"{start}..{end} -> {uri}")
        print(f"{len(chunks)} monthly Athena UNLOAD queries")
        return
    import boto3
    athena = boto3.client("athena", region_name=args.region)
    for index, (start, end, uri) in enumerate(chunks, 1):
        query = build_query(start, end, uri, args.to_date)
        qid = athena.start_query_execution(QueryString=query, WorkGroup=args.workgroup)["QueryExecutionId"]
        print(f"EXPORT_START {index}/{len(chunks)} {start}..{end} qid={qid}", flush=True)
        while True:
            execution = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
            status = execution["Status"]
            if status["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break
            time.sleep(3)
        if status["State"] != "SUCCEEDED":
            raise RuntimeError(f"Athena {status['State']} {start}..{end}: {status.get('StateChangeReason', '')}")
        scanned = execution.get("Statistics", {}).get("DataScannedInBytes", 0)
        print(f"EXPORT_DONE {index}/{len(chunks)} uri={uri} scanned_gb={scanned / 1e9:.3f}", flush=True)
    print(f"Exported {len(chunks)} months to {args.output_uri}")


if __name__ == "__main__":
    main()
