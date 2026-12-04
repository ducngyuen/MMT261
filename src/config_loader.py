"""Load YAML scenarios into validated SimulationConfig objects."""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

from src.models import (
    CentralConfig,
    ConnectionWindow,
    PacketSizeConfig,
    QuotaConfig,
    ServerConfig,
    SimulationConfig,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"


def deep_merge(base: dict, override: dict) -> dict:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return data


def available_scenarios(config_dir: Path | None = None) -> list[str]:
    directory = config_dir or CONFIG_DIR
    scenarios = load_yaml(directory / "scenarios.yaml")
    return list(scenarios.keys())


def load_scenario(name: str, config_dir: Path | None = None) -> SimulationConfig:
    directory = config_dir or CONFIG_DIR
    defaults = load_yaml(directory / "default.yaml")
    scenarios = load_yaml(directory / "scenarios.yaml")
    if name not in scenarios:
        known = ", ".join(scenarios)
        raise KeyError(f"unknown scenario {name}. known scenarios: {known}")
    return config_from_dict(deep_merge(defaults, scenarios[name]))


def config_from_dict(data: dict) -> SimulationConfig:
    edges = tuple(_server_from_dict(item) for item in data["edges"])
    central = data["central"]
    quota = data["quota"]
    packet_size = data["packet_size"]
    return SimulationConfig(
        scenario_id=str(data["scenario_id"]),
        simulation_duration_sec=float(data["simulation_duration_sec"]),
        edges=edges,
        central=CentralConfig(
            processing_rate_bytes_per_sec=float(central["processing_rate_bytes_per_sec"]),
            target_queue_bytes=float(central["target_queue_bytes"]),
            high_queue_bytes=float(central["high_queue_bytes"]),
            snapshot_interval_sec=float(central["snapshot_interval_sec"]),
        ),
        quota=QuotaConfig(
            period_sec=float(quota["period_sec"]),
            backlog_budget_fraction=float(quota["backlog_budget_fraction"]),
            max_backlog_budget_bytes=(
                None
                if quota.get("max_backlog_budget_bytes") is None
                else float(quota["max_backlog_budget_bytes"])
            ),
        ),
        packet_size=PacketSizeConfig(
            mean_bytes=float(packet_size["mean_bytes"]),
            cv=float(packet_size["cv"]),
            min_bytes=int(packet_size["min_bytes"]),
            max_bytes=int(packet_size["max_bytes"]),
        ),
        fixed_backlog_rate_bytes_per_sec=float(data["fixed_backlog_rate_bytes_per_sec"]),
        description=str(data.get("description", "")),
    )


def _server_from_dict(data: dict) -> ServerConfig:
    windows = tuple(
        ConnectionWindow(float(item["disconnect_at"]), float(item["reconnect_at"]))
        for item in data.get("outages", [])
    )
    return ServerConfig(
        server_id=str(data["server_id"]),
        generation_rate_bytes_per_sec=float(data["generation_rate_bytes_per_sec"]),
        link_rate_bytes_per_sec=float(data["link_rate_bytes_per_sec"]),
        outages=windows,
    )
