<template>
  <div
    ref="wallPageRef"
    class="page-shell streaming-page streaming-wall-page"
    :class="{ 'is-wall-fullscreen': isWallFullscreen }"
  >
    <section class="stream-ops-shell">
      <div class="stream-ops-minibar">
        <div class="stream-ops-minibar__left">
          <el-select
            v-model="selectedHostKey"
            class="field-select stream-ops-inline-select stream-ops-inline-select--host"
            filterable
            placeholder="选择主机"
          >
            <el-option
              v-for="host in hostSummaries"
              :key="host.key"
              :label="`${host.label} · ${host.total} 台`"
              :value="host.key"
            />
          </el-select>

          <div class="mode-switch">
            <button
              class="mode-button"
              :class="{ active: streamMode === 'webrtc' }"
              @click="streamMode = 'webrtc'"
            >
              实时
            </button>
            <button
              class="mode-button"
              :class="{ active: streamMode === 'screenshot' }"
              @click="streamMode = 'screenshot'"
            >
              截图
            </button>
          </div>

          <div class="density-group">
            <button
              v-for="option in gridColumnOptions"
              :key="option.value"
              class="density-button"
              :class="{ active: gridRows === option.value }"
              @click="gridRows = option.value"
            >
              {{ option.label }}
            </button>
          </div>

          <el-input
            v-model="searchKeyword"
            clearable
            placeholder="搜索云机、账号或地址"
            class="stage-search stream-ops-search"
          />
        </div>

        <div class="stream-ops-minibar__right">
          <span v-if="dataSource !== 'api'" class="summary-chip summary-chip--danger">
            接口异常
          </span>
          <el-button size="small" plain @click="openOverview">总览</el-button>
          <el-button size="small" plain @click="toolbarExpanded = !toolbarExpanded">
            {{ toolbarExpanded ? '收起设置' : '更多设置' }}
          </el-button>
          <el-button size="small" :loading="inventoryRefreshing" @click="refreshInventoryManually">刷新</el-button>
          <el-button size="small" @click="toggleWallFullscreen">
            {{ isWallFullscreen ? '退出全屏' : '全屏' }}
          </el-button>
        </div>
      </div>

      <div v-if="toolbarExpanded" class="stream-ops-advanced">
        <div class="stream-ops-advanced__filters">
          <div class="toolbar-field toolbar-field--inline">
            <div class="toolbar-label">设备范围</div>
            <el-select v-model="deviceScope" class="field-select">
              <el-option label="实例识别视图" value="all" />
              <el-option label="仅托管设备" value="managed" />
            </el-select>
          </div>

          <div class="toolbar-field toolbar-field--inline">
            <div class="toolbar-label">状态筛选</div>
            <el-select v-model="statusFilter" class="field-select">
              <el-option label="全部设备" value="all" />
              <el-option label="已投屏" value="streaming" />
              <el-option label="待投屏" value="idle" />
              <el-option label="已纳管" value="managed" />
            </el-select>
          </div>

          <div class="toolbar-field toolbar-field--inline">
            <div class="toolbar-label">画质</div>
            <el-select v-model="streamQuality" class="field-select">
              <el-option
                v-for="option in streamQualityOptions"
                :key="option.value"
                :label="option.label"
                :value="option.value"
              />
            </el-select>
          </div>
        </div>

        <div class="stream-ops-advanced__actions">
          <span v-if="currentHostStats.failedStreams" class="summary-chip summary-chip--danger">
            异常 {{ currentHostStats.failedStreams }} 台
          </span>
          <span v-if="selectedDevices.length" class="summary-chip">已选 {{ selectedDevices.length }} 台</span>
          <el-button plain @click="slotManagementExpanded = !slotManagementExpanded">
            {{ slotManagementExpanded ? '收起实例映射' : '实例映射' }}
          </el-button>
          <el-button
            v-if="slotManagementExpanded"
            plain
            :loading="slotTopologyLoading"
            @click="refreshSlotManagementManually"
          >
            刷新实例
          </el-button>
          <el-button plain @click="openTaskCenter">任务队列</el-button>
          <el-button plain @click="openBackupCenter">备份中心</el-button>
          <el-button @click="selectAllRunnableOnHost">全选</el-button>
          <el-button @click="clearSelection">清空</el-button>
          <el-button
            type="primary"
            :disabled="selectedStreamableDeviceIds.length === 0"
            @click="startBatchStreaming"
          >
            批量投屏（{{ selectedStreamableDeviceIds.length }}）
          </el-button>
          <el-button
            :disabled="selectedDeviceSessions.length === 0"
            @click="stopSelectedStreaming"
          >
            停止已选
          </el-button>
        </div>
      </div>

      <el-alert
        v-if="inventoryErrorText"
        :title="inventoryErrorText"
        type="warning"
        :closable="false"
        show-icon
        class="page-alert"
      />
    </section>

    <section class="stream-wall-card">
      <div v-if="isWallFullscreen" class="wall-fullscreen-bar">
        <div class="wall-fullscreen-bar__meta">
          <span class="wall-fullscreen-pill">{{ selectedHost?.label || slotManagementHostLabel }}</span>
          <span class="wall-fullscreen-pill">{{ wallDisplayDevices.length }} 台展示中</span>
          <span class="wall-fullscreen-pill">{{ streamMode === 'webrtc' ? '实时模式' : '截图模式' }}</span>
          <span class="wall-fullscreen-pill">{{ currentGridLabel }}</span>
        </div>
        <div class="wall-fullscreen-bar__actions">
          <el-button size="small" :loading="inventoryRefreshing" @click="refreshInventoryManually">刷新</el-button>
          <el-button size="small" type="primary" @click="toggleWallFullscreen">退出全屏</el-button>
        </div>
      </div>

      <section v-if="slotManagementExpanded" class="instance-slot-section">
        <div class="instance-slot-head">
          <div class="instance-slot-head__copy">
            <span class="instance-slot-kicker">实例映射</span>
            <h3>{{ slotManagementHostLabel }}</h3>
          </div>

          <div class="instance-slot-head__meta">
            <el-button size="small" plain @click="slotManagementExpanded = !slotManagementExpanded">
              收起实例映射
            </el-button>
            <el-button
              size="small"
              :loading="slotTopologyLoading"
              @click="refreshSlotManagementManually"
            >
              刷新实例
            </el-button>
          </div>
        </div>

        <el-alert
          v-if="slotTopologyErrorText"
          :title="slotTopologyErrorText"
          type="warning"
          :closable="false"
          show-icon
          class="page-alert instance-slot-alert"
        />

        <div class="instance-slot-grid">
          <article
            v-for="(slot, index) in visibleInstanceSlots"
            :key="slotSelectionKey(slot)"
            class="instance-slot-card"
            :class="{
              'is-virtual': slot.is_virtual,
              'is-running': !!getSelectedSlotCloud(slot)?.is_running
            }"
          >
            <div class="instance-slot-card__head">
              <div>
                <div class="instance-slot-card__title">实例 {{ normalizeSlotIndex(slot) || index + 1 }}</div>
                <div class="instance-slot-card__subtitle">
                  {{ slot.slot_name || `实例 ${normalizeSlotIndex(slot) || index + 1}` }}
                </div>
              </div>
              <el-tag size="small" effect="light" :type="getSlotStatusMeta(slot).type">
                {{ getSlotStatusMeta(slot).label }}
              </el-tag>
            </div>

            <div class="instance-slot-select">
              <div class="instance-slot-select__label">选择云机</div>
              <el-select
                :model-value="getSelectedSlotCloudId(slot)"
                class="field-select"
                filterable
                clearable
                placeholder="选择该实例对应云机"
                :disabled="slot.is_virtual || !getSlotCloudOptions(slot).length"
                @change="(value) => setSelectedSlotCloud(slot, value)"
              >
                <el-option
                  v-for="instance in getSlotCloudOptions(slot)"
                  :key="instance.id"
                  :label="formatSlotCloudOptionLabel(instance)"
                  :value="instance.id"
                />
              </el-select>
            </div>

            <template v-if="getSelectedSlotCloud(slot)">
              <div class="instance-slot-meta">
                <div class="instance-slot-meta__row">
                  <span class="instance-slot-meta__label">当前云机</span>
                  <strong>{{ getSlotCloudPrimaryLabel(getSelectedSlotCloud(slot)) }}</strong>
                </div>
                <div class="instance-slot-meta__row">
                  <span>{{ cloudInstanceStatusLabel(getSelectedSlotCloud(slot)) }}</span>
                  <span v-if="getSlotCloudDeviceLabel(getSelectedSlotCloud(slot), slot)">
                    {{ getSlotCloudDeviceLabel(getSelectedSlotCloud(slot), slot) }}
                  </span>
                </div>
                <div class="instance-slot-meta__row">
                  <span>
                    {{ getSlotCloudAccountLabel(getSelectedSlotCloud(slot), slot) }}
                  </span>
                  <span v-if="getSlotCloudRuntimeLabel(getSelectedSlotCloud(slot), slot)">
                    {{ getSlotCloudRuntimeLabel(getSelectedSlotCloud(slot), slot) }}
                  </span>
                </div>
              </div>
            </template>
            <div v-else class="instance-slot-meta instance-slot-meta--empty">
              <span v-if="slot.is_virtual">等待同步该实例槽位</span>
              <span v-else-if="getSlotCloudOptions(slot).length">请选择一台云机</span>
              <span v-else>当前实例暂无可选云机</span>
            </div>

            <div class="instance-slot-actions">
              <el-button
                size="small"
                type="success"
                class="instance-slot-btn instance-slot-btn--start"
                :loading="slotLifecycleLoading[`${slotSelectionKey(slot)}:start`]"
                :disabled="!getSelectedSlotCloud(slot)"
                @click="runSelectedSlotLifecycle(slot, 'start')"
              >
                开机
              </el-button>
              <el-button
                size="small"
                type="warning"
                plain
                class="instance-slot-btn instance-slot-btn--restart"
                :loading="slotLifecycleLoading[`${slotSelectionKey(slot)}:restart`]"
                :disabled="!getSelectedSlotCloud(slot)"
                @click="runSelectedSlotLifecycle(slot, 'restart')"
              >
                重启
              </el-button>
              <el-button
                size="small"
                type="danger"
                plain
                class="instance-slot-btn instance-slot-btn--stop"
                :loading="slotLifecycleLoading[`${slotSelectionKey(slot)}:stop`]"
                :disabled="!getSelectedSlotCloud(slot)"
                @click="runSelectedSlotLifecycle(slot, 'stop')"
              >
                关机
              </el-button>
              <el-button
                size="small"
                class="instance-slot-btn instance-slot-btn--control"
                :disabled="!getSelectedSlotCloud(slot)"
                @click="openSelectedSlotControl(slot)"
              >
                接管
              </el-button>
            </div>

            <div v-if="getSelectedSlotCloud(slot)" class="instance-slot-fixed-flow">
              <div class="instance-slot-fixed-flow__head">
                <span>固定备份恢复</span>
                <el-tag
                  v-if="getSlotXhsFlowJob(slot)"
                  size="small"
                  :type="getSlotXhsFlowJob(slot).kind === 'restore' ? getRestoreStatusMeta(getSlotXhsFlowJob(slot).status).type : getBackupStatusMeta(getSlotXhsFlowJob(slot).status).type"
                  effect="light"
                >
                  {{ getSlotXhsFlowJob(slot).kind === 'restore' ? getRestoreStatusMeta(getSlotXhsFlowJob(slot).status).label : getBackupStatusMeta(getSlotXhsFlowJob(slot).status).label }}
                </el-tag>
              </div>
              <div v-if="getSlotXhsFlowJob(slot)" class="instance-slot-fixed-flow__status">
                <span>{{ getSlotXhsFlowJob(slot).label }}</span>
                <strong>{{ normalizeProgress(getSlotXhsFlowJob(slot).progress_percentage) }}%</strong>
              </div>
              <div class="instance-slot-fixed-flow__actions">
                <el-button
                  size="small"
                  type="success"
                  plain
                  :loading="slotXhsBackupLoading[getSlotCloudFlowKey(getSelectedSlotCloud(slot))]"
                  :disabled="isSlotXhsFlowBusy(slot)"
                  @click="startSlotXhsAppBackup(slot)"
                >
                  小红书备份
                </el-button>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="slotXhsRestoreLoading[getSlotCloudFlowKey(getSelectedSlotCloud(slot))]"
                  :disabled="isSlotXhsFlowBusy(slot) || !successfulXhsAppBackupItems.length"
                  @click="openSlotXhsRestoreDialog(slot)"
                >
                  恢复备份
                </el-button>
              </div>
            </div>

            <div v-if="getSlotCloudOptions(slot).length" class="instance-slot-roster">
              <div class="instance-slot-roster__label">同席位云机</div>
              <div class="instance-slot-roster__list">
                <article
                  v-for="instance in getSlotCloudOptions(slot)"
                  :key="instance.id"
                  class="instance-slot-roster__item"
                  :class="{
                    'is-selected': Number(getSelectedSlotCloudId(slot)) === Number(instance.id),
                    'is-running': !!instance.is_running
                  }"
                >
                  <button
                    type="button"
                    class="instance-slot-roster__main"
                    @click="setSelectedSlotCloud(slot, instance.id)"
                  >
                    <div class="instance-slot-roster__titleline">
                      <strong>{{ getSlotCloudPrimaryLabel(instance) }}</strong>
                      <span>{{ cloudInstanceStatusLabel(instance) }}</span>
                    </div>
                    <div class="instance-slot-roster__meta">
                      <span>{{ getSlotCloudDeviceLabel(instance, slot) || '未接入本地设备' }}</span>
                      <span v-if="getSlotCloudRuntimeLabel(instance, slot)">
                        {{ getSlotCloudRuntimeLabel(instance, slot) }}
                      </span>
                    </div>
                  </button>

                  <div class="instance-slot-roster__actions">
                    <el-button
                      size="small"
                      class="instance-slot-mini-btn instance-slot-mini-btn--start"
                      :loading="slotLifecycleLoading[getSlotLifecycleKey(slot, instance, 'start')]"
                      @click.stop="runSlotCloudLifecycle(slot, instance, 'start')"
                    >
                      开机
                    </el-button>
                    <el-button
                      size="small"
                      class="instance-slot-mini-btn instance-slot-mini-btn--restart"
                      :loading="slotLifecycleLoading[getSlotLifecycleKey(slot, instance, 'restart')]"
                      @click.stop="runSlotCloudLifecycle(slot, instance, 'restart')"
                    >
                      重启
                    </el-button>
                    <el-button
                      size="small"
                      class="instance-slot-mini-btn instance-slot-mini-btn--stop"
                      :loading="slotLifecycleLoading[getSlotLifecycleKey(slot, instance, 'stop')]"
                      @click.stop="runSlotCloudLifecycle(slot, instance, 'stop')"
                    >
                      关机
                    </el-button>
                    <el-button
                      size="small"
                      class="instance-slot-mini-btn instance-slot-mini-btn--control"
                      @click.stop="openSlotCloudControl(slot, instance)"
                    >
                      接管
                    </el-button>
                  </div>
                </article>
              </div>
            </div>
          </article>
        </div>
      </section>

      <template v-if="selectedHost">
        <div v-if="wallMissingSlotIndexes.length" class="wall-slot-statusbar">
          <span class="wall-slot-statusbar__label">未接入投屏</span>
          <span class="wall-slot-statusbar__text">席位 {{ wallMissingSlotIndexes.join('、') }}</span>
        </div>
        <div v-if="wallDisplayDevices.length" ref="slotGridWrapRef" class="slot-grid-wrap">
          <div
            class="slot-grid"
            :class="{
              'slot-grid--compact': wallDensityMode === 'compact',
              'slot-grid--dense': wallDensityMode === 'dense'
            }"
            :style="slotGridStyle"
          >
            <article
              v-for="device in wallDisplayDevices"
              :key="device.id"
              class="slot-card"
              :class="{
                active: activeDeviceId === device.id,
                selected: selectedDevices.includes(device.id),
                offline: !device.is_running,
                'is-slot-placeholder': device.is_slot_placeholder,
                streaming: !!deviceSession(device.id),
                error: hasDeviceError(device),
                connecting: autoConnectingDeviceId === device.id,
                compact: wallDensityMode === 'compact',
                dense: wallDensityMode === 'dense'
              }"
              @click="handleWallCardClick(device)"
            >
              <div class="slot-card-head">
                <div class="slot-head-left">
                  <el-checkbox
                    :model-value="selectedDevices.includes(device.id)"
                    :disabled="!canSelectDevice(device)"
                    @change="toggleSelection(device)"
                    @click.stop
                  />

                  <div class="slot-label-group">
                    <span class="slot-index">{{ device.slot_index }}</span>
                    <span class="slot-name">{{ device.slot_label }}</span>
                  </div>
                </div>

                <div class="slot-head-right">
                  <el-tag size="small" effect="dark" :type="getDisplayStatusMeta(device).type">
                    {{ getDisplayStatusMeta(device).label }}
                  </el-tag>
                </div>
              </div>

              <div class="slot-preview" :style="getDeviceScreenStyle(device)" @click.stop="handleWallCardClick(device)">
                <div class="slot-preview-topbar">
                  <span class="preview-state-badge" :class="streamStateClass(getStreamState(device).tone)">
                    {{ getStreamState(device).label }}
                  </span>
                  <span class="preview-state-text">
                    单击接管
                  </span>
                </div>

                <div class="slot-preview-media">
                  <template v-if="previewShowsRealtime(device)">
                    <iframe
                      :src="getPreviewPlayerUrl(device)"
                      class="slot-preview-frame"
                      allow="autoplay; camera; microphone; fullscreen"
                    ></iframe>
                  </template>
                  <template v-else-if="getPreviewSession(device)?.screenshot">
                    <img :src="getPreviewSession(device).screenshot" class="slot-preview-image" />
                  </template>
                  <div v-else-if="getPreviewError(device)" class="slot-placeholder slot-placeholder--danger">
                    <div class="slot-placeholder-inner">
                      <div class="slot-placeholder-title">{{ getPlaceholderTitle(device) }}</div>
                      <div class="slot-placeholder-text">
                        {{ getPreviewHint(device) }}
                      </div>
                    </div>
                  </div>
                  <div v-else class="slot-placeholder">
                    <div class="slot-placeholder-inner">
                      <div class="slot-placeholder-title">{{ getPlaceholderTitle(device) }}</div>
                      <div class="slot-placeholder-text">
                        {{ getPreviewHint(device) }}
                      </div>
                    </div>
                  </div>
                </div>
                <div class="slot-preview-footer">
                  <span>{{ getWallPrimaryLabel(device) }}</span>
                  <span>{{ getWallSecondaryLabel(device) }}</span>
                </div>
              </div>
            </article>
          </div>
        </div>
        <div v-else class="stream-wall-empty">
          <strong>当前主机下没有符合筛选的云机</strong>
          <p>可切换主机、放宽设备范围，或先清空状态筛选后再看。</p>
          <div class="stream-wall-empty__actions">
            <el-button plain @click="statusFilter = 'all'">清空状态筛选</el-button>
            <el-button plain @click="toolbarExpanded = true">展开更多设置</el-button>
          </div>
        </div>
      </template>

      <div v-else class="stream-wall-empty stream-wall-empty--wide">
        <strong>还没有可展示的云机主机</strong>
        <p>先刷新清单，或展开更多设置确认设备范围与主机列表。</p>
        <div class="stream-wall-empty__actions">
          <el-button :loading="inventoryRefreshing" @click="refreshInventoryManually">刷新清单</el-button>
          <el-button plain @click="toolbarExpanded = true">展开更多设置</el-button>
        </div>
      </div>
    </section>

    <el-drawer
      v-model="controlVisible"
      size="100%"
      append-to-body
      destroy-on-close
      :modal="true"
      :lock-scroll="true"
      :show-close="false"
      class="control-drawer"
    >
      <template v-if="activeDevice">
        <div
          class="control-drawer-layout"
          :class="{ 'control-drawer-layout--tools-hidden': !controlToolsExpanded }"
        >
          <section class="control-preview-panel control-window">
            <div class="control-window-titlebar">
              <div class="control-window-titlebar__left">
                <span class="control-window-dot control-window-dot--red"></span>
                <span class="control-window-dot control-window-dot--yellow"></span>
                <span class="control-window-dot control-window-dot--green"></span>
                <div class="control-window-heading">
                  <el-icon><Iphone /></el-icon>
                  <span>{{ activeDevice.display_name || activeDevice.device_name }}</span>
                </div>
              </div>
              <div class="control-window-titlebar__right">
                <span class="control-meta-pill">
                  <el-icon><Monitor /></el-icon>
                  IPv4：{{ activeDevice.runtime_ip_address || activeDevice.ip_address || '--' }}
                </span>
                <span class="control-meta-pill">
                  <el-icon><Aim /></el-icon>
                  ID：{{ activeDevice.slot_index || activeDevice.id || '--' }}
                </span>
                <span v-if="controlDeviceIndexLabel" class="control-meta-pill">{{ controlDeviceIndexLabel }}</span>
                <button type="button" class="control-close-button" @click="controlVisible = false">
                  <el-icon><Close /></el-icon>
                </button>
              </div>
            </div>

            <div class="control-monitor-card">
              <div class="control-monitor-card__head">
                <div class="control-live-title">
                  <span class="control-live-dot"></span>
                  <span>实时操作监视</span>
                </div>
                <div class="control-monitor-card__actions">
                  <button
                    type="button"
                    class="control-mode-chip"
                    :class="{ 'is-active': controlViewMode === 'realtime' }"
                    :disabled="!controlCanUseRealtime || controlRealtimeLoading"
                    @click="switchControlViewMode('realtime')"
                  >
                    实时 WebRTC
                  </button>
                  <button
                    type="button"
                    class="control-mode-chip"
                    :class="{ 'is-active': controlViewMode === 'fast' }"
                    @click="switchControlViewMode('fast')"
                  >
                    截图兜底
                  </button>
                  <button type="button" class="control-mode-chip" @click="controlToolsExpanded = !controlToolsExpanded">
                    <el-icon><Operation /></el-icon>
                    {{ controlToolsExpanded ? '收起控制区' : '展开控制区' }}
                  </button>
                  <button type="button" class="control-mode-chip" @click="controlVisible = false">
                    <el-icon><Close /></el-icon>
                  </button>
                </div>
              </div>

              <div class="control-preview-stage">
                <div class="control-stage-surface">
                  <div class="control-preview-screen control-phone-screen" :style="controlScreenStyle">
                    <div ref="controlScreenRef" class="control-phone-viewport">
                      <iframe
                        v-if="controlShowsRealtime"
                        :src="controlPlayerUrl"
                        class="drawer-preview-frame"
                        allow="autoplay; camera; microphone; fullscreen"
                      ></iframe>
                      <img
                        v-else-if="currentSession?.screenshot"
                        :src="currentSession.screenshot"
                        class="drawer-preview-image"
                      />
                      <div v-else class="drawer-preview-placeholder drawer-preview-placeholder--inline">
                        <div class="placeholder-name">
                          {{ activeDevice.display_name || activeDevice.device_name }}
                        </div>
                        <p>{{ controlStatusLabel }}</p>
                        <el-button
                          type="primary"
                          :disabled="!canPreviewDevice(activeDevice)"
                          @click="switchControlViewMode(controlCanUseRealtime ? 'realtime' : 'fast')"
                        >
                          {{ canPreviewDevice(activeDevice) ? '建立实时画面' : '当前设备不可投屏' }}
                        </el-button>
                      </div>
                    </div>
                    <div
                      v-if="currentSession"
                      class="control-touch-layer"
                      @pointerdown="handleControlPointerDown"
                      @pointermove="handleControlPointerMove"
                      @pointerup="handleControlPointerUp"
                      @pointercancel="handleControlPointerCancel"
                      @lostpointercapture="handleControlPointerCancel"
                    >
                      <span
                        v-if="controlTouchMarker"
                        class="control-touch-marker"
                        :style="{
                          left: `${controlTouchMarker.left}%`,
                          top: `${controlTouchMarker.top}%`
                        }"
                      ></span>
                    </div>
                  </div>
                </div>
              </div>

              <div class="control-bottom-dock">
                <div class="control-bottom-copy">
                  <span>实时控制</span>
                  <strong>{{ controlStatusLabel }}</strong>
                </div>
                <div class="control-bottom-actions">
                  <button type="button" class="control-round-button" @click="sendKeyEvent(4)">
                    <el-icon><Back /></el-icon>
                    返回
                  </button>
                  <button type="button" class="control-round-button" @click="sendKeyEvent(3)">
                    <el-icon><House /></el-icon>
                    Home
                  </button>
                  <button type="button" class="control-icon-button" @click="refreshCurrentPreview" title="刷新画面">
                    <el-icon><Refresh /></el-icon>
                  </button>
                  <button
                    v-if="currentSession && isRealtimeSession(currentSession)"
                    type="button"
                    class="control-icon-button"
                    @click="openExternalPlayer(currentSession)"
                    title="新窗打开"
                  >
                    <el-icon><FullScreen /></el-icon>
                  </button>
                </div>
              </div>
            </div>
          </section>

          <aside v-show="controlToolsExpanded" class="control-side-panel">
            <section class="detail-card">
              <div class="detail-card-title">快捷控制</div>
              <div class="quick-action-grid">
                <el-button @click="sendKeyEvent(3)">Home</el-button>
                <el-button @click="sendKeyEvent(4)">Back</el-button>
                <el-button @click="sendKeyEvent(82)">Menu</el-button>
                <el-button @click="sendKeyEvent(187)">任务视图</el-button>
                <el-button @click="sendQuickSwipe('up')">上滑</el-button>
                <el-button @click="sendQuickSwipe('down')">下滑</el-button>
                <el-button @click="sendQuickSwipe('left')">左滑</el-button>
                <el-button @click="sendQuickSwipe('right')">右滑</el-button>
              </div>

              <el-input
                v-model="controlInput"
                placeholder="向当前云机发送文本"
                @keyup.enter="sendText"
              >
                <template #append>
                  <el-button @click="sendText">发送</el-button>
                </template>
              </el-input>

              <div class="detail-actions">
                <el-button
                  v-if="currentSession?.stream_type === 'screenshot'"
                  plain
                  @click="refreshCurrentPreview"
                >
                  刷新截图
                </el-button>
                <el-button
                  v-if="currentSession && isRealtimeSession(currentSession)"
                  plain
                  @click="copyPlayerUrl(currentSession)"
                >
                  复制链接
                </el-button>
              </div>

              <div class="hotkey-note">
                快捷键：H Home / B 返回 / M 菜单 / T 任务 / R 刷新 / ↑↓←→ 滑动 / [ ] 切换云机
              </div>
            </section>

            <section class="detail-card">
              <div class="detail-card-title">资料修改</div>
              <el-input
                v-model="profileNickname"
                placeholder="输入新昵称；留空则不改昵称"
                clearable
              />
              <div class="profile-upload-row">
                <input
                  ref="profileFileInputRef"
                  type="file"
                  accept="image/*"
                  class="profile-file-input"
                  @change="handleProfileFileChange"
                />
                <el-button @click="triggerProfileFileSelect">选择头像</el-button>
                <el-button v-if="profileAvatarFile" plain @click="clearProfileAvatar">清空头像</el-button>
              </div>
              <div v-if="profileAvatarFileName" class="info-note">已选头像：{{ profileAvatarFileName }}</div>
              <img v-if="profileAvatarPreviewUrl" :src="profileAvatarPreviewUrl" class="profile-inline-preview" />
              <div class="detail-actions">
                <el-button
                  type="primary"
                  :loading="profileSubmitting"
                  :disabled="!activeDevice || (!profileNickname.trim() && !profileAvatarFile)"
                  @click="submitProfileUpdate"
                >
                  保存资料
                </el-button>
                <el-button
                  v-if="profileLastResult?.screenshot_url"
                  plain
                  @click="openProfileResultScreenshot"
                >
                  打开结果截图
                </el-button>
              </div>
            </section>

            <section class="detail-card">
              <div class="detail-card-title">笔记发布</div>
              <div class="info-note">
                使用当前已经验证成功的预设图文模板，直接在云机内发布小红书笔记；
                发布成功后会自动进入“我”页复制笔记链接，并把链接回传到网站。
              </div>
              <div class="detail-actions">
                <el-button
                  type="primary"
                  :loading="notePublishLoading"
                  :disabled="!activeDevice?.is_running"
                  @click="publishCurrentDeviceNote"
                >
                  直接发布
                </el-button>
                <el-button
                  :loading="noteLinkLoading"
                  :disabled="!activeDevice?.is_running"
                  @click="fetchCurrentDeviceNoteLink"
                >
                  获取最近链接
                </el-button>
                <el-button
                  v-if="activeNotePublishResult?.note_link"
                  plain
                  @click="copyCurrentNoteLink"
                >
                  复制笔记链接
                </el-button>
              </div>

              <div v-if="activeNotePublishResult" class="publish-result-card">
                <div class="publish-result-head">
                  <span class="publish-result-label">最近结果</span>
                  <span class="publish-result-mode">
                    {{ activeNotePublishResult.mode === 'get-link' ? '仅取链接' : '直接发布' }}
                  </span>
                </div>
                <div class="publish-result-status">
                  {{ activeNotePublishResult.message || (activeNotePublishResult.note_link ? '执行成功' : '执行完成') }}
                </div>
                <a
                  v-if="activeNotePublishResult.note_link"
                  :href="activeNotePublishResult.note_link"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="publish-result-link"
                >
                  {{ activeNotePublishResult.note_link }}
                </a>
                <div v-if="activeNotePublishResult.outdir" class="publish-result-meta">
                  运行目录：{{ activeNotePublishResult.outdir }}
                </div>
              </div>
            </section>

            <section class="detail-card">
              <div class="detail-card-title">设备详情</div>
              <el-descriptions :column="1" border size="small">
                <el-descriptions-item label="席位">
                  {{ activeDevice.slot_label }}
                </el-descriptions-item>
                <el-descriptions-item label="主名称">
                  {{ activeDevice.display_name || '--' }}
                </el-descriptions-item>
                <el-descriptions-item label="副名称">
                  {{ activeDevice.display_subtitle || '--' }}
                </el-descriptions-item>
                <el-descriptions-item label="编号">
                  {{ activeDevice.managed_device_id || activeDevice.device_id || '--' }}
                </el-descriptions-item>
                <el-descriptions-item label="状态">
                  {{ getDeviceStatusMeta(activeDevice.status).label }}
                </el-descriptions-item>
                <el-descriptions-item label="来源">
                  {{ activeDevice.source_label }}
                </el-descriptions-item>
                <el-descriptions-item label="接入地址">
                  {{ activeDevice.ip_address || '--' }}
                </el-descriptions-item>
                <el-descriptions-item label="运行地址">
                  {{ activeDevice.runtime_ip_address || '--' }}
                </el-descriptions-item>
                <el-descriptions-item label="账号">
                  {{ activeDevice.current_account_name || '未绑定账号' }}
                </el-descriptions-item>
                <el-descriptions-item label="小红书号">
                  {{ activeDevice.current_account_uid || '--' }}
                </el-descriptions-item>
                <el-descriptions-item label="别名">
                  {{ formatAliasList(activeDevice.alias_names) }}
                </el-descriptions-item>
                <el-descriptions-item label="最近心跳">
                  {{ formatDateTime(activeDevice.last_heartbeat) }}
                </el-descriptions-item>
              </el-descriptions>
            </section>

            <section class="detail-card">
              <div class="detail-card-title">当前说明</div>
              <div class="info-note">{{ activeDevice.recognition_label }}</div>
              <div class="info-note">
                {{
                  activeDevice.api_version === 'v3'
                    ? '当前设备支持 实时模式投屏。'
                    : '当前设备只支持截图模式。'
                }}
              </div>
              <div v-if="currentSession?.webrtc" class="info-note">
                实时端口 {{ currentSession.webrtc.tcp_port }}
                {{ currentSession.webrtc.udp_port }}
              </div>
            </section>
          </aside>
        </div>
      </template>
    </el-drawer>

    <el-dialog v-model="xhsRestoreDialogVisible" title="恢复小红书备份" width="680px" destroy-on-close>
      <div v-if="xhsRestoreTargetCloud" class="xhs-restore-dialog">
        <el-descriptions :column="2" border>
          <el-descriptions-item label="目标云机">{{ getSlotCloudPrimaryLabel(xhsRestoreTargetCloud) }}</el-descriptions-item>
          <el-descriptions-item label="固定流程">strict clone / 清空后恢复 / 恢复后启动</el-descriptions-item>
        </el-descriptions>

        <el-alert
          title="恢复会覆盖目标云机当前小红书应用数据，请确认已选对目标云机和备份包。"
          type="warning"
          :closable="false"
          show-icon
        />

        <el-select
          v-model="xhsRestoreSelectedKey"
          class="xhs-restore-select"
          filterable
          placeholder="选择一个成功的小红书备份包"
        >
          <el-option
            v-for="option in xhsRestoreBackupOptions"
            :key="option.key"
            :label="option.label"
            :value="option.key"
          />
        </el-select>

        <div v-if="xhsRestoreSelectedOption" class="xhs-restore-picked">
          <div>
            <span>来源云机</span>
            <strong>{{ xhsRestoreSelectedOption.item.cloud_name || '--' }}</strong>
          </div>
          <div>
            <span>账号</span>
            <strong>{{ xhsRestoreSelectedOption.item.account_display || snapshotSubLabel(xhsRestoreSelectedOption.item.source_xhs_snapshot) }}</strong>
          </div>
          <div>
            <span>备份包</span>
            <strong>{{ xhsRestoreSelectedOption.item.artifact_name }}</strong>
          </div>
          <div>
            <span>备份耗时</span>
            <strong>{{ formatDurationSeconds(xhsRestoreSelectedOption.item.duration_seconds) }}</strong>
          </div>
        </div>
      </div>

      <template #footer>
        <div class="xhs-restore-dialog__footer">
          <el-button @click="xhsRestoreDialogVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="xhsRestoreSubmitting"
            :disabled="!xhsRestoreSelectedOption"
            @click="submitSlotXhsRestore"
          >
            开始恢复
          </el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Aim,
  Back,
  Close,
  FullScreen,
  House,
  Iphone,
  Monitor,
  Operation,
  Refresh
} from '@element-plus/icons-vue'
import axios from 'axios'
import {
  createXhsAppBackupJob,
  createXhsAppRestoreJob,
  emitAccountsRefreshEvent,
  fetchCloudInstances,
  normalizeBusinessDisplayName,
  fetchDeviceXhsNoteLink,
  fetchDeviceInventory,
  fetchXhsAppBackupJobs,
  fetchXhsAppRestoreJobs,
  fetchSlotTopology,
  formatDateTime,
  getBackupStatusMeta,
  getDeviceStatusMeta,
  getRestoreStatusMeta,
  normalizeXhsAppBackupJob,
  normalizeApiErrorMessage,
  normalizeXhsAppRestoreJob,
  publishDeviceXhsNote,
  recognizeDeviceInstances,
  runCloudInstanceLifecycleAction,
  updateDeviceXhsProfile
} from '../data/controlCenter'

