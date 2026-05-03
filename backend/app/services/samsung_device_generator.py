"""
三星设备信息随机生成器
每次创建/复制云机时生成全新的、唯一的三星设备信息，用于防风控

支持三星最新旗舰机型：
- Galaxy S25 Ultra / S25+ / S25
- Galaxy S24 Ultra / S24+ / S24
- Galaxy S23 Ultra / S23+ / S23
- Galaxy Z Fold6 / Z Flip6
- Galaxy Z Fold5 / Z Flip5
- Galaxy A55 / A54 / A35
"""
import random
import string
import uuid
import time
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List


# ==================== 三星最新机型数据库 ====================

SAMSUNG_MODELS = [
    # Galaxy S25 系列 (2025)
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S938B",
        "marketing_name": "Galaxy S25 Ultra",
        "android_version": "15",
        "sdk_version": "35",
        "build_id": "AP3A.250205.004",
        "build_fingerprint": "samsung/s25ultra/s25ultra:15/AP3A.250205.004/{build_number}:user/release-keys",
        "resolution": "1440x3120",
        "dpi": 505,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S936B",
        "marketing_name": "Galaxy S25+",
        "android_version": "15",
        "sdk_version": "35",
        "build_id": "AP3A.250205.004",
        "build_fingerprint": "samsung/s25plus/s25plus:15/AP3A.250205.004/{build_number}:user/release-keys",
        "resolution": "1440x3120",
        "dpi": 505,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S931B",
        "marketing_name": "Galaxy S25",
        "android_version": "15",
        "sdk_version": "35",
        "build_id": "AP3A.250205.004",
        "build_fingerprint": "samsung/s25/s25:15/AP3A.250205.004/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 425,
    },
    # Galaxy S24 系列 (2024)
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S928B",
        "marketing_name": "Galaxy S24 Ultra",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/s24ultra/s24ultra:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1440x3120",
        "dpi": 505,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S926B",
        "marketing_name": "Galaxy S24+",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/s24plus/s24plus:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1440x3120",
        "dpi": 505,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S921B",
        "marketing_name": "Galaxy S24",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/s24/s24:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 425,
    },
    # Galaxy S23 系列 (2023)
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S918B",
        "marketing_name": "Galaxy S23 Ultra",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/s23ultra/s23ultra:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1440x3088",
        "dpi": 500,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S916B",
        "marketing_name": "Galaxy S23+",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/s23plus/s23plus:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 393,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-S911B",
        "marketing_name": "Galaxy S23",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/s23/s23:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 425,
    },
    # Galaxy Z Fold 系列
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-F956B",
        "marketing_name": "Galaxy Z Fold6",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/zfold6/zfold6:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2316",
        "dpi": 374,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-F946B",
        "marketing_name": "Galaxy Z Fold5",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/zfold5/zfold5:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2316",
        "dpi": 374,
    },
    # Galaxy Z Flip 系列
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-F741B",
        "marketing_name": "Galaxy Z Flip6",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/zflip6/zflip6:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2640",
        "dpi": 425,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-F731B",
        "marketing_name": "Galaxy Z Flip5",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/zflip5/zflip5:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2640",
        "dpi": 425,
    },
    # Galaxy A 系列 (中端热门)
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-A556B",
        "marketing_name": "Galaxy A55",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/a55/a55:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 393,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-A546B",
        "marketing_name": "Galaxy A54",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/a54/a54:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 393,
    },
    {
        "manufacturer": "samsung",
        "brand": "samsung",
        "model": "SM-A356B",
        "marketing_name": "Galaxy A35",
        "android_version": "14",
        "sdk_version": "34",
        "build_id": "UP1A.231005.007",
        "build_fingerprint": "samsung/a35/a35:14/UP1A.231005.007/{build_number}:user/release-keys",
        "resolution": "1080x2340",
        "dpi": 393,
    },
]

# 三星设备型号后缀变体（不同地区版本）
MODEL_SUFFIXES = ["B", "B/DS", "N", "U", "U1", "W"]

