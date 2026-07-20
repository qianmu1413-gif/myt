# AIF GNSS provider

This directory binds the pinned Android 14 AOSP `com.android.hardware.gnss`
example APEX to a pure C++ AIF route model. The AOSP service retains its full
Stable AIDL v3 extension implementation; AIF replaces only the location and
satellite data source through `patch_upstream_example.py`.

`gnss_route.csv` is installed as
`/vendor/etc/aif/gnss_route.csv`; the service fails closed when the file is
missing or malformed.

The model uses Android elapsed realtime for location and satellite event
timestamps. Wall-clock time is used only for `GnssLocation.timestampMillis`.
Speed and bearing are derived from adjacent route points. Satellite C/N0,
elevation and azimuth evolve from the same monotonic timeline.

This is a software environment provider. It does not claim a physical antenna,
RF path, OEM GNSS chipset, raw measurement accuracy, or hardware backing.
There is no second AIF Binder service: the upstream APEX remains the sole
`IGnss/default` owner, which prevents non-null extension and double-registration
failures. `upstream-gnss-default.rc` and `upstream-gnss-default.xml` are
read-only audit snapshots; the installed files come from the pinned AOSP APEX.
The bounded patch also replaces the upstream `Google, Cuttlefish` system name
with `AIF software GNSS provider`; it does not claim an OEM chipset identity.

Run the host contract test on macOS or Linux:

```sh
python3 tests/test_contract.py
```

Android integration must apply the patch before building the upstream APEX and
must include `com.android.hardware.gnss` plus `aif-gnss-route-config`. A pinned
component build and runtime VTS/framework probes are still required before G14
can be promoted.

The three patched `hardware/interfaces` files must be restored byte-for-byte
from Git HEAD before every persistent CNB build, then included in the managed
source seal after patching. `INTEGRATION_CONTRACT.json` records those files and
forbids accepting a partially patched cache as reproducible input.
