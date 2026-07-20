#!/usr/bin/env bash
set -euo pipefail

deployment_input="${1:-}"
adb_port="${2:-}"
modem_inputs="${3:-}"
docker_bin="${DOCKER_BIN:-docker}"
python_bin="${PYTHON_BIN:-python3}"
script_dir="$(cd "$(dirname "$0")" && pwd -P)"

fail() {
  printf '%s\n' "$1" >&2
  exit "${2:-1}"
}

if [[ -z "$deployment_input" || -z "$adb_port" || -z "$modem_inputs" ]]; then
  fail "Usage: $0 DEPLOYMENT_INPUT ADB_PORT MODEM_INPUT_DIR" 2
fi
if [[ ! -f "$deployment_input" || -L "$deployment_input" ]]; then
  fail 'DEPLOYMENT_INPUT must be a regular, non-symlink file.' 2
fi
deployment_input="$(cd "$(dirname "$deployment_input")" && pwd -P)/$(basename "$deployment_input")"
if [[ ! "$adb_port" =~ ^[0-9]+$ ]] || (( adb_port < 1024 || adb_port > 65535 )); then
  fail 'ADB_PORT must be an unprivileged TCP port.' 2
fi
if [[ ! -d "$modem_inputs" || -L "$modem_inputs" ]]; then
  fail 'MODEM_INPUT_DIR must be a non-symlink directory.' 2
fi
modem_inputs="$(cd "$modem_inputs" && pwd -P)"
for name in aif_modem_identity.json iccprofile_for_sim0.xml modem_nvram.json; do
  if [[ ! -f "$modem_inputs/$name" || -L "$modem_inputs/$name" ]]; then
    fail "Required modem input is missing or unsafe: $name" 2
  fi
done

