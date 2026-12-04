"""Run the scenario × policy × seed matrix on a shared workload."""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import load_scenario
from src.export import write_run
from src.invariants import check_invariants
from src.metrics import edge_metric_rows, packet_metric_rows, summarize_runs
from src.plotting import plot_backlog, plot_central_queue, plot_latency_boxplot, plot_quota
from src.sim_engine import run_simulation
from src.workload import WorkloadGenerator

POLICIES = ["burst", "fixed-rate", "proportional", "equal", "fresh"]
EXPERIMENT_SCENARIOS = ["S1", "S2", "S3"]


def parse_seeds(text: str) -> list[int]:
    text = text.strip()
    if ":" in text:
        start, end = text.split(":", 1)
        return list(range(int(start), int(end) + 1))
    return [int(part) for part in text.split(",") if part]


def experiment_id(scenario_id: str, policy_id: str, seed: int) -> str:
    return f"{scenario_id}_{policy_id}_SEED{seed}"


def execute_batch(
    scenarios: list[str],
    policies: list[str],
    seeds: list[int],
    output_dir: Path,
    make_plots: bool = True,
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = output_dir / "raw"
    metrics_dir = output_dir / "metrics"
    figure_dir = output_dir / "figures"
    metrics_dir.mkdir(parents=True, exist_ok=True)

    run_rows: list[dict] = []
    edge_rows: list[dict] = []
    latency_rows: list[dict] = []
    queue_rows: list[dict] = []
    backlog_rows: list[dict] = []
    quota_rows: list[dict] = []
    failures: list[dict] = []

    for scenario_name in scenarios:
        config = load_scenario(scenario_name)
        for seed in seeds:
            trace = WorkloadGenerator(config).generate(seed)
            for policy_name in policies:
                policy_id = _policy_id(policy_name)
                exp_id = experiment_id(config.scenario_id, policy_id, seed)
                try:
                    result = run_simulation(config, policy_name, seed, trace=trace)
                    errors = check_invariants(result)
                    write_run(result, raw_dir / exp_id)
                    row = {
                        "experiment_id": exp_id,
                        "valid": not errors,
                        "error": "; ".join(errors),
                    }
                    from src.metrics import run_metrics

                    row.update(run_metrics(result))
                    run_rows.append(row)
                    for edge_row in edge_metric_rows(result):
                        edge_row["experiment_id"] = exp_id
                        edge_row["valid"] = not errors
                        edge_rows.append(edge_row)
                    if errors:
                        failures.append({"experiment_id": exp_id, "error": row["error"]})
                    for packet in packet_metric_rows(result):
                        if (not packet["is_backlog"]) and packet["completed"]:
                            latency_rows.append(
                                {
                                    "scenario_id": result.scenario_id,
                                    "policy_id": result.policy_id,
                                    "seed": result.seed,
                                    "e2e_latency_sec": packet["e2e_latency_sec"],
                                    "is_backlog": False,
                                    "completed": True,
                                }
                            )
                    for snap in result.central_snapshots:
                        queue_rows.append(
                            {
                                "scenario_id": result.scenario_id,
                                "policy_id": result.policy_id,
                                "seed": result.seed,
                                "time": snap["time"],
                                "queue_bytes": snap["queue_bytes"],
                            }
                        )
                    for snap in result.edge_snapshots:
                        backlog_rows.append(
                            {
                                "scenario_id": result.scenario_id,
                                "policy_id": result.policy_id,
                                "seed": result.seed,
                                "time": snap["time"],
                                "server_id": snap["server_id"],
                                "backlog_bytes": snap["backlog_bytes"],
                            }
                        )
                    for grant in result.quota_history:
                        quota_rows.append(
                            {
                                "scenario_id": result.scenario_id,
                                "policy_id": result.policy_id,
                                "seed": result.seed,
                                **grant,
                            }
                        )
                except Exception as exc:  # keep the matrix going and report the run
                    failures.append({"experiment_id": exp_id, "error": f"{exc}\n{traceback.format_exc()}"})
                    run_rows.append(
                        {
                            "experiment_id": exp_id,
                            "scenario_id": config.scenario_id,
                            "policy_id": policy_id,
                            "policy_name": policy_name,
                            "seed": seed,
                            "valid": False,
                            "error": str(exc),
                        }
                    )

    runs = pd.DataFrame(run_rows)
    edges = pd.DataFrame(edge_rows)
    runs.to_csv(metrics_dir / "run_metrics.csv", index=False)
    edges.to_csv(metrics_dir / "edge_metrics.csv", index=False)
    valid = runs[runs["valid"] == True] if not runs.empty else runs  # noqa: E712
    summary = pd.DataFrame(summarize_runs(valid.to_dict(orient="records")) if not valid.empty else [])
    summary.to_csv(metrics_dir / "final_results.csv", index=False)
    pd.DataFrame(failures).to_csv(metrics_dir / "failures.csv", index=False)

    if make_plots and queue_rows:
        queues = pd.DataFrame(queue_rows)
        latencies = pd.DataFrame(latency_rows)
        backlogs = pd.DataFrame(backlog_rows)
        quotas = pd.DataFrame(quota_rows)
        for scenario_id, group in queues.groupby("scenario_id"):
            target = load_scenario(str(scenario_id)).central.target_queue_bytes
            plot_central_queue(
                group,
                target,
                figure_dir / f"{scenario_id}_central_queue.png",
                f"{scenario_id} central queue",
            )
        if not latencies.empty:
            for scenario_id, group in latencies.groupby("scenario_id"):
                plot_latency_boxplot(
                    group,
                    figure_dir / f"{scenario_id}_new_latency.png",
                    f"{scenario_id} new-data latency",
                )
        if not backlogs.empty:
            for scenario_id, group in backlogs.groupby("scenario_id"):
                plot_backlog(
                    group,
                    figure_dir / f"{scenario_id}_backlog.png",
                    f"{scenario_id} edge backlog",
                )
        if not quotas.empty:
            skewed = quotas[quotas["scenario_id"] == "S3"]
            if not skewed.empty:
                plot_quota(
                    skewed,
                    figure_dir / "S3_quota.png",
                    "S3 backlog quota grants",
                )

    ids = [row["experiment_id"] for row in run_rows]
    return {
        "runs": len(ids),
        "unique_runs": len(set(ids)),
        "failures": len(failures),
        "invalid": int((runs["valid"] == False).sum()) if not runs.empty else 0,  # noqa: E712
        "output_dir": str(output_dir),
    }


def _policy_id(name: str) -> str:
    return {
        "burst": "P1",
        "fixed-rate": "P2",
        "proportional": "P3",
        "equal": "P4",
        "fresh": "P5",
    }[name]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Batch runner for EdgeBackfill Lab")
    parser.add_argument("--scenarios", default="all", help="all, or comma-separated names such as S1,S2")
    parser.add_argument("--policies", default="all", help="all, or comma-separated policy names")
    parser.add_argument("--seeds", default="1001:1020")
    parser.add_argument("--output", default="outputs")
    parser.add_argument("--no-plots", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scenarios = EXPERIMENT_SCENARIOS if args.scenarios == "all" else [part.strip() for part in args.scenarios.split(",")]
    policies = POLICIES if args.policies == "all" else [part.strip() for part in args.policies.split(",")]
    seeds = parse_seeds(args.seeds)
    summary = execute_batch(scenarios, policies, seeds, Path(args.output), make_plots=not args.no_plots)
    print(
        f"Experiments: {summary['runs']} (unique {summary['unique_runs']}), "
        f"failures: {summary['failures']}, invalid: {summary['invalid']}"
    )
    print(f"Output: {summary['output_dir']}")
    expected = len(scenarios) * len(policies) * len(seeds)
    if summary["runs"] != expected or summary["unique_runs"] != expected:
        print(f"Expected {expected} unique experiment ids")
        return 1
    if summary["failures"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
