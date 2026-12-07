"""Clean one completed rent day. Glue Spark job, no Data Catalog or bookmarks."""
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from awsglue.utils import getResolvedOptions
from pyspark.sql import SparkSession, functions as F


args = getResolvedOptions(sys.argv, ["JOB_NAME", "process_date", "station_snapshot"])
day = args["process_date"]
snapshot = args["station_snapshot"]
if day == "auto":
    day = (datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(days=1)).isoformat()
output_dataset = "rent"
if "--output_dataset" in sys.argv:
    output_dataset = getResolvedOptions(sys.argv, ["output_dataset"])["output_dataset"]
if output_dataset not in ("rent", "rent_rebuild"):
    raise ValueError("output_dataset must be rent or rent_rebuild")
if date.fromisoformat(day).isoformat() != day or day < "2023-07-01":
    raise ValueError("process_date must be YYYY-MM-DD on/after 2023-07-01")
if snapshot != "auto" and date.fromisoformat(snapshot).isoformat() != snapshot:
    raise ValueError("station_snapshot must be YYYY-MM-DD")

spark = SparkSession.builder.getOrCreate()
# Preserve the source KST clock values in Athena timestamps.
spark.conf.set("spark.sql.session.timeZone", "UTC")
spark.conf.set("spark.sql.legacy.timeParserPolicy", "CORRECTED")
raw_root = "s3://gongcha-dev-raw-786221173318/raw/batch"
destination = f"s3://gongcha-dev-analytics-786221173318/cleaned/{output_dataset}/dt={day}/"

if snapshot == "auto":
    station_root = spark._jvm.org.apache.hadoop.fs.Path(f"{raw_root}/station/")
    station_fs = station_root.getFileSystem(spark._jsc.hadoopConfiguration())
    candidates = []
    for item in station_fs.listStatus(station_root):
        name = item.getPath().getName()
        if item.isDirectory() and name.startswith("snapshot="):
            value = name[len("snapshot="):]
            try:
                if date.fromisoformat(value).isoformat() == value and value <= day:
                    data_path = spark._jvm.org.apache.hadoop.fs.Path(
                        f"{raw_root}/station/{name}/data.jsonl.gz")
                    if station_fs.exists(data_path):
                        candidates.append(value)
            except ValueError:
                pass
    if not candidates:
        raise ValueError(f"No station snapshot on or before {day}")
    snapshot = max(candidates)
print(f"process_date={day}, selected_station_snapshot={snapshot}")


def clean(col):
    value = F.trim(F.col(col).cast("string"))
    return F.when(value != "", value)


def parse_time(col):
    value = clean(col)
    return F.coalesce(
        F.to_timestamp(value, "yyyy-MM-dd HH:mm:ss"),
        F.to_timestamp(value, "yyyy-MM-dd HH:mm"),
        F.to_timestamp(value, "yyyyMMddHHmmss"),
    )


raw = spark.read.json(f"{raw_root}/rent/dt={day}/data.jsonl.gz").cache()
input_count = raw.count()
if input_count == 0 or "_corrupt_record" in raw.columns:
    raise ValueError("Empty or malformed rent input")
dedup = raw.dropDuplicates(raw.columns).cache()
unique_count = dedup.count()
print(f"input={input_count}, exact_duplicates={input_count - unique_count}")

data = dedup.select(
    *[clean(name).alias(name.lower()) for name in (
        "BIKE_ID", "RENT_ID", "RENT_NM", "RTN_ID", "RTN_NM",
        "RENT_STATION_ID", "RETURN_STATION_ID")],
    parse_time("RENT_DT").alias("rent_dt"),
    parse_time("RTN_DT").alias("rtn_dt"),
    clean("USE_MIN").alias("raw_min"),
    clean("USE_DST").alias("raw_dst"),
)
keys_ok = data.filter(F.col("bike_id").isNotNull() & F.col("rent_dt").isNotNull()).cache()
bad_keys = unique_count - keys_ok.count()
period = keys_ok.filter(F.col("rent_dt") >= F.lit("2023-07-01 00:00:00")).cache()
out_of_period = keys_ok.count() - period.count()

# Keep only unambiguous station IDs. Missing or conflicting IDs stay unknown.
stations = spark.read.json(f"{raw_root}/station/snapshot={snapshot}/data.jsonl.gz")
if "RENT_NO" not in stations.columns or "STA_ADD1" not in stations.columns:
    raise ValueError("Station snapshot needs RENT_NO and STA_ADD1")
has_station_code = "RENT_ID" in stations.columns
print(f"station_snapshot={snapshot}, station_has_ST_code={has_station_code}")
# Historical snapshots may have numeric RENT_NO but no ST code (RENT_ID).
code_value = clean("RENT_ID") if has_station_code else F.lit(None).cast("string")
station_codes = (stations.select(code_value.alias("code"),
                                 clean("STA_ADD1").alias("address"))
                 .filter(F.col("code").isNotNull())
                 .groupBy("code").agg(F.countDistinct("address").alias("n"),
                                      F.max("address").alias("address"))
                 .filter(F.col("n") == 1).select("code", "address"))
