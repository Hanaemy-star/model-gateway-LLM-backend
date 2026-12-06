from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class BackendConfig(BaseModel):
    type: Literal["ollama", "openai_compatible"]
    endpoint_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    api_key_env: str | None = None
    health_check: bool = True


class BackendRef(BaseModel):
    name: str = Field(min_length=1)
    priority: int = Field(ge=1)
    weight: int = Field(gt=0)


class ModelConfig(BaseModel):
    backends: list[BackendRef] = Field(min_length=1)
    strategy: Literal["weighted", "least_busy", "prompt_length"] = "weighted"
    prompt_threshold_chars: int = Field(default=512, gt=0)
    short_backend: str | None = None
    long_backend: str | None = None


class GatewayConfig(BaseModel):
    backends: dict[str, BackendConfig]
    models: dict[str, ModelConfig]

    @model_validator(mode="after")
    def validate_backend_reference(self):
        for model_name, model_config in self.models.items():
            names = [ref.name for ref in model_config.backends]
            if len(names) != len(set(names)):
                raise ValueError(f"Repeated backend for model {model_name}")
            for name in names:
                if name not in self.backends:
                    raise ValueError(
                        f"Модель {model_name} имеет ссылку на не существующий бекэнд {name}"
                    )

            if model_config.strategy == "prompt_length":
                short_name = model_config.short_backend
                long_name = model_config.long_backend
                if (
                    not short_name
                    or not long_name
                    or short_name == long_name
                    or short_name not in names
                    or long_name not in names
                ):
                    raise ValueError(
                        f"Model {model_name}: prompt_length requires distinct "
                        "short_backend and long_backend from its candidates"
                    )
        return self


def load_config(path: str) -> GatewayConfig:
    file = Path(path)
    text = file.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    return GatewayConfig.model_validate(data)
