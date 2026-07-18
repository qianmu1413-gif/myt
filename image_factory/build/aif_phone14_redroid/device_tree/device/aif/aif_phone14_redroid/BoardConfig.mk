# Copyright 2026 Android Image Factory

# ReDroid is a container target. This file intentionally inherits its ARM64
# board contract and does not claim a guest kernel or independent boot chain.
include device/redroid/redroid_arm64_only/BoardConfig.mk

BOARD_VENDOR_SEPOLICY_DIRS += \
    device/aif/aif_phone14_redroid/sepolicy/vendor
