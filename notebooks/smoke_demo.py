"""Run one configured simulation without going through the CLI."""

from src.config_loader import load_scenario
from src.invariants import check_invariants
from src.metrics import run_metrics
from src.sim_engine import run_simulation


def main() -> None:
    config = load_scenario("smoke")
    result = run_simulation(config, "burst", 42)
    print(run_metrics(result))
    print("invariant errors:", check_invariants(result))


if __name__ == "__main__":
    main()