# Freeze the three restricted inputs into a private staging directory so the
# bytes validated below are exactly the bytes copied into fresh userdata.
umask 077
staged_modem_inputs="$(mktemp -d "${TMPDIR:-/tmp}/aif-redroid-modem.XXXXXX")"
launch_succeeded=0
cleanup_active=0
launch_label="com.imagefactory.launch-nonce"
launch_nonce=""
instance=""
volume=""
carrier_network=""
container_id=""
carrier_network_id=""
helper_name=""
cleanup_launch() {
  rc=$?
  trap - EXIT INT TERM
  cleanup_incomplete=0
  if (( launch_succeeded == 0 && cleanup_active == 1 )); then
    if ! resources=$("$docker_bin" container ls --all --quiet \
      --filter "label=${launch_label}=${launch_nonce}" 2>/dev/null); then
      cleanup_incomplete=1
    else
      while IFS= read -r resource; do
        [[ -n "$resource" ]] || continue
        if ! metadata=$("$docker_bin" container inspect -f \
          '{{.Id}}|{{.Name}}|{{index .Config.Labels "com.imagefactory.launch-nonce"}}' \
          "$resource" 2>/dev/null); then
          cleanup_incomplete=1
          continue
        fi
        IFS='|' read -r resource_id resource_name resource_nonce <<<"$metadata"
        if [[ "$resource_nonce" != "$launch_nonce" ]]; then
          cleanup_incomplete=1
          continue
        fi
        if [[ "$resource_name" == "/$instance" ]]; then
          if [[ -n "$container_id" && "$resource_id" != "$container_id" ]]; then
            cleanup_incomplete=1
            continue
          fi
        elif [[ "$resource_name" != "/$helper_name" ]]; then
          cleanup_incomplete=1
          continue
        fi
        "$docker_bin" container rm --force "$resource_id" >/dev/null 2>&1 || cleanup_incomplete=1
      done <<<"$resources"
    fi
    if ! resources=$("$docker_bin" network ls --quiet \
      --filter "label=${launch_label}=${launch_nonce}" 2>/dev/null); then
      cleanup_incomplete=1
    else
      while IFS= read -r resource; do
        [[ -n "$resource" ]] || continue
        if ! metadata=$("$docker_bin" network inspect -f \
          '{{.Id}}|{{.Name}}|{{index .Labels "com.imagefactory.launch-nonce"}}' \
          "$resource" 2>/dev/null); then
          cleanup_incomplete=1
          continue
        fi
        IFS='|' read -r resource_id resource_name resource_nonce <<<"$metadata"
        if [[ "$resource_name" != "$carrier_network" || "$resource_nonce" != "$launch_nonce" || \
          ( -n "$carrier_network_id" && "$resource_id" != "$carrier_network_id" ) ]]; then
          cleanup_incomplete=1
          continue
        fi
        "$docker_bin" network rm "$resource_id" >/dev/null 2>&1 || cleanup_incomplete=1
      done <<<"$resources"
    fi
    if ! resources=$("$docker_bin" volume ls --quiet \
      --filter "label=${launch_label}=${launch_nonce}" 2>/dev/null); then
      cleanup_incomplete=1
    else
      while IFS= read -r resource; do
        [[ -n "$resource" ]] || continue
        if ! metadata=$("$docker_bin" volume inspect -f \
          '{{.Name}}|{{index .Labels "com.imagefactory.launch-nonce"}}' \
          "$resource" 2>/dev/null); then
          cleanup_incomplete=1
          continue
        fi
        IFS='|' read -r resource_name resource_nonce <<<"$metadata"
        if [[ "$resource_name" != "$volume" || "$resource_nonce" != "$launch_nonce" ]]; then
          cleanup_incomplete=1
          continue
        fi
        "$docker_bin" volume rm "$resource_name" >/dev/null 2>&1 || cleanup_incomplete=1
      done <<<"$resources"
    fi
    if (( cleanup_incomplete == 1 )); then
      printf 'AIF_LOCAL_CLEANUP_INCOMPLETE\n' >&2
    fi
  fi
  rm -rf -- "$staged_modem_inputs"
  exit "$rc"
}
trap cleanup_launch EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
launch_nonce="$("$python_bin" -c 'import secrets; print(secrets.token_hex(16))')"
[[ "$launch_nonce" =~ ^[0-9a-f]{32}$ ]] || fail 'Could not generate a 128-bit launch nonce.'
helper_name="aif-modem-install-${launch_nonce}"
for name in aif_modem_identity.json iccprofile_for_sim0.xml modem_nvram.json; do
  cp "$modem_inputs/$name" "$staged_modem_inputs/$name"
  chmod 0600 "$staged_modem_inputs/$name"
done
modem_inputs="$staged_modem_inputs"

# Validate the restricted compiler output and its rendered modem handoff before
# asking Docker to pull an image or create any persistent resource. The only
# fields returned to this shell are bounded launch values; they are never logged.
if ! validated_fields="$("$python_bin" - "$script_dir" "$deployment_input" "$modem_inputs/aif_modem_identity.json" <<'PY'
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

script_dir = Path(sys.argv[1])
deployment_path = Path(sys.argv[2])
modem_identity_path = Path(sys.argv[3])
sys.path.insert(0, str((script_dir / "../build/aif_phone14").resolve()))

