# AIF Phone 14 ReDroid provider-validation lane

This lane builds an Android 14 ARM64 ReDroid image from pinned source. It is
not the canonical integrity runtime. Cuttlefish remains the only runtime that
can produce G7 AVB and independent boot-chain evidence.

The purpose of this lane is narrower:

- replace ReDroid's deliberate `no-RIL` configuration with the AOSP stable
  Radio AIDL reference implementation;
- run an in-guest, loopback-only modem simulator;
- expose per-instance IMEI/SIM/subscription state through Radio and Android
  Telephony rather than through properties;
- rename the container backhaul once to `rmnet_data0` inside the image and
  refuse startup if the address/default-route contract is incomplete;
- compile the four-sensor AIDL provider and the FRONT/BACK Camera AIDL
  provider backed by a changing CPU-generated virtual scene;
- replace the example GNSS, Health, Thermal and Power owners with AIF-owned
  providers whose unsupported capabilities fail closed;
- validate lifecycle and provider binding on the existing ARM64
  MagicCloud/ReDroid runtime without requiring KVM.

The build uses AOSP `android-14.0.0_r45` because it is an exact
Android 14 tag supported by the pinned upstream ReDroid patch set. The
canonical AIF Cuttlefish build remains pinned to r28; the two artifacts are
not mixed.

## Identity boundary

The image contains no shared IMEI, IMSI, ICCID or MSISDN. Before Android's
`post-fs-data` trigger, a fresh userdata lineage must contain:

```
/data/vendor/aif/modem/aif_modem_identity.json
/data/vendor/aif/modem/iccprofile_for_sim0.xml
/data/vendor/aif/modem/modem_nvram.json
```

The directory must be `root:radio/0750`; every input must be a regular file
owned by `root:radio` with mode `0440`. Radio consumers can read but cannot
replace the canonical userdata identity after the pre-launch lineage check. If
an input is absent or has unsafe metadata, the modem simulator exits and Radio
remains unavailable. There is deliberately no property fallback.

The current recipe emits the r45 LTE bit profile `32/35`. Legacy `16/19` NVRAM is
not rewritten inside the guest and is rejected; runtime tests must generate a
fresh restricted input set with the same Factory release.

Use the existing factory tools `compile_instance.py` and
`render_modem_identity.py` to create the restricted files. Generated Chinese
MSISDN values are device-surface data only and must never be submitted to an
external SMS service.

## Validation boundary

The CNB artifact is a diagnostics build (`userdebug`) and uses the official
ReDroid development root staging tree. Build success cannot be reported as
boot, G9 events, G10 frames, G11, XHS SMS, G7 or production success. Runtime promotion requires a
digest-pinned artifact, fresh userdata, an explicitly empty slot and runtime
capture from the standard Android Telephony APIs.

This ReDroid lane starts one validation modem. It can exercise the slot 0
Radio/Telephony path, but it cannot pass the canonical dual-IMEI/dual-slot G11
contract. Slot 1 absence and IMEI2 remain canonical Cuttlefish runtime checks.

The build scope must be explicit:

- `component` compiles and links `aif-carrier-setup`, `aif-modem-simulator`,
  `aif-sensors-service`, `android.hardware.camera.provider.aif` and
  `libril-modem-lib`/`libcuttlefish-rild`, GNSS, Health/Thermal, Power V5,
  `gralloc.redroid` and the install-on-demand capability probe, then stops
  without an OCI. The IMEI
  reader path and the absence of the upstream literal are audited in
  `vendor/lib64/libril-modem-lib.so`, where `RefRadioModem` is actually linked;
- `smoke` continues through `systemimage vendorimage` and publishes the first
  bootable provider-smoke OCI for runtime tests. The same build publishes a
  separate digest-addressed probe OCI containing only
  `AifR48CapabilityProbe.apk` and its manifest. The receipt binds the probe
  digest and APK hash to the main OCI digest, pipeline commit, source seal and
  build contract;

There is deliberately no `promote` scope in this lane. A future promotion
must bind the exact smoke OCI digest, pipeline commit, source seal and runtime
receipt; a fixed authorization string is not sufficient.

Use `smoke` for the next validation. Do not run `droid` merely because the
source compiles.

