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

The default build preflight must return `Blocked / Confirmed` because
`config/build_evidence_trust.v1.json` intentionally pins no signer. A plain JSON
file, a `signature_verified: true` field, or a copied `Passed` value never opens
the Gate.

Each of the six frozen prerequisite entries must be an
`aif.detached-signed-json-reference/v1` object with exactly `path`, `sha256`,
`signature_path`, and `public_key_path`. The referenced
`aif.ctf-prerequisite-receipt/v1` must be detached-signed by a key pinned for the
prerequisite role and bind all of: its capability, evidence SHA-256, producer,
UTC issue/observation/expiry window, subject host fingerprint, exact r45 source,
frozen build-contract digest, and build-context digest. The authorization is the
same reference form, signed by the separately pinned authorization role. It
also binds the canonical receipt-set hash and all six receipt host fingerprints,
sets `one_shot: true`, and carries a 32–128 character unique nonce in a validity
window no longer than 15 minutes.

Before receipt validation, the CLI binds the build context to the real CNB
pipeline: `repository_slug` must match the configured `cnb` Git remote,
`pipeline_commit` must equal the repository's current `HEAD`, and
`pipeline_sha256` must equal the bytes of the dedicated frozen
`.cnb/aif_r45_ctf_build.yml` lane. Supply all four
inputs explicitly (or through `CNB_REPO_SLUG`, `CNB_COMMIT_SHA`,
`CNB_PIPELINE_SHA256`, and `CNB_PIPELINE_FILE`). Missing or partial values remain
Blocked. The one-shot authorization repeats all three identity values in
addition to signing the resulting build-context digest.

Dry-run validation remains blocked because it does not spend the grant. The
only command which opens the Gate atomically consumes the nonce in the canonical
sealed ledger; a second use is rejected:

```bash
AIF_CTF_SEALED_ROOT=/secure/aif \
python3 -m image_factory.ctf_control.cli build-preflight \
  --preconditions /secure/aif/build_preconditions.authorized.json \
  --trust-policy /secure/aif/build_evidence_trust.approved.json \
  --evidence-root /secure/aif/build-evidence \
  --authorization-ledger /secure/aif/build-authorization-ledger.json \
  --repository-slug myt.vbb/xiaohongshu \
  --pipeline-commit "$CNB_COMMIT_SHA" \
  --pipeline-sha256 "$CNB_PIPELINE_SHA256" \
  --pipeline-file "$PWD/.cnb/aif_r45_ctf_build.yml" \
  --consume-authorization \
  --output /secure/aif/build_preflight.consumed.json
```

The CLI refuses a non-canonical ledger. Its parent must be provisioned in
advance as a real current-owner mode-0700 directory; lock and ledger files must
be current-owner mode 0600, regular, and single-link. No symbolic or hard link
is followed. Replacement is atomic and both the file and parent directory are
synchronized before success. The ledger and trust provisioning are governance
inputs; neither belongs in a distributed image. Receipt public keys
may differ by subject host (for example CNB builder and ARM64 runtime), and the
authorization freezes the exact capability-to-host map.
For a consuming preflight, the authorized preconditions, trust policy, nonce
ledger, and signed-reference evidence root must all be outside Git. Relative
paths in every signed wrapper resolve only inside that explicit evidence root;
the repository remains the separate authority for the r45 contract, Git HEAD,
CNB remote, and dedicated pipeline bytes.

Formal artifact creation uses two more detached-signed reference wrappers: one
for `aif.ctf-formal-build-receipt/v1`, signed by the formal-build role, and one
whose payload resolves to the artifact's exact `signing_manifest.json`, signed
by the release-signing role. The build receipt binds the target, variant, r45
contract/context, complete artifact-set hash, signing-manifest hash, source
lineage, build host, AVB evidence, and forbidden-payload evidence. The signing
manifest binds every required signed partition exactly, target-files, APK/APEX
mapping evidence, and public certificate digests. Empty files, missing files,
extra/missing signed-image entries, and symbolic links are rejected.

```bash
python3 -m image_factory.ctf_control.cli artifact-manifest \
  --artifact-dir /secure/aif/r45-formal-output \
  --evidence-root /secure/aif/r45-formal-evidence \
  --build-receipt /secure/aif/r45-formal-evidence/build_receipt.reference.json \
  --signing-manifest-reference /secure/aif/r45-formal-evidence/signing_manifest.reference.json \
  --preconditions /secure/aif/build_preconditions.authorized.json \
  --trust-policy /secure/aif/build_evidence_trust.approved.json \
  --repository-slug myt.vbb/xiaohongshu \
  --pipeline-commit "$CNB_COMMIT_SHA" \
  --pipeline-sha256 "$CNB_PIPELINE_SHA256" \
  --pipeline-file "$PWD/.cnb/aif_r45_ctf_build.yml" \
  --runtime-target independent_arm64_kvm --variant formal \
  --output /secure/aif/r45-formal-evidence/artifact_manifest.json
```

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

When no legitimate physical-device material is available, create a
project-owned CTF authority and issue a separate software attestation key for
each profile/instance/generation. This is the default laboratory path; it does
not create Google/OEM trust, Play Integrity certification, StrongBox, or a
hardware-backed SecurityLevel.

All private material and identity manifests must stay outside this repository:

```bash
python3 -m image_factory.ctf_control.cli init-ctf-attestation-authority \
  --authority-dir /sealed/aif/ctf-attestation-authority \
  --authority-id aif-ctf-lab-v1
```

Review the emitted certificate and pin its authority ID, `spki_sha256`, and
certificate fingerprint as one tuple in
`config/ctf_attestation_trust.v1.json` through a separate reviewed commit.
Issuance fails closed while this frozen list is empty. Then issue from the
sealed identity and collision ledger:

```bash
python3 -m image_factory.ctf_control.cli issue-ctf-keybox \
  --authority-dir /sealed/aif/ctf-attestation-authority \
  --identity-manifest /sealed/aif/ctf-a14-001/ctf_identity_manifest.json \
  --restricted-identity /sealed/aif/ctf-a14-001/identity.json \
  --profile-id aif_phone14 --instance-id ctf-a14-001 --generation 0 \
  --output-dir /sealed/aif/ctf-a14-001/keybox
```

The issued authorization is detached-signed by the pinned CTF authority, binds
the restricted identity, current collision-ledger generation, identity-manifest
digest, and one-shot issuance ledger, and permits only `SOFTWARE`. The command
audits the new material immediately but deliberately leaves
KeyMint/challenge/remote verification blocked. Its local ledger writes
`Pending` before key generation, but local storage is not rollback-resistant;
the package remains `runtime_eligible=false` until a remote append-only/CAS
issuance receipt is attached and verified.

Externally supplied PEM private-key material, PEM chain, and authorization JSON
are still accepted through the v1 intake contract. They must remain outside the
repository. The material must be mode `0600`, and authorization must bind the
exact material and chain SHA-256 values, profile, validity window, CTF scope,
and leaf public-key digest. Other vendor package formats require a separately
reviewed parser; they are not silently accepted.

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
trust anchor keeps this Gate blocked. All material, including legacy v1 intake,
is currently hard-blocked by both `finalize-keybox` and final acceptance until
the signed finalized issuance record and remote append-only/CAS receipt are
verified by those paths; a green local verifier receipt or a changed schema
label cannot bypass that block.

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
