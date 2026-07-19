// Copyright 2026 Android Image Factory
// SPDX-License-Identifier: Apache-2.0

#include <android-base/logging.h>

#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <net/if.h>
#include <netinet/in.h>
#include <string>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

#include "common/libs/fs/shared_fd.h"
#include "host/commands/modem_simulator/channel_monitor.h"
#include "host/commands/modem_simulator/device_config.h"
#include "host/commands/modem_simulator/modem_simulator.h"
#include "host/commands/modem_simulator/nvram_config.h"

namespace {

constexpr uid_t kAndroidRadioUid = 1001;
constexpr gid_t kAndroidRadioGid = 1001;
constexpr int kDefaultPort = 6520;
constexpr char kCmccOperatorNumeric[] = "46000";
constexpr char kCarrierInterface[] = "rmnet_data0";
constexpr char kManagementInterface[] = "eth0";

// r45 NetworkService stores technologies as bit values. The restricted
// userdata recipe must already use this exact LTE profile; mixed legacy state
// fails closed before NetworkService exposes registration to reference-RIL.
constexpr int kModemTechGsm = 1 << 0;
constexpr int kModemTechWcdma = 1 << 1;
constexpr int kModemTechLte = 1 << 5;
constexpr int kCmccPreferredNetworkMode =
    kModemTechGsm | kModemTechWcdma | kModemTechLte;
constexpr int kAutomaticNetworkSelection = 0;

struct LoopbackServerResult {
  cuttlefish::SharedFD server;
  int error;
};

const std::vector<std::string> kRequiredInputs = {
    "/data/vendor/aif/modem/aif_modem_identity.json",
    "/data/vendor/aif/modem/iccprofile_for_sim0.xml",
    "/data/vendor/aif/modem/modem_nvram.json",
};

bool HasSafeMetadata(const std::string& path) {
  struct stat metadata {};
  if (lstat(path.c_str(), &metadata) != 0) {
    LOG(ERROR) << "Required AIF modem input is unavailable: " << path;
    return false;
  }
  if (!S_ISREG(metadata.st_mode) || S_ISLNK(metadata.st_mode)) {
    LOG(ERROR) << "AIF modem input is not a regular file: " << path;
    return false;
  }
  if (metadata.st_uid != kAndroidRadioUid || metadata.st_gid != kAndroidRadioGid) {
    LOG(ERROR) << "AIF modem input has unexpected ownership: " << path;
    return false;
  }
  if ((metadata.st_mode & 0777) != 0600) {
    LOG(ERROR) << "AIF modem input must have mode 0600: " << path;
    return false;
  }
  return access(path.c_str(), R_OK) == 0;
}

bool ValidateCmccLteProfile() {
  const auto* nvram = cuttlefish::NvramConfig::Get();
  if (nvram == nullptr) {
    return false;
  }

  auto instance = nvram->ForInstance(0);
  if (instance.operator_numeric() != kCmccOperatorNumeric ||
      instance.network_selection_mode() != kAutomaticNetworkSelection ||
      instance.emergency_mode()) {
    LOG(ERROR) << "AIF modem NVRAM does not match the CMCC LTE profile";
    return false;
  }

  return instance.modem_technoloy() == kModemTechLte &&
         instance.preferred_network_mode() == kCmccPreferredNetworkMode;
}

bool HasConvergedCarrierInterface() {
  const unsigned int management = if_nametoindex(kManagementInterface);
  const unsigned int carrier = if_nametoindex(kCarrierInterface);
  if (management == 0 || carrier == 0 || management == carrier) {
    return false;
  }
  return !cuttlefish::modem::DeviceConfig::ril_address_and_prefix().empty() &&
         !cuttlefish::modem::DeviceConfig::ril_gateway().empty();
}

int ParsePort(int argc, char** argv) {
  int port = kDefaultPort;
  for (int index = 1; index < argc; ++index) {
    if (std::string(argv[index]) != "--port" || index + 1 >= argc) {
      LOG(FATAL) << "Usage: aif-modem-simulator [--port PORT]";
    }
    char* end = nullptr;
    long parsed = strtol(argv[++index], &end, 10);
    if (end == nullptr || *end != '\0' || parsed < 1024 || parsed > 65535) {
      LOG(FATAL) << "Invalid unprivileged modem TCP port";
    }
    port = static_cast<int>(parsed);
  }
  return port;
}

LoopbackServerResult CreateLoopbackServer(int port) {
  auto server = cuttlefish::SharedFD::Socket(AF_INET, SOCK_STREAM, 0);
  if (!server->IsOpen()) {
    return {server, server->GetErrno()};
  }

  int reuse_address = 1;
  if (server->SetSockOpt(SOL_SOCKET, SO_REUSEADDR, &reuse_address,
                         sizeof(reuse_address)) < 0) {
    return {server, server->GetErrno()};
  }

  sockaddr_in address {};
  address.sin_family = AF_INET;
  address.sin_port = htons(port);
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  if (server->Bind(reinterpret_cast<sockaddr*>(&address), sizeof(address)) < 0) {
    return {server, server->GetErrno()};
  }
  if (server->Listen(4) < 0) {
    return {server, server->GetErrno()};
  }
  return {server, 0};
}

}  // namespace

int main(int argc, char** argv) {
  android::base::InitLogging(argv, android::base::StderrLogger);
  if (!HasConvergedCarrierInterface()) {
    LOG(ERROR) << "AIF carrier interface contract is not ready";
    return EXIT_FAILURE;
  }
  for (const auto& path : kRequiredInputs) {
    if (!HasSafeMetadata(path)) {
      LOG(ERROR) << "AIF modem simulator refused to start; no property fallback exists";
      return EXIT_FAILURE;
    }
  }

  const int port = ParsePort(argc, argv);
  auto server_result = CreateLoopbackServer(port);
  if (server_result.error != 0 || !server_result.server->IsOpen()) {
    const int socket_error =
        server_result.error != 0 ? server_result.error
                                 : server_result.server->GetErrno();
    LOG(ERROR) << "Unable to bind AIF modem loopback transport: "
               << (socket_error == 0 ? "unknown error" : strerror(socket_error));
    return EXIT_FAILURE;
  }
  auto server = std::move(server_result.server);

  if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) {
    LOG(ERROR) << "Unable to ignore SIGPIPE: " << strerror(errno);
    return EXIT_FAILURE;
  }

  cuttlefish::NvramConfig::InitNvramConfigService(1, 1);
  if (cuttlefish::NvramConfig::Get() == nullptr) {
    LOG(ERROR) << "AIF modem NVRAM failed validation";
    return EXIT_FAILURE;
  }
  if (!ValidateCmccLteProfile()) {
    LOG(ERROR) << "AIF modem NVRAM failed CMCC LTE validation";
    return EXIT_FAILURE;
  }

  auto modem = std::make_shared<cuttlefish::ModemSimulator>(0);
  auto monitor = std::make_unique<cuttlefish::ChannelMonitor>(modem.get(), server);
  modem->Initialize(std::move(monitor));
  LOG(INFO) << "AIF modem simulator is ready on loopback port " << port;

  while (true) {
    pause();
  }
}
