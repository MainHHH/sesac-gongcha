"""Glue Spark entry point for the seven specified Silver datasets.

--source rent|stock_hourly|work|aws|bus_monthly|metro_monthly|kbo
--mode plan|validate|prepare|publish|catalog (validate is read-only; workflow uses prepare -> publish -> catalog)
--partition auto|YYYY-MM-DD|all: rent all processes every raw day from 2023-07-01.
--start_date/--end_date: optional inclusive bounds for rent --partition all.

New results are immutable. A single JSON manifest selects the complete dataset
only after writing AND reading it back. Existing rent jobs are not modified.
"""
import argparse
import gzip
import hashlib
import inspect
import io
import json
from datetime import date, datetime, timedelta
from uuid import uuid4
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError
from pyspark.sql import SparkSession, functions as F, types as T
import transforms as tx


SOURCES = {"stock_hourly": "stock_hourly", "work": "work", "aws": "kma_aws_daily",
           "bus_monthly": "bus_monthly", "metro_monthly": "metro_monthly", "kbo": "kbo", "rent": "rent"}


def arguments():
    p = argparse.ArgumentParser()
    p.add_argument("--source", choices=SOURCES, required=True)
    p.add_argument("--mode", choices=("plan", "validate", "prepare", "publish", "catalog"), default="validate")
    p.add_argument("--partition", default="auto")
    p.add_argument("--start_date", default=None)
    p.add_argument("--end_date", default=None)
    p.add_argument("--execution_id", default=None)
    p.add_argument("--station_snapshot", default="auto")
    p.add_argument("--raw_bucket", default="gongcha-dev-raw-786221173318")
    p.add_argument("--analytics_bucket", default="gongcha-dev-analytics-786221173318")
    p.add_argument("--ops_bucket", default="gongcha-dev-ops-786221173318")
    p.add_argument("--config_prefix", default="glue-scripts/silver/config")
    p.add_argument("--kbo_manifest", help="S3 JSON list of {uri,year,classification,rows}; required for KBO")
    args, _ = p.parse_known_args()
    return args


def emit(event, **values):
    print(json.dumps(dict(event=event, **values), ensure_ascii=False, default=str), flush=True)


