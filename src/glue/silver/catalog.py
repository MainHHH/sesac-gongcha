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


def _descriptor_for_location(table, location):
    allowed = {"Columns", "Location", "InputFormat", "OutputFormat", "Compressed",
               "NumberOfBuckets", "SerdeInfo", "BucketColumns", "SortColumns",
               "Parameters", "SkewedInfo", "StoredAsSubDirectories", "SchemaReference"}
    descriptor = {key: value for key, value in table["StorageDescriptor"].items()
                  if key in allowed}
    descriptor["Location"] = location
    return descriptor


def _upsert_partition(glue, table, value, location, run_id):
    name = table["Name"]
    descriptor = _descriptor_for_location(table, location)
    partition_input = {"Values": [value], "StorageDescriptor": descriptor,
                       "Parameters": {"silver.run_id": run_id}}
    try:
        existing = glue.get_partition(DatabaseName=DATABASE, TableName=name, PartitionValues=[value])["Partition"]
    except glue.exceptions.EntityNotFoundException:
        glue.create_partition(DatabaseName=DATABASE, TableName=name,
                              PartitionInput=partition_input)
    else:
        params = dict(existing.get("Parameters", {}))
        params["silver.run_id"] = run_id
        partition_input["Parameters"] = params
        glue.update_partition(DatabaseName=DATABASE, TableName=name,
                              PartitionValueList=[value], PartitionInput=partition_input)
    confirmed = glue.get_partition(DatabaseName=DATABASE, TableName=name, PartitionValues=[value])["Partition"]
    if confirmed["StorageDescriptor"].get("Location") != location:
        raise RuntimeError(f"{name} partition {value} location was not synchronized")


def sync_source(s3, bucket, source, execution_id, glue=None):
    """Refresh or verify Catalog only after this execution's pointer is published."""
    prefix = f"cleaned/_candidates/{source}/{execution_id}/"
    candidates = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for item in page.get("Contents", []):
            if item["Key"].endswith(".json"):
                candidates.append(json.loads(s3.get_object(
                    Bucket=bucket, Key=item["Key"])["Body"].read()))
    if not candidates:
        raise ValueError(f"No Silver candidates found for catalog stage: {source}/{execution_id}")
    skipped = [c for c in candidates if c.get("_skip")]
    candidates = [c for c in candidates if not c.get("_skip")]
    if not candidates:
        return {"source": source, "skipped": len(skipped), "reason": "no source observations"}
    glue = glue or boto3.client("glue", region_name="ap-northeast-2")
    if source == "work":
        for candidate in candidates:
            current = json.loads(s3.get_object(Bucket=bucket, Key=candidate["_pointer"])["Body"].read())
            if current.get("run_id") != candidate.get("run_id"):
                raise ValueError("Work pointer changed before Catalog synchronization")
        snapshot = sync_work(s3, bucket, glue=glue)
        return {"source": source, "snapshot": snapshot}
    table_name = {"aws": "aws", "bus_monthly": "bus_monthly",
                  "metro_monthly": "metro_monthly", "stock_hourly": "stock_hourly",
                  "rent": "rent"}.get(source)
    if table_name is None:
        raise ValueError(f"Catalog synchronization is not configured for {source}")
    table = glue.get_table(DatabaseName=DATABASE, Name=table_name)["Table"]
    results = []
    for candidate in candidates:
        if candidate.get("source") != source:
            raise ValueError("Silver candidate source mismatch")
        pointer = candidate.get("_pointer")
        current = json.loads(s3.get_object(Bucket=bucket, Key=pointer)["Body"].read())
        if current.get("run_id") != candidate.get("run_id"):
            raise ValueError(f"Published pointer changed before Catalog sync: {pointer}")
        value = candidate.get("_partition_value")
        if source == "rent":
            location = table.get("StorageDescriptor", {}).get("Location", "")
            params = table.get("Parameters", {})
            expected_template = "s3://" + bucket + "/cleaned/rent/dt=${dt}/"
            if (location != f"s3://{bucket}/cleaned/rent/"
                    or params.get("projection.enabled") != "true"
                    or params.get("storage.location.template") != expected_template
                    or not any(p.get("Name") == "dt" for p in table.get("PartitionKeys", []))):
                raise ValueError("Rent Catalog no longer matches the established direct-path contract")
            results.append({"source": source, "partition": value, "verified": True})
        elif source in ("stock_hourly", "aws"):
            key = (f"cleaned/{source}/_current/dt={value}.json" if source == "stock_hourly"
                   else f"cleaned/aws/_current/ym={value}.json")
            active = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
            if active.get("run_id") != candidate.get("run_id"):
                raise ValueError(f"Published pointer changed before Catalog sync: {key}")
            partition_name = "dt" if source == "stock_hourly" else "ym"
            location = active["data_uri"].rstrip("/") + f"/{partition_name}={value}/"
            _upsert_partition(glue, table, value, location, active["run_id"])
            results.append({"source": source, "partition": value, "location": location})
        elif source in ("bus_monthly", "metro_monthly"):
            if pointer != f"cleaned/{source}/_current.json":
                raise ValueError(f"Unexpected {source} pointer: {pointer}")
            location = current.get("data_uri", "")
            if not location.startswith(f"s3://{bucket}/cleaned/{source}/_versions/"):
                raise ValueError(f"Invalid {source} published location")
            descriptor = _descriptor_for_location(table, location)
            params = dict(table.get("Parameters", {}))
            params["silver.run_id"] = current["run_id"]
            if params.get("projection.enabled") == "true":
                params["storage.location.template"] = location.rstrip("/") + "/ym=${ym}/"
            allowed = {"Name", "Description", "Owner", "LastAccessTime", "LastAnalyzedTime",
                       "Retention", "StorageDescriptor", "PartitionKeys", "ViewOriginalText",
                       "ViewExpandedText", "TableType", "Parameters", "TargetTable"}
            table_input = {key: value for key, value in table.items() if key in allowed}
            table_input.update({"Name": table_name, "TableType": "EXTERNAL_TABLE",
                                "Parameters": params, "StorageDescriptor": descriptor})
            glue.update_table(DatabaseName=DATABASE, TableInput=table_input)
            confirmed = glue.get_table(DatabaseName=DATABASE, Name=table_name)["Table"]
            if (confirmed["StorageDescriptor"].get("Location") != location
                    or confirmed.get("Parameters", {}).get("silver.run_id") != current["run_id"]):
                raise RuntimeError(f"{source} Catalog synchronization was not verified")
            results.append({"source": source, "location": location})
    return {"source": source, "updated": results}
