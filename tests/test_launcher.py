from pathlib import Path
import socket

import run_simulator


def test_build_target_commands_use_relative_root_and_venv_python():
    py = Path("dummy_venv/python.exe")
    dash = run_simulator.build_target_command(py, "dashboard", port=8509)
    assert dash[:4] == [str(py), "-m", "streamlit", "run"]
    assert dash[4].endswith("app.py")
    assert dash[-2:] == ["--server.port", "8509"]

    tests = run_simulator.build_target_command(py, "test")
    assert tests == [str(py), "-m", "pytest", "-q"]

    batch = run_simulator.build_target_command(py, "batch", workers=3)
    assert batch[:3] == [str(py), "-m", "experiments.batch_runner"]
    assert batch[-2:] == ["--workers", "3"]

    smoke = run_simulator.build_target_command(py, "smoke", lang="vi")
    assert smoke[1].endswith("main.py")
    assert "--lang" in smoke and "vi" in smoke


def test_find_available_port_skips_occupied_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = occupied.getsockname()[1]
        picked = run_simulator.find_available_port(start_port=busy_port, max_tries=10)
        assert picked != busy_port
        assert picked > busy_port


def test_bat_uses_relative_dp0_and_invokes_run_simulator():
    bat = (run_simulator.ROOT / "run_simulator.bat").read_text(encoding="utf-8")
    assert "%~dp0" in bat
    assert "run_simulator.py" in bat
    assert "requirements.txt" in bat
    assert "Q:\\" not in bat and "C:\\Users\\" not in bat
