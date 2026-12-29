"""Packaged user guide behind `faber help`."""

from __future__ import annotations

from faber.prompts import packaged_template

OVERVIEW = "overview"

TOPICS: dict[str, str] = {
    "workflow": "Set up a project and implement a feature, step by step",
    "gates": "Human gates and how to recover from blocked or paused steps",
    "roadmap": "Run a milestone of several features",
    "review-fix": "Address PR review comments on a branch Faber built",
    "kotlin": "Kotlin and Android projects (Gradle, JUnit, apt toolchain)",
    "commands": "Every command, option and default",
    "environment": "Environment variables, paths and the sandbox install",
    "config": "The .faber/config.yaml reference",
    "providers": "LLM providers, models and credentials",
    "trust": "What agents may touch and what is not sandboxed",
    "logs": "The session audit trail and how to query it",
}


def topic_text(name: str) -> str:
    if name != OVERVIEW and name not in TOPICS:
        raise KeyError(name)
    return packaged_template(f"help/{name}.md")
