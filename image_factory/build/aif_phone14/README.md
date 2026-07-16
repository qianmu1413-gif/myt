# AIF Phone 14 canonical build lane

This lane creates a distinct AOSP Android 14 ARM64 product while retaining the
upstream Cuttlefish board, boot chain and virtual hardware backends.

The repository contains no signing private keys, business APKs, account data,
physical identifiers or A16 artifacts. The product overlay changes legitimate
project-owned product identity only; it does not claim Xiaomi, Samsung, Google
or carrier certification.

## Host gates

```bash
python3 preflight.py --role builder --storage-path /path/to/aosp
python3 preflight.py --role runtime --storage-path /path/to/cvd
```

The source builder follows AOSP's production workstation requirement: Linux
x86_64, 64 GiB RAM and 400 GiB free disk. Validation from official prebuilts is
a separate lower-cost lane and must not be described as a reproducible source
build.

### CNB low-cost discovery lane

The repository root contains two manual CNB buttons and matching explicit API
triggers. They do not run on push, and none downloads AOSP or launches a VM:

```bash
# CNB cnb:arch:amd64, 32 CPU / 64 GiB
python3 cnb_node_preflight.py --role builder \
  --storage-path "$CNB_BUILD_WORKSPACE" --output /evidence/builder.json

# CNB cnb:arch:arm64:v8, 4 CPU / 8 GiB
python3 cnb_node_preflight.py --role runtime-core \
  --storage-path "$CNB_BUILD_WORKSPACE" --output /evidence/runtime.json
```

The builder gate requires 400 GiB of actually free workspace storage. The
runtime gate opens `/dev/kvm` and checks `KVM_GET_API_VERSION == 12`; file
existence alone is not accepted. A separate `runtime-g12` role also requires a
DRM render node. CNB's declared CPU/RAM values are treated as hard upper bounds
even if the container can see larger host totals.

Only a receipt bound to `cnb_lane_contract.json` can unlock planning for an
expensive source-sync stage:

```bash
python3 validate_cnb_preflight.py --role builder --report /evidence/builder.json
```

This validator intentionally does not execute `repo sync`, compile Android or
promote a candidate.

The explicitly authorized source-build lane is kept in `.cnb/aif_build.yml`,
separate from the root resource-discovery config. It must be supplied as the
CNB API `config` value together with the exact branch commit and
`AIF_BUILD_AUTHORIZATION=CONFIRMED-AIF-PHONE14-R28-BRINGUP`. It re-runs the
builder gate, pins the manifest commit, and has no push trigger. A successful
run produces a test-key bring-up OCI only; it never promotes G7 or a production
candidate.

### Confirmed CNB bring-up result

The pinned `aif_phone14-user` build completed on CNB build
`cnb-mh8-1jtltbn68`. Exact outputs were repackaged under partition contract v2
by `cnb-eh8-1jtm272rt`; registry readback confirmed this immutable identity:

```text
docker.cnb.cool/myt.vbb/xiaohongshu/aif-phone14-a14-r28@sha256:853bfeb9aa35a844687d0e9ff188b07a17cbcb7efd08f224720658e411a2ba38
```

Status: `Passed / Confirmed` for source build, packaging and OCI readback.
Runtime boot, G7-G15 and M5/M6 remain `NotRun / Unknown`.

The pinned upstream board sets `BOARD_INCLUDE_DTB_IN_BOOTIMG := true`, so DTB
is embedded in `boot.img` and a separate `dtbo.img` is not applicable.
`metadata.img` is created per instance by Cuttlefish
`assemble_cvd/InitializeMetadataImage`; it is not a static factory output. The
contract records both facts explicitly and never creates placeholder images.

`.cnb/aif_artifact_audit.yml` provides a read-only, digest-bound manifest audit.
`.cnb/aif_artifact_repack.yml` can repackage exact existing compiled outputs
only when the source manifest and source OCI digest match. Neither lane compiles
Android or launches an instance.

## Stage and build

```bash
python3 stage_device_tree.py --aosp-root /path/to/aosp
python3 stage_device_tree.py --aosp-root /path/to/aosp --stage
cd /path/to/aosp
source build/envsetup.sh
lunch aif_phone14-user
m -j droid dist
```

The first command is a non-mutating check. `--stage` refuses to overwrite an
existing non-identical `device/aif/aif_phone14` tree. A legacy exact-match
`device/aif/phone14` tree is atomically migrated; a non-identical tree is rejected.

Default AOSP/test-key images are bring-up inputs only. Promotion requires an
external project CTF key directory, signed target-files, regenerated images,
the existing build sealer, and G7 AVB positive plus disposable tamper-negative
evidence. A successful product build alone does not pass G7-G15.

Before building the host package, inspect and apply the pinned modem IMEI hook:

```bash
python3 patch_cuttlefish_modem.py --aosp-root /path/to/aosp
python3 patch_cuttlefish_modem.py --aosp-root /path/to/aosp --apply
```

Audit that the selected simulated PLMN resolves to the intended operator names
and that AOSP contains the matching default APN. This is source evidence only;
it does not prove runtime subscription, selected APN, cell registration, or
`TRANSPORT_CELLULAR`:

```bash
python3 audit_carrier_sources.py \
  --recipe ../../profiles/aif_phone14_identity_recipe.json \
  --numeric-operator /path/to/aosp/device/google/cuttlefish/host/commands/modem_simulator/files/numeric_operator.xml \
  --apns-conf /path/to/aosp/device/sample/etc/apns-full-conf.xml \
  --product-makefile /path/to/aosp/build/make/target/product/aosp_product.mk \
  --output /evidence/carrier_source_audit.json
```

At instance creation, compile a restricted deployment input and render its
per-instance modem files using the upstream ICC template:

```bash
python3 compile_instance.py --instance-id INSTANCE --generation 0 \
  --output /restricted/INSTANCE/deployment.json
python3 identity_collision_index.py \
  --deployment-input /restricted/INSTANCE/deployment.json \
  --index /restricted/factory/identity-index.json
python3 render_modem_identity.py \
  --deployment-input /restricted/INSTANCE/deployment.json \
  --icc-template /path/to/aosp/device/google/cuttlefish/host/commands/modem_simulator/files/iccprofile_for_sim0.xml \
  --output-dir /restricted/INSTANCE/modem
```

The generated Chinese-format MSISDN is an internal virtual-SIM surface only.
It must not be dialed, messaged or submitted to any external service.

OAID/VAID/AAID state is compiled separately for each Android user, signer and
package. Android ID remains Framework SSAID-owned, and the AOSP/no-GMS product
does not synthesize GAID:

```bash
python3 ../../profiles/generate_app_identity.py \
  --deployment-input /restricted/INSTANCE/deployment.json \
  --package-name com.aif.ctf.probe \
  --signer-sha256 SIGNER_CERT_SHA256 \
  --output /restricted/INSTANCE/app-identity-probe.json
```

Launch the patched host package with `AIF_MODEM_IDENTITY_FILE` pointing at the
rendered JSON, `AIF_ICC_PROFILE_DIR` pointing at the rendered directory, and
`AIF_MODEM_NVRAM_FILE` pointing at the rendered NVRAM JSON. The environment
handoff and Framework results remain `NotRun / Unknown` until verified on the
pinned ARM64 host package. Missing/invalid identity, SIM profile, or requested
NVRAM fails closed; it never falls back to upstream hard-coded/default state.

For runtime bring-up, verify the pinned host package exposes the launch flags
in `build_contract.json`; then use ARM64 KVM, gfxstream, the 1080x2400@60 display
contract and Cuttlefish's modem simulator. Generated identity must be translated
into modem state and verified through Android Telephony APIs before G11 can pass.

## Signed candidate sealing

After signing target-files outside this repository and regenerating the image
set, first scan the target-files metadata. This rejects default test/dev key
paths and tags, requires `release-keys`, and requires AVB metadata:

```bash
python3 scan_target_files_keys.py /path/to/signed-target_files.zip \
  --output /evidence/test_key_scan.json
```

Then seal every required partition together with the repo manifest, public
certificate fingerprints, stage report, modem patch report, and the ARM64 host
package:

`host_package_provenance.json` follows
`host_package_provenance.schema.json`. It must be emitted by the same source
build invocation and bind the build ID plus SHA-256 of target-files, ARM64 host
package and revision-locked repo manifest. The sealer also requires the build ID
inside target-files and independently compares every `IMAGES/*.img` byte-for-byte
with `product_out`; a receipt alone is insufficient.

```bash
python3 seal_candidate.py \
  --contract build_contract.json \
  --product-out /path/to/signed-images \
  --repo-manifest /evidence/repo_manifest_r.xml \
  --target-files /path/to/signed-target_files.zip \
  --host-package /path/to/cvd-host_package.tar.gz \
  --host-package-provenance /evidence/host_package_provenance.json \
  --signing-manifest /evidence/signing_manifest.json \
  --test-key-scan /evidence/test_key_scan.json \
  --device-tree-stage /evidence/device_tree_stage.json \
  --device-tree-source ./device_tree/device/aif/aif_phone14 \
  --staged-device-tree /path/to/aosp/device/aif/aif_phone14 \
  --modem-source-patch /evidence/modem_source_patch.json \
  --modem-misc-source /path/to/aosp/device/google/cuttlefish/host/commands/modem_simulator/misc_service.cpp \
  --modem-sim-source /path/to/aosp/device/google/cuttlefish/host/commands/modem_simulator/sim_service.cpp \
  --modem-nvram-source /path/to/aosp/device/google/cuttlefish/host/commands/modem_simulator/nvram_config.cpp \
  --carrier-source-audit /evidence/carrier_source_audit.json \
  --identity-recipe ../../profiles/aif_phone14_identity_recipe.json \
  --numeric-operator /path/to/aosp/device/google/cuttlefish/host/commands/modem_simulator/files/numeric_operator.xml \
  --apns-conf /path/to/aosp/device/sample/etc/apns-full-conf.xml \
  --product-makefile /path/to/aosp/build/make/target/product/aosp_product.mk \
  --build-id BUILD_ID \
  --output /release/aif_phone14_candidate_manifest.json \
  --sha256sums-output /release/SHA256SUMS
```

A successful seal proves artifact lineage and metadata consistency only. It
sets `promotion_eligible=false`; APK/APEX/AVB cryptographic signature
verification is still required as a separate evidence kind. All runtime gates
remain `NotRun / Unknown` until the sealed candidate is booted on the eligible
ARM64 KVM runtime and AVB tamper-negative evidence is collected.