class Inputs:
    def __init__(self, s3, bucket):
        self.s3, self.bucket, self.items = s3, bucket, {}
        self.status = {}

    def record(self, bucket, key):
        head = self.s3.head_object(Bucket=bucket, Key=key)
        signature = {"bucket":bucket,"key":key,"etag":head["ETag"],
                     "version":head.get("VersionId"),"bytes":head["ContentLength"]}
        self.items[(bucket,key)] = signature
        return f"s3://{bucket}/{key}"

    def unit_paths(self, source, partition_key):
        prefix=f"raw/batch/{source}/"
        result={}
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket,Prefix=prefix):
            for item in page.get("Contents",[]):
                key=item["Key"];relative=key[len(prefix):]
                if relative.startswith(partition_key+"=") and relative.endswith("/data.jsonl.gz"):
                    value=relative.split("/",1)[0].split("=",1)[1]
                    if relative==f"{partition_key}={value}/data.jsonl.gz":
                        result[value]=key
        return result

    def json(self, bucket, key):
        self.record(bucket,key)
        return json.loads(self.s3.get_object(Bucket=bucket,Key=key)["Body"].read())

    @staticmethod
    def empty_stock_frame(spark):
        schema=T.StructType([
            T.StructField("stationId",T.StringType(),True),
            T.StructField("stationDt",T.StringType(),True),
            T.StructField("parkingBikeTotCnt",T.StringType(),True),
            T.StructField("rackTotCnt",T.StringType(),True),
            T.StructField("stationName",T.StringType(),True),
            T.StructField("stationLatitude",T.StringType(),True),
            T.StructField("stationLongitude",T.StringType(),True),
        ])
        return spark.createDataFrame([],schema)

    def read(self, spark, source, key, values):
        frames=[]
        available=self.unit_paths(source,key)
        for value in sorted(values):
            if value not in available: raise ValueError(f"Missing {source}/{key}={value}")
            uri=self.record(self.bucket,available[value])
            status_key=f"raw/batch_status/{source}/{value}.json"
            try:
                status=self.json(self.bucket,status_key)
            except ClientError as e:
                if e.response["Error"]["Code"] not in ("404","NoSuchKey","NotFound"):raise
                status=None
                emit("warning",reason="no collection status record",source=source,partition=value)
            empty_stock=False
            if source=="stock_hourly" and (status is None or status.get("rows")==0):
                # Historical raw files may predate collection status records.
                # Detect a truly empty gzip payload before Spark schema inference.
                payload=gzip.decompress(self.s3.get_object(Bucket=self.bucket,Key=available[value])["Body"].read())
                empty_stock=not payload.strip()
                if status is not None and status.get("rows")==0 and not empty_stock:
                    raise ValueError(f"Raw status row count mismatch: stock_hourly {value}; status says 0 but data is non-empty")
            if empty_stock:
                # An empty source day has no JSON schema to infer. Keep it empty;
                # never manufacture one zero-stock row per station or hour.
                frame=self.empty_stock_frame(spark)
            else:
                frame=spark.read.option("mode","FAILFAST").option("primitivesAsString",True).json(uri)
            frame=tx.standardize(frame).withColumn(key,F.lit(value))
            if status is not None:
                self.status[(source, value)] = status
                observed=frame.count()
                if status.get("rows")!=observed:raise ValueError(f"Raw status row count mismatch: {source} {value}")
            frames.append(frame)
        if not frames:raise ValueError(f"No inputs for {source}")
        result=frames[0]
        for frame in frames[1:]:result=result.unionByName(frame,allowMissingColumns=True)
        return result

    def unchanged(self):
        for item in list(self.items.values()):
            old=dict(item)
            self.record(item["bucket"],item["key"])
            if self.items[(item["bucket"],item["key"])]!=old:
                raise ValueError(f"Raw input changed during processing: {item['key']}")


def latest(inputs,source,kind,cutoff=None):
    values=inputs.unit_paths(source,kind)
    candidates=[v for v in values if cutoff is None or v<=cutoff]
    if not candidates:raise ValueError(f"No {source} snapshot on/before {cutoff}")
    return max(candidates)


def seoul_polygon(inputs):
    from shapely.geometry import shape, Point
    from shapely.ops import unary_union
    from pyproj import Transformer
    geo=inputs.json(inputs.bucket,"raw/batch/dong_boundaries/year=2025/data.geojson")
    boundary=unary_union([shape(x["geometry"]) for x in geo["features"]])
    # Spec explicitly says EPSG:5179; reject a mismatched source instead of guessing.
    if boundary.bounds[0]<1000 or not boundary.is_valid:
        raise ValueError("Expected valid EPSG:5179 Seoul GeoJSON boundary")
    worker_transform=[]
    def covers(lon,lat):
        if lon is None or lat is None:return False
        if not worker_transform:
            worker_transform.append(Transformer.from_crs("EPSG:4326","EPSG:5179",always_xy=True))
        x,y=worker_transform[0].transform(lon,lat)
        return boundary.covers(Point(x,y))
    return F.udf(covers,T.BooleanType())


