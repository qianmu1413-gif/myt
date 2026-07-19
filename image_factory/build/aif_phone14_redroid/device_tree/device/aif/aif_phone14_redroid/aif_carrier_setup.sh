#!/system/bin/sh

set -eu

management_interface=eth0
carrier_interface=rmnet_data0
ip=/system/bin/ip
getprop=/system/bin/getprop
setprop=/system/bin/setprop

if [ ! -x "$ip" ] || [ ! -x "$getprop" ] || [ ! -x "$setprop" ]; then
    echo "AIF carrier setup requires ip, getprop and setprop" >&2
    exit 1
fi

"$setprop" vendor.aif.carrier.ready 0

is_ipv4() {
    candidate="$1"
    case "$candidate" in
        ""|*[!0-9.]*|.*|*.|*..*) return 1 ;;
    esac
    saved_ifs="$IFS"
    IFS=.
    set -- $candidate
    IFS="$saved_ifs"
    [ "$#" -eq 4 ] || return 1
    for octet do
        [ "$octet" -ge 0 ] 2>/dev/null || return 1
        [ "$octet" -le 255 ] || return 1
    done
    [ "$1" -ge 1 ] && [ "$1" -le 223 ] || return 1
    [ "$candidate" != "255.255.255.255" ]
}

source_interface="$("$getprop" ro.boot.aif_carrier_source)"
carrier_gateway="$("$getprop" ro.boot.aif_carrier_gateway)"
carrier_dns="$("$getprop" ro.boot.aif_carrier_dns)"

case "$source_interface" in
    ""|lo|"$management_interface"|"$carrier_interface")
        echo "AIF carrier source interface is invalid" >&2
        exit 1
        ;;
esac

if [ -z "$carrier_gateway" ]; then
    echo "AIF carrier gateway is missing" >&2
    exit 1
fi
if ! is_ipv4 "$carrier_dns"; then
    echo "AIF carrier DNS must be a valid unicast IPv4 address" >&2
    exit 1
fi

if [ ! -e "/sys/class/net/$management_interface" ] || \
   ! "$ip" -4 addr show dev "$management_interface" | grep -q 'inet ';
then
    echo "AIF management interface is unavailable" >&2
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
    if ! "$ip" -4 addr show dev "$source_interface" | grep -q 'inet '; then
        echo "AIF carrier source has no IPv4 address" >&2
        exit 1
    fi
    if ! "$ip" -4 route get "$carrier_gateway" | grep -q "dev $source_interface"; then
        echo "AIF carrier gateway is not reachable through the source interface" >&2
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

if [ ! -e "/sys/class/net/$management_interface" ] || \
   [ -e "/sys/class/net/$source_interface" ] || \
   [ ! -e "/sys/class/net/$carrier_interface" ]; then
    echo "AIF carrier interface did not converge" >&2
    exit 1
fi

if ! "$ip" -4 addr show dev "$carrier_interface" | grep -q 'inet '; then
    echo "AIF carrier interface lost its IPv4 address" >&2
    exit 1
fi
if ! "$ip" -4 route get "$carrier_gateway" | grep -q "dev $carrier_interface"; then
    echo "AIF carrier gateway is unavailable after rename" >&2
    exit 1
fi

"$setprop" vendor.aif.carrier.ready 1
exit 0
