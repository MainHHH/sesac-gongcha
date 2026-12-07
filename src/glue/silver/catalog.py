"""Keep the work Athena table on the latest published Silver snapshot."""
import json
from urllib.parse import urlparse

import boto3

DATABASE = "gongcha_dev_analytics_cleaned"
TABLE = "work"
POINTER = "cleaned/work/_current.json"


def sync_work(s3, bucket, glue=None):
    """Read the committed pointer; leave the old table intact on invalid input."""
    body = s3.get_object(Bucket=bucket, Key=POINTER)["Body"].read()
    manifest = json.loads(body)
    uri = manifest.get("data_uri", "")
    parsed = urlparse(uri)
    if (manifest.get("source") != TABLE or manifest.get("format") != "parquet"
            or manifest.get("partition_columns") != ["snapshot"]
            or parsed.scheme != "s3" or parsed.netloc != bucket
            or not parsed.path.lstrip("/").startswith("cleaned/work/_versions/")
            or not uri.endswith("/data/") or manifest.get("rows", 0) <= 0):
        raise ValueError("Invalid current work Silver publication")

    prefix = parsed.path.lstrip("/")
    objects = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/", MaxKeys=2)
    values = {o["Prefix"][len(prefix):].removeprefix("snapshot=").rstrip("/")
              for o in objects.get("CommonPrefixes", []) if o["Prefix"].startswith(prefix + "snapshot=")}
    if len(values) != 1:
        raise ValueError("Work publication must contain exactly one snapshot")
    snapshot = next(iter(values))
    files = s3.list_objects_v2(Bucket=bucket, Prefix=prefix + f"snapshot={snapshot}/", MaxKeys=10)
    if not any(o["Key"].endswith(".parquet") for o in files.get("Contents", [])):
        raise ValueError("Work snapshot has no Parquet data")

    fields = manifest.get("schema", {}).get("fields", [])
    if not any(f["name"] == "snapshot" and f["type"] == "string" for f in fields):
        raise ValueError("Work snapshot field missing")
    types = {"long": "bigint", "integer": "int", "short": "smallint", "byte": "tinyint"}
    columns = [{"Name": f["name"], "Type": types.get(f["type"], f["type"])}
               for f in fields if f["name"] != "snapshot"]
    if not columns:
        raise ValueError("Work publication has no data columns")
    glue = glue or boto3.client("glue", region_name="ap-northeast-2")
    current = glue.get_table(DatabaseName=DATABASE, Name=TABLE)["Table"]
    location = current["StorageDescriptor"].get("Location", "")
    if not location.startswith(f"s3://{bucket}/cleaned/work/_versions/"):
        raise ValueError("Existing work table points outside versioned Silver data")
    old_snapshot = current.get("Parameters", {}).get("projection.snapshot.values", "")
    if old_snapshot > snapshot:
        raise ValueError("Refusing to move the work table to an older snapshot")

    # A later publication may have won while this one was preparing the update.
    latest = json.loads(s3.get_object(Bucket=bucket, Key=POINTER)["Body"].read())
    if latest.get("run_id") != manifest.get("run_id"):
        raise ValueError("Work publication changed during catalog synchronization")
    descriptor = {key: value for key, value in current["StorageDescriptor"].items()
                  if key in {"Columns", "Location", "InputFormat", "OutputFormat", "Compressed",
                             "NumberOfBuckets", "SerdeInfo", "BucketColumns", "SortColumns",
                             "Parameters", "SkewedInfo", "StoredAsSubDirectories"}}
    descriptor["Location"] = uri
    descriptor["Columns"] = columns
    params = current.get("Parameters", {}).copy()
    params.update({"projection.enabled": "true", "projection.snapshot.type": "enum",
                   "projection.snapshot.values": snapshot,
                   "storage.location.template": uri + "snapshot=${snapshot}/",
                   "silver.run_id": manifest["run_id"]})
    glue.update_table(DatabaseName=DATABASE, TableInput={
        "Name": TABLE, "TableType": "EXTERNAL_TABLE", "Parameters": params,
        "PartitionKeys": [{"Name": "snapshot", "Type": "string"}],
        "StorageDescriptor": descriptor,
    })
    confirmed = glue.get_table(DatabaseName=DATABASE, Name=TABLE)["Table"]
    if (confirmed["StorageDescriptor"]["Location"] != uri
            or confirmed["Parameters"]["projection.snapshot.values"] != snapshot):
        raise RuntimeError("Work catalog synchronization was not verified")
    return snapshot
