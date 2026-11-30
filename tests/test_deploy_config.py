import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def start_command():
    config = json.loads((ROOT / "railpack.json").read_text(encoding="utf-8"))
    return config["deploy"]["startCommand"]


def test_seed_runs_before_the_server_and_a_failure_stops_the_start():
    seed, server = start_command().split(" && ")
    assert seed == "python -m scripts.seed"
    assert server.startswith("gunicorn ")


def test_server_timeout_is_180_seconds():
    assert "--timeout 180 " in start_command()


def test_gunicorn_is_a_dependency():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").split()
    assert "gunicorn" in requirements