# 中国运营商 MCC/MNC 数据
CHINA_CARRIERS = [
    {"mcc": "460", "mnc": "00", "opername": "中国移动", "opercode": "46000"},
    {"mcc": "460", "mnc": "01", "opername": "中国联通", "opercode": "46001"},
    {"mcc": "460", "mnc": "02", "opername": "中国移动", "opercode": "46002"},
    {"mcc": "460", "mnc": "03", "opername": "中国电信", "opercode": "46003"},
    {"mcc": "460", "mnc": "07", "opername": "中国移动", "opercode": "46007"},
    {"mcc": "460", "mnc": "08", "opername": "中国移动", "opercode": "46008"},
    {"mcc": "460", "mnc": "11", "opername": "中国电信", "opercode": "46011"},
]

# 中国主要城市GPS坐标（用于模拟真实位置）
CHINA_CITIES_GPS = [
    {"city": "北京", "lat": 39.9042, "lon": 116.4074},
    {"city": "上海", "lat": 31.2304, "lon": 121.4737},
    {"city": "广州", "lat": 23.1291, "lon": 113.2644},
    {"city": "深圳", "lat": 22.5431, "lon": 114.0579},
    {"city": "杭州", "lat": 30.2741, "lon": 120.1551},
    {"city": "成都", "lat": 30.5728, "lon": 104.0668},
    {"city": "武汉", "lat": 30.5928, "lon": 114.3055},
    {"city": "南京", "lat": 32.0603, "lon": 118.7969},
    {"city": "重庆", "lat": 29.4316, "lon": 106.9123},
    {"city": "天津", "lat": 39.3434, "lon": 117.3616},
    {"city": "苏州", "lat": 31.2990, "lon": 120.5853},
    {"city": "西安", "lat": 34.3416, "lon": 108.9398},
    {"city": "长沙", "lat": 28.2282, "lon": 112.9388},
    {"city": "郑州", "lat": 34.7466, "lon": 113.6254},
    {"city": "青岛", "lat": 36.0671, "lon": 120.3826},
    {"city": "大连", "lat": 38.9140, "lon": 121.6147},
    {"city": "厦门", "lat": 24.4798, "lon": 118.0894},
    {"city": "福州", "lat": 26.0745, "lon": 119.2965},
    {"city": "济南", "lat": 36.6512, "lon": 116.9972},
    {"city": "合肥", "lat": 31.8206, "lon": 117.2272},
]

# WiFi名称池
WIFI_NAMES = [
    "ChinaNet-", "CMCC-", "ChinaUnicom-", "TP-LINK_", "HUAWEI-", "Xiaomi_",
    "MERCURY_", "FAST_", "Tenda_", "ASUS_", "NETGEAR-", "D-Link_",
    "HOME-", "WiFi-", "MyHome-", "Office-", "Guest-",
]


def _generate_imei() -> str:
    """生成有效的15位IMEI号（符合Luhn校验算法）"""
    # 三星TAC码（前8位）
    samsung_tacs = [
        "35332510", "35388809", "35490911", "35566110",
        "35738010", "35929005", "86446903", "35236210",
        "35406110", "35178610", "35523710", "35685610",
        "35914810", "35260910", "35467310", "35720610",
        "35895405", "35124510", "35301210", "35640510",
    ]
    tac = random.choice(samsung_tacs)
    # 生成6位序列号
    serial = ''.join(random.choices(string.digits, k=6))
    partial = tac + serial

    # Luhn校验位计算
    digits = [int(d) for d in partial]
    total = 0
    for i, d in enumerate(digits):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    check = (10 - (total % 10)) % 10

    return partial + str(check)


def _generate_imsi(carrier: Dict) -> str:
    """生成IMSI号（15位: MCC+MNC+MSIN）"""
    mcc = carrier["mcc"]
    mnc = carrier["mnc"]
    # MSIN: 10位随机数字
    msin_len = 15 - len(mcc) - len(mnc)
    msin = ''.join(random.choices(string.digits, k=msin_len))
    return mcc + mnc + msin


def _generate_iccid(carrier: Dict) -> str:
    """生成ICCID号（19-20位）"""
    # 格式: 89(固定) + 国家代码86(中国) + 运营商代码 + 序列号
    prefix = "8986"
    # 运营商代码
    carrier_codes = {"46000": "06", "46001": "01", "46002": "06",
                     "46003": "03", "46007": "07", "46008": "08", "46011": "03"}
    carrier_code = carrier_codes.get(carrier["opercode"], "06")
    # 随机序列号
    serial_len = 20 - len(prefix) - len(carrier_code) - 1  # -1 for check digit
    serial = ''.join(random.choices(string.digits, k=serial_len))
    partial = prefix + carrier_code + serial

    # Luhn校验位
    digits = [int(d) for d in partial]
    total = 0
    for i, d in enumerate(digits):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    check = (10 - (total % 10)) % 10

    return partial + str(check)


