# AIF Power HAL

This provider owns the Android 14 Stable AIDL V5
`android.hardware.power.IPower/default` instance. It replaces the upstream
example service so runtime ownership can be attributed to AIF source.

The current ReDroid validation runtime has no independent, auditable CPU
governor backend. Mode and boost requests are stable no-ops, their capability
queries return `false`, and Hint Session/FMQ methods return
`EX_UNSUPPORTED_OPERATION`. This prevents the image from advertising effects it
cannot produce.

Build and static contract tests do not prove runtime registration or VTS. G14
remains `NotRun / Unknown` until an ARM64 instance shows one AIF-owned V5
instance, no example owner, SELinux Enforcing, clean AVC evidence, and the
functional probe results required by the runtime gate.