def kbo(args,inputs,spark):
    from kbo_parser import parse_rows
    if not args.kbo_manifest:
        raise ValueError("KBO upload pending: pass --kbo_manifest once raw URI and table-row schema are verified")
    parsed=urlparse(args.kbo_manifest)
    if parsed.scheme!="s3" or parsed.netloc!=args.raw_bucket or not parsed.path.startswith("/raw/batch/"):
        raise ValueError("KBO manifest must be under the permitted raw/batch/ prefix")
    manifest=inputs.json(parsed.netloc,parsed.path.lstrip("/"))
    rows=[]
    for item in manifest:
        uri=urlparse(item["uri"])
        if uri.scheme!="s3" or uri.netloc!=args.raw_bucket or not uri.path.startswith("/raw/batch/"):
            raise ValueError("KBO raw path outside permitted bucket/prefix")
        key=uri.path.lstrip("/");inputs.record(uri.netloc,key)
        payload=inputs.s3.get_object(Bucket=uri.netloc,Key=key)["Body"].read()
        if key.endswith(".gz"):payload=gzip.decompress(payload)
        records=[json.loads(line) for line in payload.decode("utf-8-sig").splitlines() if line.strip()]
        if len(records)!=item["rows"]:raise ValueError(f"KBO metadata rows mismatch: {key}")
        games,counts=parse_rows(records,item["year"],item["classification"])
        emit("kbo_file",uri=item["uri"],**counts)
        rows.extend(games)
    schema="game_id string,game_date date,venue string,scheduled_start_kst timestamp"
    result=spark.createDataFrame(rows,schema).dropDuplicates()
    tx.unique(result,["game_id"])
    return result,[]


def weather_code_digest():
    with open(__file__, "rb") as script:
        return hashlib.sha256(script.read() + inspect.getsource(tx).encode("utf-8")).hexdigest()


def weather_report_months(inputs):
    # The daily data comes from published monthly reports. The collector
    # excludes the open KST month, so only completed months are expected.
    current = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m")
    return sorted(m for m in inputs.unit_paths("kma_aws_daily", "ym")
                  if "2023-07" <= m < current)


def transform(args,inputs,spark,stock_raw=None):
    source=args.source
    if source=="rent":
        from rent_transform import transform_rent
        day=(datetime.now(ZoneInfo("Asia/Seoul")).date()-timedelta(days=1)).isoformat() if args.partition=="auto" else args.partition
        if date.fromisoformat(day).isoformat()!=day or day<"2023-07-01":
            raise ValueError("Rent partition must be YYYY-MM-DD from 2023-07-01")
        snap=latest(inputs,"station","snapshot",day) if args.station_snapshot=="auto" else args.station_snapshot
        if snap>day or snap not in inputs.unit_paths("station","snapshot"):
            raise ValueError("Station snapshot must exist and not be later than rent day")
        result,rejects,metrics=transform_rent(spark,inputs,day,snap)
        return result,["dt"],rejects,metrics
    if source=="kbo":return kbo(args,inputs,spark)
    if source=="stock_hourly":
        day=(datetime.now(ZoneInfo("Asia/Seoul")).date()-timedelta(days=1)).isoformat() if args.partition=="auto" else args.partition
        if date.fromisoformat(day).isoformat()!=day or day<"2022-01-01":
            raise ValueError("Stock partition must be YYYY-MM-DD from 2022-01-01")
        snap="2026-11-19"
        emit("reference",source="station",snapshot=snap)
        reference = inputs.read(spark, "station", "snapshot", [snap])
        if day >= "2026-11-26":
            supplement = inputs.read(spark, "station", "snapshot", ["2026-12-06"])
            supplement = supplement.join(reference.select("rent_id").distinct(), "rent_id", "left_anti")
            reference = reference.unionByName(supplement, allowMissingColumns=True)
        raw=stock_raw if stock_raw is not None else inputs.read(spark, source, "dt", [day])
        return tx.stock_hourly(raw, reference), ["dt"]
    if source=="work":
        snap=latest(inputs,"work","snapshot") if args.partition=="auto" else args.partition
        return tx.work(inputs.read(spark,"work","snapshot",[snap])).withColumn("snapshot",F.lit(snap)),["snapshot"]
    if source=="aws":
        months = weather_report_months(inputs)
        if args.partition not in ("auto", "all"):
            if args.partition not in months:
                raise ValueError(f"Weather raw month unavailable: {args.partition}")
            months = [args.partition]
        raw = inputs.read(spark, "kma_aws_daily", "ym", months)
        coordinates = inputs.read(spark, "kma_station_info", "ym", months)
        schedules = {month: inputs.status.get(("kma_aws_daily", month), {}) for month in months}
        result = tx.aws_weather(raw, coordinates, schedules)
        return result,["ym"]
    if source=="metro_monthly":
        months=[m for m in inputs.unit_paths(source,"ym") if m>="2022-12"]
        mapping=inputs.json(args.ops_bucket,args.config_prefix+"/metro_station_map.json")
        if len(mapping)!=397 or len({tuple(x["to"]) for x in mapping})!=389:
            raise ValueError("Approved metro map must contain 397 input pairs and 389 targets")
        snap=latest(inputs,"metro_station_master","snapshot")
        return tx.metro(inputs.read(spark,source,"ym",months),
                         inputs.read(spark,"metro_station_master","snapshot",[snap]),mapping),["ym"]
    if source=="bus_monthly":
        months=[m for m in inputs.unit_paths(source,"ym") if m>="2023-07"]
        if not months:raise ValueError("No bus input months")
        raw=inputs.read(spark,source,"ym",months)
        snap=latest(inputs,"bus_stop_locations","snapshot")
        locations=inputs.read(spark,"bus_stop_locations","snapshot",[snap])
        return tx.bus(raw,locations,seoul_polygon(inputs),last_month=max(months)).withColumn("loc_snapshot",F.lit(snap)),["ym"]
    raise ValueError(source)