def _generate_android_id() -> str:
    """生成16位十六进制 Android ID"""
    return ''.join(random.choices('0123456789abcdef', k=16))


def _generate_serial_number() -> str:
    """生成三星风格的序列号"""
    # 三星序列号格式: R + 2位字母 + 1位字母/数字 + 8位字母数字
    prefix = "R"
    part1 = ''.join(random.choices(string.ascii_uppercase, k=2))
    part2 = random.choice(string.ascii_uppercase + string.digits)
    part3 = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
    return prefix + part1 + part2 + part3


def _generate_mac_address() -> str:
    """生成三星设备MAC地址"""
    # 三星OUI（厂商前缀）
    samsung_ouis = [
        "7c:2e:bd", "a8:7d:12", "e4:7c:f9", "c0:bd:d1",
        "50:a4:c8", "10:d5:42", "28:cc:01", "ac:5f:3e",
        "34:23:ba", "4c:bc:98", "58:c3:8b", "b0:72:bf",
        "d0:87:e2", "e8:50:8b", "f4:09:d8", "00:21:19",
        "1c:af:05", "38:01:97", "44:78:3e", "6c:f3:73",
    ]
    oui = random.choice(samsung_ouis)
    # 后3字节随机
    suffix = ':'.join([format(random.randint(0, 255), '02x') for _ in range(3)])
    return f"{oui}:{suffix}"


def _generate_gaid() -> str:
    """生成 Google Advertising ID (GAID)"""
    return str(uuid.uuid4())


def _generate_phone_number() -> str:
    """生成中国手机号"""
    prefixes = [
        "130", "131", "132", "133", "134", "135", "136", "137", "138", "139",
        "150", "151", "152", "153", "155", "156", "157", "158", "159",
        "170", "171", "172", "173", "175", "176", "177", "178",
        "180", "181", "182", "183", "184", "185", "186", "187", "188", "189",
        "191", "193", "195", "196", "197", "198", "199",
    ]
    prefix = random.choice(prefixes)
    suffix = ''.join(random.choices(string.digits, k=8))
    return prefix + suffix


def _generate_wifi_name() -> str:
    """生成随机WiFi名称"""
    prefix = random.choice(WIFI_NAMES)
    suffix = ''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return prefix + suffix


def _generate_build_number() -> str:
    """生成三星风格的构建编号"""
    # 格式: S9XXBXXUxAXXx
    letters = ''.join(random.choices(string.ascii_uppercase, k=3))
    digits = ''.join(random.choices(string.digits, k=2))
    suffix = random.choice(string.ascii_lowercase)
    return f"{letters}{digits}{suffix}"


def _add_gps_jitter(lat: float, lon: float, radius_km: float = 10.0) -> tuple:
    """给GPS坐标添加随机偏移（模拟同城不同位置）"""
    # 1度纬度 ≈ 111km
    lat_jitter = random.uniform(-radius_km / 111, radius_km / 111)
    lon_jitter = random.uniform(-radius_km / 111, radius_km / 111)
    return round(lat + lat_jitter, 6), round(lon + lon_jitter, 6)


