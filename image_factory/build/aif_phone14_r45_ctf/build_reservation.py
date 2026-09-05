#!/usr/bin/env python3
"""Reserve or safely release the single r45 formal-build lock."""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import secrets
import stat
from pathlib import Path
from typing import Any

from image_factory.ctf_control.common import (
    ContractError,
    load_object,
    require_sha256,
    write_new_json,
)


SOURCE_REVISION = "android-14.0.0_r45"
SAFE_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,255}$")
RESERVATION_NAME = "reservation.json"
OWNER_NAME = "owner.json"
OPERATION_LOCK_NAME = "reservation.lock"


def _safe_value(value: str, field: str) -> str:
    if not isinstance(value, str) or not SAFE_VALUE.fullmatch(value) or ".." in value:
        raise ContractError(f"{field} is invalid")
    return value


def _reject_symlink_chain(path: Path, field: str) -> None:
    current = Path(path.anchor)
    for component in path.parts[1:]:
        current /= component
        try:
            details = os.lstat(current)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(details.st_mode):
            raise ContractError(f"{field} contains a symlink component")


def _safe_paths(build_root: Path, build_lock: Path) -> tuple[Path, Path]:
    raw_root = build_root.expanduser().absolute()
    raw_lock = build_lock.expanduser().absolute()
    _reject_symlink_chain(raw_root, "build_root")
    _reject_symlink_chain(raw_lock, "build_lock")
    root = raw_root.resolve(strict=False)
    lock = raw_lock.resolve(strict=False)
    if root not in lock.parents or lock.parent != root / "locks":
        raise ContractError("build reservation paths are unsafe")
    return root, lock


def _root_from_lock(build_lock: Path) -> tuple[Path, Path]:
    raw_lock = build_lock.expanduser().absolute()
    if raw_lock.parent.name != "locks":
        raise ContractError("formal-build lock must be directly below build_root/locks")
    return _safe_paths(raw_lock.parent.parent, raw_lock)


def _identity(
    *, pipeline_commit: str, repository_slug: str, build_id: str,
    request_id: str, authorization_sha256: str,
) -> dict[str, str]:
    if not re.fullmatch(r"[0-9a-f]{40}", pipeline_commit):
        raise ContractError("pipeline_commit must be a full Git commit")
    for field, value in {
        "repository_slug": repository_slug,
        "build_id": build_id,
        "request_id": request_id,
    }.items():
        _safe_value(value, field)
    return {
        "pipeline_commit": pipeline_commit,
        "repository_slug": repository_slug,
        "build_id": build_id,
        "request_id": request_id,
        "authorization_sha256": require_sha256(
            authorization_sha256, "reservation authorization sha256"
        ),
    }


def authorization_sha256_from_preconditions(path: Path) -> str:
    document = load_object(path)
    reference = document.get("build_authorization")
    if not isinstance(reference, dict):
        raise ContractError("build authorization reference is missing")
    return require_sha256(reference.get("sha256"), "build authorization reference sha256")


