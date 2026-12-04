"""CSV writers for one run and for a batch of runs."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.metrics import edge_metric_rows, packet_metric_rows, run_metrics
from src.sim_engine import SimulationResult


def write_run(result: SimulationResult, directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(result.events).to_csv(directory / "events.csv", index=False)
    pd.DataFrame(packet_metric_rows(result)).to_csv(directory / "packet_metrics.csv", index=False)
    pd.DataFrame(result.central_snapshots).to_csv(directory / "central_snapshots.csv", index=False)
    pd.DataFrame(result.edge_snapshots).to_csv(directory / "edge_snapshots.csv", index=False)
    pd.DataFrame(result.quota_history).to_csv(directory / "quota_history.csv", index=False)
    metrics = run_metrics(result)
    pd.DataFrame([metrics]).to_csv(directory / "run_metrics.csv", index=False)
    pd.DataFrame(edge_metric_rows(result)).to_csv(directory / "edge_metrics.csv", index=False)
    return metrics