const router = useRouter()

const sidebarKeyword = ref('')
const deviceScope = ref('all')
const streamMode = ref('screenshot')
const streamQuality = ref('high')
const gridRows = ref(5)
const gridColumnOptions = [
  { value: 'auto', label: '自适应' },
  { value: 1, label: '1 列' },
  { value: 2, label: '2 列' },
  { value: 3, label: '3 列' },
  { value: 4, label: '4 列' },
  { value: 5, label: '5 列' },
  { value: 6, label: '6 列' },
  { value: 7, label: '7 列' }
]
const searchKeyword = ref('')
const statusFilter = ref('all')
const selectedHostKey = ref('')
const selectedDevices = ref([])
const activeDeviceId = ref(null)
const controlVisible = ref(false)
const controlViewMode = ref('fast')
const controlRealtimeLoading = ref(false)
const controlToolsExpanded = ref(true)
const controlInput = ref('')
const profileNickname = ref('')
const profileAvatarFile = ref(null)
const profileAvatarFileName = ref('')
const profileAvatarPreviewUrl = ref('')
const profileSubmitting = ref(false)
const profileLastResult = ref(null)
const profileFileInputRef = ref(null)
const notePublishLoading = ref(false)
const noteLinkLoading = ref(false)
const notePublishResults = ref({})
const toolbarExpanded = ref(false)
const slotManagementExpanded = ref(false)
const wallPageRef = ref(null)
const isWallFullscreen = ref(false)
const dataSource = ref('api')
const inventoryRefreshing = ref(false)
const inventoryErrorText = ref('')
const inventorySyncTime = ref('')
const autoConnectingDeviceId = ref(null)
const controlScreenRef = ref(null)
const slotGridWrapRef = ref(null)
const controlTouchMarker = ref(null)
const deviceRecords = ref([])
const streamingSessions = ref([])
const slotGridWrapWidth = ref(0)
const slotGridWrapHeight = ref(0)
const slotTopology = ref([])
const cloudInstances = ref([])
const xhsAppBackupJobs = ref([])
const xhsAppRestoreJobs = ref([])
const slotTopologyLoading = ref(false)
const slotTopologyErrorText = ref('')
const slotTopologySyncTime = ref('')
const selectedCloudInstanceIds = ref({})
const slotLifecycleLoading = ref({})
const slotXhsBackupLoading = ref({})
const slotXhsRestoreLoading = ref({})
const xhsRestoreDialogVisible = ref(false)
const xhsRestoreSubmitting = ref(false)
const xhsRestoreTargetCloud = ref(null)
const xhsRestoreSelectedKey = ref('')
let inventoryTimer = null
let backupSocket = null
let backupHeartbeatTimer = null
let backupReconnectTimer = null
let manualBackupSocketClose = false
let screenshotTimer = null
let controlGesture = null
let autoPreviewTimer = null
let autoPreviewForce = false
let controlMoveTimer = null
let controlMovePoint = null
let controlMarkerTimer = null
let controlPreviewRefreshTimer = null
let controlPreviewSettleTimer = null
let controlTouchQueue = []
let controlTouchSending = false
let controlTouchLastErrorAt = 0
let controlTouchLastErrorMessage = ''
let controlRequestQueue = Promise.resolve()
let slotGridResizeObserver = null
let controlOpenTaskToken = 0
const autoPreviewPendingIds = new Set()

const DEFAULT_CONTROL_SIZES = {
  v2: { width: 720, height: 1280 },
  v3: { width: 1080, height: 2340 }
}

const INVENTORY_POLL_INTERVAL = 15000
const SCREENSHOT_POLL_INTERVAL = 1200
const CONTROL_REFRESH_DELAY = 90
const CONTROL_REFRESH_SETTLE_DELAY = 320
const CONTROL_MOVE_THROTTLE = 28

const resolveDeviceActionId = (device) => {
  const candidate = Number(device?.actionable_id ?? device?.runtime_id ?? device?.id)
  return Number.isFinite(candidate) && candidate > 0 ? candidate : null
}

const resolveSessionUiId = (session) => session?.ui_device_id ?? session?.device_id ?? null

const resolveSessionActionId = (session) => {
  const candidate = Number(session?.action_device_id ?? session?.device_id)
  return Number.isFinite(candidate) && candidate > 0 ? candidate : null
}

const resolveControlActionId = () => {
  return resolveSessionActionId(currentSession.value) || resolveDeviceActionId(activeDevice.value)
}

const isSessionCoolingDown = (session) => Boolean(session?.preview_retry_at && Date.now() < session.preview_retry_at)

const recognizedDevices = computed(() => recognizeDeviceInstances(deviceRecords.value))

const inferSlotIndex = (device, fallbackIndex) => {
  const explicit = Number(device?.target_index ?? device?.slot_index)
  if (Number.isFinite(explicit) && explicit > 0) {
    return explicit
  }
  const port = Number(device.port)
  if (device.api_version === 'v3' && Number.isFinite(port) && port >= 30001 && port % 100 === 1) {
    return Math.floor((port - 30001) / 100) + 1
  }
  return fallbackIndex + 1
}

const searchableFields = (device = {}) => {
  return [
    device.slot_label,
    device.display_name,
    device.display_subtitle,
    device.device_name,
    device.managed_device_id,
    device.device_id,
    device.current_account_name,
    device.current_account_uid,
    device.ip_address,
    device.runtime_ip_address,
    device.host_label,
    ...(device.alias_names || [])
  ]
}

const matchesDeviceKeyword = (device, keyword) => {
  const normalized = String(keyword || '').trim().toLowerCase()
  if (!normalized) {
    return true
  }

  return searchableFields(device).some((field) => String(field || '').toLowerCase().includes(normalized))
}

const hasPreviewEndpoint = (device) => Boolean(device?.port && (device?.runtime_ip_address || device?.ip_address))

const boardDevices = computed(() => {
  const groups = new Map()

  recognizedDevices.value.forEach((device) => {
    const hostKey = device.runtime_ip_address || device.ip_address || '未识别主机'
    const next = groups.get(hostKey) || []
    next.push(device)
    groups.set(hostKey, next)
  })

  return [...groups.entries()].flatMap(([hostKey, items]) => {
    const sorted = [...items].sort((left, right) => {
      const leftPort = Number(left.port ?? Number.MAX_SAFE_INTEGER)
      const rightPort = Number(right.port ?? Number.MAX_SAFE_INTEGER)
      return leftPort - rightPort
    })

    return sorted.map((device, index) => {
      const slotIndex = inferSlotIndex(device, index)
      return {
        ...device,
        host_key: hostKey,
        host_label: hostKey,
        slot_index: slotIndex,
        slot_label: `席位 ${slotIndex}`
      }
    })
  })
})

const runningBoardDevices = computed(() => {
  return boardDevices.value.filter((device) => device.is_running && hasPreviewEndpoint(device))
})

const hiddenStoppedCount = computed(() => {
  return boardDevices.value.filter((device) => !device.is_running || !hasPreviewEndpoint(device)).length
})

const hostSummaries = computed(() => {
  const map = new Map()

  runningBoardDevices.value.forEach((device) => {
    const current = map.get(device.host_key) || {
      key: device.host_key,
      label: device.host_label,
      total: 0,
      running: 0,
      managed: 0,
      discovered: 0
    }
    current.total += 1
    current.running += device.is_running ? 1 : 0
    current.managed += device.is_managed ? 1 : 0
    current.discovered += device.is_discovered ? 1 : 0
    map.set(device.host_key, current)
  })

  return [...map.values()].sort((left, right) => {
    if (right.running !== left.running) {
      return right.running - left.running
    }
    return String(left.label).localeCompare(String(right.label), 'zh-CN')
  })
})

const selectedHost = computed(() => {
  return hostSummaries.value.find((item) => item.key === selectedHostKey.value) || null
})

const currentHostDevices = computed(() => {
  return runningBoardDevices.value.filter((item) => item.host_key === selectedHostKey.value)
})

const visibleHostDevices = computed(() => {
  return currentHostDevices.value.filter((item) => {
    const matchesStatus =
      statusFilter.value === 'all' ||
      (statusFilter.value === 'streaming' && !!deviceSession(item.id)) ||
      (statusFilter.value === 'idle' && !deviceSession(item.id)) ||
      (statusFilter.value === 'managed' && item.is_managed)

    return matchesStatus && matchesDeviceKeyword(item, searchKeyword.value)
  })
})

const normalizeSlotIndex = (slot) => {
  const value = Number(slot?.target_index ?? slot?.slot_index ?? slot?.index_num)
  return Number.isFinite(value) && value > 0 ? value : null
}

const slotManagementHostKey = computed(() => {
  if (selectedHostKey.value) {
    return selectedHostKey.value
  }
  const topologyHost = slotTopology.value.find((item) => String(item?.host_ip || '').trim())?.host_ip
  return topologyHost || ''
})

const slotManagementHostLabel = computed(() => {
  return selectedHost.value?.label || slotManagementHostKey.value || '当前主机'
})

const slotSelectionKey = (slot) => {
  return slot?.id != null ? `slot-${slot.id}` : `virtual-${normalizeSlotIndex(slot) || 'na'}`
}

const cloudInstanceGroups = computed(() => {
  const groups = new Map()
  cloudInstances.value.forEach((item) => {
    const slotId = Number(item?.slot_id)
    if (!Number.isFinite(slotId)) {
      return
    }
    const current = groups.get(slotId) || []
    current.push(item)
    groups.set(slotId, current)
  })

  groups.forEach((items, slotId) => {
    groups.set(slotId, [...items].sort((left, right) => {
      const runningDiff = Number(Boolean(right?.is_running)) - Number(Boolean(left?.is_running))
      if (runningDiff !== 0) {
        return runningDiff
      }
      return String(left?.cloud_name || '').localeCompare(String(right?.cloud_name || ''), 'zh-CN')
    }))
  })

  return groups
})

const actualSlots = computed(() => {
  const hostKey = String(slotManagementHostKey.value || '').trim()
  const source = hostKey
    ? slotTopology.value.filter((slot) => String(slot?.host_ip || '').trim() === hostKey)
    : slotTopology.value

  return [...source].sort((left, right) => {
    const leftIndex = normalizeSlotIndex(left) || Number.MAX_SAFE_INTEGER
    const rightIndex = normalizeSlotIndex(right) || Number.MAX_SAFE_INTEGER
    return leftIndex - rightIndex
  })
})

const makeVirtualSlot = (index) => ({
  id: null,
  slot_name: `实例 ${index}`,
  index_num: index,
  enabled: true,
  is_virtual: true,
  active_cloud_instance_id: null,
  active_cloud: null,
  current_account: null,
  active_device: null
})

const visibleInstanceSlots = computed(() => {
  const byIndex = new Map(actualSlots.value.map((slot) => [normalizeSlotIndex(slot), slot]))
  const maxIndex = Math.max(7, ...actualSlots.value.map((slot) => normalizeSlotIndex(slot) || 0))
  return Array.from({ length: maxIndex }, (_, offset) => {
    const index = offset + 1
    return byIndex.get(index) || makeVirtualSlot(index)
  })
})

const findDeviceForSlot = (slot) => {
  const slotIndex = normalizeSlotIndex(slot)
  if (!slotIndex) {
    return null
  }

  const selectedCloud = getSelectedSlotCloud(slot)
  const candidateDeviceIds = [
    selectedCloud?.local_device?.id,
    slot?.active_device?.id,
    slot?.active_cloud?.local_device_id
  ]
    .map((value) => Number(value))
    .filter((value) => Number.isFinite(value) && value > 0)

  if (candidateDeviceIds.length) {
    const byDeviceId = currentHostDevices.value.find((device) => candidateDeviceIds.includes(Number(device.id)))
    if (byDeviceId) {
      return byDeviceId
    }
  }

  const candidatePorts = [
    selectedCloud?.api_port,
    slot?.active_device?.port,
    slot?.active_cloud?.api_port
  ]
    .map((value) => Number(value))
    .filter((value) => Number.isFinite(value) && value > 0)

  if (candidatePorts.length) {
    const byPort = currentHostDevices.value.find((device) => candidatePorts.includes(Number(device.port)))
    if (byPort) {
      return byPort
    }
  }

  return currentHostDevices.value.find((device) => Number(device.slot_index) === slotIndex) || null
}

const wallDisplayDevices = computed(() => {
  const results = []

  visibleInstanceSlots.value.forEach((slot) => {
    const matchedDevice = findDeviceForSlot(slot)
    if (matchedDevice) {
      const slotIndex = normalizeSlotIndex(slot) || matchedDevice.slot_index
      const normalizedDevice = {
        ...matchedDevice,
        slot_index: slotIndex,
        slot_label: `席位 ${slotIndex}`
      }

      const matchesStatus =
        statusFilter.value === 'all' ||
        (statusFilter.value === 'streaming' && !!deviceSession(normalizedDevice.id)) ||
        (statusFilter.value === 'idle' && !deviceSession(normalizedDevice.id)) ||
        (statusFilter.value === 'managed' && normalizedDevice.is_managed)

      if (matchesStatus && matchesDeviceKeyword(normalizedDevice, searchKeyword.value)) {
        results.push(normalizedDevice)
      }
    }
  })

  return results
})

const wallMissingSlotIndexes = computed(() => {
  if (statusFilter.value !== 'all' || String(searchKeyword.value || '').trim()) {
    return []
  }

  return visibleInstanceSlots.value
    .filter((slot) => !findDeviceForSlot(slot))
    .map((slot) => normalizeSlotIndex(slot))
    .filter((slotIndex) => Number.isFinite(slotIndex) && slotIndex > 0)
})

const instanceSlotsLoadedCount = computed(() => {
  return visibleInstanceSlots.value.filter((slot) => !slot.is_virtual).length
})

const slotManagementMappedCount = computed(() => {
  return visibleInstanceSlots.value.filter((slot) => !!getSelectedSlotCloud(slot)).length
})

const slotManagementRunningCount = computed(() => {
  return visibleInstanceSlots.value.filter((slot) => Boolean(getSelectedSlotCloud(slot)?.is_running)).length
})

const slotManagementUnboundCount = computed(() => {
  return visibleInstanceSlots.value.filter((slot) => {
    const selectedCloud = getSelectedSlotCloud(slot)
    return Boolean(selectedCloud && !selectedCloud.local_device?.device_name)
  }).length
})

const slotGridGap = computed(() => {
  const selected = requestedGridColumns.value || wallDisplayDevices.value.length
  if (selected >= 6) {
    return 4
  }
  if (selected >= 4) {
    return 6
  }
  return 8
})

