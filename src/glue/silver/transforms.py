"""Pure Spark transformations from the team's Notion specs (no AWS side effects)."""
from functools import reduce
from pyspark.sql import functions as F, types as T


def standardize(df):
    names = [c.lower() for c in df.columns]
    if len(names) != len(set(names)):
        raise ValueError("Case-insensitive duplicate columns")
    return df.toDF(*names)


def require(df, names):
    missing = set(names) - set(df.columns)
    if missing:
        raise ValueError(f"Missing source columns: {sorted(missing)}; no values invented")


def text(name):
    value = F.trim(F.col(name).cast("string"))
    return F.when(value != "", value)


def number(name):
    value = F.expr(f"try_cast(`{name}` as double)")
    return F.when(~F.isnan(value) & (F.abs(value) != F.lit(float("inf"))), value)


def integer(name, kind="bigint"):
    value = F.expr(f"try_cast(`{name}` as decimal(38,10))")
    maximum = 2147483647 if kind == "int" else 9223372036854775807
    return F.when((value >= 0) & (value <= F.lit(maximum)) & (value == F.floor(value)),
                  value.cast(kind))


def fail_if(df, condition, message):
    if df.filter(condition).limit(1).count():
        raise ValueError(message)


def unique(df, keys):
    fail_if(df, reduce(lambda a, b: a | b, [F.col(k).isNull() for k in keys]),
            f"NULL key: {keys}")
    if df.groupBy(*keys).count().filter("count > 1").limit(1).count():
        raise ValueError(f"Conflicting duplicate key: {keys}")


def stock_hourly(raw, station):
    raw, station = standardize(raw), standardize(station)
    require(raw, ["stationid", "stationdt", "parkingbiketotcnt", "racktotcnt",
                  "stationname", "stationlatitude", "stationlongitude"])
    require(station, ["rent_id", "sta_add1"])
    reference = station.select(text("rent_id").alias("station_id"),
                               text("sta_add1").alias("address")).dropDuplicates()
    unique(reference, ["station_id"])
    df = raw.select(text("stationid").alias("station_id"),
        F.to_timestamp(text("stationdt"), "yyyyMMddHH").alias("obs_ts"),
        integer("parkingbiketotcnt", "int").alias("bike_count"),
        integer("racktotcnt", "int").alias("rack_count"),
        text("stationname").alias("station_name"),
        number("stationlatitude").alias("latitude"),
        number("stationlongitude").alias("longitude"), F.col("dt").alias("input_dt"))
    unique(df, ["station_id", "obs_ts"])
    source_rows = df.count()
    hours = {row[0] for row in df.select(F.hour("obs_ts")).distinct().collect()}
    missing_hours = sorted(set(range(24)) - hours)
    if not 70000 <= source_rows <= 85000:
        print(f"WARNING stock_hourly input_rows={source_rows}", flush=True)
    if missing_hours:
        print(f"WARNING stock_hourly missing_hours={missing_hours}", flush=True)
    fail_if(df, F.col("bike_count").isNull() | F.col("rack_count").isNull(), "Invalid stock counts")
    fail_if(df, F.to_date("obs_ts") != F.to_date("input_dt"), "Stock file date mismatch")
    df = df.filter(F.col("obs_ts") >= F.lit("2023-07-01"))
    df = df.join(F.broadcast(reference), "station_id", "left")
    # Spec requires confirmed Seoul membership. Unknown membership stops publication.
    fail_if(df, F.col("address").isNull() & ~F.col("station_id").isin("ST-3190", "ST-3191"),
            "Stock region unconfirmed: station mapping required")
    df = df.filter(F.col("address").rlike(r"^서울(특별시)?(\s|$)")
                   | F.col("station_id").isin("ST-3190", "ST-3191"))
    output_rows = df.count()
    if source_rows != output_rows:
        print(f"WARNING stock_hourly removed_rows={source_rows-output_rows} input_rows={source_rows}", flush=True)
    zeros = (F.col("latitude") == 0) & (F.col("longitude") == 0)
    return df.select("station_id", "obs_ts", "bike_count", "rack_count", "station_name",
        F.when(~zeros, F.col("latitude")).alias("latitude"),
        F.when(~zeros, F.col("longitude")).alias("longitude"),
        (F.col("bike_count") > F.col("rack_count")).alias("over_capacity"),
        F.to_date("obs_ts").alias("dt"))