try:
    from identity_validation import validate_deployment_identity
    from render_modem_identity import (
        _find_unique,
        _msisdn_record,
        _set_mnc_length,
        _spn_record,
        _swap_bcd,
    )

    deployment = json.loads(deployment_path.read_text(encoding="utf-8"))
    identity = validate_deployment_identity(deployment)

    instance = deployment["instance"]
    instance_id = instance["id"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", instance_id):
        raise ValueError("deployment instance id is not Docker-safe")

    binding = deployment.get("build_contract", {}).get("artifact_binding", {})
    if (binding.get("result"), binding.get("status")) != ("Passed", "Confirmed"):
        raise ValueError("deployment artifact binding is not Passed / Confirmed")
    artifact = binding.get("canonical_identity")
    if not isinstance(artifact, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:/-]*@sha256:[0-9a-f]{64}", artifact
    ):
        raise ValueError("deployment artifact is not a complete OCI digest identity")

    runtime = deployment.get("runtime", {})
    launch = runtime.get("launch", {})
    if (
        runtime.get("kind") != "redroid_container"
        or runtime.get("architecture") != "arm64"
        or launch.get("fresh_userdata_required") is not True
    ):
        raise ValueError("deployment runtime is not the fresh-userdata ReDroid contract")

    identity_hash = identity["identity_sha256"]
    modem_state = runtime.get("modem_state", {})
    if (
        modem_state.get("identity_manifest_sha256") != identity_hash
        or modem_state.get("property_fallback_allowed") is not False
    ):
        raise ValueError("compiled modem identity hash or fallback policy is inconsistent")

    serial = identity["serial"]
    handoff = runtime.get("identity_handoff", {}).get("serial", {})
    compiled_serial_argument = "androidboot.serialno=" + serial
    boot_arguments = launch.get("boot_arguments")
    if (
        handoff.get("mechanism") != "androidboot.serialno"
        or handoff.get("value") != serial
        or not isinstance(boot_arguments, list)
        or boot_arguments.count(compiled_serial_argument) != 1
        or any(
            isinstance(argument, str)
            and argument.startswith("androidboot.serialno=")
            and argument != compiled_serial_argument
            for argument in boot_arguments
        )
    ):
        raise ValueError("compiled serial handoff is inconsistent")

    operator = identity["operator"]
    expected_modem_identity = {
        "schema_version": "aif.cuttlefish-modem-identity/v1",
        "classification": "restricted_instance_configuration",
        "instance_id": instance_id,
        "generation": instance["generation"],
        "identity_sha256": identity_hash,
        "modems": [
            {"modem_id": 0, "imei": identity["imeis"][0]},
            {"modem_id": 1, "imei": identity["imeis"][1]},
        ],
        "sim": {
            "slot": 0,
            "profile": "iccprofile_for_sim0.xml",
            "operator_numeric": operator["plmn"],
            "operator_alpha_long": operator["spn"],
            "operator_alpha_short": operator["spn_short"],
            "operator_alpha_localized_zh_cn": operator["spn_localized_zh_cn"],
            "mnc_length": len(operator["mnc"]),
            "sim_spn": operator["spn_short"],
            "default_apn": operator["apn"],
        },
        "external_msisdn_use_allowed": False,
    }
    modem_identity = json.loads(modem_identity_path.read_text(encoding="utf-8"))
    if modem_identity != expected_modem_identity:
        raise ValueError("rendered modem manifest does not match the deployment identity")

    icc_path = modem_identity_path.with_name("iccprofile_for_sim0.xml")
    try:
        icc_root = ET.parse(icc_path).getroot()
    except ET.ParseError as error:
        raise ValueError("rendered ICC profile is not valid XML") from error
    if icc_root.tag != "IccProfile":
        raise ValueError("rendered ICC profile has an invalid root")
    iccid_ef = _find_unique(icc_root, ".//EF[@id='2FE2']")
    if (
        _find_unique(iccid_ef, "./CCID").text != identity["iccid"]
        or _find_unique(iccid_ef, "./SIMIO[@cmd='B0']").text
        != "144,0," + _swap_bcd(identity["iccid"])
    ):
        raise ValueError("rendered ICCID records do not match the deployment identity")
    imsi_ef = _find_unique(icc_root, ".//EF[@id='6F07']")
    if _find_unique(imsi_ef, "./CIMI").text != identity["imsi"]:
        raise ValueError("rendered IMSI does not match the deployment identity")
    ef_ad = _find_unique(icc_root, ".//EF[@id='6FAD']")
    ef_ad_value = _find_unique(ef_ad, "./SIMIO[@cmd='B0']").text
    if _set_mnc_length(ef_ad_value, len(operator["mnc"])) != ef_ad_value:
        raise ValueError("rendered EF_AD MNC length does not match the operator")
    usim = _find_unique(icc_root, ".//ADF[@name='USIM']")
    ef_spn = _find_unique(usim, "./EF[@id='6F46']")
    if _find_unique(ef_spn, "./SIMIO[@cmd='B0']").text != (
        "144,0," + _spn_record(operator["spn_short"])
    ):
        raise ValueError("rendered EF_SPN does not match the operator")
    msisdn_ef = _find_unique(icc_root, ".//EF[@id='6F40']")
    if _find_unique(msisdn_ef, "./SIMIO[@cmd='B2']").text != (
        "144,0," + _msisdn_record(identity["msisdn_national"])
    ):
        raise ValueError("rendered internal MSISDN does not match the deployment identity")

    expected_nvram_instance = {
        "network_selection_mode": 0,
        "operator_numeric": operator["plmn"],
        "modem_technoloy": 32,
        "preferred_network_mode": 35,
        "emergency_mode": False,
    }
    nvram_path = modem_identity_path.with_name("modem_nvram.json")
    nvram = json.loads(nvram_path.read_text(encoding="utf-8"))
    if nvram != {
        "instances": {
            "0": expected_nvram_instance,
            "1": expected_nvram_instance,
        }
    }:
        raise ValueError("rendered NVRAM does not match the 46000 LTE contract")

    safety = deployment.get("safety", {})
    if any(
        safety.get(field) is not False
        for field in (
            "generated_msisdn_external_use_allowed",
            "business_apps_bundled",
            "business_userdata_allowed",
            "a16_input_allowed",
        )
    ):
        raise ValueError("deployment safety boundary is invalid")

    print("|".join((instance_id, artifact, identity_hash, serial)))