The probe OCI is validation tooling, not runtime evidence. It is not installed
in the image and cannot promote G10 by existing in the registry. A fresh
instance must install it on demand, capture changing YUV/JPEG frames from both
Camera2 IDs, preserve the emitted evidence, and uninstall it. GNSS,
Health/Thermal and Power likewise remain `NotRun / Unknown` until their runtime
events, singleton ownership and lifecycle behavior are observed.

The persistent `/aif` source and OUT cache are protected by a build-ID and
commit owner lock across every stage. A failed run intentionally leaves the
lock in place. Reclaim it only after the recorded CNB build is confirmed
terminated, and never while a Workspace or pipeline still owns the volume.

For lock recovery, first read both `build_id` and `commit` from
`/aif/locks/aif-phone14-redroid-r45`. Confirm that exact CNB build is stopped
in the CNB control plane and that no Workspace owns the volume. Only then
remove exactly those two owner files and the now-empty lock directory. Unknown
files, a mismatched owner, or an active build are hard stops; there is no
automatic stale-lock deletion.

The pipeline never removes a lock owned by another build. If a run terminates
with a lock in place, first preserve a terminal CNB status receipt and prove no
Workspace owns the volume. Recovery is a separate audited operation; the next
build must freeze that exact predecessor lineage instead of accepting a
free-form lock-recovery variable.

An unsealed OUT is never adopted. Both stage 0 and the build stage require the
persisted seal from the frozen R47 predecessor; a missing seal fails before
`m` and cannot be replaced by a legacy authorization variable.

After sealing, an intentional source change may reuse Ninja outputs only by
referencing the exact terminated prior build ID. Its preserved
`source_seal.digest` must match the OUT owner seal, and the current run must
also carry the external terminated-status receipt hash. The transition is
recorded in `out_seal_upgrade.json`; callers never supply a free-form old seal.

This R48 lane accepts only the archived R47 predecessor receipt frozen in the
repository. It does not auto-adopt a newer live OUT seal. A retry after the
seal changes requires a reviewed predecessor receipt and a new frozen pipeline
revision; this prevents an active or unknown shared OUT from being reclaimed.

Before an incremental component build, the pipeline removes only the eleven
allowlisted legacy Health, Thermal and Power outputs with
`clean_stale_power_product_out.py`. The evidence records each pre-removal file
hash and post-removal absence. Symlinks, directories, non-regular files,
unexpected products and evidence overwrites fail closed. The later rootfs
audit still rejects any legacy owner reinstalled by the current product graph.

An externally cancelled `repo sync` left four large prebuilt checkouts at their
correct r45 manifest commits with stale `index.lock` files and tracked files
deleted. Recovery is restricted to the contract-pinned allowlist: Clang, misc,
remoteexecution-client and Rust. Each project must be at its exact contract
commit, have a regular `index.lock`, and contain only index or worktree
deletions. Modified, untracked, renamed and conflicted entries remain hard
failures. Each NUL-delimited deletion list, per-status counts, its SHA-256 and
the stale lock hash are sealed before removing only that project's lock and
resetting to its pinned commit. The pipeline then runs one single-project
`--force-sync` per affected checkout and requires the pinned r45 commit, a clean
worktree and no lock. Merely finding another commit in the object database is
not evidence that it is the manifest revision.
A missing checkout may also be fetched on a fresh volume; every other wrong or
dirty state fails closed. This path never uses `git clean` or repairs another
project.

## CNB Workspace execution

When the CNB CI core-time quota is unavailable, the same pinned build may run
against the independent CNB Workspace quota. Do not maintain a second pipeline
by hand. Render it strictly from the reviewed CI definition:

```bash
python3 image_factory/build/aif_phone14_redroid/render_workspace_config.py \
  --source .cnb/aif_redroid_build.yml \
  --output /tmp/aif_redroid_workspace.yml
```

The command prints the exact SHA-256 of the rendered bytes. The API trigger
must pass that value as `AIF_EXPECTED_WORKSPACE_CONFIG_SHA256`, set
`AIF_EXECUTION_SURFACE=CNB_WORKSPACE`, and provide the generated file as the
CNB `config`. The renderer only changes the event, display name, service list
(`vscode` plus `docker`) and the authorization-stage Workspace checks. It
fails closed if any source anchor drifts.

Keep the Workspace WebIDE or SSH connection active while the build runs; CNB
may reclaim an unattended Workspace. A successful Workspace build has the
same validation boundary as the CI lane and does not prove runtime Sensor
events, Camera frames, G11, G12, XHS SMS or G7.