def generate_samsung_device_info(
    prefer_flagship: bool = True,
    city: Optional[str] = None,
) -> Dict[str, Any]:
    """
    生成一套完整的、随机的三星设备信息

    Args:
        prefer_flagship: 是否优先选择旗舰机型（S25/S24 Ultra等）
        city: 指定城市名称，不指定则随机选择

    Returns:
        完整的设备信息字典，包含以下字段：
        - device_model: 设备型号信息
        - fingerprint: 指纹信息（用于 update_fingerprint API）
        - device_props: 设备属性列表（用于 update_device_info API）
        - wifi: WiFi相关信息
        - summary: 人类可读的摘要
    """
    # 选择机型
    if prefer_flagship:
        # 旗舰机型权重更高（S25 Ultra > S25+ > S24 Ultra > ...）
        weights = []
        for m in SAMSUNG_MODELS:
            if "S25 Ultra" in m["marketing_name"]:
                weights.append(25)
            elif "S25" in m["marketing_name"]:
                weights.append(15)
            elif "S24 Ultra" in m["marketing_name"]:
                weights.append(15)
            elif "S24" in m["marketing_name"]:
                weights.append(10)
            elif "Fold" in m["marketing_name"]:
                weights.append(8)
            elif "S23" in m["marketing_name"]:
                weights.append(5)
            else:
                weights.append(3)
        model = random.choices(SAMSUNG_MODELS, weights=weights, k=1)[0]
    else:
        model = random.choice(SAMSUNG_MODELS)

    # 选择运营商
    carrier = random.choice(CHINA_CARRIERS)

    # 选择城市GPS
    if city:
        city_info = next((c for c in CHINA_CITIES_GPS if c["city"] == city), None)
        if not city_info:
            city_info = random.choice(CHINA_CITIES_GPS)
    else:
        city_info = random.choice(CHINA_CITIES_GPS)

    lat, lon = _add_gps_jitter(city_info["lat"], city_info["lon"])

    # 生成所有唯一标识符
    imei = _generate_imei()
    imsi = _generate_imsi(carrier)
    iccid = _generate_iccid(carrier)
    android_id = _generate_android_id()
    serial = _generate_serial_number()
    mac = _generate_mac_address()
    gaid = _generate_gaid()
    phone = _generate_phone_number()
    wifi_name = _generate_wifi_name()
    build_number = _generate_build_number()

    # 构建指纹字符串
    build_fp = model["build_fingerprint"].format(build_number=build_number)

    # 返回完整的设备信息
    result = {
        # 设备型号基本信息
        "device_model": {
            "manufacturer": model["manufacturer"],
            "brand": model["brand"],
            "model": model["model"],
            "marketing_name": model["marketing_name"],
            "android_version": model["android_version"],
            "sdk_version": model["sdk_version"],
            "build_id": model["build_id"],
            "build_fingerprint": build_fp,
            "serial": serial,
        },

        # 指纹信息（对应 MoyuntengAPIClient.update_fingerprint）
        "fingerprint": {
            "imei": imei,
            "imsi": imsi,
            "iccid": iccid,
            "gaid": gaid,
            "phonenumber": phone,
            "mcc": carrier["mcc"],
            "mnc": carrier["mnc"],
            "opercode": carrier["opercode"],
            "opername": carrier["opername"],
            "country": "CN",
            "language": "zh",
            "timezone": "Asia/Shanghai",
            "lat": str(lat),
            "lon": str(lon),
            "lac": str(random.randint(1000, 65535)),
            "cid": str(random.randint(1000, 268435455)),
        },

        # 设备属性列表（对应 MoyuntengAPIClient.update_device_info cmd=21）
        "device_props": [
            {"id": 0, "name": "PropRw", "description": "ro.product.manufacturer", "value": model["manufacturer"]},
            {"id": 0, "name": "PropRw", "description": "ro.product.brand", "value": model["brand"]},
            {"id": 0, "name": "PropRw", "description": "ro.product.model", "value": model["model"]},
            {"id": 0, "name": "PropRw", "description": "ro.product.device", "value": model["model"].lower().replace("-", "")},
            {"id": 0, "name": "PropRw", "description": "ro.build.display.id", "value": model["build_id"]},
            {"id": 0, "name": "PropRw", "description": "ro.build.fingerprint", "value": build_fp},
            {"id": 0, "name": "PropRw", "description": "ro.serialno", "value": serial},
            {"id": 0, "name": "PropRw", "description": "ro.build.version.release", "value": model["android_version"]},
            {"id": 0, "name": "PropRw", "description": "ro.build.version.sdk", "value": model["sdk_version"]},
            {"id": 0, "name": "PropRw", "description": "persist.sys.timezone", "value": "Asia/Shanghai"},
            {"id": 0, "name": "PropRw", "description": "gsm.sim.operator.numeric", "value": carrier["opercode"]},
            {"id": 0, "name": "PropRw", "description": "gsm.sim.operator.alpha", "value": carrier["opername"]},
            {"id": 0, "name": "PropRw", "description": "gsm.operator.numeric", "value": carrier["opercode"]},
            {"id": 0, "name": "PropRw", "description": "gsm.operator.alpha", "value": carrier["opername"]},
            {"id": 0, "name": "PropRw", "description": "sim.imsi", "value": imsi},
            {"id": 0, "name": "PropRw", "description": "net.wifi.mac", "value": mac},
            {"id": 0, "name": "PropRw", "description": "wifi.ssid", "value": wifi_name},
            {"id": 0, "name": "PropRw", "description": "android.id", "value": android_id},
        ],

        # WiFi信息
        "wifi": {
            "mac": mac,
            "ssid": wifi_name,
        },

        # 网络信息
        "network": {
            "carrier": carrier,
            "city": city_info["city"],
            "lat": lat,
            "lon": lon,
        },

        # 人类可读摘要
        "summary": {
            "机型": f"{model['marketing_name']} ({model['model']})",
            "Android版本": model["android_version"],
            "序列号": serial,
            "IMEI": imei,
            "IMSI": imsi,
            "Android ID": android_id,
            "MAC地址": mac,
            "运营商": carrier["opername"],
            "城市": city_info["city"],
            "WiFi": wifi_name,
        }
    }

    return result


