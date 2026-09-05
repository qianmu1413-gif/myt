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

The formal consumer lane does not produce its own Cuttlefish host package. The
package is a signed input from an independently authorized producer. That
producer may be an ARM64 runner or a trusted x86_64/amd64 cross-build runner;
in either case the packaged Cuttlefish executables themselves must be AArch64.
The separate `arm64_kvm_present` and `drm_render_node_present` prerequisite
receipts remain mandatory and are not implied by the producer architecture.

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
`aif.r45-arm64-host-package-receipt/v2`. It can be generated before the
consumer CNB build starts and binds the package digest to:

- `android-14.0.0_r45` and manifest commit
  `cdd65f69a8434b04def0262e13b55af8da8527cd`;
- the exact revision-locked `repo_manifest.xml` digest;
- the build contract digest and exact consumer pipeline commit;
- the producer build ID, runner ID, runner architecture, and a validity window
  no longer than 48 hours. The producer helper defaults to the full 48-hour
  window.

It deliberately does not bind a future consumer `CNB_BUILD_ID` or build-context
digest. After the consumer syncs r45, it verifies the receipt's manifest digest
against the `repo manifest -r` bytes produced by that build, then verifies the
contract and pipeline commit against the bound consumer context.

Create the immutable input directory with the producer helper (private-key and
volume paths are examples and must remain outside Git):

```sh
python3 image_factory/build/aif_phone14_r45_ctf/produce_arm64_host_package_receipt.py \
  --host-package /producer/dist/cvd-host_package.tar.gz \
  --repo-manifest /producer/evidence/repo_manifest.xml \
  --contract image_factory/build/aif_phone14_r45_ctf/build_contract.json \
  --pipeline-commit "$AIF_EXPECTED_PIPELINE_COMMIT" \
  --producer-build-id "$PRODUCER_BUILD_ID" \
  --producer-runner-id "$PRODUCER_RUNNER_ID" \
  --producer-architecture x86_64 \
  --private-key /producer/secrets/host-package-receipt.pem \
  --public-key /producer/secrets/host-package-receipt.pub.pem \
  --output-dir "/aif-arm64-host-package/$AIF_ARM64_HOST_PACKAGE_INPUT_ID"
```

The producer public-key digest must be reviewed and pinned in
`arm64_host_package_trust.v1.json` in the same committed pipeline revision.
The package is also inspected after signature and digest verification. Every
preferred Cuttlefish executable and every executable ELF member is scanned;
the observed architecture set must be exactly `aarch64`. A trusted x86_64
producer therefore cannot authorize an x86_64 or mixed-architecture package.

Before reserving a build or consuming its authorization/nonce, run the early
input gate. It does not require a consumer build ID or build context: it binds
directly to the checked-in contract digest and expected pipeline commit. It
repeats trust, signature, receipt binding, package digest, and full ELF checks,
and by default requires at least 24 hours of receipt validity to remain:

```sh
python3 image_factory/build/aif_phone14_r45_ctf/verify_arm64_host_package.py \
  --early \
  --input-root /aif-arm64-host-package \
  --input-id "$AIF_ARM64_HOST_PACKAGE_INPUT_ID" \
  --trust-policy image_factory/build/aif_phone14_r45_ctf/arm64_host_package_trust.v1.json \
  --contract image_factory/build/aif_phone14_r45_ctf/build_contract.json \
  --pipeline-commit "$AIF_EXPECTED_PIPELINE_COMMIT" \
  --output "$EVIDENCE_DIR/arm64_host_package_input_early_verification.json"
```

The post-sync gate must still run against the actual `repo manifest -r`
output. It fully reverifies the same signed input, compares that manifest's
digest with the v2 receipt, and emits the v2 verification report with
`verification_phase=post_sync` and `repo_manifest_verified=true`.

After the one-shot authorization is consumed and its context is claimed, but
before source sync, `verify_release_signing_inputs.py` validates the signed
policy binding, key-domain evidence, all required private keys, public
certificates, manifest/evidence key pairs, path safety, and owner-only private
key permissions. A bad key mount therefore fails before the costly stages.

## Stage boundary

The lane performs the early ARM64 input gate, one authorization consumption,
release-key input verification, pinned r45 sync with j16 then j8/j4 bounded
retries, post-sync manifest verification, AIF source staging, a `user` build,
external release signing, exact artifact/SBOM collection, ARM64 OCI push, and
live registry readback. Final build evidence binds both ARM64 verification
reports, the pre-build signing-input report, and the release-signing execution
report. Every stage carries contract, context, nonce, pipeline commit, and build
ID bindings.

Its final evidence remains build-only. A successful lane is not evidence of a
successful ARM64 KVM cold boot, AVB positive/negative behavior, MagicCloud
deployment, Keybox/KeyMint verification, or Xiaohongshu business acceptance.
Keybox material is forbidden from the build, authorization, and release-key
volumes.
