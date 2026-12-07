"""A work publication advances Athena to exactly its current snapshot."""
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/glue/silver"))
from catalog import sync_work


BUCKET = "gongcha-dev-analytics-786221173318"
URI = f"s3://{BUCKET}/cleaned/work/_versions/new/data/"


class S3:
    def __init__(self):
        self.manifest = {"source": "work", "format": "parquet", "run_id": "new",
                         "data_uri": URI, "rows": 3, "partition_columns": ["snapshot"],
                         "schema": {"fields": [{"name": "snapshot", "type": "string"},
                                               {"name": "tot_wrc_popltn_co", "type": "long"}]}}

    def get_object(self, **_):
        return {"Body": io.BytesIO(json.dumps(self.manifest).encode())}

    def list_objects_v2(self, **kw):
        if kw.get("Delimiter"):
            return {"CommonPrefixes": [{"Prefix": URI.split(BUCKET + "/", 1)[1]
                                       + "snapshot=2026-11-29/"}]}
        return {"Contents": [{"Key": "cleaned/work/_versions/new/data/"
                               "snapshot=2026-11-29/part-00000.snappy.parquet"}]}


class Glue:
    def __init__(self, snapshot="2026-11-19"):
        self.table = {"StorageDescriptor": {"Location": f"s3://{BUCKET}/cleaned/work/_versions/old/data/"},
                      "Parameters": {"projection.snapshot.values": snapshot}}
        self.updates = []

    def get_table(self, **_):
        return {"Table": self.table}

    def update_table(self, **kw):
        self.updates.append(kw)
        self.table = kw["TableInput"]


def test_updates_location_partition_and_schema():
    glue = Glue()
    assert sync_work(S3(), BUCKET, glue) == "2026-11-29"
    table = glue.updates[0]["TableInput"]
    assert table["StorageDescriptor"]["Location"] == URI
    assert table["Parameters"]["projection.snapshot.values"] == "2026-11-29"
    assert table["StorageDescriptor"]["Columns"] == [{"Name": "tot_wrc_popltn_co", "Type": "bigint"}]


def test_refuses_older_snapshot():
    glue = Glue(snapshot="2026-12-01")
    with pytest.raises(ValueError, match="older snapshot"):
        sync_work(S3(), BUCKET, glue)
    assert not glue.updates
