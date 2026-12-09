"""Publication must leave the current pointer intact on write/readback/concurrency failures."""
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from botocore.exceptions import ClientError

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src/glue/silver"))
from batch import publish


class S3:
    def __init__(self,conflict=False):
        self.original=json.dumps({"run_id":"old","data_uri":"s3://previous/data"}).encode()
        self.objects={"cleaned/bus_monthly/_current.json":self.original}
        self.conflict=conflict
        self.meta=SimpleNamespace(events=Events(self))
    def get_object(self,**kw):
        if kw["Key"] not in self.objects:
            raise ClientError({"Error":{"Code":"NoSuchKey","Message":"missing"}},"GetObject")
        return dict(Body=io.BytesIO(self.objects[kw["Key"]]),ETag='"old"')
    def put_object(self,**kw):
        if kw["Key"] in ("cleaned/bus_monthly/_current.json","cleaned/rent/_current/dt=2026-12-06.json"):
            assert "IfMatch" not in kw and "IfNoneMatch" not in kw
            request=SimpleNamespace(headers={})
            self.meta.events.handler(request)
            if kw["Key"] in self.objects:
                assert request.headers["If-Match"]=='"old"'
            else:
                assert request.headers["If-None-Match"]=="*"
            if self.conflict:raise ClientError({"Error":{"Code":"PreconditionFailed","Message":"pointer changed"}},"PutObject")
        self.objects[kw["Key"]]=kw["Body"]
    def list_objects_v2(self,**kw):return {"KeyCount":0}


class Events:
    def __init__(self,s3):self.s3=s3;self.handler=None
    def register(self,event,handler):assert event=="before-sign.s3.PutObject";self.handler=handler
    def unregister(self,event,handler):assert self.handler is handler;self.handler=None


class Frame:
    def __init__(self,readback=3):
        self.readback=readback;self.writes=0;self.written_uri=None
        self.columns=["stdr_yyqu_cd"]
        self.schema=SimpleNamespace(jsonValue=lambda:{"fields":[]})
        self.sparkSession=SimpleNamespace(read=SimpleNamespace(parquet=lambda uri:SimpleNamespace(count=lambda:readback)))
    def count(self):return 3
    @property
    def write(self):return self
    def mode(self,mode):assert mode=="errorifexists";return self
    def parquet(self,uri):self.writes+=1;self.written_uri=uri
    def select(self,*cols):return SimpleNamespace(distinct=lambda:SimpleNamespace(
        collect=lambda:[("2026-12-06",)]))
    def drop(self,*cols):return self


def context(s3,mode):
    args=SimpleNamespace(source="bus_monthly",mode=mode,analytics_bucket="test")
    inputs=SimpleNamespace(s3=s3,items={},unchanged=lambda:None)
    return args,inputs


def test_validation_never_writes():
    s3=S3();frame=Frame();args,inputs=context(s3,"validate")
    publish(args,inputs,frame,[])
    assert frame.writes==0 and s3.objects["cleaned/bus_monthly/_current.json"]==s3.original


def test_bad_readback_keeps_existing_pointer():
    s3=S3();args,inputs=context(s3,"publish")
    with pytest.raises(ValueError,match="row count differs"):publish(args,inputs,Frame(readback=2),[])
    assert s3.objects["cleaned/bus_monthly/_current.json"]==s3.original


def test_concurrent_publication_cannot_replace_pointer():
    s3=S3(conflict=True);args,inputs=context(s3,"publish")
    with pytest.raises(ClientError,match="PreconditionFailed"):publish(args,inputs,Frame(),[])
    assert s3.objects["cleaned/bus_monthly/_current.json"]==s3.original


def test_good_publication_advances_pointer():
    s3=S3();args,inputs=context(s3,"publish")
    publish(args,inputs,Frame(),[])
    current=json.loads(s3.objects["cleaned/bus_monthly/_current.json"])
    assert current["rows"]==3 and current["previous_run_id"]=="old"
    assert "/cleaned/bus_monthly/_versions/" in current["data_uri"]


def test_legacy_pointer_is_read_but_new_pointer_is_written():
    s3=S3();del s3.objects["cleaned/bus_monthly/_current.json"]
    s3.objects["cleaned/_manifests/bus_monthly.json"]=s3.original
    original_put=s3.put_object
    def put(**kw):
        if kw["Key"]=="cleaned/bus_monthly/_current.json":
            request=SimpleNamespace(headers={})
            s3.meta.events.handler(request)
            assert request.headers=={"If-None-Match":"*"}
            s3.objects[kw["Key"]]=kw["Body"]
        else:original_put(**kw)
    s3.put_object=put
    args,inputs=context(s3,"publish")
    publish(args,inputs,Frame(),[])
    assert json.loads(s3.objects["cleaned/bus_monthly/_current.json"])["previous_run_id"]=="old"


def test_rent_keeps_existing_direct_partition_contract():
    s3=S3()
    args,inputs=context(s3,"publish");args.source="rent"
    frame=Frame()
    publish(args,inputs,frame,["dt"])
    assert frame.written_uri=="s3://test/cleaned/rent/dt=2026-12-06/"
    current=json.loads(s3.objects["cleaned/rent/_current/dt=2026-12-06.json"])
    assert current["data_uri"]==frame.written_uri


def test_rent_refuses_existing_day():
    s3=S3();s3.list_objects_v2=lambda **kwargs:{"KeyCount":1}
    args,inputs=context(s3,"publish");args.source="rent"
    frame=Frame()
    with pytest.raises(ValueError,match="already exists"):
        publish(args,inputs,frame,["dt"])
    assert frame.writes==0
