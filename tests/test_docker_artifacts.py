"""Static validation of the container deployment files."""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_compose_declares_gateway_dependencies_and_observability():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    services = compose["services"]

    assert {"gateway", "redis", "ollama-a", "ollama-b", "prometheus", "grafana"} <= set(services)
    assert services["gateway"]["environment"]["REDIS_URL"] == "redis://redis:6379/0"
    assert services["gateway"]["depends_on"]["redis"]["condition"] == "service_healthy"
    assert services["gateway"]["volumes"] == ["gateway-data:/app/data"]


def test_gpu_backends_are_optional_profiles():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    services = compose["services"]

    assert services["llama-cpp"]["profiles"] == ["llama-cpp"]
    assert services["vllm"]["profiles"] == ["vllm"]
    # Default Docker stack must run without an NVIDIA GPU.
    assert "gpus" not in services["ollama-a"]
    assert "gpus" not in services["ollama-b"]


def test_dockerfile_and_runtime_config_are_present():
    assert (ROOT / "Dockerfile").is_file()
    assert (ROOT / ".dockerignore").is_file()
    assert (ROOT / "configs" / "backends.docker.yaml").is_file()
    assert (ROOT / "docs" / "docker_deployment.md").is_file()
