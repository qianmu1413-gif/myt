# AIF Phone 14 r45 CTF build lane

This directory freezes the new canonical source and promotion contract. It does
not inherit the historical r28 runtime verdict or the ReDroid r48 acquisition
budget.

The build is intentionally fail-closed. Run the control-plane build preflight
first. A formal build may start only when all six receipt fields are bound to
confirmed, digest-verified evidence and a signature-verified, nonce-bound
`aif.ctf-one-shot-build-authorization/v1` is present.

```bash
python3 -m image_factory.ctf_control.cli build-preflight \
  --preconditions image_factory/ctf_control/config/build_preconditions.v1.json \
  --output /sealed/aif-r45/build_preflight.json
```

The diagnostic image is never promotion eligible. The formal image must be a
`user` build signed with private release keys, use SELinux Enforcing and secure
ADB, and pass both positive boot and AVB tamper-negative verification. Keybox
material is injected per instance at runtime and never enters this build lane.

After a formal artifact manifest exists, `compile_ctf_instance.py` is the r45
instance compiler. It pins this contract digest, the formal artifact lineage,
the selected frozen Profile, the sealed global identity ledger, and the
generated identity manifest into one restricted instance input. It also
requires a repository-external project CTF attestation authority and issues one
software-only Keybox package for the exact profile/instance/generation. The
receipt records the package while KeyMint load, remote verification, and final
acceptance remain blocked until runtime evidence plus the remote append-only/CAS
issuance receipt exist. The historical
`aif_phone14/compile_instance.py` remains an explicit non-promotable r28/r48
comparison path and is not the r45 entrypoint.

On hosts where `/sealed/aif` is not the approved restricted volume, set
`AIF_CTF_SEALED_ROOT` to that pre-provisioned external directory. The instance
compiler and the control CLI then use the same collision ledger location.

The instance compiler also requires a detached signature over the complete
formal artifact manifest. Its signer must be pinned in
`instance_compiler_trust.v1.json`; the project CTF authority SPKI must be pinned
in `image_factory/ctf_control/config/ctf_attestation_trust.v1.json`. Both lists
are intentionally empty until the real controlled keys are created and
reviewed, so this command currently fails closed rather than accepting a
hand-written `Passed` manifest.

No r45 formal build is started by merely adding this contract. The current
preflight exits non-zero while any receipt or authorization is absent. This is
intentional: the CNB budget/cache receipt, external release-key mapping, ARM64
KVM host, and DRM render node have not yet been supplied in this workspace.

## Compile-only engineering lane

The root `.cnb.yml` also exposes the explicit API event
`api_trigger_aif_phone14_r45_compile_only`. It exists only to prove that the
pinned r45 source, AIF product, modem changes, and required partition set can
compile on the reviewed 32-CPU CNB builder while reusing a named source/output
copy-on-write cache group. It does not weaken or replace the formal lane.

The event requires the exact pipeline commit and a request ID of the form
`r45co-` plus 32 lowercase hexadecimal characters. CNB repository trigger
permission is the authorization boundary. The request ID is a correlation ID,
not an authorization credential. A 20-hour CNB repository pipeline lock rejects
concurrent compile-only pipelines. The volume-local consumed-request ledger is
only a best-effort same-cache duplicate guard: a failed copy-on-write pipeline
does not merge it, and a different CNB node does not share it. It therefore makes
no global one-shot or anti-rollback claim.

Each build receives an isolated source and OUT tree inside the
`aif-phone14-r45-compile-only` cache group, without claiming that the cache is
portable across different CNB nodes. The pipeline uses CNB copy-on-write rather
than a direct read-write mount so the user-namespace build container has an
isolated writable layer. Both the short preflight and the long build perform a
real create/write/read/delete probe; the long build does this before recording
its request ID. Its collected target-files and OCI are marked
`aosp_test_keys_not_release_keys` and `promotion_eligible=false`. Release
signing, the independently signed ARM64 host package, runtime boot, AVB tamper
rejection, Keybox, MagicCloud, and Xiaohongshu gates remain `NotRun`.

Run `api_trigger_aif_phone14_r45_compile_volume_preflight` against the same
commit first. It mounts the same cache group and proves that its assigned live
builder has 32 CPUs, 64 GiB effective RAM, at least 400 GiB free, and an actually
writable user-namespace volume. Because CNB cache groups are node-local, the long
build repeats all resource and write checks before its request ID is recorded.
