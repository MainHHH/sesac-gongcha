"""Backfill KMA AWS minute observations available before each hourly decision."""
import argparse
import io
import json
import os
import time
from datetime import date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import pandas as pd

KST_STATIONS = {108, 110, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409, 410, 411,
                412, 413, 414, 415, 416, 417, 418, 419, 421, 423, 424, 425, 509, 510, 889}
KMA_URL = "https://apihub.kma.go.kr/api/typ01/cgi-bin/url/nph-aws2_min"


def number(value):
    try:
        result = float(value)
        return result if result > -90 else None
    except (TypeError, ValueError):
        return None


def parse_minute(body, sample):
    columns, rows = None, []
    for line in body.splitlines():
        if line.startswith("#"):
            if columns is None and "STN" in line:
                columns = [name.upper().replace("-", "_") for name in line.lstrip("#").split()]
            continue
        if not line.strip():
            continue
        if columns is None:
            raise ValueError("KMA response has no STN header")
        values = [value.strip() for value in line.split(",")]
        row = dict(zip(columns, values))
        if row.get("YYMMDDHHMI") != sample.strftime("%Y%m%d%H%M"):
            continue
        try:
            station = int(row.get("STN", ""))
        except ValueError:
            continue
        if station not in KST_STATIONS:
            continue
        rows.append({"stn_id": station, "sample_ts": sample, "ta": number(row.get("TA")),
                     "rn_day": number(row.get("RN_DAY")), "re": number(row.get("RE"))})
    if not rows:
        raise ValueError(f"KMA returned no Seoul stations for {sample}; header={columns}")
    if len({row["stn_id"] for row in rows}) != len(rows):
        raise ValueError(f"Duplicate station for {sample}")
    return rows


def fetch_hour(key, anchor, attempts=3):
    # Five minutes before the decision hour avoids using an observation published afterward.
    sample = anchor - timedelta(minutes=5)
    query = urlencode({"tm1": sample.strftime("%Y%m%d%H%M"),
                       "tm2": sample.strftime("%Y%m%d%H%M"),
                       "stn": 0, "disp": 1, "help": 0, "authKey": key})
    for attempt in range(attempts):
        try:
            with urlopen(KMA_URL + "?" + query, timeout=35) as response:
                body = response.read().decode("euc-kr", errors="replace")
            return parse_minute(body, sample)
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            if attempt + 1 == attempts:
                raise RuntimeError(f"KMA fetch failed at {anchor}: {type(error).__name__}: {error}") from None
            time.sleep(2 ** attempt)


def export_range(start, end, output_uri, secret_id, pause_seconds=0.2, region="ap-northeast-2"):
    import boto3
    from botocore.exceptions import ClientError
    secret = json.loads(boto3.client("secretsmanager", region_name=region).get_secret_value(
        SecretId=secret_id)["SecretString"])
    key = secret["kma_apihub"]
    bucket, prefix = output_uri.removeprefix("s3://").split("/", 1)
    s3 = boto3.client("s3", region_name=region)
    day = start
    while day <= end:
        object_key = f"{prefix.rstrip(chr(47))}/dt={day.isoformat()}/data.parquet"
        try:
            s3.head_object(Bucket=bucket, Key=object_key)
            print(f"WEATHER_SKIP day={day}", flush=True)
            day += timedelta(days=1)
            continue
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                raise
        rows = []
        for hour in range(24):
            anchor = datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)
            observed = fetch_hour(key, anchor)
            for row in observed:
                row["obs_ts"] = anchor
                # RN_DAY from 23:55 belongs to the previous date at midnight.
                row["rn_today_so_far"] = 0.0 if hour == 0 else row["rn_day"]
            rows.extend(observed)
            time.sleep(pause_seconds)
        data = pd.DataFrame(rows)
        if data.duplicated(["stn_id", "obs_ts"]).any():
            raise ValueError(f"Duplicate station/hour on {day}")
        buffer = io.BytesIO()
        data.to_parquet(buffer, index=False)
        s3.put_object(Bucket=bucket, Key=object_key, Body=buffer.getvalue())
        print(f"WEATHER_DONE day={day} hours=24 stations={data.stn_id.nunique()} rows={len(data)}", flush=True)
        day += timedelta(days=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-date", type=date.fromisoformat, required=True)
    parser.add_argument("--to-date", type=date.fromisoformat, required=True)
    parser.add_argument("--output-uri", required=True)
    parser.add_argument("--secret-id", default="gongcha/dev/source-api-keys")
    parser.add_argument("--pause-seconds", type=float, default=0.2)
    parser.add_argument("--region", default="ap-northeast-2")
    args = parser.parse_args()
    if not args.output_uri.startswith("s3://") or args.from_date > args.to_date:
        parser.error("invalid date range or output URI")
    export_range(args.from_date, args.to_date, args.output_uri, args.secret_id,
                 args.pause_seconds, args.region)