WORK_VALUES = ["tot_wrc_popltn_co", "ml_wrc_popltn_co", "fml_wrc_popltn_co"] + [
    f"{prefix}_{age}_wrc_popltn_co" for prefix in ("agrde", "mag", "fag")
    for age in ("10", "20", "30", "40", "50", "60_above")]


def work(raw):
    raw = standardize(raw)
    require(raw, ["stdr_yyqu_cd", "adstrd_cd", "adstrd_cd_nm", *WORK_VALUES])
    df = raw.select(text("stdr_yyqu_cd").alias("stdr_yyqu_cd"),
                    text("adstrd_cd").alias("adstrd_cd"),
                    text("adstrd_cd_nm").alias("adstrd_cd_nm"),
                    *[integer(c).alias(c) for c in WORK_VALUES])
    df = df.filter(F.col("stdr_yyqu_cd").rlike(r"^[0-9]{4}[1-4]$")
                    & F.col("adstrd_cd").rlike(r"^[0-9]{8}$"))
    df = df.filter((F.col("stdr_yyqu_cd") >= "20233") & F.col("adstrd_cd").startswith("11"))
    df = df.withColumn("adstrd_cd_nm", F.when(F.col("adstrd_cd") == "11620685", "관악구_신사동")
        .when(F.col("adstrd_cd") == "11680510", "강남구_신사동").otherwise(F.col("adstrd_cd_nm")))
    df = df.dropDuplicates()
    unique(df, ["stdr_yyqu_cd", "adstrd_cd"])
    return df


HOURS = [f"hr_{h}_get_{direction}_nope" for direction in ("on", "off") for h in range(24)]


