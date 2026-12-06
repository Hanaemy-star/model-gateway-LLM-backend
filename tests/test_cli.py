"""CLI checks without starting real Redis or Ollama."""

import subprocess
import sys

import pytest
import uvicorn

from gateway.__main__ import main


def test_serve_starts_expected_app(monkeypatch):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))

    result = main(["serve", "--host", "127.0.0.1", "--port", "8800"])

    assert result == 0
    assert calls == [(("gateway.main:app",), {"host": "127.0.0.1", "port": 8800, "reload": False})]


def test_serve_reload_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: calls.append(kw))

    main(["serve", "--reload"])

    assert calls[0]["reload"] is True
    assert calls[0]["port"] == 8000


def test_check_runs_pytest_with_coverage(monkeypatch):
    commands = []
    monkeypatch.setattr(subprocess, "call", lambda command: commands.append(command) or 0)

    assert main(["check", "--coverage"]) == 0
    assert commands[0][:4] == [sys.executable, "-m", "pytest", "-q"]
    assert "--cov-fail-under=70" in commands[0]


def test_check_propagates_exit_code(monkeypatch):
    monkeypatch.setattr(subprocess, "call", lambda command: 4)
    assert main(["check"]) == 4


def test_serve_rejects_bad_port():
    with pytest.raises(SystemExit) as exc:
        main(["serve", "--port", "0"])
    assert exc.value.code == 2
