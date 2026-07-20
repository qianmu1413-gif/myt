# AIF R48 capability instrumentation probe

`AifR48CapabilityProbe` is an install-on-demand test APK. It is intentionally
excluded from `PRODUCT_PACKAGES` and the rootfs. The CNB component lane builds
the APK and preserves it as validation evidence.

For both BACK and FRONT Camera2 IDs the probe configures simultaneous
`YUV_420_888` and JPEG ImageReaders, captures three frames, reads every returned
plane, records row/pixel strides, hashes the actual bytes, records ImageReader
timestamps, and decodes each JPEG to confirm its dimensions. It emits one
base64-encoded `aif.r48-capability-evidence/v1` document in the instrumentation
result key `AIF_R48_EVIDENCE_B64`.

The probe does not restart the camera provider, and therefore cannot by itself
pass the complete G10 lifecycle gate. It does not contain or run a business app.

Run its local source-contract test with:

```sh
python3 test_probe_contract.py
```
