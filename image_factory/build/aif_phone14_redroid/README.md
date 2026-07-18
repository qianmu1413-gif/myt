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

All files must be regular files owned by Android `radio:radio` with mode
`0600`. If the input is absent or has unsafe metadata, the modem simulator
exits and Radio remains unavailable. There is deliberately no property
fallback.

Use the existing factory tools `compile_instance.py` and
`render_modem_identity.py` to create the restricted files. Generated Chinese
MSISDN values are device-surface data only and must never be submitted to an
external SMS service.

## Validation boundary

The CNB artifact is a diagnostics build (`userdebug`) and uses the official
ReDroid development root staging tree. Build success cannot be reported as
boot, G11, XHS SMS, G7 or production success. Runtime promotion requires a
digest-pinned artifact, fresh userdata, an explicitly empty slot and runtime
capture from the standard Android Telephony APIs.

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
same validation boundary as the CI lane and does not prove runtime, G11, XHS
SMS or G7.
