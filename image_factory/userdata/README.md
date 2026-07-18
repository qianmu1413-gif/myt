# Userdata inputs

The AIF Phone 14 ReDroid validation artifact contains no shared IMEI, IMSI,
ICCID or MSISDN. Generate each instance input with `compile_instance.py` and
`render_modem_identity.py`, then install the three restricted files into a new
userdata volume before its first Android boot:

```bash
./image_factory/userdata/install_redroid_modem_inputs.sh \
  /secure/path/to/rendered-modem-inputs \
  aif-phone14-instance-001-data
```

The installer atomically creates `/data/vendor/aif/modem`, enforces directory
metadata `1001:1001/0770` and file metadata `1001:1001/0600`, and refuses a
volume already attached to any container or containing existing modem state.
It does not create a volume, overwrite identity, or print identifiers.

Installation success proves input placement only. Android Radio/Telephony,
userdata xattr and SELinux preservation, G11 and M6 remain `NotRun / Unknown`
until runtime evidence exists.
