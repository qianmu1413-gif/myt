# AIF Health and Thermal provider

This directory contains the Android 14 r45 Stable AIDL Health v3 and Thermal v2
services backed by one shared software environment model.

The model samples `/proc/loadavg`, normalizes it by online CPU count, and uses
that load to evolve current draw and CPU, battery and skin temperatures.
Charging is controlled by `persist.vendor.aif.power.scenario` with these values:

- `unplugged`
- `usb_slow`
- `usb_fast`
- `wireless`

Initial values and physical model constants are installed from
`power_thermal.conf`. Unknown properties preserve the previous valid scenario.
The service fails closed if its configuration is missing or malformed.

This is a coherent software power model, not a physical fuel gauge, PMIC,
charger IC, or hardware-backed thermal sensor. It does not implement the Power
hint/session HAL; that remains a separate G14/G12 integration requirement.

Run the host contract test on macOS or Linux:

```sh
python3 tests/test_contract.py
```

Android component compilation and runtime framework/VTS probes are still
required before G14 can be promoted.

Thermal v2 cooling-device callbacks are driven by the same model as CPU
temperature and expose milliwatts plus a one-second accounting window. Health
v3 reports charging state and policy explicitly and keeps charger presence,
battery-current sign, and thermal health mutually consistent.

Binder callbacks are removed after an observed transaction failure, but an
explicit death-recipient lifecycle has not yet been proven on the target
runtime. Callback-death cleanup therefore remains `NotRun / Unknown` and must
not be promoted from host tests.

## Required replacement

The R47 base currently installs `android.hardware.health-service.example` and
`android.hardware.thermal@2.0-service.mock`. Integration must remove both
packages before adding `aif-environment-service`; keeping either old manifest
or init rc is a hard failure because it creates a second default HAL surface or
leaves the old fixed `test temperature sensor` observable. The exact package
and rootfs rules are machine-readable in `INTEGRATION_CONTRACT.json`.

After packaging, audit the extracted vendor tree and the running instance:

```sh
service list | grep 'android.hardware.health.IHealth/default'
service list | grep 'android.hardware.thermal.IThermal/default'
lshal | grep -E 'health|thermal'
find /vendor/etc/vintf/manifest -type f -maxdepth 1 -print
```

Each AIDL default instance must have one owner; the legacy HIDL thermal mock,
its rc, and its VINTF fragment must be absent.

An enforcing build also needs a dedicated service domain carrying both
`hal_health` and `hal_thermal` server attributes, read access to `/proc/loadavg`
and `/vendor/etc/aif`, plus a typed `persist.vendor.aif.power.scenario`
property. These requirements are recorded, not silently bypassed with
permissive policy, in `INTEGRATION_CONTRACT.json`.

The current MVP state is in memory. Restarting the service resets capacity and
temperature to the configured initial state, so provider-restart persistence
and snapshot stability remain `NotRun / Unknown`; neither is a G14 pass until a
sealed state store and restore test are added.
