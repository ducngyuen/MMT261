"""Command line entry point for one simulation run."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cli_i18n import SUPPORTED_LANGS, cli_tr
from src.config_loader import available_scenarios, load_scenario
from src.export import write_run
from src.invariants import check_invariants
from src.models import ConfigError
from src.sim_engine import run_simulation


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one EdgeBackfill Lab simulation")
    parser.add_argument("--scenario", default="smoke", help="scenario name, e.g. smoke, S1..S5")
    parser.add_argument("--policy", default="burst", help="burst, fixed-rate, proportional, equal, or fresh")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", default="outputs/last_run", help="directory for CSV files")
    parser.add_argument("--lang", choices=list(SUPPORTED_LANGS), default="en", help="output language: en or vi")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    lang = args.lang
    try:
        config = load_scenario(args.scenario)
    except (KeyError, ConfigError, ValueError) as exc:
        print(f"Error: {exc}")
        print(cli_tr(lang, "cli_available_scenarios"), ", ".join(available_scenarios()))
        return 2
    try:
        result = run_simulation(config, args.policy, args.seed)
    except (ValueError, ConfigError) as exc:
        print(f"Error: {exc}")
        print("Available policies: burst (P1), fixed-rate (P2), proportional (P3), equal (P4), fresh (P5)")
        return 2
    metrics = write_run(result, Path(args.output))
    errors = check_invariants(result)
    print(cli_tr(lang, "cli_completed"))
    print(f"{cli_tr(lang, 'cli_policy')}: {result.policy_name}")
    print(f"{cli_tr(lang, 'cli_scenario')}: {args.scenario}")
    print(f"{cli_tr(lang, 'cli_seed')}: {args.seed}")
    print(f"{cli_tr(lang, 'cli_generated')}: {metrics['packets_generated']}")
    print(f"{cli_tr(lang, 'cli_received')}: {metrics['packets_received']}")
    print(f"{cli_tr(lang, 'cli_processed')}: {metrics['packets_processed']}")
    print(f"{cli_tr(lang, 'cli_output')}: {args.output}")
    if errors:
        print(cli_tr(lang, "cli_invariants_failed"))
        for error in errors:
            print(f"- {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
