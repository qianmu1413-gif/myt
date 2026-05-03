"""
vivo 设备信息随机生成器
支持 vivo 2026年最新旗舰机型
"""
import random
import string
from typing import Dict, Any

# vivo 2026年最新旗舰机型
VIVO_MODELS = [
    {
        "manufacturer": "vivo",
        "brand": "vivo",
        "model": "V2329A",
        "marketing_name": "vivo X200 Pro",
        "android_version": "12",
        "sdk_version": "31",
        "build_id": "SP1A.210812.016",
        "build_fingerprint": "vivo/PD2329/V2329A:12/SP1A.210812.016/{build_number}:user/release-keys",
    },
    {
        "manufacturer": "vivo",
        "brand": "vivo",
        "model": "V2328A",
        "marketing_name": "vivo X200",
        "android_version": "12",
        "sdk_version": "31",
        "build_id": "SP1A.210812.016",
        "build_fingerprint": "vivo/PD2328/V2328A:12/SP1A.210812.016/{build_number}:user/release-keys",
    },
    {
        "manufacturer": "vivo",
        "brand": "vivo",
        "model": "V2327A",
        "marketing_name": "vivo X200 Ultra",
        "android_version": "12",
        "sdk_version": "31",
        "build_id": "SP1A.210812.016",
        "build_fingerprint": "vivo/PD2327/V2327A:12/SP1A.210812.016/{build_number}:user/release-keys",
    },
]

CHINESE_CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "武汉", "西安", "南京", "天津", "苏州", "郑州", "长沙", "东莞", "青岛", "沈阳", "宁波", "昆明", "福州"]

CHINESE_OPERATORS = [
    {"name": "中国移动", "mcc": "460", "mnc": "00", "code": "46000"},
    {"name": "中国联通", "mcc": "460", "mnc": "01", "code": "46001"},
    {"name": "中国电信", "mcc": "460", "mnc": "11", "code": "46011"},
]

WIFI_SSIDS = [
    "ChinaNet-", "CMCC-", "CU_", "TP-LINK_", "Xiaomi_", "HUAWEI-",
    "ASUS_", "Tenda_", "NETGEAR-", "Linksys_"
]


def generate_random_string(length: int, chars: str = string.ascii_uppercase + string.digits) -> str:
    """生成随机字符串"""
    return ''.join(random.choice(chars) for _ in range(length))


