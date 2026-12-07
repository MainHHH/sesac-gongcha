import sys
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src/workflows/silver-review"))
from cutover_rent_mwaa import patch_daily


def test_cutover_has_one_rent_publisher_and_preserves_other_tasks():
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
    silver_rent_common_validate:
      job_name: gongcha-dev-silver-batch
      script_args:
        --source: rent
        --mode: validate
      dependencies:
        - collect_rent
    collect_stock_hourly:
      job_name: gongcha-dev-collect
"""
    result=patch_daily(source)
    assert result.count("    silver_rent:")==1
    assert "silver_rent_common_validate" not in result
    assert "job_name: gongcha-dev-silver-rent-test" not in result
    assert "--mode: publish" in result
    assert "--process_date" not in result
    assert result.split("    collect_stock_hourly:")[1]==source.split("    collect_stock_hourly:")[1]


def test_cutover_refuses_missing_shadow():
    with pytest.raises(ValueError,match="Expected one"):
        patch_daily("    silver_rent:\n      job_name: gongcha-dev-silver-rent-test\n")
