# Android 14 r45 formal CNB lane

This directory contains the fail-closed CNB lane in
`.cnb/aif_r45_ctf_build.yml`. It does not replace the r28 bring-up lane and it
must not be triggered until every external input below has been provisioned.

## Default state

The checked-in configuration is intentionally **Blocked**:

- `arm64_host_package_trust.v1.json` trusts no producer key.
- no release private keys or signed authorization receipts are stored in Git;
- the persistent nonce ledger must already exist with owner-only permissions;
- runtime boot, AVB tamper rejection, MagicCloud, KeyMint, and XHS acceptance
  are outside the build-only result.

The x86_64 build runner does not claim that it can cross-produce the ARM64
Cuttlefish host package. That package is a signed input from an independent
ARM64 runner.

## Required CNB secrets and volumes

Set all variables before the one explicit API trigger:

- `AIF_EXPECTED_PIPELINE_COMMIT`: the exact 40-hex commit being run;
- `AIF_BUILD_REQUEST_ID`: the authorized request identifier;
- `AIF_R45_BUILD_VOLUME`: persistent read-write source/output/cache volume;
- `AIF_R45_RELEASE_KEYS_VOLUME`: read-only release-signing key domain;
- `AIF_R45_AUTHORIZATION_VOLUME`: read-only signed preconditions, trust policy,
  and prerequisite evidence;
- `AIF_R45_ARM64_HOST_PACKAGE_VOLUME`: read-only ARM64 producer output;
- `AIF_ARM64_HOST_PACKAGE_INPUT_ID`: one specific producer output directory.

The persistent volume must be prepared before the build. It must contain:

```text
/aif/.aif-r45-persistent-volume                 # exact text: aif-r45-persistent-v1
/aif/r45/sealed/                               # current owner, mode 0700
/aif/r45/sealed/build-authorization-ledger.json # regular file, current owner, mode 0600
```

The ledger starts with this structure and must never be recreated to erase
consumption history:

```json
{"schema_version":"aif.ctf-build-authorization-ledger/v1","consumed":{}}
```

The read-only authorization mount must contain:

```text
/aif-authorization/authorized-preconditions.json
/aif-authorization/build-evidence-trust.json
/aif-authorization/evidence/...
```

These are passed explicitly to the shared `build-preflight` command. The
checked-in null/empty defaults are never substituted during a formal run. The
external `build-evidence-trust.json` must nevertheless be byte-identical to the
reviewed `image_factory/ctf_control/config/build_evidence_trust.v1.json` in the
same pipeline commit. Approving signer keys therefore requires a reviewed Git
change; replacing both the receipts and an arbitrary external trust list cannot
authorize a build.

## Independent ARM64 producer contract

The selected input directory is
`/aif-arm64-host-package/$AIF_ARM64_HOST_PACKAGE_INPUT_ID` and must contain:

```text
cvd-host_package.tar.gz
host_package_receipt.json
host_package_receipt.sig
host_package_receipt.pub.pem
```

The detached-signed receipt uses schema
`aif.r45-arm64-host-package-receipt/v1`. It binds the package digest to:

- `android-14.0.0_r45` and manifest commit
  `cdd65f69a8434b04def0262e13b55af8da8527cd`;
- the exact revision-locked `repo_manifest.xml` digest;
- build contract digest, build-context digest, pipeline commit, and build ID;
- an ARM64/aarch64 producer identity and a validity window no longer than 48
  hours.

The producer public-key digest must be reviewed and pinned in
`arm64_host_package_trust.v1.json` in the same committed pipeline revision.
The package is also inspected for AArch64 ELF executables after signature and
digest verification.

## Stage boundary

The lane performs one authorization consumption, pinned r45 sync with j16 then
j8/j4 bounded retries, AIF source staging, a `user` build, external release
signing, exact artifact/SBOM collection, ARM64 OCI push, and live registry
readback. Every stage carries contract, context, nonce, pipeline commit, and
build ID bindings.

Its final evidence remains build-only. A successful lane is not evidence of a
successful ARM64 KVM cold boot, AVB positive/negative behavior, MagicCloud
deployment, Keybox/KeyMint verification, or Xiaohongshu business acceptance.
Keybox material is forbidden from the build, authorization, and release-key
volumes.
