#!/usr/bin/env python3

from __future__ import annotations

import copy
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable


RUNTIME_DIR = Path(__file__).resolve().parent
PROJECT = RUNTIME_DIR.parents[1]
LAUNCHER = RUNTIME_DIR / "run_aif_phone14_redroid.sh"
GENERATOR_PATH = PROJECT / "image_factory/profiles/generate_ctf_identity.py"
BUILD_DIR = PROJECT / "image_factory/build/aif_phone14"
RENDERER_PATH = BUILD_DIR / "render_modem_identity.py"
RECIPE_PATH = PROJECT / "image_factory/profiles/aif_phone14_identity_recipe.json"
ARTIFACT = "registry.example/aif-phone14@sha256:" + "a" * 64

sys.path.insert(0, str(BUILD_DIR))
SPEC = importlib.util.spec_from_file_location("aif_identity_generator", GENERATOR_PATH)
generator = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(generator)
RENDERER_SPEC = importlib.util.spec_from_file_location("aif_modem_renderer", RENDERER_PATH)
renderer = importlib.util.module_from_spec(RENDERER_SPEC)
assert RENDERER_SPEC.loader is not None
RENDERER_SPEC.loader.exec_module(renderer)


FAKE_DOCKER = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
state = Path(os.environ["FAKE_DOCKER_STATE"])
state.mkdir(parents=True, exist_ok=True)
with (state / "commands.jsonl").open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\n")

if args[:2] == ["container", "inspect"]:
    raise SystemExit(1)
if args[:2] == ["volume", "inspect"]:
    exists = (state / "volume-created").exists() or os.environ.get("FAKE_EXISTING_VOLUME") == "1"
    raise SystemExit(0 if exists else 1)
if args[:2] == ["network", "inspect"]:
    if "-f" in args:
        print("172.31.0.1")
        raise SystemExit(0)
    raise SystemExit(0 if (state / "network-created").exists() else 1)
if args[:2] == ["image", "inspect"]:
    if "-f" in args:
        template = args[args.index("-f") + 1]
        if ".Os" in template:
            print("linux/arm64")
        elif "RepoDigests" in template:
            print(os.environ.get("FAKE_REPO_DIGEST", os.environ["FAKE_IMAGE_REF"]))
    raise SystemExit(0)
if args[:2] == ["volume", "create"]:
    (state / "volume-created").touch()
    print(args[-1])
    raise SystemExit(0)
if args[:2] == ["network", "create"]:
    (state / "network-created").touch()
    print(args[-1])
    raise SystemExit(0)
if args and args[0] in {"ps", "pull", "run", "create", "start"}:
    raise SystemExit(0)
if args[:2] == ["network", "connect"]:
    raise SystemExit(0)
