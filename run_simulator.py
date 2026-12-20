"""Portable environment bootstrapper and launcher for EdgeBackfill Lab.

Run ``run_simulator.bat`` (double-click or CLI) or ``python run_simulator.py``
from any directory. It automatically creates ``.venv`` if missing or broken,
installs ``requirements.txt`` into ``.venv``, and launches the Streamlit
Dashboard.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
STAMP_FILE = VENV_DIR / ".requirements.sha256"
REQUIRED_MODULES = ("simpy", "streamlit", "pandas", "plotly", "yaml", "numpy", "matplotlib")


def venv_python_path(venv_dir: Path = VENV_DIR) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _requirements_hash(path: Path = REQUIREMENTS) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _probe_python(python_exe: Path, modules: tuple[str, ...] = REQUIRED_MODULES) -> bool:
    if not python_exe.exists():
        return False
    code = "import " + ", ".join(modules)
    try:
        completed = subprocess.run(
            [str(python_exe), "-c", code],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except OSError:
        return False
    return completed.returncode == 0


def ensure_venv(base_python: str | None = None, reinstall: bool = False) -> Path:
    """Return a working ``.venv`` Python interpreter, creating and installing if needed."""

    venv_py = venv_python_path(VENV_DIR)
    req_hash = _requirements_hash(REQUIREMENTS)
    req_changed = bool(req_hash) and STAMP_FILE.exists() and (
        STAMP_FILE.read_text(encoding="utf-8").strip() != req_hash
    )
    if not reinstall and not req_changed and _probe_python(venv_py):
        return venv_py

    builder = base_python or sys.executable
    venv_exists_valid = (not reinstall) and _probe_python(venv_py, modules=("pip",))
    if not venv_exists_valid:
        if Path(builder).resolve() == venv_py.resolve():
            raise RuntimeError(
                "Cannot rebuild broken .venv from inside itself. Run with system Python (e.g. 'py -3 run_simulator.py')."
            )
        if VENV_DIR.exists():
            print("[EdgeBackfill Lab] Rebuilding .venv for this machine...")
            subprocess.run([builder, "-m", "venv", "--clear", str(VENV_DIR)], cwd=ROOT, check=True)
        else:
            print("[EdgeBackfill Lab] Creating virtual environment in .venv ...")
            subprocess.run([builder, "-m", "venv", str(VENV_DIR)], cwd=ROOT, check=True)

    if REQUIREMENTS.exists() and (reinstall or req_changed or not _probe_python(venv_py)):
        print("[EdgeBackfill Lab] Installing dependencies from requirements.txt into .venv ...")
        subprocess.run([str(venv_py), "-m", "pip", "install", "--upgrade", "pip"], cwd=ROOT, check=False)
        subprocess.run([str(venv_py), "-m", "pip", "install", "-r", str(REQUIREMENTS)], cwd=ROOT, check=True)
        if req_hash:
            STAMP_FILE.write_text(req_hash, encoding="utf-8")

    if not _probe_python(venv_py):
        raise RuntimeError("Virtual environment is ready, but required packages failed to import.")
    return venv_py


def find_available_port(start_port: int = 8501, max_tries: int = 20) -> int:
    for port in range(start_port, start_port + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start_port


def build_target_command(
    venv_py: Path,
    mode: str,
    *,
    port: int = 8501,
    workers: int = 4,
    lang: str = "en",
) -> list[str]:
    if mode == "dashboard":
        return [
            str(venv_py),
            "-m",
            "streamlit",
            "run",
            str(ROOT / "dashboard" / "app.py"),
            "--server.port",
            str(port),
        ]
    if mode == "test":
        return [str(venv_py), "-m", "pytest", "-q"]
    if mode == "batch":
        return [
            str(venv_py),
            "-m",
            "experiments.batch_runner",
            "--scenarios",
            "all",
            "--policies",
            "all",
            "--seeds",
            "1001:1020",
            "--output",
            "outputs",
            "--workers",
            str(max(1, workers)),
        ]
    if mode == "smoke":
        return [
            str(venv_py),
            str(ROOT / "main.py"),
            "--scenario",
            "smoke",
            "--policy",
            "proportional",
            "--seed",
            "42",
            "--lang",
            lang,
        ]
    raise ValueError(f"Unknown mode: {mode}")


def _prompt_mode() -> str:
    print("============================================================")
    print("  EdgeBackfill Lab - run_simulator")
    print("============================================================")
    print("  [1] Mo giao dien Web Dashboard (Streamlit) [mac dinh]")
    print("  [2] Chay bo kiem thu tu dong (pytest)")
    print("  [3] Chay ma tran 500 luot thuc nghiem (--workers 4)")
    print("  [4] Chay thu nhanh CLI (smoke, Tieng Viet)")
    print("============================================================")
    choice = input("Chon che do (1-4, nhan Enter de chon 1): ").strip() or "1"
    return {"1": "dashboard", "2": "test", "3": "batch", "4": "smoke"}.get(choice, "dashboard")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Portable launcher for EdgeBackfill Lab")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--test", action="store_true", help="Run pytest suite")
    group.add_argument("--batch", action="store_true", help="Run full S1-S5 batch experiment")
    group.add_argument("--smoke", action="store_true", help="Run quick CLI smoke simulation")
    group.add_argument("--menu", action="store_true", help="Show interactive mode selection menu")
    parser.add_argument("--check", action="store_true", help="Verify/bootstrap .venv and exit without launching")
    parser.add_argument("--reinstall", action="store_true", help="Recreate .venv and reinstall requirements")
    parser.add_argument("--port", type=int, default=8501, help="Preferred Streamlit port (auto-increments if busy)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker count for --batch")
    parser.add_argument("--lang", choices=("en", "vi"), default="vi", help="CLI language for --smoke")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    venv_py = ensure_venv(reinstall=args.reinstall)
    if args.check:
        print(f"[EdgeBackfill Lab] Environment OK: {venv_py}")
        return 0

    if args.test:
        mode = "test"
    elif args.batch:
        mode = "batch"
    elif args.smoke:
        mode = "smoke"
    elif args.menu:
        mode = _prompt_mode()
    else:
        mode = "dashboard"

    port = find_available_port(args.port) if mode == "dashboard" else args.port
    cmd = build_target_command(venv_py, mode, port=port, workers=args.workers, lang=args.lang)
    if mode == "dashboard":
        print(f"[EdgeBackfill Lab] Starting Dashboard at http://localhost:{port}")
        print("[EdgeBackfill Lab] Press Ctrl+C in this window to stop the server.")
    completed = subprocess.run(cmd, cwd=ROOT, check=False)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
