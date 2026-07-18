#!/system/bin/sh

set -eu

source_interface=eth0
carrier_interface=rmnet_data0
ip=/system/bin/ip

if [ ! -x "$ip" ]; then
    echo "AIF carrier setup requires /system/bin/ip" >&2
    exit 1
fi

source_present=0
carrier_present=0
[ -e "/sys/class/net/$source_interface" ] && source_present=1
[ -e "/sys/class/net/$carrier_interface" ] && carrier_present=1

if [ "$source_present" -eq 1 ] && [ "$carrier_present" -eq 1 ]; then
    echo "AIF carrier interface conflict: both interfaces exist" >&2
    exit 1
fi

if [ "$carrier_present" -eq 0 ]; then
    if [ "$source_present" -ne 1 ]; then
        echo "AIF carrier source interface is missing" >&2
        exit 1
    fi
    "$ip" link set dev "$source_interface" down
    if ! "$ip" link set dev "$source_interface" name "$carrier_interface"; then
        "$ip" link set dev "$source_interface" up || true
        echo "AIF carrier interface rename failed" >&2
        exit 1
    fi
fi

"$ip" link set dev "$carrier_interface" up

if [ -e "/sys/class/net/$source_interface" ] || \
   [ ! -e "/sys/class/net/$carrier_interface" ]; then
    echo "AIF carrier interface did not converge" >&2
    exit 1
fi

if ! "$ip" -4 route show default dev "$carrier_interface" | grep -q '^default '; then
    echo "AIF carrier default route is missing after rename" >&2
    exit 1
fi

exit 0