const wallPreviewAspectRatio = (columns = 1) => {
  if (columns >= 6) {
    return 0.58
  }
  if (columns >= 5) {
    return 0.62
  }
  if (columns >= 4) {
    return 0.66
  }
  if (columns >= 3) {
    return 0.7
  }
  return 0.62
}

const wallCardChromeHeight = (columns = 1) => {
  return columns >= 4 ? 0 : 4
}

const resolveGridLayoutForColumns = (columnsCandidate) => {
  const count = Math.max(wallDisplayDevices.value.length, 1)
  const columns = Math.max(1, Math.min(Number(columnsCandidate) || 1, count))
  const rows = Math.max(1, Math.ceil(count / columns))
  const gap = slotGridGap.value
  const containerWidth = Math.max(Number(slotGridWrapWidth.value) || 0, 0)
  const containerHeight = Math.max(Number(slotGridWrapHeight.value) || 0, 0)
  const previewAspect = wallPreviewAspectRatio(columns)
  const chromeHeight = wallCardChromeHeight(columns)
  const widthByWidth = containerWidth
    ? Math.max(120, (containerWidth - gap * Math.max(columns - 1, 0)) / columns)
    : columns >= 6
      ? 168
      : columns >= 4
        ? 212
        : 280

  if (requestedGridColumns.value || !containerHeight) {
    const previewHeight = widthByWidth / previewAspect
    return {
      columns,
      rows,
      cardWidth: widthByWidth,
      previewHeight,
      chromeHeight,
      area: widthByWidth * previewHeight
    }
  }

  const maxCardHeightByHeight = Math.max(144, (containerHeight - gap * Math.max(rows - 1, 0)) / rows)
  const widthByHeight = Math.max(120, (maxCardHeightByHeight - chromeHeight) * previewAspect)
  const cardWidth = Math.max(120, Math.min(widthByWidth, widthByHeight))
  const previewHeight = cardWidth / previewAspect

  return {
    columns,
    rows,
    cardWidth,
    previewHeight,
    chromeHeight,
    area: cardWidth * previewHeight
  }
}

const resolveAutoGridLayout = () => {
  const count = Math.max(wallDisplayDevices.value.length, 1)
  let bestLayout = resolveGridLayoutForColumns(1)

  for (let columns = 2; columns <= count; columns += 1) {
    const candidate = resolveGridLayoutForColumns(columns)
    if (candidate.area > bestLayout.area) {
      bestLayout = candidate
    }
  }

  return bestLayout
}

const slotGridLayout = computed(() => {
  if (requestedGridColumns.value) {
    return resolveGridLayoutForColumns(requestedGridColumns.value)
  }
  return resolveAutoGridLayout()
})

const slotGridColumns = computed(() => {
  return Math.max(Number(slotGridLayout.value?.columns) || 1, 1)
})

const slotGridStyle = computed(() => {
  const columns = Math.max(Number(slotGridLayout.value?.columns) || 1, 1)
  const cardWidth = Math.max(Math.floor(Number(slotGridLayout.value?.cardWidth) || 0), 120)
  return {
    '--slot-grid-columns': `repeat(${columns}, minmax(0, 1fr))`,
    gridTemplateColumns: `repeat(${columns}, minmax(0, ${cardWidth}px))`,
    gap: `${slotGridGap.value}px`,
    justifyContent: 'center'
  }
})

const currentGridLabel = computed(() => {
  if (!requestedGridColumns.value) {
    return `自适应 · ${slotGridColumns.value} 列`
  }
  return `${requestedGridColumns.value} 列`
})

const wallDensityMode = computed(() => {
  if (slotGridColumns.value >= 5) {
    return 'dense'
  }
  if (slotGridColumns.value === 4) {
    return 'compact'
  }
  return 'comfortable'
})

const streamQualityOptions = computed(() => {
  if (streamMode.value === 'webrtc') {
    return [
      { label: '最优（默认）', value: 'high' },
      { label: '流畅', value: 'low' }
    ]
  }

  return [
    { label: '最优（默认）', value: 'high' },
    { label: '标准', value: 'medium' },
    { label: '流畅', value: 'low' }
  ]
})

const filteredHostSummaries = computed(() => {
  const keyword = String(sidebarKeyword.value || '').trim().toLowerCase()
  if (!keyword) {
    return hostSummaries.value
  }

  return hostSummaries.value.filter((host) => {
    if (String(host.label || '').toLowerCase().includes(keyword)) {
      return true
    }

    return runningBoardDevices.value.some((device) => {
      return device.host_key === host.key && matchesDeviceKeyword(device, keyword)
    })
  })
})

const inventoryStats = computed(() => {
  return {
    total: runningBoardDevices.value.length,
    running: runningBoardDevices.value.length,
    stopped: hiddenStoppedCount.value,
    managed: runningBoardDevices.value.filter((item) => item.is_managed).length
  }
})

const sessionMap = computed(() => {
  return new Map(streamingSessions.value.map((item) => [resolveSessionUiId(item), item]))
})

const activeStreamCount = computed(() => streamingSessions.value.length)

const currentHostStats = computed(() => {
  const devices = currentHostDevices.value
  const hostSessions = devices
    .map((item) => deviceSession(item.id))
    .filter(Boolean)

  return {
    total: devices.length,
    running: devices.filter((item) => item.is_running).length,
    managed: devices.filter((item) => item.is_managed).length,
    selectable: devices.filter((item) => canPreviewDevice(item)).length,
    activeStreams: hostSessions.length,
    healthyStreams: hostSessions.filter((session) => {
      return !session.stream_error && !(session.preview_error && !session.screenshot)
    }).length,
    failedStreams: hostSessions.filter((session) => {
      return Boolean(session.stream_error || (session.preview_error && !session.screenshot))
    }).length
  }
})

const normalizeProgress = (value) => Math.max(0, Math.min(100, Math.round(Number(value || 0) || 0)))

const sortJobs = (jobs = []) => [...jobs].sort((left, right) => String(right.created_at || '').localeCompare(String(left.created_at || '')))

const isActiveJobStatus = (status) => ['queued', 'running'].includes(String(status || '').toLowerCase())

const formatDurationSeconds = (value) => {
  const seconds = Number(value || 0)
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return '--'
  }
  if (seconds < 60) {
    return `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`
  }
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  return `${minutes} 分 ${rest} 秒`
}

const snapshotSubLabel = (snapshot = {}) => {
  if (!snapshot || snapshot.status === 'skipped') return '未提取到账号摘要'
  const display = String(snapshot.account_display || '').trim()
  if (display) return display
  const owner = snapshot.owner_profile || {}
  const fields = [owner.owner_name, owner.owner_red_id || owner.owner_user_id].filter(Boolean)
  if (fields.length) return fields.join(' / ')
  if (snapshot.warnings?.length) return snapshot.warnings[0]
  return snapshot.artifact_name || '--'
}

const successfulXhsAppBackupItems = computed(() => {
  return xhsAppBackupJobs.value
    .flatMap((job) => {
      return (job.items || [])
        .filter((item) => item.status === 'success' && item.artifact_name)
        .map((item) => ({ job, item }))
    })
    .sort((left, right) => String(right.item.finished_at || right.job.created_at || '').localeCompare(String(left.item.finished_at || left.job.created_at || '')))
})

const xhsRestoreBackupOptions = computed(() => {
  return successfulXhsAppBackupItems.value.map(({ job, item }) => {
    const account = item.account_display || snapshotSubLabel(item.source_xhs_snapshot)
    const duration = formatDurationSeconds(item.duration_seconds)
    const label = [
      account || item.cloud_name || '小红书备份',
      item.cloud_name,
      formatDateTime(item.finished_at || job.created_at, 'MM-DD HH:mm'),
      duration !== '--' ? duration : ''
    ].filter(Boolean).join(' · ')
    return {
      key: `${job.job_id}::${item.artifact_name}`,
      label,
      job,
      item
    }
  })
})

const xhsRestoreSelectedOption = computed(() => {
  return xhsRestoreBackupOptions.value.find((item) => item.key === xhsRestoreSelectedKey.value) || null
})

const recognitionDescription = computed(() => {
  if (deviceScope.value === 'managed') {
    return `仅展示已纳管设备，隐藏 ${hiddenStoppedCount.value} 台未接入实例`
  }
  return `自动隐藏 ${hiddenStoppedCount.value} 台未运行或未接入实例`
})

const getSlotCloudOptions = (slot) => {
  const slotId = Number(slot?.id)
  if (!Number.isFinite(slotId)) {
    return []
  }
  return cloudInstanceGroups.value.get(slotId) || []
}

const getSelectedSlotCloudId = (slot) => {
  const key = slotSelectionKey(slot)
  return selectedCloudInstanceIds.value[key] ?? null
}

const getSelectedSlotCloud = (slot) => {
  const selectedId = Number(getSelectedSlotCloudId(slot))
  if (!Number.isFinite(selectedId)) {
    return null
  }
  return getSlotCloudOptions(slot).find((item) => Number(item.id) === selectedId) || null
}

const getSlotLifecycleKey = (slot, instance, action) => {
  return `${slotSelectionKey(slot)}:${Number(instance?.id) || 'none'}:${action}`
}

const cloudInstanceStatusLabel = (instance) => {
  if (!instance) {
    return '未选择'
  }
  if (instance.is_running) {
    return '运行中'
  }
  const status = String(instance.status || '').trim()
  if (!status) {
    return '已停止'
  }
  const map = {
    running: '运行中',
    online: '运行中',
    busy: '忙碌中',
    stopped: '已停止',
    offline: '已停止',
    exited: '已停止',
    created: '未启动'
  }
  return map[status.toLowerCase()] || status
}

const normalizeDisplayToken = (value) => {
  return String(value || '').trim().toLowerCase()
}

const dedupeDisplayParts = (parts = []) => {
  const seen = new Set()
  return parts
    .map((item) => String(item || '').trim())
    .filter((item) => {
      if (!item) {
        return false
      }
      const key = normalizeDisplayToken(item)
      if (seen.has(key)) {
        return false
      }
      seen.add(key)
      return true
    })
}

const getSlotCloudPrimaryLabel = (instance) => {
  if (!instance) {
    return '--'
  }
  return normalizeBusinessDisplayName(instance.cloud_name) || `云机 ${instance?.id || '--'}`
}

const getSlotCloudDeviceLabel = (instance, slot) => {
  const candidate = normalizeBusinessDisplayName(instance?.local_device?.device_name || slot?.active_device?.device_name) || ''
  if (!candidate) {
    return '未接入本地设备'
  }

  if (normalizeDisplayToken(candidate) === normalizeDisplayToken(getSlotCloudPrimaryLabel(instance))) {
    return ''
  }

  return candidate
}

const getSlotCloudAccountLabel = (instance, slot) => {
  return (
    normalizeBusinessDisplayName(
      instance?.current_account?.display_name ||
      instance?.current_account?.nickname ||
      slot?.current_account?.display_name ||
      slot?.current_account?.nickname ||
      ''
    ) ||
    '未绑定账号'
  )
}

const getSlotCloudRuntimeLabel = (instance, slot) => {
  return String(instance?.runtime_ip || slot?.active_device?.ip_address || '').trim()
}

const getSlotStatusMeta = (slot) => {
  const selectedCloud = getSelectedSlotCloud(slot)
  if (selectedCloud) {
    return selectedCloud.is_running
      ? { label: '已选运行云机', type: 'success' }
      : { label: cloudInstanceStatusLabel(selectedCloud), type: 'info' }
  }

  if (slot?.active_cloud?.is_running) {
    return { label: '当前运行实例', type: 'success' }
  }

  if (getSlotCloudOptions(slot).length) {
    return { label: `可选 ${getSlotCloudOptions(slot).length} 台`, type: 'warning' }
  }

  return { label: slot?.is_virtual ? '待同步' : '暂无云机', type: 'info' }
}

const formatSlotCloudOptionLabel = (instance) => {
  if (!instance) {
    return '--'
  }

  return dedupeDisplayParts([
    getSlotCloudPrimaryLabel(instance),
    cloudInstanceStatusLabel(instance),
    instance.local_device?.device_name
  ]).join(' · ')
}

const getSlotCloudFlowName = (instance) => String(instance?.cloud_name || '').trim()

const getSlotCloudFlowKey = (instance) => getSlotCloudFlowName(instance) || `cloud-${instance?.id || 'none'}`

const getSlotXhsFlowJob = (slot) => {
  const selectedCloud = getSelectedSlotCloud(slot)
  const cloudName = getSlotCloudFlowName(selectedCloud)
  if (!cloudName) {
    return null
  }

  const restoreJob = xhsAppRestoreJobs.value.find((job) => {
    return job.target_cloud_name === cloudName && isActiveJobStatus(job.status)
  })
  if (restoreJob) {
    return {
      ...restoreJob,
      kind: 'restore',
      label: `恢复 ${restoreJob.stage || ''}`.trim()
    }
  }

  const backupJob = xhsAppBackupJobs.value.find((job) => {
    return (job.requested_cloud_names || []).includes(cloudName) && isActiveJobStatus(job.status)
  })
  if (backupJob) {
    return {
      ...backupJob,
      kind: 'backup',
      label: `备份 ${backupJob.current_cloud_name || cloudName}`.trim()
    }
  }

  return null
}

const isSlotXhsFlowBusy = (slot) => Boolean(getSlotXhsFlowJob(slot))

const activeDevice = computed(() => {
  return runningBoardDevices.value.find((item) => item.id === activeDeviceId.value) || null
})

const visibleControlDeviceIds = computed(() => visibleHostDevices.value.map((item) => item.id))

const activeDevicePosition = computed(() => {
  return visibleControlDeviceIds.value.findIndex((deviceId) => deviceId === activeDeviceId.value)
})

const controlDeviceIndexLabel = computed(() => {
  if (activeDevicePosition.value < 0 || !visibleControlDeviceIds.value.length) {
    return ''
  }
  return `第 ${activeDevicePosition.value + 1} / ${visibleControlDeviceIds.value.length} 台`
})

const requestedGridColumns = computed(() => {
  const value = Number(gridRows.value)
  return Number.isFinite(value) && value > 0 ? value : 0
})

const hasPreviousControlDevice = computed(() => activeDevicePosition.value > 0)
const hasNextControlDevice = computed(() => {
  return activeDevicePosition.value >= 0 && activeDevicePosition.value < visibleControlDeviceIds.value.length - 1
})

const revokeProfilePreview = () => {
  if (profileAvatarPreviewUrl.value) {
    URL.revokeObjectURL(profileAvatarPreviewUrl.value)
    profileAvatarPreviewUrl.value = ''
  }
}

const resetProfileEditor = (device = null) => {
  profileNickname.value = device?.current_account_name || ''
  profileAvatarFile.value = null
  profileAvatarFileName.value = ''
  profileLastResult.value = null
  revokeProfilePreview()
  if (profileFileInputRef.value) {
    profileFileInputRef.value.value = ''
  }
}

const currentSession = computed(() => {
  return sessionMap.value.get(activeDeviceId.value) || null
})

const activeNotePublishResult = computed(() => {
  if (!activeDeviceId.value) {
    return null
  }
  return notePublishResults.value[activeDeviceId.value] || null
})

const controlCanUseRealtime = computed(() => supportsRealtime(activeDevice.value))
const controlShowsRealtime = computed(() => {
  return controlViewMode.value === 'realtime' && isRealtimeSession(currentSession.value)
})
const controlPlayerUrl = computed(() => {
  return buildAbsolutePlayerUrl(currentSession.value?.webrtc?.player_url)
})

const normalizeControlSize = (size, apiVersion = 'v3') => {
  const fallback = apiVersion === 'v3' ? DEFAULT_CONTROL_SIZES.v3 : DEFAULT_CONTROL_SIZES.v2
  const width = Number(size?.width)
  const height = Number(size?.height)

  if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) {
    return { width, height }
  }

  return { ...fallback }
}

const currentControlSize = computed(() => {
  return normalizeControlSize(currentSession.value?.control_size, activeDevice.value?.api_version)
})

const controlScreenStyle = computed(() => {
  return {
    '--control-screen-aspect': `${currentControlSize.value.width} / ${currentControlSize.value.height}`
  }
})

const selectedDeviceSessions = computed(() => {
  return streamingSessions.value.filter((item) => selectedDevices.value.includes(resolveSessionUiId(item)))
})

const selectedStreamableDeviceIds = computed(() => {
  return selectedDevices.value.filter((deviceId) => {
    const device = runningBoardDevices.value.find((item) => item.id === deviceId)
    return device ? canPreviewDevice(device) : false
  })
})

const supportsRealtime = (device) => device?.api_version === 'v3'

const canPreviewDevice = (device) => Boolean(device?.is_running && hasPreviewEndpoint(device))

const resolveStreamTypeForDevice = (device, preferredType = streamMode.value) => {
  if (preferredType === 'webrtc' && !supportsRealtime(device)) {
    return 'screenshot'
  }
  return preferredType
}

const canSelectDevice = (device) => canPreviewDevice(device)

const wallRealtimeLimit = computed(() => {
  if (streamMode.value !== 'webrtc') {
    return 0
  }

  const count = wallDisplayDevices.value.filter((device) => canPreviewDevice(device)).length
  if (count <= 4) {
    return count
  }
  return isWallFullscreen.value ? 5 : 4
})

const wallRealtimeDeviceIds = computed(() => {
  const candidates = wallDisplayDevices.value
    .filter((device) => canPreviewDevice(device))
    .sort((left, right) => {
      const leftActive = left.id === activeDeviceId.value ? 1 : 0
      const rightActive = right.id === activeDeviceId.value ? 1 : 0
      if (leftActive !== rightActive) {
        return rightActive - leftActive
      }
      return Number(left.slot_index || 0) - Number(right.slot_index || 0)
    })

  return new Set(
    candidates
      .slice(0, wallRealtimeLimit.value)
      .map((device) => device.id)
  )
})

const resolveWallStreamTypeForDevice = (device) => {
  const preferredType = resolveStreamTypeForDevice(device)
  if (preferredType !== 'webrtc') {
    return preferredType
  }
  return wallRealtimeDeviceIds.value.has(device.id) ? 'webrtc' : 'screenshot'
}

const handleWallCardClick = (device) => {
  if (!canPreviewDevice(device)) {
    return
  }
  void openControlPanel(device)
}

const isRealtimeSession = (session) => {
  return session?.stream_type === 'webrtc' && session.webrtc?.player_ready && session.webrtc?.player_url
}

const deviceSession = (deviceId) => {
  return sessionMap.value.get(deviceId) || null
}

const getPreviewSession = (device) => {
  if (!device?.is_running) {
    return null
  }
  return deviceSession(device.id)
}

const previewShowsRealtime = (device) => {
  const session = getPreviewSession(device)
  return Boolean(session && isRealtimeSession(session))
}

const getPreviewPlayerUrl = (device) => {
  return buildAbsolutePlayerUrl(getPreviewSession(device)?.webrtc?.player_url)
}

const getPreviewError = (device) => {
  return getPreviewSession(device)?.preview_error || ''
}

const isConnectionRefusedError = (message = '') => {
  return /连接被拒绝|Connection refused|Errno 61/i.test(String(message || ''))
}

const hasDeviceError = (device) => {
  const session = getPreviewSession(device)
  return Boolean(session?.stream_error || (session?.preview_error && !session?.screenshot))
}

const getDisplayStatusMeta = (device) => {
  if (device?.is_slot_placeholder) {
    return {
      label: device.placeholder_status_label || '未运行',
      type: device.placeholder_status_label === '待同步' ? 'warning' : 'info'
    }
  }
  const previewError = getPreviewError(device)
  if (!device?.is_running) {
    return { label: '未运行', type: 'info' }
  }
  if (isConnectionRefusedError(previewError)) {
    return { label: '接口异常', type: 'danger' }
  }
  if (previewError) {
    return { label: '预览异常', type: 'warning' }
  }
  return getDeviceStatusMeta(device.status)
}

const getDevicePreviewSize = (device) => {
  return normalizeControlSize(getPreviewSession(device)?.control_size, device?.api_version)
}

const getDeviceScreenStyle = (device) => {
  const size = getDevicePreviewSize(device)
  const baseRatio = size.width && size.height ? size.width / size.height : 9 / 19.5
  const minRatio = wallDensityMode.value === 'dense'
    ? 0.5
    : wallDensityMode.value === 'compact'
      ? 0.54
      : 0.58
  const previewRatio = Math.max(baseRatio, minRatio)
  return {
    '--slot-screen-aspect': `${Math.round(previewRatio * 1000)} / 1000`,
    '--slot-screen-max-height': 'none'
  }
}

const getWallPrimaryLabel = (device) => {
  const candidates = [
    device.current_account_name,
    device.display_subtitle && !String(device.display_subtitle).includes('端口') ? device.display_subtitle : '',
    device.runtime_device_name,
    device.managed_device_name,
    device.device_name,
    device.display_name
  ]

  return candidates.map((item) => normalizeBusinessDisplayName(item)).find((item) => String(item || '').trim()) || device.slot_label || '未命名云机'
}

const getWallSecondaryLabel = (device) => {
  const parts = [device.api_version === 'v3' ? 'V3' : 'V2']
  if (device.port) {
    parts.push(String(device.port))
  } else if (device.runtime_ip_address || device.ip_address) {
    parts.push(device.runtime_ip_address || device.ip_address)
  }
  return parts.join(' · ')
}

const getStreamState = (device) => {
  const session = deviceSession(device.id)

  if (autoConnectingDeviceId.value === device.id) {
    return { label: '连接中', tone: 'warning' }
  }

  if (session?.stream_error) {
    return {
      label: isConnectionRefusedError(session.stream_error) ? '接口异常' : '异常',
      tone: 'danger'
    }
  }

  if (session?.preview_error && !session?.screenshot) {
    return {
      label: isConnectionRefusedError(session.preview_error) ? '接口异常' : '预览异常',
      tone: 'danger'
    }
  }

  if (session?.stream_type === 'webrtc' && isRealtimeSession(session)) {
    return { label: '实时中', tone: 'success' }
  }

  if (session?.stream_type === 'screenshot') {
    return { label: '截图中', tone: 'primary' }
  }

  if (!device?.is_running) {
    return { label: '未运行', tone: 'neutral' }
  }

  if (streamMode.value === 'webrtc' && !supportsRealtime(device)) {
    return { label: '截图可用', tone: 'primary' }
  }

  return { label: '待投屏', tone: 'info' }
}

const streamStateClass = (tone) => `is-${tone || 'neutral'}`

const getPrimaryActionLabel = (device) => {
  if (device?.is_slot_placeholder) {
    return '当前不可投屏'
  }
  if (hasDeviceError(device)) {
    return '重试预览'
  }
  if (deviceSession(device?.id)) {
    return '重连'
  }
  return resolveStreamTypeForDevice(device) === 'screenshot' ? '截图预览' : '投屏预览'
}

const getPlaceholderTitle = (device) => {
  if (device?.is_slot_placeholder) {
    return device.placeholder_status_label || '当前席位空闲'
  }
  if (isConnectionRefusedError(getPreviewError(device))) {
    return '接口未通'
  }
  if (getPreviewError(device)) {
    return '预览失败'
  }
  if (!device?.is_running) {
    return '未运行'
  }
  if (deviceSession(device?.id)) {
    return '预览就绪'
  }
  return '待投屏'
}

const getPreviewHint = (device) => {
  if (device?.is_slot_placeholder) {
    return device.placeholder_status_hint || '当前席位暂时没有可接管的云机'
  }
  const previewError = getPreviewError(device)
  if (previewError) {
    if (isConnectionRefusedError(previewError)) {
      const host = device.runtime_ip_address || device.ip_address || '--'
      return `${host}:${device.port || '--'} 拒绝连接，请检查这台云机实例是否真的在运行`
    }
    return previewError
  }
  if (!device?.is_running) {
    return '当前云机未运行'
  }
  if (resolveStreamTypeForDevice(device) === 'screenshot' && streamMode.value === 'webrtc') {
    return 'V2 云机将自动切到截图预览'
  }
  if (deviceSession(device?.id)) {
    return '点击画面可直接接管'
  }
  return '点击卡片即可建立预览并接管'
}

const ensureFastControlReady = async (device, { force = false } = {}) => {
  if (!device || !canPreviewDevice(device)) {
    return
  }

  const session = deviceSession(device.id)
  if (!session) {
    await startDeviceStreaming(device, {
      notify: false,
      forceStreamType: 'screenshot'
    })
    return
  }

  if (force || !session.screenshot) {
    await refreshSessionScreenshot(session, { force: true })
  }
}

