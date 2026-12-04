"""Command line entry point for one simulation run."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import available_scenarios, load_scenario
from src.export import write_run
from src.invariants import check_invariants
from src.sim_engine import run_simulation


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one EdgeBackfill Lab simulation")
    parser.add_argument("--scenario", default="smoke", help="scenario name, e.g. smoke, S1, S2, S3")
    parser.add_argument("--policy", default="burst", help="burst, fixed-rate, proportional, equal, or fresh")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", default="outputs/last_run", help="directory for CSV files")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_scenario(args.scenario)
    except KeyError as exc:
        print(exc)
        print("Available scenarios:", ", ".join(available_scenarios()))
        return 2
    result = run_simulation(config, args.policy, args.seed)
    metrics = write_run(result, Path(args.output))
    errors = check_invariants(result)
    print("Simulation completed")
    print(f"Policy: {result.policy_name}")
    print(f"Scenario: {args.scenario}")
    print(f"Seed: {args.seed}")
    print(f"Packets generated: {metrics['packets_generated']}")
    print(f"Packets received: {metrics['packets_received']}")
    print(f"Packets processed: {metrics['packets_processed']}")
    print(f"Output: {args.output}")
    if errors:
        print("Invariant failures:")
        for error in errors:
            print(f"- {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