number_codes = (stations.select(clean("RENT_NO").alias("number"),
                                code_value.alias("code"),
                                clean("STA_ADD1").alias("address"))
                .filter(F.col("number").isNotNull())
                .groupBy("number").agg(F.countDistinct("code").alias("n"),
                                       F.countDistinct("address").alias("address_n"),
                                       F.max("code").alias("code"),
                                       F.max("address").alias("address"))
                .filter((F.col("n") <= 1) & (F.col("address_n") == 1))
                .select("number", "code", "address"))

joined = period
for side, code_col, number_col in (("start", "rent_station_id", "rent_id"),
                                   ("end", "return_station_id", "rtn_id")):
    by_code = station_codes.select(F.col("code").alias(f"{side}_key"),
                                   F.col("address").alias(f"{side}_address_code"))
    by_number = number_codes.select(F.col("number").alias(f"{side}_number"),
                                    F.col("code").alias(f"{side}_number_code"),
                                    F.col("address").alias(f"{side}_address_number"))
    joined = (joined.join(F.broadcast(by_code), F.col(code_col) == F.col(f"{side}_key"), "left")
              .join(F.broadcast(by_number), F.col(number_col) == F.col(f"{side}_number"), "left")
              .withColumn(f"{side}_address", F.coalesce(
                  F.col(f"{side}_address_code"), F.col(f"{side}_address_number"))))

def outside(side):
    return F.coalesce(
        F.col(f"{side}_address").isNotNull()
        & ~F.col(f"{side}_address").rlike(r"^서울(특별시)?(\s|$)")
        & ~F.coalesce(F.col("rent_station_id" if side == "start" else "return_station_id")
                      .isin("ST-3190", "ST-3191"), F.lit(False)),
        F.lit(False),
    )

scoped = joined.filter(~(outside("start") & outside("end"))).cache()
outside_count = period.count() - scoped.count()
# Merge only identical event identities; return times may differ by at most 1 second.
key = ["bike_id", "rent_dt"]
identity = ["rent_id", "rent_nm", "rtn_id", "rtn_nm",
            "rent_station_id", "return_station_id"]
groups = (scoped.groupBy(*key).agg(
    F.count("*").alias("copies"),
    F.countDistinct(F.struct(*[F.col(c) for c in identity])).alias("identities"),
    F.countDistinct(F.struct("rtn_dt")).alias("return_versions"),
    F.count("rtn_dt").alias("return_present"),
    F.min("rtn_dt").alias("earliest_return"),
    F.max("rtn_dt").alias("latest_return"),
    F.countDistinct(F.coalesce("raw_min", F.lit("<NULL>"))).alias("minute_versions"),
    F.countDistinct(F.coalesce("raw_dst", F.lit("<NULL>"))).alias("distance_versions"),
))
collisions = groups.filter(F.col("copies") > 1).cache()
collision_keys = collisions.count()
conflicts = collisions.filter(
    (F.col("identities") != 1)
    | ((F.col("return_versions") > 1)
       & ((F.col("return_present") != F.col("copies"))
          | ((F.col("latest_return").cast("long")
              - F.col("earliest_return").cast("long")) > 1)))
)
unmergeable_keys = conflicts.count()
if unmergeable_keys:
    print(f"unmergeable_keys={unmergeable_keys}")
    print("UNMERGEABLE GROUPS (first 30 keys):")
    conflicts.select(*key, "copies", "identities", "return_versions",
                     "earliest_return", "latest_return").orderBy(*key).show(30, truncate=False)
    print("UNMERGEABLE SOURCE ROWS (first 30 keys, up to 100 rows):")
    sample_keys = conflicts.select(*key).orderBy(*key).limit(30)
    (scoped.join(F.broadcast(sample_keys), key, "inner")
     .select(*key, *identity, "rtn_dt", "raw_min", "raw_dst")
     .orderBy(*key, "rtn_dt")
     .show(100, truncate=False))
rejected_rows = conflicts.agg(F.sum("copies")).first()[0] or 0
valid_groups = groups.join(conflicts.select(*key), key, "left_anti").cache()
valid_scoped = scoped.join(conflicts.select(*key), key, "left_anti")
merged_rows = valid_groups.filter(F.col("copies") > 1).agg(F.sum(F.col("copies") - 1)).first()[0] or 0
return_time_conflicts = collisions.filter(F.col("return_versions") > 1).count()
print(f"collision_keys={collision_keys}, return_time_conflicts={return_time_conflicts}, "
      f"merged_rows={merged_rows}, unmergeable_keys={unmergeable_keys}, rejected_rows={rejected_rows}")

