#!/usr/bin/env python3
"""Validate one digest-addressed linux/arm64 Docker manifest descriptor."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


class DescriptorValidationError(ValueError):
    pass


def validate(value: Any, expected_digest: str) -> dict[str, str]:
    if isinstance(value, list):
        if len(value) != 1:
            raise DescriptorValidationError("expected exactly one manifest descriptor")
        value = value[0]
    if not isinstance(value, dict):
        raise DescriptorValidationError("manifest inspection must be an object")
    descriptor = value.get("Descriptor")
    if not isinstance(descriptor, dict):
        raise DescriptorValidationError("manifest inspection has no Descriptor")
    if descriptor.get("digest") != expected_digest:
        raise DescriptorValidationError("remote descriptor digest does not match push digest")
    platform = descriptor.get("platform")
    if not isinstance(platform, dict):
        raise DescriptorValidationError("remote descriptor has no platform")
    observed = f"{platform.get('os')}/{platform.get('architecture')}"
    if observed != "linux/arm64":
        raise DescriptorValidationError(f"unexpected remote platform: {observed}")
    return {"digest": expected_digest, "platform": observed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--expected-digest", required=True)
    args = parser.parse_args()
    value = json.loads(args.input.read_text(encoding="utf-8"))
    try:
        result = validate(value, args.expected_digest)
    except DescriptorValidationError as exc:
        raise SystemExit(f"OCI descriptor validation failed: {exc}") from exc
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
