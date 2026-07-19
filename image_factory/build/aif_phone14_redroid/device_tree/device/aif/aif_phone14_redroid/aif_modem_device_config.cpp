// Copyright 2026 Android Image Factory
// SPDX-License-Identifier: Apache-2.0

#include "host/commands/modem_simulator/device_config.h"

#include <arpa/inet.h>
#include <cutils/properties.h>
#include <ifaddrs.h>
#include <net/if.h>

#include <fstream>
#include <string>

namespace cuttlefish {
namespace modem {
namespace {

constexpr char kDataDirectory[] = "/data/vendor/aif/modem/";
constexpr char kCarrierInterface[] = "rmnet_data0";
constexpr char kCarrierGatewayProperty[] = "ro.boot.aif_carrier_gateway";
constexpr char kCarrierDnsProperty[] = "ro.boot.aif_carrier_dns";

int PrefixLength(const sockaddr_in* netmask) {
  uint32_t bits = ntohl(netmask->sin_addr.s_addr);
  int count = 0;
  while ((bits & 0x80000000U) != 0U) {
    ++count;
    bits <<= 1U;
  }
  return count;
}

std::string CarrierAddress() {
  ifaddrs* interfaces = nullptr;
  if (getifaddrs(&interfaces) != 0) {
    return {};
  }
  std::string result;
  for (auto* current = interfaces; current != nullptr; current = current->ifa_next) {
    if (current->ifa_addr == nullptr || current->ifa_netmask == nullptr ||
        current->ifa_addr->sa_family != AF_INET ||
        std::string(current->ifa_name) != kCarrierInterface) {
      continue;
    }
    char address[INET_ADDRSTRLEN] = {};
    const auto* value = reinterpret_cast<const sockaddr_in*>(current->ifa_addr);
    const auto* mask = reinterpret_cast<const sockaddr_in*>(current->ifa_netmask);
    if (inet_ntop(AF_INET, &value->sin_addr, address, sizeof(address)) != nullptr) {
      result = std::string(address) + "/" + std::to_string(PrefixLength(mask));
      break;
    }
  }
  freeifaddrs(interfaces);
  return result;
}

std::string CarrierGateway() {
  char value[PROPERTY_VALUE_MAX] = {};
  in_addr address {};
  if (property_get(kCarrierGatewayProperty, value, "") > 0 &&
      inet_pton(AF_INET, value, &address) == 1) {
    return value;
  }
  return {};
}

}  // namespace

int DeviceConfig::host_id() { return 1000; }

std::string DeviceConfig::PerInstancePath(const char* file_name) {
  return std::string(kDataDirectory) + file_name;
}

std::string DeviceConfig::DefaultHostArtifactsPath(const std::string& file) {
  return "/vendor/" + file;
}

std::string DeviceConfig::ril_address_and_prefix() { return CarrierAddress(); }

std::string DeviceConfig::ril_gateway() { return CarrierGateway(); }

std::string DeviceConfig::ril_dns() {
  char value[PROPERTY_VALUE_MAX] = {};
  in_addr address {};
  if (property_get(kCarrierDnsProperty, value, "") > 0 &&
      inet_pton(AF_INET, value, &address) == 1) {
    return value;
  }
  return {};
}

std::ifstream DeviceConfig::open_ifstream_crossplat(const char* filename) {
  return std::ifstream(filename);
}

std::ofstream DeviceConfig::open_ofstream_crossplat(
    const char* filename, std::ios_base::openmode mode) {
  return std::ofstream(filename, mode);
}

}  // namespace modem
}  // namespace cuttlefish