seconds = F.col("rtn_dt").cast("long") - F.col("rent_dt").cast("long")
original_min = F.when(F.col("raw_min").rlike(r"^\d+$"), F.col("raw_min").cast("int"))
original_dst = F.col("raw_dst").cast("double")
both_ST = F.col("rent_station_id").isNotNull() & F.col("return_station_id").isNotNull()
same_station = (F.when(both_ST, F.col("rent_station_id") == F.col("return_station_id"))
                .otherwise(F.col("start_number").isNotNull()
                           & F.col("end_number").isNotNull()
                           & (F.col("start_number") == F.col("end_number"))))
result_rows = (valid_scoped.withColumn("elapsed", seconds)
          .withColumn("minutes", original_min)
          .withColumn("distance", original_dst)
          .select(
              "bike_id", "rent_dt", "rent_id", "rent_nm",
              F.when((F.col("elapsed") >= 0), F.col("rtn_dt")).alias("rtn_dt"),
              "rtn_id", "rtn_nm",
              F.when(F.col("elapsed").isNull() | (F.col("elapsed") < 0)
                     | (F.col("elapsed") > 86400), F.lit(None).cast("int"))
               .when((F.col("elapsed") >= 60) & (F.col("minutes") == 0)
                     | ((F.col("minutes") > 0) & (F.abs(F.col("minutes") * 60 - F.col("elapsed")) >= 300)),
                     F.floor(F.col("elapsed") / 60).cast("int"))
               .otherwise(F.col("minutes")).alias("use_min"),
              F.when(F.col("distance") < 0, F.lit(None).cast("double"))
               .when((F.col("distance") == 0) & ~same_station, F.lit(None).cast("double"))
               .otherwise(F.col("distance")).alias("use_dst"),
              "rent_station_id", "return_station_id",
              F.to_date("rent_dt").alias("dt")))

# Time conflicts use elapsed seconds when valid; distance conflicts become NULL.
# The remaining identical fields have already passed the identity check.
with_groups = result_rows.join(valid_groups.select(*key, "minute_versions", "distance_versions", "return_versions"), key)
elapsed_minutes = F.floor((F.col("rtn_dt").cast("long") - F.col("rent_dt").cast("long")) / 60).cast("int")
result = (with_groups.groupBy(*key).agg(
    *[F.first(c, ignorenulls=True).alias(c) for c in
      ("rent_id", "rent_nm", "rtn_id", "rtn_nm", "rent_station_id", "return_station_id", "dt")],
    F.min("rtn_dt").alias("rtn_dt"),
    F.max("minute_versions").alias("minute_versions"),
    F.max("distance_versions").alias("distance_versions"),
    F.max("return_versions").alias("return_versions"),
    F.first("use_min", ignorenulls=True).alias("single_min"),
    F.first("use_dst", ignorenulls=True).alias("single_dst"),
).select(
    "bike_id", "rent_dt", "rent_id", "rent_nm", "rtn_dt", "rtn_id", "rtn_nm",
    F.when((F.col("minute_versions") > 1) | (F.col("return_versions") > 1),
           F.when(elapsed_minutes.between(0, 1440), elapsed_minutes))
     .otherwise(F.col("single_min")).alias("use_min"),
    F.when(F.col("distance_versions") > 1, F.lit(None).cast("double"))
     .otherwise(F.col("single_dst")).alias("use_dst"),
    "rent_station_id", "return_station_id", "dt",
))

output_count = result.count()
print(f"bad_keys={bad_keys}, out_of_period={out_of_period}, outside_seoul={outside_count}, output={output_count}")
if output_count == 0:
    raise ValueError("No rows survived cleaning")
if input_count != ((input_count - unique_count) + bad_keys + out_of_period
                   + outside_count + merged_rows + rejected_rows + output_count):
    raise ValueError("Row reconciliation failed")
if result.filter(F.date_format("dt", "yyyy-MM-dd") != F.lit(day)).limit(1).count():
    raise ValueError("Input day and output partition disagree")

# Never silently replace a published partition. Rebuilds need an explicit promotion workflow.
path = spark._jvm.org.apache.hadoop.fs.Path(destination)
fs = path.getFileSystem(spark._jsc.hadoopConfiguration())
if fs.exists(path):
    raise ValueError(f"Output already exists: {destination}")
if rejected_rows:
    # Keep all ambiguous source rows for review; never select an arbitrary return station.
    quarantine = f"s3://gongcha-dev-analytics-786221173318/cleaned/rent/_rejects/dt={day}/"
    rejected = (scoped.join(conflicts.select(*key), key, "inner")
                .select("bike_id", "rent_dt", "rent_id", "rent_nm", "rtn_dt",
                        "rtn_id", "rtn_nm", "rent_station_id", "return_station_id",
                        "raw_min", "raw_dst"))
    rejected.write.mode("overwrite").parquet(quarantine)
    print(f"quarantined={quarantine}, rows={rejected_rows}")
result.drop("dt").write.mode("errorifexists").parquet(destination)
print(f"published={destination}, rows={output_count}")
