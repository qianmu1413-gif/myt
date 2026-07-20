/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 */

#include "AifPower.h"

#include <android/binder_status.h>

namespace aidl::android::hardware::power::aif {
namespace {

ndk::ScopedAStatus unsupported() {
    return ndk::ScopedAStatus::fromExceptionCode(EX_UNSUPPORTED_OPERATION);
}

}  // namespace

ndk::ScopedAStatus AifPower::setMode(Mode type, bool enabled) {
    (void)type;
    (void)enabled;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifPower::isModeSupported(Mode type, bool* aidlReturn) {
    (void)type;
    *aidlReturn = false;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifPower::setBoost(Boost type, int32_t durationMs) {
    (void)type;
    (void)durationMs;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifPower::isBoostSupported(Boost type, bool* aidlReturn) {
    (void)type;
    *aidlReturn = false;
    return ndk::ScopedAStatus::ok();
}

ndk::ScopedAStatus AifPower::createHintSession(
        int32_t tgid, int32_t uid, const std::vector<int32_t>& threadIds,
        int64_t durationNanos, std::shared_ptr<IPowerHintSession>* aidlReturn) {
    (void)tgid;
    (void)uid;
    (void)threadIds;
    (void)durationNanos;
    *aidlReturn = nullptr;
    return unsupported();
}

ndk::ScopedAStatus AifPower::getHintSessionPreferredRate(int64_t* aidlReturn) {
    *aidlReturn = 0;
    return unsupported();
}

ndk::ScopedAStatus AifPower::createHintSessionWithConfig(
        int32_t tgid, int32_t uid, const std::vector<int32_t>& threadIds,
        int64_t durationNanos, SessionTag tag, SessionConfig* config,
        std::shared_ptr<IPowerHintSession>* aidlReturn) {
    (void)tgid;
    (void)uid;
    (void)threadIds;
    (void)durationNanos;
    (void)tag;
    (void)config;
    *aidlReturn = nullptr;
    return unsupported();
}

ndk::ScopedAStatus AifPower::getSessionChannel(int32_t tgid, int32_t uid,
                                                ChannelConfig* aidlReturn) {
    (void)tgid;
    (void)uid;
    (void)aidlReturn;
    return unsupported();
}

ndk::ScopedAStatus AifPower::closeSessionChannel(int32_t tgid, int32_t uid) {
    (void)tgid;
    (void)uid;
    return ndk::ScopedAStatus::ok();
}

}  // namespace aidl::android::hardware::power::aif