print("unexpected fake Docker invocation", file=sys.stderr)
raise SystemExit(90)
'''


class LauncherContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.fake_docker = self.root / "docker"
        self.fake_docker.write_text(FAKE_DOCKER, encoding="utf-8")
        self.fake_docker.chmod(self.fake_docker.stat().st_mode | stat.S_IXUSR)

        recipe = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
        self.instance_id = "aif-r47-launcher-test"
        self.identity = generator.generate_identity(recipe, self.instance_id, 0)
        serial = self.identity["serial"]
        identity_hash = self.identity["identity_sha256"]
        self.deployment = {
            "schema_version": "aif.instance-deployment-input/v1",
            "classification": "restricted_instance_configuration",
            "profile": {"id": "aif_phone14", "version": "r47.0"},
            "build_contract": {
                "id": "aif_phone14_redroid_android14_r45_provider_validation_v1",
                "sha256": "b" * 64,
                "artifact_binding": {
                    "result": "Passed",
                    "status": "Confirmed",
                    "canonical_identity": ARTIFACT,
                },
            },
            "instance": {
                "id": self.instance_id,
                "generation": 0,
                "identity": self.identity,
            },
            "runtime": {
                "kind": "redroid_container",
                "architecture": "arm64",
                "launch": {
                    "boot_arguments": [
                        "androidboot.hardware=redroid",
                        "androidboot.serialno=" + serial,
                    ],
                    "fresh_userdata_required": True,
                },
                "modem_state": {
                    "identity_manifest_sha256": identity_hash,
                    "property_fallback_allowed": False,
                },
                "identity_handoff": {
                    "serial": {
                        "mechanism": "androidboot.serialno",
                        "value": serial,
                        "runtime_result": "NotRun",
                        "runtime_status": "Unknown",
                    }
                },
            },
            "safety": {
                "generated_msisdn_external_use_allowed": False,
                "business_apps_bundled": False,
                "business_userdata_allowed": False,
                "a16_input_allowed": False,
            },
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write_inputs(self, deployment: dict[str, object]) -> tuple[Path, Path]:
        deployment_path = self.root / "deployment.json"
        deployment_path.write_text(json.dumps(deployment), encoding="utf-8")
        deployment_path.chmod(0o600)
        template_path = self.root / "icc-template.xml"
        template_path.write_text(
            """<IccProfile><MF path="3F00">
<EF name="EF_ICCID" id="2FE2"><SIMIO cmd="B0">144,0,00</SIMIO><CCID>0</CCID></EF>
<ADF name="USIM" path="7FFF"><EF name="EF_IMSI" id="6F07"><CIMI>0</CIMI></EF>
<EF name="EF_AD" id="6FAD"><SIMIO cmd="B0">144,0,00000003</SIMIO></EF>
<EF name="EF_MSISDN" id="6F40"><SIMIO cmd="B2">144,0,00</SIMIO></EF></ADF>
</MF></IccProfile>""",
            encoding="utf-8",
        )
        modem_dir = self.root / "modem"
        renderer.render(deployment, template_path, modem_dir)
        return deployment_path, modem_dir

    def _invoke(
        self,
        deployment: dict[str, object] | None = None,
        *,
        degraded: str = "1",
        extra_environment: dict[str, str] | None = None,
        modem_mutator: Callable[[Path], None] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
        state = self.root / ("state-" + str(len(list(self.root.glob("state-*")))))
        deployment_path, modem_dir = self._write_inputs(copy.deepcopy(self.deployment))
        deployment_path.write_text(
            json.dumps(copy.deepcopy(deployment if deployment is not None else self.deployment)),
            encoding="utf-8",
        )
        deployment_path.chmod(0o600)
        if modem_mutator is not None:
            modem_mutator(modem_dir)
        environment = os.environ.copy()
        environment.update(
            {
                "DOCKER_BIN": str(self.fake_docker),
                "FAKE_DOCKER_STATE": str(state),
                "FAKE_IMAGE_REF": ARTIFACT,
                "AIF_LOCAL_DEGRADED": degraded,
            }
        )
        if extra_environment:
            environment.update(extra_environment)
        result = subprocess.run(
            [str(LAUNCHER), str(deployment_path), "5561", str(modem_dir)],
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )
        log = state / "commands.jsonl"
        commands = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        for path in (deployment_path, *modem_dir.iterdir()):
            path.unlink()
        modem_dir.rmdir()
        return result, commands

    def test_degraded_launch_binds_compiled_inputs_without_identity_output(self) -> None:
        result, commands = self._invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["runtime_mode"], "local_degraded_not_g12")
        self.assertEqual(receipt["g12"], {"result": "NotRun", "status": "Unknown"})
        self.assertFalse(receipt["raw_identity_emitted"])
        combined_output = result.stdout + result.stderr
        for sensitive in (
            self.identity["serial"],
            self.identity["imei1"],
            self.identity["imei2"],
            self.identity["imsi"],
            self.identity["iccid"],
            self.identity["msisdn"],
            self.identity["identity_sha256"],
        ):
            self.assertNotIn(sensitive, combined_output)

        create = next(command for command in commands if command[0] == "create")
        self.assertIn("androidboot.serialno=" + self.identity["serial"], create)
        self.assertIn("androidboot.redroid_gpu_mode=guest", create)
        self.assertIn("com.imagefactory.g12-result=NotRun", create)
        self.assertNotIn("--device", create)
        connect = next(command for command in commands if command[:2] == ["network", "connect"])
        self.assertEqual(connect[-2:], ["--gw-priority", "-1"])
        self.assertIn(self.instance_id + "-carrier", connect)

    def test_instance_artifact_hash_and_serial_mismatches_fail_before_docker(self) -> None:
        mutations = {}

        bad_instance = copy.deepcopy(self.deployment)
        bad_instance["instance"]["id"] = "wrong-instance"  # type: ignore[index]
        mutations["instance"] = bad_instance

        bad_artifact = copy.deepcopy(self.deployment)
        bad_artifact["build_contract"]["artifact_binding"]["canonical_identity"] = (  # type: ignore[index]
            "registry.example/aif-phone14:mutable"
        )
        mutations["artifact"] = bad_artifact

        bad_hash = copy.deepcopy(self.deployment)
        bad_hash["runtime"]["modem_state"]["identity_manifest_sha256"] = "c" * 64  # type: ignore[index]
        mutations["identity_hash"] = bad_hash

        bad_serial = copy.deepcopy(self.deployment)
        bad_serial["runtime"]["identity_handoff"]["serial"]["value"] = (  # type: ignore[index]
            "AIF14000000000000"
        )
        mutations["compiled_serial"] = bad_serial

        for name, deployment in mutations.items():
            with self.subTest(name=name):
                result, commands = self._invoke(deployment)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(commands, [])
                self.assertNotIn(self.identity["serial"], result.stderr)

    def test_rendered_modem_identity_hash_must_match(self) -> None:
        deployment_path, modem_dir = self._write_inputs(copy.deepcopy(self.deployment))
        modem_path = modem_dir / "aif_modem_identity.json"
        modem = json.loads(modem_path.read_text())
        modem["identity_sha256"] = "d" * 64
        modem_path.write_text(json.dumps(modem))
        state = self.root / "state-modem-mismatch"
        environment = os.environ.copy()
        environment.update(
            {
                "DOCKER_BIN": str(self.fake_docker),
                "FAKE_DOCKER_STATE": str(state),
                "FAKE_IMAGE_REF": ARTIFACT,
                "AIF_LOCAL_DEGRADED": "1",
            }
        )
        result = subprocess.run(
            [str(LAUNCHER), str(deployment_path), "5561", str(modem_dir)],
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )
        self.assertEqual(result.returncode, 2)
        self.assertFalse((state / "commands.jsonl").exists())

    def test_manifest_icc_and_nvram_tampering_fail_before_docker(self) -> None:
        def tamper_manifest(modem_dir: Path) -> None:
            path = modem_dir / "aif_modem_identity.json"
            value = json.loads(path.read_text(encoding="utf-8"))
            value["modems"][0]["imei"] = "0" * 15
            path.write_text(json.dumps(value), encoding="utf-8")

        def tamper_icc(modem_dir: Path) -> None:
            path = modem_dir / "iccprofile_for_sim0.xml"
            tree = ET.parse(path)
            node = tree.getroot().find(".//EF[@id='6F46']/SIMIO[@cmd='B0']")
            assert node is not None
            node.text = "144,0,00" + "FF" * 16
            tree.write(path, encoding="utf-8", xml_declaration=True)

        def tamper_nvram(modem_dir: Path) -> None:
            path = modem_dir / "modem_nvram.json"
            value = json.loads(path.read_text(encoding="utf-8"))
            value["instances"]["0"]["preferred_network_mode"] = 19
            path.write_text(json.dumps(value), encoding="utf-8")

        for name, mutator in (
            ("manifest", tamper_manifest),
            ("icc", tamper_icc),
            ("nvram", tamper_nvram),
        ):
            with self.subTest(name=name):
                result, commands = self._invoke(modem_mutator=mutator)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(commands, [])
                for sensitive in (
                    self.identity["serial"],
                    self.identity["imei1"],
                    self.identity["imsi"],
                    self.identity["iccid"],
                    self.identity["msisdn"],
                ):
                    self.assertNotIn(sensitive, result.stdout + result.stderr)

    def test_local_repo_digest_mismatch_fails_before_userdata_creation(self) -> None:
        wrong = "registry.example/aif-phone14@sha256:" + "e" * 64
        result, commands = self._invoke(extra_environment={"FAKE_REPO_DIGEST": wrong})
        self.assertEqual(result.returncode, 1)
        self.assertFalse(any(command[:2] == ["volume", "create"] for command in commands))

    def test_contract_mode_requires_render_node_and_declares_host_gpu_contract(self) -> None:
        source = LAUNCHER.read_text(encoding="utf-8")
        self.assertIn("compgen -G '/dev/dri/renderD*'", source)
        self.assertIn("docker_create_args+=(--device /dev/dri)", source)
        self.assertIn("gpu_mode=host", source)
        self.assertIn("runtime_mode=contract_not_g12_until_validated", source)
        if not list(Path("/dev/dri").glob("renderD*")):
            result, commands = self._invoke(degraded="0")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(commands, [])
            self.assertIn("requires at least one /dev/dri/renderD", result.stderr)


if __name__ == "__main__":
    unittest.main()