except Exception as error:
    print(f"Deployment input validation failed: {error}", file=sys.stderr)
    raise SystemExit(2)
PY
)"; then
  exit 2
fi

IFS='|' read -r instance image_ref identity_sha256 compiled_serial <<<"$validated_fields"
if [[ -z "$instance" || -z "$image_ref" || ! "$identity_sha256" =~ ^[0-9a-f]{64}$ || ! "$compiled_serial" =~ ^AIF14[0-9A-F]{12}$ ]]; then
  fail 'Deployment input validator returned an invalid launch contract.' 2
fi
unset validated_fields identity_sha256

width=1080
height=2400
dpi=420
fps=60
gpu_mode=host
runtime_mode=contract_not_g12_until_validated
gpu_device_required=0
case "${AIF_LOCAL_DEGRADED:-0}" in
  0)
    render_nodes=()
    while IFS= read -r node; do
      [[ -n "$node" ]] && render_nodes+=("$node")
    done < <(compgen -G '/dev/dri/renderD*' || true)
    if (( ${#render_nodes[@]} == 0 )); then
      fail 'Contract mode requires at least one /dev/dri/renderD* device.'
    fi
    for node in "${render_nodes[@]}"; do
      [[ -c "$node" ]] || fail 'Contract mode render nodes must be character devices.'
    done
    gpu_device_required=1
    ;;
  1)
    width=720
    height=1600
    dpi=280
    fps=30
    gpu_mode=guest
    runtime_mode=local_degraded_not_g12
    ;;
  *)
    fail 'AIF_LOCAL_DEGRADED must be 0 or 1.' 2
    ;;
esac

volume="${instance}-data"
carrier_network="${instance}-carrier"
if "$docker_bin" container inspect "$instance" >/dev/null 2>&1; then
  fail "Refusing to replace existing container: $instance"
fi
if "$docker_bin" volume inspect "$volume" >/dev/null 2>&1; then
  fail "Refusing to reuse existing userdata volume: $volume"
fi
if "$docker_bin" network inspect "$carrier_network" >/dev/null 2>&1; then
  fail "Refusing to reuse existing carrier network: $carrier_network"
fi

if ! "$docker_bin" image inspect "$image_ref" >/dev/null 2>&1; then
  "$docker_bin" pull --platform linux/arm64 "$image_ref" >/dev/null
fi
if [[ "$("$docker_bin" image inspect -f '{{.Os}}/{{.Architecture}}' "$image_ref")" != "linux/arm64" ]]; then
  fail 'Artifact is not linux/arm64.'
fi
repo_digests="$("$docker_bin" image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$image_ref")"
if ! grep -Fqx -- "$image_ref" <<<"$repo_digests"; then
  fail 'Local artifact RepoDigests do not contain the compiled OCI identity.'
