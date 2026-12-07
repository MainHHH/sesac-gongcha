import sys
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src/workflows/silver-review"))
from switch_rent_mwaa import patch_daily


def test_switch_changes_only_rent_task():
    source="""daily:
  tasks:
    collect_rent:
      job_name: gongcha-dev-collect
    silver_rent:
      job_name: gongcha-dev-silver-rent-test
      script_args:
        --process_date: auto
        --station_snapshot: auto
        --output_dataset: rent
      dependencies:
      - collect_rent
    silver_stock_hourly:
      job_name: gongcha-dev-silver-batch
      script_args:
        --mode: validate
  catchup: false
"""
    changed=patch_daily(source)
    assert "--source: rent\n        --mode: validate\n        --partition: auto" in changed
    assert "--output_dataset: rent" in changed
    assert changed.count("job_name: gongcha-dev-silver-rent-test")==1
    assert changed.split("    silver_stock_hourly:")[1]==source.split("    silver_stock_hourly:")[1]
    assert changed.split("    silver_rent:")[0]==source.split("    silver_rent:")[0]
    assert changed.count("silver_rent_common_validate:")==1


def test_unrecognized_live_job_is_not_overwritten():
    with pytest.raises(ValueError,match="changed"):
        patch_daily("    silver_rent:\n      job_name: unexpected\n")


def test_indented_dependency_is_accepted():
    source=("    collect_rent:\n"
            "      job_name: gongcha-dev-collect\n"
            "    silver_rent:\n"
            "      job_name: gongcha-dev-silver-rent-test\n"
            "      script_args:\n"
            "        --process_date: auto\n"
            "      dependencies:\n"
            "        - collect_rent\n"
            "    collect_stock_hourly:\n"
            "      job_name: gongcha-dev-collect\n")
    assert "silver_rent_common_validate" in patch_daily(source)
