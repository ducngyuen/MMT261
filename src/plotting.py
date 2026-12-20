"""Comparison plots. Queue bytes and rates are never drawn on one axis."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

POLICY_COLORS = {
    "P1": "#d62728",
    "P2": "#ff7f0e",
    "P3": "#2ca02c",
    "P4": "#1f77b4",
    "P5": "#9467bd",
}

EDGE_LINESTYLES = ("-", "--", "-.", ":")


def plot_central_queue(snapshots: pd.DataFrame, target_bytes: float, path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 4.5))
    for policy, frame in snapshots.groupby("policy_id"):
        grouped = frame.groupby("time", as_index=False)["queue_bytes"].mean()
        ax.plot(
            grouped["time"],
            grouped["queue_bytes"] / 1_000_000,
            label=str(policy),
            color=POLICY_COLORS.get(str(policy), None),
        )
    ax.axhline(target_bytes / 1_000_000, color="black", linestyle="--", linewidth=1, label="target")
    ax.set_xlabel("Simulation time (s)")
    ax.set_ylabel("Central queue (MB)")
    ax.set_title(title)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_latency_boxplot(packet_metrics: pd.DataFrame, path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = packet_metrics[(~packet_metrics["is_backlog"]) & (packet_metrics["completed"])].copy()
    fig, ax = plt.subplots(figsize=(10, 4.5))
    if fresh.empty:
        ax.set_title(title + " (no completed new packets)")
    else:
        order = [policy for policy in ["P1", "P2", "P3", "P4", "P5"] if policy in set(fresh["policy_id"])]
        series = [fresh.loc[fresh["policy_id"] == policy, "e2e_latency_sec"].tolist() for policy in order]
        box = ax.boxplot(series, tick_labels=order, patch_artist=True)
        for patch, policy in zip(box["boxes"], order):
            patch.set_facecolor(POLICY_COLORS.get(policy, "#7f7f7f"))
        ax.set_xlabel("Policy")
        ax.set_ylabel("New-data end-to-end latency (s)")
        ax.set_title(title)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_backlog(edge_snapshots: pd.DataFrame, path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 4.5))
    if edge_snapshots.empty:
        ax.set_title(title)
    else:
        servers = sorted(edge_snapshots["server_id"].astype(str).unique())
        style_for = {
            server: EDGE_LINESTYLES[index % len(EDGE_LINESTYLES)]
            for index, server in enumerate(servers)
        }
        for (policy, server), group in edge_snapshots.groupby(["policy_id", "server_id"]):
            grouped = group.groupby("time", as_index=False)["backlog_bytes"].mean()
            policy_str = str(policy)
            server_str = str(server)
            ax.plot(
                grouped["time"],
                grouped["backlog_bytes"] / 1_000_000,
                label=f"{policy_str} / {server_str}",
                color=POLICY_COLORS.get(policy_str),
                linestyle=style_for[server_str],
            )
        ax.set_xlabel("Simulation time (s)")
        ax.set_ylabel("Edge backlog (MB)")
        ax.set_title(title)
        ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def plot_quota(quota_history: pd.DataFrame, path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 4.5))
    if quota_history.empty:
        ax.set_title(title + " (no quota grants)")
    else:
        servers = sorted(quota_history["server_id"].astype(str).unique())
        style_for = {
            server: EDGE_LINESTYLES[index % len(EDGE_LINESTYLES)]
            for index, server in enumerate(servers)
        }
        for (policy, server), group in quota_history.groupby(["policy_id", "server_id"]):
            grouped = group.groupby("time", as_index=False)["quota_bytes"].mean()
            policy_str = str(policy)
            server_str = str(server)
            ax.plot(
                grouped["time"],
                grouped["quota_bytes"] / 1_000_000,
                label=f"{policy_str} / {server_str}",
                color=POLICY_COLORS.get(policy_str),
                linestyle=style_for[server_str],
            )
        ax.set_xlabel("Simulation time (s)")
        ax.set_ylabel("Granted backlog quota (MB)")
        ax.set_title(title)
        ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
