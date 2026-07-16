# Copyright 2026 AIF Project
# SPDX-License-Identifier: Apache-2.0

# Keep the upstream ARM64 Cuttlefish board, bootloader and partition machinery.
# AIF-specific capability work is added as real providers, never as property-only
# hardware claims.
include device/google/cuttlefish/vsoc_arm64_only/BoardConfig.mk