const ensureRealtimeControlReady = async (device, { force = false } = {}) => {
  if (!device || !canPreviewDevice(device)) {
    return
  }

  if (!supportsRealtime(device)) {
    await ensureFastControlReady(device, { force })
    return
  }

  const session = deviceSession(device.id)
  if (!session || session.stream_type !== 'webrtc' || force) {
    await startDeviceStreaming(device, {
      notify: false,
      forceStreamType: 'webrtc'
    })
    return
  }

  if (!isRealtimeSession(session) && !session.screenshot) {
    await refreshSessionScreenshot(session, { force: true })
  }
}

const startControlPreview = (device, { preferRealtime = supportsRealtime(device) } = {}) => {
  if (!device || !canPreviewDevice(device)) {
    return
  }

  const token = ++controlOpenTaskToken
  const existingSession = deviceSession(device.id)
  const hasFastReady = Boolean(existingSession?.screenshot)
  const hasRealtimeReady = isRealtimeSession(existingSession)

  controlViewMode.value = preferRealtime && supportsRealtime(device)
    ? 'realtime'
    : hasRealtimeReady
      ? 'realtime'
      : 'fast'
  controlRealtimeLoading.value = false

  const run = async () => {
    if (!hasFastReady) {
      await ensureFastControlReady(device, { force: !existingSession?.screenshot })
    }

    if (
      !preferRealtime ||
      !supportsRealtime(device) ||
      !controlVisible.value ||
      activeDeviceId.value !== device.id ||
      token !== controlOpenTaskToken
    ) {
      return
    }

    await ensureRealtimeControlReady(device)

    if (!controlVisible.value || activeDeviceId.value !== device.id || token !== controlOpenTaskToken) {
      return
    }

    if (isRealtimeSession(deviceSession(device.id))) {
      controlViewMode.value = 'realtime'
    }
  }

  void run()
    .catch(() => {})
    .finally(() => {
      if (token === controlOpenTaskToken && preferRealtime) {
        controlRealtimeLoading.value = false
      }
    })
}

const controlStatusLabel = computed(() => {
  if (!activeDevice.value) {
    return '当前还没有选中的云机。'
  }

  if (!activeDevice.value.is_running) {
    return '当前云机未运行，暂时不可接管。'
  }

  if (!canPreviewDevice(activeDevice.value)) {
    return '当前设备暂不可用。'
  }

  if (controlViewMode.value === 'realtime' && !supportsRealtime(activeDevice.value) && !currentSession.value) {
    return '当前设备不支持实时模式，已自动回退到极速预览。'
  }

  if (controlRealtimeLoading.value || autoConnectingDeviceId.value === activeDevice.value.id) {
    return controlViewMode.value === 'realtime'
      ? '正在建立实时画面，当前先保留极速预览，连上后再切换。'
      : '正在刷新当前云机画面，请稍候。'
  }

  if (currentSession.value?.stream_error) {
    return currentSession.value.stream_error
  }

  if (currentSession.value?.preview_error && !currentSession.value?.screenshot) {
    return currentSession.value.preview_error
  }

  if (currentSession.value) {
    if (controlShowsRealtime.value) {
      return '实时模式已连接，可直接连续操作。'
    }
    return '极速操控已就绪；默认先保证有画面，需要时再手动切实时模式。'
  }

  return '打开接管后会优先建立极速预览，先保证有画面。'
})

const formatAliasList = (aliases = []) => {
  const values = aliases.filter(Boolean)
  return values.length ? values.join(' / ') : '--'
}

const formatAliasSummary = (aliases = []) => {
  const values = aliases.filter(Boolean)
  if (!values.length) {
    return '--'
  }
  if (values.length === 1) {
    return values[0]
  }
  return `${values[0]} 等 ${values.length} 个`
}

const buildAbsolutePlayerUrl = (playerUrl) => {
  if (!playerUrl) {
    return ''
  }
  try {
    return new URL(playerUrl, window.location.origin).toString()
  } catch (error) {
    return playerUrl
  }
}

const clamp = (value, min, max) => {
  return Math.min(Math.max(value, min), max)
}

const queueControlRequest = (task) => {
  const next = controlRequestQueue.then(task, task)
  controlRequestQueue = next.catch(() => {})
  return next
}

const resetDirectTouchQueue = () => {
  controlTouchQueue = []
  controlTouchLastErrorAt = 0
  controlTouchLastErrorMessage = ''
}

const flushDirectTouchQueue = async () => {
  if (controlTouchSending || !controlTouchQueue.length) {
    return
  }

  const nextAction = controlTouchQueue.shift()
  if (!nextAction) {
    return
  }

  controlTouchSending = true
  try {
    await axios.post(`/api/v1/streaming/${nextAction.deviceId}/control/touch`, nextAction.payload)
    if (nextAction.refreshPreview && activeDevice.value?.id === nextAction.deviceId) {
      scheduleControlPreviewRefresh()
    }
  } catch (error) {
    const message = error?.response?.data?.detail || nextAction.errorMessage || '设备控制失败'
    const now = Date.now()
    if (message !== controlTouchLastErrorMessage || now - controlTouchLastErrorAt > 1500) {
      controlTouchLastErrorAt = now
      controlTouchLastErrorMessage = message
      ElMessage.error(message)
    }
  } finally {
    controlTouchSending = false
    if (controlTouchQueue.length) {
      void flushDirectTouchQueue()
    }
  }
}

const enqueueDirectTouchAction = (
  deviceId,
  payload,
  { errorMessage = '设备控制失败', refreshPreview = false } = {}
) => {
  if (!deviceId) {
    return
  }

  const nextAction = {
    deviceId,
    payload,
    errorMessage,
    refreshPreview
  }

  if (payload?.action === 'touchmove') {
    const lastIndex = controlTouchQueue.length - 1
    if (
      lastIndex >= 0 &&
      controlTouchQueue[lastIndex]?.deviceId === deviceId &&
      controlTouchQueue[lastIndex]?.payload?.action === 'touchmove'
    ) {
      controlTouchQueue[lastIndex] = nextAction
    } else {
      controlTouchQueue.push(nextAction)
    }
  } else {
    controlTouchQueue.push(nextAction)
  }

  void flushDirectTouchQueue()
}

const clearControlTouchMarker = () => {
  controlTouchMarker.value = null
  if (controlMarkerTimer) {
    window.clearTimeout(controlMarkerTimer)
    controlMarkerTimer = null
  }
}

const showControlTouchMarker = (point) => {
  if (!currentControlSize.value.width || !currentControlSize.value.height) {
    return
  }

  controlTouchMarker.value = {
    left: (point.x / currentControlSize.value.width) * 100,
    top: (point.y / currentControlSize.value.height) * 100
  }

  if (controlMarkerTimer) {
    window.clearTimeout(controlMarkerTimer)
  }

  controlMarkerTimer = window.setTimeout(() => {
    controlTouchMarker.value = null
    controlMarkerTimer = null
  }, 260)
}

const scheduleControlPreviewRefresh = () => {
  if (!currentSession.value || currentSession.value.stream_type !== 'screenshot') {
    return
  }

  const sessionUiId = resolveSessionUiId(currentSession.value)
  const refreshActiveSession = () => {
    if (
      currentSession.value?.stream_type === 'screenshot' &&
      resolveSessionUiId(currentSession.value) === sessionUiId
    ) {
      refreshSessionScreenshot(currentSession.value, { force: true })
    }
  }

  if (controlPreviewRefreshTimer) {
    window.clearTimeout(controlPreviewRefreshTimer)
  }
  if (controlPreviewSettleTimer) {
    window.clearTimeout(controlPreviewSettleTimer)
  }

  controlPreviewRefreshTimer = window.setTimeout(() => {
    controlPreviewRefreshTimer = null
    refreshActiveSession()
  }, CONTROL_REFRESH_DELAY)

  controlPreviewSettleTimer = window.setTimeout(() => {
    controlPreviewSettleTimer = null
    refreshActiveSession()
  }, CONTROL_REFRESH_SETTLE_DELAY)
}

const supportsLowLatencyTouch = (device) => device?.api_version === 'v3'

const shouldPollSessionPreview = (session) => {
  if (!session) {
    return false
  }
  if (session.stream_type === 'screenshot') {
    return true
  }
  return !isRealtimeSession(session)
}

const getPollingSessions = () => {
  const activeIds = new Set(visibleHostDevices.value.map((item) => item.id))
  if (activeDeviceId.value) {
    activeIds.add(activeDeviceId.value)
  }

  return streamingSessions.value.filter((session) => {
    return activeIds.has(resolveSessionUiId(session)) && shouldPollSessionPreview(session)
  })
}

const syncSessionMetadata = () => {
  streamingSessions.value = streamingSessions.value
    .map((session) => {
      const device = boardDevices.value.find((item) => item.id === resolveSessionUiId(session))
      if (!device) {
        return null
      }
      return {
        ...device,
        ...session,
        display_name: device.display_name || session.display_name || session.device_name,
        display_subtitle: device.display_subtitle || session.display_subtitle || device.instance_label || ''
      }
    })
    .filter(Boolean)
}

const syncSelectionState = () => {
  if (!hostSummaries.value.length) {
    selectedHostKey.value = ''
    activeDeviceId.value = null
    selectedDevices.value = []
    return
  }

  if (!selectedHostKey.value || !hostSummaries.value.some((item) => item.key === selectedHostKey.value)) {
    selectedHostKey.value = hostSummaries.value[0].key
  }

  const hostIds = new Set(currentHostDevices.value.map((item) => item.id))
  selectedDevices.value = selectedDevices.value.filter((id) => hostIds.has(id))

  if (!activeDeviceId.value || !hostIds.has(activeDeviceId.value)) {
    activeDeviceId.value =
      currentHostDevices.value.find((item) => item.is_running)?.id || currentHostDevices.value[0]?.id || null
  }
}

const updateSlotGridMetrics = () => {
  slotGridWrapWidth.value = slotGridWrapRef.value?.clientWidth || 0
  slotGridWrapHeight.value = slotGridWrapRef.value?.clientHeight || 0
}

const openOverview = () => {
  router.push('/overview')
}

const syncSelectedSlotClouds = () => {
  const nextSelection = { ...selectedCloudInstanceIds.value }
  visibleInstanceSlots.value.forEach((slot) => {
    const key = slotSelectionKey(slot)
    const options = getSlotCloudOptions(slot)
    if (!options.length) {
      nextSelection[key] = null
      return
    }

    const currentId = Number(nextSelection[key])
    if (Number.isFinite(currentId) && options.some((item) => Number(item.id) === currentId)) {
      return
    }

    const preferred =
      options.find((item) => Number(item.id) === Number(slot?.active_cloud_instance_id)) ||
      options.find((item) => Boolean(item?.is_running)) ||
      options[0]

    nextSelection[key] = preferred?.id ?? null
  })
  selectedCloudInstanceIds.value = nextSelection
}

const loadSlotManagement = async ({ syncBefore = false } = {}) => {
  slotTopologyLoading.value = true
  try {
    const [slotsResult, cloudsResult] = await Promise.all([
      fetchSlotTopology({ syncBefore }),
      fetchCloudInstances({ syncBefore })
    ])

    slotTopology.value = slotsResult.source === 'api' ? slotsResult.items || [] : []
    cloudInstances.value = cloudsResult.source === 'api' ? cloudsResult.items || [] : []
    slotTopologySyncTime.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })

    const errors = [slotsResult, cloudsResult]
      .filter((item) => item.source === 'error')
      .map((item) => item.message)
      .filter(Boolean)
    slotTopologyErrorText.value = errors.join('；')

    syncSelectedSlotClouds()
  } finally {
    slotTopologyLoading.value = false
  }
}

const loadInventory = async ({ syncOfficial = false } = {}) => {
  inventoryRefreshing.value = true
  try {
    const result = await fetchDeviceInventory({
      managedOnly: deviceScope.value === 'managed',
      syncOfficial
    })

    if (result.source === 'api') {
      deviceRecords.value = result.items
      inventorySyncTime.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      inventoryErrorText.value = ''
    } else if (deviceRecords.value.length === 0) {
      deviceRecords.value = []
    }

    dataSource.value = result.source
    if (result.source === 'error') {
      inventoryErrorText.value = result.message || '设备接口异常，当前保留上一次成功的投屏视图'
    }
    syncSelectionState()
    syncSessionMetadata()
    scheduleAutoPreview()
  } finally {
    inventoryRefreshing.value = false
  }
}

const refreshInventoryManually = async () => {
  await Promise.all([
    loadInventory({ syncOfficial: true }),
    loadSlotManagement({ syncBefore: true })
  ])
  if (dataSource.value === 'api') {
    ElMessage.success('云机列表已同步')
  } else {
    ElMessage.error('刷新失败，请检查设备接口')
  }
}

const selectHost = (hostKey) => {
  selectedHostKey.value = hostKey
}

const focusDevice = (device) => {
  if (!device) {
    return
  }
  if (device.host_key) {
    selectedHostKey.value = device.host_key
  }
  activeDeviceId.value = device.id
}

const toggleSelection = (device) => {
  if (!canSelectDevice(device)) {
    return
  }
  if (selectedDevices.value.includes(device.id)) {
    selectedDevices.value = selectedDevices.value.filter((item) => item !== device.id)
  } else {
    selectedDevices.value = [...selectedDevices.value, device.id]
  }
}

const selectAllRunnableOnHost = () => {
  selectedDevices.value = visibleHostDevices.value
    .filter((item) => canPreviewDevice(item))
    .map((item) => item.id)
}

const clearSelection = () => {
  selectedDevices.value = []
}

const setSelectedSlotCloud = (slot, cloudInstanceId) => {
  selectedCloudInstanceIds.value = {
    ...selectedCloudInstanceIds.value,
    [slotSelectionKey(slot)]: cloudInstanceId ?? null
  }
}

const resolveManagedDeviceFromCloud = (instance) => {
  const localDeviceId = Number(instance?.local_device?.id)
  if (!Number.isFinite(localDeviceId)) {
    return null
  }

  return boardDevices.value.find((item) => {
    if (Number(item.id) === localDeviceId || Number(item.managed_id) === localDeviceId) {
      return true
    }
    return Array.isArray(item.records) && item.records.some((record) => Number(record?.id) === localDeviceId)
  }) || null
}

const loadXhsAppJobs = async () => {
  const [backupResult, restoreResult] = await Promise.all([
    fetchXhsAppBackupJobs({ limit: 80 }),
    fetchXhsAppRestoreJobs({ limit: 80 })
  ])
  if (backupResult.source === 'api') {
    xhsAppBackupJobs.value = sortJobs(backupResult.items)
  }
  if (restoreResult.source === 'api') {
    xhsAppRestoreJobs.value = sortJobs(restoreResult.items)
  }
}

const upsertXhsAppBackupJob = (job) => {
  const normalizedJob = normalizeXhsAppBackupJob(job)
  xhsAppBackupJobs.value = sortJobs([
    normalizedJob,
    ...xhsAppBackupJobs.value.filter((item) => item.job_id !== normalizedJob.job_id)
  ])
}

const upsertXhsAppRestoreJob = (job) => {
  const normalizedJob = normalizeXhsAppRestoreJob(job)
  xhsAppRestoreJobs.value = sortJobs([
    normalizedJob,
    ...xhsAppRestoreJobs.value.filter((item) => item.job_id !== normalizedJob.job_id)
  ])
}

const clearBackupSocketTimers = () => {
  if (backupHeartbeatTimer) {
    window.clearInterval(backupHeartbeatTimer)
    backupHeartbeatTimer = null
  }
  if (backupReconnectTimer) {
    window.clearTimeout(backupReconnectTimer)
    backupReconnectTimer = null
  }
}

const connectBackupSocket = () => {
  clearBackupSocketTimers()
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  backupSocket = new WebSocket(protocol + '://' + window.location.host + '/api/v1/ws/backups')

  backupSocket.onopen = () => {
    backupHeartbeatTimer = window.setInterval(() => {
      if (backupSocket?.readyState === WebSocket.OPEN) backupSocket.send(JSON.stringify({ type: 'ping' }))
    }, 30000)
  }

  backupSocket.onmessage = (event) => {
    try {
      const message = JSON.parse(event.data)
      if (message.type === 'xhs_app_backup_snapshot') {
        xhsAppBackupJobs.value = sortJobs((message.data || []).map((item) => normalizeXhsAppBackupJob(item)))
      }
      if (message.type === 'xhs_app_backup_job_update' && message.data) {
        upsertXhsAppBackupJob(message.data)
      }
      if (message.type === 'xhs_app_restore_snapshot') {
        xhsAppRestoreJobs.value = sortJobs((message.data || []).map((item) => normalizeXhsAppRestoreJob(item)))
      }
      if (message.type === 'xhs_app_restore_job_update' && message.data) {
        upsertXhsAppRestoreJob(message.data)
      }
    } catch (error) {
      console.error('解析小红书备份恢复消息失败', error)
    }
  }

  backupSocket.onclose = () => {
    clearBackupSocketTimers()
    if (!manualBackupSocketClose) {
      backupReconnectTimer = window.setTimeout(() => connectBackupSocket(), 3000)
    }
  }
}

const createXhsFlowLabel = (prefix, cloudName) => {
  const timestamp = new Date().toISOString().slice(0, 19).replaceAll(':', '-')
  return `${prefix}-${cloudName}-${timestamp}`
}

const startSlotXhsAppBackup = async (slot) => {
  const selectedCloud = getSelectedSlotCloud(slot)
  const cloudName = getSlotCloudFlowName(selectedCloud)
  if (!cloudName) {
    ElMessage.warning('请先为该实例选择一台云机')
    return
  }

  try {
    await ElMessageBox.confirm(
      `将按固定流程备份“${getSlotCloudPrimaryLabel(selectedCloud)}”的小红书应用数据，是否继续？`,
      '小红书固定备份',
      { type: 'warning', confirmButtonText: '开始备份', cancelButtonText: '取消' }
    )
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    throw error
  }

  const key = getSlotCloudFlowKey(selectedCloud)
  slotXhsBackupLoading.value = {
    ...slotXhsBackupLoading.value,
    [key]: true
  }
  try {
    const job = await createXhsAppBackupJob({
      mode: 'single',
      cloud_names: [cloudName],
      label: createXhsFlowLabel('xhs-fixed-backup', cloudName),
      strict_clone: true
    })
    upsertXhsAppBackupJob(job)
    ElMessage.success('小红书备份任务已加入固定队列')
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '创建小红书备份任务失败'))
  } finally {
    slotXhsBackupLoading.value = {
      ...slotXhsBackupLoading.value,
      [key]: false
    }
  }
}

const openSlotXhsRestoreDialog = async (slot) => {
  const selectedCloud = getSelectedSlotCloud(slot)
  if (!selectedCloud) {
    ElMessage.warning('请先为该实例选择一台云机')
    return
  }

  if (!successfulXhsAppBackupItems.value.length) {
    await loadXhsAppJobs()
  }
  if (!successfulXhsAppBackupItems.value.length) {
    ElMessage.warning('当前还没有可恢复的小红书备份包')
    return
  }

  xhsRestoreTargetCloud.value = selectedCloud
  xhsRestoreSelectedKey.value = xhsRestoreBackupOptions.value[0]?.key || ''
  xhsRestoreDialogVisible.value = true
}

const submitSlotXhsRestore = async () => {
  const selectedCloud = xhsRestoreTargetCloud.value
  const selectedOption = xhsRestoreSelectedOption.value
  const targetCloudName = getSlotCloudFlowName(selectedCloud)
  if (!selectedCloud || !targetCloudName || !selectedOption) {
    ElMessage.warning('请先选择目标云机和备份包')
    return
  }

  try {
    await ElMessageBox.confirm(
      `将覆盖“${getSlotCloudPrimaryLabel(selectedCloud)}”当前小红书应用数据，并按固定流程恢复所选备份包，是否继续？`,
      '确认恢复小红书备份',
      { type: 'warning', confirmButtonText: '开始恢复', cancelButtonText: '取消' }
    )
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    throw error
  }

  const key = getSlotCloudFlowKey(selectedCloud)
  xhsRestoreSubmitting.value = true
  slotXhsRestoreLoading.value = {
    ...slotXhsRestoreLoading.value,
    [key]: true
  }
  try {
    const job = await createXhsAppRestoreJob({
      source_job_id: selectedOption.job.job_id,
      artifact_name: selectedOption.item.artifact_name,
      target_cloud_name: targetCloudName,
      label: createXhsFlowLabel('xhs-fixed-restore', targetCloudName)
    })
    upsertXhsAppRestoreJob(job)
    xhsRestoreDialogVisible.value = false
    ElMessage.success('小红书恢复任务已加入固定队列')
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '创建小红书恢复任务失败'))
  } finally {
    xhsRestoreSubmitting.value = false
    slotXhsRestoreLoading.value = {
      ...slotXhsRestoreLoading.value,
      [key]: false
    }
  }
}

const refreshSlotManagementManually = async () => {
  await loadSlotManagement({ syncBefore: true })
  if (!slotTopologyErrorText.value) {
    ElMessage.success('实例与云机拓扑已同步')
  } else {
    ElMessage.warning(slotTopologyErrorText.value)
  }
}

const runSlotCloudLifecycle = async (slot, instance, action) => {
  if (!instance?.id) {
    ElMessage.warning('当前实例没有可操作的云机')
    return
  }

  setSelectedSlotCloud(slot, instance.id)
  const key = getSlotLifecycleKey(slot, instance, action)
  slotLifecycleLoading.value = {
    ...slotLifecycleLoading.value,
    [key]: true
  }

  try {
    const result = await runCloudInstanceLifecycleAction(instance.id, action)
    await Promise.all([
      loadSlotManagement({ syncBefore: true }),
      loadInventory({ syncOfficial: true })
    ])
    ElMessage.success(result?.message || `${instance.cloud_name} ${action} 成功`)
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, `${action} 云机失败`))
  } finally {
    slotLifecycleLoading.value = {
      ...slotLifecycleLoading.value,
      [key]: false
    }
  }
}

const runSelectedSlotLifecycle = async (slot, action) => {
  const selectedCloud = getSelectedSlotCloud(slot)
  if (!selectedCloud?.id) {
    ElMessage.warning('请先为该实例选择一台云机')
    return
  }
  await runSlotCloudLifecycle(slot, selectedCloud, action)
}

const openSlotCloudControl = async (slot, instance) => {
  if (!instance?.id) {
    ElMessage.warning('请先选择可接管的云机')
    return
  }

  setSelectedSlotCloud(slot, instance.id)

  let device = resolveManagedDeviceFromCloud(instance)
  if (!device) {
    await loadInventory({ syncOfficial: true })
    device = resolveManagedDeviceFromCloud(instance)
  }

  if (!device) {
    ElMessage.warning('当前云机还没有映射到可接管设备，请先启动并同步云机')
    return
  }

  await openControlPanel(device)
}

const openSelectedSlotControl = async (slot) => {
  const selectedCloud = getSelectedSlotCloud(slot)
  if (!selectedCloud) {
    ElMessage.warning('请先为该实例选择一台云机')
    return
  }
  await openSlotCloudControl(slot, selectedCloud)
}

const updateScreenshotPolling = () => {
  const hasPreviewSessions = getPollingSessions().length > 0
  if (hasPreviewSessions && !screenshotTimer) {
    screenshotTimer = window.setInterval(() => {
      getPollingSessions().forEach((session) => {
        refreshSessionScreenshot(session)
      })
    }, SCREENSHOT_POLL_INTERVAL)
  }

  if (!hasPreviewSessions && screenshotTimer) {
    window.clearInterval(screenshotTimer)
    screenshotTimer = null
  }
}

const buildSession = (device, payload = {}, streamError = '') => {
  const payloadActionId = Number(payload.action_device_id ?? payload.device_id)
  const uiDeviceId = device?.id ?? payload.ui_device_id ?? (Number.isFinite(payloadActionId) && payloadActionId > 0 ? payloadActionId : null)
  const actionDeviceId = resolveDeviceActionId(device)
    ?? (Number.isFinite(payloadActionId) && payloadActionId > 0 ? payloadActionId : null)

  return {
    ...device,
    ...payload,
    device_id: uiDeviceId,
    ui_device_id: uiDeviceId,
    action_device_id: actionDeviceId,
    device_name: device?.display_name || payload.device_name || device?.device_name || '--',
    display_name: device?.display_name || payload.device_name || device?.device_name || '--',
    display_subtitle: device?.display_subtitle || device?.device_name || device?.instance_label || '',
    stream_type: payload.stream_type || streamMode.value,
    stream_error: streamError,
    preview_error: '',
    preview_fail_count: 0,
    preview_retry_at: 0,
    screenshot_loading: false,
    screenshot_refresh_queued: false,
    screenshot: null,
    webrtc: payload.webrtc || null,
    control_size: normalizeControlSize(payload.control_size, device?.api_version)
  }
}

const upsertSession = (session) => {
  const sessionUiId = resolveSessionUiId(session)
  const index = streamingSessions.value.findIndex((item) => resolveSessionUiId(item) === sessionUiId)
  if (index >= 0) {
    streamingSessions.value.splice(index, 1, session)
  } else {
    streamingSessions.value.unshift(session)
  }
  updateScreenshotPolling()
}