def read_manifest(s3,bucket,key):
    try:
        response=s3.get_object(Bucket=bucket,Key=key)
        return json.loads(response["Body"].read()),response["ETag"]
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey","404","NotFound"):return None,None
        raise


def put_manifest_pointer(s3,bucket,key,body,etag):
    # Glue's bundled botocore does not model IfMatch/IfNoneMatch for PutObject.
    # Inject the S3 conditional header before SigV4 signing, preserving the
    # compare-and-swap guarantee without passing an unknown API parameter.
    header="If-Match" if etag else "If-None-Match"
    value=etag if etag else "*"
    def add_condition(request, **_):
        request.headers[header]=value
    event="before-sign.s3.PutObject"
    s3.meta.events.register(event,add_condition)
    try:
        s3.put_object(Bucket=bucket,Key=key,Body=body,ContentType="application/json")
    finally:
        s3.meta.events.unregister(event,add_condition)


def publish(args,inputs,result,partitions,rejects=None,metrics=None):
    # A source manifest is updated atomically; old data remains readable until then.
    import transforms
    pointer=f"cleaned/{args.source}/_current.json"
    legacy_pointer=f"cleaned/_manifests/{args.source}.json"
    if args.source=="aws":
        pointer=f"cleaned/aws/_current/ym={args.partition}.json"
        legacy_pointer=pointer
    if args.source=="stock_hourly":
        days=[str(r[0]) for r in result.select("dt").distinct().collect()]
        if len(days)!=1:raise ValueError("Stock publication must cover exactly one day")
        pointer=f"cleaned/stock_hourly/_current/dt={days[0]}.json"
        legacy_pointer=f"cleaned/_manifests/stock_hourly/dt={days[0]}.json"
    if args.source=="rent":
        days=[str(r[0]) for r in result.select("dt").distinct().collect()]
        if len(days)!=1:raise ValueError("Rent publication must cover exactly one day")
        pointer=f"cleaned/rent/_current/dt={days[0]}.json"
        legacy_pointer=f"cleaned/_manifests/rent/dt={days[0]}.json"
    old,etag=read_manifest(inputs.s3,args.analytics_bucket,pointer)
    if old is None:
        old,_=read_manifest(inputs.s3,args.analytics_bucket,legacy_pointer)
    rows=result.count()
    if rows==0:raise ValueError("Empty Silver result: publication stopped")
    emit("validated",source=args.source,rows=rows,columns=result.columns)
    if args.mode not in ("prepare","publish"):return
    if args.source=="rent":
        # Existing Athena/Gold readers consume exactly this layout. Refuse a
        # second writer for the same day, including legacy standalone output.
        existing=inputs.s3.list_objects_v2(Bucket=args.analytics_bucket,
                    Prefix=f"cleaned/rent/dt={days[0]}/",MaxKeys=1)
        if existing.get("KeyCount",0):
            raise ValueError("Rent partition already exists; refusing a second publication for this day")
    run_id=datetime.now(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%S")+"-"+uuid4().hex[:12]
    # Keep every dataset discoverable directly under cleaned/ while retaining
    # immutable versions and an atomic manifest pointer.
    root=f"cleaned/{args.source}/_versions/{run_id}/"
    destination=f"s3://{args.analytics_bucket}/{root}data/"
    output=result
    published_destination=destination
    if args.source=="rent":
        # Keep Athena/Gold's direct partition contract. Prepare into an
        # immutable candidate path; the publish phase copies it into this path.
        root=f"cleaned/rent/_runs/{run_id}/"
        published_destination=f"s3://{args.analytics_bucket}/cleaned/rent/dt={days[0]}/"
        destination=f"s3://{args.analytics_bucket}/{root}data/"
        output=result.drop("dt")
    writer=output.write.mode("errorifexists")
    if partitions and args.source!="rent":writer=writer.partitionBy(*partitions)
    # Weather spec explicitly requests gzip JSONL; other new outputs use Parquet.
    if args.source=="aws":writer.option("compression","gzip").option("ignoreNullFields","false").json(destination)
    else:writer.parquet(destination)
    reread=(result.sparkSession.read.json(destination) if args.source=="aws"
            else result.sparkSession.read.parquet(destination))
    if reread.count()!=rows:raise ValueError("Written row count differs; manifest unchanged")
    reject_uri=None
    if rejects is not None:
        reject_uri=f"s3://{args.analytics_bucket}/cleaned/rent/_rejects/{run_id}/dt={days[0]}/"
        rejected=rejects.count()
        rejects.write.mode("errorifexists").parquet(reject_uri)
        if result.sparkSession.read.parquet(reject_uri).count()!=rejected:
            raise ValueError("Rejected row count differs; manifest unchanged")
    inputs.unchanged()
    manifest=dict(source=args.source,run_id=run_id,data_uri=destination,rows=rows,
                  partition_columns=partitions,format="jsonl.gz" if args.source=="aws" else "parquet",
                  schema=output.schema.jsonValue(),inputs=list(inputs.items.values()),
                  previous_run_id=old.get("run_id") if old else None,
                  code_sha256=weather_code_digest() if args.source=="aws" else hashlib.sha256((inspect.getsource(transforms)+
                      (inspect.getsource(__import__("rent_transform")) if args.source=="rent" else "")
                      ).encode("utf-8")).hexdigest(),
                  quality=metrics,rejects_uri=reject_uri)
    if args.mode=="prepare":
        partition_value = days[0] if args.source in ("rent","stock_hourly") else args.partition
        candidate_key=(f"cleaned/_candidates/{args.source}/{args.execution_id}/"
                       f"{partition_value or 'all'}.json")
        candidate=dict(manifest, _publish_data_uri=published_destination,
                       _pointer=pointer, _pointer_etag=etag,
                       _manifest_key=root+"manifest.json",
                       _partition_value=partition_value)
        inputs.s3.put_object(Bucket=args.analytics_bucket,Key=candidate_key,
                             Body=(json.dumps(candidate,ensure_ascii=False,default=str)+"\n").encode(),
                             ContentType="application/json")
        emit("prepared",source=args.source,rows=rows,candidate_uri=f"s3://{args.analytics_bucket}/{destination[len('s3://'+args.analytics_bucket+'/'):]}")
        return
    body=(json.dumps(manifest,ensure_ascii=False,default=str)+"\n").encode()
    inputs.s3.put_object(Bucket=args.analytics_bucket,Key=root+"manifest.json",Body=body,ContentType="application/json")
    put_manifest_pointer(inputs.s3,args.analytics_bucket,pointer,body,etag)
    emit("published",source=args.source,rows=rows,data_uri=destination,manifest_uri=f"s3://{args.analytics_bucket}/{pointer}")




def cleanup_rent_candidate(s3,bucket,candidate):
    source=urlparse(candidate.get("data_uri",""))
    prefix=source.path.lstrip("/")
    manifest_key=candidate.get("_manifest_key","")
    run_root=prefix.removesuffix("data/")
    if (source.netloc!=bucket or not prefix.startswith("cleaned/rent/_runs/")
            or not prefix.endswith("/data/") or manifest_key!=run_root+"manifest.json"):
        raise ValueError("Refusing to clean up a rent candidate outside its run prefix")
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket,Prefix=prefix):
        objects=[{"Key":item["Key"]} for item in page.get("Contents",[])]
        if objects:
            response=s3.delete_objects(Bucket=bucket,Delete={"Objects":objects})
            if response.get("Errors"):
                raise RuntimeError(f"Rent candidate cleanup failed: {response['Errors']}")
    s3.delete_object(Bucket=bucket,Key=manifest_key)

