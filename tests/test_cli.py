import subprocess
import sys
from pathlib import Path

from experiments.batch_runner import execute_batch, experiment_id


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
