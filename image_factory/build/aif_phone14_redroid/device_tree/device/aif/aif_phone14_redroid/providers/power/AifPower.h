/*
 * Copyright 2026 Android Image Factory
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 */

#pragma once

#include <aidl/android/hardware/power/BnPower.h>
#include <aidl/android/hardware/power/SessionTag.h>

namespace aidl::android::hardware::power::aif {

class AifPower final : public BnPower {
  public:
    ndk::ScopedAStatus setMode(Mode type, bool enabled) override;
    ndk::ScopedAStatus isModeSupported(Mode type, bool* aidlReturn) override;
    ndk::ScopedAStatus setBoost(Boost type, int32_t durationMs) override;
    ndk::ScopedAStatus isBoostSupported(Boost type, bool* aidlReturn) override;
    ndk::ScopedAStatus createHintSession(
            int32_t tgid, int32_t uid, const std::vector<int32_t>& threadIds,
            int64_t durationNanos,
            std::shared_ptr<IPowerHintSession>* aidlReturn) override;
    ndk::ScopedAStatus getHintSessionPreferredRate(int64_t* aidlReturn) override;
    ndk::ScopedAStatus createHintSessionWithConfig(
            int32_t tgid, int32_t uid, const std::vector<int32_t>& threadIds,
            int64_t durationNanos, SessionTag tag, SessionConfig* config,
            std::shared_ptr<IPowerHintSession>* aidlReturn) override;
    ndk::ScopedAStatus getSessionChannel(int32_t tgid, int32_t uid,
                                         ChannelConfig* aidlReturn) override;
    ndk::ScopedAStatus closeSessionChannel(int32_t tgid, int32_t uid) override;
};

}  // namespace aidl::android::hardware::power::aif
