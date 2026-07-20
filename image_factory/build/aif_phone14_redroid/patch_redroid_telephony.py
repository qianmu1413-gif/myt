#!/usr/bin/env python3
"""Apply the bounded ReDroid Radio/transport source changes, fail closed."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path


NORIL_ON = "ro.radio.noril=yes\n"
NORIL_OFF = "ro.radio.noril=no\n"
ETHERNET_FEATURE = (
    "    frameworks/native/data/etc/android.hardware.ethernet.xml:"
    "$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.ethernet.xml \\\n"
)
FILEGROUP_MARKER = "// AIF_MODEM_SIMULATOR_DEVICE_SOURCES_V1"
FILEGROUP = """

// AIF_MODEM_SIMULATOR_DEVICE_SOURCES_V1
filegroup {
    name: "aif_modem_simulator_upstream_sources",
    srcs: [
        "channel_monitor.cpp",
        "thread_looper.cpp",
        "command_parser.cpp",
        "modem_simulator.cpp",
        "modem_service.cpp",
        "sim_service.cpp",
        "network_service.cpp",
        "misc_service.cpp",
        "call_service.cpp",
        "data_service.cpp",
        "sms_service.cpp",
        "sup_service.cpp",
        "stk_service.cpp",
        "pdu_parser.cpp",
        "nvram_config.cpp",
    ],
}
"""
REF_RADIO_MODEM_MARKER = "// AIF_MODEM_IDENTITY_READER_V1"
REF_RADIO_MODEM_INCLUDE_ANCHOR = """#include "RefRadioModem.h"
#include "ril_service.h"
"""
REF_RADIO_MODEM_INCLUDE_REPLACEMENT = """#include "RefRadioModem.h"
#include "ril_service.h"

#include <aif_modem_identity_reader.h>
"""
REF_RADIO_MODEM_FUNCTION_ANCHOR = """    ScopedAStatus RefRadioModem::getImei(int32_t serial) {
        ::aidl::android::hardware::radio::modem::ImeiInfo imeiInfo = {};
        imeiInfo.type = (::aidl::android::hardware::radio::modem::ImeiInfo::ImeiType) 1;
        imeiInfo.imei = convertCharPtrToHidlString("867400022047199");
        imeiInfo.svn = convertCharPtrToHidlString("01");
        respond()->getImeiResponse(responseInfo(serial), imeiInfo);
        return ok();
    }
"""
REF_RADIO_MODEM_FUNCTION_REPLACEMENT = """    // AIF_MODEM_IDENTITY_READER_V1
    ScopedAStatus RefRadioModem::getImei(int32_t serial) {
        ::aidl::android::hardware::radio::modem::ImeiInfo imeiInfo = {};
        std::string imei;
        if (!aif::modem::ReadImeiForModem(0, &imei)) {
            respond()->getImeiResponse(
                    responseInfo(
                            serial,
                            ::aidl::android::hardware::radio::RadioError::INTERNAL_ERR),
                    imeiInfo);
            return ok();
        }
        imeiInfo.type = (::aidl::android::hardware::radio::modem::ImeiInfo::ImeiType) 1;
        imeiInfo.imei = imei;
        imeiInfo.svn = "01";
        respond()->getImeiResponse(responseInfo(serial), imeiInfo);
        return ok();
    }
"""
REFERENCE_LIBRIL_BP_MARKER = "// AIF_MODEM_IDENTITY_READER_DEP_V1"
REFERENCE_LIBRIL_SHARED_ANCHOR = """        "liblog",
        "librilutils",
"""
REFERENCE_LIBRIL_SHARED_REPLACEMENT = """        "libjsoncpp",
        "liblog",
        "librilutils",
"""
REFERENCE_LIBRIL_STATIC_ANCHOR = """    static_libs: [
        "libprotobuf-c-nano-enable_malloc",
    ],
"""
REFERENCE_LIBRIL_STATIC_REPLACEMENT = """    // AIF_MODEM_IDENTITY_READER_DEP_V1
    static_libs: [
        "libaif_modem_identity_reader",
        "libprotobuf-c-nano-enable_malloc",
    ],
