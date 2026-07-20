#!/usr/bin/env python3

from __future__ import annotations

import argparse
import hashlib
import os
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SOURCE = ROOT / ".cnb/aif_redroid_build.yml"

EVENT_BUILD = "  api_trigger_aif_redroid_phone14_build:\n"
EVENT_WORKSPACE = "  api_trigger_aif_redroid_phone14_workspace:\n"
NAME_BUILD = (
    "    - name: AIF Phone 14 - Android 14 ReDroid provider validation build\n"
)
NAME_WORKSPACE = (
    "    - name: AIF Phone 14 - Android 14 ReDroid provider validation Workspace\n"
)
SERVICES_BUILD = "      services:\n        - docker\n"
SERVICES_WORKSPACE = "      services:\n        - vscode\n        - docker\n"
ROOT_GATE = '            stage0_gate root_identity test "$(id -u)" -eq 0\n'
WORKSPACE_GATE = ROOT_GATE + """            stage0_gate execution_surface test \\
              "${AIF_EXECUTION_SURFACE:-}" = "CNB_WORKSPACE"
            stage0_gate workspace_config_sha_present test -n \\
              "${AIF_EXPECTED_WORKSPACE_CONFIG_SHA256:-}"
            workspace_config="$(mktemp)"
            python3 image_factory/build/aif_phone14_redroid/render_workspace_config.py \\
              --source .cnb/aif_redroid_build.yml \\
              --output "${workspace_config}" > "${workspace_config}.sha256"
            stage0_gate workspace_config_reported_sha test \\
              "$(cat "${workspace_config}.sha256")" = \\
              "${AIF_EXPECTED_WORKSPACE_CONFIG_SHA256}"
            stage0_gate workspace_config_bytes_sha test \\
              "$(sha256sum "${workspace_config}" | cut -d ' ' -f 1)" = \\
              "${AIF_EXPECTED_WORKSPACE_CONFIG_SHA256}"
            rm -f "${workspace_config}" "${workspace_config}.sha256"
"""


class SourceDriftError(ValueError):
    pass


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise SourceDriftError(
            f"expected exactly one {label} anchor, observed {count}"
        )
    return text.replace(old, new, 1)


def render(source: str) -> str:
    rendered = source
    for old, new, label in (
        (EVENT_BUILD, EVENT_WORKSPACE, "event"),
        (NAME_BUILD, NAME_WORKSPACE, "pipeline name"),
        (SERVICES_BUILD, SERVICES_WORKSPACE, "services"),
        (ROOT_GATE, WORKSPACE_GATE, "root authorization gate"),
    ):
        rendered = replace_once(rendered, old, new, label)
    return rendered


def digest_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render the CNB Workspace lane from the pinned CI build lane."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-sha256")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source = args.source.read_text(encoding="utf-8")
    content = render(source).encode("utf-8")
    digest = digest_bytes(content)
    if args.expected_sha256 and digest != args.expected_sha256:
        raise SystemExit(
            "workspace config digest mismatch: "
            f"expected {args.expected_sha256}, observed {digest}"
        )
    write_atomic(args.output, content)
    print(digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
