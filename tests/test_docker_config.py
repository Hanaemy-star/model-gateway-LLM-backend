"""The Docker runtime config is valid and keeps provider aliases isolated."""

from pathlib import Path

from gateway.config import load_config


def test_docker_config_declares_local_and_optional_openai_backends():
    config_path = Path(__file__).resolve().parents[1] / "configs" / "backends.docker.yaml"
    config = load_config(str(config_path))

    assert set(config.backends) == {
        "ollama-a",
        "ollama-b",
        "llama-cpp",
        "vllm",
        "openrouter-free",
    }
    assert config.backends["ollama-a"].model == "qwen2.5:0.5b"
    assert config.backends["ollama-b"].model == "qwen2.5:1.5b"
    assert config.backends["llama-cpp"].type == "openai_compatible"
    assert config.backends["vllm"].type == "openai_compatible"
    assert config.backends["openrouter-free"].api_key_env == "OPENROUTER_API_KEY"
    assert config.backends["openrouter-free"].health_check is False


def test_docker_model_aliases_map_to_expected_physical_models():
    config_path = Path(__file__).resolve().parents[1] / "configs" / "backends.docker.yaml"
    config = load_config(str(config_path))

    assert [ref.name for ref in config.models["qwen2.5:0.5b"].backends] == ["ollama-a"]
    assert [ref.name for ref in config.models["qwen2.5:1.5b"].backends] == ["ollama-b"]
    assert [ref.name for ref in config.models["qwen-llamacpp"].backends] == ["llama-cpp"]
    assert [ref.name for ref in config.models["qwen-vllm"].backends] == ["vllm"]
    assert [ref.name for ref in config.models["qwen-cloud"].backends] == ["openrouter-free"]