fi
unset repo_digests

cleanup_active=1
created_volume="$("$docker_bin" volume create \
  --label "${launch_label}=${launch_nonce}" "$volume")"
[[ "$created_volume" == "$volume" ]] || fail 'Docker returned an unexpected userdata volume name.'
volume_nonce="$("$docker_bin" volume inspect -f \
  '{{index .Labels "com.imagefactory.launch-nonce"}}' "$volume")"
[[ "$volume_nonce" == "$launch_nonce" ]] || fail 'Userdata volume ownership verification failed.'
"$script_dir/../userdata/install_redroid_modem_inputs.sh" \
  "$modem_inputs" "$volume" "$launch_nonce" >/dev/null
carrier_network_id="$("$docker_bin" network create --driver bridge \
  --label "${launch_label}=${launch_nonce}" "$carrier_network")"
[[ "$carrier_network_id" =~ ^[0-9a-f]{12,64}$ ]] || fail 'Docker returned an invalid carrier network ID.'
network_nonce="$("$docker_bin" network inspect -f \
  '{{index .Labels "com.imagefactory.launch-nonce"}}' "$carrier_network_id")"
[[ "$network_nonce" == "$launch_nonce" ]] || fail 'Carrier network ownership verification failed.'
carrier_gateway="$(
  "$docker_bin" network inspect -f '{{(index .IPAM.Config 0).Gateway}}' "$carrier_network_id"
)"
if [[ ! "$carrier_gateway" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  fail 'Carrier network has no IPv4 gateway.'
fi

docker_create_args=(
  create \
  --name "$instance" \
  --hostname "$instance" \
  --platform linux/arm64 \
  --privileged \
  --security-opt label=disable \
  --network bridge \
  --publish "127.0.0.1:${adb_port}:5555" \
  --volume "${volume}:/data" \
  --label "${launch_label}=${launch_nonce}"
)
if (( gpu_device_required == 1 )); then
  docker_create_args+=(--device /dev/dri)
fi
docker_create_args+=(
  --label com.imagefactory.runtime-mode="$runtime_mode" \
  --label com.imagefactory.g12-result=NotRun \
  --label com.imagefactory.g12-status=Unknown \
  --restart no \
  "$image_ref" \
  androidboot.hardware=redroid \
  androidboot.modem_simulator_ports=6520 \
  androidboot.aif_carrier_source=eth1 \
  androidboot.aif_carrier_gateway="$carrier_gateway" \
  androidboot.aif_carrier_dns=127.0.0.11 \
  androidboot.serialno="$compiled_serial" \
  ro.setupwizard.mode=DISABLED \
  androidboot.redroid_width="$width" \
  androidboot.redroid_height="$height" \
  androidboot.redroid_dpi="$dpi" \
  androidboot.redroid_fps="$fps" \
  androidboot.use_memfd=true \
  androidboot.redroid_gpu_mode="$gpu_mode"
)
container_id="$("$docker_bin" "${docker_create_args[@]}")"
[[ "$container_id" =~ ^[0-9a-f]{12,64}$ ]] || fail 'Docker returned an invalid container ID.'
container_nonce="$("$docker_bin" container inspect -f \
  '{{index .Config.Labels "com.imagefactory.launch-nonce"}}' "$container_id")"
[[ "$container_nonce" == "$launch_nonce" ]] || fail 'Container ownership verification failed.'
unset compiled_serial

# The first endpoint is the management plane (eth0); the second is renamed by
# Android early-init to rmnet_data0. Its gateway must not replace eth0's route.
"$docker_bin" network connect "$carrier_network_id" "$container_id" --gw-priority -1
"$docker_bin" start "$container_id" >/dev/null
launch_succeeded=1

printf '{"schema_version":"aif.redroid-local-launch/v2","instance":"%s","adb":"127.0.0.1:%s","runtime_mode":"%s","g12":{"result":"NotRun","status":"Unknown"},"raw_identity_emitted":false,"result":"Started","status":"Unknown"}\n' \
  "$instance" "$adb_port" "$runtime_mode"