def reserve_build(
    *, build_root: Path, build_lock: Path, pipeline_commit: str,
    repository_slug: str, build_id: str, request_id: str,
    authorization_sha256: str,
) -> dict[str, Any]:
    """Atomically reserve the lock before any authorization is consumed."""
    identity = _identity(
        pipeline_commit=pipeline_commit, repository_slug=repository_slug,
        build_id=build_id, request_id=request_id,
        authorization_sha256=authorization_sha256,
    )
    root, lock = _safe_paths(build_root, build_lock)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise ContractError("the single controlled formal build is already claimed or reserved") from exc
    operation_path = lock / OPERATION_LOCK_NAME
    reservation = {
        "schema_version": "aif.r45-cnb-build-reservation/v1",
        "source_revision": SOURCE_REVISION,
        **identity,
        "reserved_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "state": "Reserved",
        "result": "Passed",
        "status": "Confirmed",
        "assertion_boundary": (
            "This is an atomic pre-consumption reservation only; it does not assert "
            "authorization consumption or build execution."
        ),
    }
    try:
        operation_fd = os.open(
            operation_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        os.close(operation_fd)
        write_new_json(lock / RESERVATION_NAME, reservation, mode=0o600)
    except Exception:
        try:
            operation_path.unlink()
        except OSError:
            pass
        try:
            lock.rmdir()
        except OSError:
            pass
        raise
    return reservation


def load_reservation(build_lock: Path) -> dict[str, Any]:
    _, lock = _root_from_lock(build_lock)
    try:
        details = os.lstat(lock)
    except OSError as exc:
        raise ContractError("the formal build has no reservation") from exc
    if (
        not stat.S_ISDIR(details.st_mode)
        or stat.S_ISLNK(details.st_mode)
        or details.st_uid != os.getuid()
        or stat.S_IMODE(details.st_mode) != 0o700
    ):
        raise ContractError("formal-build reservation directory is unsafe")
    entries = {item.name for item in lock.iterdir()}
    if entries == {OWNER_NAME}:
        raise ContractError("the single controlled formal build is already claimed")
    if entries != {RESERVATION_NAME, OPERATION_LOCK_NAME}:
        raise ContractError("formal-build reservation contains unexpected state")
    operation = lock / OPERATION_LOCK_NAME
    operation_details = os.lstat(operation)
    if (
        not stat.S_ISREG(operation_details.st_mode)
        or stat.S_ISLNK(operation_details.st_mode)
        or operation_details.st_uid != os.getuid()
        or stat.S_IMODE(operation_details.st_mode) != 0o600
        or operation_details.st_nlink != 1
    ):
        raise ContractError("formal-build reservation operation lock is unsafe")
    path = lock / RESERVATION_NAME
    details = os.lstat(path)
    if (
        not stat.S_ISREG(details.st_mode)
        or stat.S_ISLNK(details.st_mode)
        or details.st_uid != os.getuid()
        or stat.S_IMODE(details.st_mode) != 0o600
        or details.st_nlink != 1
    ):
        raise ContractError("formal-build reservation file is unsafe")
    reservation = load_object(path)
    if (
        reservation.get("schema_version") != "aif.r45-cnb-build-reservation/v1"
        or reservation.get("source_revision") != SOURCE_REVISION
        or reservation.get("state") not in {"Reserved", "ConsumptionStarted"}
        or reservation.get("result") != "Passed"
        or reservation.get("status") != "Confirmed"
    ):
        raise ContractError("formal-build reservation is malformed")
    if reservation["state"] == "ConsumptionStarted" and not isinstance(
        reservation.get("consumption_started_at"), str
    ):
        raise ContractError("formal-build consumption marker is malformed")
    return reservation


def _open_operation_lock(build_lock: Path) -> int:
    """Open and exclusively lock the reservation's immutable operation file."""
    _, lock = _root_from_lock(build_lock)
    path = lock / OPERATION_LOCK_NAME
    try:
        before = os.lstat(path)
        fd = os.open(
            path,
            os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
        )
    except OSError as exc:
        raise ContractError("formal-build reservation operation lock is missing or unsafe") from exc
    after = os.fstat(fd)
    if (
        not stat.S_ISREG(after.st_mode)
        or after.st_uid != os.getuid()
        or stat.S_IMODE(after.st_mode) != 0o600
        or after.st_nlink != 1
        or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
    ):
        os.close(fd)
        raise ContractError("formal-build reservation operation lock is unsafe")
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _replace_reservation(build_lock: Path, reservation: dict[str, Any]) -> None:
    """Durably replace reservation.json while the caller holds the operation lock."""
    _, lock = _root_from_lock(build_lock)
    temporary_name = f".{RESERVATION_NAME}.{secrets.token_hex(8)}.tmp"
    directory_flags = (
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    )
    directory_fd = os.open(lock, directory_flags)
    temporary_fd: int | None = None
    try:
        temporary_fd = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory_fd,
        )
        payload = (json.dumps(reservation, indent=2, sort_keys=True) + "\n").encode("utf-8")
        with os.fdopen(temporary_fd, "wb", closefd=True) as handle:
            temporary_fd = None
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(
            temporary_name, RESERVATION_NAME,
            src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
        )
        os.fsync(directory_fd)
    finally:
        if temporary_fd is not None:
            os.close(temporary_fd)
        try:
            os.unlink(temporary_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        os.close(directory_fd)


def require_matching_reservation(
    *, build_lock: Path, pipeline_commit: str, repository_slug: str,
    build_id: str, request_id: str, authorization_sha256: str,
    required_state: str | None = None,
) -> dict[str, Any]:
    expected = _identity(
        pipeline_commit=pipeline_commit, repository_slug=repository_slug,
        build_id=build_id, request_id=request_id,
        authorization_sha256=authorization_sha256,
    )
    reservation = load_reservation(build_lock)
    if any(reservation.get(field) != value for field, value in expected.items()):
        raise ContractError("formal-build reservation does not match this invocation")
    if required_state is not None and reservation.get("state") != required_state:
        raise ContractError(f"formal-build reservation is not in {required_state} state")
    return reservation


def mark_consumption_started(
    *, build_lock: Path, pipeline_commit: str, repository_slug: str,
    build_id: str, request_id: str, authorization_sha256: str,
) -> dict[str, Any]:
    """Irreversibly mark the reservation before starting nonce consumption."""
    operation_fd = _open_operation_lock(build_lock)
    try:
        reservation = require_matching_reservation(
            build_lock=build_lock, pipeline_commit=pipeline_commit,
            repository_slug=repository_slug, build_id=build_id,
            request_id=request_id, authorization_sha256=authorization_sha256,
            required_state="Reserved",
        )
        started = {
            **reservation,
            "state": "ConsumptionStarted",
            "consumption_started_at": dt.datetime.now(dt.timezone.utc).isoformat().replace(
                "+00:00", "Z"
            ),
            "assertion_boundary": (
                "Authorization consumption may now begin. This reservation is irreversible "
                "and remains fail-closed whether consumption succeeds, fails, or is interrupted."
            ),
        }
        _replace_reservation(build_lock, started)
        return started
    finally:
        os.close(operation_fd)


def take_over_reservation(build_lock: Path, context: dict[str, Any]) -> None:
    """Turn a matching reservation into a durable claimed-owner record."""
    _, lock = _root_from_lock(build_lock)
    operation_fd = _open_operation_lock(lock)
    try:
        require_matching_reservation(
            build_lock=lock,
            pipeline_commit=context["pipeline_commit"],
            repository_slug=context["repository_slug"],
            build_id=context["build_id"],
            request_id=context["request_id"],
            authorization_sha256=context["authorization_sha256"],
            required_state="ConsumptionStarted",
        )
        write_new_json(lock / OWNER_NAME, context, mode=0o600)
        (lock / RESERVATION_NAME).unlink()
        (lock / OPERATION_LOCK_NAME).unlink()
    finally:
        os.close(operation_fd)


def _secure_ledger(ledger_path: Path) -> tuple[int, int, dict[str, Any]]:
    ledger = ledger_path.expanduser().absolute()
    parent = ledger.parent
    parent_details = os.lstat(parent)
    if (
        not stat.S_ISDIR(parent_details.st_mode)
        or stat.S_ISLNK(parent_details.st_mode)
        or parent_details.st_uid != os.getuid()
        or stat.S_IMODE(parent_details.st_mode) != 0o700
    ):
        raise ContractError("authorization ledger parent is unsafe")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    cloexec = getattr(os, "O_CLOEXEC", 0)
    directory = getattr(os, "O_DIRECTORY", 0)
    parent_fd = os.open(parent, os.O_RDONLY | directory | nofollow | cloexec)
    lock_fd = os.open(
        ledger.name + ".lock", os.O_RDWR | os.O_CREAT | nofollow | cloexec,
        0o600, dir_fd=parent_fd,
    )
    lock_details = os.fstat(lock_fd)
    if (
        not stat.S_ISREG(lock_details.st_mode)
        or lock_details.st_uid != os.getuid()
        or stat.S_IMODE(lock_details.st_mode) != 0o600
        or lock_details.st_nlink != 1
    ):
        os.close(lock_fd)
        os.close(parent_fd)
        raise ContractError("authorization ledger lock is unsafe")
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    try:
        ledger_fd = os.open(ledger.name, os.O_RDONLY | nofollow | cloexec, dir_fd=parent_fd)
    except Exception:
        os.close(lock_fd)
        os.close(parent_fd)
        raise
    details = os.fstat(ledger_fd)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != os.getuid()
        or stat.S_IMODE(details.st_mode) != 0o600
        or details.st_nlink != 1
    ):
        os.close(ledger_fd)
        os.close(lock_fd)
        os.close(parent_fd)
        raise ContractError("authorization ledger is unsafe")
    try:
        with os.fdopen(os.dup(ledger_fd), "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        os.close(ledger_fd)
        os.close(lock_fd)
        os.close(parent_fd)
        raise ContractError("authorization ledger is malformed") from exc
    os.close(ledger_fd)
    return parent_fd, lock_fd, document


def release_reservation(
    *, build_lock: Path, authorization_ledger: Path, pipeline_commit: str,
    repository_slug: str, build_id: str, request_id: str,
) -> None:
    """Release only this owner and only while its authorization is unconsumed."""
    root, lock = _root_from_lock(build_lock)
    canonical_ledger = root / "sealed" / "build-authorization-ledger.json"
    supplied_ledger = authorization_ledger.expanduser().absolute()
    _reject_symlink_chain(canonical_ledger, "canonical authorization ledger")
    _reject_symlink_chain(supplied_ledger, "authorization_ledger")
    if supplied_ledger.resolve(strict=False) != canonical_ledger.resolve(strict=False):
        raise ContractError("authorization ledger must be the canonical build-root ledger")
    operation_fd = _open_operation_lock(lock)
    parent_fd: int | None = None
    ledger_lock_fd: int | None = None
    try:
        reservation = load_reservation(lock)
        expected = _identity(
            pipeline_commit=pipeline_commit, repository_slug=repository_slug,
            build_id=build_id, request_id=request_id,
            authorization_sha256=reservation.get("authorization_sha256"),
        )
        if any(reservation.get(field) != value for field, value in expected.items()):
            raise ContractError("refusing to release another build reservation")
        if reservation.get("state") != "Reserved":
            raise ContractError(
                "authorization consumption has started; formal-build reservation must remain fail-closed"
            )
        parent_fd, ledger_lock_fd, ledger = _secure_ledger(canonical_ledger)
        consumed = ledger.get("consumed") if isinstance(ledger, dict) else None
        if (
            not isinstance(ledger, dict)
            or ledger.get("schema_version") != "aif.ctf-build-authorization-ledger/v1"
            or not isinstance(consumed, dict)
        ):
            raise ContractError("authorization ledger is malformed")
        for nonce_sha256, record in consumed.items():
            require_sha256(nonce_sha256, "consumed nonce sha256")
            if not isinstance(record, dict):
                raise ContractError("authorization ledger is malformed")
            recorded = require_sha256(
                record.get("authorization_sha256"),
                "consumed authorization sha256",
            )
            if recorded == reservation["authorization_sha256"]:
                raise ContractError(
                    "authorization was consumed; formal-build reservation must remain fail-closed"
                )
        require_matching_reservation(
            build_lock=lock, pipeline_commit=pipeline_commit,
            repository_slug=repository_slug, build_id=build_id,
            request_id=request_id,
            authorization_sha256=reservation["authorization_sha256"],
            required_state="Reserved",
        )
        (lock / RESERVATION_NAME).unlink()
        (lock / OPERATION_LOCK_NAME).unlink()
        lock.rmdir()
    finally:
        if ledger_lock_fd is not None:
            os.close(ledger_lock_fd)
        if parent_fd is not None:
            os.close(parent_fd)
        os.close(operation_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    reserve = subparsers.add_parser("reserve")
    reserve.add_argument("--build-root", type=Path, required=True)
    reserve.add_argument("--build-lock", type=Path, required=True)
    reserve.add_argument("--preconditions", type=Path, required=True)
    start = subparsers.add_parser("start-consumption")
    start.add_argument("--build-lock", type=Path, required=True)
    start.add_argument("--preconditions", type=Path, required=True)
    release = subparsers.add_parser("release")
    release.add_argument("--build-lock", type=Path, required=True)
    release.add_argument("--authorization-ledger", type=Path, required=True)
    for command in (reserve, start, release):
        command.add_argument("--pipeline-commit", required=True)
        command.add_argument("--repository-slug", required=True)
        command.add_argument("--build-id", required=True)
        command.add_argument("--request-id", required=True)
    args = parser.parse_args()
    try:
        if args.command == "reserve":
            result = reserve_build(
                build_root=args.build_root, build_lock=args.build_lock,
                pipeline_commit=args.pipeline_commit,
                repository_slug=args.repository_slug, build_id=args.build_id,
                request_id=args.request_id,
                authorization_sha256=authorization_sha256_from_preconditions(args.preconditions),
            )
            print(json.dumps({"result": result["result"], "build_id": result["build_id"]}))
        elif args.command == "start-consumption":
            result = mark_consumption_started(
                build_lock=args.build_lock,
                pipeline_commit=args.pipeline_commit,
                repository_slug=args.repository_slug, build_id=args.build_id,
                request_id=args.request_id,
                authorization_sha256=authorization_sha256_from_preconditions(args.preconditions),
            )
            print(json.dumps({"result": result["result"], "state": result["state"]}))
        else:
            release_reservation(
                build_lock=args.build_lock,
                authorization_ledger=args.authorization_ledger,
                pipeline_commit=args.pipeline_commit,
                repository_slug=args.repository_slug, build_id=args.build_id,
                request_id=args.request_id,
            )
            print(json.dumps({"result": "Released", "build_id": args.build_id}))
    except (ContractError, OSError) as exc:
        raise SystemExit(f"AIF_R45_RESERVATION_BLOCKED: {exc}") from exc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
