# Copyright 2026 Android Image Factory

LOCAL_PATH := device/aif/aif_phone14_redroid

$(call inherit-product, device/redroid/redroid_arm64_only.mk)

# Keep the fresh-userdata defaults aligned with the mainland-China CMCC
# reference profile. Runtime validation must still verify the persisted values.
PRODUCT_LOCALES := zh_CN en_US

PRODUCT_SYSTEM_PROPERTIES += \
    persist.sys.timezone=Asia/Shanghai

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
    aif-carrier-setup \
    aif-modem-simulator \
    aif-sensors-service \
    android.hardware.camera.provider.aif \
    aif-camera-feature-permission \
    com.android.hardware.gnss \
    aif-gnss-route-config \
    aif-environment-service \
    aif-power-service \
    aif-power-thermal-config \
    numeric_operator

# Replace the upstream fixed-value sensor example and bind the AIF virtual
# camera provider. The camera advertises only the BACK/FRONT capabilities that
# its dynamic frame backend implements.
PRODUCT_PACKAGES -= \
    com.android.hardware.sensors \
    android.hardware.gnss-service.ranchu \
    android.hardware.health-service.example \
    android.hardware.power-service.example \
    android.hardware.thermal@2.0-service.mock

PRODUCT_COPY_FILES += \
    $(LOCAL_PATH)/apns-conf.xml:$(TARGET_COPY_OUT_SYSTEM)/etc/apns-conf.xml \
    frameworks/native/data/etc/android.hardware.telephony.gsm.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.telephony.gsm.xml \
    frameworks/native/data/etc/android.hardware.sensor.light.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.sensor.light.xml \
    frameworks/native/data/etc/android.hardware.sensor.proximity.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.sensor.proximity.xml \
    $(LOCAL_PATH)/providers/camera/media_profiles_V1_0.xml:$(TARGET_COPY_OUT_VENDOR)/etc/media_profiles_V1_0.xml \
    $(LOCAL_PATH)/providers/permissions/aif-unavailable-features.xml:$(TARGET_COPY_OUT_VENDOR)/etc/permissions/aif-unavailable-features.xml

PRODUCT_VENDOR_PROPERTIES += \
    keyguard.no_require_sim=true \
    ro.com.android.dataroaming=true \
    ro.telephony.default_network=9 \
    vendor.rild.libargs=-p6520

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
