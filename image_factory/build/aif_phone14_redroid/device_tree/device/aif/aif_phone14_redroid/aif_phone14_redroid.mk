# Copyright 2026 Android Image Factory

LOCAL_PATH := device/aif/aif_phone14_redroid

$(call inherit-product, device/redroid/redroid_arm64_only.mk)

# Pull in the Android telephony framework packages, then bind the stable AIDL
# Radio reference implementation explicitly. Satellite and IMS feature XMLs
# are not advertised because this validation backend does not implement their
# complete capability contracts.
$(call inherit-product, $(SRC_TARGET_DIR)/product/telephony_vendor.mk)

PRODUCT_SOONG_NAMESPACES += \
    device/google/cuttlefish

PRODUCT_PACKAGES += \
    libcuttlefish-ril-2 \
    libcuttlefish-rild \
    aif-modem-simulator \
    numeric_operator

PRODUCT_COPY_FILES += \
    frameworks/native/data/etc/android.hardware.telephony.gsm.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.telephony.gsm.xml

PRODUCT_VENDOR_PROPERTIES += \
    keyguard.no_require_sim=true \
    ro.com.android.dataroaming=true \
    ro.telephony.default_network=9 \
    vendor.rild.libargs=-p\ 6520

DEVICE_PACKAGE_OVERLAYS += \
    $(LOCAL_PATH)/overlay

PRODUCT_BRAND := AIF
PRODUCT_MANUFACTURER := AIF Project
PRODUCT_MODEL := AIF Phone 14
PRODUCT_NAME := aif_phone14_redroid
PRODUCT_DEVICE := aif_phone14_redroid

# This product is a provider/lifecycle diagnostics target. It must not be used
# as evidence for release signing, SELinux enforcing, AVB or an independent
# guest boot chain.
