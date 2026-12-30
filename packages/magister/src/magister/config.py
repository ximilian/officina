"""`magister.yaml`: one Magister per repository. Holds no secrets."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

_BRANCH = r"^[A-Za-z0-9][A-Za-z0-9_-]*(?:[./][A-Za-z0-9][A-Za-z0-9_-]*)*$"


class ConfigError(RuntimeError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProjectConfig(_Strict):
    clone: Path = Field(description="Host path of the git clone (mounted).")
    sandbox: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    base_branch: str = Field(default="main", pattern=_BRANCH)
    pr_branch_prefix: str = Field(default="feat", pattern=_BRANCH)
    workshop: str = "workshop"


class AdapterConfig(BaseModel):
    """`type` selects the adapter; the rest is passed to it unchanged."""

    model_config = ConfigDict(extra="allow", frozen=True)
    type: str


class AgentConfig(_Strict):
    provider: Literal["openrouter", "openai"] = "openrouter"
    model: str = "anthropic/claude-sonnet-4.5"
    base_url: str | None = None
    temperature: float = 0.0
    max_steps: int = Field(default=40, ge=5, le=200)


class LimitsConfig(_Strict):
    max_auto_rejects: int = Field(default=2, ge=0, le=5)
    poll_seconds: float = Field(default=10.0, gt=0)


class TelemetryConfig(_Strict):
    enabled: bool = False
    # OTLP/HTTP base URL; OTEL_EXPORTER_OTLP_ENDPOINT when empty.
    endpoint: str = ""


class MagisterConfig(_Strict):
    version: Literal[1] = 1
    project: ProjectConfig
    chat: AdapterConfig
    tracker: AdapterConfig
    forge: AdapterConfig
    # Chat user ids allowed to run any state-changing command.
    approvers: list[str] = Field(min_length=1)
    # Forge logins whose review comments reach review-fix; empty = approvers
    # are not mapped, so nobody's comments do.
    review_authors: list[str] = Field(default_factory=list)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)


def load(path: Path) -> MagisterConfig:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return MagisterConfig.model_validate(data)
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} is not valid YAML: {error}") from None
    except ValidationError as error:
        raise ConfigError(f"invalid {path}:\n{error}") from None