"""
RIL_MARKER = "/* AIF_REDROID_SHARED_CARRIER_V1 */"
RIL_G11_MARKER = "/* AIF_G11_LTE_MVP_V1 */"
RIL_INTERFACE_ANCHOR = """#ifdef CUTTLEFISH_ENABLE
#define PPP_TTY_PATH_ETH0 \"buried_eth0\"
#else
#define PPP_TTY_PATH_ETH0 \"eth0\"
#endif
"""
RIL_INTERFACE_REPLACEMENT = """#ifdef CUTTLEFISH_ENABLE
/* AIF_REDROID_SHARED_CARRIER_V1 */
#define PPP_TTY_PATH_ETH0 \"rmnet_data0\"
#else
#define PPP_TTY_PATH_ETH0 \"eth0\"
#endif
"""
RIL_QMI_DHCP_ANCHOR = """        qmistatus = system(\"netcfg buried_eth0 dhcp\");

        RLOGD(\"netcfg buried_eth0 dhcp: status %d\\n\", qmistatus);
"""
RIL_QMI_DHCP_REPLACEMENT = """        /* rmnet_data0 is configured and validated by the image-native
         * carrier oneshot before Radio starts. Re-running DHCP here can
         * discard the container runtime's assigned address. */
        qmistatus = 0;

        RLOGD(\"AIF preconfigured rmnet_data0: status %d\\n\", qmistatus);
"""
RIL_DEACTIVATE_ANCHOR = """static void requestDeactivateDataCall(void *data, RIL_Token t)
{
    const char *p_cid = ((const char **)data)[0];
    int cid = p_cid ? atoi(p_cid) : -1;
    RIL_Errno rilErrno = RIL_E_GENERIC_FAILURE;
    if (cid < 1  || cid > MAX_PDP) {
        RIL_onRequestComplete(t, rilErrno, NULL, 0);
        return;
    }

    const char* radioInterfaceName = getRadioInterfaceName();
    rilErrno = setInterfaceState(radioInterfaceName, kInterfaceDown);
    RIL_onRequestComplete(t, rilErrno, NULL, 0);
    putPDP(cid);
    requestOrSendDataCallList(-1, NULL);
}
"""
RIL_DEACTIVATE_REPLACEMENT = """static void requestDeactivateDataCall(void *data, RIL_Token t)
{
    const char *p_cid = ((const char **)data)[0];
    int cid = p_cid ? atoi(p_cid) : -1;
    RIL_Errno rilErrno = RIL_E_GENERIC_FAILURE;
    if (cid < 1  || cid > MAX_PDP) {
        RIL_onRequestComplete(t, rilErrno, NULL, 0);
        return;
    }

#ifdef CUTTLEFISH_ENABLE
    char *command = NULL;
    ATResponse *response = NULL;
    if (asprintf(&command, \"AT+CGACT=0,%d\", cid) >= 0) {
        int err = at_send_command(command, &response);
        if (err >= 0 && response != NULL && response->success != 0) {
            rilErrno = RIL_E_SUCCESS;
        }
    }
    free(command);
    at_response_free(response);
#else
    const char* radioInterfaceName = getRadioInterfaceName();
    rilErrno = setInterfaceState(radioInterfaceName, kInterfaceDown);
#endif
    RIL_onRequestComplete(t, rilErrno, NULL, 0);
    if (rilErrno == RIL_E_SUCCESS) {
        putPDP(cid);
        requestOrSendDataCallList(-1, NULL);
    }
}
"""
RIL_LTE_CONSTANTS_ANCHOR = """static int s_cell_info_rate_ms = INT_MAX;
static int s_mcc = 0;
static int s_mnc = 0;
static int s_mncLength = 2;
static int s_lac = 0;
static int s_cid = 0;
"""
RIL_LTE_CONSTANTS_REPLACEMENT = """static int s_cell_info_rate_ms = INT_MAX;
static int s_mcc = 0;
static int s_mnc = 0;
static int s_mncLength = 2;
static int s_lac = 0;
static int s_cid = 0;

/* AIF_G11_LTE_MVP_V1 */
#define AIF_MCC 460
#define AIF_MNC 0
#define AIF_MNC_DIGITS 2
#define AIF_LTE_PCI 101
#define AIF_LTE_TAC 8514
#define AIF_LTE_CI 47108
#define AIF_LTE_EARFCN 1650
#define AIF_LTE_BAND 3
#define AIF_LTE_BANDWIDTH_KHZ 20000
#define AIF_FREQUENCY_RANGE_MID 2

static int aifEncodeMnc(int mnc, int digits) {
    if (mnc < 0 || mnc > 999 || (digits != 2 && digits != 3)) {
        return INT_MAX;
    }
    return (digits << ((sizeof(int) * 8) - 4)) | mnc;
}
"""
RIL_REGISTRATION_ANCHOR = """        if (count > 3) {
            asprintf(&responseStr[3], \"%d\", mapNetworkRegistrationResponse(registration[3]));
        }
"""
RIL_REGISTRATION_REPLACEMENT = """        if (count > 3) {
            const int radioTechnology = mapNetworkRegistrationResponse(registration[3]);
            asprintf(&responseStr[3], \"%d\", radioTechnology);
            if (radioTechnology == RADIO_TECH_LTE) {
                if (s_lac != AIF_LTE_TAC || s_cid != AIF_LTE_CI) goto error;
                asprintf(&responseStr[6], \"%d\", AIF_LTE_TAC);
                asprintf(&responseStr[7], \"%d\", AIF_LTE_PCI);
                asprintf(&responseStr[8], \"%d\", AIF_LTE_CI);
            }
        }
"""
RIL_MNC_RESPONSE_ANCHOR = """        asprintf(&responseStr[11], \"%d\", s_mcc);
        asprintf(&responseStr[12], \"%d\", s_mnc);
        if (s_mncLength == 2) {
          asprintf(&responseStr[13], \"%03d%02d\", s_mcc, s_mnc);
        } else {
          asprintf(&responseStr[13], \"%03d%03d\", s_mcc, s_mnc);
        }
    } else {  // Voice
        asprintf(&responseStr[15], \"%d\", s_mcc);
        asprintf(&responseStr[16], \"%d\", s_mnc);
        if (s_mncLength == 2) {
          asprintf(&responseStr[17], \"%03d%02d\", s_mcc, s_mnc);
        } else {
          asprintf(&responseStr[17], \"%03d%03d\", s_mcc, s_mnc);
        }
"""
RIL_MNC_RESPONSE_REPLACEMENT = """        asprintf(&responseStr[11], \"%d\", AIF_MCC);
        asprintf(&responseStr[12], \"%d\", aifEncodeMnc(AIF_MNC, AIF_MNC_DIGITS));
        asprintf(&responseStr[13], \"%03d%02d\", AIF_MCC, AIF_MNC);
    } else {  // Voice
        asprintf(&responseStr[15], \"%d\", AIF_MCC);
        asprintf(&responseStr[16], \"%d\", aifEncodeMnc(AIF_MNC, AIF_MNC_DIGITS));
        asprintf(&responseStr[17], \"%03d%02d\", AIF_MCC, AIF_MNC);
"""
RIL_CELL_INFO_ANCHOR = """static void requestGetCellInfoList(void *data __unused, size_t datalen __unused, RIL_Token t)
{
    uint64_t curTime = ril_nano_time();
    RIL_CellInfo_v12 ci[1] =
    {
        { // ci[0]
            1, // cellInfoType
            1, // registered
            RIL_TIMESTAMP_TYPE_MODEM,
            curTime - 1000, // Fake some time in the past
            { // union CellInfo
                {  // RIL_CellInfoGsm gsm
                    {  // gsm.cellIdneityGsm
                        s_mcc, // mcc
                        s_mnc, // mnc
                        s_lac, // lac
                        s_cid, // cid
                        0, //arfcn unknown
                        0x1, // Base Station Identity Code set to arbitrarily 1
                    },
                    {  // gsm.signalStrengthGsm
                        10, // signalStrength
                        0  // bitErrorRate
                        , INT_MAX // timingAdvance invalid value
                    }
                }
            }
        }
    };

    RIL_onRequestComplete(t, RIL_E_SUCCESS, ci, sizeof(ci));
}

static void requestGetCellInfoList_1_6(void* data __unused, size_t datalen __unused, RIL_Token t) {
    RIL_CellInfo_v16 ci[1] = {{    // ci[0]
                               3,  // cellInfoType
                               1,  // registered
                               CELL_CONNECTION_PRIMARY_SERVING,
                               {        // union CellInfo
                                .lte = {// RIL_CellInfoLte_v12 lte
                                        {
                                                // RIL_CellIdentityLte_v12
                                                // lte.cellIdentityLte
                                                s_mcc,  // mcc
                                                s_mnc,  // mnc
                                                s_cid,  // ci
                                                0,      // pci
                                                s_lac,  // tac
                                                7,      // earfcn
                                        },
                                        {
                                                // RIL_LTE_SignalStrength_v8
                                                // lte.signalStrengthLte
                                                10,      // signalStrength
                                                44,      // rsrp
                                                3,       // rsrq
                                                30,      // rssnr
                                                0,       // cqi
                                                INT_MAX  // timingAdvance invalid value
                                        }}}}};

    RIL_onRequestComplete(t, RIL_E_SUCCESS, ci, sizeof(ci));
}
"""
RIL_CELL_INFO_REPLACEMENT = """static void requestGetCellInfoList(void *data __unused, size_t datalen __unused, RIL_Token t)
{
    uint64_t curTime = ril_nano_time();
    RIL_CellInfo_v12 ci[1] =
    {
        { // ci[0]
            3, // cellInfoType: LTE
            1, // registered
            RIL_TIMESTAMP_TYPE_MODEM,
            curTime - 1000,
            { // union CellInfo
                .lte = {
                    {
                        AIF_MCC,
                        aifEncodeMnc(AIF_MNC, AIF_MNC_DIGITS),
                        AIF_LTE_CI,
                        AIF_LTE_PCI,
                        AIF_LTE_TAC,
                        AIF_LTE_EARFCN,
                    },
                    {
                        10,
                        44,
                        3,
                        30,
                        0,
                        INT_MAX,
                    }
                }
            }
        }
    };

    RIL_onRequestComplete(t, RIL_E_SUCCESS, ci, sizeof(ci));
}

static void requestGetCellInfoList_1_6(void* data __unused, size_t datalen __unused, RIL_Token t) {
    RIL_CellInfo_v16 ci[1] = {{
                               3,
                               1,
                               CELL_CONNECTION_PRIMARY_SERVING,
                               {
                                .lte = {
                                        {
                                                AIF_MCC,
                                                aifEncodeMnc(AIF_MNC, AIF_MNC_DIGITS),
                                                AIF_LTE_CI,
                                                AIF_LTE_PCI,
                                                AIF_LTE_TAC,
                                                AIF_LTE_EARFCN,
                                        },
                                        {
                                                10,
                                                44,
                                                3,
                                                30,
                                                0,
                                                INT_MAX
                                        }}}}};

    RIL_onRequestComplete(t, RIL_E_SUCCESS, ci, sizeof(ci));
}
"""
RIL_LTE_SWITCH_ANCHOR = """        case MDM_LTE:
            ret = RADIO_TECH_LTE;
        case MDM_NR:
"""
RIL_LTE_SWITCH_REPLACEMENT = """        case MDM_LTE:
            ret = RADIO_TECH_LTE;
            break;
        case MDM_NR:
"""
DATA_SERVICE_MARKER = "// AIF_REDROID_PDP_DEACTIVATE_V1"
DATA_SERVICE_ANCHOR = """void DataService::HandleActivateDataCall(const Client& client,
                                         const std::string& /*command*/) {
  client.SendCommandResponse(\"OK\");
}
"""
DATA_SERVICE_REPLACEMENT = """void DataService::HandleActivateDataCall(const Client& client,
                                         const std::string& command) {
  // AIF_REDROID_PDP_DEACTIVATE_V1
  CommandParser cmd(command);
  cmd.SkipPrefix();
  const int state = cmd.GetNextInt();
  const int cid = cmd.GetNextInt();
  if (state == 1 && cid == 0) {
    client.SendCommandResponse(\"OK\");
    return;
  }
  if ((state != 0 && state != 1) || cid < 1) {
    client.SendCommandResponse(kCmeErrorInvalidIndex);
    return;
  }
  for (auto& context : pdp_context_) {
    if (context.cid != cid) {
      continue;
    }
    context.state = state == 1 ? PDPContext::ACTIVE : PDPContext::NO_ACTIVE;
    client.SendCommandResponse(\"OK\");
    return;
  }
  client.SendCommandResponse(kCmeErrorInvalidIndex);
}
"""
NETWORK_PHYSICAL_MARKER = "// AIF_G11_LTE_PHYSICAL_CHANNEL_V1"
NETWORK_PHYSICAL_ANCHOR = """  int cellBandwidthDownlink = 5000;
  const int UNKNOWN = 0;
  const int MMWAVE = 4;
  int freq = UNKNOWN;
  if (current_network_mode_ == M_MODEM_TECH_NR) {
    freq = MMWAVE;
    cellBandwidthDownlink = 50000;
  }
"""
NETWORK_PHYSICAL_REPLACEMENT = """  // AIF_G11_LTE_PHYSICAL_CHANNEL_V1
  int cellBandwidthDownlink = 5000;
  const int UNKNOWN = 0;
  const int MID = 2;
  const int MMWAVE = 4;
  int freq = UNKNOWN;
  if (current_network_mode_ == M_MODEM_TECH_LTE) {
    freq = MID;
    cellBandwidthDownlink = 20000;
  } else if (current_network_mode_ == M_MODEM_TECH_NR) {
    freq = MMWAVE;
    cellBandwidthDownlink = 50000;
  }
"""
NETWORK_OPERATOR_MARKER = "// AIF_G11_CMCC_OPERATOR_V1"
NETWORK_OPERATOR_ANCHOR = """void NetworkService::InitializeNetworkOperator() {
  operator_list_.push_back(
      {"311740", "Android Virtual Operator", "Android", NetworkOperator::OPER_STATE_AVAILABLE});
  operator_list_.push_back(
      {"310300", "Alternative Operator", "Alternative", NetworkOperator::OPER_STATE_AVAILABLE});
  operator_list_.push_back(
      {"310400", "Hermetic Network Operator", "Hermetic", NetworkOperator::OPER_STATE_FORBIDDEN});

  if (oper_selection_mode_ == OperatorSelectionMode::OPER_SELECTION_AUTOMATIC) {
"""
NETWORK_OPERATOR_REPLACEMENT = """void NetworkService::InitializeNetworkOperator() {
  // AIF_G11_CMCC_OPERATOR_V1
  operator_list_.push_back(
      {"46000", "China Mobile", "CMCC",
       NetworkOperator::OPER_STATE_AVAILABLE});

  if (oper_selection_mode_ == OperatorSelectionMode::OPER_SELECTION_AUTOMATIC) {
"""
MISC_TIMEZONE_MARKER = "// AIF_G11_CHINA_TIMEZONE_V1"
MISC_TIMEZONE_ANCHOR = """void MiscService::ParseTimeZone() {
#if defined(__linux__)
  constexpr char TIMEZONE_FILENAME[] = "/etc/timezone";
  std::ifstream ifs = modem::DeviceConfig::open_ifstream_crossplat(TIMEZONE_FILENAME);
  if (ifs.is_open()) {
    std::string line;
    if (std::getline(ifs, line)) {
      FixTimeZone(line);
      timezone_ = line;
    }
  }
#endif
}
"""
MISC_TIMEZONE_REPLACEMENT = """void MiscService::ParseTimeZone() {
  // AIF_G11_CHINA_TIMEZONE_V1
  timezone_ = "Asia!Shanghai";
}
"""
MISC_NITZ_MARKER = "// AIF_G11_CST_NITZ_V1"
MISC_NITZ_ANCHOR = """void MiscService::TimeUpdate() {
  auto now = std::time(0);

  auto local_time = *std::localtime(&now);
  auto gm_time = *std::gmtime(&now);

  // Timezone offset is in number of quarter-hours
  auto tzdiff = TimeZoneOffset(&now) / (15 * 60);

  std::stringstream ss;
  ss << "%CTZV: " << std::setfill('0') << std::setw(2)
     << gm_time.tm_year % 100 << "/" << std::setfill('0') << std::setw(2)
     << gm_time.tm_mon + 1 << "/" << std::setfill('0') << std::setw(2)
     << gm_time.tm_mday << ":" << std::setfill('0') << std::setw(2)
     << gm_time.tm_hour << ":" << std::setfill('0') << std::setw(2)
     << gm_time.tm_min << ":" << std::setfill('0') << std::setw(2)
     << gm_time.tm_sec << (tzdiff >= 0 ? '+' : '-')
     << (tzdiff >= 0 ? tzdiff : -tzdiff) << ":" << local_time.tm_isdst;
  if (!timezone_.empty()) {
    ss << ":" << timezone_;
  }

  SendUnsolicitedCommand(ss.str());
}
"""
MISC_NITZ_REPLACEMENT = """void MiscService::TimeUpdate() {
  // AIF_G11_CST_NITZ_V1
  constexpr time_t kChinaStandardTimeOffsetSeconds = 8 * 60 * 60;
  constexpr int kChinaStandardTimeOffsetQuarterHours = 32;
  auto now = std::time(0);
  auto china_time_epoch = now + kChinaStandardTimeOffsetSeconds;
  auto china_time = *std::gmtime(&china_time_epoch);

  std::stringstream ss;
  ss << "%CTZV: " << std::setfill('0') << std::setw(2)
     << china_time.tm_year % 100 << "/" << std::setfill('0') << std::setw(2)
     << china_time.tm_mon + 1 << "/" << std::setfill('0') << std::setw(2)
     << china_time.tm_mday << ":" << std::setfill('0') << std::setw(2)
     << china_time.tm_hour << ":" << std::setfill('0') << std::setw(2)
     << china_time.tm_min << ":" << std::setfill('0') << std::setw(2)
     << china_time.tm_sec << "+" << kChinaStandardTimeOffsetQuarterHours
     << ":0";
  if (!timezone_.empty()) {
    ss << ":" << timezone_;
  }

  SendUnsolicitedCommand(ss.str());
}
"""


def sha256(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def atomic_write(path: Path, data: str) -> None:
    mode = path.stat().st_mode
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def patch_prop(source: str) -> tuple[str, str]:
    if source.count(NORIL_ON) == 1 and NORIL_OFF not in source:
        return source.replace(NORIL_ON, NORIL_OFF, 1), "patched"
    if source.count(NORIL_OFF) == 1 and NORIL_ON not in source:
        return source, "already_patched"
    raise ValueError("ReDroid no-RIL anchor is missing or ambiguous")


def patch_product(source: str) -> tuple[str, str]:
    if source.count(ETHERNET_FEATURE) == 1:
        return source.replace(ETHERNET_FEATURE, "", 1), "patched"
    if "android.hardware.ethernet.xml" not in source:
        return source, "already_patched"
    raise ValueError("ReDroid Ethernet feature anchor is missing or ambiguous")


def patch_android_bp(source: str) -> tuple[str, str]:
    if FILEGROUP_MARKER in source:
        if source.count(FILEGROUP_MARKER) != 1 or source.count(FILEGROUP.strip()) != 1:
            raise ValueError("AIF modem filegroup marker is incomplete or ambiguous")
        return source, "already_patched"
    if 'name: "modem_simulator_base"' not in source:
        raise ValueError("pinned Cuttlefish modem Android.bp anchor is missing")
    return source.rstrip() + FILEGROUP, "patched"


def patch_ref_radio_modem(source: str) -> tuple[str, str]:
    if REF_RADIO_MODEM_MARKER in source:
        complete = (
            source.count(REF_RADIO_MODEM_MARKER) == 1
            and source.count(REF_RADIO_MODEM_INCLUDE_REPLACEMENT) == 1
            and source.count(REF_RADIO_MODEM_FUNCTION_REPLACEMENT) == 1
            and REF_RADIO_MODEM_FUNCTION_ANCHOR not in source
            and "867400022047199" not in source
        )
        if not complete:
            raise ValueError(
                "AIF RefRadioModem identity marker exists without the complete patch"
            )
        return source, "already_patched"
    if source.count(REF_RADIO_MODEM_INCLUDE_ANCHOR) != 1:
        raise ValueError("pinned RefRadioModem include anchor is missing or ambiguous")
    if source.count(REF_RADIO_MODEM_FUNCTION_ANCHOR) != 1:
        raise ValueError("pinned RefRadioModem getImei anchor is missing or ambiguous")
    updated = source.replace(
        REF_RADIO_MODEM_INCLUDE_ANCHOR,
        REF_RADIO_MODEM_INCLUDE_REPLACEMENT,
        1,
    ).replace(
        REF_RADIO_MODEM_FUNCTION_ANCHOR,
        REF_RADIO_MODEM_FUNCTION_REPLACEMENT,
        1,
    )
    if (
        updated.count(REF_RADIO_MODEM_MARKER) != 1
        or updated.count(REF_RADIO_MODEM_INCLUDE_REPLACEMENT) != 1
        or updated.count(REF_RADIO_MODEM_FUNCTION_REPLACEMENT) != 1
        or "867400022047199" in updated
    ):
        raise ValueError("AIF RefRadioModem identity patch did not converge exactly")
    return updated, "patched"


def patch_reference_libril_bp(source: str) -> tuple[str, str]:
    if REFERENCE_LIBRIL_BP_MARKER in source:
        complete = (
            source.count(REFERENCE_LIBRIL_BP_MARKER) == 1
            and source.count(REFERENCE_LIBRIL_SHARED_REPLACEMENT) == 1
            and source.count(REFERENCE_LIBRIL_STATIC_REPLACEMENT) == 1
            and REFERENCE_LIBRIL_STATIC_ANCHOR not in source
        )
        if not complete:
            raise ValueError(
                "AIF reference-libril dependency marker exists without the complete patch"
            )
        return source, "already_patched"
    if source.count(REFERENCE_LIBRIL_SHARED_ANCHOR) != 1:
        raise ValueError(
            "pinned reference-libril shared dependency anchor is missing or ambiguous"
        )
    if source.count(REFERENCE_LIBRIL_STATIC_ANCHOR) != 1:
        raise ValueError(
            "pinned reference-libril static dependency anchor is missing or ambiguous"
        )
    updated = source.replace(
        REFERENCE_LIBRIL_SHARED_ANCHOR,
        REFERENCE_LIBRIL_SHARED_REPLACEMENT,
        1,
    ).replace(
        REFERENCE_LIBRIL_STATIC_ANCHOR,
        REFERENCE_LIBRIL_STATIC_REPLACEMENT,
        1,
    )
    if (
        updated.count(REFERENCE_LIBRIL_BP_MARKER) != 1
        or updated.count(REFERENCE_LIBRIL_SHARED_REPLACEMENT) != 1
        or updated.count(REFERENCE_LIBRIL_STATIC_REPLACEMENT) != 1
    ):
        raise ValueError("AIF reference-libril dependency patch did not converge exactly")
    return updated, "patched"


def patch_reference_ril(source: str) -> tuple[str, str]:
    g11_transformations = (
        (RIL_QMI_DHCP_ANCHOR, RIL_QMI_DHCP_REPLACEMENT, "QMI carrier interface"),
        (RIL_LTE_CONSTANTS_ANCHOR, RIL_LTE_CONSTANTS_REPLACEMENT, "LTE constants"),
        (RIL_REGISTRATION_ANCHOR, RIL_REGISTRATION_REPLACEMENT, "LTE registration"),
        (RIL_MNC_RESPONSE_ANCHOR, RIL_MNC_RESPONSE_REPLACEMENT, "MNC encoding"),
        (RIL_CELL_INFO_ANCHOR, RIL_CELL_INFO_REPLACEMENT, "LTE cell info"),
        (RIL_LTE_SWITCH_ANCHOR, RIL_LTE_SWITCH_REPLACEMENT, "LTE technology switch"),
    )
    all_transformations = (
        (RIL_INTERFACE_ANCHOR, RIL_INTERFACE_REPLACEMENT, "shared carrier interface"),
        (RIL_DEACTIVATE_ANCHOR, RIL_DEACTIVATE_REPLACEMENT, "PDP teardown"),
        *g11_transformations,
    )

    if RIL_G11_MARKER in source:
        complete = (
            source.count(RIL_G11_MARKER) == 1
            and source.count(RIL_MARKER) == 1
            and all(source.count(replacement) == 1 for _, replacement, _ in all_transformations)
            and all(
                anchor in replacement or anchor not in source
                for anchor, replacement, _ in all_transformations
            )
            and "buried_eth0" not in source
        )
        if not complete:
            raise ValueError("AIF G11 reference-RIL marker exists without the complete patch")
        return source, "already_patched"

    if RIL_MARKER in source:
        carrier_complete = (
            source.count(RIL_MARKER) == 1
            and source.count(RIL_INTERFACE_REPLACEMENT) == 1
            and source.count(RIL_DEACTIVATE_REPLACEMENT) == 1
            and RIL_INTERFACE_ANCHOR not in source
            and RIL_DEACTIVATE_ANCHOR not in source
        )
        if not carrier_complete:
            raise ValueError("legacy shared-carrier marker is incomplete or ambiguous")
        transformations = g11_transformations
    else:
        transformations = all_transformations

    updated = source
    for anchor, replacement, description in transformations:
        if updated.count(anchor) != 1 or replacement in updated:
            raise ValueError(f"pinned reference-RIL {description} anchor is missing or ambiguous")
        updated = updated.replace(anchor, replacement, 1)

    if (
        updated.count(RIL_G11_MARKER) != 1
        or updated.count(RIL_MARKER) != 1
        or any(updated.count(replacement) != 1 for _, replacement, _ in all_transformations)
        or any(
            anchor not in replacement and anchor in updated
            for anchor, replacement, _ in all_transformations
        )
        or "buried_eth0" in updated
    ):
        raise ValueError("AIF G11 reference-RIL patch did not converge exactly")
    return updated, "patched"


def patch_modem_data_service(source: str) -> tuple[str, str]:
    if DATA_SERVICE_MARKER in source:
        if (
            source.count(DATA_SERVICE_MARKER) != 1
            or source.count(DATA_SERVICE_REPLACEMENT) != 1
            or DATA_SERVICE_ANCHOR in source
        ):
            raise ValueError("AIF PDP state marker exists without the complete patch")
        return source, "already_patched"
    if source.count(DATA_SERVICE_ANCHOR) != 1:
        raise ValueError("pinned modem PDP state anchor is missing or ambiguous")
    return source.replace(DATA_SERVICE_ANCHOR, DATA_SERVICE_REPLACEMENT, 1), "patched"


def patch_network_physical_channel(source: str) -> tuple[str, str]:
    if NETWORK_PHYSICAL_MARKER in source:
        if (
            source.count(NETWORK_PHYSICAL_MARKER) != 1
            or source.count(NETWORK_PHYSICAL_REPLACEMENT) != 1
            or NETWORK_PHYSICAL_ANCHOR in source
        ):
            raise ValueError("AIF LTE physical-channel marker exists without the complete patch")
        return source, "already_patched"
    if source.count(NETWORK_PHYSICAL_ANCHOR) != 1:
        raise ValueError("pinned LTE physical-channel anchor is missing or ambiguous")
    return source.replace(NETWORK_PHYSICAL_ANCHOR, NETWORK_PHYSICAL_REPLACEMENT, 1), "patched"


def patch_network_operator(source: str) -> tuple[str, str]:
    if NETWORK_OPERATOR_MARKER in source:
        if (
            source.count(NETWORK_OPERATOR_MARKER) != 1
            or source.count(NETWORK_OPERATOR_REPLACEMENT) != 1
            or NETWORK_OPERATOR_ANCHOR in source
            or "311740" in source
        ):
            raise ValueError("AIF CMCC operator marker exists without the complete patch")
        return source, "already_patched"
    if source.count(NETWORK_OPERATOR_ANCHOR) != 1:
        raise ValueError("pinned CMCC operator anchor is missing or ambiguous")
    updated = source.replace(
        NETWORK_OPERATOR_ANCHOR, NETWORK_OPERATOR_REPLACEMENT, 1
    )
    if "311740" in updated:
        raise ValueError("legacy Android Virtual Operator remains after CMCC patch")
    return updated, "patched"


def patch_network_service(source: str) -> tuple[str, str]:
    updated, operator_action = patch_network_operator(source)
    updated, physical_action = patch_network_physical_channel(updated)
    return (
        updated,
        "patched"
        if "patched" in (operator_action, physical_action)
        else "already_patched",
    )


def patch_modem_timezone(source: str) -> tuple[str, str]:
    transformations = (
        (
            MISC_TIMEZONE_MARKER,
            MISC_TIMEZONE_ANCHOR,
            MISC_TIMEZONE_REPLACEMENT,
            "China timezone",
        ),
        (MISC_NITZ_MARKER, MISC_NITZ_ANCHOR, MISC_NITZ_REPLACEMENT, "CST NITZ"),
    )
    updated = source
    changed = False
    for marker, anchor, replacement, description in transformations:
        if marker in updated:
            if (
                updated.count(marker) != 1
                or updated.count(replacement) != 1
                or anchor in updated
            ):
                raise ValueError(
                    f"AIF {description} marker exists without the complete patch"
                )
            continue
        if updated.count(anchor) != 1:
            raise ValueError(
                f"pinned modem {description} anchor is missing or ambiguous"
            )
        updated = updated.replace(anchor, replacement, 1)
        changed = True
    return updated, "patched" if changed else "already_patched"


def apply(aosp_root: Path, execute: bool) -> dict[str, object]:
    root = aosp_root.resolve()
    targets = {
        "device/redroid/redroid.prop": patch_prop,
        "device/redroid/redroid.mk": patch_product,
        "device/google/cuttlefish/host/commands/modem_simulator/Android.bp": patch_android_bp,
        "device/google/cuttlefish/host/commands/modem_simulator/data_service.cpp": patch_modem_data_service,
        "device/google/cuttlefish/host/commands/modem_simulator/misc_service.cpp": patch_modem_timezone,
        "device/google/cuttlefish/host/commands/modem_simulator/network_service.cpp": patch_network_service,
        "device/google/cuttlefish/guest/hals/ril/reference-ril/reference-ril.c": patch_reference_ril,
        "device/google/cuttlefish/guest/hals/ril/reference-libril/RefRadioModem.cpp": patch_ref_radio_modem,
        "device/google/cuttlefish/guest/hals/ril/reference-libril/Android.bp": patch_reference_libril_bp,
    }
    prepared: list[tuple[Path, str, str, str]] = []
    for relative, patcher in targets.items():
        path = root / relative
        if not path.is_file():
            raise FileNotFoundError(f"pinned source is missing: {path}")
        original = path.read_text(encoding="utf-8")
        updated, action = patcher(original)
        prepared.append((path, original, updated, action))
    if execute:
        changed: list[tuple[Path, str]] = []
        try:
            for path, original, updated, action in prepared:
                if action == "patched":
                    atomic_write(path, updated)
                    changed.append((path, original))
        except Exception:
            for path, original in reversed(changed):
                atomic_write(path, original)
            raise
    return {
        "schema_version": "aif.redroid-telephony-source-patch/v1",
        "mode": "apply" if execute else "check",
        "files": [
            {
                "path": str(path),
                "before_sha256": sha256(original),
                "after_sha256": sha256(updated),
                "action": action if execute else ("would_patch" if action == "patched" else action),
            }
            for path, original, updated, action in prepared
        ],
        "identity_property_fallback": False,
        "result": "Passed",
        "status": "Confirmed",
        "runtime_result": "NotRun",
        "runtime_status": "Unknown",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = apply(args.aosp_root, args.apply)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
