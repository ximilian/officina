"""Inputs and the single result behind `faber review-fix`."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ValidationError

from faber.config import FaberConfig, load_config
from faber.paths import ProjectPaths
from faber.review_fix.errors import ReviewFixError
from faber.review_fix.loop import Limits, address_comments, describe_failure
from pacta import ContextBundle, ReviewComments, ReviewResult, Usage

MAX_INPUT_BYTES = 1024 * 1024


def load_input[T: BaseModel](root: Path, name: Path, model: type[T]) -> T:
    path = root / name
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        raise ReviewFixError(f"cannot read {name}: {exc.strerror}") from exc
    if len(data) > MAX_INPUT_BYTES:
        raise ReviewFixError(f"{name} exceeds {MAX_INPUT_BYTES} bytes")
    try:
        return model.model_validate_json(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}"
            for e in exc.errors(include_input=False, include_url=False)
        )
        raise ReviewFixError(
            f"{name} is not a valid input: {problems}"
        ) from exc


def execute(
    branch: str,
    context_file: Path,
    comments_file: Path,
    limits: Limits,
) -> ReviewResult:
    """Never raises: every failure is a `failed` result."""
    paths = ProjectPaths.discover()
    config: FaberConfig | None = None
    try:
        config = load_config(paths)
        bundle = load_input(paths.root, context_file, ContextBundle)
        comments = load_input(paths.root, comments_file, ReviewComments)
        if bundle.pr_branch != branch:
            raise ReviewFixError(
                f"--branch {branch!r} does not match the context file's "
                f"branch {bundle.pr_branch!r}"
            )
        return address_comments(paths, config, bundle, comments, limits)
    except Exception as exc:
        return ReviewResult(
            status="failed",
            summary=describe_failure(exc, config or FaberConfig(), paths.root),
            usage=Usage(),
        )
