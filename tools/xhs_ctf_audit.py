#!/usr/bin/env python3
"""CTF traffic and response audit helper for Xiaohongshu/Rednote runs.

This tool is intentionally standalone.  It records local evidence from an
authorized Android/cloud-phone test device, then analyzes pcap/HAR/JSON/logcat
artifacts for:

* environment or device fields sent by the app
* response fields that look like review, challenge, risk, or account limits
* network domains visible from packet metadata when payloads are encrypted
"""

from __future__ import annotations

import argparse
import base64
import collections
import gzip
import html
import ipaddress
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlparse
from urllib.request import urlopen


DEFAULT_PACKAGE = "com.xingin.xhs"
DEFAULT_OUT_ROOT = Path("run-logs/xhs-ctf-audit")
DEFAULT_PCAP_FILTER = "((tcp or udp) and not (port 5555 or port 9082 or net 192.168.0.0/16))"
DEFAULT_PCAP_SNAPLEN = 4096

ENV_KEYWORDS = (
    "android_id",
    "app_list",
    "app_version",
    "apk",
    "battery",
    "bssid",
    "build",
    "brand",
    "carrier",
    "clipboard",
    "device",
    "dpi",
    "emulator",
    "fingerprint",
    "gaid",
    "hardware",
    "imei",
    "imsi",
    "install",
    "ip",
    "language",
    "lat",
    "latitude",
    "locale",
    "lng",
    "location",
    "longitude",
    "mac",
    "manufacturer",
    "model",
    "network",
    "oaid",
    "operator",
    "permission",
    "phone",
    "proxy",
    "resolution",
    "root",
    "rom",
    "screen",
    "sensor",
    "sim",
    "ssid",
    "storage",
    "system",
    "timezone",
    "udid",
    "uuid",
    "vpn",
    "wifi",
    "本机",
    "位置",
    "型号",
    "定位",
    "手机",
    "权限",
    "环境",
    "设备",
)

RISK_KEYWORDS = (
    "abnormal",
    "account_risk",
    "anti",
    "audit",
    "ban",
    "block",
    "captcha",
    "challenge",
    "compliance",
    "device_risk",
    "fraud",
    "limit",
    "note_status",
    "penalty",
    "policy",
    "publish",
    "restricted",
    "review",
    "risk",
    "safe",
    "score",
    "secure",
    "shadow",
    "spam",
    "trust",
    "verify",
    "visibility",
    "不可见",
    "处罚",
    "安全",
    "审核",
    "封",
    "异常",
    "惩罚",
    "拦截",
    "限制",
    "账号",
    "违规",
    "验证",
    "验证码",
    "风控",
)

MESSAGE_KEYS = {
    "code",
    "err",
    "err_code",
    "err_msg",
    "error",
    "message",
    "msg",
    "reason",
    "result",
    "status",
    "success",
    "toast",
}

SECRET_KEYS = (
    "android_id",
    "authorization",
    "cookie",
    "device_id",
    "gaid",
    "imei",
    "imsi",
    "oaid",
    "password",
    "phone",
    "session",
    "sid",
    "token",
    "udid",
    "uuid",
)

FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
PROXY_MARKER_IP = "10.8.0.1"
DOT_PORT = 853
JPUSH_STRONG_PORTS = (7004, 5226)
JPUSH_CONTEXT_PORTS = JPUSH_STRONG_PORTS + (19000,)
JPUSH_REFRESH_DOMAINS = (
    "apppush.xiaohongshu.com",
    "apppush.xingin.com",
    "config.xiaohongshu.com",
    "config.xingin.com",
    "easytomessage.com",
    "gepush.com",
    "getui.com",
    "igexin.com",
    "jpush.cn",
    "jpush.io",
    "pulse.xiaohongshu.com",
    "pulse.xingin.com",
    "push.xiaohongshu.com",
    "push.xingin.com",
    "sis-ipv6.jpush.cn",
    "sis.jpush.io",
    "s.jpush.cn",
    "status.xiaohongshu.com",
    "status.xingin.com",
)
XHS_PUBLISH_DOMAINS = (
    "upload.rnote.com",
    "mediacloud.xiaohongshu.com",
    "modelportrait.xiaohongshu.com",
    "s4.xiaohongshu.com",
)
ANALYSIS_MODES = ("baseline", "publish-window")
LOCAL_SURFACE_MINIMUMS = {
    "contacts": 5,
    "sms": 3,
    "call_log": 5,
    "media_images": 3,
    "storage_media_files": 8,
    "usage_stats_xhs_lines": 3,
}


@dataclass
class FieldHit:
    source: str
    path: str
    key: str
    value: str
    category: str
    endpoint: str = ""


@dataclass
class RiskHit:
    source: str
    path: str
    key: str
    value: str
    endpoint: str = ""
    http_status: int | None = None


@dataclass
class EndpointHit:
    method: str
    url: str
    status: int | None = None
    source: str = ""