def apply_device_info_to_cloud(api_client, device_info: Dict[str, Any], verbose: bool = True) -> bool:
    """
    将生成的设备信息应用到魔云腾云机

    Args:
        api_client: MoyuntengAPIClient 实例
        device_info: generate_samsung_device_info() 返回的设备信息
        verbose: 是否输出详细日志

    Returns:
        是否成功
    """
    try:
        if verbose:
            print(f"\n📱 应用三星设备信息: {device_info['summary']['机型']}")
            print(f"   IMEI: {device_info['summary']['IMEI']}")
            print(f"   序列号: {device_info['summary']['序列号']}")
            print(f"   运营商: {device_info['summary']['运营商']}")
            print(f"   城市: {device_info['summary']['城市']}")

        # 步骤1: 更新指纹信息（IMEI, IMSI, 运营商等）
        if verbose:
            print("   [1/3] 更新指纹信息...")
        result = api_client.update_fingerprint(device_info["fingerprint"])
        if verbose:
            print(f"         结果: {result}")

        # 步骤2: 更新设备属性（型号, 序列号, 系统版本等）
        if verbose:
            print("   [2/3] 更新设备属性...")
        result = api_client.update_device_info(device_info["device_props"])
        if verbose:
            print(f"         结果: {result}")

        # 步骤3: 设置语言和国家
        if verbose:
            print("   [3/3] 设置语言和国家...")
        result = api_client.set_language_and_country("zh", "CN")
        if verbose:
            print(f"         结果: {result}")

        if verbose:
            print(f"   ✅ 设备信息应用完成!\n")

        return True

    except Exception as e:
        print(f"   ❌ 设备信息应用失败: {e}")
        return False


def print_device_info(device_info: Dict[str, Any]):
    """打印设备信息摘要"""
    print("\n" + "=" * 50)
    print("📱 三星设备信息")
    print("=" * 50)
    for key, value in device_info["summary"].items():
        print(f"  {key}: {value}")
    print("=" * 50 + "\n")


# ==================== 联系人和通话记录生成 ====================

# 中文姓氏
_SURNAMES = [
    '王', '李', '张', '刘', '陈', '杨', '黄', '赵', '周', '吴',
    '徐', '孙', '马', '朱', '胡', '郭', '何', '林', '罗', '高',
    '梁', '谢', '宋', '唐', '韩', '曹', '许', '邓', '萧', '冯',
    '曾', '程', '蔡', '彭', '潘', '袁', '于', '董', '余', '苏',
    '叶', '吕', '魏', '蒋', '田', '杜', '丁', '沈', '姜', '范',
]

# 中文名字
_GIVEN_NAMES = [
    '伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
    '勇', '艳', '杰', '涛', '明', '超', '秀英', '桂英', '建华', '志强',
    '秀兰', '文', '玲', '慧', '鑫', '浩', '宇', '欣', '雪', '飞',
    '婷', '博', '佳', '乐', '雨', '晨', '思', '琳', '欢', '阳',
    '宁', '华', '平', '刚', '辉', '鹏', '峰', '亮', '红', '春',
    '梅', '海', '建', '国', '云', '龙', '凤', '翔', '萍', '燕',
]

# 联系人关系标签（模拟真实通讯录）
_CONTACT_LABELS = [
    '', '', '', '', '',  # 大部分联系人没有标签，直接是名字
    '爸', '妈', '老婆', '老公', '哥', '姐', '弟', '妹',
    '同事-', '领导-', '客户-',
]