def metro(raw, master, mapping):
    raw, master = standardize(raw), standardize(master)
    require(raw, ["use_mm", "sbwy_rout_ln_nm", "sttn", "job_ymd", *HOURS])
    require(master, ["route", "bldn_nm", "bldn_id", "lat", "lot"])
    raw = raw.select("use_mm", "sbwy_rout_ln_nm", "sttn", "job_ymd", *HOURS).dropDuplicates()
    df = raw.select(*[text(c).alias(c) for c in ("use_mm", "sbwy_rout_ln_nm", "sttn", "job_ymd")],
                    *[number(c).alias(c) for c in HOURS]).filter(F.col("use_mm").isNotNull()).dropDuplicates()
    fail_if(df, ~F.col("use_mm").rlike(r"^[0-9]{4}(0[1-9]|1[0-2])$"), "Invalid metro month")
    fail_if(df, reduce(lambda a,b:a|b,[F.col(c).isNull() | (F.col(c)<0) for c in HOURS]),
            "Invalid metro passenger count")
    # Different raw values for the same original key are not safe to sum.
    unique(df, ["use_mm", "sbwy_rout_ln_nm", "sttn"])
    map_df = raw.sparkSession.createDataFrame([(x["from"][0],x["from"][1],x["to"][0],x["to"][1])
        for x in mapping], "src_route string, src_station string, dst_route string, dst_station string")
    df = df.join(F.broadcast(map_df), (F.col("sbwy_rout_ln_nm")==F.col("src_route"))
                  & (F.col("sttn")==F.col("src_station")), "inner")
    df = df.groupBy("use_mm", "dst_route", "dst_station").agg(
        *[F.sum(F.round(c).cast("bigint")).alias(c) for c in HOURS],
        F.max("job_ymd").alias("job_ymd"),
        F.concat_ws(", ", F.sort_array(F.collect_set(F.concat_ws(":", "src_route", "src_station")))).alias("src_names"))
    df = df.withColumnRenamed("dst_route","sbwy_rout_ln_nm").withColumnRenamed("dst_station","sttn")
    target = ((F.col("sttn")=="노원") & F.col("sbwy_rout_ln_nm").isin("4호선","7호선")
              & F.col("use_mm").between("202312","202408"))
    df = df.withColumn("nowon_imputed", target)
    keys = ["use_mm","sbwy_rout_ln_nm","sttn"]
    for label, shift in (("before", 12), ("after", -12)):
        ref = df.select(F.date_format(F.add_months(F.to_date(F.concat(F.col("use_mm"),F.lit("01")),"yyyyMMdd"),shift),"yyyyMM").alias("use_mm"),
                        "sbwy_rout_ln_nm","sttn",*[F.col(c).alias(f"{label}_{c}") for c in HOURS])
        df = df.join(ref, keys, "left")
    fail_if(df, F.col("nowon_imputed") & reduce(lambda a,b:a|b,
        [F.col(f"{s}_{c}").isNull() for s in ("before","after") for c in HOURS]),
        "Nowon imputation needs previous and following year observations")
    for c in HOURS:
        df=df.withColumn(c,F.when(F.col("nowon_imputed"),F.round((F.col(f"before_{c}")+F.col(f"after_{c}"))/2).cast("bigint")).otherwise(F.col(c)))
    small=[("3호선","충무로"),("6호선","신내"),("6호선","연신내"),("분당선","복정"),("경원선","옥수")]
    flag=reduce(lambda a,b:a|b,[(F.col("sbwy_rout_ln_nm")==r)&(F.col("sttn")==s) for r,s in small])
    df=df.filter(F.col("use_mm")>="202307").withColumn("transfer_small",flag)
    required_pairs=map_df.select(F.col("dst_route").alias("route"),F.col("dst_station").alias("bldn_nm")).distinct()
    coords=master.select(*[text(c).alias(c) for c in ("route","bldn_nm","bldn_id")],number("lat").alias("lat"),number("lot").alias("lot"))
    coords=coords.join(required_pairs,["route","bldn_nm"],"inner")
    unique(coords,["route","bldn_nm"])
    fail_if(coords,F.col("bldn_id").isNull()|F.col("lat").isNull()|F.col("lot").isNull()
            |~F.col("lat").between(37.41,37.72)|~F.col("lot").between(126.76,127.19),"Invalid metro coordinates")
    coords=coords.select(F.col("route").alias("sbwy_rout_ln_nm"),F.col("bldn_nm").alias("sttn"),"bldn_id","lat","lot")
    df=df.join(F.broadcast(coords),["sbwy_rout_ln_nm","sttn"],"left")
    fail_if(df,F.col("bldn_id").isNull(),"Metro coordinate join incomplete: refresh approved map")
    return df.select(*keys,*HOURS,"job_ymd","src_names","transfer_small","nowon_imputed","bldn_id","lat","lot",
                     F.concat_ws("-",F.substring("use_mm",1,4),F.substring("use_mm",5,2)).alias("ym"))


