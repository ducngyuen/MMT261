"""Run the scenario × policy × seed matrix on a shared workload."""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import os
import sys
import time
import traceback
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import load_scenario
from src.export import write_run
from src.invariants import check_invariants
from src.metrics import edge_metric_rows, packet_metric_rows, run_metrics, summarize_runs
from src.models import SimulationConfig
from src.plotting import plot_backlog, plot_central_queue, plot_latency_boxplot, plot_quota
from src.policies import make_policy
from src.sim_engine import run_simulation
from src.workload import WorkloadGenerator

POLICIES = ["burst", "fixed-rate", "proportional", "equal", "fresh"]
EXPERIMENT_SCENARIOS = ["S1", "S2", "S3", "S4", "S5"]


def parse_seeds(text: str) -> list[int]:
    text = text.strip()
    if not text:
        raise ValueError("seeds cannot be empty")
    if ":" in text:
        start_s, end_s = text.split(":", 1)
        start, end = int(start_s), int(end_s)
        if start > end:
            raise ValueError(f"invalid seed range {text}: start must be <= end")
        return list(range(start, end + 1))
    seeds = [int(part.strip()) for part in text.split(",") if part.strip()]
    if not seeds:
        raise ValueError("seeds cannot be empty")
    return seeds


def experiment_id(scenario_id: str, policy_id: str, seed: int) -> str:
    return f"{scenario_id}_{policy_id}_SEED{seed}"


def _policy_id(name: str) -> str:
    return make_policy(name, 1.0).policy_id


def _run_scenario_seed(
    config: SimulationConfig,
    seed: int,
    policies: list[str],
    raw_dir: Path,
    collect_plots: bool,
    write_raw: bool = True,
) -> tuple[list[dict], list[dict], list[dict], list[dict], list[dict], list[dict], list[dict]]:
    run_rows: list[dict] = []
    edge_rows: list[dict] = []
    failures: list[dict] = []
    latency_rows: list[dict] = []
    queue_rows: list[dict] = []
    backlog_rows: list[dict] = []
    quota_rows: list[dict] = []

    trace = WorkloadGenerator(config).generate(seed)
    for policy_name in policies:
        policy_id = "UNKNOWN"
        exp_id = f"{config.scenario_id}_{policy_name}_SEED{seed}"
        try:
            policy_id = _policy_id(policy_name)
            exp_id = experiment_id(config.scenario_id, policy_id, seed)
            result = run_simulation(config, policy_name, seed, trace=trace)
            errors = check_invariants(result)
            pkt_rows = packet_metric_rows(result)
            e_rows = edge_metric_rows(result)
            metrics = run_metrics(result, packet_rows=pkt_rows, edge_rows=e_rows)
            if write_raw:
                write_run(
                    result,
                    raw_dir / exp_id,
                    packet_rows=pkt_rows,
                    edge_rows=e_rows,
                    metrics=metrics,
                )
            row = {
                "experiment_id": exp_id,
                "valid": not errors,
                "error": "; ".join(errors),
            }
            row.update(metrics)
            run_rows.append(row)
            for edge_row in e_rows:
                edge_row["experiment_id"] = exp_id
                edge_row["valid"] = not errors
                edge_rows.append(edge_row)
            if errors:
                failures.append({"experiment_id": exp_id, "error": row["error"]})
            if collect_plots:
                for packet in pkt_rows:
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
    return run_rows, edge_rows, failures, latency_rows, queue_rows, backlog_rows, quota_rows


def _render_scenario_plots(
    config: SimulationConfig,
    figure_dir: Path,
    queue_rows: list[dict],
    latency_rows: list[dict],
    backlog_rows: list[dict],
    quota_rows: list[dict],
) -> None:
    scenario_id = config.scenario_id
    if queue_rows:
        plot_central_queue(
            pd.DataFrame(queue_rows),
            config.central.target_queue_bytes,
            figure_dir / f"{scenario_id}_central_queue.png",
            f"{scenario_id} central queue",
        )
    if latency_rows:
        plot_latency_boxplot(
            pd.DataFrame(latency_rows),
            figure_dir / f"{scenario_id}_new_latency.png",
            f"{scenario_id} new-data latency",
        )
    if backlog_rows:
        plot_backlog(
            pd.DataFrame(backlog_rows),
            figure_dir / f"{scenario_id}_backlog.png",
            f"{scenario_id} edge backlog",
        )
    if quota_rows:
        plot_quota(
            pd.DataFrame(quota_rows),
            figure_dir / f"{scenario_id}_quota.png",
            f"{scenario_id} backlog quota grants",
        )