def _generate_chinese_name() -> str:
    """生成随机中文姓名"""
    surname = random.choice(_SURNAMES)
    # 70%双字名，30%单字名
    if random.random() < 0.7:
        given = random.choice(_GIVEN_NAMES)
        if len(given) == 1:
            given += random.choice(_GIVEN_NAMES)
    else:
        given = random.choice(_GIVEN_NAMES)[:1]
    return surname + given


def _generate_contact_name() -> str:
    """生成通讯录中的联系人名称（更真实）"""
    label = random.choice(_CONTACT_LABELS)
    if label == '':
        return _generate_chinese_name()
    elif label.endswith('-'):
        # "同事-张伟" 这种格式
        return label + _generate_chinese_name()
    else:
        # "爸" "妈" 这种直接用标签
        return label


def generate_random_contacts(num_contacts: int = None) -> List[Dict[str, str]]:
    """
    生成随机联系人列表

    Args:
        num_contacts: 联系人数量，不指定则随机20-50个

    Returns:
        联系人列表，格式: [{"user": "张三", "tel": "+8613800138000"}, ...]
        兼容 MoyuntengAPIClient.add_contacts() 接口
    """
    if num_contacts is None:
        num_contacts = random.randint(20, 50)

    contacts = []
    used_phones = set()

    for _ in range(num_contacts):
        name = _generate_contact_name()
        # 确保手机号不重复
        while True:
            phone = _generate_phone_number()
            if phone not in used_phones:
                used_phones.add(phone)
                break
        contacts.append({"user": name, "tel": f"+86{phone}"})

    return contacts


def generate_random_call_logs(contacts: List[Dict[str, str]], num_calls: int = None) -> List[Dict[str, Any]]:
    """
    生成随机通话记录

    Args:
        contacts: 联系人列表（从 generate_random_contacts 获取）
        num_calls: 通话记录数量，不指定则随机30-100条

    Returns:
        通话记录列表，每条包含:
        - number: 电话号码
        - type: 1=来电, 2=去电, 3=未接
        - date: 毫秒时间戳
        - duration: 通话时长(秒)
    """
    if num_calls is None:
        num_calls = random.randint(30, 100)

    call_logs = []
    now = datetime.now()

    for _ in range(num_calls):
        # 70%概率从已有联系人中选，30%随机号码
        if contacts and random.random() > 0.3:
            phone = random.choice(contacts)["tel"].replace("+86", "")
        else:
            phone = _generate_phone_number()

        # 通话类型: 来电和去电概率更高
        call_type = random.choices([1, 2, 3], weights=[40, 40, 20], k=1)[0]

        # 未接电话时长为0
        if call_type == 3:
            duration = 0
        else:
            # 通话时长分布更真实: 大部分短通话，少部分长通话
            r = random.random()
            if r < 0.3:
                duration = random.randint(5, 30)       # 30%: 5-30秒短通话
            elif r < 0.7:
                duration = random.randint(30, 180)     # 40%: 30秒-3分钟
            elif r < 0.9:
                duration = random.randint(180, 600)    # 20%: 3-10分钟
            else:
                duration = random.randint(600, 1800)   # 10%: 10-30分钟长通话

        # 随机时间（最近30天内，分布更集中在近期）
        days_ago = int(random.expovariate(0.15))  # 指数分布，近期更多
        days_ago = min(days_ago, 30)
        hours_ago = random.randint(7, 22)  # 大部分通话在7点-22点
        minutes_ago = random.randint(0, 59)
        call_time = now - timedelta(days=days_ago, hours=random.randint(0, 23) - hours_ago, minutes=minutes_ago)
        timestamp = int(call_time.timestamp() * 1000)

        call_logs.append({
            "number": phone,
            "type": call_type,
            "date": timestamp,
            "duration": duration,
        })

    # 按时间排序（最新的在前）
    call_logs.sort(key=lambda x: x["date"], reverse=True)
    return call_logs


