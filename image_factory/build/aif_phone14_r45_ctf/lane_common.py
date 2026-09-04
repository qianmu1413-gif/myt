"""Small shared validators for the r45 CNB formal lane."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from image_factory.ctf_control.common import ContractError, file_sha256, load_object


SOURCE_REVISION = "android-14.0.0_r45"
MANIFEST_COMMIT = "cdd65f69a8434b04def0262e13b55af8da8527cd"


def load_bound_context(path: Path, *, contract_path: Path, build_id: str) -> dict[str, Any]:
    context = load_object(path)
    if (
        context.get("schema_version") != "aif.r45-cnb-build-context/v1"
        or context.get("source_revision") != SOURCE_REVISION
        or context.get("contract_sha256") != file_sha256(contract_path)
        or context.get("build_id") != build_id
        or context.get("result") != "Passed"
        or context.get("status") != "Confirmed"
    ):
        raise ContractError("r45 CNB build context is not bound to this invocation")
    for field in (
        "pipeline_sha256", "pipeline_commit", "repository_slug", "request_id",
        "shared_preflight_sha256", "build_context_sha256", "receipt_set_sha256",
        "authorization_sha256", "nonce_sha256",
    ):
        if not isinstance(context.get(field), str) or not context[field]:
            raise ContractError(f"r45 CNB build context is missing {field}")
    return context


def select_one(root: Path, patterns: Iterable[str], label: str) -> Path:
    matches: set[Path] = set()
    for pattern in patterns:
        matches.update(path for path in root.rglob(pattern) if path.is_file() and not path.is_symlink())
    if len(matches) != 1:
        raise ContractError(f"expected exactly one {label}, found {len(matches)}")
    return next(iter(matches))