def execute_batch(
    scenarios: list[str],
    policies: list[str],
    seeds: list[int],
    output_dir: Path,
    make_plots: bool = True,
    workers: int = 1,
    write_raw: bool = True,
    verbose: bool = True,
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = output_dir / "raw"
    metrics_dir = output_dir / "metrics"
    figure_dir = output_dir / "figures"
    metrics_dir.mkdir(parents=True, exist_ok=True)

    run_rows: list[dict] = []
    edge_rows: list[dict] = []
    failures: list[dict] = []

    use_pool = workers > 1 and len(seeds) > 1
    total_runs = len(scenarios) * len(policies) * len(seeds)
    t_start = time.perf_counter()
    if verbose:
        print(
            f"[batch] Starting {total_runs} runs "
            f"({len(scenarios)} scenarios x {len(policies)} policies x {len(seeds)} seeds, "
            f"workers={workers}, plots={make_plots}, raw={write_raw})",
            flush=True,
        )

    for idx, scenario_name in enumerate(scenarios, start=1):
        t_sc = time.perf_counter()
        config = load_scenario(scenario_name)
        scenario_latency_rows: list[dict] = []
        scenario_queue_rows: list[dict] = []
        scenario_backlog_rows: list[dict] = []
        scenario_quota_rows: list[dict] = []
        if verbose:
            print(
                f"[batch] [{idx}/{len(scenarios)}] {scenario_name}: running {len(seeds)} seeds...",
                flush=True,
            )

        if use_pool:
            with ProcessPoolExecutor(max_workers=min(workers, len(seeds))) as pool:
                future_map = {
                    pool.submit(_run_scenario_seed, config, seed, policies, raw_dir, make_plots, write_raw): seed
                    for seed in seeds
                }
                batch_results = []
                done_count = 0
                for future in as_completed(future_map):
                    batch_results.append(future.result())
                    done_count += 1
                    if verbose:
                        print(
                            f"[batch]   {scenario_name}: {done_count}/{len(seeds)} seeds done "
                            f"(seed {future_map[future]})",
                            flush=True,
                        )
        else:
            batch_results = []
            for done_count, seed in enumerate(seeds, start=1):
                batch_results.append(
                    _run_scenario_seed(config, seed, policies, raw_dir, make_plots, write_raw)
                )
                if verbose:
                    print(
                        f"[batch]   {scenario_name}: {done_count}/{len(seeds)} seeds done (seed {seed})",
                        flush=True,
                    )

        for r_rows, e_rows, f_rows, l_rows, q_rows, b_rows, qt_rows in batch_results:
            run_rows.extend(r_rows)
            edge_rows.extend(e_rows)
            failures.extend(f_rows)
            if make_plots:
                scenario_latency_rows.extend(l_rows)
                scenario_queue_rows.extend(q_rows)
                scenario_backlog_rows.extend(b_rows)
                scenario_quota_rows.extend(qt_rows)

        if make_plots and scenario_queue_rows:
            if verbose:
                print(f"[batch]   {scenario_name}: rendering PNG plots...", flush=True)
            _render_scenario_plots(
                config,
                figure_dir,
                scenario_queue_rows,
                scenario_latency_rows,
                scenario_backlog_rows,
                scenario_quota_rows,
            )

        if verbose:
            print(
                f"[batch] [{idx}/{len(scenarios)}] {scenario_name} finished in {time.perf_counter() - t_sc:.1f}s",
                flush=True,
            )

    if verbose:
        print(f"[batch] Writing summary CSVs to {metrics_dir}...", flush=True)
    runs = pd.DataFrame(run_rows)
    edges = pd.DataFrame(edge_rows)
    runs.to_csv(metrics_dir / "run_metrics.csv", index=False)
    edges.to_csv(metrics_dir / "edge_metrics.csv", index=False)
    valid_rows = [row for row in run_rows if row.get("valid") is True]
    summary = pd.DataFrame(summarize_runs(valid_rows) if valid_rows else [])
    summary.to_csv(metrics_dir / "final_results.csv", index=False)
    pd.DataFrame(failures, columns=["experiment_id", "error"]).to_csv(
        metrics_dir / "failures.csv", index=False
    )
    if verbose:
        print(f"[batch] Completed in {time.perf_counter() - t_start:.1f}s", flush=True)

    ids = [row["experiment_id"] for row in run_rows]
    return {
        "runs": len(ids),
        "unique_runs": len(set(ids)),
        "failures": len(failures),
        "invalid": int((runs["valid"] == False).sum()) if not runs.empty else 0,  # noqa: E712
        "output_dir": str(output_dir),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Batch runner for EdgeBackfill Lab")
    parser.add_argument("--scenarios", default="all", help="all, or comma-separated names such as S1,S2")
    parser.add_argument("--policies", default="all", help="all, or comma-separated policy names")
    parser.add_argument("--seeds", default="1001:1020")
    parser.add_argument("--output", default="outputs")
    parser.add_argument("--no-plots", action="store_true")
    parser.add_argument("--no-raw", action="store_true", help="skip writing per-run raw CSV files to speed up batch runs")
    default_workers = min(4, max(1, os.cpu_count() or 1))
    parser.add_argument("--workers", type=int, default=default_workers, help="number of parallel worker processes across seeds")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scenarios = EXPERIMENT_SCENARIOS if args.scenarios == "all" else [part.strip() for part in args.scenarios.split(",") if part.strip()]
    policies = POLICIES if args.policies == "all" else [part.strip() for part in args.policies.split(",") if part.strip()]
    seeds = parse_seeds(args.seeds)
    summary = execute_batch(
        scenarios,
        policies,
        seeds,
        Path(args.output),
        make_plots=not args.no_plots,
        workers=max(1, int(args.workers)),
        write_raw=not args.no_raw,
    )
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
