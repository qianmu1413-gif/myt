// Copyright 2026 Android Image Factory
// SPDX-License-Identifier: Apache-2.0

#include "aif_modem_identity_reader.h"

#include <gtest/gtest.h>

#include <string>

namespace aif::modem::internal {
namespace {

constexpr char kValidDocument[] = R"json({
  "schema_version": "aif.cuttlefish-modem-identity/v1",
  "classification": "restricted_instance_configuration",
  "instance_id": "aif-r48-test-001",
  "generation": 1,
  "identity_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "modems": [
    {"modem_id": 0, "imei": "358240056385982"},
    {"modem_id": 1, "imei": "490154203237518"}
  ],
  "sim": {
    "slot": 0,
    "profile": "iccprofile_for_sim0.xml",
    "operator_numeric": "46000",
    "operator_alpha_long": "China Mobile",
    "operator_alpha_short": "CMCC",
    "operator_alpha_localized_zh_cn": "China Mobile",
    "mnc_length": 2,
    "sim_spn": "CMCC",
    "default_apn": "cmnet"
  },
  "external_msisdn_use_allowed": false
})json";

std::string ReplaceOnce(std::string source, const std::string& before,
                        const std::string& after) {
  const size_t position = source.find(before);
  EXPECT_NE(position, std::string::npos);
  if (position != std::string::npos) {
    source.replace(position, before.size(), after);
  }
  return source;
}

TEST(AifModemIdentityReaderTest, AcceptsValidModemZero) {
  std::string imei;
  ASSERT_TRUE(ParseImeiDocument(kValidDocument, 0, &imei));
  EXPECT_EQ(imei, "358240056385982");
}

TEST(AifModemIdentityReaderTest, RejectsUnsupportedModemId) {
  std::string imei = "must-clear";
  EXPECT_FALSE(ParseImeiDocument(kValidDocument, 1, &imei));
  EXPECT_TRUE(imei.empty());
}

TEST(AifModemIdentityReaderTest, RejectsWrongSchemaAndMissingModemZero) {
  std::string imei;
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "aif.cuttlefish-modem-identity/v1", "wrong"),
      0, &imei));
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "\"modem_id\": 0", "\"modem_id\": 2"),
      0, &imei));
}

TEST(AifModemIdentityReaderTest, RejectsDuplicateModemIds) {
  std::string imei;
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "\"modem_id\": 1", "\"modem_id\": 0"),
      0, &imei));
}

TEST(AifModemIdentityReaderTest, RejectsInvalidImeiShapeAndLuhn) {
  std::string imei;
  for (const char* invalid : {
           "35824005638598",
           "35824005638598x",
           "358240056385983",
       }) {
    const std::string document =
        ReplaceOnce(kValidDocument, "358240056385982", invalid);
    EXPECT_FALSE(ParseImeiDocument(document, 0, &imei));
    EXPECT_TRUE(imei.empty());
  }
}

TEST(AifModemIdentityReaderTest, RejectsMissingAndUnknownSchemaMembers) {
  std::string imei;
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "identity_sha256", "identity_sha25x"), 0,
      &imei));
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "\"external_msisdn_use_allowed\": false",
                  "\"external_msisdn_use_allowed\": false,\n"
                  "  \"unexpected\": true"),
      0, &imei));
}

TEST(AifModemIdentityReaderTest, RejectsNonStrictJsonSyntax) {
  std::string imei;
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "\"generation\": 1,",
                  "\"generation\": 1, \"generation\": 2,"),
      0, &imei));
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "\"generation\": 1,",
                  "/* comment */ \"generation\": 1,"),
      0, &imei));
  EXPECT_FALSE(ParseImeiDocument(std::string(kValidDocument) + " true", 0,
                                 &imei));
}

TEST(AifModemIdentityReaderTest, RejectsGenerationOutsideSignedInt64) {
  std::string imei;
  EXPECT_FALSE(ParseImeiDocument(
      ReplaceOnce(kValidDocument, "\"generation\": 1",
                  "\"generation\": 18446744073709551615"),
      0, &imei));
}

}  // namespace
}  // namespace aif::modem::internal
