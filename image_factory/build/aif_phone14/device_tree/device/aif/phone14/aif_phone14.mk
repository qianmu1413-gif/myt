# Copyright 2026 AIF Project
# SPDX-License-Identifier: Apache-2.0

# Canonical Android 14 ARM64 VM product. The inherited product supplies the
# Cuttlefish guest board, boot chain, dynamic partitions and common HAL stack.
$(call inherit-product, device/google/cuttlefish/vsoc_arm64_only/phone/aosp_cf.mk)

PRODUCT_NAME := aif_phone14
PRODUCT_DEVICE := aif_phone14
PRODUCT_BRAND := AIF
PRODUCT_MODEL := AIF Phone 14
PRODUCT_MANUFACTURER := AIF Project

PRODUCT_SYSTEM_BRAND := AIF
PRODUCT_SYSTEM_DEVICE := aif_phone14
PRODUCT_SYSTEM_MANUFACTURER := AIF Project
PRODUCT_SYSTEM_MODEL := AIF Phone 14
PRODUCT_SYSTEM_NAME := aif_phone14

PRODUCT_PRODUCT_BRAND := AIF
PRODUCT_PRODUCT_DEVICE := aif_phone14
PRODUCT_PRODUCT_MANUFACTURER := AIF Project
PRODUCT_PRODUCT_MODEL := AIF Phone 14
PRODUCT_PRODUCT_NAME := aif_phone14

PRODUCT_ENFORCE_VINTF_MANIFEST := true
PRODUCT_ENFORCE_ARTIFACT_PATH_REQUIREMENTS := true

# Do not bundle business apps, account data, OEM overlays or generated runtime
# identities. Instance identity is injected into the virtual modem state by the
# Image Factory at deployment time and must remain outside read-only partitions.
