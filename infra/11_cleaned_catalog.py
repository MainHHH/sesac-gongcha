"""Register the currently published bus/metro Silver Parquet versions in Glue Catalog.

Run once without --apply to inspect the exact locations and schemas. Requires an
AWS CLI login with S3 read and Glue database/table write permissions.
"""
import argparse
import json
import subprocess
from urllib.parse import urlparse

REGION = "ap-northeast-2"
BUCKET = "gongcha-dev-analytics-786221173318"
DATABASE = "gongcha_dev_analytics_cleaned"
SOURCES = ("metro_monthly", "bus_monthly")


def aws(*args):
    cmd = ["aws", *args, "--region", REGION, "--output", "json"]
    process = subprocess.run(cmd, text=True, capture_output=True)
    if process.returncode:
        raise RuntimeError(f"AWS command failed: {' '.join(cmd[:3])}: {process.stderr.strip()}")
    return json.loads(process.stdout) if process.stdout.strip() else {}


def spark_type(value):
    if isinstance(value, dict):
        kind = value.get("type")
        if kind == "decimal":
            return f"decimal({value['precision']},{value['scale']})"
        if kind == "array":
            return f"array<{spark_type(value['elementType'])}>"
        if kind == "map":
            return f"map<{spark_type(value['keyType'])},{spark_type(value['valueType'])}>"
        if kind == "struct":
            return "struct<" + ",".join(f"{x['name']}:{spark_type(x['type'])}" for x in value["fields"]) + ">"
        raise ValueError(f"Unsupported Spark type: {value}")
    return {"integer": "int", "long": "bigint", "short": "smallint", "byte": "tinyint",
            "float": "float", "double": "double", "boolean": "boolean", "string": "string",
            "date": "date", "timestamp": "timestamp", "binary": "binary"}.get(value, value)


def published(source):
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = f"{tmp}/manifest.json"
        aws("s3api", "get-object", "--bucket", BUCKET,
            "--key", f"cleaned/{source}/_current.json", path)
        with open(path, encoding="utf-8") as stream:
            manifest = json.load(stream)
    uri = manifest.get("data_uri", "")
    parsed = urlparse(uri)
    expected = f"cleaned/{source}/_versions/"
    if (manifest.get("source") != source or manifest.get("format") != "parquet"
            or manifest.get("partition_columns") != ["ym"]
            or parsed.scheme != "s3" or parsed.netloc != BUCKET
            or not parsed.path.lstrip("/").startswith(expected)
            or not uri.endswith("/data/") or manifest.get("rows", 0) <= 0):
        raise ValueError(f"Invalid published Silver manifest for {source}")
    prefix = parsed.path.lstrip("/")
    listed = aws("s3api", "list-objects-v2", "--bucket", BUCKET,
                 "--prefix", prefix + "ym=", "--max-keys", "1")
    if not listed.get("Contents"):
        raise ValueError(f"No Parquet partition found under {uri}")
    fields = manifest.get("schema", {}).get("fields", [])
    columns = [{"Name": f["name"], "Type": spark_type(f["type"])}
               for f in fields if f["name"] != "ym"]
    if not columns or not any(f["name"] == "ym" for f in fields):
        raise ValueError(f"Incomplete published schema for {source}")
    return manifest, columns


def table(source, manifest, columns):
    uri = manifest["data_uri"]
    return {
        "Name": source,
        "TableType": "EXTERNAL_TABLE",
        "Parameters": {
            "classification": "parquet", "EXTERNAL": "TRUE",
            "projection.enabled": "true", "projection.ym.type": "date",
            "projection.ym.format": "yyyy-MM", "projection.ym.range": "2023-07,NOW",
            "projection.ym.interval": "1", "projection.ym.interval.unit": "MONTHS",
            "storage.location.template": uri + "ym=${ym}/",
            "silver.run_id": manifest["run_id"],
        },
        "PartitionKeys": [{"Name": "ym", "Type": "string"}],
        "StorageDescriptor": {
            "Columns": columns, "Location": uri,
            "InputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat",
            "OutputFormat": "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat",
            "SerdeInfo": {"SerializationLibrary": "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"},
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Create/update the Glue Catalog")
    args = parser.parse_args()
    inputs = [(source, *published(source)) for source in SOURCES]
    for source, manifest, columns in inputs:
        print(f"{DATABASE}.{source}: {manifest['rows']} rows, {len(columns)} columns, {manifest['data_uri']}")
    if not args.apply:
        print("Plan only. Re-run with --apply to register these exact published versions.")
        return
    try:
        aws("glue", "get-database", "--name", DATABASE)
    except RuntimeError as exc:
        if "EntityNotFoundException" not in str(exc):
            raise
        aws("glue", "create-database", "--database-input", json.dumps({"Name": DATABASE}))
    for source, manifest, columns in inputs:
        definition = table(source, manifest, columns)
        try:
            existing = aws("glue", "get-table", "--database-name", DATABASE, "--name", source)["Table"]
        except RuntimeError as exc:
            if "EntityNotFoundException" not in str(exc):
                raise
            aws("glue", "create-table", "--database-name", DATABASE,
                "--table-input", json.dumps(definition))
        else:
            if existing["StorageDescriptor"]["Location"] != manifest["data_uri"]:
                raise RuntimeError(f"Existing {source} points elsewhere; inspect before replacing it")
        actual = aws("glue", "get-table", "--database-name", DATABASE, "--name", source)["Table"]
        if actual["StorageDescriptor"]["Location"] != manifest["data_uri"]:
            raise RuntimeError(f"Glue location verification failed for {source}")
        print(f"Registered {DATABASE}.{source}")


if __name__ == "__main__":
    main()
