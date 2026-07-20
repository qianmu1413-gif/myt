#!/usr/bin/env python3
"""Validate R48 G10/G11/G14 runtime evidence without running a business app.

The validator deliberately separates observable service declarations from
functional evidence. In particular, Camera IDs or static metadata cannot prove
YUV/JPEG capture. Raw frame artifacts (or evidence emitted by an explicitly
supplied instrumentation APK) are required for a G10 pass.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import math
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable, Mapping


RESULTS = {"Passed", "Failed", "NotRun"}
STATUSES = {"Confirmed", "Unknown"}
SHA256 = re.compile(r"^[0-9a-f]{64}$")
IMEI = re.compile(r"^[0-9]{15}$")
EXTERNAL_EVIDENCE_SCHEMA = "aif.r48-capability-evidence/v1"
REPORT_SCHEMA = "aif.r48-capability-runtime-validation/v1"
DEFAULT_SAMPLE_COUNT = 3
DEFAULT_SAMPLE_INTERVAL_SECONDS = 2.0
DEFAULT_GNSS_ROUTE = (
    Path(__file__).resolve().parents[1]
    / "build/aif_phone14_redroid/device_tree/device/aif/aif_phone14_redroid"
    / "providers/gnss/gnss_route.csv"
)

RADIO_INTERFACES = (
    "android.hardware.radio.config.IRadioConfig/default",
    "android.hardware.radio.data.IRadioData/slot1",
    "android.hardware.radio.messaging.IRadioMessaging/slot1",
    "android.hardware.radio.modem.IRadioModem/slot1",
    "android.hardware.radio.network.IRadioNetwork/slot1",
    "android.hardware.radio.sim.IRadioSim/slot1",
    "android.hardware.radio.voice.IRadioVoice/slot1",
)
GNSS_INTERFACE = "android.hardware.gnss.IGnss/default"
HEALTH_INTERFACE = "android.hardware.health.IHealth/default"
THERMAL_INTERFACE = "android.hardware.thermal.IThermal/default"
POWER_INTERFACE = "android.hardware.power.IPower/default"
CAMERA_INTERFACE = "android.hardware.camera.provider.ICameraProvider/internal/0"
TRUSTED_NTP_URI = "ntp://ntp.aliyun.com"
OLD_ENVIRONMENT_OWNERS = (
    "android.hardware.health-service.example",
    "android.hardware.thermal@2.0-service.mock",
    "android.hardware.power-service.example",
)


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def verdict(result: str, status: str, **details: object) -> dict[str, object]:
    if result not in RESULTS or status not in STATUSES:
        raise ValueError(f"invalid verdict: {result} / {status}")
    if result in {"Passed", "Failed"} and status != "Confirmed":
        raise ValueError("an observed pass/failure must be Confirmed")
    if result == "NotRun" and status != "Unknown":
        raise ValueError("NotRun must be Unknown")
    return {"result": result, "status": status, **details}


def aggregate(items: Iterable[Mapping[str, object]], **details: object) -> dict[str, object]:
    values = [str(item.get("result")) for item in items]
    if any(value == "Failed" for value in values):
        return verdict("Failed", "Confirmed", **details)
    if values and all(value == "Passed" for value in values):
        return verdict("Passed", "Confirmed", **details)
    return verdict("NotRun", "Unknown", **details)


def validate_vocabulary(value: object) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key == "result" and nested not in RESULTS:
                raise ValueError(f"invalid result value: {nested}")
            if key == "status" and nested not in STATUSES:
                raise ValueError(f"invalid status value: {nested}")
            validate_vocabulary(nested)
    elif isinstance(value, list):
        for nested in value:
            validate_vocabulary(nested)


def run(command: list[str], timeout: int = 30) -> dict[str, object]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "command": command,
            "returncode": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        return {
            "command": command,
            "returncode": None,
            "stdout": "",
            "stderr": str(error),
        }


def adb(adb_bin: str, serial: str, *arguments: str, timeout: int = 30) -> dict[str, object]:
    return run([adb_bin, "-s", serial, *arguments], timeout=timeout)


def shell(adb_bin: str, serial: str, command: str, timeout: int = 30) -> dict[str, object]:
    return adb(adb_bin, serial, "shell", command, timeout=timeout)


def command_ok(capture: Mapping[str, object]) -> bool:
    return capture.get("returncode") == 0


def output(capture: Mapping[str, object]) -> str:
    return str(capture.get("stdout", ""))


def capture_summary(capture: Mapping[str, object]) -> dict[str, object]:
    raw = output(capture).encode()
    return {
        "returncode": capture.get("returncode"),
        "stdout_sha256": hashlib.sha256(raw).hexdigest(),
        "stdout_bytes": len(raw),
        "stderr_present": bool(str(capture.get("stderr", "")).strip()),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def valid_luhn(value: object) -> bool:
    if not isinstance(value, str) or IMEI.fullmatch(value) is None:
        return False
    total = 0
    for index, character in enumerate(value[:-1]):
        digit = int(character)
        if index % 2 == 1:
            digit *= 2
            digit = digit // 10 + digit % 10
        total += digit
    return (10 - total % 10) % 10 == int(value[-1])


def deployment_identity(document: Mapping[str, object]) -> tuple[list[str], str]:
    if document.get("schema_version") != "aif.instance-deployment-input/v1":
        raise ValueError("unsupported deployment manifest schema")
    instance = document.get("instance")
    if not isinstance(instance, dict) or not isinstance(instance.get("identity"), dict):
        raise ValueError("deployment manifest has no instance identity")
    identity = instance["identity"]
    imeis = identity.get("imeis")
    identity_sha256 = identity.get("identity_sha256")
    if (
        not isinstance(imeis, list)
        or len(imeis) != 2
        or len(set(imeis)) != 2
        or not all(valid_luhn(value) for value in imeis)
        or not isinstance(identity_sha256, str)
        or SHA256.fullmatch(identity_sha256) is None
    ):
        raise ValueError("deployment identity is incomplete or invalid")
    return [str(value) for value in imeis], identity_sha256


def modem_identity(document: Mapping[str, object]) -> tuple[list[str], str]:
    if document.get("schema_version") != "aif.cuttlefish-modem-identity/v1":
        raise ValueError("unsupported modem manifest schema")
    modems = document.get("modems")
    if not isinstance(modems, list) or len(modems) != 2:
        raise ValueError("modem manifest must contain two slots")
    ordered: dict[int, str] = {}
    for item in modems:
        if not isinstance(item, dict):
            raise ValueError("modem slot must be an object")
        slot = item.get("modem_id")
        imei = item.get("imei")
        if slot not in (0, 1) or not valid_luhn(imei) or slot in ordered:
            raise ValueError("invalid modem slot identity")
        ordered[int(slot)] = str(imei)
    identity_sha256 = document.get("identity_sha256")
    if not isinstance(identity_sha256, str) or SHA256.fullmatch(identity_sha256) is None:
        raise ValueError("modem manifest identity hash is invalid")
    return [ordered[0], ordered[1]], identity_sha256


def parse_sha256sum(text: str) -> str | None:
    match = re.search(r"(?<![0-9a-f])([0-9a-f]{64})(?![0-9a-f])", text.lower())
    return match.group(1) if match else None


def parse_framework_imeis(text: str) -> dict[int, str]:
    observed: dict[int, str] = {}
    pattern = re.compile(
        r"AIF_SLOT_([01])_BEGIN\s*(?:(?:Device\s+IMEI|IMEI(?:\[[01]\])?)\s*[:=]\s*)?"
        r"([0-9]{15})\s*AIF_SLOT_\1_END",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        value = match.group(2)
        if valid_luhn(value):
            observed[int(match.group(1))] = value
    return observed


def service_count(text: str, instance: str) -> int:
    return sum(1 for line in text.splitlines() if instance in line)


def parse_camera_ids(text: str) -> set[str]:
    ids: set[str] = set()
    expressions = (
        r"Camera\s+ID\s*[:=]\s*['\"]?([0-9]+)",
        r"Camera\s+ID\s+['\"]?([0-9]+)['\"]?",
        r"Device\s+([0-9]+)\s+maps\s+to",
    )
    for expression in expressions:
        ids.update(re.findall(expression, text, flags=re.IGNORECASE))
    return ids


def _safe_artifact(root: Path, value: object) -> Path | None:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        return None
    candidate = (root / value).resolve()
    resolved_root = root.resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        return None
    offset = 2
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            offset += 1
            continue
        marker = data[offset + 1]
        offset += 2
        if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
            continue
        if offset + 2 > len(data):
            return None
        length = int.from_bytes(data[offset : offset + 2], "big")
        if length < 2 or offset + length > len(data):
            return None
        if marker in sof_markers and length >= 7:
            height = int.from_bytes(data[offset + 3 : offset + 5], "big")
            width = int.from_bytes(data[offset + 5 : offset + 7], "big")
            return (width, height) if width > 0 and height > 0 else None
        offset += length
    return None


def _frame_artifact_valid(
    frame: Mapping[str, object],
    evidence_root: Path | None,
    allow_instrumentation_hashes: bool,
    image_format: str,
) -> tuple[bool, str]:
    expected_hash = frame.get("sha256")
    byte_count = frame.get("byte_count")
    if not isinstance(expected_hash, str) or SHA256.fullmatch(expected_hash) is None:
        return False, "invalid_frame_sha256"
    if not isinstance(byte_count, int) or byte_count <= 0:
        return False, "invalid_frame_size"
    artifact = _safe_artifact(evidence_root, frame.get("artifact")) if evidence_root else None
    if artifact is not None:
        data = artifact.read_bytes()
        if len(data) != byte_count or hashlib.sha256(data).hexdigest() != expected_hash:
            return False, "artifact_hash_or_size_mismatch"
        if image_format == "JPEG":
            dimensions = jpeg_dimensions(data)
            if dimensions != (frame.get("width"), frame.get("height")):
                return False, "jpeg_not_structurally_decodable"
        return True, "host_artifact_verified"
    if allow_instrumentation_hashes and frame.get("bytes_hashed_in_process") is True:
        if image_format == "JPEG" and frame.get("decoder_succeeded") is not True:
            return False, "jpeg_decoder_not_confirmed"
        return True, "instrumentation_bytes_hashed"
    return False, "raw_frame_artifact_unavailable"


def validate_frame_stream(
    stream: Mapping[str, object],
    evidence_root: Path | None,
    allow_instrumentation_hashes: bool,
) -> dict[str, object]:
    image_format = stream.get("format")
    if image_format not in {"YUV_420_888", "JPEG"}:
        return verdict("Failed", "Confirmed", reason="unsupported stream format")
    if image_format == "YUV_420_888" and stream.get("allocation_succeeded") is not True:
        return verdict(
            "Failed",
            "Confirmed",
            reason="explicit format-35 allocation did not succeed",
        )
    frames = stream.get("frames")
    if not isinstance(frames, list) or len(frames) < 3:
        return verdict("Failed", "Confirmed", reason="fewer than three frames")

    timestamps: list[int] = []
    hashes: list[str] = []
    methods: list[str] = []
    for frame in frames:
        if not isinstance(frame, dict):
            return verdict("Failed", "Confirmed", reason="frame is not an object")
        width = frame.get("width")
        height = frame.get("height")
        timestamp = frame.get("timestamp_ns")
        if (
            not isinstance(width, int)
            or not isinstance(height, int)
            or width <= 0
            or height <= 0
            or (image_format == "YUV_420_888" and (width % 2 or height % 2))
            or not isinstance(timestamp, int)
            or timestamp <= 0
        ):
            return verdict("Failed", "Confirmed", reason="invalid frame geometry or timestamp")
        if image_format == "YUV_420_888":
            planes = frame.get("planes")
            if not isinstance(planes, list) or len(planes) != 3:
                return verdict("Failed", "Confirmed", reason="YUV frame has no three-plane layout")
            names = [plane.get("name") for plane in planes if isinstance(plane, dict)]
            if names != ["Y", "Cb", "Cr"]:
                return verdict("Failed", "Confirmed", reason="YUV plane order is invalid")
            for index, plane in enumerate(planes):
                if not isinstance(plane, dict):
                    return verdict("Failed", "Confirmed", reason="invalid YUV plane")
                row_stride = plane.get("row_stride")
                pixel_stride = plane.get("pixel_stride")
                minimum_width = width if index == 0 else width // 2
                required_row_bytes = (
                    minimum_width
                    if index == 0
                    else (
                        (minimum_width - 1) * pixel_stride + 1
                        if isinstance(pixel_stride, int) and pixel_stride > 0
                        else 0
                    )
                )
                if (
                    not isinstance(row_stride, int)
                    or not isinstance(pixel_stride, int)
                    or row_stride < required_row_bytes
                    or pixel_stride <= 0
                    or (index == 0 and pixel_stride != 1)
                ):
                    return verdict("Failed", "Confirmed", reason="invalid YUV plane strides")
            if int(frame.get("byte_count", 0)) < width * height * 3 // 2:
                return verdict("Failed", "Confirmed", reason="YUV frame is undersized")
        valid, method = _frame_artifact_valid(
            frame, evidence_root, allow_instrumentation_hashes, str(image_format)
        )
        if not valid:
            return verdict("NotRun", "Unknown", reason=method)
        timestamps.append(timestamp)
        hashes.append(str(frame["sha256"]))
        methods.append(method)

    if any(current <= previous for previous, current in zip(timestamps, timestamps[1:])):
        return verdict("Failed", "Confirmed", reason="frame timestamps are not strictly monotonic")
    if len(set(hashes)) < 2:
        return verdict("Failed", "Confirmed", reason="frames are static")
    return verdict(
        "Passed",
        "Confirmed",
        format=image_format,
        frame_count=len(frames),
        unique_frame_count=len(set(hashes)),
        verification_methods=sorted(set(methods)),
    )


def validate_camera_evidence(
    evidence: object,
    evidence_root: Path | None,
    allow_instrumentation_hashes: bool,
) -> dict[str, object]:
    if not isinstance(evidence, dict):
        return verdict("NotRun", "Unknown", reason="no Camera2 frame evidence")
    cameras = evidence.get("cameras")
    if not isinstance(cameras, list):
        return verdict("Failed", "Confirmed", reason="camera evidence has no cameras")
    expected = {"0": "BACK", "1": "FRONT"}
    observed: dict[str, Mapping[str, object]] = {}
    for item in cameras:
        if isinstance(item, dict) and str(item.get("camera_id")) in expected:
            observed[str(item.get("camera_id"))] = item
    if set(observed) != set(expected):
        return verdict("Failed", "Confirmed", reason="FRONT/BACK camera IDs are incomplete")

    stream_results: dict[str, object] = {}
    checks: list[Mapping[str, object]] = []
    for camera_id, facing in expected.items():
        camera = observed[camera_id]
        if camera.get("facing") != facing:
            return verdict("Failed", "Confirmed", reason=f"camera {camera_id} facing mismatch")
        streams = camera.get("streams")
        if not isinstance(streams, list):
            return verdict("Failed", "Confirmed", reason=f"camera {camera_id} has no streams")
        by_format = {
            str(stream.get("format")): stream
            for stream in streams
            if isinstance(stream, dict)
        }
        if set(by_format) != {"YUV_420_888", "JPEG"}:
            return verdict("Failed", "Confirmed", reason=f"camera {camera_id} stream set mismatch")
        for image_format in ("YUV_420_888", "JPEG"):
            result = validate_frame_stream(
                by_format[image_format], evidence_root, allow_instrumentation_hashes
            )
            stream_results[f"camera_{camera_id}_{image_format.lower()}"] = result
            checks.append(result)

    restart = (
        verdict("Passed", "Confirmed")
        if evidence.get("provider_restart_recovered") is True
        else verdict("NotRun", "Unknown", reason="provider restart recovery not observed")
    )
    checks.append(restart)
    return {
        **aggregate(checks),
        "streams": stream_results,
        "provider_restart_recovery": restart,
    }


def parse_location_samples(captures: Iterable[Mapping[str, object]]) -> list[dict[str, object]]:
    samples: list[dict[str, object]] = []
    pattern = re.compile(
        r"Location\[(?:gps|fused)\s+(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)"
        r"[^\]]*(?:hAcc=|accuracy=)(\d+(?:\.\d+)?)",
        re.IGNORECASE,
    )
    for index, capture in enumerate(captures):
        matches = list(pattern.finditer(output(capture)))
        if matches:
            match = matches[-1]
            samples.append(
                {
                    "latitude": float(match.group(1)),
                    "longitude": float(match.group(2)),
                    "accuracy_m": float(match.group(3)),
                    "elapsed_realtime_ns": int(capture.get("collected_monotonic_ns", index + 1)),
                    "speed_mps": 0.0,
                    "bearing_deg": 0.0,
                }
            )
    return samples


def validate_gnss_samples(evidence: object, fallback: list[dict[str, object]]) -> dict[str, object]:
    structured = isinstance(evidence, dict)
    locations = evidence.get("locations") if structured else fallback
    satellites = evidence.get("satellite_samples") if structured else None
    if not isinstance(locations, list) or len(locations) < 3:
        return verdict("NotRun", "Unknown", reason="fewer than three GNSS locations")
    parsed: list[tuple[float, float, int]] = []
    for item in locations:
        if not isinstance(item, dict):
            return verdict("Failed", "Confirmed", reason="invalid GNSS location object")
        latitude = item.get("latitude")
        longitude = item.get("longitude")
        elapsed = item.get("elapsed_realtime_ns")
        accuracy = item.get("accuracy_m")
        speed = item.get("speed_mps")
        bearing = item.get("bearing_deg")
        if not all(isinstance(value, (int, float)) for value in (latitude, longitude, accuracy, speed, bearing)) or not isinstance(elapsed, int):
            return verdict("Failed", "Confirmed", reason="GNSS fields are incomplete")
        if not (-90 <= float(latitude) <= 90 and -180 <= float(longitude) <= 180 and float(accuracy) > 0 and float(speed) >= 0 and 0 <= float(bearing) < 360 and elapsed > 0):
            return verdict("Failed", "Confirmed", reason="GNSS values are out of range")
        parsed.append((float(latitude), float(longitude), elapsed))
    if any(current[2] <= previous[2] for previous, current in zip(parsed, parsed[1:])):
        return verdict("Failed", "Confirmed", reason="GNSS elapsed time is not monotonic")
    if len({(round(item[0], 6), round(item[1], 6)) for item in parsed}) < 2:
        return verdict("Failed" if structured else "NotRun", "Confirmed" if structured else "Unknown", reason="GNSS route is static")
    if not isinstance(satellites, list) or len(satellites) < 3:
        return verdict("NotRun", "Unknown", reason="satellite status samples are unavailable")
    signatures: set[tuple[tuple[int, float], ...]] = set()
    for sample in satellites:
        if not isinstance(sample, list) or len(sample) < 4:
            return verdict("Failed", "Confirmed", reason="too few satellites in a status sample")
        signature: list[tuple[int, float]] = []
        for satellite in sample:
            if not isinstance(satellite, dict) or not isinstance(satellite.get("svid"), int) or not isinstance(satellite.get("cn0_dbhz"), (int, float)):
                return verdict("Failed", "Confirmed", reason="invalid satellite status")
            signature.append((int(satellite["svid"]), round(float(satellite["cn0_dbhz"]), 2)))
        signatures.add(tuple(signature))
    if len(signatures) < 2:
        return verdict("Failed", "Confirmed", reason="satellite status is static")
    return verdict(
        "Passed",
        "Confirmed",
        location_samples=len(locations),
        unique_route_points=len({(round(item[0], 6), round(item[1], 6)) for item in parsed}),
        satellite_samples=len(satellites),
        unique_satellite_samples=len(signatures),
    )


def parse_battery_sample(text: str, elapsed_ns: int) -> dict[str, object] | None:
    fields: dict[str, int] = {}
    for key in ("level", "voltage", "temperature", "status"):
        match = re.search(rf"^\s*{key}:\s*(-?\d+)\s*$", text, flags=re.MULTILINE)
        if match:
            fields[key] = int(match.group(1))
    if not {"level", "voltage", "temperature"} <= set(fields):
        return None
    return {"elapsed_realtime_ns": elapsed_ns, **fields}


def parse_thermal_sample(text: str, elapsed_ns: int) -> dict[str, object] | None:
    values = [
        float(value)
        for value in re.findall(
            r"(?:mValue|value|temperature)\s*[=:]\s*(-?\d+(?:\.\d+)?)",
            text,
            flags=re.IGNORECASE,
        )
    ]
    values = [value for value in values if -50.0 <= value <= 200.0]
    return {"elapsed_realtime_ns": elapsed_ns, "temperatures_c": values} if values else None


def _numeric_series_dynamic(samples: list[Mapping[str, object]], fields: tuple[str, ...]) -> bool:
    signatures = {
        tuple(round(float(sample[field]), 4) for field in fields if isinstance(sample.get(field), (int, float)))
        for sample in samples
    }
    return len(signatures) >= 2


def validate_power_thermal(
    evidence: object,
    battery_fallback: list[dict[str, object]],
    thermal_fallback: list[dict[str, object]],
) -> dict[str, object]:
    structured = isinstance(evidence, dict)
    power = evidence.get("power_samples") if structured else battery_fallback
    thermal = evidence.get("thermal_samples") if structured else thermal_fallback
    if not isinstance(power, list) or len(power) < 3 or not isinstance(thermal, list) or len(thermal) < 3:
        return verdict("NotRun", "Unknown", reason="three power/thermal samples are required")
    power_fields = ("capacity_percent", "current_microamps", "battery_temperature_c") if structured else ("level", "voltage", "temperature")
    elapsed_values: list[int] = []
    if structured:
        for sample in power:
            if not isinstance(sample, dict):
                return verdict("Failed", "Confirmed", reason="invalid power sample")
            elapsed = sample.get("elapsed_realtime_ns")
            capacity = sample.get("capacity_percent")
            current = sample.get("current_microamps")
            temperature = sample.get("battery_temperature_c")
            charging = sample.get("charging")
            if (
                not isinstance(elapsed, int)
                or not isinstance(capacity, (int, float))
                or not isinstance(current, (int, float))
                or not isinstance(temperature, (int, float))
                or not isinstance(charging, bool)
                or elapsed <= 0
                or not 0 <= float(capacity) <= 100
                or not -50 <= float(temperature) <= 100
                or (charging and float(current) < 0)
                or (not charging and float(current) > 0)
            ):
                return verdict("Failed", "Confirmed", reason="power sample is incoherent")
            elapsed_values.append(elapsed)
        if any(current <= previous for previous, current in zip(elapsed_values, elapsed_values[1:])):
            return verdict("Failed", "Confirmed", reason="power sample time is not monotonic")
    if not _numeric_series_dynamic(power, power_fields):
        return verdict("Failed" if structured else "NotRun", "Confirmed" if structured else "Unknown", reason="power values are static")

    thermal_signatures: set[tuple[float, ...]] = set()
    thermal_elapsed: list[int] = []
    for sample in thermal:
        if not isinstance(sample, dict):
            return verdict("Failed", "Confirmed", reason="invalid thermal sample")
        if structured:
            elapsed = sample.get("elapsed_realtime_ns")
            values = [sample.get(name) for name in ("cpu_c", "battery_c", "skin_c")]
            if not isinstance(elapsed, int) or elapsed <= 0 or not all(isinstance(value, (int, float)) and -50 <= float(value) <= 200 for value in values):
                return verdict("Failed", "Confirmed", reason="thermal values are incomplete")
            thermal_elapsed.append(elapsed)
            thermal_signatures.add(tuple(round(float(value), 3) for value in values))
        else:
            values = sample.get("temperatures_c")
            if not isinstance(values, list) or not values:
                return verdict("NotRun", "Unknown", reason="thermal values unavailable")
            thermal_signatures.add(tuple(round(float(value), 3) for value in values))
    if len(thermal_signatures) < 2:
        return verdict("Failed" if structured else "NotRun", "Confirmed" if structured else "Unknown", reason="thermal values are static")
    if structured and any(current <= previous for previous, current in zip(thermal_elapsed, thermal_elapsed[1:])):
        return verdict("Failed", "Confirmed", reason="thermal sample time is not monotonic")
    return verdict(
        "Passed",
        "Confirmed",
        power_sample_count=len(power),
        thermal_sample_count=len(thermal),
        dynamic_power=True,
        dynamic_thermal=True,
    )


def base_runtime_check(report: object, names: tuple[str, ...]) -> dict[str, object]:
    if not isinstance(report, dict) or not isinstance(report.get("checks"), dict):
        return verdict("NotRun", "Unknown", reason="base lifecycle/network report unavailable")
    checks = report["checks"]
    observed: dict[str, str] = {}
    for name in names:
        check = checks.get(name)
        if not isinstance(check, dict) or check.get("status") not in {"Passed", "Failed", "Unknown"}:
            return verdict("NotRun", "Unknown", reason=f"base report has no {name}")
        observed[name] = str(check["status"])
    if any(value == "Failed" for value in observed.values()):
        return verdict("Failed", "Confirmed", observed=observed)
    if all(value == "Passed" for value in observed.values()):
        return verdict("Passed", "Confirmed", observed=observed)
    return verdict("NotRun", "Unknown", observed=observed)


def capture_runtime(
    adb_bin: str,
    serial: str,
    sample_count: int = DEFAULT_SAMPLE_COUNT,
    sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS,
) -> dict[str, object]:
    imei_command = (
        "printf 'AIF_SLOT_0_BEGIN\\n'; "
        "cmd phone get-imei 0 2>/dev/null; "
        "printf 'AIF_SLOT_0_END\\n'"
    )
    fixed = {
        "services": shell(adb_bin, serial, "service list", timeout=30),
        "camera": shell(adb_bin, serial, "dumpsys media.camera", timeout=45),
        "framework_imei": shell(adb_bin, serial, imei_command, timeout=30),
        "radio_log": shell(adb_bin, serial, "logcat -b radio -d -v brief", timeout=45),
        "runtime_modem_manifest_hash": shell(
            adb_bin,
            serial,
            "sha256sum /data/vendor/aif/modem/aif_modem_identity.json",
            timeout=20,
        ),
        "gnss_route_hash": shell(
            adb_bin, serial, "sha256sum /vendor/etc/aif/gnss_route.csv", timeout=20
        ),
        "processes": shell(adb_bin, serial, "ps -A -o NAME,ARGS", timeout=30),
        "selinux": shell(adb_bin, serial, "getenforce", timeout=20),
        "avc": shell(adb_bin, serial, "logcat -b all -d -v brief", timeout=60),
        "network_time_refresh": shell(
            adb_bin,
            serial,
            "cmd network_time_update_service force_refresh",
            timeout=30,
        ),
        "network_time_state": shell(
            adb_bin, serial, "dumpsys network_time_update_service", timeout=30
        ),
        "hal_inventory": shell(
            adb_bin,
            serial,
            "service list; lshal 2>/dev/null || true",
            timeout=45,
        ),
        "wifi_interface": shell(
            adb_bin, serial, "ip link show wlan0", timeout=20
        ),
    }
    samples: list[dict[str, object]] = []
    for index in range(sample_count):
        collected = time.monotonic_ns()
        samples.append(
            {
                "location": {
                    **shell(adb_bin, serial, "dumpsys location", timeout=40),
                    "collected_monotonic_ns": collected,
                },
                "battery": {
                    **shell(adb_bin, serial, "dumpsys battery", timeout=25),
                    "collected_monotonic_ns": collected,
                },
                "thermal": {
                    **shell(adb_bin, serial, "dumpsys thermalservice", timeout=40),
                    "collected_monotonic_ns": collected,
                },
            }
        )
        if index + 1 < sample_count:
            time.sleep(sample_interval_seconds)
    return {**fixed, "samples": samples}


def run_test_apk(
    adb_bin: str,
    serial: str,
    apk: Path,
    package: str,
    instrumentation: str,
) -> tuple[dict[str, object], dict[str, Any] | None]:
    apk_hash = sha256_file(apk)
    install = adb(
        adb_bin,
        serial,
        "install",
        "-r",
        "-t",
        "-g",
        "--no-streaming",
        str(apk),
        timeout=180,
    )
    if not command_ok(install):
        return verdict(
            "Failed", "Confirmed", apk_sha256=apk_hash, stage="install", evidence=capture_summary(install)
        ), None
    grant = adb(
        adb_bin,
        serial,
        "shell",
        "pm",
        "grant",
        package,
        "android.permission.CAMERA",
        timeout=30,
    )
    permission = adb(
        adb_bin,
        serial,
        "shell",
        "cmd",
        "package",
        "check-permission",
        "android.permission.CAMERA",
        package,
        "0",
        timeout=30,
    )
    permission_granted = command_ok(grant) and command_ok(permission) and bool(
        re.search(r"\bgranted\b", output(permission), re.IGNORECASE)
    )
    if not permission_granted:
        uninstall = adb(adb_bin, serial, "uninstall", package, timeout=90)
        return verdict(
            "Failed",
            "Confirmed",
            apk_sha256=apk_hash,
            stage="camera_permission",
            grant_evidence=capture_summary(grant),
            permission_evidence=capture_summary(permission),
            cleanup=verdict(
                "Passed" if command_ok(uninstall) else "Failed", "Confirmed"
            ),
        ), None
    instrument = adb(
        adb_bin,
        serial,
        "shell",
        "am",
        "instrument",
        "-w",
        "-r",
        instrumentation,
        timeout=300,
    )
    uninstall = adb(adb_bin, serial, "uninstall", package, timeout=90)
    match = re.search(r"AIF_R48_EVIDENCE_B64=([A-Za-z0-9+/=_-]+)", output(instrument))
    if not command_ok(instrument) or match is None:
        return verdict(
            "Failed",
            "Confirmed",
            apk_sha256=apk_hash,
            stage="instrumentation",
            camera_permission=verdict("Passed", "Confirmed"),
            instrumentation_evidence=capture_summary(instrument),
            cleanup=verdict(
                "Passed" if command_ok(uninstall) else "Failed",
                "Confirmed",
                evidence=capture_summary(uninstall),
            ),
        ), None
    try:
        decoded = base64.b64decode(match.group(1), altchars=b"-_", validate=True)
        evidence = json.loads(decoded)
    except (ValueError, json.JSONDecodeError) as error:
        return verdict(
            "Failed", "Confirmed", apk_sha256=apk_hash, stage="decode", reason=str(error)
        ), None
    if not isinstance(evidence, dict) or evidence.get("schema_version") != EXTERNAL_EVIDENCE_SCHEMA:
        return verdict(
            "Failed", "Confirmed", apk_sha256=apk_hash, stage="schema", reason="unsupported probe evidence"
        ), None
    cleanup = verdict(
        "Passed" if command_ok(uninstall) else "Failed",
        "Confirmed",
        evidence=capture_summary(uninstall),
    )
    return verdict(
        "Passed" if command_ok(uninstall) else "Failed",
        "Confirmed",
        apk_sha256=apk_hash,
        instrumentation=instrumentation,
        camera_permission=verdict("Passed", "Confirmed"),
        cleanup=cleanup,
    ), evidence


def merge_evidence(
    external: dict[str, Any] | None, probe: dict[str, Any] | None
) -> dict[str, Any]:
    merged: dict[str, Any] = {"schema_version": EXTERNAL_EVIDENCE_SCHEMA}
    for source in (external, probe):
        if source is None:
            continue
        if source.get("schema_version") != EXTERNAL_EVIDENCE_SCHEMA:
            raise ValueError("unsupported external evidence schema")
        for gate in ("g10", "g11", "g14"):
            if gate in source:
                if gate in merged:
                    raise ValueError(f"duplicate {gate} evidence sources are ambiguous")
                merged[gate] = source[gate]
    return merged


def evaluate_g10(
    captures: Mapping[str, object],
    evidence: object,
    evidence_root: Path | None,
    probe_apk_used: bool,
) -> dict[str, object]:
    services = captures.get("services")
    camera = captures.get("camera")
    if not isinstance(services, dict) or not command_ok(services):
        provider = verdict("NotRun", "Unknown", reason="service list unavailable")
    else:
        count = service_count(output(services), CAMERA_INTERFACE)
        provider = verdict(
            "Passed" if count == 1 else "Failed", "Confirmed", owner_count=count
        )
    if not isinstance(camera, dict) or not command_ok(camera):
        ids = verdict("NotRun", "Unknown", reason="camera service dump unavailable")
    else:
        observed = parse_camera_ids(output(camera))
        ids = verdict(
            "Passed" if {"0", "1"} <= observed else "Failed",
            "Confirmed",
            front_and_back_ids_visible={"0", "1"} <= observed,
            observed_id_count=len(observed),
        )
    frames = validate_camera_evidence(evidence, evidence_root, probe_apk_used)
    checks = {"provider_owner": provider, "camera_ids": ids, "actual_frames": frames}
    return {**aggregate(checks.values()), "checks": checks}


def evaluate_g11(
    captures: Mapping[str, object],
    deployment: Mapping[str, object] | None,
    modem: Mapping[str, object] | None,
    modem_file_hash: str | None,
    evidence: object,
    base_report: object,
) -> dict[str, object]:
    expected: list[str] | None = None
    expected_identity_hash: str | None = None
    if deployment is None or modem is None or modem_file_hash is None:
        manifests = verdict("NotRun", "Unknown", reason="deployment/modem manifests unavailable")
    else:
        try:
            deployment_imeis, deployment_hash = deployment_identity(deployment)
            modem_imeis, modem_hash = modem_identity(modem)
            matches = deployment_imeis == modem_imeis and deployment_hash == modem_hash
            manifests = verdict(
                "Passed" if matches else "Failed",
                "Confirmed",
                slot_count=2,
                distinct=deployment_imeis[0] != deployment_imeis[1],
                identity_hash_match=deployment_hash == modem_hash,
                imei_slot_match=deployment_imeis == modem_imeis,
            )
            expected = deployment_imeis
            expected_identity_hash = deployment_hash
        except ValueError as error:
            manifests = verdict("Failed", "Confirmed", reason=str(error))

    runtime_hash_capture = captures.get("runtime_modem_manifest_hash")
    if modem_file_hash is None or not isinstance(runtime_hash_capture, dict) or not command_ok(runtime_hash_capture):
        runtime_manifest = verdict("NotRun", "Unknown", reason="runtime modem manifest hash unavailable")
    else:
        observed_hash = parse_sha256sum(output(runtime_hash_capture))
        runtime_manifest = verdict(
            "Passed" if observed_hash == modem_file_hash else "Failed",
            "Confirmed",
            sha256_match=observed_hash == modem_file_hash,
        )

    framework_capture = captures.get("framework_imei")
    observed_framework = (
        parse_framework_imeis(output(framework_capture))
        if isinstance(framework_capture, dict) and command_ok(framework_capture)
        else {}
    )
    structured = evidence if isinstance(evidence, dict) else {}
    external_framework = structured.get("framework_imeis")
    if isinstance(external_framework, list):
        candidate: dict[int, str] = {}
        for item in external_framework:
            if isinstance(item, dict) and item.get("slot") in (0, 1) and valid_luhn(item.get("imei")):
                candidate[int(item["slot"])] = str(item["imei"])
        if structured.get("framework_source") in {"TelephonyManager", "IPhoneSubInfo"} and structured.get("permission_granted") is True:
            observed_framework = candidate
    if expected is None or 0 not in observed_framework:
        framework = verdict("NotRun", "Unknown", reason="privileged Framework IMEI evidence unavailable")
    else:
        slot0_match = observed_framework[0] == expected[0]
        framework = verdict(
            "Passed" if slot0_match else "Failed",
            "Confirmed",
            runtime_validation_modem_count=1,
            active_slot=0,
            active_slot_match=slot0_match,
            raw_identifiers_emitted=False,
        )

    services_capture = captures.get("services")
    if not isinstance(services_capture, dict) or not command_ok(services_capture):
        radio_services = verdict("NotRun", "Unknown", reason="radio service list unavailable")
    else:
        services_text = output(services_capture)
        counts = {instance: service_count(services_text, instance) for instance in RADIO_INTERFACES}
        radio_services = verdict(
            "Passed" if all(value == 1 for value in counts.values()) else "Failed",
            "Confirmed",
            expected_instance_count=len(RADIO_INTERFACES),
            singleton_instance_count=sum(value == 1 for value in counts.values()),
        )

    radio_capture = captures.get("radio_log")
    radio_text = output(radio_capture) if isinstance(radio_capture, dict) else ""
    radio_request_seen = bool(re.search(r"GET_IMEI|AT\+CGSN", radio_text, re.IGNORECASE))
    active_imei_seen = expected[0] in radio_text if expected is not None else False
    radio_response_seen = active_imei_seen
    expected_active_imei_sha256 = (
        hashlib.sha256(expected[0].encode()).hexdigest() if expected is not None else None
    )
    controlled_radio_probe = structured.get("radio_source") == "controlled_radio_probe"
    if controlled_radio_probe and structured.get("radio_get_imei_request_seen") is True:
        radio_request_seen = True
    if (
        controlled_radio_probe
        and isinstance(structured.get("radio_active_imei_sha256"), str)
        and structured.get("radio_active_imei_sha256") == expected_active_imei_sha256
    ):
        radio_response_seen = True
    if not isinstance(radio_capture, dict) or not command_ok(radio_capture):
        radio_observation = verdict("NotRun", "Unknown", reason="Radio log unavailable")
    elif radio_request_seen and radio_response_seen:
        radio_observation = verdict(
            "Passed",
            "Confirmed",
            get_imei_request_seen=True,
            get_imei_response_seen=True,
            controlled_radio_probe_hash_match=(
                structured.get("radio_active_imei_sha256") == expected_active_imei_sha256
                if controlled_radio_probe
                else None
            ),
            raw_identifiers_emitted=False,
        )
    else:
        radio_observation = verdict(
            "NotRun",
            "Unknown",
            reason="GET_IMEI request/response was not observable",
            get_imei_request_seen=radio_request_seen,
            get_imei_response_seen=radio_response_seen,
            controlled_radio_probe_hash_match=(
                structured.get("radio_active_imei_sha256") == expected_active_imei_sha256
                if controlled_radio_probe
                else False
            ),
            raw_identifiers_emitted=False,
        )

    lifecycle_network = base_runtime_check(
        base_report,
        ("operator_sim_spn", "data_call", "cellular_network_agent"),
    )
    lifecycle = (
        verdict("Passed", "Confirmed")
        if structured.get("restart_snapshot_generation_consistent") is True
        else verdict("NotRun", "Unknown", reason="restart/snapshot/generation lifecycle unobserved")
    )
    checks = {
        "manifest_lineage": manifests,
        "runtime_manifest": runtime_manifest,
        "framework_imei": framework,
        "radio_services": radio_services,
        "radio_observation": radio_observation,
        "sim_cellular": lifecycle_network,
        "identity_lifecycle": lifecycle,
    }
    full_dual_slot = verdict(
        "NotRun",
        "Unknown",
        reason="ReDroid R48 contract exposes one validation modem; full dual-slot belongs to the canonical runtime",
        validation_modem_count=1,
        full_dual_slot_supported=False,
    )
    return {
        **aggregate(checks.values(), identity_sha256=expected_identity_hash),
        "scope": "G11_single_modem_surface",
        "checks": checks,
        "full_dual_slot": full_dual_slot,
    }


def evaluate_g14(
    captures: Mapping[str, object],
    evidence: object,
    base_report: object,
    expected_route_hash: str | None,
) -> dict[str, object]:
    services_capture = captures.get("services")
    processes_capture = captures.get("processes")
    if not isinstance(services_capture, dict) or not command_ok(services_capture) or not isinstance(processes_capture, dict) or not command_ok(processes_capture):
        owners = verdict("NotRun", "Unknown", reason="service/process owner evidence unavailable")
    else:
        services_text = output(services_capture)
        processes_text = output(processes_capture)
        counts = {
            "gnss": service_count(services_text, GNSS_INTERFACE),
            "health": service_count(services_text, HEALTH_INTERFACE),
            "thermal": service_count(services_text, THERMAL_INTERFACE),
            "power": service_count(services_text, POWER_INTERFACE),
        }
        old = [name for name in OLD_ENVIRONMENT_OWNERS if name in processes_text]
        owners = verdict(
            "Passed" if all(value == 1 for value in counts.values()) and not old else "Failed",
            "Confirmed",
            owner_counts=counts,
            legacy_owner_count=len(old),
            unqualified_power_owner_count=sum(
                name == "android.hardware.power-service.example" for name in old
            ),
        )

    route_capture = captures.get("gnss_route_hash")
    if expected_route_hash is None or not isinstance(route_capture, dict) or not command_ok(route_capture):
        route = verdict("NotRun", "Unknown", reason="GNSS route hash evidence unavailable")
    else:
        observed_route = parse_sha256sum(output(route_capture))
        route = verdict(
            "Passed" if observed_route == expected_route_hash else "Failed",
            "Confirmed",
            route_sha256_match=observed_route == expected_route_hash,
        )

    samples = captures.get("samples")
    sample_list = samples if isinstance(samples, list) else []
    location_captures = [item["location"] for item in sample_list if isinstance(item, dict) and isinstance(item.get("location"), dict)]
    battery_samples = [
        parsed
        for item in sample_list
        if isinstance(item, dict) and isinstance(item.get("battery"), dict)
        for parsed in [parse_battery_sample(output(item["battery"]), int(item["battery"].get("collected_monotonic_ns", 0)))]
        if parsed is not None
    ]
    thermal_samples = [
        parsed
        for item in sample_list
        if isinstance(item, dict) and isinstance(item.get("thermal"), dict)
        for parsed in [parse_thermal_sample(output(item["thermal"]), int(item["thermal"].get("collected_monotonic_ns", 0)))]
        if parsed is not None
    ]
    structured = evidence if isinstance(evidence, dict) else {}
    gnss = validate_gnss_samples(structured.get("gnss"), parse_location_samples(location_captures))
    power_thermal = validate_power_thermal(
        structured.get("environment"), battery_samples, thermal_samples
    )

    selinux_capture = captures.get("selinux")
    avc_capture = captures.get("avc")
    if not isinstance(selinux_capture, dict) or not command_ok(selinux_capture) or not isinstance(avc_capture, dict) or not command_ok(avc_capture):
        selinux = verdict("NotRun", "Unknown", reason="SELinux/AVC evidence unavailable")
    else:
        enforcing = output(selinux_capture).strip() == "Enforcing"
        relevant_avc = [
            line
            for line in output(avc_capture).splitlines()
            if "avc: denied" in line.lower()
            and re.search(r"aif-environment|aif.*gnss|hal_aif_environment", line, re.IGNORECASE)
        ]
        selinux = verdict(
            "Passed" if enforcing and not relevant_avc else "Failed",
            "Confirmed",
            enforcing=enforcing,
            relevant_avc_count=len(relevant_avc),
        )

    network_lifecycle = base_runtime_check(
        base_report,
        ("cellular_network_agent", "dns", "tcp_connectivity", "timezone_nitz"),
    )
    refresh_capture = captures.get("network_time_refresh")
    time_state_capture = captures.get("network_time_state")
    if (
        not isinstance(refresh_capture, dict)
        or not command_ok(refresh_capture)
        or not isinstance(time_state_capture, dict)
        or not command_ok(time_state_capture)
    ):
        trusted_network_time = verdict(
            "NotRun", "Unknown", reason="trusted network-time refresh evidence unavailable"
        )
    else:
        refresh_succeeded = output(refresh_capture).strip().lower() == "true"
        time_state = output(time_state_capture)
        configured = TRUSTED_NTP_URI in time_state
        successful_server = bool(
            re.search(
                rf"mLastSuccessfulNtpServerUri={re.escape(TRUSTED_NTP_URI)}\b",
                time_state,
            )
        )
        fresh_result = "mTimeResult=TimeResult{" in time_state
        trusted_network_time = verdict(
            "Passed"
            if refresh_succeeded and configured and successful_server and fresh_result
            else "Failed",
            "Confirmed",
            refresh_succeeded=refresh_succeeded,
            configured_server_match=configured,
            successful_server_match=successful_server,
            time_result_present=fresh_result,
        )

    environment_evidence = structured.get("environment")
    environment_evidence = (
        environment_evidence if isinstance(environment_evidence, dict) else {}
    )
    hal_capture = captures.get("hal_inventory")
    wifi_interface_capture = captures.get("wifi_interface")
    hal_text = output(hal_capture) if isinstance(hal_capture, dict) else ""
    wifi_hal_bound = "android.hardware.wifi" in hal_text
    wlan_interface_present = (
        isinstance(wifi_interface_capture, dict)
        and command_ok(wifi_interface_capture)
        and bool(re.search(r"\bwlan0\b", output(wifi_interface_capture)))
    )
    wifi_evidence = environment_evidence.get("wifi")
    controlled_wifi_probe = (
        isinstance(wifi_evidence, dict)
        and wifi_evidence.get("source") == "controlled_wifi_probe"
        and wifi_evidence.get("framework_transport_available") is True
        and wifi_evidence.get("controlled_scan_completed") is True
    )
    if not isinstance(hal_capture, dict) or not command_ok(hal_capture):
        wifi = verdict("NotRun", "Unknown", reason="Wi-Fi HAL inventory unavailable")
    elif not wifi_hal_bound or not wlan_interface_present:
        wifi = verdict(
            "Failed",
            "Confirmed",
            wifi_hal_bound=wifi_hal_bound,
            wlan_interface_present=wlan_interface_present,
            controlled_scan_completed=False,
        )
    elif controlled_wifi_probe:
        wifi = verdict(
            "Passed",
            "Confirmed",
            wifi_hal_bound=True,
            wlan_interface_present=True,
            controlled_scan_completed=True,
        )
    else:
        wifi = verdict(
            "NotRun",
            "Unknown",
            reason="Wi-Fi HAL/interface exist but no controlled Framework scan evidence was supplied",
            wifi_hal_bound=True,
            wlan_interface_present=True,
            controlled_scan_completed=False,
        )

    power_aidl_owner_count = (
        service_count(output(services_capture), POWER_INTERFACE)
        if isinstance(services_capture, dict) and command_ok(services_capture)
        else 0
    )
    power_hal_bound = power_aidl_owner_count == 1
    power_evidence = environment_evidence.get("power_hal")
    controlled_power_probe = (
        isinstance(power_evidence, dict)
        and power_evidence.get("source") == "controlled_power_hal_probe"
        and power_evidence.get("interactive_mode_transition_observed") is True
        and power_evidence.get("sustained_performance_probe_observed") is True
    )
    if not isinstance(services_capture, dict) or not command_ok(services_capture):
        power_hal = verdict("NotRun", "Unknown", reason="AIDL Power service inventory unavailable")
    elif not power_hal_bound:
        power_hal = verdict(
            "Failed",
            "Confirmed",
            power_hal_bound=False,
            aidl_owner_count=power_aidl_owner_count,
        )
    elif controlled_power_probe:
        power_hal = verdict(
            "Passed",
            "Confirmed",
            power_hal_bound=True,
            aidl_owner_count=power_aidl_owner_count,
            controlled_probe=True,
        )
    else:
        power_hal = verdict(
            "NotRun",
            "Unknown",
            reason="Power HAL is declared but has no controlled functional evidence",
            power_hal_bound=True,
            aidl_owner_count=power_aidl_owner_count,
            controlled_probe=False,
        )
    lifecycle = (
        verdict("Passed", "Confirmed")
        if structured.get("provider_restart_and_snapshot_consistent") is True
        else verdict("NotRun", "Unknown", reason="environment restart/snapshot lifecycle unobserved")
    )
    checks = {
        "single_owners_and_legacy_absence": owners,
        "gnss_route_lineage": route,
        "gnss_dynamic_route_and_sv": gnss,
        "dynamic_power_thermal": power_thermal,
        "power_hal_functional": power_hal,
        "wifi_hal_and_controlled_scan": wifi,
        "selinux_avc": selinux,
        "network_lifecycle": network_lifecycle,
        "trusted_network_time_refresh": trusted_network_time,
        "environment_lifecycle": lifecycle,
    }
    return {**aggregate(checks.values()), "checks": checks}


def execute(
    adb_bin: str,
    serial: str,
    deployment_path: Path | None,
    modem_path: Path | None,
    external_evidence_path: Path | None,
    base_report_path: Path | None,
    gnss_route_path: Path | None,
    test_apk: Path | None,
    test_package: str | None,
    test_instrumentation: str | None,
    sample_count: int,
    sample_interval_seconds: float,
) -> dict[str, object]:
    deployment = load_json(deployment_path) if deployment_path else None
    modem = load_json(modem_path) if modem_path else None
    external = load_json(external_evidence_path) if external_evidence_path else None
    base_report = load_json(base_report_path) if base_report_path else None
    modem_hash = sha256_file(modem_path) if modem_path else None
    route_hash = sha256_file(gnss_route_path) if gnss_route_path and gnss_route_path.is_file() else None

    probe_result = verdict("NotRun", "Unknown", reason="no instrumentation APK supplied")
    probe_evidence = None
    if test_apk is not None:
        if test_package is None or test_instrumentation is None:
            raise ValueError("test APK requires package and instrumentation component")
        probe_result, probe_evidence = run_test_apk(
            adb_bin, serial, test_apk, test_package, test_instrumentation
        )
    evidence = merge_evidence(external, probe_evidence)
    captures = capture_runtime(adb_bin, serial, sample_count, sample_interval_seconds)
    evidence_root = external_evidence_path.parent if external_evidence_path else None
    g10 = evaluate_g10(captures, evidence.get("g10"), evidence_root, probe_evidence is not None)
    g11 = evaluate_g11(
        captures,
        deployment,
        modem,
        modem_hash,
        evidence.get("g11"),
        base_report,
    )
    g14 = evaluate_g14(captures, evidence.get("g14"), base_report, route_hash)
    gates = {"G10": g10, "G11": g11, "G14": g14}
    overall_inputs: list[Mapping[str, object]] = list(gates.values())
    if test_apk is not None:
        overall_inputs.append(probe_result)
    report = {
        "schema_version": REPORT_SCHEMA,
        "generated_at": now(),
        "input": {
            "adb_serial": serial,
            "deployment_manifest_sha256": sha256_file(deployment_path) if deployment_path else None,
            "modem_manifest_sha256": modem_hash,
            "external_evidence_sha256": sha256_file(external_evidence_path) if external_evidence_path else None,
            "base_runtime_report_sha256": sha256_file(base_report_path) if base_report_path else None,
            "gnss_route_sha256": route_hash,
            "sample_count": sample_count,
            "sample_interval_seconds": sample_interval_seconds,
        },
        "probe_apk": probe_result,
        "capture_evidence": {
            key: capture_summary(value)
            for key, value in captures.items()
            if isinstance(value, dict)
        },
        "gates": gates,
        "overall": aggregate(overall_inputs),
        "business_apps_executed": False,
        "raw_device_identifiers_emitted": False,
        "assertion_boundary": (
            "This report proves only the observed R48 capability gates. Service names, "
            "Camera metadata and screenshots cannot substitute for raw YUV/JPEG frames. "
            "It does not prove G7, AVB, OEM hardware backing, carrier RF registration, "
            "business-app acceptance or Xiaohongshu SMS delivery."
        ),
    }
    validate_vocabulary(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb-serial", required=True)
    parser.add_argument("--adb-bin", default="adb")
    parser.add_argument("--deployment-manifest", type=Path)
    parser.add_argument("--modem-manifest", type=Path)
    parser.add_argument("--external-evidence", type=Path)
    parser.add_argument("--base-runtime-report", type=Path)
    parser.add_argument("--gnss-route", type=Path, default=DEFAULT_GNSS_ROUTE)
    parser.add_argument("--test-apk", type=Path)
    parser.add_argument("--test-package")
    parser.add_argument("--test-instrumentation")
    parser.add_argument("--sample-count", type=int, default=DEFAULT_SAMPLE_COUNT)
    parser.add_argument(
        "--sample-interval-seconds",
        type=float,
        default=DEFAULT_SAMPLE_INTERVAL_SECONDS,
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.sample_count <= 20:
        parser.error("--sample-count must be between 1 and 20")
    if not math.isfinite(args.sample_interval_seconds) or not 0 <= args.sample_interval_seconds <= 60:
        parser.error("--sample-interval-seconds must be between 0 and 60")
    for value in (
        args.deployment_manifest,
        args.modem_manifest,
        args.external_evidence,
        args.base_runtime_report,
        args.gnss_route,
        args.test_apk,
    ):
        if value is not None and not value.is_file():
            parser.error(f"input file does not exist: {value}")
    try:
        report = execute(
            args.adb_bin,
            args.adb_serial,
            args.deployment_manifest,
            args.modem_manifest,
            args.external_evidence,
            args.base_runtime_report,
            args.gnss_route,
            args.test_apk,
            args.test_package,
            args.test_instrumentation,
            args.sample_count,
            args.sample_interval_seconds,
        )
    except ValueError as error:
        parser.error(str(error))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=True, indent=2)
            handle.write("\n")
    except FileExistsError as error:
        parser.error(f"refusing to overwrite output: {error.filename}")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["overall"]["result"] == "Passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
