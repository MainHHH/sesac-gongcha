"""Launch the comparison as a SageMaker AI Scikit-learn training job."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role-arn", required=True)
    parser.add_argument("--input-uri", required=True, help="Athena export S3 prefix")
    parser.add_argument("--output-uri", required=True, help="SageMaker model S3 prefix")
    parser.add_argument("--instance-type", default="ml.m5.xlarge")
    parser.add_argument("--max-train-rows", type=int, default=200_000)
    parser.add_argument("--max-eval-rows", type=int, default=200_000)
    parser.add_argument("--search-iterations", type=int, default=6)
    parser.add_argument("--train-end", required=True, help="Last training date, inclusive")
    parser.add_argument("--validation-end", required=True, help="Last validation date, inclusive")
    parser.add_argument("--region", default="ap-northeast-2")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    for value in (args.input_uri, args.output_uri):
        if not value.startswith("s3://"):
            parser.error("input-uri and output-uri must be S3 URIs")
    config = {"framework_version": "1.4-2", "instance_type": args.instance_type,
              "input_uri": args.input_uri, "output_uri": args.output_uri,
              "max_train_rows": args.max_train_rows, "region": args.region,
              "max_eval_rows": args.max_eval_rows,
              "search_iterations": args.search_iterations,
              "train_end": args.train_end, "validation_end": args.validation_end}
    if args.dry_run:
        print(json.dumps(config, indent=2))
        return
    import boto3
    from sagemaker.sklearn.estimator import SKLearn
    from sagemaker.inputs import TrainingInput
    from sagemaker.session import Session

    session = Session(boto_session=boto3.Session(region_name=args.region))
    source_dir = Path(__file__).resolve().parent
    estimator = SKLearn(
        entry_point="train.py", source_dir=str(source_dir), role=args.role_arn,
        framework_version="1.4-2", py_version="py3", instance_count=1,
        instance_type=args.instance_type, output_path=args.output_uri,
        hyperparameters={"max-train-rows": args.max_train_rows,
                         "max-eval-rows": args.max_eval_rows,
                         "search-iterations": args.search_iterations,
                         "train-end": args.train_end,
                         "validation-end": args.validation_end},
        sagemaker_session=session, max_run=4 * 60 * 60,
        disable_profiler=True, use_spot_instances=False,
    )
    estimator.fit({"train": TrainingInput(args.input_uri, content_type="application/x-parquet")}, wait=True)
    print(json.dumps({"training_job": estimator.latest_training_job.name,
                      "model_data": estimator.model_data}, indent=2))


if __name__ == "__main__":
    main()