def bus(raw, locations, in_seoul, first_month="2023-07", last_month=None):
    raw,locations=standardize(raw),standardize(locations)
    originals=[f"hr_{h}_get_{s}_{'nope' if h==1 else 'tnope'}" for s in ("on","off") for h in range(24)]
    require(raw,["use_ym","stops_id","sbwy_stns_nm",*originals])
    require(locations,["stops_no","stops_nm","xcrd","ycrd"])
    df=raw.select(text("use_ym").alias("month_raw"),text("stops_id").alias("stops_id"),
                  text("sbwy_stns_nm").alias("raw_name"),*[number(src).cast("bigint").alias(dst) for src,dst in zip(originals,HOURS)])
    df=df.withColumn("ym",F.regexp_replace("month_raw",r"^(\d{4})(\d{2})$",r"$1-$2"))
    fail_if(df,F.col("ym").isNull()|~F.col("ym").rlike(r"^\d{4}-(0[1-9]|1[0-2])$"),"Invalid bus month")
    df=df.filter(F.col("ym")>=first_month)
    if last_month is not None: df=df.filter(F.col("ym")<=last_month)
    months=[r[0] for r in df.select("ym").distinct().collect()]
    if not months: raise ValueError("No bus months")
    from datetime import date
    end=date.fromisoformat((last_month or max(months))+"-01");start=date.fromisoformat(first_month+"-01")
    expected=(end.year-start.year)*12+end.month-start.month+1
    if len(months)!=expected: raise ValueError("Bus needs every month in the entire selected period")
    virtual=df.filter(F.col("raw_name").rlike(r"\([^()]*가상[^()]*\)\(\d{5}\)$")).select("stops_id").distinct()
    df=df.filter(F.col("stops_id").isNotNull()&(F.col("stops_id")!="~")).join(virtual,"stops_id","left_anti")
    fail_if(df,reduce(lambda a,b:a|b,[F.col(c)<0 for c in HOURS]),"Negative bus passengers")
    summed=df.groupBy("ym","stops_id").agg(*[F.sum(c).alias(c) for c in HOURS])
    eligible=summed.groupBy("stops_id").agg(F.countDistinct("ym").alias("months")).filter(F.col("months")==expected).select("stops_id")
    coords=locations.select(text("stops_no").alias("stops_id"),text("stops_nm").alias("stops_nm"),
                            number("ycrd").alias("lat"),number("xcrd").alias("lot"))
    unique(coords,["stops_id"])
    fail_if(coords,F.col("stops_nm").isNull()|F.col("lat").isNull()|F.col("lot").isNull()
             |~F.col("lat").between(37.3,37.8)|~F.col("lot").between(126.7,127.3),"Invalid bus coordinates")
    coords=coords.filter(in_seoul(F.col("lot"),F.col("lat")))
    df=summed.join(eligible,"stops_id").join(F.broadcast(coords),"stops_id")
    return df.select(F.to_date(F.concat(F.col("ym"),F.lit("-01"))).alias("use_month"),"stops_id","stops_nm","lat","lot",*HOURS,"ym")


SEOUL_AWS=[str(i) for i in range(400,420)]+["421","423","424","425","509","510","889"]


