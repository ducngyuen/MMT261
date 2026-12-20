"""Load YAML scenarios into validated SimulationConfig objects."""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

from src.models import (
    CentralConfig,
    ConfigError,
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


def _require_keys(mapping: object, keys: tuple[str, ...], context: str) -> dict:
    if not isinstance(mapping, dict):
        raise ConfigError(f"{context} must be a mapping")
    missing = [key for key in keys if key not in mapping]
    if missing:
        raise ConfigError(f"missing required key(s) in {context}: {', '.join(missing)}")
    return mapping


def config_from_dict(data: dict) -> SimulationConfig:
    root = _require_keys(
        data,
        (
            "scenario_id",
            "simulation_duration_sec",
            "edges",
            "central",
            "quota",
            "packet_size",
            "fixed_backlog_rate_bytes_per_sec",
        ),
        "config",
    )
    if not isinstance(root["edges"], list):
        raise ConfigError("edges must be a list")
    edges = tuple(_server_from_dict(item, idx) for idx, item in enumerate(root["edges"]))
    central = _require_keys(
        root["central"],
        ("processing_rate_bytes_per_sec", "target_queue_bytes", "high_queue_bytes", "snapshot_interval_sec"),
        "central",
    )
    quota = _require_keys(root["quota"], ("period_sec", "backlog_budget_fraction"), "quota")
    packet_size = _require_keys(
        root["packet_size"],
        ("mean_bytes", "cv", "min_bytes", "max_bytes"),
        "packet_size",
    )
    return SimulationConfig(
        scenario_id=str(root["scenario_id"]),
        simulation_duration_sec=float(root["simulation_duration_sec"]),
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
        fixed_backlog_rate_bytes_per_sec=float(root["fixed_backlog_rate_bytes_per_sec"]),
        description=str(root.get("description", "")),
    )


def _server_from_dict(data: object, index: int = 0) -> ServerConfig:
    edge = _require_keys(
        data,
        ("server_id", "generation_rate_bytes_per_sec", "link_rate_bytes_per_sec"),
        f"edges[{index}]",
    )
    outages_raw = edge.get("outages", [])
    if not isinstance(outages_raw, list):
        raise ConfigError(f"edges[{index}].outages must be a list")
    windows = tuple(
        ConnectionWindow(
            float(
                _require_keys(
                    item,
                    ("disconnect_at", "reconnect_at"),
                    f"edges[{index}].outages[{w_idx}]",
                )["disconnect_at"]
            ),
            float(item["reconnect_at"]),
        )
        for w_idx, item in enumerate(outages_raw)
    )
    return ServerConfig(
        server_id=str(edge["server_id"]),
        generation_rate_bytes_per_sec=float(edge["generation_rate_bytes_per_sec"]),
        link_rate_bytes_per_sec=float(edge["link_rate_bytes_per_sec"]),
        outages=windows,
        preset_backlog_bytes=int(edge.get("preset_backlog_bytes", 0)),
    )