def apply_contacts_and_calls(api_client, contacts: List[Dict[str, str]],
                              call_logs: List[Dict[str, Any]], verbose: bool = True) -> bool:
    """
    将联系人和通话记录应用到魔云腾云机

    通过 MoyuntengAPIClient 的 HTTP API 完成，不需要本地 ADB

    Args:
        api_client: MoyuntengAPIClient 实例
        contacts: generate_random_contacts() 返回的联系人列表
        call_logs: generate_random_call_logs() 返回的通话记录列表
        verbose: 是否输出详细日志

    Returns:
        是否成功
    """
    try:
        # 步骤1: 添加联系人（使用 add_contacts API, cmd=23）
        if verbose:
            print(f"\n📇 添加 {len(contacts)} 个随机联系人...")
        result = api_client.add_contacts(contacts)
        if verbose:
            print(f"   结果: {result}")

        # 步骤2: 添加通话记录（使用 execute_adb_command, cmd=6）
        if verbose:
            print(f"📞 添加 {len(call_logs)} 条随机通话记录...")

        success = 0
        fail = 0
        for i, call in enumerate(call_logs):
            cmd = (f"content insert --uri content://call_log/calls "
                   f"--bind number:s:{call['number']} "
                   f"--bind type:i:{call['type']} "
                   f"--bind date:l:{call['date']} "
                   f"--bind duration:i:{call['duration']}")
            try:
                r = api_client.execute_adb_command(cmd)
                if r.get('code') == 200:
                    success += 1
                else:
                    fail += 1
            except Exception:
                fail += 1

            # 每20条打印一次进度
            if verbose and (i + 1) % 20 == 0:
                print(f"   进度: {i + 1}/{len(call_logs)}")

        if verbose:
            print(f"   通话记录完成: 成功 {success}, 失败 {fail}")
            print(f"   ✅ 联系人和通话记录添加完成!\n")

        return fail == 0

    except Exception as e:
        print(f"   ❌ 联系人/通话记录添加失败: {e}")
        return False


def clear_app_data(api_client, package: str = "com.xingin.xhs", verbose: bool = True) -> bool:
    """
    清除App所有数据（相当于重新安装，清除登录状态等）

    Args:
        api_client: MoyuntengAPIClient 实例
        package: 应用包名
        verbose: 是否输出详细日志

    Returns:
        是否成功
    """
    try:
        if verbose:
            print(f"\n🗑️  清除 {package} 数据（清除登录状态）...")
        result = api_client.execute_adb_command(f"pm clear {package}")
        success = result.get('code') == 200 and 'Success' in str(result.get('ret', ''))
        if verbose:
            print(f"   结果: {'✅ 清除成功' if success else '❌ 清除失败'} {result}")
        return success
    except Exception as e:
        print(f"   ❌ 清除App数据失败: {e}")
        return False


def apply_all_to_cloud(api_client, device_info: Dict[str, Any],
                       contacts: List[Dict[str, str]] = None,
                       call_logs: List[Dict[str, Any]] = None,
                       verbose: bool = True) -> bool:
    """
    一键应用所有信息到云机：清除小红书数据 + 设备信息 + 联系人 + 通话记录

    Args:
        api_client: MoyuntengAPIClient 实例
        device_info: generate_samsung_device_info() 返回的设备信息
        contacts: 联系人列表，None则自动生成
        call_logs: 通话记录列表，None则自动生成
        verbose: 是否输出详细日志

    Returns:
        是否成功
    """
    # 0. 清除小红书数据（清除源容器遗留的登录状态）
    clear_app_data(api_client, "com.xingin.xhs", verbose)

    # 1. 应用设备信息
    ok1 = apply_device_info_to_cloud(api_client, device_info, verbose)

    # 2. 生成并应用联系人和通话记录
    if contacts is None:
        contacts = generate_random_contacts()
    if call_logs is None:
        call_logs = generate_random_call_logs(contacts)

    ok2 = apply_contacts_and_calls(api_client, contacts, call_logs, verbose)

    return ok1 and ok2


# 便捷函数
def generate_and_print() -> Dict[str, Any]:
    """生成并打印设备信息"""
    info = generate_samsung_device_info()
    print_device_info(info)
    return info


if __name__ == "__main__":
    print("=== 三星设备信息随机生成器测试 ===\n")

    # 生成3套不同的设备信息
    for i in range(3):
        print(f"\n--- 第 {i+1} 套设备信息 ---")
        info = generate_and_print()

        # 生成联系人和通话记录
        contacts = generate_random_contacts()
        calls = generate_random_call_logs(contacts)
        print(f"  联系人: {len(contacts)} 个")
        print(f"  通话记录: {len(calls)} 条")
        print(f"  联系人示例: {contacts[:3]}")
