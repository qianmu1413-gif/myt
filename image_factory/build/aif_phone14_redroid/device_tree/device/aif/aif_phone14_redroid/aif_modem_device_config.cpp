// Copyright 2026 Android Image Factory
// SPDX-License-Identifier: Apache-2.0

#include "host/commands/modem_simulator/device_config.h"

#include <arpa/inet.h>
#include <cutils/properties.h>
#include <ifaddrs.h>
#include <net/if.h>

#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>

namespace cuttlefish {
namespace modem {
namespace {

constexpr char kDataDirectory[] = "/data/vendor/aif/modem/";
constexpr char kCarrierInterface[] = "rmnet_data0";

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
  std::ifstream routes("/proc/net/route");
  std::string line;
  std::getline(routes, line);
  while (std::getline(routes, line)) {
    std::istringstream fields(line);
    std::string interface;
    std::string destination;
    std::string gateway;
    unsigned int flags = 0;
    if (!(fields >> interface >> destination >> gateway >> std::hex >> flags)) {
      continue;
    }
    if (interface != kCarrierInterface || destination != "00000000" ||
        (flags & 0x2U) == 0U) {
      continue;
    }
    unsigned long raw = std::stoul(gateway, nullptr, 16);
    in_addr address {};
    address.s_addr = static_cast<uint32_t>(raw);
    char rendered[INET_ADDRSTRLEN] = {};
    if (inet_ntop(AF_INET, &address, rendered, sizeof(rendered)) != nullptr) {
      return rendered;
    }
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
  if (property_get("net.dns1", value, "") > 0) {
    return value;
  }
  return "223.5.5.5";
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