const markSessionFailure = (device, { streamType = resolveStreamTypeForDevice(device), message = '开启投屏失败' } = {}) => {
  if (!device?.id) {
    return
  }

  const existing = deviceSession(device.id)
  const failCount = Number(existing?.preview_fail_count || 0) + 1
  const retryBase =
    isConnectionRefusedError(message) || String(message).includes('设备不在线')
      ? 20000
      : 8000

  upsertSession({
    ...(existing || buildSession(device, {
      stream_type: streamType,
      quality: streamQuality.value
    })),
    stream_type: streamType,
    stream_error: message,
    preview_error: existing?.screenshot ? '' : message,
    preview_fail_count: failCount,
    preview_retry_at: Date.now() + Math.min(retryBase * failCount, 90000)
  })
}

const formatStreamingError = (error, fallback = '开启投屏失败') => {
  const detail = error?.response?.data?.detail
  const message = String(detail || error?.message || '')

  if (message.includes('设备不在线')) {
    return '当前设备实例已离线，请刷新云机列表后再试'
  }

  if (message.includes('ConnectTimeout') || message.includes('ReadTimeout') || message.includes('timed out')) {
    return '设备连接超时，请确认云机接口可达'
  }

  if (message.includes('Connection refused') || message.includes('Errno 61')) {
    return '设备接口连接被拒绝，请检查该云机实例是否真的在运行'
  }

  return detail || fallback
}

const startDeviceStreaming = async (
  device,
  { notify = true, forceStreamType = '', silentError = false } = {}
) => {
  if (!device || !canPreviewDevice(device)) {
    return
  }

  const requestedStreamType = forceStreamType || resolveStreamTypeForDevice(device)
  const actionDeviceId = resolveDeviceActionId(device)

  if (!actionDeviceId) {
    const message = '未识别可用的运行实例，请刷新云机列表后再试'
    markSessionFailure(device, { streamType: requestedStreamType, message })
    if (!silentError) {
      ElMessage.error(message)
    }
    return
  }

  try {
    autoConnectingDeviceId.value = device.id
    const existingSession = deviceSession(device.id)
    const response = await axios.post(`/api/v1/streaming/${actionDeviceId}/start`, {
      stream_type: requestedStreamType,
      quality: streamQuality.value
    })

    const nextSession = {
      ...buildSession(device, response.data.data || {}),
      screenshot: existingSession?.screenshot || null,
      preview_error: existingSession?.screenshot ? '' : existingSession?.preview_error || '',
      preview_fail_count: existingSession?.preview_fail_count || 0,
      preview_retry_at: 0,
      control_size: normalizeControlSize(
        response.data.data?.control_size || existingSession?.control_size,
        device?.api_version
      )
    }
    upsertSession(nextSession)

    if (requestedStreamType === 'screenshot' || !isRealtimeSession(nextSession)) {
      await refreshSessionScreenshot(nextSession, { force: true })
    }

    if (notify) {
      ElMessage.success(`${device.display_name || device.device_name} 已开启投屏`)
    }
  } catch (error) {
    const message = formatStreamingError(error)
    markSessionFailure(device, { streamType: requestedStreamType, message })
    if (!silentError) {
      ElMessage.error(message)
    }
  } finally {
    if (autoConnectingDeviceId.value === device.id) {
      autoConnectingDeviceId.value = null
    }
  }
}

const refreshSessionScreenshot = async (session, { force = false } = {}) => {
  if (!force && session.preview_retry_at && Date.now() < session.preview_retry_at) {
    return
  }

  const actionDeviceId = resolveSessionActionId(session)
  if (!actionDeviceId) {
    return
  }

  if (session.screenshot_loading) {
    if (force) {
      session.screenshot_refresh_queued = true
    }
    return
  }

  session.screenshot_loading = true
  try {
    const response = await axios.get(`/api/v1/streaming/${actionDeviceId}/screenshot`, {
      params: {
        quality: session.quality || streamQuality.value
      },
      timeout: 8000
    })
    if (response.data.success) {
      session.screenshot = `data:image/png;base64,${response.data.data.image}`
      session.control_size = normalizeControlSize(response.data.data.control_size, session.api_version)
      session.preview_error = ''
      session.preview_fail_count = 0
      session.preview_retry_at = 0
      if (session.stream_type === 'screenshot') {
        session.stream_error = ''
      }
    }
  } catch (error) {
    const previewError = formatStreamingError(error, '预览截图获取失败')
    const nextFailCount = Number(session.preview_fail_count || 0) + 1
    const retryBase = isConnectionRefusedError(previewError) ? 15000 : 6000
    session.preview_error = previewError
    session.preview_fail_count = nextFailCount
    session.preview_retry_at = Date.now() + Math.min(retryBase * nextFailCount, 60000)
    if (session.stream_type === 'screenshot') {
      session.screenshot = null
      session.stream_error = session.preview_error
    }
  } finally {
    session.screenshot_loading = false
    if (session.screenshot_refresh_queued) {
      session.screenshot_refresh_queued = false
      window.setTimeout(() => {
        refreshSessionScreenshot(session, { force: true })
      }, 30)
    }
  }
}

const refreshSlotScreenshot = async (device) => {
  const session = deviceSession(device.id)
  if (session?.stream_type === 'screenshot') {
    await refreshSessionScreenshot(session, { force: true })
  }
}

const sessionMatchesPreference = (device, session, preferredType = resolveWallStreamTypeForDevice(device)) => {
  if (!device || !session) {
    return false
  }

  return (
    session.stream_type === preferredType &&
    session.quality === streamQuality.value &&
    !session.stream_error
  )
}

const ensureAutoPreviewForCurrentHost = async ({ force = false } = {}) => {
  if (!selectedHost.value) {
    return
  }

  const candidates = wallDisplayDevices.value.filter((device) => {
    if (!canPreviewDevice(device)) {
      return false
    }

    if (autoPreviewPendingIds.has(device.id)) {
      return false
    }

    const session = deviceSession(device.id)
    if (!session) {
      return true
    }

    if (isSessionCoolingDown(session)) {
      return false
    }

    if (session.stream_error) {
      return true
    }

    if (session.preview_error && !session.screenshot) {
      return true
    }

    return force && !sessionMatchesPreference(device, session, resolveWallStreamTypeForDevice(device))
  })

  if (!candidates.length) {
    return
  }

  await Promise.allSettled(
    candidates.map(async (device) => {
      autoPreviewPendingIds.add(device.id)
      try {
        await startDeviceStreaming(device, {
          notify: false,
          silentError: true,
          forceStreamType: resolveWallStreamTypeForDevice(device)
        })
      } finally {
        autoPreviewPendingIds.delete(device.id)
      }
    })
  )
}

const scheduleAutoPreview = ({ force = false } = {}) => {
  autoPreviewForce = autoPreviewForce || force

  if (autoPreviewTimer) {
    window.clearTimeout(autoPreviewTimer)
  }

  autoPreviewTimer = window.setTimeout(async () => {
    const shouldForce = autoPreviewForce
    autoPreviewForce = false
    autoPreviewTimer = null
    await ensureAutoPreviewForCurrentHost({ force: shouldForce })
  }, 120)
}

const clearStreamingSessions = (deviceIds = []) => {
  if (!deviceIds.length) {
    return
  }

  const targetIds = new Set(deviceIds)
  streamingSessions.value = streamingSessions.value.filter((item) => !targetIds.has(resolveSessionUiId(item)))
  updateScreenshotPolling()
}

const startBatchStreaming = async () => {
  if (!selectedStreamableDeviceIds.value.length) {
    ElMessage.warning('请先勾选要批量投屏的云机')
    return
  }

  const deviceMap = new Map(runningBoardDevices.value.map((item) => [item.id, item]))
  const actionDeviceMap = new Map()
  const streamingGroups = selectedStreamableDeviceIds.value.reduce(
    (groups, deviceId) => {
      const device = deviceMap.get(deviceId)
      const actionDeviceId = resolveDeviceActionId(device)
      if (!device || !actionDeviceId) {
        return groups
      }
      const streamType = resolveStreamTypeForDevice(device)
      actionDeviceMap.set(actionDeviceId, device)
      groups[streamType].push(actionDeviceId)
      return groups
    },
    { webrtc: [], screenshot: [] }
  )

  try {
    let successCount = 0

    for (const [streamType, deviceIds] of Object.entries(streamingGroups)) {
      if (!deviceIds.length) {
        continue
      }

      const response = await axios.post('/api/v1/streaming/batch/start', {
        device_ids: deviceIds,
        stream_type: streamType,
        quality: streamQuality.value
      })

      ;(response.data.data || []).forEach((item) => {
        if (!item.success) {
          const failedDevice = actionDeviceMap.get(item.device_id)
          if (failedDevice) {
            markSessionFailure(failedDevice, {
              streamType,
              message: item.error || '开启投屏失败'
            })
          }
          return
        }
        const device = actionDeviceMap.get(item.device_id)
        if (!device) {
          return
        }
        const session = buildSession(device, item.data || {})
        upsertSession(session)
        successCount += 1
      })
    }

    await Promise.all(
      streamingSessions.value
        .filter((item) => selectedStreamableDeviceIds.value.includes(resolveSessionUiId(item)))
        .filter((item) => shouldPollSessionPreview(item))
        .map((item) => refreshSessionScreenshot(item))
    )

    if (successCount) {
      ElMessage.success(`已开启 ${successCount} 台云机的投屏`)
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '批量开启投屏失败')
  }
}

const stopStreaming = async (deviceId) => {
  const session = deviceSession(deviceId)
  const device = boardDevices.value.find((item) => item.id === deviceId)
  const actionDeviceId = resolveSessionActionId(session) || resolveDeviceActionId(device)

  try {
    if (actionDeviceId) {
      await axios.post(`/api/v1/streaming/${actionDeviceId}/stop`)
    }
    streamingSessions.value = streamingSessions.value.filter((item) => resolveSessionUiId(item) !== deviceId)
    updateScreenshotPolling()
  } catch (error) {
    ElMessage.error('停止投屏失败')
  }
}

const stopSelectedStreaming = async () => {
  const ids = [...selectedDevices.value]
  for (const deviceId of ids) {
    if (deviceSession(deviceId)) {
      await stopStreaming(deviceId)
    }
  }
}

const openControlPanel = async (device) => {
  focusDevice(device)
  controlVisible.value = true
  resetProfileEditor(device)
  resetDirectTouchQueue()
  controlToolsExpanded.value = true
  startControlPreview(device)
}

const triggerProfileFileSelect = () => {
  profileFileInputRef.value?.click?.()
}

const handleProfileFileChange = (event) => {
  const file = event?.target?.files?.[0] || null
  profileAvatarFile.value = file
  profileAvatarFileName.value = file?.name || ''
  revokeProfilePreview()
  if (file) {
    profileAvatarPreviewUrl.value = URL.createObjectURL(file)
  }
}

const clearProfileAvatar = () => {
  profileAvatarFile.value = null
  profileAvatarFileName.value = ''
  revokeProfilePreview()
  if (profileFileInputRef.value) {
    profileFileInputRef.value.value = ''
  }
}

const submitProfileUpdate = async () => {
  const actionDeviceId = resolveControlActionId()
  if (!actionDeviceId) {
    ElMessage.warning('当前没有可操作的席位')
    return
  }
  if (!profileNickname.value.trim() && !profileAvatarFile.value) {
    ElMessage.warning('昵称和头像至少修改一项')
    return
  }

  profileSubmitting.value = true
  try {
    const response = await updateDeviceXhsProfile(actionDeviceId, {
      nickname: profileNickname.value,
      avatarFile: profileAvatarFile.value
    })
    profileLastResult.value = response.data || null
    emitAccountsRefreshEvent({ reason: 'streaming-profile-updated', deviceId: actionDeviceId })
    ElMessage.success(response.message || '资料修改成功')
    await loadInventory({ syncOfficial: true })
    resetProfileEditor(activeDevice.value)
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '资料修改失败')
  } finally {
    profileSubmitting.value = false
  }
}

const openProfileResultScreenshot = () => {
  const url = profileLastResult.value?.screenshot_url
  if (!url) {
    ElMessage.warning('还没有结果截图')
    return
  }
  window.open(url, '_blank', 'noopener,noreferrer')
}

const setNotePublishResult = (deviceId, payload = {}) => {
  if (!deviceId) {
    return
  }
  notePublishResults.value = {
    ...notePublishResults.value,
    [deviceId]: payload
  }
}

const publishCurrentDeviceNote = async () => {
  const actionDeviceId = resolveControlActionId()
  if (!actionDeviceId) {
    ElMessage.warning('当前没有可操作的席位')
    return
  }

  notePublishLoading.value = true
  try {
    const response = await publishDeviceXhsNote(actionDeviceId)
    const result = {
      ...(response.data || {}),
      message: response.message || '笔记发布成功',
      mode: 'publish'
    }
    setNotePublishResult(activeDevice.value.id, result)
    if (result.note_link) {
      ElMessage.success('笔记已发布，链接已回传到网站')
    } else {
      ElMessage.success(response.message || '笔记发布成功')
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '笔记发布失败')
  } finally {
    notePublishLoading.value = false
  }
}

const fetchCurrentDeviceNoteLink = async () => {
  const actionDeviceId = resolveControlActionId()
  if (!actionDeviceId) {
    ElMessage.warning('当前没有可操作的席位')
    return
  }

  noteLinkLoading.value = true
  try {
    const response = await fetchDeviceXhsNoteLink(actionDeviceId)
    const result = {
      ...(response.data || {}),
      message: response.message || '笔记链接已获取',
      mode: 'get-link'
    }
    setNotePublishResult(activeDevice.value.id, result)
    ElMessage.success(result.note_link ? '笔记链接已获取' : (response.message || '执行成功'))
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || '获取笔记链接失败')
  } finally {
    noteLinkLoading.value = false
  }
}

const copyCurrentNoteLink = async () => {
  const noteLink = activeNotePublishResult.value?.note_link
  if (!noteLink) {
    ElMessage.warning('当前还没有可复制的笔记链接')
    return
  }
  try {
    await navigator.clipboard.writeText(noteLink)
    ElMessage.success('笔记链接已复制')
  } catch (error) {
    ElMessage.error('复制失败，请手动复制')
  }
}

const refreshCurrentPreview = async () => {
  if (!activeDevice.value) {
    return
  }

  if (controlViewMode.value === 'fast') {
    await ensureFastControlReady(activeDevice.value, { force: true })
    return
  }

  controlRealtimeLoading.value = true
  try {
    await ensureRealtimeControlReady(activeDevice.value, { force: true })
  } finally {
    controlRealtimeLoading.value = false
  }
}

const switchControlViewMode = async (mode) => {
  if (!activeDevice.value) {
    return
  }

  if (mode === 'fast') {
    controlOpenTaskToken += 1
    controlViewMode.value = 'fast'
    await ensureFastControlReady(activeDevice.value)
    return
  }

  if (!supportsRealtime(activeDevice.value)) {
    controlOpenTaskToken += 1
    controlViewMode.value = 'fast'
    await ensureFastControlReady(activeDevice.value)
    return
  }

  controlOpenTaskToken += 1
  controlViewMode.value = 'realtime'
  controlRealtimeLoading.value = true
  try {
    await ensureRealtimeControlReady(activeDevice.value)
  } finally {
    controlRealtimeLoading.value = false
  }
}

const openExternalPlayer = (session) => {
  const playerUrl = buildAbsolutePlayerUrl(session?.webrtc?.player_url)
  if (!playerUrl) {
    ElMessage.warning('当前会话还没有可用播放器链接')
    return
  }
  window.open(playerUrl, '_blank', 'noopener,noreferrer')
}

const copyPlayerUrl = async (session) => {
  const playerUrl = buildAbsolutePlayerUrl(session?.webrtc?.player_url)
  if (!playerUrl) {
    ElMessage.warning('当前会话还没有可用播放器链接')
    return
  }
  try {
    await navigator.clipboard.writeText(playerUrl)
    ElMessage.success('播放链接已复制')
  } catch (error) {
    ElMessage.error('复制失败，请手动打开新窗')
  }
}

const executeControlRequest = async (
  url,
  payload,
  { successMessage = '', errorMessage = '设备控制失败', refreshPreview = true } = {}
) => {
  if (!activeDevice.value) {
    return
  }
  try {
    await queueControlRequest(() => axios.post(url, payload))
    if (successMessage) {
      ElMessage.success(successMessage)
    }
    if (refreshPreview) {
      scheduleControlPreviewRefresh()
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || errorMessage)
  }
}

const executeControlInteraction = async (
  url,
  payload,
  { errorMessage = '设备控制失败', refreshPreview = false } = {}
) => {
  if (!activeDevice.value) {
    return
  }
  try {
    await queueControlRequest(() => axios.post(url, payload))
    if (refreshPreview) {
      scheduleControlPreviewRefresh()
    }
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || errorMessage)
  }
}

const mapControlPoint = (event) => {
  const rect = controlScreenRef.value?.getBoundingClientRect()
  if (!rect || rect.width <= 0 || rect.height <= 0) {
    return null
  }

  const localX = clamp(event.clientX - rect.left, 0, rect.width)
  const localY = clamp(event.clientY - rect.top, 0, rect.height)

  return {
    x: Math.round((localX / rect.width) * currentControlSize.value.width),
    y: Math.round((localY / rect.height) * currentControlSize.value.height)
  }
}

const clearControlGesture = () => {
  if (controlMoveTimer) {
    window.clearTimeout(controlMoveTimer)
    controlMoveTimer = null
  }
  controlMovePoint = null
  clearControlTouchMarker()
  controlGesture = null
}

const handleControlPointerDown = (event) => {
  if (!currentSession.value || !resolveControlActionId()) {
    return
  }

  if (event.pointerType === 'mouse' && event.button !== 0) {
    return
  }

  const point = mapControlPoint(event)
  if (!point) {
    return
  }

  event.preventDefault()
  event.currentTarget?.setPointerCapture?.(event.pointerId)

  showControlTouchMarker(point)

  controlGesture = {
    pointerId: event.pointerId,
    startPoint: point,
    lastPoint: point,
    startClientX: event.clientX,
    startClientY: event.clientY,
    startedAt: Date.now(),
    directTouch: supportsLowLatencyTouch(activeDevice.value),
    touchStarted: false
  }
}

const queueControlMove = () => {
  const actionDeviceId = resolveControlActionId()
  if (!controlGesture?.directTouch || !controlMovePoint || !actionDeviceId) {
    return
  }

  const nextPoint = controlMovePoint
  controlMovePoint = null

  if (!controlGesture.touchStarted) {
    controlGesture.touchStarted = true
    enqueueDirectTouchAction(actionDeviceId, {
      action: 'touchdown',
      x: controlGesture.startPoint.x,
      y: controlGesture.startPoint.y,
      pointer_id: 1
    }, {
      errorMessage: '按下失败，请检查云机连接'
    })
  }

  enqueueDirectTouchAction(actionDeviceId, {
      action: 'touchmove',
      x: nextPoint.x,
      y: nextPoint.y,
      pointer_id: 1
    },
    {
      errorMessage: '拖动失败，请检查云机连接'
    })
}

const handleControlPointerMove = (event) => {
  if (!controlGesture || controlGesture.pointerId !== event.pointerId || !activeDevice.value) {
    return
  }

  const point = mapControlPoint(event)
  if (!point) {
    return
  }

  controlGesture.lastPoint = point
  showControlTouchMarker(point)

  if (!controlGesture.directTouch) {
    return
  }

  controlMovePoint = point
  if (controlMoveTimer) {
    return
  }

  controlMoveTimer = window.setTimeout(() => {
    controlMoveTimer = null
    queueControlMove()
  }, CONTROL_MOVE_THROTTLE)
}

const handleControlPointerUp = async (event) => {
  const actionDeviceId = resolveControlActionId()
  if (!controlGesture || controlGesture.pointerId !== event.pointerId || !actionDeviceId) {
    return
  }

  event.preventDefault()
  const endPoint = mapControlPoint(event)
  const gesture = controlGesture
  const pendingMovePoint = controlMovePoint
  clearControlGesture()

  if (!endPoint) {
    return
  }

  const deltaX = Math.abs(event.clientX - gesture.startClientX)
  const deltaY = Math.abs(event.clientY - gesture.startClientY)
  const isTap = deltaX < 10 && deltaY < 10 && Date.now() - gesture.startedAt < 280

  showControlTouchMarker(endPoint)

  if (gesture.directTouch) {
    if (isTap) {
      await executeControlInteraction(
        `/api/v1/streaming/${actionDeviceId}/control/tap`,
        endPoint,
        {
          errorMessage: '点击失败，请检查云机连接',
          refreshPreview: true
        }
      )
      return
    }

    if (!gesture.touchStarted) {
      enqueueDirectTouchAction(actionDeviceId, {
        action: 'touchdown',
        x: gesture.startPoint.x,
        y: gesture.startPoint.y,
        pointer_id: 1
      }, {
        errorMessage: '按下失败，请检查云机连接'
      })
    }

    if (pendingMovePoint) {
      enqueueDirectTouchAction(actionDeviceId, {
        action: 'touchmove',
        x: pendingMovePoint.x,
        y: pendingMovePoint.y,
        pointer_id: 1
      },
      {
        errorMessage: '拖动失败，请检查云机连接'
      })
    }

    enqueueDirectTouchAction(actionDeviceId, {
      action: 'touchup',
      x: endPoint.x,
      y: endPoint.y,
      pointer_id: 1
    },
    {
      errorMessage: isTap ? '点击失败，请检查云机连接' : '抬起失败，请检查云机连接',
      refreshPreview: true
    })
    return
  }

  if (isTap) {
    await executeControlInteraction(
      `/api/v1/streaming/${actionDeviceId}/control/tap`,
      endPoint,
      { refreshPreview: true }
    )
    return
  }

  const swipeDistance = Math.hypot(endPoint.x - gesture.startPoint.x, endPoint.y - gesture.startPoint.y)
  const duration = clamp(Math.round(swipeDistance * 0.18), 180, 520)

  await executeControlInteraction(`/api/v1/streaming/${actionDeviceId}/control/swipe`, {
    x1: gesture.startPoint.x,
    y1: gesture.startPoint.y,
    x2: endPoint.x,
    y2: endPoint.y,
    duration
  }, { refreshPreview: true })
}

const handleControlPointerCancel = () => {
  clearControlGesture()
  resetDirectTouchQueue()
}

const sendKeyEvent = async (keycode) => {
  const actionDeviceId = resolveControlActionId()
  if (!actionDeviceId) {
    return
  }
  await executeControlRequest(
    `/api/v1/streaming/${actionDeviceId}/control/keyevent`,
    { keycode },
    {
      errorMessage: '按键发送失败'
    }
  )
}

const sendText = async () => {
  const actionDeviceId = resolveControlActionId()
  if (!actionDeviceId || !controlInput.value.trim()) {
    return
  }
  await executeControlRequest(
    `/api/v1/streaming/${actionDeviceId}/control/input`,
    {
      text: controlInput.value.trim()
    },
    {
      successMessage: '文本已发送',
      errorMessage: '文本发送失败'
    }
  )
  controlInput.value = ''
}

const buildQuickSwipePayload = (direction) => {
  const width = currentControlSize.value.width
  const height = currentControlSize.value.height
  const centerX = Math.round(width / 2)
  const centerY = Math.round(height / 2)
  const xInset = Math.round(width * 0.18)
  const yInset = Math.round(height * 0.16)

  const payloadByDirection = {
    up: {
      x1: centerX,
      y1: height - yInset,
      x2: centerX,
      y2: yInset
    },
    down: {
      x1: centerX,
      y1: yInset,
      x2: centerX,
      y2: height - yInset
    },
    left: {
      x1: width - xInset,
      y1: centerY,
      x2: xInset,
      y2: centerY
    },
    right: {
      x1: xInset,
      y1: centerY,
      x2: width - xInset,
      y2: centerY
    }
  }

  return payloadByDirection[direction] || payloadByDirection.up
}

const quickSwipeLabels = {
  up: '上滑',
  down: '下滑',
  left: '左滑',
  right: '右滑'
}

const sendQuickSwipe = async (direction) => {
  const actionDeviceId = resolveControlActionId()
  if (!actionDeviceId) {
    return
  }

  const payload = buildQuickSwipePayload(direction)
  await executeControlInteraction(`/api/v1/streaming/${actionDeviceId}/control/swipe`, {
    ...payload,
    duration: 220
  }, {
    errorMessage: `${quickSwipeLabels[direction] || '滑动'}失败`,
    refreshPreview: true
  })
}

