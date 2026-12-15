"""Launch baseline or paired daily-weather SageMaker training."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role-arn", required=True)
    parser.add_argument("--input-uri", required=True)
    parser.add_argument("--weather-uri")
    parser.add_argument("--map-uri")
    parser.add_argument("--output-uri", required=True)
    parser.add_argument("--entry-point", default="train.py")
    parser.add_argument("--instance-type", default="ml.m5.xlarge")
    parser.add_argument("--max-train-rows", type=int, default=50_000)
    parser.add_argument("--max-eval-rows", type=int, default=50_000)
    parser.add_argument("--search-iterations", type=int, default=3)
    parser.add_argument("--train-end", default="2025-07-22")
    parser.add_argument("--validation-end", default="2026-03-31")
    parser.add_argument("--region", default="ap-northeast-2")
    parser.add_argument("--dry-run", action="store_true")
    a = parser.parse_args()
    if bool(a.weather_uri) != bool(a.map_uri):
        parser.error("weather-uri and map-uri must be supplied together")
    for uri in (a.input_uri, a.output_uri, a.weather_uri, a.map_uri):
        if uri and not uri.startswith("s3://"):
            parser.error("all URIs must be S3 URIs")
    config = vars(a).copy()
    config.pop("dry_run")
    config.update(framework_version="1.4-2", instance_count=1)
    if a.dry_run:
        print(json.dumps(config, indent=2))
        return

    import boto3
    from sagemaker.sklearn.estimator import SKLearn
    from sagemaker.inputs import TrainingInput
    from sagemaker.session import Session

    session = Session(boto_session=boto3.Session(region_name=a.region))
    source_dir = Path(__file__).resolve().parent
    estimator = SKLearn(
        entry_point=a.entry_point, source_dir=str(source_dir), role=a.role_arn,
        framework_version="1.4-2", py_version="py3", instance_count=1,
        instance_type=a.instance_type, output_path=a.output_uri,
        hyperparameters={"max-train-rows": a.max_train_rows,
                         "max-eval-rows": a.max_eval_rows,
                         "search-iterations": a.search_iterations,
                         "train-end": a.train_end,
                         "validation-end": a.validation_end},
        sagemaker_session=session, max_run=4 * 60 * 60,
        disable_profiler=True, use_spot_instances=False)
    channels = {"train": TrainingInput(a.input_uri, content_type="application/x-parquet")}
    if a.weather_uri:
        channels["weather"] = TrainingInput(a.weather_uri, content_type="application/x-parquet")
        channels["map"] = TrainingInput(a.map_uri, content_type="application/x-parquet")
    estimator.fit(channels, wait=True)
    print(json.dumps({"training_job": estimator.latest_training_job.name,
                      "model_data": estimator.model_data}, indent=2))


if __name__ == "__main__":
    main()
