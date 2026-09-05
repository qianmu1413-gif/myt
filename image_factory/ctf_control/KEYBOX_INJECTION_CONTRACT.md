# Keybox runtime injection boundary

The control plane deliberately does not define a vendor-specific private-key
file format. The authorized package is injected by a separately reviewed,
instance-scoped provisioner into the selected KeyMint backend.

If no legitimate device package exists, the supported source is a
project-owned CTF authority created by `init-ctf-attestation-authority` and an
instance package created by `issue-ctf-keybox`. That package is software-only,
is detached-signed by the CTF authority, and is cryptographically bound to the
identity manifest, profile, hashed instance, and generation. Extracting or
reusing a physical/cloud-phone OEM Keybox is outside this path.

Creating an authority does not trust it. Its normalized SPKI digest must first
be pinned in the reviewed `config/ctf_attestation_trust.v1.json`. Issuance also
requires the restricted identity, current collision-ledger generation, and a
sealed one-shot issuance ledger; a retained old-generation manifest or a second
issuance for the same generation is rejected.

The provisioner must:

1. accept a `keybox_binding_manifest` and verify its authorization/material
   digests before opening the material; it must also require the detached-signed
   finalized `issuance_manifest` and a remote append-only/CAS issuance receipt;
2. bind the target `profile_id`, hashed `instance_id`, and `generation`;
3. expose no private bytes to stdout, build logs, OCI layers, userdata backups,
   or Git;
4. fail closed on rollback, wrong profile/instance, expired/revoked chain, or
   digest mismatch;
5. emit a short runtime wrapper plus a detached-signed
   `aif.keybox-verifier-receipt/v1`, never self-reported pass strings;
6. erase transient plaintext buffers and temporary files after the backend
   acknowledges provisioning.

The local issuance ledger writes `Pending` before key generation and changes it
to `Finalized` only after the audited binding exists. A `Pending` record blocks
automatic reissue. The local JSON ledger is explicitly not rollback-resistant;
therefore generated material remains `runtime_eligible=false` until a separate
remote append-only/CAS receipt proves monotonic inclusion. A binding file alone
must never be accepted by the runtime provisioner.

The backend's claimed SecurityLevel must match the remote verifier result.
Software-only consistency is allowed for this plan, but it must be reported as
`SOFTWARE`; it may not be relabeled `TRUSTED_ENVIRONMENT` or `STRONGBOX`.
The verifier receipt is valid only inside its timestamp window, must bind the
exact profile/hashed instance/generation and binding-manifest digest, and must
consume a unique challenge ID through the sealed challenge ledger.