const focusNearbyDevice = async (offset = 1) => {
  if (!controlVisible.value || !visibleHostDevices.value.length) {
    return
  }

  const currentIndex = activeDevicePosition.value >= 0 ? activeDevicePosition.value : 0
  const nextIndex = clamp(currentIndex + offset, 0, visibleHostDevices.value.length - 1)
  if (nextIndex === currentIndex) {
    return
  }

  const nextDevice = visibleHostDevices.value[nextIndex]
  if (!nextDevice) {
    return
  }

  focusDevice(nextDevice)
  resetProfileEditor(nextDevice)
  resetDirectTouchQueue()
  controlToolsExpanded.value = false
  startControlPreview(nextDevice)
}

const isTypingTarget = (target) => {
  if (!target) {
    return false
  }
  const tagName = String(target.tagName || '').toLowerCase()
  return (
    target.isContentEditable ||
    ['input', 'textarea', 'select'].includes(tagName) ||
    Boolean(target.closest?.('.el-input, .el-textarea, .el-select'))
  )
}

const handleControlHotkeys = (event) => {
  if (!controlVisible.value || !activeDevice.value || isTypingTarget(event.target)) {
    return
  }

  if (event.metaKey || event.ctrlKey || event.altKey) {
    return
  }

  const key = String(event.key || '')

  if (key === '[') {
    event.preventDefault()
    focusNearbyDevice(-1)
    return
  }

  if (key === ']') {
    event.preventDefault()
    focusNearbyDevice(1)
    return
  }

  if (key === 'ArrowUp') {
    event.preventDefault()
    sendQuickSwipe('up')
    return
  }

  if (key === 'ArrowDown') {
    event.preventDefault()
    sendQuickSwipe('down')
    return
  }

  if (key === 'ArrowLeft') {
    event.preventDefault()
    sendQuickSwipe('left')
    return
  }

  if (key === 'ArrowRight') {
    event.preventDefault()
    sendQuickSwipe('right')
    return
  }

  const lowerKey = key.toLowerCase()
  if (lowerKey === 'h') {
    event.preventDefault()
    sendKeyEvent(3)
  } else if (lowerKey === 'b') {
    event.preventDefault()
    sendKeyEvent(4)
  } else if (lowerKey === 'm') {
    event.preventDefault()
    sendKeyEvent(82)
  } else if (lowerKey === 't') {
    event.preventDefault()
    sendKeyEvent(187)
  } else if (lowerKey === 'r') {
    event.preventDefault()
    refreshCurrentPreview()
  } else if (lowerKey === 'f') {
    event.preventDefault()
    toggleWallFullscreen()
  }
}

const startInventoryTimer = () => {
  if (inventoryTimer) {
    window.clearInterval(inventoryTimer)
  }
  inventoryTimer = window.setInterval(() => {
    loadInventory({ syncOfficial: true })
  }, INVENTORY_POLL_INTERVAL)
}

const openTaskCenter = () => {
  router.push('/tasks')
}

const openBackupCenter = () => {
  router.push('/backups')
}

const syncWallFullscreenState = () => {
  isWallFullscreen.value = document.fullscreenElement === wallPageRef.value
  nextTick(updateSlotGridMetrics)
}

const enterWallFullscreen = async () => {
  if (!wallPageRef.value?.requestFullscreen) {
    ElMessage.warning('当前环境不支持全屏展示')
    return
  }

  await wallPageRef.value.requestFullscreen()
}

const exitWallFullscreen = async () => {
  if (document.fullscreenElement) {
    await document.exitFullscreen()
  }
}

const toggleWallFullscreen = async () => {
  try {
    if (isWallFullscreen.value) {
      await exitWallFullscreen()
    } else {
      await enterWallFullscreen()
    }
  } catch (error) {
    ElMessage.error('切换全屏失败，请重试')
  }
}

watch(boardDevices, () => {
  syncSelectionState()
  syncSessionMetadata()
  scheduleAutoPreview()
  updateScreenshotPolling()
  nextTick(updateSlotGridMetrics)
})

watch(deviceScope, () => {
  loadInventory({ syncOfficial: true })
})

watch(selectedHostKey, () => {
  selectedDevices.value = []
  syncSelectionState()
  syncSelectedSlotClouds()
  scheduleAutoPreview()
  updateScreenshotPolling()
  nextTick(updateSlotGridMetrics)
})

watch(gridRows, () => {
  scheduleAutoPreview({ force: true })
  nextTick(updateSlotGridMetrics)
})

watch(activeDeviceId, () => {
  clearControlGesture()
  resetDirectTouchQueue()
  resetProfileEditor(activeDevice.value)
  updateScreenshotPolling()
})

watch(controlVisible, (visible) => {
  if (!visible) {
    controlOpenTaskToken += 1
    clearControlGesture()
    resetDirectTouchQueue()
    controlRealtimeLoading.value = false
    controlToolsExpanded.value = false
  }
})

watch(streamMode, () => {
  if (!streamQualityOptions.value.some((item) => item.value === streamQuality.value)) {
    streamQuality.value = 'high'
  }

  selectedDevices.value = selectedDevices.value.filter((deviceId) => {
    const device = runningBoardDevices.value.find((item) => item.id === deviceId)
    return device ? canSelectDevice(device) : false
  })

  scheduleAutoPreview({ force: true })
})

watch(streamQuality, () => {
  scheduleAutoPreview({ force: true })
})

watch(isWallFullscreen, () => {
  scheduleAutoPreview({ force: true })
  nextTick(updateSlotGridMetrics)
})

watch(
  () => wallDisplayDevices.value.map((device) => device.id).join(','),
  () => {
    scheduleAutoPreview({ force: true })
    updateScreenshotPolling()
    nextTick(updateSlotGridMetrics)
  }
)

onMounted(async () => {
  await Promise.all([
    loadInventory({ syncOfficial: true }),
    loadSlotManagement({ syncBefore: true }),
    loadXhsAppJobs()
  ])
  connectBackupSocket()
  await nextTick()
  updateSlotGridMetrics()
  if (typeof ResizeObserver !== 'undefined') {
    slotGridResizeObserver = new ResizeObserver(() => {
      updateSlotGridMetrics()
    })
    if (slotGridWrapRef.value) {
      slotGridResizeObserver.observe(slotGridWrapRef.value)
    }
  } else {
    window.addEventListener('resize', updateSlotGridMetrics)
  }
  window.addEventListener('keydown', handleControlHotkeys)
  document.addEventListener('fullscreenchange', syncWallFullscreenState)
  startInventoryTimer()
})

onUnmounted(() => {
  manualBackupSocketClose = true
  clearBackupSocketTimers()
  if (backupSocket) {
    backupSocket.close()
    backupSocket = null
  }
  revokeProfilePreview()
  clearControlGesture()
  resetDirectTouchQueue()
  if (controlMarkerTimer) {
    window.clearTimeout(controlMarkerTimer)
    controlMarkerTimer = null
  }
  if (autoPreviewTimer) {
    window.clearTimeout(autoPreviewTimer)
    autoPreviewTimer = null
  }
  if (controlPreviewRefreshTimer) {
    window.clearTimeout(controlPreviewRefreshTimer)
    controlPreviewRefreshTimer = null
  }
  if (controlPreviewSettleTimer) {
    window.clearTimeout(controlPreviewSettleTimer)
    controlPreviewSettleTimer = null
  }
  if (inventoryTimer) {
    window.clearInterval(inventoryTimer)
    inventoryTimer = null
  }
  if (slotGridResizeObserver) {
    slotGridResizeObserver.disconnect()
    slotGridResizeObserver = null
  } else {
    window.removeEventListener('resize', updateSlotGridMetrics)
  }
  window.removeEventListener('keydown', handleControlHotkeys)
  document.removeEventListener('fullscreenchange', syncWallFullscreenState)
  if (screenshotTimer) {
    window.clearInterval(screenshotTimer)
    screenshotTimer = null
  }
})
</script>

<style scoped>
.streaming-console-card :deep(.el-card__body) {
  padding: 20px;
}

.page-alert {
  margin-top: 10px;
}

.streaming-page :deep(.el-input__wrapper),
.streaming-page :deep(.el-select__wrapper) {
  border-radius: 16px;
  background: rgba(12, 21, 35, 0.92);
  color: #eef5ff;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08) !important;
}

.streaming-page :deep(.el-input__wrapper.is-focus),
.streaming-page :deep(.el-select__wrapper.is-focused) {
  box-shadow: inset 0 0 0 1px rgba(86, 140, 255, 0.54) !important;
}

.streaming-page :deep(.el-input__inner),
.streaming-page :deep(.el-select__selected-item),
.streaming-page :deep(.el-select__placeholder) {
  color: #eef5ff;
}

.streaming-page {
  gap: 16px;
}

.stream-ops-shell,
.stream-wall-card {
  border-radius: 30px;
  border: 1px solid rgba(154, 175, 201, 0.14);
  background:
    radial-gradient(circle at top right, rgba(82, 132, 255, 0.14), transparent 28%),
    linear-gradient(180deg, rgba(8, 14, 25, 0.98), rgba(11, 18, 32, 0.98));
  box-shadow: 0 24px 60px rgba(4, 9, 18, 0.38);
}

.stream-ops-shell {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 18px 20px 20px;
}

.stream-ops-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 18px;
  align-items: end;
  padding-bottom: 16px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.stream-ops-bar__copy {
  min-width: 0;
}

.stream-ops-kicker,
.stream-wall-kicker {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  background: rgba(88, 133, 255, 0.14);
  color: #b9ccff;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.stream-ops-title-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.stream-ops-title {
  margin: 0;
  color: #f7fbff;
  font-size: clamp(30px, 3.2vw, 38px);
  font-weight: 800;
  letter-spacing: -0.05em;
  line-height: 1;
}

.stream-ops-source {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 12px;
  border-radius: 999px;
  background: rgba(37, 184, 119, 0.12);
  color: #8ef0c5;
  font-size: 12px;
  font-weight: 700;
}

.stream-ops-source.danger {
  background: rgba(227, 92, 92, 0.12);
  color: #ffb4b4;
}

.stream-ops-note {
  margin: 10px 0 0;
  max-width: 760px;
  color: rgba(223, 233, 247, 0.68);
  font-size: 13px;
  line-height: 1.72;
}

.stream-ops-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(110px, 1fr));
  gap: 10px;
}

.stream-ops-stat {
  min-width: 110px;
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(255, 255, 255, 0.06);
  background: rgba(255, 255, 255, 0.04);
}

.stream-ops-stat span {
  display: block;
  color: rgba(223, 233, 247, 0.58);
  font-size: 11px;
  font-weight: 700;
}

.stream-ops-stat strong {
  display: block;
  margin-top: 10px;
  color: #f7fbff;
  font-size: 28px;
  line-height: 1;
  letter-spacing: -0.05em;
}

.stream-ops-stat.danger strong {
  color: #ffb4b4;
}

.stream-ops-grid {
  display: grid;
  grid-template-columns: minmax(240px, 1.15fr) repeat(2, minmax(180px, 0.8fr)) minmax(260px, 1fr);
  align-items: end;
  gap: 12px;
}

.toolbar-field,
.toolbar-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.toolbar-group {
  flex: 0 0 auto;
}

.toolbar-group--compact {
  width: 180px;
}

.toolbar-field--host {
  min-width: 220px;
}

.toolbar-field--search {
  min-width: 240px;
}

.stream-ops-grid :deep(.el-input),
.stream-ops-grid :deep(.el-select) {
  width: 100%;
}

.stream-ops-grid :deep(.el-input__wrapper),
.stream-ops-grid :deep(.el-select__wrapper) {
  min-height: 46px;
  height: 46px;
}

.stream-ops-grid .stage-search {
  display: block;
  flex: 0 0 auto;
  height: auto;
}

.toolbar-label {
  color: rgba(223, 233, 247, 0.56);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.stream-ops-footer {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  padding-top: 14px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.stream-ops-stack,
.stream-ops-actions,
.stream-ops-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.stream-ops-stack {
  align-items: flex-end;
}

.stream-ops-actions {
  justify-content: flex-end;
}

.mode-switch,
.density-group {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border-radius: 18px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
}

.density-group {
  flex-wrap: wrap;
  max-width: 100%;
  gap: 6px;
}

.mode-button,
.density-button {
  border: 0;
  border-radius: 14px;
  background: transparent;
  color: rgba(223, 233, 247, 0.6);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: background-color 160ms ease, color 160ms ease, box-shadow 160ms ease;
}

.mode-button {
  padding: 10px 14px;
}

.density-button {
  min-width: 56px;
  padding: 8px 10px;
}

.mode-button.active,
.density-button.active {
  background: rgba(88, 133, 255, 0.18);
  color: #f7fbff;
  box-shadow: inset 0 0 0 1px rgba(109, 150, 255, 0.16);
}

.stream-ops-summary {
  margin-top: -2px;
}

.summary-chip,
.wall-meta-pill {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.06);
  color: rgba(223, 233, 247, 0.72);
  font-size: 12px;
  font-weight: 700;
}

.summary-chip--danger,
.wall-meta-pill.danger {
  background: rgba(227, 92, 92, 0.12);
  border-color: rgba(227, 92, 92, 0.12);
  color: #ffb4b4;
}

.summary-chip--muted {
  font-weight: 600;
  color: rgba(223, 233, 247, 0.52);
}

.stream-wall-card {
  padding: 18px;
}

.stream-wall-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.stream-wall-head__copy h3 {
  margin: 10px 0 0;
  color: #f7fbff;
  font-size: 28px;
  font-weight: 800;
  line-height: 1.06;
  letter-spacing: -0.04em;
  word-break: break-all;
}

.stream-wall-head__copy p {
  margin: 8px 0 0;
  color: rgba(223, 233, 247, 0.66);
  font-size: 13px;
  line-height: 1.7;
}

.stream-wall-head__meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.sidebar-top,
.sidebar-section-head,
.host-card-row,
.stage-control-row,
.stage-control-actions,
.stage-batch-bar,
.batch-actions,
.slot-card-head,
.slot-preview-topbar,
.slot-preview-footer,
.control-preview-head,
.control-preview-actions {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.sidebar-title,
.sidebar-section-title,
.batch-title,
.detail-card-title {
  color: #1b2a3b;
  font-size: 16px;
  font-weight: 700;
}

.sidebar-subtitle,
.sidebar-section-note,
.batch-subtitle,
.stage-host-subtitle,
.control-preview-subtitle {
  color: #6d7d91;
  font-size: 12px;
  line-height: 1.7;
}

.sidebar-source {
  flex-shrink: 0;
  padding: 8px 12px;
  border-radius: 999px;
  background: rgba(32, 118, 92, 0.1);
  color: #1f7e67;
  font-size: 12px;
  font-weight: 700;
}

.sidebar-source.danger {
  background: rgba(189, 76, 76, 0.1);
  color: #bc4d4d;
}

.sidebar-view-switch,
.mode-switch,
.density-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border-radius: 18px;
  background: rgba(16, 54, 85, 0.06);
}

.density-group {
  flex-wrap: wrap;
  max-width: 100%;
  gap: 6px;
}

.sidebar-view-button,
.mode-button,
.density-button {
  border: 0;
  border-radius: 14px;
  background: transparent;
  color: #617182;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: background-color 160ms ease, color 160ms ease, box-shadow 160ms ease;
}

.sidebar-view-button,
.mode-button {
  padding: 10px 14px;
}

.profile-upload-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.profile-file-input {
  display: none;
}

.profile-inline-preview {
  width: 112px;
  height: 112px;
  object-fit: cover;
  border-radius: 16px;
  border: 1px solid rgba(18, 56, 87, 0.12);
  box-shadow: 0 10px 24px rgba(18, 56, 87, 0.08);
}

.density-button {
  min-width: 56px;
  padding: 8px 10px;
}

.sidebar-view-button.active,
.mode-button.active,
.density-button.active {
  background: #ffffff;
  color: #1d4f94;
  box-shadow: 0 10px 24px rgba(20, 64, 111, 0.12);
}

.sidebar-overview {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.sidebar-stat-card {
  padding: 14px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.88);
  border: 1px solid rgba(18, 56, 87, 0.08);
}

.sidebar-stat-card span {
  color: #728396;
  font-size: 12px;
}

.sidebar-stat-card strong {
  display: block;
  margin-top: 10px;
  color: #1b2a3b;
  font-size: 24px;
  font-weight: 800;
}

.sidebar-stat-card.accent {
  background: linear-gradient(135deg, rgba(44, 123, 217, 0.1), rgba(22, 149, 140, 0.08));
}

.host-list,
.device-roster {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.host-card,
.roster-card {
  width: 100%;
  border: 1px solid rgba(18, 56, 87, 0.08);
  background: rgba(255, 255, 255, 0.96);
  text-align: left;
  cursor: pointer;
  transition: transform 160ms ease, box-shadow 160ms ease, border-color 160ms ease;
}

.host-card {
  padding: 14px;
  border-radius: 18px;
}

.roster-card {
  display: grid;
  grid-template-columns: 42px minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 16px;
}

.host-card:hover,
.roster-card:hover {
  transform: translateY(-1px);
  border-color: rgba(42, 104, 183, 0.2);
  box-shadow: 0 14px 30px rgba(18, 56, 87, 0.08);
}

.host-card.active,
.roster-card.active {
  border-color: rgba(42, 104, 183, 0.34);
  box-shadow: 0 18px 34px rgba(42, 104, 183, 0.12);
}

.host-card-title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.host-card-title {
  color: #1b2a3b;
  font-size: 15px;
  font-weight: 700;
  line-height: 1.5;
  word-break: break-all;
}

.host-status-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #d0d9e3;
  flex-shrink: 0;
}

.host-status-dot.online {
  background: #2cb585;
  box-shadow: 0 0 0 6px rgba(44, 181, 133, 0.12);
}

.host-slot-count {
  flex-shrink: 0;
  padding: 6px 10px;
  border-radius: 999px;
  background: rgba(44, 123, 217, 0.08);
  color: #2c6db8;
  font-size: 12px;
  font-weight: 700;
}

.host-card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 8px;
  color: #708093;
  font-size: 12px;
}

.host-progress {
  width: 100%;
  height: 8px;
  margin-top: 12px;
  border-radius: 999px;
  background: rgba(18, 56, 87, 0.06);
  overflow: hidden;
}

.host-progress span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #4b8ef9, #34b59a);
}

.roster-slot {
  width: 42px;
  height: 42px;
  display: grid;
  place-items: center;
  border-radius: 14px;
  background: rgba(44, 109, 184, 0.1);
  color: #225b96;
  font-size: 16px;
  font-weight: 800;
}

.roster-body {
  min-width: 0;
}

.roster-name {
  color: #1b2a3b;
  font-size: 14px;
  font-weight: 700;
  line-height: 1.4;
}

.roster-subtitle {
  margin-top: 4px;
  color: #728396;
  font-size: 12px;
  line-height: 1.5;
  word-break: break-all;
}

.roster-side {
  display: flex;
  align-items: center;
}

.roster-stream,
.preview-state-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 26px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
}

.is-success {
  background: rgba(44, 181, 133, 0.12);
  color: #1c8a63;
}

.is-warning {
  background: rgba(244, 167, 67, 0.14);
  color: #b16b10;
}

.is-danger {
  background: rgba(214, 88, 88, 0.12);
  color: #bf4747;
}

.is-primary {
  background: rgba(61, 124, 223, 0.12);
  color: #2d6eca;
}

.is-info {
  background: rgba(18, 56, 87, 0.08);
  color: #4f6477;
}

.is-neutral {
  background: rgba(18, 56, 87, 0.08);
  color: #728396;
}

.sidebar-footnote {
  display: flex;
  flex-direction: column;
  gap: 4px;
  color: #728396;
  font-size: 12px;
  line-height: 1.6;
}

.stage-top {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(360px, 0.9fr);
  align-items: start;
  gap: 16px;
  margin-bottom: 16px;
}

.stage-host-panel,
.stage-control-panel,
.stage-batch-bar {
  border-radius: 24px;
}

.stage-host-panel {
  padding: 22px 24px;
  background:
    radial-gradient(circle at right top, rgba(120, 215, 207, 0.2), transparent 26%),
    linear-gradient(135deg, #163453 0%, #1d5b82 100%);
  color: #f6fbff;
}

.stage-host-kicker {
  color: rgba(246, 251, 255, 0.72);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.stage-host-title {
  margin-top: 12px;
  font-size: 30px;
  font-weight: 800;
  line-height: 1.2;
  word-break: break-all;
}

.stage-host-subtitle {
  margin-top: 12px;
  color: rgba(246, 251, 255, 0.78);
  font-size: 13px;
}

.stage-host-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 18px;
}

.stage-control-panel,
.stage-batch-bar,
.slot-card,
.control-preview-panel,
.detail-card {
  border: 1px solid rgba(18, 56, 87, 0.08);
  background: rgba(255, 255, 255, 0.98);
  box-shadow: 0 18px 40px rgba(18, 56, 87, 0.05);
}

.stage-control-panel {
  padding: 20px;
}

.stage-control-row {
  flex-wrap: wrap;
}

.stage-control-row--secondary {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid rgba(18, 56, 87, 0.08);
}

.field-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  flex: 1 1 280px;
}

.field-group--compact {
  flex: 0 0 180px;
}

.field-label,
.density-label {
  color: #758699;
  font-size: 12px;
  font-weight: 700;
}

.field-select {
  width: 100%;
}

.stage-inline-status {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.meta-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 0 12px;
  border-radius: 999px;
  background: rgba(18, 56, 87, 0.06);
  color: #536779;
  font-size: 12px;
  font-weight: 700;
}

.meta-pill.strong {
  background: rgba(255, 255, 255, 0.16);
  color: #ffffff;
}

.meta-pill.alert {
  background: rgba(214, 88, 88, 0.12);
  color: #bf4747;
}

.stage-batch-bar {
  padding: 18px 20px;
  margin-bottom: 16px;
}

.batch-copy {
  min-width: 0;
}

.batch-title {
  font-size: 15px;
}

.batch-subtitle {
  margin-top: 6px;
}

.batch-actions,
.stage-control-actions {
  flex-wrap: wrap;
  justify-content: flex-end;
}

.stage-filter-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}

.stage-search {
  flex: 1 1 380px;
}

.stage-filter-select {
  width: 190px;
}

.slot-grid-wrap {
  overflow: hidden;
}

.slot-grid {
  display: grid;
  gap: 16px;
  width: 100%;
  min-width: 0;
  align-items: start;
}

.slot-card {
  min-width: 0;
  overflow: hidden;
  border-radius: 18px;
  transition:
    transform 180ms ease,
    border-color 180ms ease,
    box-shadow 180ms ease,
    opacity 180ms ease;
}

.slot-card:hover {
  transform: translateY(-2px);
  border-color: rgba(45, 110, 202, 0.22);
  box-shadow: 0 22px 46px rgba(18, 56, 87, 0.1);
}

.slot-card.active {
  border-color: rgba(45, 110, 202, 0.42);
  box-shadow: 0 0 0 3px rgba(45, 110, 202, 0.1), 0 22px 46px rgba(18, 56, 87, 0.1);
}

.slot-card.selected {
  box-shadow: 0 0 0 3px rgba(44, 181, 133, 0.12), 0 22px 46px rgba(18, 56, 87, 0.08);
}

.slot-card.error {
  border-color: rgba(214, 88, 88, 0.2);
  box-shadow: 0 0 0 2px rgba(214, 88, 88, 0.08), 0 22px 46px rgba(18, 56, 87, 0.08);
}

.slot-card.streaming .slot-preview {
  box-shadow: inset 0 0 0 1px rgba(44, 181, 133, 0.16);
}

.slot-card.offline {
  opacity: 0.82;
}

.slot-card.is-slot-placeholder {
  cursor: default;
}

.slot-card.is-slot-placeholder:hover {
  transform: none;
  border-color: rgba(18, 56, 87, 0.1);
  box-shadow: 0 16px 32px rgba(18, 56, 87, 0.08);
}

.slot-card.connecting .slot-preview {
  animation: pulse-stream 1.8s ease infinite;
}

.slot-card-head {
  padding: 10px 12px;
  border-bottom: 1px solid rgba(18, 56, 87, 0.08);
}

