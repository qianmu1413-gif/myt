# Keybox runtime injection boundary

The control plane deliberately does not define a vendor-specific private-key
file format. The authorized package is injected by a separately reviewed,
instance-scoped provisioner into the selected KeyMint backend.

The provisioner must:

1. accept a `keybox_binding_manifest` and verify its authorization/material
   digests before opening the material;
2. bind the target `profile_id`, hashed `instance_id`, and `generation`;
3. expose no private bytes to stdout, build logs, OCI layers, userdata backups,
   or Git;
4. fail closed on rollback, wrong profile/instance, expired/revoked chain, or
   digest mismatch;
5. emit a short runtime wrapper plus a detached-signed
   `aif.keybox-verifier-receipt/v1`, never self-reported pass strings;
6. erase transient plaintext buffers and temporary files after the backend
   acknowledges provisioning.

The backend's claimed SecurityLevel must match the remote verifier result.
Software-only consistency is allowed for this plan, but it must be reported as
`SOFTWARE`; it may not be relabeled `TRUSTED_ENVIRONMENT` or `STRONGBOX`.
The verifier receipt is valid only inside its timestamp window, must bind the
exact profile/hashed instance/generation and binding-manifest digest, and must
consume a unique challenge ID through the sealed challenge ledger.