def commit_candidates(args,s3):
    """Publish only validated candidates created by the preceding workflow phase."""
    prefix=f"cleaned/_candidates/{args.source}/{args.execution_id}/"
    keys=[]
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=args.analytics_bucket,Prefix=prefix):
        keys.extend(o["Key"] for o in page.get("Contents",[]) if o["Key"].endswith(".json"))
    if not keys:
        raise ValueError(f"No prepared Silver candidates for {args.source}/{args.execution_id}")
    for key in sorted(keys):
        candidate=json.loads(s3.get_object(Bucket=args.analytics_bucket,Key=key)["Body"].read())
        if candidate.get("source")!=args.source:
            raise ValueError(f"Candidate source mismatch: {key}")
        if candidate.get("_skip"):
            emit("publish_skipped",source=args.source,partition=candidate.get("_partition_value"),
                 reason="no source observations")
            continue
        pointer=candidate["_pointer"]
        current,_=read_manifest(s3,args.analytics_bucket,pointer)
        if current and current.get("run_id")==candidate["run_id"]:
            if args.source=="rent":
                cleanup_rent_candidate(s3,args.analytics_bucket,candidate)
            emit("already_published",source=args.source,run_id=candidate["run_id"],pointer=pointer)
            continue
        for item in candidate.get("inputs",[]):
            head=s3.head_object(Bucket=item["bucket"],Key=item["key"])
            if (head.get("ETag")!=item["etag"] or head.get("VersionId")!=item.get("version")
                    or head.get("ContentLength")!=item["bytes"]):
                raise ValueError(f"Input changed after Silver validation: s3://{item['bucket']}/{item['key']}")
        target=candidate["_publish_data_uri"]
        source_uri=candidate["data_uri"]
        if args.source=="rent":
            src=urlparse(source_uri);dst=urlparse(target)
            source_prefix=src.path.lstrip("/");target_prefix=dst.path.lstrip("/")
            copied=0
            for page in s3.get_paginator("list_objects_v2").paginate(Bucket=src.netloc,Prefix=source_prefix):
                for item in page.get("Contents",[]):
                    relative=item["Key"][len(source_prefix):]
                    if not relative:continue
                    s3.copy_object(Bucket=dst.netloc,Key=target_prefix+relative,
                                   CopySource={"Bucket":src.netloc,"Key":item["Key"]})
                    copied+=1
            if copied==0:
                raise ValueError("Prepared rent candidate contains no objects")
        manifest={k:v for k,v in candidate.items() if not k.startswith("_")}
        manifest["data_uri"]=target
        body=(json.dumps(manifest,ensure_ascii=False,default=str)+"\n").encode()
        s3.put_object(Bucket=args.analytics_bucket,Key=candidate["_manifest_key"],
                      Body=body,ContentType="application/json")
        put_manifest_pointer(s3,args.analytics_bucket,pointer,body,candidate.get("_pointer_etag"))
        if args.source=="rent":
            cleanup_rent_candidate(s3,args.analytics_bucket,candidate)
        emit("published",source=args.source,rows=manifest["rows"],data_uri=target,
             manifest_uri=f"s3://{args.analytics_bucket}/{pointer}")


