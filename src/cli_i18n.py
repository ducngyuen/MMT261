"""Minimal bilingual strings shared by the CLI without importing dashboard."""

from __future__ import annotations

SUPPORTED_LANGS = ("en", "vi")

CLI_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "cli_completed": "Simulation completed",
        "cli_policy": "Policy",
        "cli_scenario": "Scenario",
        "cli_seed": "Seed",
        "cli_generated": "Packets generated",
        "cli_received": "Packets received",
        "cli_processed": "Packets processed",
        "cli_output": "Output",
        "cli_invariants_failed": "Invariant failures:",
        "cli_available_scenarios": "Available scenarios:",
    },
    "vi": {
        "cli_completed": "Hoàn tất mô phỏng",
        "cli_policy": "Chính sách",
        "cli_scenario": "Kịch bản",
        "cli_seed": "Seed",
        "cli_generated": "Số gói đã sinh",
        "cli_received": "Số gói trung tâm nhận",
        "cli_processed": "Số gói đã xử lý",
        "cli_output": "Thư mục xuất",
        "cli_invariants_failed": "Các lỗi vi phạm bất biến:",
        "cli_available_scenarios": "Các kịch bản hiện có:",
    },
}


def normalize_lang(lang: str | None) -> str:
    return lang if lang in SUPPORTED_LANGS else "en"


def cli_tr(lang: str, key: str) -> str:
    return CLI_STRINGS[normalize_lang(lang)][key]
