import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from experiments.batch_runner import execute_batch, experiment_id, parse_seeds
from src.config_loader import load_scenario
from src.export import write_run
from src.sim_engine import run_simulation


ROOT = Path(__file__).resolve().parents[1]


def test_cli_smoke(tmp_path):
    output = tmp_path / "run"
    completed = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--scenario", "smoke", "--policy", "burst", "--seed", "42", "--output", str(output)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Simulation completed" in completed.stdout
    assert "Policy: burst" in completed.stdout
    assert "Scenario: smoke" in completed.stdout
    assert "Seed: 42" in completed.stdout
    assert (output / "events.csv").exists()
    assert (output / "run_metrics.csv").exists()


def test_batch_ids_and_shared_workload(tmp_path):
    summary = execute_batch(["smoke"], ["burst", "fresh"], [1001, 1002], tmp_path, make_plots=False)
    assert summary["runs"] == 4
    assert summary["unique_runs"] == 4
    assert summary["failures"] == 0
    assert summary["invalid"] == 0
    assert (tmp_path / "raw" / experiment_id("SMOKE", "P1", 1001) / "events.csv").exists()
    assert (tmp_path / "metrics" / "run_metrics.csv").exists()
    assert (tmp_path / "metrics" / "final_results.csv").exists()
    failures_text = (tmp_path / "metrics" / "failures.csv").read_text(encoding="utf-8").strip()
    assert failures_text == "experiment_id,error"


def test_batch_smoke_with_plots_aliases_and_workers(tmp_path):
    summary = execute_batch(
        ["smoke"],
        ["P1", "P3"],
        [1001, 1002],
        tmp_path,
        make_plots=True,
        workers=2,
    )
    assert summary["runs"] == 4
    assert summary["unique_runs"] == 4
    assert summary["failures"] == 0
    assert (tmp_path / "figures" / "SMOKE_central_queue.png").stat().st_size > 0
    assert (tmp_path / "figures" / "SMOKE_new_latency.png").stat().st_size > 0
    assert (tmp_path / "figures" / "SMOKE_backlog.png").stat().st_size > 0
    assert (tmp_path / "figures" / "SMOKE_quota.png").stat().st_size > 0


def test_cli_vietnamese_output(tmp_path):
    output = tmp_path / "run_vi"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "main.py"),
            "--scenario",
            "smoke",
            "--policy",
            "burst",
            "--seed",
            "42",
            "--lang",
            "vi",
            "--output",
            str(output),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Hoàn tất mô phỏng" in completed.stdout
    assert "Chính sách: burst" in completed.stdout
    assert "Kịch bản: smoke" in completed.stdout


def test_parse_seeds_rejects_empty_and_reversed_ranges():
    with pytest.raises(ValueError):
        parse_seeds("1020:1001")
    with pytest.raises(ValueError):
        parse_seeds("")


def test_write_run_emits_header_for_empty_quota_history(tmp_path):
    cfg = load_scenario("smoke")
    res = run_simulation(cfg, "burst", 42)
    out = tmp_path / "burst_run"
    write_run(res, out)
    quota_df = pd.read_csv(out / "quota_history.csv")
    assert quota_df.empty
    assert "quota_bytes" in quota_df.columns


def test_cli_handles_unknown_policy_without_traceback(tmp_path):
    completed = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--scenario", "smoke", "--policy", "nope", "--output", str(tmp_path / "x")],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 2
    assert "Traceback" not in completed.stdout + completed.stderr
    assert "Available policies" in completed.stdout