def main():
    args=arguments();s3=boto3.client("s3",region_name="ap-northeast-2")
    inputs=Inputs(s3,args.raw_bucket)
    if args.mode=="plan":
        src=SOURCES[args.source]
        kind="dt" if src in ("stock_hourly","rent") else "snapshot" if src=="work" else "ym"
        values=inputs.unit_paths(src,kind)
        emit("plan",source=args.source,input_partitions=len(values),first=min(values) if values else None,
             last=max(values) if values else None,kbo_manifest_required=args.source=="kbo")
        return
    if args.mode in ("publish","catalog"):
        if not args.execution_id:
            raise ValueError("--execution_id is required for publish/catalog stages")
        if args.mode=="publish":
            commit_candidates(args,s3)
        else:
            from catalog import sync_source
            sync_source(s3,args.analytics_bucket,args.source,args.execution_id)
        return
    if args.mode=="prepare" and not args.execution_id:
        args.execution_id=datetime.now(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%S")+"-"+uuid4().hex[:8]
    spark=SparkSession.builder.getOrCreate()
    # Rent source timestamps are KST wall-clock strings. Athena reads Parquet
    # TIMESTAMP without applying Spark's session time zone, so encode rent in UTC.
    spark.conf.set("spark.sql.session.timeZone","UTC" if args.source in ("rent", "stock_hourly") else "Asia/Seoul")
    spark.conf.set("spark.sql.ansi.enabled","false")
    spark.conf.set("spark.sql.legacy.timeParserPolicy","CORRECTED")
    if args.source=="aws":
        months = weather_report_months(inputs)
        if not months:
            raise ValueError("No weather input months")
        requested = args.partition
        selected = months if requested in ("all", "auto") else [requested]
        code_digest = weather_code_digest()
        for month in selected:
            args.partition = month
            monthly_inputs = Inputs(s3,args.raw_bucket)
            if requested == "auto":
                pointer = f"cleaned/aws/_current/ym={month}.json"
                previous, _ = read_manifest(s3, args.analytics_bucket, pointer)
                if previous and previous.get("code_sha256") == code_digest:
                    for source in ("kma_aws_daily", "kma_station_info"):
                        for key in (f"raw/batch/{source}/ym={month}/data.jsonl.gz",
                                    f"raw/batch_status/{source}/{month}.json"):
                            try:
                                monthly_inputs.record(args.raw_bucket, key)
                            except ClientError as error:
                                if not key.startswith("raw/batch_status/") or error.response["Error"]["Code"] not in (
                                    "404", "NoSuchKey", "NotFound"
                                ):
                                    raise
                    signatures = list(monthly_inputs.items.values())
                    if sorted(signatures, key=lambda item: item["key"]) == sorted(
                        previous.get("inputs", []), key=lambda item: item["key"]
                    ):
                        emit("unchanged", source="aws", ym=month)
                        if args.mode=="prepare":
                            candidate_key=f"cleaned/_candidates/aws/{args.execution_id}/{month}.json"
                            candidate={"source":"aws","run_id":"skip-"+month,"_skip":True,
                                       "_partition_value":month}
                            s3.put_object(Bucket=args.analytics_bucket,Key=candidate_key,
                                          Body=json.dumps(candidate).encode("utf-8"),
                                          ContentType="application/json")
                        continue
            result,partitions = transform(args,monthly_inputs,spark)
            result.cache()
            try:
                publish(args,monthly_inputs,result,partitions)
            finally:
                result.unpersist()
        return
    if args.source in ("rent", "stock_hourly") and args.partition=="all":
        earliest = "2023-07-01" if args.source=="rent" else "2022-01-01"
        start=date.fromisoformat(args.start_date or earliest).isoformat()
        end=date.fromisoformat(args.end_date).isoformat() if args.end_date else "9999-12-31"
        if start<earliest or start>end:
            raise ValueError("Invalid Silver backfill date range")
        days=sorted(day for day in inputs.unit_paths(args.source,"dt") if start<=day<=end)
        if not days:raise ValueError("No raw days within requested date range")
        emit("backfill_start",source=args.source,days=len(days),first=days[0],last=days[-1])
        for day in days:
            published=s3.list_objects_v2(Bucket=args.analytics_bucket,
                                          Prefix=f"cleaned/rent/dt={day}/",MaxKeys=1) if args.source=="rent" else {}
            if published.get("KeyCount",0):
                manifest,_=read_manifest(s3,args.analytics_bucket,
                                         f"cleaned/rent/_current/dt={day}.json")
                if manifest is None:
                    raise ValueError(f"Existing rent output for {day} has no completed manifest; inspect before resume")
                emit("backfill_skip",day=day,reason="existing output")
                continue
            args.partition=day
            daily_inputs=Inputs(s3,args.raw_bucket)
            try:
                if args.source=="stock_hourly":
                    raw=daily_inputs.read(spark,"stock_hourly","dt",[day]).cache()
                    count=raw.count()
                    if count==0:
                        daily_inputs.unchanged()
                        emit("warning",source="stock_hourly",day=day,reason="no observations",missing_hours=list(range(24)),rows=0)
                        raw.unpersist()
                        continue
                transformed=transform(args,daily_inputs,spark,stock_raw=raw if args.source=="stock_hourly" else None)
                if args.source=="stock_hourly":raw.unpersist()
                result,partitions=transformed[:2]
                rejects,metrics=(transformed[2],transformed[3]) if len(transformed)==4 else (None,None)
                cached=result.cache()
                try:
                    publish(args,daily_inputs,cached,partitions,rejects,metrics)
                finally:
                    cached.unpersist()
                    spark.catalog.clearCache()
                emit("backfill_done",day=day)
            except Exception as exc:
                emit("backfill_failed",day=day,error=str(exc))
                raise
        emit("backfill_complete",days=len(days))
        return
    stock_raw=None
    if args.source=="stock_hourly":
        day=(datetime.now(ZoneInfo("Asia/Seoul")).date()-timedelta(days=1)).isoformat() if args.partition=="auto" else args.partition
        stock_raw=inputs.read(spark,"stock_hourly","dt",[day]).cache()
        if stock_raw.count()==0:
            inputs.unchanged()
            emit("warning",source="stock_hourly",day=day,reason="source has no observations; no Silver rows created",missing_hours=list(range(24)),rows=0)
            if args.mode=="prepare":
                candidate_key=f"cleaned/_candidates/{args.source}/{args.execution_id}/{day}.json"
                candidate={"source":args.source,"run_id":"skip-"+day,"_skip":True,
                           "_partition_value":day}
                s3.put_object(Bucket=args.analytics_bucket,Key=candidate_key,
                              Body=json.dumps(candidate).encode("utf-8"),
                              ContentType="application/json")
            stock_raw.unpersist()
            return
    transformed=transform(args,inputs,spark,stock_raw=stock_raw)
    if stock_raw is not None:stock_raw.unpersist()
    result,partitions=transformed[:2]
    rejects,metrics=(transformed[2],transformed[3]) if len(transformed)==4 else (None,None)
    publish(args,inputs,result.cache(),partitions,rejects,metrics)



if __name__=="__main__":main()