.slot-head-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.slot-label-group {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.slot-index {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border-radius: 10px;
  background: rgba(45, 110, 202, 0.1);
  color: #245e99;
  font-size: 14px;
  font-weight: 800;
  flex-shrink: 0;
}

.slot-name {
  color: #1b2a3b;
  font-size: 15px;
  font-weight: 700;
}

.slot-head-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

.slot-group-badge {
  max-width: 120px;
  padding: 6px 10px;
  border-radius: 999px;
  background: rgba(18, 56, 87, 0.06);
  color: #5f7286;
  font-size: 12px;
  font-weight: 700;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.slot-preview,
.control-preview-stage {
  position: relative;
  background: #09121d;
}

.slot-preview {
  cursor: pointer;
}

.slot-preview-media {
  position: relative;
  width: 100%;
  aspect-ratio: var(--slot-screen-aspect, 9 / 19.5);
  max-height: var(--slot-screen-max-height, none);
  background: #09121d;
  overflow: hidden;
}

.slot-preview-frame,
.slot-preview-image {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  border: 0;
  background: #000;
}

.slot-preview-frame,
.slot-preview-image,
.drawer-preview-frame,
.drawer-preview-image {
  pointer-events: none;
}

.slot-preview-image {
  object-fit: cover;
  object-position: center;
}

.drawer-preview-frame,
.drawer-preview-image {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  border: 0;
  background: #000;
}

.drawer-preview-image {
  object-fit: cover;
  object-position: center;
}

.slot-preview-topbar {
  position: absolute;
  top: 6px;
  left: 6px;
  right: 6px;
  z-index: 2;
}

.preview-state-text {
  padding: 5px 9px;
  border-radius: 999px;
  background: rgba(9, 18, 29, 0.54);
  color: rgba(255, 255, 255, 0.86);
  font-size: 11px;
  font-weight: 700;
}

.slot-preview-footer {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 2;
  padding: 12px 8px 8px;
  background: linear-gradient(180deg, transparent, rgba(9, 18, 29, 0.76));
  color: rgba(255, 255, 255, 0.88);
  font-size: 11px;
  font-weight: 600;
  align-items: flex-end;
}

.slot-placeholder,
.drawer-preview-placeholder {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  text-align: center;
  background:
    radial-gradient(circle at top, rgba(111, 174, 255, 0.22), transparent 34%),
    linear-gradient(180deg, rgba(16, 29, 44, 0.98), rgba(7, 11, 16, 0.98));
  color: rgba(255, 255, 255, 0.88);
}

.slot-placeholder--danger {
  background:
    radial-gradient(circle at top, rgba(214, 88, 88, 0.18), transparent 34%),
    linear-gradient(180deg, rgba(25, 18, 24, 0.98), rgba(12, 10, 12, 0.98));
}

.slot-placeholder-inner {
  padding: 0 14px;
}

.slot-placeholder-title {
  font-size: 14px;
  font-weight: 700;
  line-height: 1.3;
}

.slot-placeholder-text,
.placeholder-name {
  margin-top: 6px;
  font-size: 11px;
  line-height: 1.6;
}

.slot-body {
  padding: 8px 12px 6px;
}

.slot-meta-subline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 4px;
  color: #6f8093;
  font-size: 11px;
  line-height: 1.5;
}

.slot-device-name {
  color: #1b2a3b;
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 800;
  line-height: 1.4;
}

.slot-meta-ellipsis {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.slot-actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  padding: 0 12px 10px;
}

.slot-card.compact .slot-body {
  padding: 6px 10px 4px;
}

.slot-card.compact .slot-actions {
  padding: 0 10px 10px;
}

.slot-card.dense .slot-card-head {
  padding: 8px 10px;
}

.slot-card.dense .slot-index {
  width: 24px;
  height: 24px;
  border-radius: 8px;
  font-size: 13px;
}

.slot-card.dense .slot-name {
  font-size: 14px;
}

.slot-card.dense .slot-preview-footer {
  padding: 10px 8px 8px;
  font-size: 10px;
}

.slot-card.dense .slot-body {
  padding: 6px 10px 4px;
}

.slot-card.dense .slot-device-name {
  font-size: 12px;
}

.slot-card.dense .slot-meta-subline {
  font-size: 10px;
  gap: 8px;
}

.slot-card.dense .slot-actions {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
  padding: 0 10px 10px;
}

.slot-card.dense .slot-actions > :nth-child(3):last-child {
  grid-column: 1 / -1;
}

.slot-actions :deep(.el-button) {
  width: 100%;
  margin: 0;
}

.control-drawer :deep(.el-drawer) {
  background:
    radial-gradient(circle at top left, rgba(92, 160, 255, 0.08), transparent 18%),
    linear-gradient(180deg, #f7fafe 0%, #f3f7fc 100%);
}

.control-drawer :deep(.el-drawer__header) {
  margin-bottom: 0;
  padding: 20px 28px 0;
}

.control-drawer :deep(.el-drawer__body) {
  padding: 18px 28px 28px;
  overflow: hidden;
}

.control-drawer-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(260px, 320px);
  gap: 16px;
  min-height: calc(100vh - 96px);
}

.control-drawer-layout--tools-hidden {
  grid-template-columns: minmax(0, 1fr);
}

.control-preview-panel,
.detail-card {
  border-radius: 24px;
}

.control-preview-panel {
  overflow: hidden;
}

.control-preview-head {
  padding: 20px 22px 14px;
}

.control-preview-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.control-mode-switch,
.control-action-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.control-preview-title {
  color: #1b2a3b;
  font-size: 24px;
  font-weight: 800;
  line-height: 1.3;
}

.control-preview-note {
  padding: 0 22px 16px;
  color: #6f8093;
  font-size: 13px;
  line-height: 1.7;
}

.control-preview-stage {
  display: grid;
  place-items: center;
  min-height: calc(100vh - 210px);
  padding: 16px 16px 12px;
  background:
    radial-gradient(circle at top, rgba(93, 148, 255, 0.16), transparent 28%),
    linear-gradient(180deg, #0d1826 0%, #09121d 100%);
}

.control-preview-screen {
  position: relative;
  width: auto;
  max-width: min(100%, 920px);
  height: min(calc(100vh - 246px), 860px);
  aspect-ratio: var(--control-screen-aspect, 9 / 19.5);
  overflow: hidden;
  border-radius: 30px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.02), rgba(255, 255, 255, 0)),
    #000;
  box-shadow:
    0 28px 60px rgba(0, 0, 0, 0.34),
    inset 0 0 0 1px rgba(255, 255, 255, 0.04);
  isolation: isolate;
}

.drawer-preview-placeholder--inline {
  padding: 24px;
}

.control-touch-layer {
  position: absolute;
  inset: 0;
  z-index: 3;
  touch-action: none;
  user-select: none;
  cursor: crosshair;
}

.control-touch-hint {
  position: absolute;
  left: 50%;
  bottom: 14px;
  transform: translateX(-50%);
  padding: 8px 12px;
  border-radius: 999px;
  background: rgba(9, 18, 29, 0.72);
  color: rgba(255, 255, 255, 0.88);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.01em;
  white-space: nowrap;
  pointer-events: none;
}

.control-touch-marker {
  position: absolute;
  width: 18px;
  height: 18px;
  border-radius: 999px;
  border: 2px solid rgba(255, 255, 255, 0.92);
  background: rgba(76, 157, 255, 0.28);
  box-shadow: 0 0 0 8px rgba(76, 157, 255, 0.14);
  transform: translate(-50%, -50%);
  pointer-events: none;
}

.control-preview-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 16px 22px 20px;
  color: #6f8093;
  font-size: 12px;
  line-height: 1.6;
}

.control-compact-dock {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 10px;
  padding: 0 22px 20px;
}

.control-side-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.detail-card {
  padding: 18px;
}

.quick-action-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.quick-action-grid :deep(.el-button),
.detail-actions :deep(.el-button),
.control-preview-actions :deep(.el-button),
.batch-actions :deep(.el-button),
.stage-control-actions :deep(.el-button) {
  margin: 0;
}

.detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 14px;
}

.info-note {
  padding: 12px 14px;
  border-radius: 14px;
  background: rgba(18, 56, 87, 0.05);
  color: #6f8093;
  font-size: 13px;
  line-height: 1.7;
}

.info-note + .info-note {
  margin-top: 10px;
}

.publish-result-card {
  margin-top: 14px;
  padding: 14px 16px;
  border-radius: 16px;
  background: linear-gradient(180deg, rgba(245, 249, 255, 0.96), rgba(235, 244, 255, 0.92));
  border: 1px solid rgba(45, 110, 202, 0.12);
}

.publish-result-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.publish-result-label {
  color: #245d98;
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.04em;
}

.publish-result-mode {
  color: #6f8093;
  font-size: 12px;
  font-weight: 700;
}

.publish-result-status {
  margin-top: 10px;
  color: #1b2a3b;
  font-size: 14px;
  font-weight: 700;
  line-height: 1.6;
}

.publish-result-link {
  display: block;
  margin-top: 10px;
  color: #2d6eca;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.7;
  word-break: break-all;
}

.publish-result-meta {
  margin-top: 10px;
  color: #728396;
  font-size: 12px;
  line-height: 1.6;
  word-break: break-all;
}

.streaming-page :deep(.el-button:not(.el-button--primary)) {
  background: rgba(255, 255, 255, 0.04);
  border-color: rgba(255, 255, 255, 0.08);
  color: #eef5ff;
}

.streaming-page :deep(.el-button:not(.el-button--primary):hover) {
  background: rgba(255, 255, 255, 0.08);
  border-color: rgba(115, 154, 255, 0.24);
  color: #ffffff;
}

.streaming-page :deep(.el-button--primary) {
  --el-button-bg-color: #4d79ff;
  --el-button-border-color: #4d79ff;
  --el-button-hover-bg-color: #6288ff;
  --el-button-hover-border-color: #6288ff;
  --el-button-active-bg-color: #406ef7;
  --el-button-active-border-color: #406ef7;
}

.slot-card,
.control-preview-panel,
.detail-card {
  border-color: rgba(255, 255, 255, 0.08);
  background: rgba(13, 22, 37, 0.92);
  box-shadow: none;
}

.slot-card {
  border-radius: 20px;
}

.slot-card:hover {
  transform: translateY(-2px);
  border-color: rgba(101, 142, 255, 0.28);
  box-shadow: 0 18px 34px rgba(4, 9, 18, 0.28);
}

.slot-card.active {
  border-color: rgba(101, 142, 255, 0.48);
  box-shadow: 0 0 0 1px rgba(101, 142, 255, 0.2), 0 20px 38px rgba(4, 9, 18, 0.3);
}

.slot-card.selected {
  box-shadow: 0 0 0 1px rgba(84, 222, 173, 0.28), 0 20px 38px rgba(4, 9, 18, 0.28);
}

.slot-card.error {
  border-color: rgba(227, 92, 92, 0.28);
  box-shadow: 0 0 0 1px rgba(227, 92, 92, 0.12), 0 20px 38px rgba(4, 9, 18, 0.28);
}

.slot-card-head,
.control-preview-head {
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.slot-index {
  background: rgba(88, 133, 255, 0.16);
  color: #dce7ff;
}

.slot-name,
.slot-device-name,
.detail-card-title,
.control-preview-title,
.publish-result-status {
  color: #f7fbff;
}

.slot-meta-subline,
.control-preview-subtitle,
.control-preview-note,
.control-preview-footer,
.info-note,
.publish-result-mode,
.publish-result-meta,
.slot-group-badge {
  color: rgba(223, 233, 247, 0.64);
}

.slot-group-badge,
.info-note {
  background: rgba(255, 255, 255, 0.04);
}

.slot-preview-topbar,
.slot-preview-footer {
  backdrop-filter: blur(10px);
}

.preview-state-text {
  background: rgba(7, 12, 20, 0.72);
}

.slot-body {
  padding-top: 10px;
}

.control-drawer :deep(.el-drawer) {
  background:
    linear-gradient(90deg, rgba(32, 39, 54, 0.96), rgba(32, 39, 54, 0.96)) center / calc(100% - 48px) calc(100% - 76px) no-repeat,
    linear-gradient(180deg, #f6f8fb 0%, #eef2f7 100%);
}

.control-drawer :deep(.el-drawer__title) {
  color: #f7fbff;
}

.control-drawer :deep(.el-drawer__header) {
  display: none;
}

.control-drawer :deep(.el-drawer__body) {
  padding: 14px 18px;
  overflow: hidden;
}

.control-drawer .control-drawer-layout {
  min-height: calc(100vh - 28px);
}

.control-drawer-layout--tools-hidden.control-drawer-layout {
  min-height: 100vh;
  height: 100vh;
  gap: 0;
  margin: -53px -18px -14px;
  width: 100vw;
}

.control-drawer-layout--tools-hidden .control-preview-panel.control-window {
  height: 100vh;
  min-height: 0;
  border: 0;
  border-radius: 0;
  background: #020712;
  box-shadow: none;
}

.control-drawer-layout--tools-hidden .control-window-titlebar {
  position: absolute;
  left: 18px;
  top: 14px;
  z-index: 22;
  width: auto;
  max-width: calc(100vw - 210px);
  min-height: 0;
  padding: 10px 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 18px;
  background: rgba(2, 7, 18, 0.72);
  backdrop-filter: blur(16px);
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.24);
}

.control-drawer-layout--tools-hidden .control-window-dot {
  display: none;
}

.control-drawer-layout--tools-hidden .control-window-heading {
  margin-left: 0;
  color: #ffffff;
  font-size: 18px;
}

.control-drawer-layout--tools-hidden .control-window-titlebar__right {
  display: none;
}

.control-drawer-layout--tools-hidden .control-monitor-card {
  margin: 0;
  flex: 1 1 auto;
  height: 100%;
  min-height: 0;
  border: 0;
  border-radius: 0;
  background: #020712;
  box-shadow: none;
}

.control-drawer-layout--tools-hidden .control-monitor-card__head {
  position: absolute;
  right: 18px;
  top: 14px;
  z-index: 24;
  min-height: 0;
  padding: 8px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 999px;
  background: rgba(2, 7, 18, 0.72);
  backdrop-filter: blur(16px);
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.24);
}

.control-drawer-layout--tools-hidden .control-live-title {
  display: none;
}

.control-drawer-layout--tools-hidden .control-monitor-card__actions {
  gap: 6px;
  flex-wrap: nowrap;
}

.control-drawer-layout--tools-hidden .control-mode-chip {
  min-height: 34px;
  padding: 0 12px;
  border-color: rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.9);
}

.control-drawer-layout--tools-hidden .control-mode-chip.is-active {
  border-color: rgba(255, 255, 255, 0.2);
  background: #ffffff;
  color: #111827;
}

.control-drawer-layout--tools-hidden .control-preview-stage {
  height: 100vh;
  min-height: 0;
  padding: 0;
  background: #020712;
}

.control-drawer-layout--tools-hidden .control-stage-surface {
  height: 100vh;
  padding: 0;
}

.control-drawer-layout--tools-hidden .control-phone-screen {
  max-width: min(92vw, calc((100vh - 24px) * var(--control-screen-aspect, 9 / 19.5)));
  height: calc(100vh - 24px);
  min-height: 0;
  border-width: 8px;
  border-color: rgba(255, 255, 255, 0.08);
  border-radius: 32px;
  box-shadow: 0 34px 90px rgba(0, 0, 0, 0.52);
}

.control-drawer-layout--tools-hidden .control-phone-viewport {
  border-radius: 22px;
}

.control-drawer-layout--tools-hidden .control-bottom-dock {
  left: auto;
  right: 18px;
  bottom: 18px;
  min-height: 0;
  width: auto;
  padding: 8px;
  border-radius: 18px;
  background: rgba(15, 23, 42, 0.72);
  backdrop-filter: blur(16px);
}

.control-drawer-layout--tools-hidden .control-bottom-copy {
  display: none;
}

.publish-result-card {
  background: rgba(77, 121, 255, 0.08);
  border-color: rgba(109, 150, 255, 0.18);
}

.publish-result-label,
.publish-result-link {
  color: #aecaFF;
}

.control-window {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 36px);
  min-height: 620px;
  overflow: hidden;
  border-radius: 30px;
  background: #ffffff;
  border: 1px solid rgba(207, 216, 226, 0.9);
  box-shadow:
    0 26px 80px rgba(15, 23, 42, 0.2),
    inset 0 0 0 1px rgba(255, 255, 255, 0.8);
}

.control-window-titlebar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  min-height: 112px;
  padding: 22px 34px;
  border-bottom: 1px solid rgba(217, 225, 236, 0.9);
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.98), rgba(249, 251, 254, 0.98));
}

.control-window-titlebar__left,
.control-window-titlebar__right {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.control-window-titlebar__right {
  justify-content: flex-end;
  flex-wrap: wrap;
}

.control-window-dot {
  width: 24px;
  height: 24px;
  border-radius: 999px;
  flex: 0 0 auto;
}

.control-window-dot--red {
  background: #ff5f57;
  border: 1px solid #e04740;
}

.control-window-dot--yellow {
  background: #ffbd2e;
  border: 1px solid #e3a123;
}

.control-window-dot--green {
  background: #28c840;
  border: 1px solid #20ab34;
}

.control-window-heading {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  margin-left: 14px;
  color: #101828;
  font-size: 24px;
  font-weight: 850;
  line-height: 1.2;
}

.control-window-heading span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.control-window-heading :deep(.el-icon) {
  color: #225eff;
  font-size: 25px;
}

.control-meta-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid #d9e3ef;
  background: #f7faff;
  color: #506079;
  font-size: 13px;
  font-weight: 800;
  letter-spacing: 0;
}

.control-meta-pill :deep(.el-icon) {
  color: #506079;
  font-size: 16px;
}

.control-close-button {
  width: 56px;
  height: 56px;
  display: grid;
  place-items: center;
  margin-left: 18px;
  border: 1px solid #dde5ef;
  border-radius: 999px;
  background: #f6f9fd;
  color: #64748b;
  box-shadow: 0 8px 18px rgba(15, 23, 42, 0.12);
  cursor: pointer;
}

.control-close-button :deep(.el-icon) {
  font-size: 26px;
}

.control-monitor-card {
  position: relative;
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
  margin: 18px 22px 22px;
  border-radius: 28px;
  border: 1px solid #dae4ef;
  background: #f2f7fb;
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.72),
    0 14px 32px rgba(15, 23, 42, 0.08);
  overflow: hidden;
}

.control-monitor-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  min-height: 74px;
  padding: 0 26px;
  border-bottom: 1px solid #d7e2ee;
  background: rgba(255, 255, 255, 0.66);
}

.control-live-title {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  color: #182235;
  font-size: 17px;
  font-weight: 850;
}

.control-live-dot {
  width: 14px;
  height: 14px;
  border-radius: 999px;
  background: #ff2c67;
  box-shadow: 0 0 18px rgba(255, 44, 103, 0.54);
}

.control-monitor-card__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  flex-wrap: wrap;
}

.control-mode-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 38px;
  padding: 0 14px;
  border-radius: 8px;
  border: 1px solid #d9e3ef;
  background: #f8fbff;
  color: #41516a;
  font-size: 13px;
  font-weight: 850;
  cursor: pointer;
}

.control-mode-chip.is-active {
  border-color: rgba(34, 94, 255, 0.28);
  background: rgba(34, 94, 255, 0.08);
  color: #174bd6;
}

.control-mode-chip:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.control-preview-stage {
  position: relative;
  display: grid;
  place-items: center;
  flex: 1 1 auto;
  min-height: 0;
  padding: 18px 24px 118px;
  background:
    linear-gradient(180deg, rgba(245, 249, 253, 0.92), rgba(235, 241, 247, 0.96));
}

.control-stage-surface {
  position: relative;
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.control-phone-screen {
  position: relative;
  width: auto;
  max-width: min(28vw, 320px);
  height: min(calc(100vh - 374px), 620px);
  min-height: 320px;
  aspect-ratio: var(--control-screen-aspect, 9 / 19.5);
  overflow: hidden;
  border-radius: 28px;
  border: 12px solid rgba(214, 222, 234, 0.72);
  background: #ffffff;
  box-shadow:
    0 32px 62px rgba(15, 23, 42, 0.18),
    inset 0 0 0 1px rgba(255, 255, 255, 0.9);
  isolation: isolate;
}

.control-phone-viewport {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: 18px;
  background: #000000;
}

.control-phone-screen::after {
  content: "";
  position: absolute;
  left: 18%;
  right: 18%;
  bottom: -6px;
  height: 8px;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.72);
  z-index: 4;
  pointer-events: none;
}

.control-bottom-dock {
  position: absolute;
  left: 24px;
  right: 24px;
  bottom: 24px;
  z-index: 8;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  min-height: 74px;
  padding: 12px 20px;
  border-radius: 18px;
  background: rgba(70, 82, 101, 0.92);
  color: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.22);
  backdrop-filter: blur(14px);
}

.control-bottom-copy {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.control-bottom-copy span {
  color: rgba(229, 236, 247, 0.72);
  font-size: 13px;
  font-weight: 850;
  letter-spacing: 0.08em;
}

.control-bottom-copy strong {
  color: #ffffff;
  font-size: 15px;
  line-height: 1.45;
  font-weight: 750;
}

.control-bottom-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  flex: 0 0 auto;
}

.control-round-button,
.control-icon-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 44px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.12);
  color: #ffffff;
  font-size: 14px;
  font-weight: 850;
  cursor: pointer;
  transition: background-color 160ms ease, transform 160ms ease;
}

.control-round-button {
  min-width: 86px;
  padding: 0 16px;
  border-radius: 999px;
}

.control-icon-button {
  width: 44px;
  border-radius: 999px;
}

.control-round-button:hover,
.control-icon-button:hover {
  transform: translateY(-1px);
  background: rgba(255, 255, 255, 0.2);
}

@keyframes pulse-stream {
  0%,
  100% {
    box-shadow: inset 0 0 0 1px rgba(52, 181, 154, 0.12);
  }
  50% {
    box-shadow: inset 0 0 0 1px rgba(52, 181, 154, 0.34);
  }
}

@media (max-width: 1500px) {
  .stream-ops-bar,
  .stream-wall-head,
  .stream-ops-footer {
    grid-template-columns: 1fr;
    flex-direction: column;
    align-items: flex-start;
  }

  .stream-ops-stats {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    width: 100%;
  }

  .stream-ops-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .stream-ops-actions,
  .stream-wall-head__meta {
    justify-content: flex-start;
  }

  .control-window-titlebar {
    min-height: 104px;
    padding: 20px 26px;
  }

  .control-phone-screen {
    max-width: min(32vw, 300px);
    height: min(calc(100vh - 364px), 590px);
    min-height: 320px;
  }

  .control-drawer-layout--tools-hidden .control-phone-screen {
    max-width: min(92vw, calc((100vh - 24px) * var(--control-screen-aspect, 9 / 19.5)));
    height: calc(100vh - 24px);
    min-height: 0;
  }

}

@media (max-width: 1180px) {
  .control-drawer-layout {
    grid-template-columns: 1fr;
    min-height: auto;
  }
}

@media (max-width: 1200px) {
  .stream-ops-grid,
  .stream-ops-stats {
    grid-template-columns: 1fr 1fr;
  }

  .stream-ops-stack {
    width: 100%;
  }
}

