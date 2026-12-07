"""Add a read-only shared rent check to the live MWAA daily YAML.

Default previews the exact diff. --apply creates a new S3 object and workflow
version, retaining the current IAM role, trigger, logging, code and environment.
The existing rent task keeps publishing while the shared job runs in validate mode.
"""
import argparse
import difflib
import re

import boto3


WORKFLOW_ARN = ("arn:aws:airflow-serverless:ap-northeast-2:786221173318:"
                "workflow/gongcha-dev-batch-daily-yLlvdyBiZo")
PREVIEW_KEY = "workflows/gongcha-dev-batch-daily-rent-integrated.yaml"


def patch_daily(source):
    if "    silver_rent_common_validate:\n" in source:
        raise ValueError("Shared rent validation task already exists")
    pattern = r"(?ms)^    silver_rent:\n.*?(?=^    [a-z][a-z0-9_]*:\n|^  catchup:|\Z)"
    blocks = list(re.finditer(pattern, source))
    if len(blocks) != 1:
        raise ValueError("Expected exactly one silver_rent task in the live YAML")
    block = blocks[0].group()
    if not re.search(r"(?m)^      job_name: gongcha-dev-silver-rent-test$", block):
        raise ValueError("Live silver_rent job has changed; inspect the YAML before patching")
    if not re.search(r"(?m)^    collect_rent:\s*$", source):
        raise ValueError("Missing collect_rent task in the live workflow")
    # The parallel task is read only, and preserves the current publisher.
    parallel = ("    silver_rent_common_validate:\n"
                "      operator: airflow.providers.amazon.aws.operators.glue.GlueJobOperator\n"
                "      aws_conn_id: aws_default\n"
                "      job_name: gongcha-dev-silver-batch\n"
                "      region_name: ap-northeast-2\n"
                "      script_args:\n"
                "        --source: rent\n"
                "        --mode: validate\n"
                "        --partition: auto\n"
                "        --station_snapshot: auto\n"
                "      task_id: silver_rent_common_validate\n"
                "      trigger_rule: all_success\n"
                "      wait_for_completion: true\n"
                "      update_config: false\n"
                "      replace_script_file: false\n"
                "      retries: 0\n"
                "      dependencies:\n"
                "      - collect_rent\n")
    return source[:blocks[0].end()] + parallel + source[blocks[0].end():]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    mwaa = boto3.client("mwaa-serverless", region_name="ap-northeast-2")
    s3 = boto3.client("s3", region_name="ap-northeast-2")
    current = mwaa.get_workflow(WorkflowArn=WORKFLOW_ARN)
    if current.get("WorkflowStatus") != "READY":
        raise ValueError("Daily workflow is not READY")
    location = current["DefinitionS3Location"]
    original = s3.get_object(Bucket=location["Bucket"], Key=location["ObjectKey"],
                             VersionId=location["VersionId"])["Body"].read().decode()
    revised = patch_daily(original)
    print("".join(difflib.unified_diff(original.splitlines(True), revised.splitlines(True),
                                      fromfile="live daily YAML", tofile="rent validate switch")))
    if not args.apply:
        print("Preview only. Use --apply to create the new workflow version.")
        return
    latest = mwaa.get_workflow(WorkflowArn=WORKFLOW_ARN)
    if latest["WorkflowVersion"] != current["WorkflowVersion"]:
        raise ValueError("Workflow changed during review; retry from a fresh preview")
    upload = s3.put_object(Bucket=location["Bucket"], Key=PREVIEW_KEY,
                           Body=revised.encode(), ContentType="text/yaml")
    definition = {"Bucket": location["Bucket"], "ObjectKey": PREVIEW_KEY}
    if upload.get("VersionId"):
        definition["VersionId"] = upload["VersionId"]
    request = {"WorkflowArn": WORKFLOW_ARN, "DefinitionS3Location": definition,
               "RoleArn": current["RoleArn"]}
    for field in ("Code", "Description", "LoggingConfiguration", "EngineVersion",
                  "NetworkConfiguration", "Environment", "TriggerMode"):
        if field in current:
            request[field] = current[field]
    response = mwaa.update_workflow(**request)
    print("Updated workflow:", response.get("WorkflowVersion", response))
    print("Existing rent publication retained; shared job added as validate-only task")


if __name__ == "__main__":
    main()
