"""Submission hygiene: the default Docker stack must be CPU-capable."""

from pathlib import Path
import re
import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_ollama_does_not_require_gpu_by_default() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    for service in ("ollama-a", "ollama-b"):
        item = compose["services"][service]
        assert "gpus" not in item
        assert "devices" not in item
        assert "deploy" not in item or "resources" not in item["deploy"]


def test_gpu_overlay_is_opt_in() -> None:
    overlay = yaml.safe_load((ROOT / "compose.gpu.yaml").read_text(encoding="utf-8"))
    assert overlay["services"]["ollama-a"]["gpus"] == "all"
    assert overlay["services"]["ollama-b"]["gpus"] == "all"


def test_mypy_targets_whole_gateway() -> None:
    qa = (ROOT / "scripts/qa.sh").read_text(encoding="utf-8")
    assert re.search(r"mypy\s+--config-file\s+mypy.ini\s+gateway(?:\s|$)", qa)
    files = sorted((ROOT / "gateway").rglob("*.py"))
    assert len(files) >= 38
