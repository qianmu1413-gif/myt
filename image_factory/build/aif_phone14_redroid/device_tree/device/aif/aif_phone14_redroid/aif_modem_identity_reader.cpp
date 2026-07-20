// Copyright 2026 Android Image Factory
// SPDX-License-Identifier: Apache-2.0

#include "aif_modem_identity_reader.h"

#include <android-base/logging.h>
#include <android-base/unique_fd.h>
#include <fcntl.h>
#include <json/json.h>
#include <sys/stat.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstdint>
#include <initializer_list>
#include <memory>
#include <set>
#include <string>
#include <vector>

namespace aif::modem {
namespace {

constexpr char kIdentityPath[] =
    "/data/vendor/aif/modem/aif_modem_identity.json";
constexpr char kSchemaVersion[] = "aif.cuttlefish-modem-identity/v1";
constexpr uid_t kRequiredOwnerUid = 0;
constexpr gid_t kAndroidRadioGid = 1001;
constexpr mode_t kRequiredMode = 0440;
constexpr size_t kMaximumIdentityBytes = 64 * 1024;
constexpr int32_t kSupportedModemId = 0;

bool HasExactMembers(const Json::Value& object,
                     std::initializer_list<const char*> required) {
  if (!object.isObject() || object.size() != required.size()) {
    return false;
  }
  const std::vector<std::string> members = object.getMemberNames();
  const std::set<std::string> observed(members.begin(), members.end());
  const std::set<std::string> expected(required.begin(), required.end());
  return observed == expected;
}

bool IsLowerHexSha256(const std::string& value) {
  return value.size() == 64 &&
         value.find_first_not_of("0123456789abcdef") == std::string::npos;
}

bool HasValidImeiLuhn(const std::string& imei) {
  if (imei.size() != 15 ||
      imei.find_first_not_of("0123456789") != std::string::npos) {
    return false;
  }
  int sum = 0;
  for (size_t index = 0; index < imei.size(); ++index) {
    int digit = imei[index] - '0';
    if ((index % 2) == 1) {
      digit *= 2;
      if (digit > 9) {
        digit -= 9;
      }
    }
    sum += digit;
  }
  return (sum % 10) == 0;
}

bool ReadRestrictedFile(std::string* contents) {
  android::base::unique_fd fd(
      open(kIdentityPath, O_RDONLY | O_CLOEXEC | O_NOFOLLOW));
  if (fd.get() < 0) {
    PLOG(ERROR) << "Unable to open canonical AIF modem identity";
    return false;
  }

  struct stat metadata {};
  if (fstat(fd.get(), &metadata) != 0 || !S_ISREG(metadata.st_mode) ||
      metadata.st_uid != kRequiredOwnerUid ||
      metadata.st_gid != kAndroidRadioGid ||
      (metadata.st_mode & 07777) != kRequiredMode || metadata.st_size <= 0 ||
      metadata.st_size > static_cast<off_t>(kMaximumIdentityBytes)) {
    LOG(ERROR) << "Canonical AIF modem identity metadata is invalid";
    return false;
  }

  contents->clear();
  std::array<char, 4096> buffer {};
  while (true) {
    const ssize_t count = read(fd.get(), buffer.data(), buffer.size());
    if (count == 0) {
      return true;
    }
    if (count < 0) {
      if (errno == EINTR) {
        continue;
      }
      PLOG(ERROR) << "Unable to read canonical AIF modem identity";
      contents->clear();
      return false;
    }
    if (contents->size() + static_cast<size_t>(count) >
        kMaximumIdentityBytes) {
      LOG(ERROR) << "Canonical AIF modem identity exceeds its size limit";
      contents->clear();
      return false;
    }
    contents->append(buffer.data(), static_cast<size_t>(count));
  }
}

}  // namespace

bool internal::ParseImeiDocument(const std::string& contents, int32_t modem_id,
                                 std::string* imei) {
  if (imei == nullptr) {
    return false;
  }
  imei->clear();
  if (modem_id != kSupportedModemId) {
    LOG(ERROR) << "Unsupported AIF modem identity request: " << modem_id;
    return false;
  }

  Json::Value root;
  Json::CharReaderBuilder builder;
  builder["collectComments"] = false;
  builder["allowComments"] = false;
  builder["allowTrailingCommas"] = false;
  builder["strictRoot"] = true;
  builder["failIfExtra"] = true;
  builder["rejectDupKeys"] = true;
  std::string errors;
  const std::unique_ptr<Json::CharReader> reader(builder.newCharReader());
  if (!reader ||
      !reader->parse(contents.data(), contents.data() + contents.size(), &root,
                     &errors) ||
      !HasExactMembers(root,
                       {"schema_version", "classification", "instance_id",
                        "generation", "identity_sha256", "modems", "sim",
                        "external_msisdn_use_allowed"}) ||
      !root["schema_version"].isString() ||
      root["schema_version"].asString() != kSchemaVersion ||
      !root["classification"].isString() ||
      root["classification"].asString() !=
          "restricted_instance_configuration" ||
      !root["instance_id"].isString() ||
      root["instance_id"].asString().empty() ||
      !root["generation"].isInt64() || root["generation"].asInt64() < 0 ||
      !root["identity_sha256"].isString() ||
      !IsLowerHexSha256(root["identity_sha256"].asString()) ||
      !root["modems"].isArray() || root["modems"].size() != 2 ||
      !root["external_msisdn_use_allowed"].isBool() ||
      root["external_msisdn_use_allowed"].asBool()) {
    LOG(ERROR) << "Canonical AIF modem identity schema is invalid";
    return false;
  }

  std::set<int32_t> observed_ids;
  std::set<std::string> observed_imeis;
  std::string selected_imei;
  for (const Json::Value& modem : root["modems"]) {
    if (!HasExactMembers(modem, {"modem_id", "imei"}) ||
        !modem["modem_id"].isInt() || !modem["imei"].isString()) {
      LOG(ERROR) << "Canonical AIF modem entry is invalid";
      return false;
    }
    const int32_t observed_id = modem["modem_id"].asInt();
    const std::string observed_imei = modem["imei"].asString();
    if ((observed_id != 0 && observed_id != 1) ||
        !observed_ids.insert(observed_id).second ||
        !HasValidImeiLuhn(observed_imei) ||
        !observed_imeis.insert(observed_imei).second) {
      LOG(ERROR) << "Canonical AIF modem identity has invalid modem entries";
      return false;
    }
    if (observed_id == modem_id) {
      selected_imei = observed_imei;
    }
  }

  const Json::Value& sim = root["sim"];
  if (!HasExactMembers(sim,
                       {"slot", "profile", "operator_numeric",
                        "operator_alpha_long", "operator_alpha_short",
                        "operator_alpha_localized_zh_cn", "mnc_length",
                        "sim_spn", "default_apn"}) ||
      !sim["slot"].isInt() || sim["slot"].asInt() != 0 ||
      !sim["profile"].isString() ||
      sim["profile"].asString() != "iccprofile_for_sim0.xml" ||
      !sim["operator_numeric"].isString() ||
      sim["operator_numeric"].asString() != "46000" ||
      !sim["mnc_length"].isInt() || sim["mnc_length"].asInt() != 2) {
    LOG(ERROR) << "Canonical AIF SIM identity schema is invalid";
    return false;
  }
  for (const char* member : {"operator_alpha_long", "operator_alpha_short",
                             "operator_alpha_localized_zh_cn", "sim_spn",
                             "default_apn"}) {
    if (!sim[member].isString() || sim[member].asString().empty()) {
      LOG(ERROR) << "Canonical AIF SIM text identity is invalid";
      return false;
    }
  }

  if (selected_imei.empty()) {
    LOG(ERROR) << "Canonical AIF modem 0 IMEI is missing or invalid";
    return false;
  }

  *imei = selected_imei;
  return true;
}

bool ReadImeiForModem(int32_t modem_id, std::string* imei) {
  if (imei == nullptr) {
    return false;
  }
  imei->clear();
  if (modem_id != kSupportedModemId) {
    LOG(ERROR) << "Unsupported AIF modem identity request: " << modem_id;
    return false;
  }

  std::string contents;
  if (!ReadRestrictedFile(&contents)) {
    return false;
  }
  return internal::ParseImeiDocument(contents, modem_id, imei);
}

}  // namespace aif::modem