@dataclass
class PcapSummary:
    packets: int = 0
    first_ts: float | None = None
    last_ts: float | None = None
    tcp_flows: collections.Counter[str] = field(default_factory=collections.Counter)
    udp_flows: collections.Counter[str] = field(default_factory=collections.Counter)
    dns_names: collections.Counter[str] = field(default_factory=collections.Counter)
    tls_sni: collections.Counter[str] = field(default_factory=collections.Counter)
    http_hosts: collections.Counter[str] = field(default_factory=collections.Counter)
    http_requests: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class Analysis:
    inputs: list[str] = field(default_factory=list)
    endpoints: list[EndpointHit] = field(default_factory=list)
    env_fields: list[FieldHit] = field(default_factory=list)
    risk_hits: list[RiskHit] = field(default_factory=list)
    pcap: dict[str, PcapSummary] = field(default_factory=dict)
    log_hits: list[dict[str, str]] = field(default_factory=list)
    device_snapshot: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def make_out_dir(base: Path | None, label: str) -> Path:
    root = base or project_root() / DEFAULT_OUT_ROOT
    if not root.is_absolute():
        root = project_root() / root
    out = root / f"{label}_{timestamp()}"
    out.mkdir(parents=True, exist_ok=True)
    return out


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", errors="replace")


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_command(
    args: list[str],
    *,
    timeout: float = 30,
    cwd: Path | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def adb_base(serial: str | None) -> list[str]:
    base = ["adb"]
    if serial:
        base.extend(["-s", serial])
    return base


def adb_run(serial: str | None, args: list[str], *, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    return run_command(adb_base(serial) + args, timeout=timeout)


def adb_shell(serial: str | None, command: str, *, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    return adb_run(serial, ["shell", command], timeout=timeout)


def ensure_adb(serial: str | None) -> None:
    if not shutil.which("adb"):
        raise SystemExit("adb not found. Install Android platform-tools or add adb to PATH.")
    if serial and ":" in serial:
        adb_run(None, ["connect", serial], timeout=8)


def mask_value(key: str, value: Any, *, reveal: bool) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = str(text)
    if reveal:
        return text[:500]
    lowered = key.lower()
    if any(item in lowered for item in SECRET_KEYS) or looks_secret(text):
        if len(text) <= 6:
            return "***"
        return f"{text[:3]}***{text[-3:]}"
    return text[:500]


def looks_secret(text: str) -> bool:
    if len(text) < 24:
        return False
    if re.fullmatch(r"[A-Za-z0-9_\-\.=:/+]{24,}", text):
        return True
    return False


def keyword_category(key: str, keywords: Iterable[str]) -> str | None:
    lowered = key.lower()
    for item in keywords:
        if item.lower() in lowered:
            return item
    return None


def iter_json_fields(obj: Any, prefix: str = "$") -> Iterable[tuple[str, str, Any]]:
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield path, str(key), value
            yield from iter_json_fields(value, path)
    elif isinstance(obj, list):
        for index, value in enumerate(obj[:200]):
            path = f"{prefix}[{index}]"
            yield path, str(index), value
            yield from iter_json_fields(value, path)


def short_url(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme:
        return url[:220]
    path = parsed.path or "/"
    return f"{parsed.scheme}://{parsed.netloc}{path}"[:220]


def add_json_hits(
    analysis: Analysis,
    obj: Any,
    *,
    source: str,
    endpoint: str = "",
    http_status: int | None = None,
    reveal: bool = False,
) -> None:
    for path, key, value in iter_json_fields(obj):
        if isinstance(value, (dict, list)):
            continue
        env_category = keyword_category(key, ENV_KEYWORDS) or keyword_category(path, ENV_KEYWORDS)
        if env_category:
            analysis.env_fields.append(
                FieldHit(
                    source=source,
                    path=path,
                    key=key,
                    value=mask_value(key, value, reveal=reveal),
                    category=env_category,
                    endpoint=endpoint,
                )
            )
        risk_category = keyword_category(key, RISK_KEYWORDS) or keyword_category(path, RISK_KEYWORDS)
        value_text = str(value)
        value_risk = keyword_category(value_text, RISK_KEYWORDS)
        message_like = key.lower() in MESSAGE_KEYS and str(value).lower() not in {"", "ok", "true", "0", "success"}
        status_like = http_status is not None and (http_status < 200 or http_status >= 300)
        if risk_category or value_risk or message_like or status_like:
            analysis.risk_hits.append(
                RiskHit(
                    source=source,
                    path=path,
                    key=key,
                    value=mask_value(key, value, reveal=reveal),
                    endpoint=endpoint,
                    http_status=http_status,
                )
            )


def decode_text_payload(text: str | None, *, encoding: str | None = None) -> str:
    if not text:
        return ""
    if encoding and encoding.lower() == "base64":
        try:
            raw = base64.b64decode(text)
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
            return raw.decode("utf-8", errors="replace")
        except Exception:
            return text
    return text


def maybe_json(text: str) -> Any | None:
    data = text.strip()
    if not data:
        return None
    try:
        return json.loads(data)
    except Exception:
        return None


def params_from_url(url: str) -> dict[str, str]:
    parsed = urlparse(url)
    return dict(parse_qsl(parsed.query, keep_blank_values=True))


def analyze_har(path: Path, analysis: Analysis, *, reveal: bool) -> None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        analysis.notes.append(f"Failed to parse HAR {path}: {exc}")
        return
    entries = ((payload.get("log") or {}).get("entries") or []) if isinstance(payload, dict) else []
    for index, entry in enumerate(entries):
        request = entry.get("request") or {}
        response = entry.get("response") or {}
        method = str(request.get("method") or "")
        url = str(request.get("url") or "")
        status = response.get("status")
        try:
            status_int = int(status) if status is not None else None
        except Exception:
            status_int = None
        endpoint = short_url(url)
        analysis.endpoints.append(EndpointHit(method=method, url=endpoint, status=status_int, source=str(path)))

        query = params_from_url(url)
        if query:
            add_json_hits(
                analysis,
                query,
                source=f"{path}#entry[{index}].request.query",
                endpoint=endpoint,
                http_status=status_int,
                reveal=reveal,
            )

        post_data = request.get("postData") or {}
        post_text = decode_text_payload(str(post_data.get("text") or ""), encoding=post_data.get("encoding"))
        post_json = maybe_json(post_text)
        if post_json is not None:
            add_json_hits(
                analysis,
                post_json,
                source=f"{path}#entry[{index}].request.body",
                endpoint=endpoint,
                reveal=reveal,
            )

        content = response.get("content") or {}
        body_text = decode_text_payload(str(content.get("text") or ""), encoding=content.get("encoding"))
        body_json = maybe_json(body_text)
        if body_json is not None:
            add_json_hits(
                analysis,
                body_json,
                source=f"{path}#entry[{index}].response.body",
                endpoint=endpoint,
                http_status=status_int,
                reveal=reveal,
            )
        elif status_int is not None and (status_int < 200 or status_int >= 300):
            analysis.risk_hits.append(
                RiskHit(
                    source=str(path),
                    path=f"entry[{index}].response.status",
                    key="http_status",
                    value=str(status_int),
                    endpoint=endpoint,
                    http_status=status_int,
                )
            )


def analyze_json_or_jsonl(path: Path, analysis: Analysis, *, reveal: bool) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    parsed = maybe_json(text)
    if parsed is not None:
        if analyze_app_layer_payload(parsed, analysis, source=str(path), reveal=reveal):
            return
        add_json_hits(analysis, parsed, source=str(path), reveal=reveal)
        return
    for line_number, line in enumerate(text.splitlines(), start=1):
        parsed_line = maybe_json(line)
        if parsed_line is not None:
            if analyze_app_layer_payload(parsed_line, analysis, source=f"{path}:{line_number}", reveal=reveal):
                continue
            add_json_hits(analysis, parsed_line, source=f"{path}:{line_number}", reveal=reveal)


def parse_status(value: Any) -> int | None:
    try:
        return int(str(value))
    except Exception:
        return None


def analyze_app_layer_payload(payload: Any, analysis: Analysis, *, source: str, reveal: bool) -> bool:
    if isinstance(payload, list):
        handled = False
        for index, item in enumerate(payload):
            handled = analyze_app_layer_payload(item, analysis, source=f"{source}[{index}]", reveal=reveal) or handled
        return handled
    if not isinstance(payload, dict):
        return False

    event_type = str(payload.get("type") or "")
    if event_type not in {"http_request", "http_response", "http_response_body", "native_tls", "ui_prompt"}:
        return False

    url = str(payload.get("url") or "")
    endpoint = short_url(url) if url else ""
    status = parse_status(payload.get("code") or payload.get("status"))
    if event_type.startswith("http"):
        analysis.endpoints.append(
            EndpointHit(method=str(payload.get("method") or ""), url=endpoint or event_type, status=status, source=source)
        )

    body = str(payload.get("body") or payload.get("data") or payload.get("text") or "")
    if event_type == "ui_prompt":
        text = str(payload.get("text") or body or payload.get("source") or "")
        if text and keyword_category(text, RISK_KEYWORDS):
            analysis.risk_hits.append(
                RiskHit(
                    source=source,
                    path="$.text",
                    key="ui_prompt",
                    value=mask_value("ui_prompt", text, reveal=reveal),
                    endpoint=str(payload.get("source") or ""),
                    http_status=status,
                )
            )
        return True

    parsed_body = maybe_json(body)
    if parsed_body is not None:
        add_json_hits(
            analysis,
            parsed_body,
            source=source,
            endpoint=endpoint or event_type,
            http_status=status,
            reveal=reveal,
        )
    elif body and keyword_category(body, RISK_KEYWORDS):
        analysis.risk_hits.append(
            RiskHit(
                source=source,
                path="$.body",
                key=event_type,
                value=mask_value(event_type, body, reveal=reveal),
                endpoint=endpoint,
                http_status=status,
            )
        )
    elif status is not None and (status < 200 or status >= 300):
        analysis.risk_hits.append(
            RiskHit(
                source=source,
                path="$.code",
                key="http_status",
                value=str(status),
                endpoint=endpoint,
                http_status=status,
            )
        )
    return True


def analyze_ui_xml(path: Path, analysis: Analysis, *, reveal: bool) -> None:
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        analysis.notes.append(f"Failed to parse XML {path}: {exc}")
        return
    seen: set[str] = set()
    for node in root.iter():
        for key in ("text", "content-desc"):
            value = html.unescape(node.attrib.get(key, "")).strip()
            if not value or value in seen:
                continue
            seen.add(value)
            if keyword_category(value, RISK_KEYWORDS):
                analysis.risk_hits.append(
                    RiskHit(
                        source=str(path),
                        path=f"@{key}",
                        key=key,
                        value=mask_value(key, value, reveal=reveal),
                        endpoint="ui_xml",
                    )
                )


def analyze_log(path: Path, analysis: Analysis) -> None:
    keywords = tuple(sorted(set(RISK_KEYWORDS + ENV_KEYWORDS + ("xhs", "xiaohongshu", "rednote", "xingin"))))
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return
    for line_number, line in enumerate(lines, start=1):
        lowered = line.lower()
        matched = [item for item in keywords if item.lower() in lowered]
        if matched:
            analysis.log_hits.append(
                {
                    "source": str(path),
                    "line": str(line_number),
                    "keywords": ",".join(matched[:8]),
                    "text": line[:500],
                }
            )
            if len(analysis.log_hits) >= 1000:
                break


def parse_dns_names(data: bytes) -> list[str]:
    if len(data) < 12:
        return []
    try:
        qdcount = struct.unpack("!H", data[4:6])[0]
    except Exception:
        return []
    offset = 12
    names: list[str] = []
    for _ in range(min(qdcount, 20)):
        labels: list[str] = []
        jumped = False
        jump_count = 0
        start_offset = offset
        while offset < len(data):
            length = data[offset]
            if length == 0:
                offset += 1
                break
            if length & 0xC0 == 0xC0:
                if offset + 1 >= len(data):
                    break
                pointer = ((length & 0x3F) << 8) | data[offset + 1]
                if not jumped:
                    start_offset = offset + 2
                offset = pointer
                jumped = True
                jump_count += 1
                if jump_count > 8:
                    break
                continue
            offset += 1
            label = data[offset : offset + length].decode("ascii", errors="ignore")
            labels.append(label)
            offset += length
        if labels:
            names.append(".".join(labels).lower())
        offset = start_offset if jumped else offset
        offset += 4
    return names


def decode_tls_name(data: bytes) -> str:
    try:
        return data.decode("idna").lower()
    except UnicodeError:
        return data.decode("ascii", errors="ignore").lower()


def parse_tls_client_hello(payload: bytes) -> tuple[str | None, list[str]]:
    if len(payload) < 9 or payload[0] != 22:
        return None, []
    record_length = struct.unpack("!H", payload[3:5])[0]
    body = payload[5 : 5 + record_length]
    if len(body) < 42 or body[0] != 1:
        return None, []
    offset = 4
    offset += 2  # client version
    offset += 32  # random
    if offset >= len(body):
        return None, []
    session_len = body[offset]
    offset += 1 + session_len
    if offset + 2 > len(body):
        return None, []
    cipher_len = struct.unpack("!H", body[offset : offset + 2])[0]
    offset += 2 + cipher_len
    if offset >= len(body):
        return None, []
    comp_len = body[offset]
    offset += 1 + comp_len
    if offset + 2 > len(body):
        return None, []
    extensions_len = struct.unpack("!H", body[offset : offset + 2])[0]
    offset += 2
    end = min(len(body), offset + extensions_len)
    server_name: str | None = None
    alpns: list[str] = []
    while offset + 4 <= end:
        ext_type, ext_len = struct.unpack("!HH", body[offset : offset + 4])
        offset += 4
        ext = body[offset : offset + ext_len]
        offset += ext_len
        if ext_type == 0 and len(ext) >= 5:
            list_len = struct.unpack("!H", ext[:2])[0]
            pos = 2
            while pos + 3 <= min(len(ext), 2 + list_len):
                name_type = ext[pos]
                name_len = struct.unpack("!H", ext[pos + 1 : pos + 3])[0]
                pos += 3
                name = decode_tls_name(ext[pos : pos + name_len])
                pos += name_len
                if name_type == 0 and name:
                    server_name = name.lower()
        elif ext_type == 16 and len(ext) >= 2:
            list_len = struct.unpack("!H", ext[:2])[0]
            pos = 2
            while pos < min(len(ext), 2 + list_len):
                item_len = ext[pos]
                pos += 1
                item = ext[pos : pos + item_len].decode("ascii", errors="ignore")
                pos += item_len
                if item:
                    alpns.append(item)
    return server_name, alpns


def parse_http_payload(payload: bytes) -> tuple[str | None, str | None]:
    if not payload:
        return None, None
    prefix = payload[:16].upper()
    if not (
        prefix.startswith(b"GET ")
        or prefix.startswith(b"POST ")
        or prefix.startswith(b"PUT ")
        or prefix.startswith(b"HEAD ")
        or prefix.startswith(b"DELETE ")
        or prefix.startswith(b"PATCH ")
    ):
        return None, None
    text = payload[:4096].decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    request_line = lines[0] if lines else ""
    host = None
    for line in lines[1:]:
        if line.lower().startswith("host:"):
            host = line.split(":", 1)[1].strip().lower()
            break
    return request_line, host


def parse_ip_packet(packet: bytes, linktype: int, summary: PcapSummary) -> None:
    eth_type = None
    offset = 0
    if linktype == 1:  # Ethernet
        if len(packet) < 14:
            return
        eth_type = struct.unpack("!H", packet[12:14])[0]
        offset = 14
    elif linktype == 113:  # Linux cooked capture v1
        if len(packet) < 16:
            return
        eth_type = struct.unpack("!H", packet[14:16])[0]
        offset = 16
    elif linktype == 276:  # Linux cooked capture v2
        if len(packet) < 20:
            return
        eth_type = struct.unpack("!H", packet[0:2])[0]
        offset = 20
    elif linktype == 101:  # Raw IP
        if packet and packet[0] >> 4 == 4:
            parse_ipv4(packet, summary)
        elif packet and packet[0] >> 4 == 6:
            parse_ipv6(packet, summary)
        return
    elif linktype in {228, 229}:  # IPv4 / IPv6 without link-layer header
        if linktype == 228:
            parse_ipv4(packet, summary)
        else:
            parse_ipv6(packet, summary)
        return
    else:
        return

    if eth_type == 0x0800:
        parse_ipv4(packet[offset:], summary)
    elif eth_type == 0x86DD:
        parse_ipv6(packet[offset:], summary)


def parse_ipv4(data: bytes, summary: PcapSummary) -> None:
    if len(data) < 20:
        return
    version = data[0] >> 4
    if version != 4:
        return
    ihl = (data[0] & 0x0F) * 4
    if len(data) < ihl:
        return
    proto = data[9]
    src = str(ipaddress.ip_address(data[12:16]))
    dst = str(ipaddress.ip_address(data[16:20]))
    payload = data[ihl:]
    parse_transport(proto, src, dst, payload, summary)


def parse_ipv6(data: bytes, summary: PcapSummary) -> None:
    if len(data) < 40 or data[0] >> 4 != 6:
        return
    proto = data[6]
    src = str(ipaddress.ip_address(data[8:24]))
    dst = str(ipaddress.ip_address(data[24:40]))
    parse_transport(proto, src, dst, data[40:], summary)


def parse_transport(proto: int, src: str, dst: str, data: bytes, summary: PcapSummary) -> None:
    if proto == 6 and len(data) >= 20:
        src_port, dst_port = struct.unpack("!HH", data[:4])
        data_offset = (data[12] >> 4) * 4
        if data_offset > len(data):
            return
        flow = f"{src}:{src_port}->{dst}:{dst_port}"
        summary.tcp_flows[flow] += 1
        payload = data[data_offset:]
        sni, _alpns = parse_tls_client_hello(payload)
        if sni:
            summary.tls_sni[sni] += 1
        request_line, host = parse_http_payload(payload)
        if host:
            summary.http_hosts[host] += 1
            summary.http_requests.append(
                {"host": host, "request": request_line or "", "flow": flow}
            )
    elif proto == 17 and len(data) >= 8:
        src_port, dst_port, length = struct.unpack("!HHH", data[:6])
        flow = f"{src}:{src_port}->{dst}:{dst_port}"
        summary.udp_flows[flow] += 1
        payload = data[8 : min(len(data), length)]
        if src_port == 53 or dst_port == 53:
            for name in parse_dns_names(payload):
                summary.dns_names[name] += 1


def analyze_pcap(path: Path) -> PcapSummary:
    summary = PcapSummary()
    try:
        with path.open("rb") as fh:
            header = fh.read(24)
            if len(header) < 24:
                summary.errors.append("pcap header too short")
                return summary
            magic = header[:4]
            if magic == b"\xd4\xc3\xb2\xa1":
                endian = "<"
            elif magic == b"\xa1\xb2\xc3\xd4":
                endian = ">"
            elif magic == b"\x4d\x3c\xb2\xa1":
                endian = "<"
            elif magic == b"\xa1\xb2\x3c\x4d":
                endian = ">"
            else:
                summary.errors.append(f"unsupported pcap magic {magic.hex()}")
                return summary
            _version_major, _version_minor, _thiszone, _sigfigs, _snaplen, network = struct.unpack(
                endian + "HHIIII", header[4:24]
            )
            while True:
                packet_header = fh.read(16)
                if not packet_header:
                    break
                if len(packet_header) < 16:
                    summary.errors.append("truncated packet header")
                    break
                ts_sec, ts_usec, incl_len, _orig_len = struct.unpack(endian + "IIII", packet_header)
                packet = fh.read(incl_len)
                if len(packet) < incl_len:
                    summary.errors.append("truncated packet body")
                    break
                packet_ts = float(ts_sec) + (float(ts_usec) / 1_000_000.0)
                if summary.first_ts is None:
                    summary.first_ts = packet_ts
                summary.last_ts = packet_ts
                summary.packets += 1
                parse_ip_packet(packet, int(network), summary)
    except Exception as exc:
        summary.errors.append(f"{type(exc).__name__}: {exc}")
    return summary


def parse_flow_endpoint(endpoint: str) -> tuple[str, int] | None:
    try:
        host, port_text = endpoint.rsplit(":", 1)
        return host, int(port_text)
    except Exception:
        return None


def iter_flow_parts(counter: collections.Counter[str]) -> Iterable[tuple[str, int, str, int, int]]:
    for flow, count in counter.items():
        try:
            src_text, dst_text = flow.split("->", 1)
        except ValueError:
            continue
        src = parse_flow_endpoint(src_text)
        dst = parse_flow_endpoint(dst_text)
        if not src or not dst:
            continue
        yield src[0], src[1], dst[0], dst[1], count


def ip_in_net(ip_text: str, network: ipaddress._BaseNetwork) -> bool:
    try:
        return ipaddress.ip_address(ip_text) in network
    except ValueError:
        return False


def count_domain_suffix(counter: collections.Counter[str], suffix: str) -> int:
    suffix = suffix.lower()
    total = 0
    for value, count in counter.items():
        name = value.lower().rstrip(".")
        if name == suffix or name.endswith(f".{suffix}"):
            total += count
    return total


def pcap_reuse_stability(summary: PcapSummary) -> dict[str, Any]:
    fake_ip_hits = 0
    proxy_marker_hits = 0
    dot_hits = 0
    target_ports: collections.Counter[str] = collections.Counter()

    for counter in (summary.tcp_flows, summary.udp_flows):
        for src, src_port, dst, dst_port, count in iter_flow_parts(counter):
            if ip_in_net(src, FAKE_IP_NET) or ip_in_net(dst, FAKE_IP_NET):
                fake_ip_hits += count
            if src == PROXY_MARKER_IP or dst == PROXY_MARKER_IP:
                proxy_marker_hits += count
            if src_port == DOT_PORT or dst_port == DOT_PORT:
                dot_hits += count
            if dst_port in JPUSH_CONTEXT_PORTS:
                target_ports[str(dst_port)] += count

    all_domains = summary.dns_names + summary.tls_sni + summary.http_hosts
    xhs_domains = {
        domain: count_domain_suffix(all_domains, domain)
        for domain in XHS_PUBLISH_DOMAINS
    }
    jpush_domains = {
        domain: count_domain_suffix(all_domains, domain)
        for domain in JPUSH_REFRESH_DOMAINS
    }

    strong_jpush_port_hits = sum(target_ports[str(port)] for port in JPUSH_STRONG_PORTS)
    jpush_domain_hits = sum(jpush_domains.values())
    missing_xhs_domains = [domain for domain, count in xhs_domains.items() if count <= 0]

    findings: list[str] = []
    status = "pass"
    if fake_ip_hits or proxy_marker_hits or dot_hits:
        status = "fail"
        findings.append("hard_network_marker")
    if strong_jpush_port_hits:
        status = "fail"
        findings.append("jpush_strong_ports")
    if jpush_domain_hits and strong_jpush_port_hits:
        status = "fail"
        findings.append("jpush_refresh_cluster")
    elif jpush_domain_hits and target_ports.get("19000", 0):
        if status == "pass":
            status = "warn"
        findings.append("jpush_context_only")
    if missing_xhs_domains:
        if status == "pass":
            status = "warn"
        findings.append("missing_publish_domains")

    return {
        "status": status,
        "findings": findings,
        "hard_network": {
            "fake_ip_198_18_hits": fake_ip_hits,
            "proxy_marker_10_8_0_1_hits": proxy_marker_hits,
            "dot_853_hits": dot_hits,
        },
        "xhs_publish_domains": xhs_domains,
        "missing_xhs_publish_domains": missing_xhs_domains,
        "jpush_easymessage": {
            "domains": jpush_domains,
            "target_ports": {str(port): target_ports.get(str(port), 0) for port in JPUSH_CONTEXT_PORTS},
            "strong_port_hits": strong_jpush_port_hits,
            "domain_hits": jpush_domain_hits,
        },
    }


def verdict_status(*, pcap_statuses: Iterable[str], analysis: Analysis) -> tuple[str, list[str]]:
    findings: list[str] = []
    status_rank = {"pass": 0, "warn": 1, "fail": 2}
    status = "pass"

    for item in pcap_statuses:
        if status_rank.get(item, 0) > status_rank[status]:
            status = item

    for note in analysis.notes:
        lowered = note.lower()
        if "denied" in lowered or "permission" in lowered or "error" in lowered or "exception" in lowered:
            findings.append("device_surface_error")
            status = "fail"
            break

    if analysis.log_hits:
        findings.append("logcat_hits")
        for hit in analysis.log_hits:
            text = f"{hit.get('keywords', '')} {hit.get('text', '')}".lower()
            if "denied" in text or "permission" in text or "error" in text or "exception" in text or "fail" in text:
                findings.append("logcat_error")
                status = "fail"
                break
        else:
            if status == "pass":
                status = "warn"

    if analysis.device_snapshot:
        findings.append("local_surface_present")
        for snapshot in analysis.device_snapshot.values():
            if snapshot.get("local_surface_error"):
                findings.append("local_surface_error")
                status = "fail"
                break
            surface = snapshot.get("local_surface") or {}
            errors = surface.get("errors") or []
            if errors:
                findings.append("local_surface_error")
                status = "fail"
                break
            counts = surface.get("counts") or {}
            low_counts = {
                key: {"observed": counts.get(key), "expected_min": minimum}
                for key, minimum in LOCAL_SURFACE_MINIMUMS.items()
                if int(counts.get(key) or 0) < minimum
            }
            if low_counts:
                findings.append("local_surface_thin")
                if status == "pass":
                    status = "warn"
                break

    return status, findings


def analysis_verdict(analysis: Analysis, *, mode: str) -> dict[str, Any]:
    findings: list[str] = []
    pcap_statuses: list[str] = []
    for summary in analysis.pcap.values():
        stability = pcap_reuse_stability(summary)
        pcap_statuses.append(stability["status"])
        findings.extend(stability["findings"])
        if mode == "publish-window" and stability["missing_xhs_publish_domains"]:
            findings.append("missing_publish_domains")
            pcap_statuses.append("fail")

    status, verdict_findings = verdict_status(pcap_statuses=pcap_statuses, analysis=analysis)
    findings.extend(verdict_findings)
    if mode == "publish-window" and "missing_publish_domains" in findings:
        status = "fail"

    if analysis.risk_hits:
        findings.append("risk_hits")
        status = "fail"

    if analysis.endpoints and status == "pass" and analysis.log_hits:
        # Log hits alone stay as a warning unless another signal already failed.
        status = "warn"

    findings = list(dict.fromkeys(findings))
    return {"mode": mode, "status": status, "findings": findings}


def adb_shell_text(serial: str | None, command: str, *, timeout: float = 30) -> tuple[int, str]:
    result = adb_shell(serial, command, timeout=timeout)
    text = result.stdout or ""
    if result.stderr:
        text = f"{text}\n[stderr]\n{result.stderr}"
    return result.returncode, text.strip()


def parse_shell_int(text: str) -> int | None:
    for token in text.replace("=", " ").split():
        try:
            return int(token)
        except ValueError:
            continue
    return None


def collect_local_surface(serial: str | None, device_dir: Path, *, package: str) -> dict[str, Any]:
    """Collect privacy-safe local Android surface evidence.

    The goal is to record whether common providers and system components look
    populated/available without exporting contacts, SMS bodies, phone numbers,
    file paths, cookies, or account content.
    """

    counts: dict[str, int | None] = {}
    errors: list[dict[str, str]] = []
    count_commands = {
        "contacts": "content query --uri content://com.android.contacts/contacts 2>/dev/null | grep -c '^Row:'",
        "raw_contacts": "content query --uri content://com.android.contacts/raw_contacts 2>/dev/null | grep -c '^Row:'",
        "sms": "content query --uri content://sms 2>/dev/null | grep -c '^Row:'",
        "call_log": "content query --uri content://call_log/calls 2>/dev/null | grep -c '^Row:'",
        "media_images": "content query --uri content://media/external/images/media 2>/dev/null | grep -c '^Row:'",
        "media_video": "content query --uri content://media/external/video/media 2>/dev/null | grep -c '^Row:'",
        "media_audio": "content query --uri content://media/external/audio/media 2>/dev/null | grep -c '^Row:'",
        "storage_media_files": "find /sdcard/DCIM/Camera /sdcard/Pictures/Screenshots /sdcard/Pictures /sdcard/Movies /sdcard/Download -type f 2>/dev/null | wc -l",
        "installed_packages": "pm list packages 2>/dev/null | wc -l",
        "usage_stats_xhs_lines": f"dumpsys usagestats 2>/dev/null | grep -F {shlex.quote(package)} | wc -l",
    }
    for key, command in count_commands.items():
        code, text = adb_shell_text(serial, command, timeout=40)
        value = parse_shell_int(text)
        counts[key] = value
        if code != 0:
            errors.append({"key": key, "error": text[:300]})

    setting_commands = {
        "device_name": "settings get global device_name",
        "bluetooth_name_secure": "settings get secure bluetooth_name",
        "bluetooth_name_system": "settings get system bluetooth_name",
        "default_input_method": "settings get secure default_input_method",
        "enabled_input_methods": "settings get secure enabled_input_methods",
        "enabled_accessibility_services": "settings get secure enabled_accessibility_services",
        "location_mode": "settings get secure location_mode",
        "mock_location": "settings get secure mock_location",
        "private_dns_mode": "settings get global private_dns_mode",
        "wifi_on": "settings get global wifi_on",
        "wifi_scan_always_enabled": "settings get global wifi_scan_always_enabled",
    }
    settings: dict[str, str] = {}
    for key, command in setting_commands.items():
        _code, text = adb_shell_text(serial, command, timeout=20)
        settings[key] = text.splitlines()[0] if text else ""

    required_packages = (
        "com.xingin.xhs",
        "com.android.contacts",
        "com.android.providers.contacts",
        "com.android.providers.media",
        "com.android.gallery3d",
        "com.android.photopicker",
        "com.google.android.webview",
        "com.google.android.gms",
        "com.android.vending",
        "com.samsung.android.deviceidservice",
    )
    package_presence: dict[str, bool] = {}
    for pkg in required_packages:
        code, text = adb_shell_text(serial, f"pm path {shlex.quote(pkg)} 2>/dev/null | head -1", timeout=20)
        package_presence[pkg] = code == 0 and text.startswith("package:")

    dir_command = (
        "for d in /sdcard/DCIM/Camera /sdcard/Pictures /sdcard/Pictures/Screenshots "
        "/sdcard/Movies /sdcard/Download /mnt/user/0 /mnt/runtime/default; "
        "do [ -d \"$d\" ] && echo \"$d=present\" || echo \"$d=missing\"; done"
    )
    _code, dir_text = adb_shell_text(serial, dir_command, timeout=20)
    storage_dirs = dict(line.split("=", 1) for line in dir_text.splitlines() if "=" in line)

    diagnostics: dict[str, str] = {}
    diagnostic_commands = {
        "webviewupdate": "cmd webviewupdate 2>/dev/null | head -80",
        "sensorservice_head": "dumpsys sensorservice 2>/dev/null | head -120",
        "location_head": "dumpsys location 2>/dev/null | head -120",
        "usage_stats_xhs": f"dumpsys usagestats 2>/dev/null | grep -F {shlex.quote(package)} | tail -80",
        "package_queries": f"dumpsys package {shlex.quote(package)} 2>/dev/null | grep -E 'queriesPackages|queriesIntents|usesLibraries|usesOptionalLibraries' | head -80",
    }
    for key, command in diagnostic_commands.items():
        _code, text = adb_shell_text(serial, command, timeout=40)
        diagnostics[key] = text[:12000]

    surface = {
        "collected_at": datetime.now().isoformat(timespec="seconds"),
        "privacy_note": "counts and component presence only; no contact/SMS/body/path export",
        "counts": counts,
        "settings": settings,
        "package_presence": package_presence,
        "storage_dirs": storage_dirs,
        "diagnostics": diagnostics,
        "errors": errors,
    }
    write_json(device_dir / "local_surface.json", surface)
    return surface


def collect_device_snapshot(
    serial: str | None,
    out_dir: Path,
    *,
    package: str,
    snapshot_name: str = "device",
) -> dict[str, Any]:
    ensure_adb(serial)
    device_dir = out_dir / snapshot_name
    device_dir.mkdir(parents=True, exist_ok=True)
    commands = {
        "adb_devices.txt": ["devices", "-l"],
        "getprop.txt": ["shell", "getprop"],
        "settings_secure.txt": ["shell", "settings list secure"],
        "settings_global.txt": ["shell", "settings list global"],
        "settings_system.txt": ["shell", "settings list system"],
        "package.txt": ["shell", f"dumpsys package {shlex.quote(package)}"],
        "appops.txt": ["shell", f"cmd appops get {shlex.quote(package)}"],
        "permissions.txt": ["shell", f"dumpsys package {shlex.quote(package)} | sed -n '/requested permissions:/,/install permissions:/p'"],
        "connectivity.txt": ["shell", "dumpsys connectivity"],
        "wifi.txt": ["shell", "dumpsys wifi"],
        "telephony.txt": ["shell", "dumpsys telephony.registry"],
        "netstats.txt": ["shell", "dumpsys netstats"],
        "ip_addr.txt": ["shell", "ip addr"],
        "ip_route.txt": ["shell", "ip route"],
        "date.txt": ["shell", "date; toybox date 2>/dev/null || true"],
        "focus.txt": ["shell", "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' || true"],
        "package_path.txt": ["shell", f"pm path {shlex.quote(package)}"],
    }
    manifest: dict[str, Any] = {"serial": serial or "", "package": package, "snapshot": snapshot_name, "files": {}, "errors": []}
    for filename, args in commands.items():
        try:
            result = adb_run(serial, args, timeout=40)
            text = ""
            if result.stdout:
                text += result.stdout
            if result.stderr:
                text += "\n[stderr]\n" + result.stderr
            write_text(device_dir / filename, text)
            manifest["files"][filename] = {"returncode": result.returncode, "bytes": len(text.encode("utf-8"))}
        except Exception as exc:
            manifest["errors"].append({"file": filename, "error": f"{type(exc).__name__}: {exc}"})
    try:
        surface = collect_local_surface(serial, device_dir, package=package)
        manifest["files"]["local_surface.json"] = {"returncode": 0, "bytes": len(json.dumps(surface).encode("utf-8"))}
    except Exception as exc:
        manifest["errors"].append({"file": "local_surface.json", "error": f"{type(exc).__name__}: {exc}"})
    write_json(device_dir / "manifest.json", manifest)
    return manifest


def start_logcat(serial: str | None, out_dir: Path, *, clear: bool) -> subprocess.Popen[Any] | None:
    ensure_adb(serial)
    if clear:
        adb_run(serial, ["logcat", "-c"], timeout=10)
    log_path = out_dir / "logcat.txt"
    log_file = log_path.open("wb")
    process = subprocess.Popen(adb_base(serial) + ["logcat", "-v", "threadtime"], stdout=log_file, stderr=subprocess.STDOUT)
    process._codex_log_file = log_file  # type: ignore[attr-defined]
    return process


def start_appops_timeline(
    serial: str | None,
    out_dir: Path,
    *,
    package: str,
    interval_seconds: float,
) -> subprocess.Popen[Any] | None:
    ensure_adb(serial)
    interval = max(1, int(interval_seconds))
    log_path = out_dir / "appops_timeline.txt"
    log_file = log_path.open("wb")
    command = (
        "while true; do "
        "echo \"=== $(date '+%Y-%m-%d %H:%M:%S %Z') ===\"; "
        f"cmd appops get {shlex.quote(package)} 2>/dev/null; "
        f"sleep {interval}; "
        "done"
    )
    process = subprocess.Popen(adb_base(serial) + ["shell", command], stdout=log_file, stderr=subprocess.STDOUT)
    process._codex_log_file = log_file  # type: ignore[attr-defined]
    return process


def find_device_tcpdump(serial: str | None, *, use_su: bool) -> str | None:
    probe = "command -v tcpdump || ls /system/bin/tcpdump /system/xbin/tcpdump /data/local/tmp/tcpdump 2>/dev/null | head -n 1"
    if use_su:
        probe = f"su -c {shlex.quote(probe)}"
    result = adb_shell(serial, probe, timeout=12)
    candidate = (result.stdout or "").strip().splitlines()
    return candidate[0].strip() if candidate else None


def start_device_tcpdump(
    serial: str | None,
    out_dir: Path,
    *,
    package: str,
    use_su: bool,
    capture_filter: str,
    snaplen: int,
) -> tuple[subprocess.Popen[Any] | None, str | None]:
    tcpdump_path = find_device_tcpdump(serial, use_su=use_su)
    if not tcpdump_path:
        write_text(out_dir / "tcpdump_device_error.txt", "tcpdump not found on device.\n")
        return None, None
    remote_path = f"/data/local/tmp/xhs_ctf_audit_{int(time.time())}.pcap"
    command = (
        f"rm -f {remote_path}; "
        f"{shlex.quote(tcpdump_path)} -i any -s {int(snaplen)} "
        f"-w {remote_path} {shlex.quote(capture_filter)}"
    )
    if use_su:
        command = f"su -c {shlex.quote(command)}"
    err_file = (out_dir / "tcpdump_device.log").open("wb")
    process = subprocess.Popen(adb_base(serial) + ["shell", command], stdout=err_file, stderr=subprocess.STDOUT)
    process._codex_log_file = err_file  # type: ignore[attr-defined]
    write_json(
        out_dir / "tcpdump_device_manifest.json",
        {
            "remote_path": remote_path,
            "package": package,
            "su": use_su,
            "filter": capture_filter,
            "snaplen": int(snaplen),
        },
    )
    return process, remote_path


def stop_process(process: subprocess.Popen[Any] | None, *, timeout_seconds: float = 5) -> None:
    if not process:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=timeout_seconds)
    log_file = getattr(process, "_codex_log_file", None)
    if log_file:
        try:
            log_file.close()
        except Exception:
            pass
    err_file = getattr(process, "_codex_err_file", None)
    if err_file:
        try:
            err_file.close()
        except Exception:
            pass


def pull_device_pcap(serial: str | None, remote_path: str | None, out_dir: Path, *, use_su: bool) -> Path | None:
    if not remote_path:
        return None
    if use_su:
        adb_shell(serial, f"su -c {shlex.quote('pkill -INT tcpdump || killall -INT tcpdump || true')}", timeout=10)
        adb_shell(serial, f"su -c {shlex.quote(f'chmod 644 {remote_path} || true')}", timeout=10)
    else:
        adb_shell(serial, "pkill -INT tcpdump || killall -INT tcpdump || true", timeout=10)
    time.sleep(1.5)
    local_path = out_dir / "device_capture.pcap"
    result = adb_run(serial, ["pull", remote_path, str(local_path)], timeout=60)
    write_text(out_dir / "adb_pull_pcap.log", (result.stdout or "") + "\n" + (result.stderr or ""))
    if local_path.exists() and local_path.stat().st_size > 24:
        return local_path
    return None


def start_local_tcpdump(interface: str, out_dir: Path, *, capture_filter: str, snaplen: int) -> subprocess.Popen[Any] | None:
    tcpdump = shutil.which("tcpdump") or "/usr/sbin/tcpdump"
    if not Path(tcpdump).exists():
        write_text(out_dir / "tcpdump_local_error.txt", "tcpdump not found on host.\n")
        return None
    pcap_path = out_dir / "local_capture.pcap"
    log_file = (out_dir / "tcpdump_local.log").open("wb")
    process = subprocess.Popen(
        [tcpdump, "-i", interface, "-s", str(int(snaplen)), "-w", str(pcap_path), capture_filter],
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    process._codex_log_file = log_file  # type: ignore[attr-defined]
    return process


def run_publish_command(command: str, out_dir: Path) -> int:
    stdout_file = (out_dir / "publish_command.stdout.log").open("wb")
    stderr_file = (out_dir / "publish_command.stderr.log").open("wb")
    process = subprocess.Popen(command, shell=True, cwd=str(project_root()), stdout=stdout_file, stderr=stderr_file)
    try:
        return process.wait()
    finally:
        stdout_file.close()
        stderr_file.close()


def start_app_layer_audit(args: argparse.Namespace, out_dir: Path) -> subprocess.Popen[Any] | None:
    script = project_root() / "tools" / "xhs_app_layer_audit.py"
    if not script.exists():
        write_json(
            out_dir / "app_layer_manifest.json",
            {"enabled": True, "status": "missing_tool", "tool": str(script)},
        )
        return None
    app_layer_duration = int(args.app_layer_duration)
    if app_layer_duration <= 0:
        app_layer_duration = int(float(args.duration) + float(args.start_delay) + 30)
        if args.publish_cmd:
            app_layer_duration = max(app_layer_duration, 1800)
    command = [
        sys.executable,
        str(script),
        "--serial",
        args.serial,
        "--package",
        args.package,
        "--frida-host",
        args.app_layer_frida_host,
        "--label",
        f"{args.label}_app_layer",
        "--out-root",
        str(out_dir / "app_layer"),
        "--duration",
        str(max(1, app_layer_duration)),
        "--max-body",
        str(args.app_layer_max_body),
    ]
    if args.app_layer_capture_bodies:
        command.append("--capture-bodies")
    if args.app_layer_native_tls:
        command.append("--native-tls")
    if args.app_layer_start_app:
        command.append("--start-app")
    if args.app_layer_reveal:
        command.append("--reveal")

    stdout_file = (out_dir / "app_layer.stdout.log").open("wb")
    stderr_file = (out_dir / "app_layer.stderr.log").open("wb")
    process = subprocess.Popen(command, cwd=str(project_root()), stdout=stdout_file, stderr=stderr_file)
    process._codex_log_file = stdout_file  # type: ignore[attr-defined]
    process._codex_err_file = stderr_file  # type: ignore[attr-defined]
    write_json(
        out_dir / "app_layer_manifest.json",
        {
            "enabled": True,
            "status": "started",
            "command": command,
            "out_root": str(out_dir / "app_layer"),
            "capture_bodies": bool(args.app_layer_capture_bodies),
            "native_tls": bool(args.app_layer_native_tls),
            "frida_host": args.app_layer_frida_host,
            "max_body": int(args.app_layer_max_body),
            "duration_seconds": max(1, app_layer_duration),
        },
    )
    return process


def runtime_proxy_is_enabled(status_payload: dict[str, Any]) -> bool:
    data = status_payload.get("data") if isinstance(status_payload, dict) else {}
    if not isinstance(data, dict):
        data = {}
    for candidate in (data.get("status"), status_payload.get("status")):
        try:
            if int(candidate) in {1, 2}:
                return True
        except Exception:
            continue
    return any(str(data.get(field) or "").strip() for field in ("addr", "ip", "proxy", "proxyUrl", "endpoint"))


def runtime_api_base_from_serial(serial: str, runtime_api_port: int | None) -> str:
    if ":" not in serial:
        raise ValueError("runtime proxy guard needs a TCP serial like 192.168.2.125:30000")
    host, adb_port_text = serial.rsplit(":", 1)
    adb_port = int(adb_port_text)
    api_port = int(runtime_api_port) if runtime_api_port else adb_port + 1
    return f"http://{host}:{api_port}"


def runtime_proxy_request(base_url: str, path: str) -> dict[str, Any]:
    with urlopen(f"{base_url}{path}", timeout=10) as response:
        body = response.read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(body)
    except Exception:
        parsed = {"raw": body}
    if isinstance(parsed, dict):
        return parsed
    return {"data": parsed}


def guard_runtime_proxy(args: argparse.Namespace, out_dir: Path) -> dict[str, Any]:
    policy = str(getattr(args, "runtime_proxy_policy", "observe") or "observe")
    result: dict[str, Any] = {
        "enabled": bool(args.runtime_proxy_guard),
        "policy": policy,
        "success": True,
        "stopped": False,
    }
    if not args.runtime_proxy_guard:
        result["status"] = "disabled_by_arg"
        write_json(out_dir / "runtime_proxy_guard.json", result)
        return result
    if not args.serial:
        result["status"] = "skipped_no_serial"
        write_json(out_dir / "runtime_proxy_guard.json", result)
        return result

    try:
        base_url = runtime_api_base_from_serial(args.serial, args.runtime_api_port)
        result["api_base_url"] = base_url
        before = runtime_proxy_request(base_url, "/proxy")
        result["before"] = before
        enabled_before = runtime_proxy_is_enabled(before)
        result["enabled_before"] = enabled_before
        if enabled_before and policy == "observe":
            result["status"] = "observed_enabled"
            result["reason"] = "runtime_proxy_enabled"
            write_json(out_dir / "runtime_proxy_guard.json", result)
            return result
        if enabled_before and policy == "fail-fast":
            result["success"] = False
            result["status"] = "fail"
            result["reason"] = "runtime_proxy_enabled"
            write_json(out_dir / "runtime_proxy_guard.json", result)
            return result
        if enabled_before and policy == "repair":
            result["stop_result"] = runtime_proxy_request(base_url, "/proxy?cmd=3")
            result["stopped"] = True
            time.sleep(1.5)
        after = runtime_proxy_request(base_url, "/proxy")
        result["after"] = after
        result["enabled_after"] = runtime_proxy_is_enabled(after)
        result["success"] = not result["enabled_after"]
        result["status"] = "pass" if result["success"] else "fail"
        if not result["success"]:
            result["reason"] = "runtime_proxy_still_enabled"
    except Exception as exc:
        result.update(
            {
                "success": False,
                "status": "error",
                "reason": f"{type(exc).__name__}: {exc}",
            }
        )
    write_json(out_dir / "runtime_proxy_guard.json", result)
    return result


def cmd_capture(args: argparse.Namespace) -> int:
    out_dir = make_out_dir(Path(args.out) if args.out else None, args.label)
    write_json(
        out_dir / "capture_manifest.json",
        {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "serial": args.serial or "",
            "package": args.package,
            "duration_seconds": args.duration,
            "device_pcap": args.device_pcap,
            "local_interface": args.local_interface or "",
            "publish_cmd": args.publish_cmd or "",
            "appops_timeline": args.appops_timeline,
            "local_surface": args.snapshot,
            "pcap_filter": args.pcap_filter,
            "pcap_snaplen": args.pcap_snaplen,
            "app_layer_audit": args.app_layer_audit,
            "runtime_proxy_guard": args.runtime_proxy_guard,
            "runtime_proxy_policy": args.runtime_proxy_policy,
            "runtime_api_port": args.runtime_api_port,
        },
    )
    print(f"[audit] output: {out_dir}")

    if args.serial:
        ensure_adb(args.serial)
    if args.snapshot and args.serial:
        print("[audit] collecting pre-capture device snapshot")
        collect_device_snapshot(args.serial, out_dir, package=args.package, snapshot_name="device_pre")

    print("[audit] checking runtime proxy guard")
    runtime_proxy_result = guard_runtime_proxy(args, out_dir)
    if not runtime_proxy_result.get("success"):
        print(f"[audit] aborting capture: {runtime_proxy_result.get('reason') or 'runtime proxy guard failed'}")
        return 2

    logcat_process = None
    if args.logcat and args.serial:
        print("[audit] starting logcat")
        logcat_process = start_logcat(args.serial, out_dir, clear=args.clear_logcat)

    appops_timeline_process = None
    if args.appops_timeline and args.serial:
        print("[audit] starting appops timeline")
        appops_timeline_process = start_appops_timeline(
            args.serial,
            out_dir,
            package=args.package,
            interval_seconds=args.appops_interval,
        )

    app_layer_process = None
    if args.app_layer_audit and args.serial:
        print("[audit] starting app-layer plaintext audit")
        app_layer_process = start_app_layer_audit(args, out_dir)

    device_tcpdump_process = None
    remote_pcap = None
    if args.device_pcap and args.serial:
        print("[audit] starting device tcpdump")
        device_tcpdump_process, remote_pcap = start_device_tcpdump(
            args.serial,
            out_dir,
            package=args.package,
            use_su=args.su,
            capture_filter=args.pcap_filter,
            snaplen=args.pcap_snaplen,
        )

    local_tcpdump_process = None
    if args.local_interface:
        print(f"[audit] starting host tcpdump on {args.local_interface}")
        local_tcpdump_process = start_local_tcpdump(
            args.local_interface,
            out_dir,
            capture_filter=args.pcap_filter,
            snaplen=args.pcap_snaplen,
        )

    try:
        if args.start_delay > 0:
            time.sleep(float(args.start_delay))
        if args.publish_cmd:
            print("[audit] running publish command")
            code = run_publish_command(args.publish_cmd, out_dir)
            write_json(out_dir / "publish_command_manifest.json", {"returncode": code})
            if args.duration > 0:
                time.sleep(float(args.duration))
        else:
            print(f"[audit] waiting {args.duration} seconds; perform the CTF action now")
            time.sleep(float(args.duration))
    finally:
        print("[audit] stopping captures")
        stop_process(local_tcpdump_process)
        if device_tcpdump_process:
            stop_process(device_tcpdump_process)
            pull_device_pcap(args.serial, remote_pcap, out_dir, use_su=args.su)
        stop_process(appops_timeline_process)
        stop_process(logcat_process)
        if app_layer_process:
            stop_process(app_layer_process, timeout_seconds=12)
            manifest_path = out_dir / "app_layer_manifest.json"
            manifest = {}
            if manifest_path.exists():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except Exception:
                    manifest = {}
            manifest.update({"enabled": True, "returncode": app_layer_process.returncode})
            write_json(manifest_path, manifest)
        if args.snapshot and args.serial:
            print("[audit] collecting post-capture device snapshot")
            collect_device_snapshot(args.serial, out_dir, package=args.package, snapshot_name="device_post")

    print("[audit] capture complete")
    return 0


def load_device_snapshot(input_paths: list[Path], analysis: Analysis, *, reveal: bool) -> None:
    for base in input_paths:
        if not base.is_dir():
            continue
        device_dirs = [base / "device", base / "device_pre", base / "device_post"]
        for device_dir in device_dirs:
            if not device_dir.exists():
                continue
            snapshot: dict[str, Any] = {}
            for name in (
                "getprop.txt",
                "settings_secure.txt",
                "settings_global.txt",
                "settings_system.txt",
                "appops.txt",
                "permissions.txt",
                "local_surface.json",
            ):
                path = device_dir / name
                if not path.exists():
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                snapshot[name] = {"lines": len(text.splitlines()), "bytes": len(text.encode("utf-8"))}
                if name == "getprop.txt":
                    props = parse_getprop(text)
                    snapshot["selected_props"] = {
                        key: mask_value(key, value, reveal=reveal)
                        for key, value in props.items()
                        if key.startswith(("ro.product", "ro.build", "persist.sys", "gsm.", "net."))
                    }
                elif name.startswith("settings_"):
                    settings = parse_key_values(text)
                    hits = {
                        key: mask_value(key, value, reveal=reveal)
                        for key, value in settings.items()
                        if keyword_category(key, ENV_KEYWORDS)
                    }
                    snapshot[name.replace(".txt", "_env_keys")] = hits
                elif name == "local_surface.json":
                    try:
                        snapshot["local_surface"] = json.loads(text)
                    except json.JSONDecodeError:
                        snapshot["local_surface_error"] = "invalid json"
            analysis.device_snapshot[str(device_dir)] = snapshot


def parse_getprop(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"\[([^\]]+)\]: \[(.*)\]$", line.strip())
        if match:
            result[match.group(1)] = match.group(2)
    return result


def parse_key_values(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result


def collect_input_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            for candidate in path.rglob("*"):
                if "analysis" in candidate.parts or candidate.name in {"analysis_summary.json", "analysis_report.md"}:
                    continue
                if candidate.is_file() and candidate.suffix.lower() in {".har", ".json", ".jsonl", ".log", ".txt", ".pcap", ".xml"}:
                    files.append(candidate)
        elif path.is_file():
            files.append(path)
    return sorted(set(files))


def cmd_analyze(args: argparse.Namespace) -> int:
    inputs = [Path(item).resolve() for item in args.input]
    out_dir = Path(args.out).resolve() if args.out else make_out_dir(None, "analysis")
    out_dir.mkdir(parents=True, exist_ok=True)
    analysis = Analysis(inputs=[str(item) for item in inputs])
    load_device_snapshot(inputs, analysis, reveal=args.reveal_values)

    for path in collect_input_files(inputs):
        suffix = path.suffix.lower()
        if suffix == ".har":
            analyze_har(path, analysis, reveal=args.reveal_values)
        elif suffix in {".json", ".jsonl"}:
            if path.name.endswith("manifest.json"):
                continue
            analyze_json_or_jsonl(path, analysis, reveal=args.reveal_values)
        elif suffix == ".pcap":
            analysis.pcap[str(path)] = analyze_pcap(path)
        elif suffix == ".xml":
            analyze_ui_xml(path, analysis, reveal=args.reveal_values)
        elif suffix in {".log", ".txt"}:
            if "getprop" in path.name or "settings_" in path.name:
                continue
            analyze_log(path, analysis)

    verdict = analysis_verdict(analysis, mode=args.mode)
    summary = serialize_analysis(analysis)
    summary["verdict"] = verdict
    write_json(out_dir / "analysis_summary.json", summary)
    write_text(out_dir / "analysis_report.md", render_report(analysis, mode=args.mode))
    print(f"[audit] wrote {out_dir / 'analysis_report.md'}")
    return 0


def serialize_counter(counter: collections.Counter[str], limit: int = 100) -> list[dict[str, Any]]:
    return [{"value": value, "count": count} for value, count in counter.most_common(limit)]


def format_epoch(ts: float | None) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts).isoformat(timespec="microseconds")


def serialize_analysis(analysis: Analysis) -> dict[str, Any]:
    return {
        "inputs": analysis.inputs,
        "endpoints": [item.__dict__ for item in analysis.endpoints[:2000]],
        "environment_fields": [item.__dict__ for item in analysis.env_fields[:2000]],
        "risk_hits": [item.__dict__ for item in analysis.risk_hits[:2000]],
        "pcap": {
            path: {
                "packets": summary.packets,
                "first_ts": summary.first_ts,
                "last_ts": summary.last_ts,
                "first_time": format_epoch(summary.first_ts),
                "last_time": format_epoch(summary.last_ts),
                "tcp_flows": serialize_counter(summary.tcp_flows),
                "udp_flows": serialize_counter(summary.udp_flows),
                "dns_names": serialize_counter(summary.dns_names),
                "tls_sni": serialize_counter(summary.tls_sni),
                "http_hosts": serialize_counter(summary.http_hosts),
                "http_requests": summary.http_requests[:200],
                "reuse_stability": pcap_reuse_stability(summary),
                "errors": summary.errors,
            }
            for path, summary in analysis.pcap.items()
        },
        "log_hits": analysis.log_hits[:1000],
        "device_snapshot": analysis.device_snapshot,
        "notes": analysis.notes,
    }


def top_categories(fields: list[FieldHit]) -> list[tuple[str, int]]:
    counter: collections.Counter[str] = collections.Counter(item.category for item in fields)
    return counter.most_common(30)


def render_table(rows: list[list[str]], headers: list[str]) -> str:
    if not rows:
        return ""
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(escape_md(cell) for cell in row) + " |")
    return "\n".join(lines) + "\n"


def escape_md(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")[:280]


def render_report(analysis: Analysis, *, mode: str = "baseline") -> str:
    verdict = analysis_verdict(analysis, mode=mode)
    lines: list[str] = []
    lines.append("# 小红书 CTF 抓包与响应审计报告\n")
    lines.append(f"- 输入来源：{len(analysis.inputs)} 个路径")
    lines.append(f"- HTTP/HAR 端点：{len(analysis.endpoints)}")
    lines.append(f"- 环境字段命中：{len(analysis.env_fields)}")
    lines.append(f"- 异常/审核/风控返回命中：{len(analysis.risk_hits)}")
    lines.append(f"- logcat 命中：{len(analysis.log_hits)}")
    lines.append(f"- 综合 verdict：{verdict['status']} ({verdict['mode']})")
    if verdict["findings"]:
        lines.append(f"- verdict 命中项：{', '.join(verdict['findings'])}")
    lines.append("")

    if analysis.pcap:
        lines.append("## 网络元数据")
        for path, summary in analysis.pcap.items():
            stability = pcap_reuse_stability(summary)
            lines.append(f"### {path}")
            lines.append(f"- 包数量：{summary.packets}")
            if summary.first_ts is not None or summary.last_ts is not None:
                lines.append(f"- pcap 时间范围：{format_epoch(summary.first_ts)} ~ {format_epoch(summary.last_ts)}")
            if summary.errors:
                lines.append(f"- 解析提示：{'; '.join(summary.errors[:5])}")
            hard_network = stability["hard_network"]
            jpush = stability["jpush_easymessage"]
            lines.append(f"- 稳定复用判定：{stability['status']}")
            if stability["findings"]:
                lines.append(f"- 命中项：{', '.join(stability['findings'])}")
            lines.append(
                "- 硬网络标记："
                f"198.18/15={hard_network['fake_ip_198_18_hits']}，"
                f"10.8.0.1={hard_network['proxy_marker_10_8_0_1_hits']}，"
                f"853/DoT={hard_network['dot_853_hits']}"
            )
            lines.append(
                "- JPush/EasyMessage："
                f"域名={jpush['domain_hits']}，"
                f"7004={jpush['target_ports']['7004']}，"
                f"5226={jpush['target_ports']['5226']}，"
                f"19000={jpush['target_ports']['19000']}"
            )
            if stability["missing_xhs_publish_domains"]:
                lines.append(f"- 缺少发布链路域名：{', '.join(stability['missing_xhs_publish_domains'])}")
            rows = [[item, str(count)] for item, count in summary.dns_names.most_common(20)]
            table = render_table(rows, ["DNS 域名", "次数"])
            if table:
                lines.append(table)
            rows = [[item, str(count)] for item, count in summary.tls_sni.most_common(20)]
            table = render_table(rows, ["TLS SNI", "次数"])
            if table:
                lines.append(table)
            rows = [[item.get("host", ""), item.get("request", "")] for item in summary.http_requests[:20]]
            table = render_table(rows, ["HTTP Host", "请求"])
            if table:
                lines.append(table)
        lines.append("")

    if analysis.device_snapshot:
        lines.append("## 设备环境快照")
        for path, snapshot in analysis.device_snapshot.items():
            lines.append(f"### {path}")
            props = snapshot.get("selected_props") or {}
            if props:
                rows = [[key, value] for key, value in list(props.items())[:40]]
                lines.append(render_table(rows, ["属性", "值"]))
            for key, value in snapshot.items():
                if key.endswith("_env_keys") and value:
                    rows = [[k, v] for k, v in list(value.items())[:40]]
                    lines.append(render_table(rows, [key, "值"]))
            surface = snapshot.get("local_surface") or {}
            if surface:
                counts = surface.get("counts") or {}
                if counts:
                    rows = [[key, value] for key, value in counts.items()]
                    lines.append(render_table(rows, ["本地数据面计数", "值"]))
                package_presence = surface.get("package_presence") or {}
                if package_presence:
                    rows = [[key, "yes" if value else "no"] for key, value in package_presence.items()]
                    lines.append(render_table(rows, ["关键组件/包", "存在"]))
                storage_dirs = surface.get("storage_dirs") or {}
                if storage_dirs:
                    rows = [[key, value] for key, value in storage_dirs.items()]
                    lines.append(render_table(rows, ["存储目录", "状态"]))
                settings = surface.get("settings") or {}
                if settings:
                    rows = [[key, mask_value(key, value, reveal=False)] for key, value in settings.items()]
                    lines.append(render_table(rows, ["本机设置", "值"]))
        lines.append("")

    if analysis.env_fields:
        lines.append("## App 请求中的本地/设备字段")
        category_rows = [[category, str(count)] for category, count in top_categories(analysis.env_fields)]
        lines.append(render_table(category_rows, ["类别关键词", "命中数"]))
        rows = [
            [item.category, item.key, item.path, item.value, item.endpoint or item.source]
            for item in analysis.env_fields[:80]
        ]
        lines.append(render_table(rows, ["类别", "字段", "路径", "样例值", "来源/端点"]))

    if analysis.risk_hits:
        lines.append("## 返回里的异常/审核信号")
        rows = [
            [
                item.key,
                item.path,
                item.value,
                str(item.http_status or ""),
                item.endpoint or item.source,
            ]
            for item in analysis.risk_hits[:120]
        ]
        lines.append(render_table(rows, ["字段", "路径", "值", "HTTP", "来源/端点"]))

    if analysis.log_hits:
        lines.append("## logcat 关键词命中")
        rows = [
            [item["source"], item["line"], item["keywords"], item["text"]]
            for item in analysis.log_hits[:80]
        ]
        lines.append(render_table(rows, ["来源", "行", "关键词", "内容"]))

    lines.append("## 读数说明")
    lines.append("- 只有 pcap 时，HTTPS 正文通常不可见，只能可靠判断域名、IP、连接时间和少量 TLS/HTTP 元数据。")
    lines.append("- 若导入 HAR、明文 JSON 或 CTF hook 导出的请求/响应，本报告会进一步列出请求体里的环境字段和响应体里的审核/异常字段。")
    lines.append("- 默认报告会遮盖 token、cookie、设备号、手机号等敏感值；需要 CTF 全量样例可用 `--reveal-values` 重新分析。")
    lines.append("")
    return "\n".join(lines)


def cmd_snapshot(args: argparse.Namespace) -> int:
    out_dir = make_out_dir(Path(args.out) if args.out else None, args.label)
    collect_device_snapshot(args.serial, out_dir, package=args.package)
    print(f"[audit] snapshot complete: {out_dir}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="XHS/Rednote CTF traffic and response audit helper")
    parser.add_argument("--package", default=DEFAULT_PACKAGE, help="Android package name")
    subparsers = parser.add_subparsers(dest="command", required=True)

    capture = subparsers.add_parser("capture", help="collect pcap/logcat/device evidence during a CTF action")
    capture.add_argument("--serial", help="ADB serial, for example 192.168.2.125:30600")
    capture.add_argument("--out", help="output root directory")
    capture.add_argument("--label", default="capture", help="output label prefix")
    capture.add_argument("--duration", type=float, default=120, help="seconds to capture after start/publish")
    capture.add_argument("--start-delay", type=float, default=2, help="delay before manual action or publish command")
    capture.add_argument("--publish-cmd", help="optional local command to run while capture is active")
    capture.add_argument("--device-pcap", action="store_true", help="run tcpdump on the Android device if available")
    capture.add_argument("--su", action="store_true", help="run device tcpdump through su -c")
    capture.add_argument("--local-interface", help="optional host interface for host tcpdump, for example en0")
    capture.add_argument(
        "--pcap-filter",
        default=DEFAULT_PCAP_FILTER,
        help="tcpdump BPF filter; default excludes ADB/cloud-screen/host management traffic",
    )
    capture.add_argument(
        "--pcap-snaplen",
        type=int,
        default=DEFAULT_PCAP_SNAPLEN,
        help="bytes captured per packet; enough for DNS/TLS SNI without storing full media bodies",
    )
    capture.add_argument("--no-logcat", dest="logcat", action="store_false", help="disable logcat capture")
    capture.add_argument("--no-clear-logcat", dest="clear_logcat", action="store_false", help="do not clear logcat first")
    capture.add_argument("--no-snapshot", dest="snapshot", action="store_false", help="disable device snapshot")
    capture.add_argument("--no-appops-timeline", dest="appops_timeline", action="store_false", help="disable periodic appops capture")
    capture.add_argument("--appops-interval", type=float, default=5, help="seconds between appops timeline samples")
    capture.add_argument("--app-layer-audit", action="store_true", help="also run Frida app-layer plaintext audit")
    capture.add_argument(
        "--no-app-layer-capture-bodies",
        dest="app_layer_capture_bodies",
        action="store_false",
        help="do not capture small OkHttp request/response bodies in app-layer audit",
    )
    capture.add_argument("--app-layer-native-tls", action="store_true", help="try native SSL_read/SSL_write plaintext sampling")
    capture.add_argument("--app-layer-frida-host", default="127.0.0.1:27042", help="Frida remote endpoint for app-layer audit")
    capture.add_argument("--app-layer-max-body", type=int, default=32768, help="max plaintext body bytes sampled by app-layer audit")
    capture.add_argument(
        "--app-layer-duration",
        type=int,
        default=0,
        help="app-layer audit duration; 0 follows capture duration, or 30 minutes when wrapping --publish-cmd",
    )
    capture.add_argument("--app-layer-start-app", action="store_true", help="let app-layer audit launch XHS before attaching")
    capture.add_argument("--app-layer-reveal", action="store_true", help="do not redact sensitive values in app-layer audit output")
    capture.add_argument(
        "--no-runtime-proxy-guard",
        dest="runtime_proxy_guard",
        action="store_false",
        help="do not query the Moyunteng runtime proxy before manual capture",
    )
    capture.add_argument(
        "--runtime-proxy-policy",
        choices=("observe", "fail-fast", "repair"),
        default="observe",
        help="runtime proxy guard policy: observe only, abort if enabled, or stop it before capture",
    )
    capture.add_argument(
        "--runtime-api-port",
        type=int,
        default=None,
        help="Moyunteng device API port for runtime proxy guard; defaults to ADB port + 1",
    )
    capture.set_defaults(
        func=cmd_capture,
        logcat=True,
        clear_logcat=True,
        snapshot=True,
        appops_timeline=True,
        app_layer_capture_bodies=True,
        runtime_proxy_guard=True,
    )

    snapshot = subparsers.add_parser("snapshot", help="collect only device environment evidence")
    snapshot.add_argument("--serial", required=True, help="ADB serial, for example 192.168.2.125:30600")
    snapshot.add_argument("--out", help="output root directory")
    snapshot.add_argument("--label", default="snapshot", help="output label prefix")
    snapshot.set_defaults(func=cmd_snapshot)

    analyze = subparsers.add_parser("analyze", help="analyze capture directories, HAR, JSON, JSONL, logcat, and pcap files")
    analyze.add_argument("--input", action="append", required=True, help="input file or directory; can be repeated")
    analyze.add_argument("--out", help="output analysis directory")
    analyze.add_argument("--mode", choices=ANALYSIS_MODES, default="baseline", help="analysis verdict mode")
    analyze.add_argument("--reveal-values", action="store_true", help="do not mask sensitive values in reports")
    analyze.set_defaults(func=cmd_analyze)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