@media (max-width: 960px) {
  .quick-action-grid,
  .stream-ops-grid,
  .stream-ops-stats {
    grid-template-columns: 1fr;
  }

  .control-compact-dock {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .toolbar-field--host,
  .toolbar-field--search,
  .toolbar-group--compact,
  .stage-search {
    width: 100%;
  }

  .toolbar-group {
    width: 100%;
  }

  .stream-ops-actions,
  .stream-ops-stack,
  .stream-wall-head__meta {
    width: 100%;
    justify-content: flex-start;
  }

  .slot-actions {
    grid-template-columns: 1fr;
  }

  .control-window-titlebar,
  .control-monitor-card__head,
  .control-bottom-dock {
    flex-direction: column;
    align-items: flex-start;
  }

  .control-window-titlebar__right,
  .control-monitor-card__actions,
  .control-bottom-actions {
    justify-content: flex-start;
  }

  .control-phone-screen {
    max-width: min(58vw, 280px);
    height: min(58vh, 560px);
    min-height: 320px;
  }

  .control-drawer-layout--tools-hidden .control-phone-screen {
    max-width: min(92vw, calc((100vh - 24px) * var(--control-screen-aspect, 9 / 19.5)));
    height: calc(100vh - 24px);
    min-height: 0;
  }

  .control-bottom-dock {
    position: static;
    margin: 0 18px 18px;
  }

  .control-drawer-layout--tools-hidden .control-bottom-dock {
    position: absolute;
    right: 12px;
    bottom: 12px;
    margin: 0;
  }

  .control-preview-stage {
    padding-bottom: 18px;
  }

  .mode-switch,
  .density-group {
    width: 100%;
  }

  .mode-button {
    flex: 1 1 0;
    justify-content: center;
  }

  .density-button {
    flex: 1 1 calc(25% - 6px);
  }
}

@media (max-width: 640px) {
  .stream-ops-shell,
  .stream-wall-card,
  .detail-card,
  .control-preview-panel {
    padding-left: 16px;
    padding-right: 16px;
  }

  .stream-ops-title {
    font-size: 24px;
  }

  .roster-card {
    grid-template-columns: 38px minmax(0, 1fr);
  }

  .roster-side {
    grid-column: 1 / -1;
    justify-content: flex-end;
  }
}

/* --- redesign v4: compressed streaming command wall --- */
.streaming-page {
  gap: 12px;
}

.stream-ops-shell {
  gap: 12px;
  padding: 14px 16px 16px;
  border-radius: 26px;
}

.stream-ops-bar {
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: flex-start;
  padding-bottom: 12px;
}

.stream-ops-title-row {
  margin-top: 8px;
}

.stream-ops-title {
  font-size: clamp(24px, 2.6vw, 30px);
}

.stream-ops-note {
  margin-top: 8px;
  max-width: 520px;
  font-size: 12px;
  line-height: 1.58;
}

.stream-ops-stats {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
}

.stream-ops-stat {
  min-width: 0;
  padding: 10px 12px;
  border-radius: 16px;
}

.stream-ops-stat strong {
  margin-top: 6px;
  font-size: 22px;
}

.stream-ops-grid {
  grid-template-columns: minmax(210px, 1.15fr) repeat(2, minmax(150px, 0.78fr)) minmax(220px, 1fr);
  gap: 10px;
}

.stream-ops-grid :deep(.el-input__wrapper),
.stream-ops-grid :deep(.el-select__wrapper) {
  min-height: 42px;
  height: 42px;
}

.stream-ops-footer {
  align-items: center;
  gap: 12px;
  padding-top: 12px;
}

.stream-ops-stack {
  gap: 8px 10px;
}

.toolbar-group,
.toolbar-field {
  gap: 6px;
}

.mode-switch,
.density-group {
  padding: 4px;
  border-radius: 16px;
}

.mode-button {
  padding: 8px 12px;
  font-size: 12px;
}

.density-button {
  min-width: 50px;
  padding: 7px 9px;
  font-size: 12px;
}

.stream-ops-actions {
  gap: 8px;
}

.stream-ops-actions :deep(.el-button) {
  min-height: 38px;
  padding-inline: 12px;
}

.summary-chip,
.wall-meta-pill {
  min-height: 28px;
  padding: 0 9px;
  font-size: 11px;
}

.stream-wall-card {
  min-height: calc(100vh - 250px);
  padding: 14px 16px 18px;
  border-radius: 28px;
}

.stream-wall-head {
  margin-bottom: 12px;
  padding-bottom: 12px;
}

.stream-wall-head__copy h3 {
  margin-top: 8px;
  font-size: 22px;
}

.stream-wall-head__copy p {
  margin-top: 6px;
  max-width: 560px;
  font-size: 12px;
  line-height: 1.6;
}

.slot-grid-wrap {
  min-height: calc(100vh - 380px);
}

@media (max-width: 1360px) {
  .stream-ops-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 960px) {
  .stream-ops-stats,
  .stream-ops-grid {
    grid-template-columns: 1fr;
  }

  .stream-wall-card {
    min-height: auto;
  }

  .slot-grid-wrap {
    min-height: auto;
  }
}

/* --- redesign v7 editorial white streaming wall --- */
.streaming-page {
  gap: 16px;
  color: #14171a;
}

.stream-ops-shell,
.stream-wall-card,
.detail-card,
.control-preview-panel,
.slot-card,
.sidebar-stat-card,
.roster-card {
  border: 1px solid rgba(17, 24, 39, 0.06);
  box-shadow: none;
}

.stream-ops-shell,
.stream-wall-card {
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.stream-ops-kicker,
.toolbar-label,
.sidebar-section-title,
.detail-card-title {
  color: #7a8695;
}

.stream-ops-title,
.stream-wall-head__copy h3,
.sidebar-title,
.slot-name,
.detail-card-title {
  color: #111111;
}

.stream-ops-note,
.stream-wall-head__copy p,
.sidebar-subtitle,
.sidebar-section-note,
.slot-meta-subline,
.slot-device-name,
.sidebar-footnote {
  color: rgba(15, 23, 42, 0.68);
}

.stream-ops-source,
.summary-chip,
.wall-meta-pill,
.sidebar-source {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f5f5f2;
  color: #5f6c7b;
}

.stream-ops-source.danger,
.summary-chip--danger,
.wall-meta-pill.danger,
.sidebar-source.danger {
  background: rgba(178, 85, 95, 0.08);
  color: #b2555f;
}

.stream-ops-stat,
.toolbar-field,
.toolbar-group,
.sidebar-stat-card,
.detail-card,
.control-preview-panel,
.slot-card,
.roster-card {
  background: #fbfbf8;
}

.mode-switch,
.density-group,
.sidebar-view-switch,
.control-mode-switch {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
}

.mode-button,
.density-button,
.sidebar-view-button {
  color: #6b7786;
}

.mode-button.active,
.density-button.active,
.sidebar-view-button.active {
  background: rgba(183, 255, 44, 0.22);
  color: #111111;
}

.slot-card.active,
.slot-card.selected,
.roster-card.active {
  border-color: rgba(183, 255, 44, 0.28);
  background: rgba(183, 255, 44, 0.14);
}

.slot-card.error {
  background: rgba(178, 85, 95, 0.08);
}

.streaming-page :deep(.el-input__wrapper),
.streaming-page :deep(.el-select__wrapper) {
  background: #ffffff !important;
  box-shadow: inset 0 0 0 1px rgba(17, 24, 39, 0.08) !important;
}


/* --- redesign v12 streaming wall editorial refinement --- */
.streaming-wall-page .stream-ops-bar {
  align-items: start;
}

.streaming-wall-page .stream-ops-stat span {
  color: #7a8695;
}

.streaming-wall-page .stream-ops-stat strong {
  color: #111111;
}

.streaming-wall-page .toolbar-field,
.streaming-wall-page .toolbar-group {
  padding: 12px 14px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 20px;
  background: #fbfbf8;
}

.streaming-wall-page .stream-ops-grid {
  gap: 10px;
}

.streaming-wall-page .stream-ops-footer {
  align-items: center;
  padding-top: 12px;
}

.streaming-wall-page .stream-wall-card {
  flex: 1 1 auto;
  min-height: 0;
}

.streaming-wall-page .instance-slot-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
}

.streaming-wall-page .instance-slot-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.streaming-wall-page .instance-slot-head__copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.streaming-wall-page .instance-slot-head__copy h3 {
  margin: 0;
  font-size: 20px;
  color: #111111;
}

.streaming-wall-page .instance-slot-head__copy p {
  margin: 0;
  color: rgba(15, 23, 42, 0.62);
  line-height: 1.6;
}

.streaming-wall-page .instance-slot-kicker {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: #7a8695;
}

.streaming-wall-page .instance-slot-head__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.streaming-wall-page .instance-slot-alert {
  margin-bottom: 0;
}

.streaming-wall-page .instance-slot-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.streaming-wall-page .instance-slot-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 10px;
}

.streaming-wall-page .instance-slot-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  padding: 10px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  border-radius: 18px;
  background: #fbfbf8;
  transition: border-color 0.2s ease, box-shadow 0.2s ease, background 0.2s ease;
}

.streaming-wall-page .instance-slot-card.is-running {
  border-color: rgba(81, 161, 118, 0.28);
  box-shadow: 0 10px 24px rgba(81, 161, 118, 0.08);
}

.streaming-wall-page .instance-slot-card.is-virtual {
  background: rgba(251, 251, 248, 0.76);
}

.streaming-wall-page .instance-slot-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.streaming-wall-page .instance-slot-card__title {
  font-size: 15px;
  font-weight: 700;
  color: #111111;
}

.streaming-wall-page .instance-slot-card__subtitle {
  margin-top: 2px;
  font-size: 12px;
  color: rgba(15, 23, 42, 0.52);
}

.streaming-wall-page .instance-slot-select {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.streaming-wall-page .instance-slot-select__label {
  font-size: 12px;
  font-weight: 600;
  color: #7a8695;
}

.streaming-wall-page .instance-slot-meta {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 68px;
  padding: 9px 10px;
  border-radius: 14px;
  background: rgba(17, 24, 39, 0.04);
  color: rgba(15, 23, 42, 0.78);
  font-size: 12px;
}

.streaming-wall-page .instance-slot-meta--empty {
  justify-content: center;
  color: rgba(15, 23, 42, 0.48);
}

.streaming-wall-page .instance-slot-meta__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.streaming-wall-page .instance-slot-meta__row strong,
.streaming-wall-page .instance-slot-meta__row span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.streaming-wall-page .instance-slot-meta__label {
  color: #7a8695;
}

.streaming-wall-page .instance-slot-actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.streaming-wall-page .instance-slot-actions :deep(.el-button) {
  margin: 0;
  min-width: 0;
  min-height: 34px;
  padding-inline: 8px;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn) {
  font-weight: 700;
  letter-spacing: 0.01em;
  border-width: 1px;
  box-shadow: none;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--start.el-button) {
  background: #1f9d63 !important;
  border-color: #1f9d63 !important;
  color: #ffffff !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--start.el-button:hover),
.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--start.el-button:focus-visible) {
  background: #25b06f !important;
  border-color: #25b06f !important;
  color: #ffffff !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--restart.el-button) {
  background: #fff7e8 !important;
  border-color: #e0b458 !important;
  color: #8b5e05 !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--restart.el-button:hover),
.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--restart.el-button:focus-visible) {
  background: #ffefc8 !important;
  border-color: #cb9731 !important;
  color: #704b00 !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--stop.el-button) {
  background: #fff0f2 !important;
  border-color: #d86a78 !important;
  color: #a13a48 !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--stop.el-button:hover),
.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--stop.el-button:focus-visible) {
  background: #ffdfe4 !important;
  border-color: #c95261 !important;
  color: #8f2d3a !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--control.el-button) {
  background: #1f2430 !important;
  border-color: #1f2430 !important;
  color: #ffffff !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--control.el-button:hover),
.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn--control.el-button:focus-visible) {
  background: #2a3140 !important;
  border-color: #2a3140 !important;
  color: #ffffff !important;
}

.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn.el-button.is-disabled),
.streaming-wall-page .instance-slot-actions :deep(.instance-slot-btn.el-button.is-disabled:hover) {
  opacity: 0.46;
  filter: saturate(0.5);
}

.streaming-wall-page .instance-slot-fixed-flow {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px 10px;
  border-radius: 14px;
  border: 1px solid rgba(45, 110, 202, 0.12);
  background: rgba(45, 110, 202, 0.05);
}

.streaming-wall-page .instance-slot-fixed-flow__head,
.streaming-wall-page .instance-slot-fixed-flow__status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.streaming-wall-page .instance-slot-fixed-flow__head span {
  color: #4f6477;
  font-size: 12px;
  font-weight: 800;
}

.streaming-wall-page .instance-slot-fixed-flow__status {
  color: rgba(15, 23, 42, 0.62);
  font-size: 12px;
}

.streaming-wall-page .instance-slot-fixed-flow__status span,
.streaming-wall-page .instance-slot-fixed-flow__status strong {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.streaming-wall-page .instance-slot-fixed-flow__actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.streaming-wall-page .instance-slot-fixed-flow__actions :deep(.el-button) {
  margin: 0;
  min-width: 0;
  min-height: 32px;
  padding-inline: 6px;
}

.streaming-wall-page .instance-slot-roster {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 2px;
  border-top: 1px dashed rgba(17, 24, 39, 0.08);
}

.streaming-wall-page .instance-slot-roster__label {
  font-size: 12px;
  font-weight: 700;
  color: #7a8695;
}

.streaming-wall-page .instance-slot-roster__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 220px;
  overflow: auto;
  padding-right: 2px;
}

.streaming-wall-page .instance-slot-roster__item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: 14px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: rgba(255, 255, 255, 0.76);
}

.streaming-wall-page .instance-slot-roster__item.is-selected {
  border-color: rgba(45, 110, 202, 0.24);
  box-shadow: 0 0 0 2px rgba(45, 110, 202, 0.08);
}

.streaming-wall-page .instance-slot-roster__item.is-running {
  background: rgba(239, 251, 244, 0.9);
}

.streaming-wall-page .instance-slot-roster__main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.streaming-wall-page .instance-slot-roster__titleline,
.streaming-wall-page .instance-slot-roster__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.streaming-wall-page .instance-slot-roster__titleline strong,
.streaming-wall-page .instance-slot-roster__titleline span,
.streaming-wall-page .instance-slot-roster__meta span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.streaming-wall-page .instance-slot-roster__titleline strong {
  font-size: 13px;
  color: #111111;
}

.streaming-wall-page .instance-slot-roster__titleline span {
  font-size: 11px;
  font-weight: 700;
  color: rgba(15, 23, 42, 0.58);
}

.streaming-wall-page .instance-slot-roster__meta {
  font-size: 11px;
  color: rgba(15, 23, 42, 0.56);
}

.streaming-wall-page .instance-slot-roster__actions {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.streaming-wall-page .instance-slot-roster__actions :deep(.el-button) {
  margin: 0;
  min-width: 0;
  min-height: 30px;
  padding-inline: 6px;
}

.streaming-wall-page .instance-slot-mini-btn {
  font-weight: 700;
  border-width: 1px;
}

.streaming-wall-page .instance-slot-mini-btn--start {
  background: rgba(31, 157, 99, 0.12) !important;
  border-color: rgba(31, 157, 99, 0.24) !important;
  color: #1f9d63 !important;
}

.streaming-wall-page .instance-slot-mini-btn--restart {
  background: rgba(224, 180, 88, 0.14) !important;
  border-color: rgba(224, 180, 88, 0.24) !important;
  color: #8b5e05 !important;
}

.streaming-wall-page .instance-slot-mini-btn--stop {
  background: rgba(216, 106, 120, 0.12) !important;
  border-color: rgba(216, 106, 120, 0.24) !important;
  color: #a13a48 !important;
}

.streaming-wall-page .instance-slot-mini-btn--control {
  background: rgba(31, 36, 48, 0.12) !important;
  border-color: rgba(31, 36, 48, 0.16) !important;
  color: #1f2430 !important;
}

.streaming-wall-page .slot-grid-wrap {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  align-items: flex-start;
  justify-content: center;
  overflow: visible;
  max-height: none;
}

.streaming-wall-page .stream-wall-card :deep(.el-empty) {
  min-height: 420px;
  border: 1px dashed rgba(17, 24, 39, 0.08);
  border-radius: 26px;
  background: #fbfbf8;
}

.streaming-wall-page .stream-wall-card :deep(.el-empty__description p) {
  color: rgba(15, 23, 42, 0.62);
}

@media (min-width: 1180px) {
  .streaming-wall-page .stream-ops-grid {
    grid-template-columns: minmax(220px, 1.1fr) minmax(180px, 0.8fr) minmax(180px, 0.8fr) minmax(240px, 1fr);
  }
}

/* --- streaming wall fast-ops tuning --- */
.streaming-wall-page {
  min-height: calc(100vh - 20px);
  gap: 8px;
}

.streaming-wall-page .stream-ops-shell {
  position: sticky;
  top: 6px;
  z-index: 24;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 18px;
}

.streaming-wall-page .stream-ops-minibar {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  flex-wrap: nowrap;
  overflow-x: auto;
  scrollbar-width: none;
}

.streaming-wall-page .stream-ops-minibar::-webkit-scrollbar {
  display: none;
}

.streaming-wall-page .stream-ops-minibar__left,
.streaming-wall-page .stream-ops-minibar__right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
  flex: 0 0 auto;
}

.streaming-wall-page .stream-ops-minibar__right {
  margin-left: auto;
}

.streaming-wall-page .stream-ops-inline-select {
  width: 156px;
}

.streaming-wall-page .stream-ops-inline-select--host {
  width: 180px;
}

.streaming-wall-page .stream-ops-search {
  width: 156px;
  min-width: 156px;
}

.streaming-wall-page .stream-ops-shell :deep(.el-input__wrapper),
.streaming-wall-page .stream-ops-shell :deep(.el-select__wrapper),
.streaming-wall-page .stream-ops-shell :deep(.el-button) {
  min-height: 34px;
}

.streaming-wall-page .mode-switch,
.streaming-wall-page .density-group {
  gap: 4px !important;
  padding: 2px !important;
}

.streaming-wall-page .mode-button,
.streaming-wall-page .density-button {
  min-height: 30px !important;
  padding: 0 8px !important;
  font-size: 11px !important;
}

.streaming-wall-page .stream-ops-advanced {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid rgba(17, 24, 39, 0.06);
}

.streaming-wall-page .stream-ops-advanced__filters,
.streaming-wall-page .stream-ops-advanced__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.streaming-wall-page .toolbar-field--inline {
  min-width: 0;
  width: 160px;
  padding: 0;
  border: 0;
  background: transparent;
}

.streaming-wall-page .stream-wall-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px;
}

.streaming-wall-page .stream-wall-head {
  align-items: center;
  margin-bottom: 8px;
  padding-bottom: 8px;
}

.streaming-wall-page .stream-wall-head__copy h3 {
  margin: 0;
  font-size: 18px;
}

.streaming-wall-page .stream-wall-head__copy p,
.streaming-wall-page .stream-wall-kicker {
  display: none;
}

.streaming-wall-page .slot-grid {
  grid-template-columns: var(--slot-grid-columns, repeat(2, minmax(0, 1fr)));
  width: auto;
  max-width: 100%;
  justify-content: center;
  align-content: start;
  gap: 4px;
}

.streaming-wall-page .slot-card {
  position: relative;
  border-radius: 12px;
  cursor: pointer;
  overflow: hidden;
  background: #0b1320;
}

.streaming-wall-page .slot-card-head {
  position: absolute;
  top: 6px;
  left: 6px;
  right: 6px;
  z-index: 3;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 0;
  border-bottom: 0;
  pointer-events: none;
}

.streaming-wall-page .slot-head-left {
  gap: 6px;
  pointer-events: auto;
}

.streaming-wall-page .slot-label-group {
  gap: 5px;
  padding: 4px 8px;
  border-radius: 999px;
  background: rgba(9, 18, 29, 0.62);
  backdrop-filter: blur(10px);
}

.streaming-wall-page .slot-index {
  width: 24px;
  height: 24px;
  border-radius: 8px;
  font-size: 12px;
  background: rgba(255, 255, 255, 0.16);
  color: #ffffff;
}

.streaming-wall-page .slot-name {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.94);
}

.streaming-wall-page .slot-head-right {
  pointer-events: auto;
}

.streaming-wall-page .slot-head-right :deep(.el-tag) {
  min-height: 28px;
  padding-inline: 8px;
  border-radius: 999px;
  background: rgba(9, 18, 29, 0.62) !important;
  border-color: rgba(255, 255, 255, 0.12) !important;
  color: #ffffff !important;
}

.streaming-wall-page .slot-preview-topbar {
  display: none;
}

.streaming-wall-page .slot-head-left :deep(.el-checkbox) {
  margin-right: 2px;
}

.streaming-wall-page .slot-head-left :deep(.el-checkbox__inner) {
  width: 14px;
  height: 14px;
  border-color: rgba(255, 255, 255, 0.26);
  background: rgba(9, 18, 29, 0.62);
}

.streaming-wall-page .slot-body {
  padding: 6px 9px 4px;
}

.streaming-wall-page .slot-meta-subline {
  gap: 8px;
  margin-top: 2px;
}

.streaming-wall-page .slot-actions {
  gap: 6px;
  padding: 0 9px 9px;
}

.streaming-wall-page .slot-actions :deep(.el-button) {
  min-height: 34px;
  font-size: 12px;
  padding-inline: 6px;
}

.streaming-wall-page .slot-card.dense .slot-card-head {
  padding: 7px 8px;
}

.streaming-wall-page .slot-card.dense .slot-body {
  padding: 5px 8px 4px;
}

.streaming-wall-page .slot-card.dense .slot-actions {
  gap: 5px;
  padding: 0 8px 8px;
}

.streaming-wall-page .slot-card.dense .slot-preview-footer {
  padding: 8px 7px 7px;
}

.streaming-wall-page .control-preview-index {
  display: inline-flex;
  align-items: center;
  margin-left: 8px;
  padding: 0 8px;
  min-height: 24px;
  border-radius: 999px;
  background: rgba(183, 255, 44, 0.18);
  color: #52610d;
  font-size: 11px;
  font-weight: 700;
}

.streaming-wall-page .control-preview-subtitle {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.streaming-wall-page .control-drawer-layout {
  grid-template-columns: minmax(0, 1fr) minmax(240px, 280px);
  gap: 12px;
}

.streaming-wall-page .control-drawer-layout--tools-hidden {
  grid-template-columns: minmax(0, 1fr);
}

.streaming-wall-page .detail-card {
  padding: 14px;
}

.streaming-wall-page .control-compact-dock {
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 8px;
  padding: 0 14px 14px;
}

.streaming-wall-page .quick-action-grid {
  gap: 8px;
}

.streaming-wall-page .quick-action-grid :deep(.el-button) {
  min-height: 38px;
}

.streaming-wall-page .hotkey-note {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 14px;
  background: rgba(17, 24, 39, 0.05);
  color: rgba(15, 23, 42, 0.68);
  font-size: 12px;
  line-height: 1.6;
}

.streaming-wall-page:fullscreen {
  width: 100vw;
  height: 100vh;
  max-width: none;
  padding: 12px;
  overflow: auto;
  background: #eef2f6;
}

.streaming-wall-page:fullscreen::backdrop {
  background: #eef2f6;
}

.streaming-wall-page.is-wall-fullscreen,
.streaming-wall-page:fullscreen {
  gap: 8px;
}

.streaming-wall-page.is-wall-fullscreen .stream-ops-shell,
.streaming-wall-page:fullscreen .stream-ops-shell,
.streaming-wall-page.is-wall-fullscreen .instance-slot-section,
.streaming-wall-page:fullscreen .instance-slot-section,
.streaming-wall-page.is-wall-fullscreen .stream-wall-head,
.streaming-wall-page:fullscreen .stream-wall-head {
  display: none;
}

.streaming-wall-page.is-wall-fullscreen .stream-wall-card,
.streaming-wall-page:fullscreen .stream-wall-card {
  min-height: calc(100vh - 24px);
  padding: 12px;
}

.streaming-wall-page.is-wall-fullscreen .slot-grid-wrap,
.streaming-wall-page:fullscreen .slot-grid-wrap {
  min-height: calc(100vh - 92px);
}

.streaming-wall-page.is-wall-fullscreen .slot-grid,
.streaming-wall-page:fullscreen .slot-grid {
  align-items: stretch;
}

.wall-fullscreen-bar {
  position: sticky;
  top: 0;
  z-index: 12;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  padding: 10px 12px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(17, 24, 39, 0.08);
  box-shadow: 0 12px 32px rgba(17, 24, 39, 0.08);
  backdrop-filter: blur(14px);
}

.wall-fullscreen-bar__meta,
.wall-fullscreen-bar__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.wall-fullscreen-pill {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 10px;
  border-radius: 999px;
  background: rgba(17, 24, 39, 0.06);
  color: rgba(15, 23, 42, 0.8);
  font-size: 12px;
  font-weight: 700;
}

.wall-slot-statusbar {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
  padding: 5px 8px;
  border-radius: 12px;
  background: rgba(17, 24, 39, 0.05);
  color: rgba(15, 23, 42, 0.78);
}

.wall-slot-statusbar__label {
  display: inline-flex;
  align-items: center;
  min-height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: rgba(191, 71, 71, 0.1);
  color: #a63e3e;
  font-size: 10px;
  font-weight: 800;
}

.wall-slot-statusbar__text {
  font-size: 11px;
  font-weight: 700;
}

.xhs-restore-dialog {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.xhs-restore-select {
  width: 100%;
}

.xhs-restore-picked {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.xhs-restore-picked div {
  min-width: 0;
  padding: 11px 12px;
  border-radius: 14px;
  background: rgba(17, 24, 39, 0.04);
}

.xhs-restore-picked span,
.xhs-restore-picked strong {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xhs-restore-picked span {
  color: #7a8695;
  font-size: 12px;
  font-weight: 700;
}

.xhs-restore-picked strong {
  margin-top: 5px;
  color: #111111;
  font-size: 13px;
}

.xhs-restore-dialog__footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

@media (max-width: 1720px) {
  .streaming-wall-page .instance-slot-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 1180px) {
  .streaming-wall-page .stream-ops-minibar {
    align-items: flex-start;
  }

  .streaming-wall-page .stream-ops-inline-select,
  .streaming-wall-page .stream-ops-inline-select--host,
  .streaming-wall-page .stream-ops-search,
  .streaming-wall-page .toolbar-field--inline {
    width: 100%;
  }

  .streaming-wall-page .stream-ops-advanced__filters,
  .streaming-wall-page .stream-ops-advanced__actions {
    align-items: stretch;
  }

  .streaming-wall-page .instance-slot-head {
    flex-direction: column;
  }

  .streaming-wall-page .instance-slot-head__meta {
    justify-content: flex-start;
  }

  .streaming-wall-page .instance-slot-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .wall-fullscreen-bar {
    flex-direction: column;
    align-items: flex-start;
  }
}

@media (max-width: 760px) {
  .streaming-wall-page .instance-slot-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