def aws_weather(raw, locations, schedules=None):
    raw, locations = standardize(raw), standardize(locations)
    values = ("ta_day", "ta_max", "ta_min", "ws_day", "ws_ins_max", "rn_day")
    require(raw, ["ym", "stn_id", "stn_ko", "tm", *values])
    require(locations, ["ym", "stn_id", "lat", "lon", "tm", "inf"])

    day = text("tm")
    rows = raw.select(
        "ym", text("stn_id").alias("stn_id"), text("stn_ko").alias("stn_ko"),
        F.when(day.rlike(r"^[0-9]{1,2}$"), F.lpad(day, 2, "0")).alias("tm"),
        *[text(c).alias(c) for c in values],
    ).withColumn("obs_date", F.expr("try_cast(concat(ym, '-', tm) as date)"))
    valid_key = F.col("obs_date").isNotNull() & F.col("stn_id").isNotNull()
    in_scope = F.col("stn_id").isin(SEOUL_AWS) & (F.col("obs_date") >= "2023-07-01")
    classified = rows.withColumn("excluded", F.when(~valid_key, "invalid_key")
                                 .when(~in_scope, "outside_scope"))
    eligible = classified.filter(F.col("excluded").isNull()).drop("excluded")

    coords = locations.filter(text("inf") == "AWS").select(
        "ym", text("stn_id").alias("stn_id"), number("lat").alias("latitude"),
        number("lon").alias("longitude"), text("tm").alias("snapshot_tm"),
    ).filter(F.col("stn_id").isin(SEOUL_AWS))
    unique(coords, ["ym", "stn_id"])
    expected_tm = F.concat(F.regexp_replace("ym", "-", ""), F.lit("010900"))
    fail_if(coords, ~F.col("snapshot_tm").eqNullSafe(expected_tm),
            "Weather spec conflict: expected month-first 09:00 coordinates")
    invalid_coord = (F.col("latitude").isNull() | F.col("longitude").isNull()
                     | ~F.col("latitude").between(37.3, 37.8)
                     | ~F.col("longitude").between(126.7, 127.3))
    fail_if(coords, invalid_coord, "Invalid weather station coordinates")
    coverage = {row.ym: row["count"] for row in coords.groupBy("ym").count().collect()}
    input_months = [row.ym for row in raw.select("ym").distinct().collect()]
    for month in input_months:
        if coverage.get(month) != len(SEOUL_AWS):
            raise ValueError(f"Weather coordinate coverage incomplete: {month}")
    for row in coords.groupBy("ym", "latitude", "longitude").count().filter("count > 1").collect():
        print(f"WARNING shared AWS coordinates: {row.asDict()}", flush=True)

    joined = eligible.join(F.broadcast(coords.drop("snapshot_tm")), ["ym", "stn_id"], "left")
    fail_if(joined, invalid_coord, "Weather coordinate join failed")
    source_missing = reduce(
        lambda a, b: a & b,
        [F.col(c).isNull() | F.lower(F.col(c)).isin("null", "x") for c in values],
    )
    converted = joined.withColumn("source_missing", source_missing)
    for column in values:
        converted = converted.withColumn(column, number(column))
    has_value = reduce(lambda a, b: a | b, [F.col(c).isNotNull() for c in values])
    converted = converted.withColumn(
        "excluded", F.when(F.col("source_missing"), "all_source_values_missing")
        .when(~has_value, "no_valid_numeric_value"),
    )
    weather_exclusions = converted.filter(F.col("excluded").isNotNull())
    kept = converted.filter(F.col("excluded").isNull()).select(
        "stn_id", "stn_ko", "tm", *values, "ym", "obs_date", "latitude", "longitude"
    )
    duplicates = {
        row.ym: row["extra"]
        for row in kept.groupBy(*kept.columns).count().filter("count > 1")
        .groupBy("ym").agg(F.sum(F.col("count") - 1).alias("extra")).collect()
    }
    result = kept.dropDuplicates()
    unique(result, ["stn_id", "obs_date"])

    input_counts = {}
    for row in classified.groupBy("ym", "excluded").count().collect():
        input_counts.setdefault(row.ym, {})[row.excluded] = row["count"]
    weather_counts = {}
    for row in weather_exclusions.groupBy("ym", "excluded").count().collect():
        weather_counts.setdefault(row.ym, {})[row.excluded] = row["count"]
    eligible_counts = {row.ym: row["count"] for row in eligible.groupBy("ym").count().collect()}
    joined_counts = {row.ym: row["count"] for row in joined.groupBy("ym").count().collect()}
    output_counts = {row.ym: row["count"] for row in result.groupBy("ym").count().collect()}
    if eligible_counts != joined_counts:
        raise ValueError("Weather coordinate join changed row counts")
    for month, counts in input_counts.items():
        output = output_counts.get(month, 0)
        excluded = {reason: count for reason, count in counts.items() if reason is not None}
        excluded.update(weather_counts.get(month, {}))
        if month in duplicates:
            excluded["duplicates"] = duplicates[month]
        if sum(counts.values()) - sum(excluded.values()) != output:
            raise ValueError(f"Weather row count mismatch for {month}")
        if excluded:
            print(f"WARNING {month} weather exclusions={excluded}; "
                  f"rate={sum(excluded.values()) / sum(counts.values()):.3%}", flush=True)

    from calendar import monthrange
    observed = {}
    for row in eligible.select("ym", "stn_id", "tm").distinct().collect():
        observed.setdefault(row.ym, set()).add((row.stn_id, row.tm))
    schedules = schedules or {}
    for month in input_months:
        year, month_number = map(int, month.split("-"))
        status = schedules.get(month, {})
        if "requested_station_ids" in status and "unpublished_station_ids" in status:
            requested = set(map(str, status["requested_station_ids"]))
            unpublished = set(map(str, status["unpublished_station_ids"]))
            expected_stations = (requested - unpublished).intersection(SEOUL_AWS)
        else:
            expected_stations = set(SEOUL_AWS)
            print(f"WARNING {month} collection scope unavailable; using the specification station list",
                  flush=True)
        expected = {(code, f"{day:02d}") for code in expected_stations
                    for day in range(1, monthrange(year, month_number)[1] + 1)}
        missing = sorted(expected.difference(observed.get(month, set())))
        if missing:
            print(f"WARNING {month} missing AWS station-days={len(missing)}; pairs={missing}", flush=True)
    return result
