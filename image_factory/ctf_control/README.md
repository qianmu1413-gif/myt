# Android 14 CTF consistency control plane

This control plane implements the revised AIF Phone 14 plan without treating a
build, a boot, a modelportrait score, or a local Keybox page as overall success.
It is restricted to the authorized isolated CTF.

## Implemented contracts

- `ctf_identity_manifest`: profile-bound test TACs, deterministic
  `profile_id + instance_id + generation` identity, Luhn IMEI, hashed collision
  index with monotonic generation, and Framework/AT/Factory plus Radio AIDL
  state-machine verification (IMEI, IMSI, ICCID, SIM/subId/Cell/Modem/data).
- `keybox_binding_manifest`: external material authorization, file and
  certificate-chain audit, instance/generation binding, KeyMint/challenge/remote
  verifier layers, five mandatory negative tests, a one-time challenge ledger,
  and a detached verifier signature pinned by `config/evidence_trust.v1.json`.
- `device_profile_manifest`: one complete cross-layer Build/partition/HAL/
  feature/runtime profile. A declared capability without a passing backend is a
  hard failure.
- `xhs_signal_matrix`: separates `runtime_observed`, `static_possible`,
  `not_observed`, and `unknown`; PCAP remains domain/IP/port/timing evidence only.
- `artifact_manifest`: exact r45 source, partitions, target-files, host package,
  OCI, SBOM, signing and AVB evidence.
- `acceptance_report`: accepts only an immutable, detached-signed evidence index
  with exact file hashes and cross-bindings; hand-written `Passed` values are rejected.

JSON Schemas live in `schemas/`. Frozen model order and test-only TAC mappings
live in `config/profile_matrix.v1.json`. The mappings make no GSMA/OEM allocation
claim and are rejected outside the CTF flow.

## Safe first run

Create a blocked control bundle. This performs no build and touches no device:

```bash
python3 -m image_factory.ctf_control.cli bootstrap \
  --output-dir /sealed/aif-r45-ctf-control-001
```

The default build preflight must return `Blocked / Confirmed`. Replace each null
receipt in a working copy of `config/build_preconditions.v1.json` with a
repository-relative, SHA-256-bound `aif.ctf-prerequisite-receipt/v1`. Only then
bind a signature-verified `aif.ctf-one-shot-build-authorization/v1` with a unique
build nonce for the single controlled formal build.

## Identity lifecycle

The raw identity is written mode `0600`; the public manifest contains only
hashes. Do not place the restricted output or collision index in Git.
The default sealed root is `/sealed/aif`. On hosts with a read-only system root,
set `AIF_CTF_SEALED_ROOT` to one fixed, mode-`0700`, repository-external
directory. The CLI still requires the collision index and challenge ledger at
their canonical names under that root.

```bash
AIF_CTF_SEALED_ROOT=/secure/aif \
python3 -m image_factory.ctf_control.cli generate-identity \
  --profile-id magiccloud_182_sm_s9210_v21 \
  --instance-id ctf-a14-001 --generation 0 \
  --collision-index /secure/aif/identity-collision-index.json \
  --restricted-output /secure/aif/ctf-a14-001/identity.json \
  --manifest-output /secure/aif/ctf-a14-001/ctf_identity_manifest.json
```

After boot, fill `templates/identity_runtime_evidence.template.json` from the
standard Framework, modem AT, CTF Factory API, and Radio AIDL paths, then run
`verify-identity`. A property/Settings fallback, external radio registration,
or missing egress guard is a hard failure.

## Keybox intake

The user-supplied PEM private-key material, PEM chain, and authorization JSON
must all stay outside this repository. The material must be mode `0600`, and the authorization
must bind the exact material and chain SHA-256 values, profile, validity window,
CTF scope, and leaf public-key digest. Other vendor package formats require a
separately reviewed parser; they are not silently accepted.

```bash
python3 -m image_factory.ctf_control.cli audit-keybox \
  --material /sealed/keybox/key.pem \
  --certificate-chain /sealed/keybox/chain.pem \
  --authorization /sealed/keybox/authorization.json \
  --profile-id aif_phone14 --instance-id ctf-a14-001 --generation 0 \
  --output /sealed/aif/ctf-a14-001/keybox_binding_manifest.json
```

Intake alone deliberately reports `keybox_verified=Blocked`. Use
`finalize-keybox` only with a signed `keybox_verifier_receipt`, approved verifier
public key, live authorization window, random challenge binding, KeyMint result,
remote CTF verification, and all five negative-test evidence hashes. A missing
trust anchor keeps this Gate blocked.

## Profile matrix

The first four groups are AIF neutral, `SM-S9210`, `24053PY09C`, and
`23117RK66C`. `SM-F7210` then `RMX3841` are deterministic fallbacks. Online
metadata is only a candidate locator; it is not a complete profile.

Generate a stub, capture one zero-account disposable instance, fill every
section with a repository-external evidence path plus matching SHA-256, and run
`validate-profile --evidence-root ...`. Any incomplete section, fake digest,
matrix mismatch, or feature/backend contradiction rejects the profile.

## MagicCloud V3 adapter boundary

`magiccloud_adapter/scripts/build_bundle.py` creates a deterministic adapter
candidate only when the OCI layout/blobs, ADB, control API, init services,
identity startup hook, and frozen runtime contract are all self-contained.
`slot_gate.py` requires a signed/fingerprinted inventory covering exactly slots
1–5, a maximum 60-second age, and an unchanged server revision during a second
read before it emits a create-only CAS request. Packaging or slot selection is
not deployment proof; a bound create receipt and separate boot-chain evidence
remain mandatory.

## Final acceptance

Copy the evidence-index template to an external evidence root, bind every file
hash to the same profile/instance/generation/identity/Keybox/signed-partition/
host/slot/XHS session, and sign the raw index file with the approved CTF verifier
key. The default trust policy intentionally contains no key, so promotion cannot
occur before governance pins one. XHS evidence requires non-empty allowlisted
response fields, UI/account visibility proofs, a detail/link digest, and timed
immediate/2h/24h read-only receipts; PCAP is metadata only.

## Runtime and business order

1. Build diagnostic and formal artifacts from `android-14.0.0_r45` after the
   preflight opens.
2. Pass the formal `user/release-keys` artifact on independent ARM64
   KVM/Cuttlefish.
3. Build the MagicCloud V3 adapter from the same signed source artifact.
4. Use the read-only slot inventory Gate; never overwrite or delete an existing
   cloud instance.
5. Pass two instances, three cold boots each, new-device generation rotation,
   backup/restore, and a 24-hour soak without manual repair.
6. Only then use fresh userdata and independent CTF accounts for XHS 9.33.4 and
   9.43.1. Submit one comment and one test note per version, then perform only
   read-only immediate/2h/24h checks.

The formal image is frozen only when the MagicCloud report contains all eight
passing gates. CTF results never imply physical OEM equivalence, production XHS
normality, or GSMA/Google/carrier certification.
