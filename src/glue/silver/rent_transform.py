"""Rent cleansing extracted from the validated standalone Glue job.

This function returns data and rejected rows. Publication is handled by batch.py.

Distance policy: NULL negative/non-finite values, >=50 km, invalid or >24 h
elapsed durations for positive trips, >30 km/h from exact elapsed seconds,
untrusted sub-meter inter-station values, and values at least 100 m and 20%
shorter than a >200 m straight-line distance. Geometry is checked only when
both RENT_NO and ST code resolve to the same unambiguous station coordinates.
No geographic region filter is applied.
"""
from pyspark.sql import functions as F


MAX_DISTANCE_M = 50_000
MAX_SPEED_KMH = 30
MIN_STRAIGHT_DISTANCE_M = 200
MIN_DISTANCE_RATIO = 0.8
MIN_STRAIGHT_GAP_M = 100


def transform_rent(spark, inputs, day, snapshot):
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


    raw = spark.read.option("mode", "FAILFAST").json(inputs.record(inputs.bucket, f"raw/batch/rent/dt={day}/data.jsonl.gz")).cache()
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
    stations = spark.read.option("mode", "FAILFAST").json(inputs.record(inputs.bucket, f"raw/batch/station/snapshot={snapshot}/data.jsonl.gz"))
    if "RENT_NO" not in stations.columns or "STA_ADD1" not in stations.columns:
        raise ValueError("Station snapshot needs RENT_NO and STA_ADD1")
    has_station_code = "RENT_ID" in stations.columns
    print(f"station_snapshot={snapshot}, station_has_ST_code={has_station_code}")
    # Historical snapshots may have numeric RENT_NO but no ST code (RENT_ID).
    code_value = clean("RENT_ID") if has_station_code else F.lit(None).cast("string")
    station_codes = (stations.select(code_value.alias("code"),
                                     clean("STA_ADD1").alias("address"),
                                     F.col("STA_LAT").cast("double").alias("lat"),
                                     F.col("STA_LONG").cast("double").alias("lon"))
                     .filter(F.col("code").isNotNull())
                     .groupBy("code").agg(F.countDistinct("address").alias("n"),
                                          F.countDistinct("lat").alias("lat_n"),
                                          F.countDistinct("lon").alias("lon_n"),
                                          F.max("address").alias("address"),
                                          F.max("lat").alias("lat"),
                                          F.max("lon").alias("lon"))
                     .filter((F.col("n") == 1) & (F.col("lat_n") == 1) & (F.col("lon_n") == 1))
                     .select("code", "address", "lat", "lon"))
    number_codes = (stations.select(clean("RENT_NO").alias("number"),
                                    code_value.alias("code"),
                                    clean("STA_ADD1").alias("address"),
                                    F.col("STA_LAT").cast("double").alias("lat"),
                                    F.col("STA_LONG").cast("double").alias("lon"))
                    .filter(F.col("number").isNotNull())
                    .groupBy("number").agg(F.countDistinct("code").alias("n"),
                                           F.countDistinct("address").alias("address_n"),
                                           F.countDistinct("lat").alias("lat_n"),
                                           F.countDistinct("lon").alias("lon_n"),
                                           F.max("code").alias("code"),
                                           F.max("address").alias("address"),
                                           F.max("lat").alias("lat"),
                                           F.max("lon").alias("lon"))
                    .filter((F.col("n") <= 1) & (F.col("address_n") == 1)
                            & (F.col("lat_n") == 1) & (F.col("lon_n") == 1))
                    .select("number", "code", "address", "lat", "lon"))

    joined = period
    for side, code_col, number_col in (("start", "rent_station_id", "rent_id"),
                                       ("end", "return_station_id", "rtn_id")):
        by_code = station_codes.select(F.col("code").alias(f"{side}_key"),
                                       F.col("address").alias(f"{side}_address_code"),
                                       F.col("lat").alias(f"{side}_lat_code"),
                                       F.col("lon").alias(f"{side}_lon_code"))
        by_number = number_codes.select(F.col("number").alias(f"{side}_number"),
                                        F.col("code").alias(f"{side}_number_code"),
                                        F.col("address").alias(f"{side}_address_number"),
                                        F.col("lat").alias(f"{side}_lat_number"),
                                        F.col("lon").alias(f"{side}_lon_number"))
        joined = (joined.join(F.broadcast(by_code), F.col(code_col) == F.col(f"{side}_key"), "left")
                  .join(F.broadcast(by_number), F.col(number_col) == F.col(f"{side}_number"), "left")
                  .withColumn(f"{side}_ids_match",
                              F.col(f"{side}_key").isNotNull()
                              & (F.col(f"{side}_key") == F.col(f"{side}_number_code")))
                  .withColumn(f"{side}_address", F.when(F.col(f"{side}_ids_match"),
                              F.coalesce(F.col(f"{side}_address_code"), F.col(f"{side}_address_number"))))
                  .withColumn(f"{side}_lat", F.when(F.col(f"{side}_ids_match"),
                              F.coalesce(F.col(f"{side}_lat_code"), F.col(f"{side}_lat_number"))))
                  .withColumn(f"{side}_lon", F.when(F.col(f"{side}_ids_match"),
                              F.coalesce(F.col(f"{side}_lon_code"), F.col(f"{side}_lon_number")))))

    # All source rent records are in scope regardless of station address.
    # Station reference is used only to decide whether a 0 m trip can be trusted.
    scoped = joined.cache()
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
    same_station = (F.col("rent_station_id").isNotNull()
                    & F.col("return_station_id").isNotNull()
                    & (F.col("rent_station_id") == F.col("return_station_id"))
                    & (F.col("rent_id") == F.col("rtn_id")))
    result_rows = (valid_scoped.withColumn("elapsed", seconds)
              .withColumn("minutes", original_min)
              .withColumn("distance", original_dst)
              .withColumn("start_lat", F.col("start_lat"))
              .withColumn("start_lon", F.col("start_lon"))
              .withColumn("end_lat", F.col("end_lat"))
              .withColumn("end_lon", F.col("end_lon"))
              .select(
                  "bike_id", "rent_dt", "rent_id", "rent_nm",
                  F.when((F.col("elapsed") >= 0), F.col("rtn_dt")).alias("rtn_dt"),
                  "rtn_id", "rtn_nm",
                  "start_lat", "start_lon", "end_lat", "end_lon",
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
          ("rent_id", "rent_nm", "rtn_id", "rtn_nm", "rent_station_id", "return_station_id", "dt",
           "start_lat", "start_lon", "end_lat", "end_lon")],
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
        "start_lat", "start_lon", "end_lat", "end_lon",
    ))

    # Apply distance checks after merging: the selected return timestamp may change
    # the implied speed, and a conflicting source distance is already NULL here.
    elapsed_seconds = F.col("rtn_dt").cast("long") - F.col("rent_dt").cast("long")
    positive_distance = F.col("use_dst") > 0
    bad_duration_for_distance = elapsed_seconds.isNull() | (elapsed_seconds <= 0) | (elapsed_seconds > 86400)
    too_far = F.col("use_dst") >= MAX_DISTANCE_M
    straight_distance_m = F.when(
        F.col("start_lat").between(30, 45) & F.col("end_lat").between(30, 45)
        & F.col("start_lon").between(120, 135) & F.col("end_lon").between(120, 135),
        F.lit(12742000) * F.asin(F.sqrt(
            F.pow(F.sin(F.radians(F.col("end_lat") - F.col("start_lat")) / 2), 2)
            + F.cos(F.radians(F.col("start_lat"))) * F.cos(F.radians(F.col("end_lat")))
            * F.pow(F.sin(F.radians(F.col("end_lon") - F.col("start_lon")) / 2), 2)
        ))
    )
    too_short_vs_straight = (
        (straight_distance_m > MIN_STRAIGHT_DISTANCE_M)
        & (F.col("use_dst") + MIN_STRAIGHT_GAP_M < straight_distance_m)
        & (F.col("use_dst") < straight_distance_m * MIN_DISTANCE_RATIO)
    )
    submeter_between_stations = (
        (F.col("use_dst") > 0) & (F.col("use_dst") < 1)
        & F.col("rent_station_id").isNotNull()
        & F.col("return_station_id").isNotNull()
        & (F.col("rent_station_id") != F.col("return_station_id"))
    )
    too_fast = positive_distance & (elapsed_seconds > 0) & (elapsed_seconds <= 86400) & (
        F.col("use_dst") * F.lit(3.6) > F.lit(MAX_SPEED_KMH) * elapsed_seconds
    )
    invalid_numeric_distance = F.isnan("use_dst") | (F.abs(F.col("use_dst")) == F.lit(float("inf")))
    result = (result.withColumn("distance_bad_duration", positive_distance & bad_duration_for_distance)
              .withColumn("distance_too_far", too_far)
              .withColumn("distance_too_short_vs_straight", too_short_vs_straight)
              .withColumn("distance_submeter_between_stations", submeter_between_stations)
              .withColumn("distance_too_fast", too_fast)
              .withColumn("distance_invalid_numeric", invalid_numeric_distance))
    distance_metrics = result.agg(
        F.sum(F.col("distance_bad_duration").cast("long")).alias("bad_duration"),
        F.sum(F.col("distance_too_far").cast("long")).alias("ge_50km"),
        F.sum(F.col("distance_too_short_vs_straight").cast("long")).alias("short_vs_straight"),
        F.sum(F.col("distance_submeter_between_stations").cast("long")).alias("submeter_between_stations"),
        F.sum(F.col("distance_too_fast").cast("long")).alias("gt_30kmh"),
        F.sum(F.col("distance_invalid_numeric").cast("long")).alias("nonfinite"),
    ).first().asDict()
    result = result.withColumn(
        "use_dst",
        F.when(F.col("distance_bad_duration") | F.col("distance_too_far")
               | F.col("distance_too_short_vs_straight")
               | F.col("distance_submeter_between_stations")
               | F.col("distance_too_fast")
               | F.col("distance_invalid_numeric"),
               F.lit(None).cast("double")).otherwise(F.col("use_dst")),
    ).drop("distance_bad_duration", "distance_too_far", "distance_too_short_vs_straight",
           "distance_submeter_between_stations",
           "distance_too_fast", "distance_invalid_numeric",
           "start_lat", "start_lon", "end_lat", "end_lon")

    output_count = result.count()
    print(f"bad_keys={bad_keys}, out_of_period={out_of_period}, output={output_count}")
    if output_count == 0:
        raise ValueError("No rows survived cleaning")
    if input_count != ((input_count - unique_count) + bad_keys + out_of_period
                       + merged_rows + rejected_rows + output_count):
        raise ValueError("Row reconciliation failed")
    if result.filter(F.date_format("dt", "yyyy-MM-dd") != F.lit(day)).limit(1).count():
        raise ValueError("Input day and output partition disagree")
    final_seconds = F.col("rtn_dt").cast("long") - F.col("rent_dt").cast("long")
    final_straight = F.when(
        F.col("start_lat").between(30, 45) & F.col("end_lat").between(30, 45)
        & F.col("start_lon").between(120, 135) & F.col("end_lon").between(120, 135),
        F.lit(12742000) * F.asin(F.sqrt(
            F.pow(F.sin(F.radians(F.col("end_lat") - F.col("start_lat")) / 2), 2)
            + F.cos(F.radians(F.col("start_lat"))) * F.cos(F.radians(F.col("end_lat")))
            * F.pow(F.sin(F.radians(F.col("end_lon") - F.col("start_lon")) / 2), 2)
        ))
    )
    final_too_short = ((final_straight > MIN_STRAIGHT_DISTANCE_M)
                       & (F.col("use_dst") + MIN_STRAIGHT_GAP_M < final_straight)
                       & (F.col("use_dst") < final_straight * MIN_DISTANCE_RATIO))
    if result.filter(
        (F.col("use_dst") >= MAX_DISTANCE_M)
        | ((F.col("use_dst") > 0) & (final_seconds.isNull() | (final_seconds <= 0)
                                     | (final_seconds > 86400)))
        | ((F.col("use_dst") > 0) & (final_seconds > 0) & (final_seconds <= 86400)
           & (F.col("use_dst") * F.lit(3.6) > F.lit(MAX_SPEED_KMH) * final_seconds))
        | final_too_short
        | ((F.col("use_dst") > 0) & (F.col("use_dst") < 1)
           & F.col("rent_station_id").isNotNull() & F.col("return_station_id").isNotNull()
           & (F.col("rent_station_id") != F.col("return_station_id")))
        | F.isnan("use_dst") | (F.abs(F.col("use_dst")) == F.lit(float("inf")))
    ).limit(1).count():
        raise ValueError("Invalid distance survived Silver quality rules")

    rejects = (scoped.join(conflicts.select(*key), key, "inner")
               .select("bike_id", "rent_dt", "rent_id", "rent_nm", "rtn_dt",
                       "rtn_id", "rtn_nm", "rent_station_id", "return_station_id",
                       "raw_min", "raw_dst")) if rejected_rows else None
    return result, rejects, {"input": input_count, "output": output_count,
                            "exact_duplicates": input_count - unique_count,
                            "merged_rows": merged_rows, "rejected_rows": rejected_rows,
                            "station_snapshot": snapshot,
                            "distance_quality": distance_metrics}