def generate_vivo_device_info(prefer_flagship: bool = True) -> Dict[str, Any]:
    """
    生成 vivo 设备信息

    Args:
        prefer_flagship: 是否优先选择旗舰机型

    Returns:
        包含完整设备信息的字典
    """
    # 选择机型
    if prefer_flagship:
        model = random.choice(VIVO_MODELS[:2])  # X200 Pro 或 X200
    else:
        model = random.choice(VIVO_MODELS)

    # 生成序列号
    serial = generate_random_string(12, string.ascii_uppercase + string.digits)

    # 生成 IMEI (15位数字)
    imei = '86' + ''.join(str(random.randint(0, 9)) for _ in range(13))

    # 生成 IMSI
    operator = random.choice(CHINESE_OPERATORS)
    imsi = operator["code"] + ''.join(str(random.randint(0, 9)) for _ in range(9))

    # 生成 ICCID (20位)
    iccid = '8986' + operator["mnc"].zfill(2) + ''.join(str(random.randint(0, 9)) for _ in range(14))

    # 生成 Android ID
    android_id = ''.join(random.choice('0123456789abcdef') for _ in range(16))

    # 生成 GAID
    gaid = f"{generate_random_string(8, '0123456789abcdef')}-{generate_random_string(4, '0123456789abcdef')}-{generate_random_string(4, '0123456789abcdef')}-{generate_random_string(4, '0123456789abcdef')}-{generate_random_string(12, '0123456789abcdef')}"

    # 生成 MAC 地址
    mac = ':'.join(f'{random.randint(0, 255):02x}' for _ in range(6))

    # 生成手机号
    phone_prefixes = ['130', '131', '132', '133', '134', '135', '136', '137', '138', '139',
                     '150', '151', '152', '153', '155', '156', '157', '158', '159',
                     '170', '171', '172', '173', '175', '176', '177', '178', '180',
                     '181', '182', '183', '184', '185', '186', '187', '188', '189']
    phone = random.choice(phone_prefixes) + ''.join(str(random.randint(0, 9)) for _ in range(8))

    # 选择城市
    city = random.choice(CHINESE_CITIES)

    # 生成 GPS 坐标（中国主要城市范围）
    lat = round(random.uniform(22.0, 45.0), 6)
    lon = round(random.uniform(100.0, 125.0), 6)

    # 生成 WiFi SSID
    wifi_prefix = random.choice(WIFI_SSIDS)
    wifi_suffix = generate_random_string(4, string.ascii_uppercase + string.digits)
    wifi_ssid = wifi_prefix + wifi_suffix

    # 生成 LAC 和 CID
    lac = random.randint(10000, 65535)
    cid = random.randint(10000000, 999999999)

    # 构建 build number
    build_number = generate_random_string(6, string.ascii_uppercase + string.digits)

    # 构建设备信息
    device_info = {
        "model_info": model,
        "fingerprint": {
            "imei": imei,
            "imsi": imsi,
            "iccid": iccid,
            "gaid": gaid,
            "phonenumber": phone,
            "mcc": operator["mcc"],
            "mnc": operator["mnc"],
            "opercode": operator["code"],
            "opername": operator["name"],
            "country": "CN",
            "language": "zh",
            "timezone": "Asia/Shanghai",
            "lat": lat,
            "lon": lon,
            "lac": lac,
            "cid": cid,
        },
        "device_props": [
            {"key": "ro.product.manufacturer", "value": model["manufacturer"], "description": "ro.product.manufacturer"},
            {"key": "ro.product.brand", "value": model["brand"], "description": "ro.product.brand"},
            {"key": "ro.product.model", "value": model["model"], "description": "ro.product.model"},
            {"key": "ro.product.device", "value": model["model"].lower().replace("-", ""), "description": "ro.product.device"},
            {"key": "ro.build.display.id", "value": model["build_id"], "description": "ro.build.display.id"},
            {"key": "ro.build.fingerprint", "value": model["build_fingerprint"].format(build_number=build_number), "description": "ro.build.fingerprint"},
            {"key": "ro.serialno", "value": serial, "description": "ro.serialno"},
            {"key": "ro.build.version.release", "value": model["android_version"], "description": "ro.build.version.release"},
            {"key": "ro.build.version.sdk", "value": model["sdk_version"], "description": "ro.build.version.sdk"},
            {"key": "persist.sys.timezone", "value": "Asia/Shanghai", "description": "persist.sys.timezone"},
            {"key": "gsm.sim.operator.numeric", "value": operator["code"], "description": "gsm.sim.operator.numeric"},
            {"key": "gsm.sim.operator.alpha", "value": operator["name"], "description": "gsm.sim.operator.alpha"},
            {"key": "gsm.operator.numeric", "value": operator["code"], "description": "gsm.operator.numeric"},
            {"key": "gsm.operator.alpha", "value": operator["name"], "description": "gsm.operator.alpha"},
            {"key": "sim.imsi", "value": imsi, "description": "sim.imsi"},
            {"key": "net.wifi.mac", "value": mac, "description": "net.wifi.mac"},
            {"key": "wifi.ssid", "value": wifi_ssid, "description": "wifi.ssid"},
            {"key": "android.id", "value": android_id, "description": "android.id"},
        ],
        "summary": {
            "机型": f"{model['marketing_name']} ({model['model']})",
            "Android版本": model["android_version"],
            "序列号": serial,
            "IMEI": imei,
            "IMSI": imsi,
            "Android ID": android_id,
            "MAC地址": mac,
            "运营商": operator["name"],
            "城市": city,
            "WiFi": wifi_ssid,
        }
    }

    return device_info


def print_device_info(device_info: Dict[str, Any]):
    """打印设备信息摘要"""
    print("\n" + "=" * 50)
    print("📱 vivo 设备信息")
    print("=" * 50)
    for key, value in device_info["summary"].items():
        print(f"  {key}: {value}")
    print("=" * 50 + "\n")
