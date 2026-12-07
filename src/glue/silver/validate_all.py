"""Validate all already-uploaded datasets with no Silver writes.

Default is a plan. --execute launches up to two Glue runs at once and reports each
terminal result; no need to change dates or query individual task IDs manually.
KBO is intentionally omitted until its raw upload and manifest are verified.
"""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import boto3


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--execute",action="store_true")
    p.add_argument("--sources",nargs="+",choices=["stock_hourly","work","bus_monthly","metro_monthly","aws"],
                   default=["stock_hourly","work","bus_monthly","metro_monthly","aws"])
    args=p.parse_args()
    plan=[{"source":source,"arguments":{"--source":source,"--mode":"validate","--partition":"auto"}}
          for source in args.sources]
    print(json.dumps({"job":"gongcha-dev-silver-batch","runs":plan,"execute":args.execute},indent=2))
    if not args.execute:return
    client=boto3.client("glue",region_name="ap-northeast-2")
    def run(item):
        started=client.start_job_run(JobName="gongcha-dev-silver-batch",Arguments=item["arguments"])
        rid=started["JobRunId"]
        print(f"{item['source']}: started {rid}",flush=True)
        while True:
            details=client.get_job_run(JobName="gongcha-dev-silver-batch",RunId=rid)["JobRun"]
            state=details["JobRunState"]
            if state in {"SUCCEEDED","FAILED","STOPPED","TIMEOUT","ERROR","EXPIRED"}:
                return dict(source=item["source"],run_id=rid,state=state,error=details.get("ErrorMessage"))
            time.sleep(20)
    results=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures={pool.submit(run,item):item for item in plan}
        for future in as_completed(futures):
            try:result=future.result()
            except Exception as error:result=dict(source=futures[future]["source"],state="SUBMISSION_ERROR",error=str(error))
            results.append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
    print(json.dumps({"validation_results":results},ensure_ascii=False,indent=2))
    if any(x["state"]!="SUCCEEDED" for x in results):raise SystemExit(1)


if __name__=="__main__":main()
