<template>
  <div class="page-shell register-page resource-page">
    <el-card class="panel-card wizard-panel wizard-panel--single-page">
      <template #header>
        <div class="wizard-panel-header wizard-panel-header--streamlined">
          <div>
            <div class="section-title">注册主控台</div>
            <div class="section-subtitle">先排资源，再决定随机 IP、随机头像 / 名称、注册后发笔记和养号，复杂项统一收进详细设置。</div>
          </div>
          <div class="toolbar-actions toolbar-actions--dense">
            <el-button plain @click="syncWorkspace" :loading="refreshingWorkspace">同步数据</el-button>
            <el-button plain @click="openImportSettings">导入设置</el-button>
            <el-button plain @click="openSettingsPanel('register')">详细设置</el-button>
            <el-button plain @click="resetTask" :disabled="!currentTask">新建批次</el-button>
          </div>
        </div>
      </template>

      <section class="register-cockpit">
        <div class="register-cockpit__hero">
          <div class="register-cockpit__hero-copy">
            <span class="register-cockpit__badge">{{ workflowMode === 'fresh_cloud' ? '备份坑位注册' : '复用链路' }}</span>
            <h2>注册控制中心</h2>
            <p>{{ deviceSource === 'api' ? '接口在线，当前可以直接分配资源并启动批量注册。' : '注册接口待同步，建议先刷新数据后再启动。' }}</p>
          </div>
          <div class="register-cockpit__stats">
            <article class="register-cockpit__stat">
              <span>任务总数</span>
              <strong>{{ accountPlans.length || 0 }}</strong>
              <small>当前账号计划数</small>
            </article>
            <article class="register-cockpit__stat">
              <span>启动目标</span>
              <strong>{{ launchTargetCount }}</strong>
              <small>{{ workflowMode === 'fresh_cloud' ? '备份坑位' : '目标设备' }}</small>
            </article>
            <article class="register-cockpit__stat">
              <span>今日注册</span>
              <strong>{{ todayRegisteredCount }}</strong>
              <small>最近批次中的今日成功数</small>
            </article>
            <article class="register-cockpit__stat">
              <span>成功数量</span>
              <strong>{{ recentSuccessTotal }}</strong>
              <small>最近批次累计成功</small>
            </article>
            <article class="register-cockpit__stat">
              <span>成功率</span>
              <strong>{{ historicalSuccessRateText }}</strong>
              <small>按最近批次结果计算</small>
            </article>
            <article class="register-cockpit__stat">
              <span>自动链路</span>
              <strong>{{ activeAutomationCount }}</strong>
              <small>随机IP / 资料 / 发文 / 养号</small>
            </article>
          </div>
        </div>

        <div class="register-cockpit__layout">
          <div class="register-cockpit__workspace">
            <section class="register-cockpit__panel">
              <div class="register-cockpit__section-head">
                <span class="register-cockpit__section-index">1</span>
                <div>
                  <strong>注册配置</strong>
                  <p>先定资源入口、注册范围和目标数量，再进入详细功能设置。</p>
                </div>
              </div>

              <div class="register-cockpit__mode-grid">
                <button
                  type="button"
                  class="register-cockpit__mode-card"
                  :class="{ 'is-active': workflowMode === 'fresh_cloud' }"
                  @click="handleWorkflowModeChange('fresh_cloud')"
                >
                  <span>推荐模式</span>
                  <strong>备份坑位注册</strong>
                  <p>直接使用固定备份坑位执行注册，适合多设备并发跑新账号。</p>
                </button>
                <button
                  type="button"
                  class="register-cockpit__mode-card"
                  :class="{ 'is-active': workflowMode === 'existing_devices' }"
                  @click="handleWorkflowModeChange('existing_devices')"
                >
                  <span>兼容模式</span>
                  <strong>复用已有设备</strong>
                  <p>直接在已有云机上跑注册后链路，适合临时联调和快速补量。</p>
                </button>
              </div>

              <div class="register-cockpit__resource-bar">
                <div class="register-cockpit__resource-copy">
                  <strong>{{ workflowSummaryLabel }}</strong>
                  <p>{{ workflowMode === 'fresh_cloud' ? importSettingsSummary : `在线可启动 ${selectableDeviceCount} 台 · 当前已选 ${selectedDevices.length} 台` }}</p>
                </div>
                <div class="toolbar-actions">
                  <el-button plain @click="workflowMode === 'fresh_cloud' ? openSettingsPanel('import') : syncWorkspace()">
                    {{ workflowMode === 'fresh_cloud' ? '新机设置' : '刷新设备池' }}
                  </el-button>
                  <el-button plain @click="openSettingsPanel('register')">注册参数</el-button>
                </div>
              </div>

              <template v-if="workflowMode === 'fresh_cloud'">
                <div class="register-cockpit__field-block">
                  <div class="register-cockpit__field-label">备份坑位</div>
                  <el-checkbox-group :model-value="selectedTargetIndexes" @change="handleTargetIndexesChange" class="register-cockpit__slot-selector">
                    <el-checkbox-button v-for="slot in targetSlotOptions" :key="`cockpit-slot-${slot}`" :value="slot" :disabled="isTargetSlotUnavailable(slot)">
                      {{ formatTargetSlotOption(slot) }}
                    </el-checkbox-button>
                  </el-checkbox-group>
                </div>

                <div class="register-cockpit__resource-grid">
                  <div class="register-cockpit__resource-cell">
                    <span>每坑数量</span>
                    <el-input-number
                      :model-value="projectAccountCount"
                      :min="1"
                      :max="500"
                      @change="handleProjectAccountCountChange"
                    />
                  </div>
                  <div class="register-cockpit__resource-cell">
                    <span>自动排波</span>
                    <strong>{{ plannedWaveCount }} 波</strong>
                    <small>{{ selectedTargetIndexes.length ? `每坑 ${projectAccountCount || 1} 个，实际并发跟随选中坑位` : '未选坑位时，后端会自动挑空闲坑位' }}</small>
                  </div>
                  <div class="register-cockpit__resource-cell">
                    <span>当前选中</span>
                    <strong>{{ selectedTargetIndexes.length ? `${selectedTargetIndexes.length} 个坑位` : '自动空闲' }}</strong>
                    <small>{{ selectedTargetIndexes.length ? `${selectedTargetIndexes.map(formatTargetSlotCompact).join(' / ')} · 共 ${plannedAccountCount} 个账号` : `不指定坑位 · 注册 ${plannedAccountCount} 个账号` }}</small>
                  </div>
                </div>
              </template>

              <template v-else>
                <div class="register-cockpit__resource-grid">
                  <div class="register-cockpit__resource-cell">
                    <span>设备池状态</span>
                    <strong>{{ selectableDeviceCount }} 台可启动</strong>
                    <small>{{ deviceSource === 'api' ? '已连接实时设备接口' : '请先同步实时设备接口' }}</small>
                  </div>
                  <div class="register-cockpit__resource-cell">
                    <span>当前已选</span>
                    <strong>{{ selectedDevices.length }} 台设备</strong>
                    <small>详细筛选和分组继续在下方资源区完成</small>
                  </div>
                  <div class="register-cockpit__resource-cell">
                    <span>账号计划</span>
                    <strong>{{ accountPlans.length }} 个</strong>
                    <small>复用已有设备时，一个设备对应一个账号计划</small>
                  </div>
                </div>
              </template>
            </section>

            <section class="register-cockpit__panel">
              <div class="register-cockpit__section-head">
                <span class="register-cockpit__section-index">2</span>
                <div>
                  <strong>自动化链路</strong>
                  <p>随机 IP、随机头像、随机名称、发笔记和养号统一在这里启停。</p>
                </div>
              </div>

              <div class="register-cockpit__chain-grid">
                <article class="register-cockpit__chain-card register-cockpit__chain-card--solid">
                  <div class="register-cockpit__chain-head">
                    <div>
                      <span>主流程</span>
                      <strong>注册执行</strong>
                    </div>
                    <em>固定</em>
                  </div>
                  <p>{{ smsCountryLabel }} · {{ smsPlatformLabel }} · {{ captchaSolverLabel }}</p>
                  <div class="register-cockpit__chain-meta">并发 {{ resolveEffectiveRegisterConcurrent() }} · 重试 {{ registerConfig.retry_times }} · 预计 {{ estimatedMinutes || '--' }} 分钟</div>
                </article>

                <article class="register-cockpit__chain-card">
                  <div class="register-cockpit__chain-head">
                    <div>
                      <span>注册前</span>
                      <strong>随机 IP 进场</strong>
                    </div>
                    <el-switch v-model="batchRandomIpEnabled" />
                  </div>
                  <p>{{ randomIpSummary }}</p>
                  <div class="register-cockpit__chain-actions">
                    <el-button link type="primary" @click="openSettingsPanel('register')">网络与接码设置</el-button>
                  </div>
                </article>

                <article class="register-cockpit__chain-card register-cockpit__chain-card--wide">
                  <div class="register-cockpit__chain-head">
                    <div>
                      <span>注册后</span>
                      <strong>随机头像 / 名称</strong>
                    </div>
                    <el-button link type="primary" @click="generatePersonaPreviewForAccounts" :loading="personaPreviewLoading" :disabled="!accountPlans.length">
                      批量生成
                    </el-button>
                  </div>
                  <p>{{ batchProfileQuickSummary }}</p>
                  <div class="register-cockpit__toggle-row">
                    <label>
                      <span>随机名称</span>
                      <el-switch v-model="batchRandomNicknameEnabled" />
                    </label>
                    <label>
                      <span>随机头像</span>
                      <el-switch v-model="batchRandomAvatarEnabled" />
                    </label>
                  </div>
                </article>

                <article class="register-cockpit__chain-card">
                  <div class="register-cockpit__chain-head">
                    <div>
                      <span>注册后</span>
                      <strong>首发笔记</strong>
                    </div>
                    <el-switch v-model="batchPublishEnabled" />
                  </div>
                  <p>{{ batchPublishQuickSummary }}</p>
                  <div class="register-cockpit__chain-actions">
                    <el-button link type="primary" @click="openSettingsPanel('publish')">编辑发文模板</el-button>
                  </div>
                </article>

                <article class="register-cockpit__chain-card">
                  <div class="register-cockpit__chain-head">
                    <div>
                      <span>注册后</span>
                      <strong>自动养号</strong>
                    </div>
                    <el-switch v-model="batchNurtureEnabled" />
                  </div>
                  <p>{{ batchNurtureQuickSummary }}</p>
                  <div class="register-cockpit__chain-actions">
                    <el-button link type="primary" @click="openSettingsPanel('nurture')">编辑养号模板</el-button>
                  </div>
                </article>
              </div>
            </section>

            <section class="register-cockpit__panel register-cockpit__panel--console">
              <div class="register-cockpit__section-head">
                <span class="register-cockpit__section-index">3</span>
                <div>
                  <strong>详细功能面板</strong>
                  <p>保持单屏切换，不再依赖向下滚动查看全部功能。</p>
                </div>
                <div class="toolbar-actions">
                  <el-button size="small" plain @click="triggerAccountImport" :loading="importingAccountFile">导入账号</el-button>
                  <el-button size="small" plain @click="generatePersonaPreviewForAccounts" :loading="personaPreviewLoading" :disabled="!accountPlans.length">批量生成人设</el-button>
                  <el-button size="small" plain @click="saveWorkspaceSettings">保存</el-button>
                  <el-button size="small" type="primary" plain @click="openSettingsPanel(compactConsoleTab === 'basic' ? 'register' : compactConsoleTab === 'profile' ? 'profile' : compactConsoleTab === 'publish' ? 'publish' : compactConsoleTab === 'nurture' ? 'nurture' : 'import')">
                    打开完整设置
                  </el-button>
                </div>
              </div>

              <el-tabs v-model="compactConsoleTab" class="register-cockpit__tabs">
                <el-tab-pane label="基础设置" name="basic">
                  <div class="register-cockpit__form-grid">
                    <div class="field-stack">
                      <div class="mini-field-label">接码平台</div>
                      <el-select v-model="registerConfig.sms_platform" class="field-full">
                        <el-option label="GrizzlySMS" value="grizzly_sms" />
                        <el-option label="5sim" value="fivesim" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">接码国家</div>
                      <el-select v-model="registerConfig.sms_country" class="field-full">
                        <el-option v-for="item in smsCountryOptions" :key="`compact-country-${item.value}`" :label="item.label" :value="item.value" />
                      </el-select>
                    </div>
                    <div v-if="registerConfig.sms_platform === 'fivesim'" class="field-stack">
                      <div class="mini-field-label">5sim 运营商</div>
                      <el-select v-model="registerConfig.sms_operator" class="field-full">
                        <el-option v-for="item in smsOperatorOptions" :key="`compact-operator-${item.value}`" :label="item.label" :value="item.value" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">验证码策略</div>
                      <el-select v-model="registerConfig.captcha_solver" class="field-full">
                        <el-option label="jshook 自动处理" value="jshook" />
                        <el-option label="GPT 自动处理" value="openai" />
                        <el-option label="人工处理" value="manual" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">代理模式</div>
                      <el-select v-model="registerConfig.proxy_provider" class="field-full">
                        <el-option label="BenFuIP" value="benfuip" />
                        <el-option label="CanghaiIP" value="canghaiip" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">代理地区</div>
                      <el-select
                        v-model="registerConfig.proxy_target_region"
                        multiple
                        filterable
                        allow-create
                        default-first-option
                        collapse-tags
                        collapse-tags-tooltip
                        class="field-full"
                        placeholder="如 江苏省 / 浙江省"
                      >
                        <el-option v-for="region in proxyRegionOptions" :key="`compact-region-${region}`" :label="region" :value="region" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">代理城市</div>
                      <el-select
                        v-model="registerConfig.proxy_target_city"
                        multiple
                        filterable
                        allow-create
                        default-first-option
                        collapse-tags
                        collapse-tags-tooltip
                        class="field-full"
                        placeholder="可留空，按省级随机"
                      >
                        <el-option v-for="city in proxyCitySuggestions" :key="`compact-city-${city}`" :label="city" :value="city" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">并发</div>
                      <template v-if="workflowMode === 'fresh_cloud'">
                        <div class="readonly-metric">按选中坑位自动决定</div>
                        <div class="hint">当前实际并发 {{ resolveEffectiveRegisterConcurrent() }}，不会按这里的保存值限速。</div>
                      </template>
                      <el-input-number v-else v-model="registerConfig.concurrent" :min="1" :max="10" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">失败重试</div>
                      <el-input-number v-model="registerConfig.retry_times" :min="0" :max="10" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">超时（分钟）</div>
                      <el-input-number v-model="deviceAttemptTimeoutMinutes" :min="10" :max="180" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">无反馈超时（分钟）</div>
                      <el-input-number v-model="deviceNoFeedbackTimeoutMinutes" :min="3" :max="60" />
                    </div>
                  </div>
                </el-tab-pane>

                <el-tab-pane label="资料设置" name="profile">
                  <div class="register-cockpit__form-grid">
                    <div class="field-stack">
                      <div class="mini-field-label">默认名称</div>
                      <el-input
                        v-model="batchDefaults.post_register_profile.nickname"
                        :disabled="batchDefaults.post_register_profile.auto_nickname"
                        :placeholder="batchDefaults.post_register_profile.auto_nickname ? '已开启随机名称' : '手动输入默认名称'"
                      />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">性别</div>
                      <el-select v-model="batchDefaults.post_register_profile.gender" class="field-full" clearable>
                        <el-option label="女" value="female" />
                        <el-option label="男" value="male" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">年龄段</div>
                      <el-input v-model="batchDefaults.post_register_profile.age_range" placeholder="如 25-28" clearable />
                    </div>
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">关键词画像</div>
                      <el-input v-model="batchDefaults.post_register_profile.keyword_text" placeholder="如 家居,园林,苏州,豪宅" clearable />
                    </div>
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">头像路径</div>
                      <el-input
                        v-model="batchDefaults.post_register_profile.avatar_path"
                        :disabled="batchDefaults.post_register_profile.auto_avatar"
                        :placeholder="batchDefaults.post_register_profile.auto_avatar ? '已开启随机头像' : '服务器绝对路径，例如 /data/uploads/avatar/a01.jpg'"
                        @input="handleProfileAvatarPathInput(batchDefaults.post_register_profile)"
                      />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">相册目录</div>
                      <el-input v-model="batchDefaults.post_register_profile.remote_album_dir" placeholder="/sdcard/DCIM/CodexProfile" clearable />
                    </div>
                    <div class="field-stack register-cockpit__switch-cluster">
                      <label><el-switch v-model="batchDefaults.post_register_profile.skip_avatar" /> 只改名称</label>
                      <label><el-switch v-model="batchDefaults.post_register_profile.skip_nickname" /> 只改头像</label>
                      <label><el-switch v-model="batchDefaults.post_register_profile.fail_pipeline_on_error" /> 资料失败即失败</label>
                    </div>
                  </div>
                </el-tab-pane>

                <el-tab-pane label="笔记设置" name="publish">
                  <div class="register-cockpit__form-grid">
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">整段笔记输入</div>
                      <el-input
                        v-model="batchDefaults.post_register_publish.combined_text"
                        type="textarea"
                        :rows="3"
                        placeholder="第一行标题，正文换行，话题写在最后"
                        @blur="applyPublishCombinedInput(batchDefaults.post_register_publish)"
                      />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">标题</div>
                      <el-input v-model="batchDefaults.post_register_publish.title" placeholder="输入默认标题" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">话题</div>
                      <el-input v-model="batchDefaults.post_register_publish.topics_text" placeholder="建发朗云 #改善盘" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                    </div>
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">正文</div>
                      <el-input v-model="batchDefaults.post_register_publish.body" type="textarea" :rows="4" placeholder="输入默认正文" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">相册目录</div>
                      <el-input v-model="batchDefaults.post_register_publish.remote_album_dir" placeholder="/sdcard/DCIM/Camera" clearable />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">相册名</div>
                      <el-input v-model="batchDefaults.post_register_publish.album_name" placeholder="Camera" clearable />
                    </div>
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">路径素材</div>
                      <el-input v-model="batchDefaults.post_register_publish.images_text" placeholder="一行一张素材路径，可选" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                    </div>
                    <div class="field-stack register-cockpit__switch-cluster">
                      <label><el-switch v-model="batchDefaults.post_register_publish.fail_pipeline_on_error" /> 发文失败即失败</label>
                      <el-button link type="primary" @click="openSettingsPanel('publish')">打开完整笔记设置</el-button>
                    </div>
                  </div>
                </el-tab-pane>

                <el-tab-pane label="养号设置" name="nurture">
                  <div class="register-cockpit__form-grid">
                    <div class="field-stack">
                      <div class="mini-field-label">总时长（分钟）</div>
                      <el-input-number v-model="batchDefaults.post_register_nurture.duration_minutes" :min="5" :max="180" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">执行方式</div>
                      <el-select v-model="batchDefaults.post_register_nurture.execution_strategy" class="field-full" @change="autoEnableNurture(batchDefaults.post_register_nurture)">
                        <el-option label="单段养号" value="single" />
                        <el-option label="首轮混合方案" value="mixed_first_session" />
                      </el-select>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">每个用户互动笔记数</div>
                      <el-input-number v-model="batchDefaults.post_register_nurture.target_notes_per_user" :min="1" :max="10" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    </div>
                    <div v-if="isMixedFirstNurturePlan(batchDefaults.post_register_nurture)" class="field-stack">
                      <div class="mini-field-label">指定笔记条数</div>
                      <el-input-number v-model="batchDefaults.post_register_nurture.targeted_task_limit" :min="0" :max="10" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    </div>
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">随机搜索词池</div>
                      <el-input
                        v-model="batchDefaults.post_register_nurture.random_search_keywords_text"
                        type="textarea"
                        :rows="3"
                        placeholder="一行一个随机搜索词"
                        @input="autoEnableNurture(batchDefaults.post_register_nurture)"
                      />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">首个搜索词</div>
                      <el-input v-model="ensureNurtureSearchTasks(batchDefaults.post_register_nurture)[0].keyword" placeholder="如 中铁咏月台" @input="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">首个目标用户</div>
                      <el-input v-model="ensureNurtureSearchTasks(batchDefaults.post_register_nurture)[0].target_users_text" placeholder="用户A,用户B" @input="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    </div>
                    <div class="field-stack register-cockpit__switch-cluster">
                      <label><el-switch v-model="batchDefaults.post_register_nurture.browse_only" /> 只浏览</label>
                      <label><el-switch v-model="batchDefaults.post_register_nurture.like" :disabled="batchDefaults.post_register_nurture.browse_only" /> 点赞</label>
                      <label><el-switch v-model="batchDefaults.post_register_nurture.collect" :disabled="batchDefaults.post_register_nurture.browse_only" /> 收藏</label>
                      <label><el-switch v-model="batchDefaults.post_register_nurture.follow_author" :disabled="batchDefaults.post_register_nurture.browse_only" /> 关注作者</label>
                      <label><el-switch v-model="batchDefaults.post_register_nurture.fail_pipeline_on_error" /> 养号失败即失败</label>
                    </div>
                  </div>
                </el-tab-pane>

                <el-tab-pane label="其他设置" name="more">
                  <div class="register-cockpit__form-grid">
	                    <div v-if="workflowMode === 'fresh_cloud'" class="field-stack">
	                      <div class="mini-field-label">新机模式</div>
	                      <el-select v-model="freshCloudConfig.fresh_cloud_mode" class="field-full">
	                        <el-option label="固定备份坑位" value="existing_backup_slot" />
	                        <el-option label="新建云机" value="create" />
	                        <el-option label="完整备份导入" value="import" />
	                        <el-option label="复制母体" value="copy" />
                      </el-select>
                    </div>
                    <div v-if="workflowMode === 'fresh_cloud'" class="field-stack">
                      <div class="mini-field-label">目标机型</div>
                      <el-input v-model="freshCloudConfig.local_model" placeholder="如 SM-S9260_v9" clearable />
                    </div>
                    <div v-if="workflowMode === 'fresh_cloud'" class="field-stack">
                      <div class="mini-field-label">云机名前缀</div>
                      <el-input v-model="freshCloudConfig.cloud_name_prefix" placeholder="如 xhs-reg" clearable />
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">账号分类方式</div>
                      <el-radio-group v-model="registerCategoryMode" size="small">
                        <el-radio-button value="slot">按席位 / 分组</el-radio-button>
                        <el-radio-button value="custom">自定义</el-radio-button>
                      </el-radio-group>
                    </div>
                    <div v-if="registerCategoryMode === 'custom'" class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">自定义分类</div>
                      <el-select
                        v-model="registerCustomCategories"
                        multiple
                        filterable
                        allow-create
                        default-first-option
                        collapse-tags
                        collapse-tags-tooltip
                        placeholder="输入后回车，可写多个"
                      >
                        <el-option v-for="category in registerCategorySuggestions" :key="`compact-category-${category}`" :label="category" :value="category" />
                      </el-select>
                    </div>
                    <div class="field-stack register-cockpit__field-span-2">
                      <div class="mini-field-label">导入账号清单</div>
                      <div class="register-cockpit__inline-action">
                        <span>{{ accountImportSummary ? `最近导入 ${accountImportSummary.applied_count} 个账号计划` : '支持 CSV / Excel / JSON，按账号顺序覆盖当前计划。' }}</span>
                        <div class="toolbar-actions">
                          <el-button size="small" plain @click="downloadAccountTemplate('xlsx')">下载模板</el-button>
                          <el-button size="small" type="primary" @click="triggerAccountImport" :loading="importingAccountFile">导入清单</el-button>
                        </div>
                      </div>
                    </div>
                  </div>
                </el-tab-pane>
              </el-tabs>

              <div class="register-cockpit__support-grid">
                <article class="register-cockpit__support-card">
                  <div class="plan-card-head">
                    <strong>资源摘要</strong>
                    <el-tag type="info">{{ launchTargetCountLabel }}</el-tag>
                  </div>
                  <div class="register-cockpit__summary-list">
                    <div class="register-cockpit__summary-row">
                      <span>注册模式</span>
                      <strong>{{ workflowModeLabel }}</strong>
                      <small>{{ workflowSummaryLabel }}</small>
                    </div>
                    <div class="register-cockpit__summary-row">
                      <span>代理入口</span>
                      <strong>{{ batchRandomIpEnabled ? '随机 IP' : '固定网络' }}</strong>
                      <small>{{ randomIpSummary }}</small>
                    </div>
                    <div class="register-cockpit__summary-row">
                      <span>资料策略</span>
                      <strong>{{ batchIdentityModeLabel }}</strong>
                      <small>{{ profileEnabledCount }} 个账号会跟注册链路一起改资料</small>
                    </div>
                    <div class="register-cockpit__summary-row">
                      <span>自动链路</span>
                      <strong>{{ batchPublishEnabled ? '发笔记' : '不发笔记' }} / {{ batchNurtureEnabled ? '养号' : '不养号' }}</strong>
                      <small>发文 {{ publishEnabledCount }} · 养号 {{ nurtureEnabledCount }}</small>
                    </div>
                  </div>
                </article>

                <article class="register-cockpit__support-card">
                  <div class="plan-card-head">
                    <strong>目标数量</strong>
                    <el-tag type="success">预计 {{ estimatedMinutes || '--' }} 分钟</el-tag>
                  </div>
                  <div class="register-cockpit__quantity-box">
                    <div class="register-cockpit__quantity-row">
                      <span>{{ workflowMode === 'fresh_cloud' ? '每坑数量' : '计划数量' }}</span>
                      <div class="register-cockpit__quantity-value">
                        <template v-if="workflowMode === 'fresh_cloud'">
                          <el-input-number
                            :model-value="projectAccountCount"
                            :min="1"
                            :max="500"
                            @change="handleProjectAccountCountChange"
                          />
                        </template>
                        <strong v-else>{{ accountPlans.length }}</strong>
                      </div>
                    </div>
                    <div class="register-cockpit__quantity-row">
                      <span>启动目标</span>
                      <strong>{{ launchTargetCount }}</strong>
                    </div>
                    <div class="register-cockpit__quantity-row">
                      <span>预计成功</span>
                      <strong>{{ launchEstimatedSuccessCount == null ? '--' : launchEstimatedSuccessCount }}</strong>
                    </div>
                    <div class="register-cockpit__quantity-row">
                      <span>历史成功率</span>
                      <strong>{{ historicalSuccessRateText }}</strong>
                    </div>
                  </div>
                </article>
              </div>
            </section>

            <div class="register-cockpit__detail-strip">
              <div>
                <strong>高级工作台</strong>
                <p>默认只保留单屏主控台。如果要看旧版长工作区、账号逐条覆盖和完整任务中心，可以按需展开。</p>
              </div>
              <div class="toolbar-actions">
                <el-button plain @click="syncWorkspace" :loading="refreshingWorkspace">同步云机坑位</el-button>
                <el-button plain @click="openSettingsPanel('import')">坑位设置</el-button>
                <el-button plain @click="openSettingsPanel('register')">注册参数</el-button>
                <el-button plain @click="openSettingsPanel('profile')">默认资料</el-button>
                <el-button plain @click="openSettingsPanel('publish')">默认发文</el-button>
                <el-button plain @click="openSettingsPanel('nurture')">默认养号</el-button>
                <el-button plain @click="showAdvancedWorkspace = !showAdvancedWorkspace">
                  {{ showAdvancedWorkspace ? '收起高级工作台' : '展开高级工作台' }}
                </el-button>
                <el-button type="success" plain @click="saveWorkspaceSettings">保存当前设置</el-button>
              </div>
            </div>

            <section class="register-cockpit__panel register-cockpit__panel--compact-ops">
              <div class="register-cockpit__section-head">
                <span class="register-cockpit__section-index">4</span>
                <div>
                  <strong>任务与结果</strong>
                  <p>把最近批次和当前执行状态收成首屏信息带，不再单独占用下方长区块。</p>
                </div>
              </div>

              <div class="register-cockpit__ops-grid">
                <article class="register-cockpit__ops-card">
                  <div class="plan-card-head">
                    <strong>最近批次</strong>
                    <el-button size="small" text type="primary" @click="loadRecentBatchTasks" :loading="recentTasksLoading">刷新</el-button>
                  </div>
                  <div v-if="recentTasks.length" class="register-cockpit__task-list">
                    <button
                      v-for="task in recentTasks.slice(0, 4)"
                      :key="`compact-task-${task.batch_id}`"
                      type="button"
                      class="register-cockpit__task-item"
                      :class="{ 'is-active': currentTask?.batch_id === task.batch_id }"
                      @click="loadTaskRecord(task.batch_id, { silent: true })"
                    >
                      <div class="register-cockpit__task-head">
                        <strong>{{ getTaskReadableTitle(task) }}</strong>
                        <el-tag size="small" :type="getTaskStatusType(task.status)">{{ getTaskStatusText(task.status) }}</el-tag>
                      </div>
                      <div class="register-cockpit__task-meta">
                        <span>{{ formatDateTime(task.created_at) }}</span>
                        <span>成功 {{ task.success_count || 0 }} / 失败 {{ task.failed_count || 0 }}</span>
                        <span>{{ Number(task.progress_percentage || 0) }}%</span>
                      </div>
                    </button>
                  </div>
                  <el-empty v-else description="还没有注册批次" :image-size="48" />
                </article>

                <article class="register-cockpit__ops-card">
                  <div class="plan-card-head">
                    <strong>当前执行</strong>
                    <div class="toolbar-actions">
                      <el-button v-if="currentTask" size="small" text type="primary" @click="refreshTaskStatus">刷新任务</el-button>
                      <el-button v-if="currentTask" size="small" text type="primary" @click="loadTaskDetails">加载明细</el-button>
                    </div>
                  </div>

                  <div v-if="currentTask" class="register-cockpit__current-task">
                    <div class="register-cockpit__current-task-head">
                      <div>
                        <strong>{{ taskStatusLabel }}</strong>
                        <p>{{ compactTaskSummary(currentTask) || currentTask.batch_id }}</p>
                      </div>
                      <el-tag :type="getTaskStatusType(currentTask.status)">{{ taskProgressValue }}%</el-tag>
                    </div>
                    <div class="register-cockpit__task-stats">
                      <div>
                        <span>总数</span>
                        <strong>{{ currentTask.total_count || 0 }}</strong>
                      </div>
                      <div>
                        <span>成功</span>
                        <strong>{{ currentTask.success_count || 0 }}</strong>
                      </div>
                      <div>
                        <span>失败</span>
                        <strong>{{ currentTask.failed_count || 0 }}</strong>
                      </div>
                      <div>
                        <span>运行中</span>
                        <strong>{{ activeDetailCount || currentTask.running_count || 0 }}</strong>
                      </div>
                    </div>
                    <el-progress :percentage="taskProgressValue" :stroke-width="8" :status="currentTask.status === 'completed' ? 'success' : undefined" />
                    <div class="register-cockpit__current-task-actions">
                      <el-button size="small" plain @click="taskInsightsVisible = !taskInsightsVisible">
                        {{ taskInsightsVisible ? '收起步骤流' : '展开步骤流' }}
                      </el-button>
                      <el-button size="small" plain @click="taskTableVisible = !taskTableVisible">
                        {{ taskTableVisible ? '收起设备结果' : '展开设备结果' }}
                      </el-button>
                      <el-button v-if="failedTaskDetails.length" size="small" type="warning" plain @click="retryFailedBatch" :loading="retryingFailedBatch">
                        补跑失败账号
                      </el-button>
                    </div>
                  </div>
                  <el-empty v-else description="还未启动批次" :image-size="48" />
                </article>
              </div>
            </section>
          </div>

          <aside class="register-launch-pad">
            <div class="register-launch-pad__head">
              <span>LAUNCH CONTROL</span>
              <strong>{{ currentTask ? `${taskStatusLabel} · ${taskProgressValue}%` : '批次待启动' }}</strong>
            </div>

            <div class="register-launch-pad__metrics">
              <div class="register-launch-pad__metric">
                <span>分配目标</span>
                <strong>{{ launchTargetCount }}</strong>
              </div>
              <div class="register-launch-pad__metric">
                <span>账号计划</span>
                <strong>{{ accountPlans.length }}</strong>
              </div>
            </div>

            <div class="register-launch-pad__list">
              <div class="register-launch-pad__row">
                <span>归属模式</span>
                <strong>{{ workflowModeLabel }}</strong>
              </div>
              <div class="register-launch-pad__row">
                <span>接码平台</span>
                <strong>{{ smsPlatformLabel }}</strong>
              </div>
              <div class="register-launch-pad__row">
                <span>代理策略</span>
                <strong>{{ batchRandomIpEnabled ? '动态切换' : '保持现网' }}</strong>
              </div>
              <div class="register-launch-pad__row">
                <span>资料策略</span>
                <strong>{{ batchIdentityModeLabel }}</strong>
              </div>
            </div>

            <div class="register-launch-pad__checks">
              <div class="register-launch-pad__check" :class="{ 'is-on': batchRandomIpEnabled }">
                <span>随机 IP</span>
                <strong>{{ batchRandomIpEnabled ? 'ON' : 'OFF' }}</strong>
              </div>
              <div class="register-launch-pad__check" :class="{ 'is-on': batchPublishEnabled }">
                <span>发首笔记</span>
                <strong>{{ batchPublishEnabled ? 'ON' : 'OFF' }}</strong>
              </div>
              <div class="register-launch-pad__check" :class="{ 'is-on': batchNurtureEnabled }">
                <span>自动养号</span>
                <strong>{{ batchNurtureEnabled ? 'ON' : 'OFF' }}</strong>
              </div>
            </div>

            <el-button class="register-launch-pad__button" type="primary" @click="startBatchRegister" :loading="isSubmitting" :disabled="!canStartBatch">
              初始化并启动
            </el-button>
            <el-button plain class="register-launch-pad__secondary" @click="openSettingsPanel('register')">
              打开详细设置
            </el-button>

            <p class="register-launch-pad__hint">
              {{ currentTask ? compactTaskSummary(currentTask) : '启动后会在后台持续执行，下方任务中心会实时显示阶段、失败原因和补跑建议。' }}
            </p>
          </aside>
        </div>
      </section>

      <div v-if="showAdvancedWorkspace" class="register-detail-banner">
        <div>
          <strong>详细配置工作台</strong>
          <p>下面保留席位分配、单账号覆盖、模板编辑和实时任务跟踪，适合做精细化调优。</p>
        </div>
        <div class="toolbar-actions">
          <el-button plain @click="openSettingsPanel('register')">详细设置</el-button>
          <el-button plain @click="openImportSettings">导入参数</el-button>
        </div>
      </div>

      <div v-if="showAdvancedWorkspace" class="single-page-stage">
        <section class="stage-shell stage-shell--embedded stage-shell--resource">
        <div class="stage-main">
          <div class="stage-header">
            <div>
              <div class="stage-title">01 资源准备</div>
              <div class="stage-subtitle">先选模式、席位或设备；选完后下面账号区会立即生成并可直接编辑。</div>
            </div>
          </div>

          <div class="source-mode-grid">
            <div
              class="source-mode-card"
              :class="{ active: workflowMode === 'fresh_cloud' }"
              role="button"
              tabindex="0"
              @click="handleWorkflowModeChange('fresh_cloud')"
              @keydown.enter.prevent="handleWorkflowModeChange('fresh_cloud')"
              @keydown.space.prevent="handleWorkflowModeChange('fresh_cloud')"
            >
              <div class="source-mode-head">
                <strong>备份坑位注册</strong>
                <el-tag type="success">推荐</el-tag>
              </div>
              <p>从固定备份/母体开始，自动导入、起机、注册、改资料，适合做全新账号；先在这里完成整批初始化。</p>
            </div>
            <div
              class="source-mode-card"
              :class="{ active: workflowMode === 'existing_devices' }"
              role="button"
              tabindex="0"
              @click="handleWorkflowModeChange('existing_devices')"
              @keydown.enter.prevent="handleWorkflowModeChange('existing_devices')"
              @keydown.space.prevent="handleWorkflowModeChange('existing_devices')"
            >
              <div class="source-mode-head">
                <strong>复用已有设备</strong>
                <el-tag type="info">兼容</el-tag>
              </div>
              <p>直接在已在线设备上跑注册后链路，适合临时联调或复用现成云机。</p>
            </div>
          </div>

	          <template v-if="workflowMode === 'fresh_cloud'">
	            <div class="fresh-layout-grid">
	              <div class="plan-card">
                <div class="plan-card-head">
                  <strong>注册坑位</strong>
                <el-tag type="primary">{{ selectedTargetIndexes.length }} 个备份坑位</el-tag>
                </div>
                <div class="plan-field-grid">
                  <div class="field-stack">
                    <div class="mini-field-label">备份坑位</div>
                    <el-checkbox-group :model-value="selectedTargetIndexes" @change="handleTargetIndexesChange" class="slot-selector">
                      <el-checkbox-button v-for="slot in targetSlotOptions" :key="slot" :value="slot" :disabled="isTargetSlotUnavailable(slot)">
                        {{ formatTargetSlotOption(slot) }}
                      </el-checkbox-button>
                    </el-checkbox-group>
                  </div>
                  <div class="plan-subcard import-defaults-card">
                    <div class="plan-card-head">
                      <strong>导入设置</strong>
                      <div class="toolbar-actions">
                        <el-button size="small" plain @click="openImportSettings">统一设置</el-button>
                      </div>
                    </div>
                    <div class="hint">导入模式、机型、母体、并发和清理策略都在统一设置里配置。</div>
                  </div>
	                </div>
	              </div>

                <div class="plan-card">
                  <div class="plan-card-head">
                    <strong>账号数量</strong>
                  </div>
                  <div class="plan-field-grid">
                    <div class="field-stack">
                      <div class="mini-field-label">快捷规模</div>
                      <div class="scale-preset-row">
                        <el-button
                          v-for="preset in batchScalePresets"
                          :key="`scale-${preset}`"
                          size="small"
                          :type="Number(projectAccountCount) === preset ? 'primary' : 'default'"
                          @click="applyBatchScalePreset(preset)"
                        >
                          {{ preset }} 个
                        </el-button>
                      </div>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">每坑数量</div>
                      <el-input-number
                        v-model="projectAccountCount"
                        :min="1"
                        :max="200"
                        @change="handleProjectAccountCountChange"
                      />
                      <div class="hint">默认每坑 1 个；选 5 个坑位就生成 5 个账号计划，并按 5 路并发跑。</div>
                    </div>
                  </div>
                </div>
            </div>
          </template>

	          <template v-else>
	            <div class="stage-header">
              <div>
                <div class="stage-title stage-title-small">选择参与注册的设备</div>
                <div class="stage-subtitle">只有在线设备能进入已有设备模式，避免一开始就带入离线或坏环境。</div>
              </div>
              <el-button size="small" @click="loadDevices" :loading="loadingDevices">刷新设备</el-button>
            </div>

            <div class="filters register-filters">
              <el-input v-model="deviceSearch" placeholder="搜索设备名称、账号名或 IP" clearable class="filter-fluid" />
              <el-select v-model="deviceGroupFilter" placeholder="设备分组" clearable>
                <el-option label="全部分组" value="" />
                <el-option v-for="group in groupOptions" :key="group" :label="group" :value="group" />
              </el-select>
              <el-select v-model="deviceStatusFilter" placeholder="设备状态" clearable>
                <el-option label="全部状态" value="" />
                <el-option label="在线" value="online" />
                <el-option label="忙碌" value="busy" />
                <el-option label="离线" value="offline" />
                <el-option label="异常" value="error" />
              </el-select>
            </div>

            <el-table
              v-loading="loadingDevices"
              :data="filteredDevices"
              @selection-change="handleDeviceSelectionChange"
              height="430"
              class="register-table"
            >
              <el-table-column type="selection" width="55" :selectable="isDeviceSelectable" />
              <el-table-column prop="device_name" label="设备名称" min-width="180" />
              <el-table-column prop="device_id" label="设备ID" min-width="140" />
              <el-table-column prop="ip_address" label="IP地址" min-width="130" />
              <el-table-column label="状态" width="100">
                <template #default="{ row }">
                  <el-tag :type="getDeviceStatusMeta(row.status).type">
                    {{ getDeviceStatusMeta(row.status).label }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="group_name" label="分组" min-width="110" />
              <el-table-column prop="sim_phone" label="接码手机" min-width="120" />
              <el-table-column prop="current_account_name" label="当前账号" min-width="120" />
	            </el-table>
	          </template>

            <div class="plan-card register-category-card">
              <div class="plan-card-head">
                <strong>账号分类</strong>
                <el-tag type="success">{{ registerCategoryMode === 'custom' ? `${registerCustomCategories.length || 0} 个自定义分类` : '按席位 / 分组归类' }}</el-tag>
              </div>
              <div class="plan-field-grid">
                <div class="field-stack">
                  <div class="mini-field-label">分类方式</div>
                  <el-radio-group v-model="registerCategoryMode" size="small">
                    <el-radio-button value="slot">按席位 / 分组</el-radio-button>
                    <el-radio-button value="custom">自定义</el-radio-button>
                  </el-radio-group>
                  <div class="hint">
                    {{
                      registerCategoryMode === 'custom'
                        ? '输入后的自定义分类会跟着注册计划一起带到账号池。'
                        : workflowMode === 'fresh_cloud'
                          ? 'fresh cloud 会按席位自动落分类。'
                          : '复用已有设备时会优先按设备分组，没有分组则归到“复用设备”。'
                    }}
                  </div>
                </div>
                <div v-if="registerCategoryMode === 'custom'" class="field-stack">
                  <div class="mini-field-label">自定义分类</div>
                  <el-select
                    v-model="registerCustomCategories"
                    multiple
                    filterable
                    allow-create
                    default-first-option
                    collapse-tags
                    collapse-tags-tooltip
                    placeholder="输入后回车，可写多个"
                  >
                    <el-option v-for="category in registerCategorySuggestions" :key="`register-category-${category}`" :label="category" :value="category" />
                  </el-select>
                </div>
              </div>
            </div>
	        </div>
	        </section>

        <section class="stage-shell config-shell config-shell--single stage-shell--embedded">
        <div class="stage-main">
          <div class="stage-header">
            <div>
              <div class="stage-title">02 账号配置</div>
              <div class="stage-subtitle">同页直接改人设、首发笔记和首轮养号；固定参数和默认模板统一收进设置。</div>
            </div>
          </div>

          <div class="config-stage-top">
            <div class="config-command-bar">
              <div class="toolbar-actions">
                <el-button size="large" type="primary" @click="generatePersonaPreviewForAccounts" :loading="personaPreviewLoading" :disabled="!accountPlans.length">
                  批量生成随机头像 / 名称
                </el-button>
                <el-button size="large" plain @click="openSettingsPanel('register')">
                  详细设置
                </el-button>
                <el-button type="success" plain @click="saveWorkspaceSettings">
                  保存当前设置
                </el-button>
                <el-button @click="applyDefaultProfileToAccounts" :disabled="!accountPlans.length">套用默认资料</el-button>
              </div>
            </div>
          </div>

	          <div class="plan-card bulk-import-card">
	            <div class="plan-card-head">
	              <div>
	                <strong>批量导入账号清单</strong>
	                <div class="stage-subtitle">支持 CSV / Excel / JSON；按账号顺序覆盖当前计划，备份坑位模式会按导入行数自动补足波次数。</div>
	              </div>
	              <div class="toolbar-actions">
	                <el-button size="small" @click="downloadAccountTemplate('xlsx')">下载 XLSX 模板</el-button>
	                <el-button size="small" plain @click="downloadAccountTemplate('json')">JSON 模板</el-button>
	                <el-button size="small" type="primary" @click="triggerAccountImport" :loading="importingAccountFile">导入账号清单</el-button>
	              </div>
	            </div>
	            <div v-if="accountImportSummary" class="import-summary-bar">
	              <el-tag type="success">{{ accountImportSummary.file_name }}</el-tag>
	              <span>导入 {{ accountImportSummary.source_count }} 行，实际套用 {{ accountImportSummary.applied_count }} 个账号计划</span>
	              <span v-if="accountImportSummary.truncated_count > 0" class="warning-text">超出 {{ accountImportSummary.truncated_count }} 行已截断</span>
              <span v-if="accountImportSummary.expanded_count > 0">已自动扩到 {{ accountImportSummary.result_account_count }} 个账号</span>
            </div>
            <input
              ref="accountImportInputRef"
              class="visually-hidden-input"
              type="file"
              accept=".xlsx,.xls,.csv,.json,application/json,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel"
              @change="handleAccountImportChange"
            />
          </div>

          <div class="section-block-head section-block-head--minimal">
            <div>
              <div class="aside-section-title">账号工作区</div>
              <div class="stage-subtitle">左侧只保留切换，右侧专注当前账号，去掉左右重复信息。</div>
            </div>
          </div>
          <div v-if="accountPlans.length" class="account-workspace-shell">
            <aside class="plan-card account-browser-panel">
              <div class="account-browser-head">
                <div>
                  <strong>账号列表</strong>
                </div>
                <el-tag type="info">{{ filteredAccountPlans.length }}</el-tag>
              </div>

                  <div class="account-browser-search">
                <el-input
                  v-model="accountBrowserSearch"
                  clearable
                  placeholder="搜索账号序号 / 波次 / 席位 / 名称"
                />
              </div>

              <div class="account-browser-toolbar">
                <template v-if="workflowMode === 'fresh_cloud' && accountPlans.length > selectedTargetIndexes.length">
                  <el-button size="small" :type="accountPlanViewMode === 'first_wave' ? 'primary' : 'default'" @click="accountPlanViewMode = 'first_wave'">
                    首波（{{ firstWaveAccountPlanCount }}）
                  </el-button>
                  <el-button size="small" :type="accountPlanViewMode === 'first_20' ? 'primary' : 'default'" @click="accountPlanViewMode = 'first_20'">
                    前 20（{{ firstTwentyAccountPlanCount }}）
                  </el-button>
                  <el-button size="small" :type="accountPlanViewMode === 'all' ? 'primary' : 'default'" @click="accountPlanViewMode = 'all'">
                    全部（{{ accountPlans.length }}）
                  </el-button>
                </template>
                <el-button size="small" plain @click="accountBrowserSearch = ''" :disabled="!accountBrowserHasConstraint">
                  清空筛选
                </el-button>
              </div>

              <div class="account-browser-filter">
                <el-button
                  v-for="item in accountBrowserFilterOptions"
                  :key="`browser-filter-${item.key}`"
                  size="small"
                  :type="accountBrowserFilter === item.key ? 'primary' : 'default'"
                  @click="accountBrowserFilter = item.key"
                >
                  {{ item.label }} · {{ item.count }}
                </el-button>
              </div>

              <div v-if="filteredAccountPlans.length" class="account-browser-list">
                <div
                  v-for="plan in filteredAccountPlans"
                  :key="plan.plan_key"
                  class="account-browser-item"
                  :class="{ active: isActiveAccountPlan(plan) }"
                  role="button"
                  tabindex="0"
                  @click="activatePlan(plan)"
                  @keydown.enter.prevent="activatePlan(plan)"
                  @keydown.space.prevent="activatePlan(plan)"
                >
                  <div class="account-browser-item__marker">{{ getPlanAvatarInitial(plan) }}</div>
                  <div class="account-browser-item__body">
	                    <div class="account-browser-item__title">
	                      <strong>{{ getPlanDisplayTitle(plan) }}</strong>
	                    </div>
	                    <div class="account-browser-item__meta">{{ getPlanDisplayMeta(plan) }} · {{ getPlanCategorySummary(plan) }}</div>
	                  </div>
	                </div>
              </div>
              <el-empty
                v-else
                class="account-browser-empty"
                :description="accountBrowserHasConstraint ? '没有匹配的账号计划' : '还没有账号计划'"
                :image-size="64"
              />
            </aside>

            <div v-if="activeAccountPlan" class="plan-card account-editor-stage">
              <div class="account-editor-stage__head">
	                <div>
	                  <div class="stage-title stage-title-small">{{ getPlanDisplayTitle(activeAccountPlan) }}</div>
	                  <div class="stage-subtitle">{{ getPlanDisplayMeta(activeAccountPlan) }} · {{ getPlanCategorySummary(activeAccountPlan) }} · 第 {{ activeAccountPositionLabel }} 个 · 已配置 {{ getPlanReadySectionCount(activeAccountPlan) }}/3 项</div>
	                </div>
                <div class="toolbar-actions">
                  <el-button size="small" plain @click="moveActivePlan(-1)" :disabled="activeAccountPlanIndex <= 0">上一个</el-button>
                  <el-button size="small" plain @click="moveActivePlan(1)" :disabled="activeAccountPlanIndex >= activeAccountPool.length - 1">下一个</el-button>
                  <el-button size="small" plain @click="generatePersonaPreviewForPlan(activeAccountPlan)" :loading="!!personaPlanLoadingMap[activeAccountPlan.plan_key]">
                    生成人设
                  </el-button>
                  <el-button size="small" plain @click="applyDefaultAllToPlan(activeAccountPlan)">
                    整号套默认
                  </el-button>
                  <el-button size="small" plain @click="confirmResetEntirePlan(activeAccountPlan)">
                    清空整号
                  </el-button>
                </div>
              </div>

              <el-tabs
                class="account-editor-tabs account-editor-tabs--stage"
                :model-value="getPlanEditorTab(activeAccountPlan.plan_key)"
                @tab-change="(tabName) => setPlanEditorTab(activeAccountPlan.plan_key, tabName)"
              >
                <el-tab-pane label="资料联动" name="profile">
                  <div class="plan-subcard account-editor-pane">
                  <div class="plan-card-head">
                    <strong>随机头像 / 名称</strong>
                    <div class="toolbar-actions toolbar-actions--section">
                      <el-switch v-model="activeAccountPlan.profile.enabled" />
                      <el-button size="small" plain @click="applyDefaultProfileToPlan(activeAccountPlan)">套默认</el-button>
                      <el-button size="small" plain @click="confirmResetPlanSection(activeAccountPlan, 'profile')">清空当前</el-button>
                    </div>
                  </div>
                    <div class="plan-field-grid plan-field-grid--compact">
                      <div class="field-stack field-span-2">
                        <div class="profile-inline-editor">
                          <div
                            class="profile-avatar-stage profile-avatar-stage--compact"
                            :class="{ 'profile-avatar-stage--empty': !getProfileAvatarPreview(activeAccountPlan.profile) }"
                          >
                            <img v-if="getProfileAvatarPreview(activeAccountPlan.profile)" :src="getProfileAvatarPreview(activeAccountPlan.profile)" alt="账号头像预览" />
                            <span v-else>{{ getPlanAvatarInitial(activeAccountPlan) }}</span>
                          </div>
                          <div class="profile-avatar-actions">
                            <el-upload
                              :show-file-list="false"
                              accept="image/*"
                              :disabled="activeAccountPlan.profile.auto_avatar"
                              :http-request="(option) => handleProfileAvatarUpload(option, activeAccountPlan.profile)"
                            >
                              <el-button plain :disabled="activeAccountPlan.profile.auto_avatar">
                                {{ getProfileAvatarPreview(activeAccountPlan.profile) ? '更换头像' : '上传头像' }}
                              </el-button>
                            </el-upload>
                            <el-button
                              link
                              type="danger"
                              :disabled="activeAccountPlan.profile.auto_avatar || (!activeAccountPlan.profile.avatar_path && !activeAccountPlan.profile.avatar_preview_url)"
                              @click="clearProfileAvatar(activeAccountPlan.profile)"
                            >
                              清空头像
                            </el-button>
                            <span class="profile-inline-editor__status">{{ getProfileEditorAvatarStatus(activeAccountPlan.profile) }}</span>
                          </div>
                        </div>
                      </div>
                      <div class="toggle-grid persona-mode-grid field-span-2">
                        <label><el-switch v-model="activeAccountPlan.profile.auto_nickname" /> 随机名称</label>
                        <label><el-switch v-model="activeAccountPlan.profile.auto_avatar" /> 随机头像</label>
                      </div>
                      <div class="field-stack field-span-2">
                        <div class="mini-field-label">名称</div>
                        <el-input
                          v-model="activeAccountPlan.profile.nickname"
                          :disabled="activeAccountPlan.profile.auto_nickname"
                          :placeholder="activeAccountPlan.profile.auto_nickname ? '当前账号会随机生成名称' : '手动输入这个账号的名称'"
                          clearable
                        />
                      </div>
                    </div>
                  </div>
                </el-tab-pane>

                <el-tab-pane label="首发笔记" name="publish">
                  <div class="plan-subcard account-editor-pane">
                  <div class="plan-card-head">
                    <strong>首发笔记模板</strong>
                    <div class="toolbar-actions toolbar-actions--section">
                      <el-switch v-model="activeAccountPlan.publish.enabled" />
                      <el-button size="small" plain @click="applyDefaultPublishToPlan(activeAccountPlan)">套默认</el-button>
                      <el-button size="small" plain @click="confirmResetPlanSection(activeAccountPlan, 'publish')">清空当前</el-button>
                    </div>
                  </div>
                    <div class="publish-studio-shell">
                      <div class="publish-studio-editor">
                        <div class="field-stack">
                          <div class="mini-field-label">整段输入</div>
                          <el-input
                            v-model="activeAccountPlan.publish.combined_text"
                            type="textarea"
                            :rows="4"
                            :placeholder="'第一行标题\n中间写正文\n最后一行写：建发朗云 #马年建骐骥 #建发房产'"
                            @blur="applyPublishCombinedInput(activeAccountPlan.publish)"
                          />
                          <div class="inline-field-group inline-field-group-auto">
                            <span class="hint">先整段写，点击右侧直接拆到编辑器。</span>
                            <el-button link type="primary" @click="applyPublishCombinedInput(activeAccountPlan.publish)">解析到编辑器</el-button>
                          </div>
                        </div>
                        <div class="field-stack">
                          <div class="mini-field-label">图片素材</div>
                          <div class="publish-media-panel publish-media-panel--flat">
                            <div class="publish-media-head">
                              <strong>封面和附图放一起管理</strong>
                              <span class="hint">第一张默认封面，也可以随时改成封面 · {{ getPublishAssetCount(activeAccountPlan.publish) }}/9</span>
                            </div>
                            <div class="publish-media-grid publish-media-grid--unified">
                              <el-upload :show-file-list="false" accept="image/*" :http-request="(option) => handleUnifiedPublishAssetUpload(option, activeAccountPlan.publish)">
                                <div class="asset-upload-tile asset-upload-tile--wide">
                                  <strong>上传图片</strong>
                                  <span>封面和正文图都从这里加，自动按顺序放入。</span>
                                </div>
                              </el-upload>
                              <div
                                v-for="item in getPublishMediaEntries(activeAccountPlan.publish)"
                                :key="`plan-media-${activeAccountPlan.plan_key}-${item.key}`"
                                class="media-thumb media-thumb--unified"
                              >
                                <img :src="item.url" :alt="item.role === 'cover' ? '封面预览' : '正文图片预览'" />
                                <div class="media-thumb-meta media-thumb-meta--stacked">
                                  <div class="media-thumb-badges">
                                    <span class="media-thumb-role" :class="{ 'media-thumb-role--cover': item.role === 'cover' }">{{ item.role === 'cover' ? '封面' : `附图 ${item.index + 1}` }}</span>
                                  </div>
                                  <div class="toolbar-actions">
                                    <el-button
                                      v-if="item.role !== 'cover'"
                                      link
                                      type="primary"
                                      @click="setPublishImageAsCover(activeAccountPlan.publish, item.index)"
                                    >
                                      设为封面
                                    </el-button>
                                    <el-button
                                      link
                                      type="danger"
                                      @click="removePublishMediaEntry(activeAccountPlan.publish, item)"
                                    >
                                      移除
                                    </el-button>
                                  </div>
                                </div>
                              </div>
                            </div>
                          </div>
                        </div>
                        <div class="inline-field-group">
                          <div class="field-stack">
                            <div class="mini-field-label">标题</div>
                            <el-input v-model="activeAccountPlan.publish.title" placeholder="输入标题" @input="autoEnablePublish(activeAccountPlan.publish)" />
                          </div>
                          <div class="field-stack">
                            <div class="mini-field-label">话题</div>
                            <el-input v-model="activeAccountPlan.publish.topics_text" type="textarea" :rows="3" placeholder="建发朗云 #马年建骐骥 #建发房产" @input="autoEnablePublish(activeAccountPlan.publish)" />
                          </div>
                        </div>
                        <div class="field-stack">
                          <div class="mini-field-label">正文</div>
                          <el-input v-model="activeAccountPlan.publish.body" type="textarea" :rows="6" placeholder="输入正文内容" @input="autoEnablePublish(activeAccountPlan.publish)" />
                        </div>
                      </div>

                      <div class="publish-phone-preview interactive-publish-preview">
                        <div class="publish-phone-header">
                          <strong>笔记预览</strong>
                          <el-tag size="small" effect="plain">{{ getPublishAssetCount(activeAccountPlan.publish) }}/9 图</el-tag>
                        </div>
                        <div class="phone-frame compose-phone-frame">
                          <div class="phone-status-bar">9:41</div>
                          <div class="phone-cover">
                            <img v-if="getPublishPreviewImage(activeAccountPlan.publish)" :src="getPublishPreviewImage(activeAccountPlan.publish)" alt="封面预览" />
                            <div v-else class="phone-cover-placeholder">上传图片后，这里显示封面</div>
                          </div>
                          <div class="phone-note-body">
                            <strong>{{ activeAccountPlan.publish.title || '未填写时沿用默认标题' }}</strong>
                            <p>{{ activeAccountPlan.publish.body || '正文留空时会沿用默认模板。' }}</p>
                            <div class="topic-chip-row">
                              <span v-for="topic in normalizeTopicTextList(activeAccountPlan.publish.topics_text)" :key="`plan-topic-${activeAccountPlan.plan_key}-${topic}`" class="topic-chip">#{{ topic }}</span>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                </el-tab-pane>

                <el-tab-pane label="首轮养号" name="nurture">
                  <div class="plan-subcard account-editor-pane">
                  <div class="plan-card-head">
                    <strong>首轮养号模板</strong>
                    <div class="toolbar-actions toolbar-actions--section">
                      <el-switch v-model="activeAccountPlan.nurture.enabled" />
                      <el-button size="small" plain @click="applyRecommendedFirstNurturePlan(activeAccountPlan.nurture)">套推荐首轮</el-button>
                      <el-button size="small" plain @click="applyDefaultNurtureToPlan(activeAccountPlan)">套默认</el-button>
                      <el-button size="small" plain @click="confirmResetPlanSection(activeAccountPlan, 'nurture')">清空当前</el-button>
                    </div>
                  </div>
                    <div class="inline-field-group nurture-simple-grid">
                      <div class="field-stack">
                        <div class="mini-field-label">整体时长（分钟）</div>
                        <el-input-number v-model="activeAccountPlan.nurture.duration_minutes" :min="5" :max="180" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">执行方式</div>
                        <el-select v-model="activeAccountPlan.nurture.execution_strategy" @change="autoEnableNurture(activeAccountPlan.nurture)">
                          <el-option label="单段养号" value="single" />
                          <el-option label="首轮混合方案（推荐）" value="mixed_first_session" />
                        </el-select>
                      </div>
                    </div>
                    <div class="inline-field-group nurture-simple-grid">
                      <div class="field-stack">
                        <div class="mini-field-label">{{ isMixedFirstNurturePlan(activeAccountPlan.nurture) ? '每组指定命中数' : '每个用户互动笔记数' }}</div>
                        <el-input-number v-model="activeAccountPlan.nurture.target_notes_per_user" :min="1" :max="10" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                      </div>
                      <div class="field-stack" v-if="isMixedFirstNurturePlan(activeAccountPlan.nurture)">
                        <div class="mini-field-label">指定笔记条数</div>
                        <el-input-number v-model="activeAccountPlan.nurture.targeted_task_limit" :min="0" :max="10" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                      </div>
                    </div>
                    <div v-if="isMixedFirstNurturePlan(activeAccountPlan.nurture)" class="stage-subtitle">
                      注册成功后会自动拆成 3 段：主页随机、搜索随机、指定笔记。当前没填搜索任务时，会先只跑主页随机。
                    </div>
                    <div class="nurture-task-list">
                      <div v-for="(task, index) in ensureNurtureSearchTasks(activeAccountPlan.nurture)" :key="`plan-nurture-${activeAccountPlan.plan_key}-${index}`" class="nurture-task-card">
                        <div class="nurture-task-head">
                          <strong>搜索任务 {{ index + 1 }}</strong>
                          <div class="toolbar-actions">
                            <el-button size="small" text type="danger" @click="removeNurtureSearchTask(activeAccountPlan.nurture, index)" :disabled="activeAccountPlan.nurture.search_tasks.length === 1">删除</el-button>
                          </div>
                        </div>
                        <div class="field-stack">
                          <div class="mini-field-label">搜索词</div>
                          <el-input v-model="task.keyword" placeholder="如 建发朗云" @input="autoEnableNurture(activeAccountPlan.nurture)" />
                        </div>
                        <div class="inline-field-group">
                          <div class="field-stack">
                            <div class="mini-field-label">目标用户</div>
                            <el-input v-model="task.target_users_text" type="textarea" :rows="3" placeholder="一行一个目标用户" @input="autoEnableNurture(activeAccountPlan.nurture)" />
                          </div>
                          <div class="field-stack">
                            <div class="mini-field-label">笔记标题关键词</div>
                            <el-input v-model="task.note_title_keywords_text" type="textarea" :rows="3" placeholder="一行一个关键词，可选" @input="autoEnableNurture(activeAccountPlan.nurture)" />
                          </div>
                        </div>
                      </div>
                    </div>
                    <div class="toolbar-actions">
                      <el-button plain @click="addNurtureSearchTask(activeAccountPlan.nurture); autoEnableNurture(activeAccountPlan.nurture)">新增搜索任务</el-button>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">随机搜索词池</div>
                      <el-input
                        v-model="activeAccountPlan.nurture.random_search_keywords_text"
                        type="textarea"
                        :rows="3"
                        placeholder="一行一个随机搜索词；随机搜索阶段只会从这里挑词，不复用上面的指定目标词。"
                        @input="autoEnableNurture(activeAccountPlan.nurture)"
                      />
                    </div>
                    <div v-if="isMixedFirstNurturePlan(activeAccountPlan.nurture)" class="inline-field-group nurture-simple-grid">
                      <div class="field-stack">
                        <div class="mini-field-label">指定段占比（%）</div>
                        <el-input-number v-model="activeAccountPlan.nurture.mixed_targeted_ratio_percent" :min="0" :max="100" :step="5" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                        <small>留空时按系统自动分配</small>
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">随机中主页占比（%）</div>
                        <el-input-number v-model="activeAccountPlan.nurture.mixed_home_feed_ratio_percent" :min="0" :max="100" :step="5" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">随机换词概率（%）</div>
                        <el-input-number v-model="activeAccountPlan.nurture.random_search_switch_probability_percent" :min="0" :max="100" :step="5" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                      </div>
                    </div>
                    <div class="toggle-pair">
                      <label><el-switch v-model="activeAccountPlan.nurture.browse_only" /> {{ isMixedFirstNurturePlan(activeAccountPlan.nurture) ? '指定段只浏览' : '随机养号（只浏览）' }}</label>
                      <label><el-switch v-model="activeAccountPlan.nurture.like" :disabled="activeAccountPlan.nurture.browse_only" /> 点赞</label>
                      <label><el-switch v-model="activeAccountPlan.nurture.collect" :disabled="activeAccountPlan.nurture.browse_only" /> 收藏</label>
                      <label><el-switch v-model="activeAccountPlan.nurture.follow_author" :disabled="activeAccountPlan.nurture.browse_only" /> 关注作者</label>
                      <label><el-switch v-model="activeAccountPlan.nurture.fail_pipeline_on_error" /> 养号失败即失败</label>
                    </div>
                    <div class="inline-field-group">
                      <div class="field-stack" v-if="!isMixedFirstNurturePlan(activeAccountPlan.nurture)">
                        <div class="mini-field-label">随机入口</div>
                        <el-select v-model="activeAccountPlan.nurture.browse_entry_mode" :disabled="!activeAccountPlan.nurture.browse_only" @change="autoEnableNurture(activeAccountPlan.nurture)">
                          <el-option label="搜索流" value="search" />
                          <el-option label="主页信息流" value="home_feed" />
                        </el-select>
                      </div>
                      <div class="field-stack" v-else>
                        <div class="mini-field-label">随机入口</div>
                        <div>自动混合：主页信息流 + 搜索流</div>
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">评论文案池</div>
                        <el-input
                          v-model="activeAccountPlan.nurture.comment_pool_text"
                          type="textarea"
                          :rows="3"
                          :disabled="activeAccountPlan.nurture.browse_only"
                          placeholder="一行一条评论；仅对命中的目标作者笔记生效"
                          @input="autoEnableNurture(activeAccountPlan.nurture)"
                        />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">最多评论</div>
                        <el-input-number v-model="activeAccountPlan.nurture.max_comments" :min="0" :max="20" :disabled="activeAccountPlan.nurture.browse_only" @change="autoEnableNurture(activeAccountPlan.nurture)" />
                      </div>
                    </div>
                  </div>
                </el-tab-pane>
	              </el-tabs>
	            </div>
	          </div>
	          <el-empty v-else :description="workflowMode === 'fresh_cloud' ? '请先在资源区选择备份坑位，系统会自动生成账号清单。' : '请先在资源区选择设备，系统会自动生成账号清单。'" :image-size="60" />

          </div>
        </section>

        <section class="stage-shell confirm-shell confirm-shell--single stage-shell--embedded">
        <div class="stage-main">
          <div class="stage-header stage-header--launch">
            <div>
              <div class="stage-title">03 启动与跟踪</div>
              <div class="stage-subtitle">同页检查资源、验证码策略和账号联动，确认后直接启动，不再切步骤。</div>
            </div>
            <div class="toolbar-actions">
              <el-button v-if="currentTask" size="small" plain @click="refreshTaskStatus">刷新任务</el-button>
              <el-button v-if="currentTask" size="small" plain @click="loadTaskDetails">查看进度</el-button>
              <el-button type="primary" @click="startBatchRegister" :loading="isSubmitting" :disabled="!canStartBatch">
                启动完整流程
              </el-button>
            </div>
          </div>

          <div class="launch-inline-status">
            <div>
              <strong>{{ currentTask ? `${taskStatusLabel} · ${taskProgressValue}%` : '还未启动批次' }}</strong>
              <p>{{ currentTask ? compactTaskSummary(currentTask) : '资源和账号配置确认无误后，直接在这里启动；启动后的实时进度会出现在下方。' }}</p>
            </div>
            <el-progress
              v-if="currentTask"
              :percentage="taskProgressValue"
              :stroke-width="8"
              :status="currentTask.status === 'completed' ? 'success' : undefined"
            />
          </div>

          <div class="launch-summary-grid">
            <article class="launch-summary-card launch-summary-card--primary">
              <span>批次范围</span>
              <strong>{{ workflowModeLabel }}</strong>
              <p>{{ launchRangeSummary }}</p>
            </article>
            <article class="launch-summary-card">
              <span>注册与接码</span>
              <strong>{{ smsCountryLabel }} · {{ smsPlatformLabel }}</strong>
              <p>{{ registerConfig.sms_platform === 'fivesim' ? `运营商 ${smsOperatorLabel} · ${captchaSolverLabel}` : captchaSolverLabel }}</p>
            </article>
            <article class="launch-summary-card">
              <span>执行策略</span>
              <strong>并发 {{ resolveEffectiveRegisterConcurrent() }} / 重试 {{ registerConfig.retry_times }}</strong>
              <p>{{ registerConfig.non_interactive ? '后台非交互执行' : '允许人工介入' }} · 预计 {{ estimatedMinutes }} 分钟</p>
            </article>
            <article class="launch-summary-card">
              <span>初始化联动</span>
              <strong>{{ profileEnabledCount }} / {{ nurtureEnabledCount }} / {{ publishEnabledCount }}</strong>
              <p>资料 / 养号 / 发文都会随注册链路一起执行；当前页面先把整批初始化一次做完。</p>
            </article>
          </div>

          <div class="launch-readiness-shell">
            <div class="section-block-head">
              <div>
                <div class="detail-title">启动前检查</div>
                <div class="stage-subtitle">把关键风险点收成 5 个检查项，确保启动前一眼看清。</div>
              </div>
              <div class="toolbar-actions">
                <el-tag type="info">{{ launchTargetCountLabel }}</el-tag>
                <el-tag type="success">{{ accountPlans.length }} 个账号计划</el-tag>
              </div>
            </div>

            <div class="launch-readiness-grid">
              <div class="check-item launch-check-item">
                <strong>设备检查</strong>
                <span>{{ workflowMode === 'fresh_cloud' ? `已选 ${selectedTargetIndexes.length} 个备份坑位，启动时直接使用对应坑位注册。` : `已选 ${selectedDevices.length} 台，在线可启动 ${selectableDeviceCount} 台。` }}</span>
              </div>
              <div class="check-item launch-check-item">
                <strong>验证码检查</strong>
                <span>{{ registerConfig.captcha_solver === 'jshook' ? '本批次走 jshook 主入口，AI 优先识别，失败再回退本地模板。' : '当前为人工验证码模式，请提前安排人工值守。' }}</span>
              </div>
              <div class="check-item launch-check-item">
                <strong>接码检查</strong>
                <span>{{ registerConfig.sms_platform === 'fivesim' ? `当前 5sim 选择 ${smsCountryLabel} · ${smsOperatorLabel}` : `当前 ${smsPlatformLabel} 选择 ${smsCountryLabel}` }}</span>
              </div>
              <div class="check-item launch-check-item">
                <strong>流程追踪</strong>
                <span>任务启动后会按设备维度实时写入详细步骤时间线，失败也会保留阶段和恢复建议。</span>
              </div>
              <div class="check-item launch-check-item">
                <strong>账号计划检查</strong>
                <span>本批次共 {{ accountPlans.length }} 个账号计划，资料联动 {{ profileEnabledCount }} 个，首轮养号 {{ nurtureEnabledCount }} 个，首发笔记 {{ publishEnabledCount }} 个。</span>
              </div>
            </div>
          </div>

        </div>
        </section>
      </div>
    </el-card>

    <el-card v-if="showAdvancedWorkspace" class="panel-card history-panel">
      <template #header>
        <div class="section-block-head">
          <div>
            <div class="section-title">最近任务记录</div>
            <div class="section-subtitle">这里会保留最近的注册批次；刷新页面后也能回看成功、失败和失败阶段。</div>
          </div>
          <div class="toolbar-actions">
            <el-button size="small" @click="loadRecentBatchTasks" :loading="recentTasksLoading">刷新记录</el-button>
          </div>
        </div>
      </template>

      <el-empty v-if="!recentTasks.length && !recentTasksLoading" description="还没有批量注册历史记录" :image-size="72" />

      <div v-else class="history-stack history-stack--cards">
        <div
          v-for="task in recentTasks"
          :key="task.batch_id"
          class="history-card"
          :class="{ active: currentTask?.batch_id === task.batch_id, 'is-failed': String(task.status || '') === 'failed' }"
          role="button"
          tabindex="0"
          @click="loadTaskRecord(task.batch_id, { silent: true })"
          @keydown.enter.prevent="loadTaskRecord(task.batch_id, { silent: true })"
        >
          <div class="history-card__head">
            <div class="history-card__main">
              <div class="history-card__title-row">
                <strong>{{ getTaskReadableTitle(task) }}</strong>
                <el-tag size="small" :type="getTaskStatusType(task.status)">{{ getTaskStatusText(task.status) }}</el-tag>
                <span class="history-card__progress">{{ Number(task.progress_percentage || 0) }}%</span>
              </div>
              <div class="history-card__meta">
                <span>{{ formatDateTime(task.created_at) }}</span>
                <span>{{ task.batch_id }}</span>
                <el-tag v-if="currentTask?.batch_id === task.batch_id" size="small" type="success" effect="plain">当前查看</el-tag>
              </div>
            </div>
            <div class="history-card__actions">
              <el-button size="small" type="primary" plain @click.stop="loadTaskRecord(task.batch_id)">查看记录</el-button>
            </div>
          </div>

          <div v-if="getTaskReadableDetails(task).length" class="history-card__summary">
            <span
              v-for="segment in getTaskReadableDetails(task)"
              :key="`${task.batch_id}-${segment}`"
              class="history-summary-pill"
            >
              {{ segment }}
            </span>
          </div>

          <div class="history-card__footer">
            <div class="history-card__results">
              <span class="history-stat-chip">成功 {{ task.success_count || 0 }}</span>
              <span class="history-stat-chip history-stat-chip--danger">失败 {{ task.failed_count || 0 }}</span>
              <span class="history-stat-chip history-stat-chip--muted">运行中 {{ task.running_count || 0 }}</span>
            </div>
            <div class="history-card__progressbar">
              <div class="history-card__progressbar-head">
                <span>完成度</span>
                <strong>{{ Number(task.progress_percentage || 0) }}%</strong>
              </div>
              <el-progress :percentage="Number(task.progress_percentage || 0)" :show-text="false" />
            </div>
          </div>
        </div>
      </div>
    </el-card>

    <el-card v-if="showAdvancedWorkspace && currentTask" class="panel-card progress-panel">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">任务进度中心</div>
            <div class="section-subtitle">当前批次 {{ currentTask.batch_id }}，可实时查看设备级进度和详细步骤。</div>
          </div>
          <div class="toolbar-actions">
            <el-button
              v-if="failedTaskDetails.length"
              size="small"
              type="danger"
              plain
              @click="retryFailedBatch"
              :loading="retryingFailedBatch"
            >
              一键补跑失败账号
            </el-button>
            <el-button v-if="currentTaskDetails.length" size="small" plain @click="exportTaskResults('all')">导出全部结果</el-button>
            <el-button v-if="successfulTaskDetails.length" size="small" plain @click="exportTaskResults('success')">导出成功结果</el-button>
            <el-button v-if="failedTaskDetails.length" size="small" plain @click="exportTaskResults('failed')">导出失败结果</el-button>
            <el-button
              v-if="canPauseCurrentTask"
              size="small"
              type="warning"
              plain
              @click="pauseBatchTask"
            >
              暂停/停止批次
            </el-button>
            <el-button size="small" @click="refreshTaskStatus">刷新状态</el-button>
            <el-button size="small" @click="loadTaskDetails">刷新设备进度</el-button>
          </div>
        </div>
      </template>

      <div class="progress-hero-shell">
        <div class="progress-hero-main">
          <div class="progress-top">
            <div>
              <div class="progress-title">{{ taskStatusLabel }}</div>
              <div class="progress-subtitle">当前阶段：{{ latestStageLabel }}</div>
            </div>
            <div class="toolbar-actions">
              <el-tag :type="getTaskStatusType(currentTask.status)">{{ taskStatusLabel }}</el-tag>
              <el-tag effect="plain">{{ taskProgressValue }}%</el-tag>
            </div>
          </div>

          <div class="progress-meta-grid">
            <div class="progress-meta-card">
              <span>创建时间</span>
              <strong>{{ formatDateTime(currentTask.created_at) }}</strong>
            </div>
            <div class="progress-meta-card">
              <span>开始时间</span>
              <strong>{{ formatDateTime(currentTask.started_at) }}</strong>
            </div>
            <div class="progress-meta-card progress-meta-card--wide">
              <span>批次摘要</span>
              <strong>{{ currentTask.summary || '--' }}</strong>
            </div>
          </div>
        </div>

        <div class="progress-hero-side">
          <div class="progress-stats-grid">
            <div class="progress-stat-card">
              <span>总数</span>
              <strong>{{ currentTask.total_count }}</strong>
            </div>
            <div class="progress-stat-card success">
              <span>成功</span>
              <strong>{{ currentTask.success_count }}</strong>
            </div>
            <div class="progress-stat-card failed">
              <span>失败</span>
              <strong>{{ currentTask.failed_count }}</strong>
            </div>
            <div class="progress-stat-card warning">
              <span>进行中</span>
              <strong>{{ activeDetailCount || currentTask.running_count }}</strong>
            </div>
          </div>

          <div class="progress-bar-wrap progress-bar-wrap--embedded">
            <div class="progress-bar-head">
              <span>批次完成度</span>
              <strong>{{ taskProgressValue }}%</strong>
            </div>
            <el-progress :percentage="taskProgressValue" :status="currentTask.status === 'completed' ? 'success' : undefined" />
          </div>
        </div>
      </div>

      <div v-if="failedTaskDetails.length" class="failure-feedback-panel">
        <div class="section-block-head">
          <div class="detail-title">失败反馈</div>
          <div class="toolbar-actions">
            <el-tag type="danger">{{ failedTaskDetails.length }} 个失败账号</el-tag>
            <el-button size="small" type="danger" plain @click="retryFailedBatch" :loading="retryingFailedBatch">补跑失败账号</el-button>
            <el-button size="small" plain @click="exportTaskResults('failed')">导出失败清单</el-button>
          </div>
        </div>
        <div class="failure-feedback-list">
          <div v-for="row in failedTaskDetails" :key="`failed-${row.device_id}`" class="failure-feedback-card">
            <div class="failure-feedback-head">
              <div>
                <strong>{{ formatTaskDeviceTitle(row) }}</strong>
                <div class="hint">{{ formatTaskDeviceSubtitle(row) }}</div>
                <div class="hint">失败阶段：{{ formatStageLabel(row.failure_stage || row.current_stage) }}</div>
                <div class="failure-feedback-meta">
                  <el-tag v-if="resolveFailureCategory(row)" size="small" :type="getFailureCategoryType(resolveFailureCategory(row))">
                    {{ getFailureCategoryText(resolveFailureCategory(row)) }}
                  </el-tag>
                  <el-tag v-if="row.attempts" size="small" effect="plain">
                    已尝试 {{ row.attempts }}<template v-if="row.max_attempts"> / {{ row.max_attempts }}</template> 次
                  </el-tag>
                </div>
              </div>
              <div class="toolbar-actions">
                <el-button
                  link
                  type="warning"
                  @click="retrySingleDevice(row)"
                  :loading="isRetryingDevice(row)"
                >
                  补跑这个账号
                </el-button>
                <el-button link type="primary" @click="openDeviceSteps(row)">查看详情</el-button>
              </div>
            </div>
            <div class="failure-reason-text">{{ row.failure_reason || row.message || '未知错误' }}</div>
            <div class="failure-action-hint">{{ getFailureActionHint(row) }}</div>
          </div>
        </div>
      </div>
      <div v-if="currentTaskDetails.length" class="detail-toggle-row">
        <el-button text type="primary" @click="taskInsightsVisible = !taskInsightsVisible">
          {{ taskInsightsVisible ? '收起实时步骤流' : '展开实时步骤流' }}
        </el-button>
        <el-button text type="primary" @click="taskTableVisible = !taskTableVisible">
          {{ taskTableVisible ? '收起设备级结果' : '展开设备级结果' }}
        </el-button>
      </div>

      <div v-if="currentTaskDetails.length && taskInsightsVisible" class="live-progress-panel">
        <div class="live-progress-head">
          <div>
            <div class="detail-title">实时步骤流</div>
            <div class="stage-subtitle">建议把这块放在任务进度中心中上部：一边实时看当前设备动作，一边看完整流程跑到哪一步。</div>
          </div>
          <div class="toolbar-actions">
            <el-select v-model="liveFocusDeviceId" size="small" class="live-device-select" :disabled="!currentTaskDetails.length">
              <el-option
                v-for="row in currentTaskDetails"
                :key="row.device_id"
                :label="`${formatTaskDeviceTitle(row)} · ${getTaskStatusText(row.status)}`"
                :value="row.device_id"
              />
            </el-select>
            <el-button size="small" @click="refreshLiveFocusSteps" :loading="liveFocusLoading" :disabled="!liveFocusDevice">
              刷新当前步骤
            </el-button>
            <el-button size="small" type="primary" plain @click="liveFocusDevice && openDeviceSteps(liveFocusDevice)" :disabled="!liveFocusDevice">
              展开详细步骤
            </el-button>
          </div>
        </div>

        <div class="live-progress-grid">
          <div class="live-progress-card">
            <div class="live-card-meta">
              <div>
                <strong>{{ liveFocusDevice ? formatTaskDeviceTitle(liveFocusDevice) : '等待选择设备' }}</strong>
                <div v-if="liveFocusDevice" class="hint">{{ formatTaskDeviceSubtitle(liveFocusDevice) }}</div>
                <div class="hint">当前步骤：{{ formatStageLabel(liveFocusDevice?.current_stage) }}</div>
              </div>
              <div class="toolbar-actions">
                <el-tag v-if="liveFocusDevice" size="small" :type="getTaskStatusType(liveFocusDevice.status)">
                  {{ getTaskStatusText(liveFocusDevice.status) }}
                </el-tag>
                <el-tag v-if="liveFocusDevice" size="small" effect="plain">{{ liveFocusDevice.progress || 0 }}%</el-tag>
              </div>
            </div>

            <div v-if="liveFocusSummary" class="drawer-error-card compact-error-card">
              <div class="drawer-error-head">
                <strong>当前关注设备失败原因</strong>
                <div class="toolbar-actions">
                  <el-tag type="danger" size="small">{{ formatStageLabel(liveFocusSummary.stage) }}</el-tag>
                  <el-tag
                    v-if="resolveFailureCategory(liveFocusSummary)"
                    size="small"
                    :type="getFailureCategoryType(resolveFailureCategory(liveFocusSummary))"
                  >
                    {{ getFailureCategoryText(resolveFailureCategory(liveFocusSummary)) }}
                  </el-tag>
                </div>
              </div>
              <div class="drawer-error-message">{{ liveFocusSummary.error || liveFocusSummary.message || '未知错误' }}</div>
              <div class="failure-action-hint">{{ liveFocusSummary.action_hint }}</div>
            </div>

            <el-empty v-if="!liveRecentSteps.length && !liveFocusLoading" description="还没有实时步骤" :image-size="48" />

            <el-scrollbar v-else height="360px">
              <div class="live-step-list">
                <div v-for="step in liveRecentSteps" :key="`live-${step.id}`" class="live-step-item">
                  <div class="live-step-head">
                    <strong>{{ formatStageLabel(step.stage) }}</strong>
                    <div class="toolbar-actions">
                      <el-tag size="small" :type="getTaskStatusType(step.status)">{{ getTaskStatusText(step.status) }}</el-tag>
                      <el-tag size="small" effect="plain">{{ step.progress || 0 }}%</el-tag>
                    </div>
                  </div>
                  <div class="live-step-message">{{ step.message || '等待消息...' }}</div>
                  <div v-if="step.error && step.error !== step.message" class="timeline-error">{{ step.error }}</div>
                  <div class="live-step-time">{{ formatDateTime(step.updated_at || step.created_at) }}</div>
                </div>
              </div>
            </el-scrollbar>
          </div>

          <div class="live-progress-card">
            <div class="live-card-meta">
              <div>
                <strong>完整流程定位</strong>
                <div class="hint">按流程步骤看当前设备已经完成到哪里，最适合排查“卡在哪一步”。</div>
              </div>
              <el-tag size="small" type="info">{{ liveFlowPreview.filter(item => item.status === 'completed').length }}/{{ liveFlowPreview.length }}</el-tag>
            </div>

            <div class="live-flow-list">
              <div
                v-for="item in liveFlowPreview"
                :key="`flow-${item.key}`"
                class="live-flow-item"
                :class="[`is-${item.status}`]"
              >
                <div class="live-flow-index">{{ item.progress }}%</div>
                <div class="live-flow-copy">
                  <div class="live-flow-head">
                    <strong>{{ item.title }}</strong>
                    <el-tag size="small" :type="liveFlowTagTypeMap[item.status]">{{ liveFlowStatusTextMap[item.status] }}</el-tag>
                  </div>
                  <div class="hint">{{ item.description }}</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="step-actions task-actions">
        <el-button type="primary" @click="loadTaskDetails">查看详细进度</el-button>
        <el-button @click="resetTask">创建新任务</el-button>
      </div>

	      <div v-if="currentTaskDetails.length && taskTableVisible" class="detail-block">
	        <div class="section-block-head">
	          <div>
	            <div class="detail-title">设备级进度</div>
	            <div class="stage-subtitle">把状态、账号结果和失败原因放在一张表里，适合批量批次复盘和导出。</div>
	          </div>
	          <div class="toolbar-actions">
	            <el-select v-model="detailStatusFilter" size="small" class="result-filter-select">
	              <el-option label="全部结果" value="all" />
	              <el-option label="仅成功" value="success" />
	              <el-option label="仅失败" value="failed" />
	              <el-option label="仅进行中" value="running" />
	            </el-select>
	            <el-tag type="info">显示 {{ filteredCurrentTaskDetails.length }} / {{ currentTaskDetails.length }}</el-tag>
	            <el-button size="small" plain @click="exportTaskResults(detailStatusFilter === 'all' ? 'all' : detailStatusFilter)">导出当前筛选</el-button>
	          </div>
	        </div>
        <el-table :data="filteredCurrentTaskDetails" size="small" class="register-table">
          <el-table-column label="设备" min-width="190" show-overflow-tooltip>
            <template #default="{ row }">
              <div class="result-device-cell">
                <strong>{{ formatTaskDeviceTitle(row) }}</strong>
                <span>{{ formatTaskDeviceSubtitle(row) }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="波次/坑位" min-width="120">
            <template #default="{ row }">
              <span v-if="row.target_index">{{ `第 ${row.wave_index || 1} 波 · 坑位 ${row.target_index}` }}</span>
              <span v-else class="muted-inline">--</span>
            </template>
          </el-table-column>
          <el-table-column label="账号序号" width="90">
            <template #default="{ row }">
              <span>{{ row.account_index || '--' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag size="small" :type="getTaskStatusType(row.status)">
                {{ getTaskStatusText(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="尝试次数" width="110">
            <template #default="{ row }">
              <span>{{ formatAttemptText(row) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="progress" label="进度" width="80" />
          <el-table-column prop="current_stage" label="当前步骤" min-width="150" />
          <el-table-column label="手机号" min-width="130" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ row.registration_phone || '--' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="昵称 / 小红书号" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <div class="result-identity-cell">
                <strong>{{ row.display_name || row.nickname || '--' }}</strong>
                <span>{{ row.xhs_user_id || row.phone || '--' }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="联动结果" min-width="180">
            <template #default="{ row }">
              <div class="post-stage-tag-list">
                <el-tag size="small" :type="row.profile_success === true ? 'success' : (row.profile_success === false ? 'danger' : 'info')">
                  资料{{ row.profile_success === true ? '成功' : row.profile_success === false ? '失败' : '未执行' }}
                </el-tag>
                <el-tag size="small" :type="row.nurture_success === true ? 'success' : (row.nurture_success === false ? 'danger' : 'info')">
                  养号{{ row.nurture_success === true ? '成功' : row.nurture_success === false ? '失败' : '未执行' }}
                </el-tag>
                <el-tag size="small" :type="row.publish_success === true ? 'success' : (row.publish_success === false ? 'danger' : 'info')">
                  发文{{ row.publish_success === true ? '成功' : row.publish_success === false ? '失败' : '未执行' }}
                </el-tag>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="笔记链接" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <a v-if="row.published_link" :href="row.published_link" target="_blank" rel="noreferrer" class="inline-link">{{ row.published_link }}</a>
              <span v-else class="muted-inline">--</span>
            </template>
          </el-table-column>
          <el-table-column label="失败原因" min-width="240" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="row.failure_reason" class="failure-reason-text">{{ row.failure_reason }}</span>
              <span v-else class="muted-inline">--</span>
            </template>
          </el-table-column>
          <el-table-column label="建议处理" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ getFailureActionHint(row) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="message" label="最近消息" min-width="220" show-overflow-tooltip />
          <el-table-column prop="step_count" label="步骤数" width="80" />
          <el-table-column label="更新时间" width="160">
            <template #default="{ row }">
              {{ formatDateTime(row.updated_at) }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="120" fixed="right">
            <template #default="{ row }">
              <div class="table-action-stack">
                <el-button
                  v-if="row.status === 'failed'"
                  link
                  type="warning"
                  @click="retrySingleDevice(row)"
                  :loading="isRetryingDevice(row)"
                >
                  补跑
                </el-button>
                <el-button link type="primary" @click="openDeviceSteps(row)">查看步骤</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-card>

    <el-drawer
      v-model="settingsPanelOpen"
      size="100%"
      :with-header="false"
      class="settings-fullscreen-drawer"
      append-to-body
    >
      <div class="settings-panel-shell settings-panel-shell--wide" :class="{ 'settings-panel-shell--page': isSettingsPage }">
        <div class="settings-toolbar">
          <div class="settings-toolbar-copy">
            <div class="stage-title stage-title-small">统一设置</div>
            <div class="stage-subtitle">这里单独管理导入、注册、默认资料、默认发文和默认养号；重点是更快修改、更少跳转、更容易看清当前生效配置。</div>
          </div>
          <div class="toolbar-actions settings-toolbar-actions">
            <el-button size="small" plain @click="restoreSavedWorkspaceSettings">恢复上次保存</el-button>
            <el-button size="small" type="success" plain @click="saveWorkspaceSettings">保存当前设置</el-button>
            <el-button size="small" @click="closeSettingsPanel">返回批量注册</el-button>
          </div>
        </div>

        <div class="settings-meta-row">
          <span class="settings-meta-pill">{{ savedSettingsLabel || '尚未保存当前设置' }}</span>
          <span class="settings-meta-pill">导入：{{ importSettingsSummary }}</span>
          <span class="settings-meta-pill">注册：{{ registerSettingsSummary }}</span>
          <span class="settings-meta-pill">模板：{{ profileSettingsSummary }} / {{ publishSettingsSummary }} / {{ nurtureSettingsSummary }}</span>
        </div>

        <el-tabs v-model="settingsPanelTab" class="settings-inline-tabs">
          <el-tab-pane label="新机设置" name="import">
            <div class="settings-tab-pane">
              <div class="section-block-head">
                <div>
                  <div class="aside-section-title">备份坑位设置</div>
                  <div class="stage-subtitle">默认使用固定备份坑位注册；这里保留新建/导入参数，方便特殊批次切换。</div>
                </div>
                <div class="toolbar-actions">
                  <el-button size="small" @click="resetFreshCloudConfig">恢复默认</el-button>
                </div>
              </div>
              <el-form :model="freshCloudConfig" label-position="top" class="config-form config-form--settings">
                <el-form-item label="坑位模式">
                  <el-select v-model="freshCloudConfig.fresh_cloud_mode" class="field-full">
                    <el-option label="existing_backup_slot（固定备份坑位）" value="existing_backup_slot" />
                    <el-option label="create（新建云机）" value="create" />
                    <el-option label="import（完整备份导入）" value="import" />
                    <el-option label="copy（复制母体）" value="copy" />
                  </el-select>
                </el-form-item>
                <el-form-item v-if="freshCloudConfig.fresh_cloud_mode === 'create'" label="新机镜像">
                  <el-input v-model="freshCloudConfig.fresh_create_image" placeholder="如 25f099..._backup" clearable />
                </el-form-item>
                <el-form-item v-if="freshCloudConfig.fresh_cloud_mode === 'create'" label="新机 DNS">
                  <el-input v-model="freshCloudConfig.fresh_create_dns" placeholder="如 223.5.5.5" clearable />
                </el-form-item>
                <el-form-item label="目标机型">
                  <el-input v-model="freshCloudConfig.local_model" placeholder="如 SM-S9260_v9" clearable />
                </el-form-item>
                <el-form-item label="母体云机">
                  <el-input v-model="freshCloudConfig.template_cloud_name" placeholder="如 xhsBEIFEN1.5" clearable />
                </el-form-item>
                <el-form-item label="备份文件">
                  <el-input v-model="freshCloudConfig.template_backup_file" placeholder="如 /Users/qian/Downloads/魔云腾/tmp-backups/xxx.tar.gz" clearable />
                </el-form-item>
                <el-form-item label="云机名前缀">
                  <el-input v-model="freshCloudConfig.cloud_name_prefix" placeholder="如 xhs-reg" clearable />
                </el-form-item>
                <el-form-item label="准备 / 导入并发">
                  <div class="inline-field-group">
                    <el-input-number v-model="freshCloudConfig.fresh_cloud_prepare_concurrency" :min="1" :max="7" />
                    <el-input-number v-model="freshCloudConfig.fresh_cloud_import_concurrency" :min="1" :max="7" />
                  </div>
                </el-form-item>
                <el-form-item label="导入重试 / 间隔">
                  <div class="inline-field-group">
                    <el-input-number v-model="freshCloudConfig.fresh_cloud_import_attempts" :min="1" :max="10" />
                    <el-input-number v-model="freshCloudConfig.fresh_cloud_import_retry_delay_seconds" :min="1" :max="30" />
                  </div>
                </el-form-item>
                <el-form-item label="导入策略">
                  <div class="toggle-pair toggle-grid">
                    <label><el-switch v-model="freshCloudConfig.cleanup_stale_unregistered_clouds_before_import" /> 导入前清理未注册旧云机</label>
                    <label><el-switch v-model="freshCloudConfig.delete_failed_fresh_cloud" /> 流程失败时删除新云机</label>
                    <label><el-switch v-model="freshCloudConfig.switch_model_after_prepare" /> 导入后切换机型</label>
                    <label><el-switch v-model="freshCloudConfig.reset_app_on_fresh_cloud_initial" /> 首次就绪后清理 App 数据</label>
                  </div>
                </el-form-item>
              </el-form>
            </div>
          </el-tab-pane>

          <el-tab-pane label="注册参数" name="register">
            <div class="settings-tab-pane">
              <div class="section-block-head">
                <div>
                  <div class="aside-section-title">注册参数</div>
                  <div class="stage-subtitle">接码、AI、代理和并发都属于批次稳定参数，集中管理最省心。</div>
                </div>
              </div>
              <el-form :model="registerConfig" label-position="top" class="config-form config-form--settings">
                <div class="settings-form-grid">
                  <el-form-item label="注册脚本">
                    <el-select v-model="registerConfig.registration_script" class="field-full">
                      <el-option label="Optimized（固定）" value="optimized" />
                    </el-select>
                  </el-form-item>

                  <el-form-item label="接码平台">
                    <el-select v-model="registerConfig.sms_platform" class="field-full">
                      <el-option label="GrizzlySMS" value="grizzly_sms" />
                      <el-option label="5sim" value="fivesim" />
                    </el-select>
                  </el-form-item>

                  <el-form-item label="接码国家" class="settings-span-2">
                    <div class="field-stack">
                      <div class="inline-field-group inline-field-group-auto">
                        <el-select v-model="registerConfig.sms_country" class="field-full" :loading="smsCatalogLoading">
                          <el-option v-for="item in smsCountryOptions" :key="item.value" :label="item.label" :value="item.value" />
                        </el-select>
                        <el-button @click="loadSmsCatalog(registerConfig.sms_platform, true)" :loading="smsCatalogLoading">
                          刷新国家价格
                        </el-button>
                      </div>
                      <div class="hint">{{ smsCatalogHint }}</div>
                    </div>
                  </el-form-item>

                  <el-form-item v-if="registerConfig.sms_platform === 'fivesim'" label="5sim 运营商" class="settings-span-2">
                    <div class="field-stack">
                      <el-select v-model="registerConfig.sms_operator" class="field-full">
                        <el-option v-for="item in smsOperatorOptions" :key="item.value" :label="item.label" :value="item.value" />
                      </el-select>
                      <div class="hint">已支持美国 Virtual51；如果 5sim 后台更新了小红书国家和价格，点上面的“刷新国家价格”就会同步进来。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="验证码方案" class="settings-span-2">
                    <div class="field-stack">
                      <el-select v-model="registerConfig.captcha_solver" class="field-full" disabled>
                        <el-option label="jshook 主入口 + AI 优先识别" value="jshook" />
                      </el-select>
                      <div class="hint">验证码仍通过 jshook 执行，但会优先请求 AI 识别；AI 失败时再回退本地模板。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="jshook 命令" class="settings-span-2">
                    <div class="field-stack">
                      <el-input v-model="registerConfig.jshook_command" placeholder="留空则自动使用仓库内 jshook.py，也可手动覆盖" clearable />
                      <div class="hint">默认会优先使用当前仓库内的 /Users/qian/Downloads/魔云腾/jshook.py；只有你要切换到别的 jshook 时才需要手填。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="jshook 接口">
                    <el-input v-model="registerConfig.jshook_url" placeholder="例如：http://127.0.0.1:8001/solve" clearable />
                  </el-form-item>

                  <el-form-item label="AI 服务 URL">
                    <el-input v-model="registerConfig.captcha_ai_url" placeholder="例如：http://127.0.0.1:18081/solve" clearable />
                  </el-form-item>

                  <el-form-item label="上游 AI URL" class="settings-span-2">
                    <el-input v-model="registerConfig.captcha_upstream_base_url" placeholder="例如：https://987xyz.com/v1" clearable />
                  </el-form-item>

                  <el-form-item label="本地 AI 服务 Key" class="settings-span-2">
                    <el-input v-model="registerConfig.captcha_ai_api_key" placeholder="本地 /solve 鉴权 Key；没有可留空" show-password clearable />
                  </el-form-item>

                  <el-form-item label="AI 超时(秒)">
                    <el-input-number v-model="registerConfig.captcha_ai_timeout_seconds" :min="3" :max="60" />
                  </el-form-item>

                  <el-form-item label="AI 优先">
                    <div class="field-stack inline-switch">
                      <el-switch v-model="registerConfig.captcha_ai_prefer" :disabled="!registerConfig.captcha_ai_url" />
                      <div class="hint">开启后仍然通过 jshook 处理验证码，但会优先请求 AI，失败再回退本地模板；更适合追求批量成功率与总体吞吐。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="上游 AI Key" class="settings-span-2">
                    <el-input v-model="registerConfig.captcha_upstream_api_key" placeholder="填写上游 AI Key，可在这里随时切换" show-password clearable />
                  </el-form-item>

                  <el-form-item label="主模型">
                    <el-input v-model="registerConfig.captcha_upstream_model" placeholder="例如：gpt-5.4-mini" clearable />
                  </el-form-item>

                  <el-form-item label="备用模型">
                    <el-input v-model="registerConfig.captcha_upstream_model_candidates" placeholder="例如：gpt-5.4-mini,gpt-5.4" clearable />
                  </el-form-item>

                  <el-form-item label="单模型尝试次数">
                    <el-input-number v-model="registerConfig.captcha_upstream_attempts" :min="1" :max="5" />
                  </el-form-item>

                  <el-form-item label="AI 配置联调" class="settings-span-2">
                    <div class="field-stack">
                      <div class="inline-field-group inline-field-group-auto">
                        <el-button type="primary" plain @click="testCaptchaAiSettings" :loading="captchaAiTestLoading">
                          测试 AI 可用性
                        </el-button>
                        <el-button type="success" plain @click="saveCaptchaAiSettings" :loading="captchaAiSaveLoading">
                          保存到后台
                        </el-button>
                      </div>
                      <div class="hint">这里改的是当前后台默认的 AI 图像识别配置；测试会校验你填的 URL、Key、模型是否真的能用。</div>
                      <div v-if="captchaAiTestResult" class="hint">
                        <span :style="{ color: captchaAiTestResult.success ? 'var(--el-color-success)' : 'var(--el-color-danger)' }">
                          {{ captchaAiTestResult.message }}
                        </span>
                        <span v-if="captchaAiTestResult.model"> · 模型 {{ captchaAiTestResult.model }}</span>
                        <span v-if="captchaAiTestResult.detail"> · {{ captchaAiTestResult.detail }}</span>
                      </div>
                    </div>
                  </el-form-item>

                  <el-form-item label="代理提供方">
                    <div class="field-stack">
                      <el-select v-model="registerConfig.proxy_provider" class="field-full">
                        <el-option label="BenFuIP（奔富）" value="benfuip" />
                        <el-option label="CanghaiIP（沧海）" value="canghaiip" />
                      </el-select>
                      <div class="hint">正式固定流程默认走 BenFuIP；只有明确需要兼容旧批次时才切到沧海。</div>
                    </div>
                  </el-form-item>

                  <template v-if="registerConfig.proxy_provider === 'benfuip'">
                    <el-form-item label="奔富 UserID">
                      <div class="field-stack">
                        <el-input v-model="registerConfig.benfuip_userid" placeholder="例如：suitian；留空则使用后台默认配置" clearable />
                        <div class="hint">不填就走后台本地配置。当前账号下只有一条线路时，留空线路 ID 也可以直接用。</div>
                      </div>
                    </el-form-item>

                    <el-form-item label="奔富 API Key" class="settings-span-2">
                      <div class="field-stack">
                        <el-input v-model="registerConfig.benfuip_apikey" placeholder="留空则使用后台默认配置" show-password clearable />
                        <div class="hint">这里只做当前批次覆盖；不填时后端会读取本地默认 Key。</div>
                      </div>
                    </el-form-item>

                    <el-form-item label="线路 IPID" class="settings-span-2">
                      <div class="field-stack">
                        <el-select
                          v-model="registerConfig.benfuip_ipids"
                          multiple
                          filterable
                          allow-create
                          default-first-option
                          collapse-tags
                          collapse-tags-tooltip
                          class="field-full"
                          placeholder="可留空，留空表示使用账号下全部 socks5 线路"
                        >
                          <el-option
                            v-for="ipid in normalizeTextList(registerConfig.benfuip_ipids)"
                            :key="`benfuip-ipid-${ipid}`"
                            :label="ipid"
                            :value="ipid"
                          />
                        </el-select>
                        <div class="hint">如果你只想锁定某一条线路，就填对应 `ipid`；不填会从账号下全部线路里自动筛选。</div>
                      </div>
                    </el-form-item>

                    <el-form-item label="注册前先换线">
                      <div class="field-stack inline-switch">
                        <el-switch v-model="registerConfig.benfuip_live_exchange" />
                        <div class="hint">开启后会先调用奔富换线接口再测速；当前建议配合单个 `ipid` 使用。</div>
                      </div>
                    </el-form-item>

                    <el-form-item label="换线模式">
                      <div class="field-stack">
                        <el-radio-group v-model="registerConfig.benfuip_city_mode">
                          <el-radio-button label="random">随机</el-radio-button>
                          <el-radio-button label="region_random">按省随机</el-radio-button>
                          <el-radio-button label="specified">指定城市</el-radio-button>
                        </el-radio-group>
                        <div class="hint">默认随机；“按省随机”只在你已收集到的省内 cityid 中随机；“指定城市”会自动带上对应 cityid。</div>
                      </div>
                    </el-form-item>

                    <el-form-item v-if="registerConfig.benfuip_city_mode === 'specified'" label="奔富城市">
                      <div class="field-stack">
                        <div class="toolbar-actions toolbar-actions--dense">
                          <el-button plain @click="refreshBenfuCityCatalog" :loading="benfuCityCatalogLoading">刷新城市库</el-button>
                          <span class="hint">{{ benfuCityCatalog.length ? `已加载 ${benfuCityCatalog.length} 个城市` : '还没有城市缓存，先点刷新' }}</span>
                        </div>
                        <el-select
                          v-model="registerConfig.benfuip_selected_cityid"
                          filterable
                          clearable
                          class="field-full"
                          placeholder="选择奔富城市"
                        >
                          <el-option
                            v-for="item in benfuCityCatalogOptions"
                            :key="`benfu-city-${item.cityid}`"
                            :label="item.grouped_label"
                            :value="item.cityid"
                          />
                        </el-select>
                        <div class="hint">选择后会自动写入换线 cityid；不选时仍可手填 cityid。</div>
                      </div>
                    </el-form-item>

                    <el-form-item v-if="registerConfig.benfuip_city_mode === 'region_random'" label="省内候选">
                      <div class="field-stack">
                        <div class="toolbar-actions toolbar-actions--dense">
                          <el-button plain @click="refreshBenfuCityCatalog" :loading="benfuCityCatalogLoading">刷新城市库</el-button>
                          <span class="hint">{{ benfuRegionCitySummary || '当前省份还没有已缓存的城市，系统会先随机换线并自动补库' }}</span>
                        </div>
                      </div>
                    </el-form-item>

                    <el-form-item label="换线 CityID">
                      <div class="field-stack">
                        <el-input-number v-model="registerConfig.benfuip_change_cityid" :min="-999" :max="999999" />
                        <div class="hint">常用值：`0` 随机、`-999` 同城切换；指定城市模式下会自动带入。</div>
                      </div>
                    </el-form-item>
                  </template>

                    <el-form-item label="代理地区（可留空）" class="settings-span-2">
                    <div class="field-stack">
                      <el-select
                        v-model="registerConfig.proxy_target_region"
                        multiple
                        filterable
                        allow-create
                        default-first-option
                        collapse-tags
                        collapse-tags-tooltip
                        class="field-full"
                        placeholder="可多选；留空就是完全随机"
                      >
                        <el-option v-for="region in proxyRegionOptions" :key="`proxy-region-${region}`" :label="region" :value="region" />
                      </el-select>
                      <div class="hint">留空就是完全随机；如果你选了省，系统会按省随机。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="代理城市（可选）" class="settings-span-2">
                    <div class="field-stack">
                      <el-select
                        v-model="registerConfig.proxy_target_city"
                        multiple
                        filterable
                        allow-create
                        default-first-option
                        collapse-tags
                        collapse-tags-tooltip
                        class="field-full"
                        placeholder="比如 苏州市、杭州市、上海市；留空则只按省份随机"
                      >
                        <el-option v-for="city in proxyCitySuggestions" :key="`proxy-city-${city}`" :label="city" :value="city" />
                      </el-select>
                      <div class="hint">如果你指定城市，系统会优先按城市关键词筛节点；不填就只按省份/地域随机。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="历史 IP 去重" class="settings-span-2">
                    <div class="field-stack inline-switch">
                      <el-switch v-model="registerConfig.proxy_exclude_historical_used_ips" disabled />
                      <div class="hint">这个规则现在后端已强制写死：只要别的云机用过该 IP，就禁止再次使用；只有当前云机自己的历史 IP 才允许复用。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="后台非交互">
                    <div class="field-stack inline-switch">
                      <el-switch v-model="registerConfig.non_interactive" />
                      <div class="hint">批量任务建议保持开启；关闭后更适合命令行人工介入场景。</div>
                    </div>
                  </el-form-item>

                  <el-form-item :label="workflowMode === 'fresh_cloud' ? '实际并发' : '并发'" class="settings-span-2">
                    <template v-if="workflowMode === 'fresh_cloud'">
                      <div class="readonly-metric">并发由选中坑位自动决定：{{ resolveEffectiveRegisterConcurrent() }}</div>
                      <div class="hint">备份坑位模式会按选中坑位数运行；未选坑位时默认按注册数量挑空闲坑位。这里不需要手动调并发。</div>
                    </template>
                    <el-slider
                      v-else
                      v-model="registerConfig.concurrent"
                      :min="1"
                      :max="20"
                      :marks="{ 1: '1', 5: '5', 10: '10', 20: '20' }"
                      show-input
                      class="field-full"
                    />
                    <div v-if="workflowMode !== 'fresh_cloud'" class="hint">复用已有设备时会按这里的并发上限启动。</div>
                  </el-form-item>

                  <el-form-item label="重试次数">
                    <el-input-number v-model="registerConfig.retry_times" :min="0" :max="5" />
                  </el-form-item>

                  <el-form-item label="单账号总超时">
                    <div class="field-stack">
                      <el-input-number v-model="deviceAttemptTimeoutMinutes" :min="10" :max="120" />
                      <div class="hint">超过这个时间仍未跑完，就会自动中断、重置小红书、重启云机后重试。</div>
                    </div>
                  </el-form-item>

                  <el-form-item label="无反馈超时">
                    <div class="field-stack">
                      <el-input-number v-model="deviceNoFeedbackTimeoutMinutes" :min="3" :max="60" />
                      <div class="hint">如果这么久没有新的步骤反馈，就按“卡住”处理，自动恢复后再重试。</div>
                    </div>
                  </el-form-item>
                </div>
              </el-form>
            </div>
          </el-tab-pane>

          <el-tab-pane label="默认资料" name="profile">
            <div class="settings-tab-pane">
              <div class="section-block-head">
                <div>
                  <div class="aside-section-title">默认资料</div>
                  <div class="stage-subtitle">资料属于较稳定的人设参数，适合在这里统一设好，再按账号做少量覆盖。</div>
                </div>
                <div class="toolbar-actions">
                  <el-button size="small" plain @click="applyDefaultProfileToAccounts">套用到全部账号</el-button>
                </div>
              </div>
              <div class="plan-card settings-template-card">
                <div class="plan-card-head">
                  <strong>默认随机头像 / 名称</strong>
                  <el-switch v-model="batchDefaults.post_register_profile.enabled" />
                </div>
                <div class="plan-field-grid">
                  <div class="toggle-grid persona-mode-grid">
                    <label><el-switch v-model="batchDefaults.post_register_profile.auto_nickname" /> 随机名称</label>
                    <label><el-switch v-model="batchDefaults.post_register_profile.auto_avatar" /> 随机头像</label>
                  </div>
                  <div class="field-stack settings-span-2">
                    <div class="mini-field-label">默认头像预览 / 上传</div>
                    <div class="profile-avatar-uploader">
                      <div class="profile-avatar-stage" :class="{ 'profile-avatar-stage--empty': !getProfileAvatarPreview(batchDefaults.post_register_profile) }">
                        <img v-if="getProfileAvatarPreview(batchDefaults.post_register_profile)" :src="getProfileAvatarPreview(batchDefaults.post_register_profile)" alt="默认头像预览" />
                        <span v-else>默</span>
                      </div>
                      <div class="profile-avatar-copy">
                        <strong>{{ batchDefaults.post_register_profile.nickname || batchDefaults.post_register_profile.display_name || '默认名称会在这里显示' }}</strong>
                        <span>自动生成关闭后，可以直接上传默认头像或输入默认名称。</span>
                      </div>
                      <div class="profile-avatar-actions">
                        <el-upload
                          :show-file-list="false"
                          accept="image/*"
                          :disabled="batchDefaults.post_register_profile.auto_avatar"
                          :http-request="(option) => handleProfileAvatarUpload(option, batchDefaults.post_register_profile)"
                        >
                          <el-button plain :disabled="batchDefaults.post_register_profile.auto_avatar">
                            {{ getProfileAvatarPreview(batchDefaults.post_register_profile) ? '更换默认头像' : '上传默认头像' }}
                          </el-button>
                        </el-upload>
                        <el-button
                          link
                          type="danger"
                          :disabled="batchDefaults.post_register_profile.auto_avatar || (!batchDefaults.post_register_profile.avatar_path && !batchDefaults.post_register_profile.avatar_preview_url)"
                          @click="clearProfileAvatar(batchDefaults.post_register_profile)"
                        >
                          清空默认头像
                        </el-button>
                      </div>
                    </div>
                  </div>
                  <div class="field-stack settings-span-2">
                    <div class="mini-field-label">默认名称</div>
                    <el-input
                      v-model="batchDefaults.post_register_profile.nickname"
                      :disabled="batchDefaults.post_register_profile.auto_nickname"
                      :placeholder="batchDefaults.post_register_profile.auto_nickname ? '已开启随机名称' : '手动输入默认名称'"
                      clearable
                    />
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">性别 / 年龄段</div>
                    <div class="inline-field-group">
                      <el-select v-model="batchDefaults.post_register_profile.gender" placeholder="性别" clearable>
                        <el-option label="女" value="female" />
                        <el-option label="男" value="male" />
                      </el-select>
                      <el-input v-model="batchDefaults.post_register_profile.age_range" placeholder="如 25-28" clearable />
                    </div>
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">人设关键词</div>
                    <el-input v-model="batchDefaults.post_register_profile.keyword_text" placeholder="如 家居,园林,苏州,豪宅" clearable />
                  </div>
                  <div class="field-stack settings-span-2">
                    <div class="mini-field-label">头像路径 / 上传目录</div>
                    <div class="inline-field-group">
                      <el-input
                        v-model="batchDefaults.post_register_profile.avatar_path"
                        @input="handleProfileAvatarPathInput(batchDefaults.post_register_profile)"
                        :disabled="batchDefaults.post_register_profile.auto_avatar"
                        :placeholder="batchDefaults.post_register_profile.auto_avatar ? '已开启随机头像' : '服务器绝对路径，例如 /data/uploads/avatar/a01.jpg'"
                        clearable
                      />
                      <el-input v-model="batchDefaults.post_register_profile.remote_album_dir" placeholder="如 /sdcard/DCIM/CodexProfile" clearable />
                    </div>
                  </div>
                  <div class="toggle-pair">
                    <label><el-switch v-model="batchDefaults.post_register_profile.skip_avatar" /> 只改名称</label>
                    <label><el-switch v-model="batchDefaults.post_register_profile.skip_nickname" /> 只改头像</label>
                    <label><el-switch v-model="batchDefaults.post_register_profile.fail_pipeline_on_error" /> 资料失败即失败</label>
                  </div>
                </div>
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane label="默认发文" name="publish">
            <div class="settings-tab-pane">
              <div class="section-block-head">
                <div>
                  <div class="aside-section-title">默认发文模板</div>
                  <div class="stage-subtitle">默认标题、图片、话题和高级路径参数都收在这里；主工作区只做按账号覆盖。</div>
                </div>
                <div class="toolbar-actions">
                  <el-button size="small" plain @click="applyDefaultPublishToAccounts">套用到全部账号</el-button>
                </div>
              </div>
              <div class="plan-card settings-template-card publish-template-card">
                <div class="plan-card-head">
                  <strong>默认首发内容</strong>
                  <el-switch v-model="batchDefaults.post_register_publish.enabled" />
                </div>
                <div class="publish-studio-shell default-publish-shell">
                  <div class="publish-studio-editor">
                    <div class="field-stack">
                      <div class="mini-field-label">整段输入</div>
                      <el-input
                        v-model="batchDefaults.post_register_publish.combined_text"
                        type="textarea"
                        :rows="4"
                        :placeholder="'第一行标题\\n中间写正文\\n最后一行写：建发朗云 #马年建骐骥 #建发房产'"
                        @blur="applyPublishCombinedInput(batchDefaults.post_register_publish)"
                      />
                      <div class="inline-field-group inline-field-group-auto">
                        <span class="hint">先整段写，再自动拆成标题、正文和话题。</span>
                        <el-button link type="primary" @click="applyPublishCombinedInput(batchDefaults.post_register_publish)">解析到编辑器</el-button>
                      </div>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">封面 / 附图</div>
                      <div class="publish-media-panel publish-media-panel--flat">
                        <div class="publish-media-head">
                          <strong>统一素材墙</strong>
                          <span class="hint">第一张默认封面，可随时改封面 · {{ getPublishAssetCount(batchDefaults.post_register_publish) }}/9</span>
                        </div>
                        <div class="publish-media-grid publish-media-grid--unified">
                          <el-upload :show-file-list="false" accept="image/*" :http-request="(option) => handleUnifiedPublishAssetUpload(option, batchDefaults.post_register_publish)">
                            <div class="asset-upload-tile asset-upload-tile--wide">
                              <strong>上传图片</strong>
                              <span>封面和正文图都在这里管理。</span>
                            </div>
                          </el-upload>
                          <div
                            v-for="item in getPublishMediaEntries(batchDefaults.post_register_publish)"
                            :key="`default-media-${item.key}`"
                            class="media-thumb media-thumb--unified"
                          >
                            <img :src="item.url" :alt="item.role === 'cover' ? '封面预览' : '正文图片预览'" />
                            <div class="media-thumb-meta media-thumb-meta--stacked">
                              <div class="media-thumb-badges">
                                <span class="media-thumb-role" :class="{ 'media-thumb-role--cover': item.role === 'cover' }">{{ item.role === 'cover' ? '封面' : `附图 ${item.index + 1}` }}</span>
                              </div>
                              <div class="toolbar-actions">
                                <el-button
                                  v-if="item.role !== 'cover'"
                                  link
                                  type="primary"
                                  @click="setPublishImageAsCover(batchDefaults.post_register_publish, item.index)"
                                >
                                  设为封面
                                </el-button>
                                <el-button
                                  link
                                  type="danger"
                                  @click="removePublishMediaEntry(batchDefaults.post_register_publish, item)"
                                >
                                  移除
                                </el-button>
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                    <div class="inline-field-group">
                      <div class="field-stack">
                        <div class="mini-field-label">标题</div>
                        <el-input v-model="batchDefaults.post_register_publish.title" placeholder="输入默认标题" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">话题</div>
                        <el-input v-model="batchDefaults.post_register_publish.topics_text" type="textarea" :rows="3" placeholder="建发朗云 #马年建骐骥 #建发房产" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                      </div>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">正文</div>
                      <el-input v-model="batchDefaults.post_register_publish.body" type="textarea" :rows="6" placeholder="输入默认正文" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                    </div>
                    <div class="inline-field-group">
                      <div class="field-stack">
                        <div class="mini-field-label">相册目录</div>
                        <el-input v-model="batchDefaults.post_register_publish.remote_album_dir" placeholder="如 /sdcard/DCIM/Camera" clearable />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">相册名</div>
                        <el-input v-model="batchDefaults.post_register_publish.album_name" placeholder="如 Camera" clearable />
                      </div>
                    </div>
                    <div class="inline-field-group">
                      <div class="field-stack">
                        <div class="mini-field-label">封面路径</div>
                        <el-input v-model="batchDefaults.post_register_publish.cover_image" placeholder="如需手填路径，可在这里补充" clearable @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">正文图片路径</div>
                        <el-input v-model="batchDefaults.post_register_publish.images_text" type="textarea" :rows="3" placeholder="一行一张路径，可选" @input="autoEnablePublish(batchDefaults.post_register_publish)" />
                      </div>
                    </div>
                    <div class="toggle-pair">
                      <label><el-switch v-model="batchDefaults.post_register_publish.fail_pipeline_on_error" /> 发文失败即失败</label>
                    </div>
                  </div>

                  <div class="publish-phone-preview interactive-publish-preview">
                    <div class="publish-phone-header">
                      <strong>默认笔记预览</strong>
                      <el-tag size="small" effect="plain">{{ getPublishAssetCount(batchDefaults.post_register_publish) }}/9 图</el-tag>
                    </div>
                    <div class="phone-frame compose-phone-frame">
                      <div class="phone-status-bar">9:41</div>
                      <div class="phone-cover">
                        <img v-if="getPublishPreviewImage(batchDefaults.post_register_publish)" :src="getPublishPreviewImage(batchDefaults.post_register_publish)" alt="默认封面预览" />
                        <div v-else class="phone-cover-placeholder">上传图片后，这里显示默认封面</div>
                      </div>
                      <div class="phone-note-body">
                        <strong>{{ batchDefaults.post_register_publish.title || '未填写默认标题' }}</strong>
                        <p>{{ batchDefaults.post_register_publish.body || '正文留空时，账号仍可在主工作区单独覆盖。' }}</p>
                        <div class="topic-chip-row">
                          <span v-for="topic in normalizeTopicTextList(batchDefaults.post_register_publish.topics_text)" :key="`default-topic-${topic}`" class="topic-chip">#{{ topic }}</span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane label="默认养号" name="nurture">
            <div class="settings-tab-pane">
              <div class="section-block-head">
                <div>
                  <div class="aside-section-title">默认养号模板</div>
                  <div class="stage-subtitle">把时长、搜索任务和失败策略放在一个地方，账号主区只在必要时覆盖。</div>
                </div>
                <div class="toolbar-actions">
                  <el-button size="small" plain @click="applyDefaultNurtureToAccounts">套用到全部账号</el-button>
                </div>
              </div>
              <div class="plan-card settings-template-card">
                <div class="plan-card-head">
                  <strong>默认首轮养号</strong>
                  <div class="toolbar-actions">
                    <el-switch v-model="batchDefaults.post_register_nurture.enabled" />
                    <el-button size="small" plain @click="applyRecommendedFirstNurturePlan(batchDefaults.post_register_nurture)">套推荐首轮</el-button>
                  </div>
                </div>
                <div class="inline-field-group nurture-simple-grid">
                  <div class="field-stack">
                    <div class="mini-field-label">整体时长（分钟）</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.duration_minutes" :min="5" :max="180" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">执行方式</div>
                    <el-select v-model="batchDefaults.post_register_nurture.execution_strategy" @change="autoEnableNurture(batchDefaults.post_register_nurture)">
                      <el-option label="单段养号" value="single" />
                      <el-option label="首轮混合方案（推荐）" value="mixed_first_session" />
                    </el-select>
                  </div>
                </div>
                <div class="inline-field-group nurture-simple-grid">
                  <div class="field-stack">
                    <div class="mini-field-label">{{ isMixedFirstNurturePlan(batchDefaults.post_register_nurture) ? '每组指定命中数' : '每个用户互动笔记数' }}</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.target_notes_per_user" :min="1" :max="10" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                  </div>
                  <div class="field-stack" v-if="isMixedFirstNurturePlan(batchDefaults.post_register_nurture)">
                    <div class="mini-field-label">指定笔记条数</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.targeted_task_limit" :min="0" :max="10" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                  </div>
                </div>
                <div v-if="isMixedFirstNurturePlan(batchDefaults.post_register_nurture)" class="stage-subtitle">
                  这套默认方案会把总时长拆成：主页随机、搜索随机、指定笔记。没有指定任务时，注册成功后会先直接开始主页随机养号。
                </div>
                <div class="nurture-task-list">
                  <div v-for="(task, index) in ensureNurtureSearchTasks(batchDefaults.post_register_nurture)" :key="`default-nurture-${index}`" class="nurture-task-card">
                    <div class="nurture-task-head">
                      <strong>搜索任务 {{ index + 1 }}</strong>
                      <div class="toolbar-actions">
                        <el-button size="small" text type="danger" @click="removeNurtureSearchTask(batchDefaults.post_register_nurture, index)" :disabled="batchDefaults.post_register_nurture.search_tasks.length === 1">删除</el-button>
                      </div>
                    </div>
                    <div class="field-stack">
                      <div class="mini-field-label">搜索词</div>
                      <el-input v-model="task.keyword" placeholder="如 建发朗云" @input="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    </div>
                    <div class="inline-field-group">
                      <div class="field-stack">
                        <div class="mini-field-label">目标用户</div>
                        <el-input v-model="task.target_users_text" type="textarea" :rows="3" placeholder="一行一个目标用户" @input="autoEnableNurture(batchDefaults.post_register_nurture)" />
                      </div>
                      <div class="field-stack">
                        <div class="mini-field-label">笔记标题关键词</div>
                        <el-input v-model="task.note_title_keywords_text" type="textarea" :rows="3" placeholder="一行一个关键词，可选" @input="autoEnableNurture(batchDefaults.post_register_nurture)" />
                      </div>
                    </div>
                  </div>
                </div>
                <div class="toolbar-actions">
                  <el-button plain @click="addNurtureSearchTask(batchDefaults.post_register_nurture); autoEnableNurture(batchDefaults.post_register_nurture)">新增搜索任务</el-button>
                </div>
                <div class="field-stack">
                  <div class="mini-field-label">随机搜索词池</div>
                  <el-input
                    v-model="batchDefaults.post_register_nurture.random_search_keywords_text"
                    type="textarea"
                    :rows="3"
                    placeholder="一行一个随机搜索词；随机搜索阶段只会从这里挑词，不复用上面的指定目标词。"
                    @input="autoEnableNurture(batchDefaults.post_register_nurture)"
                  />
                </div>
                <div v-if="isMixedFirstNurturePlan(batchDefaults.post_register_nurture)" class="inline-field-group nurture-simple-grid">
                  <div class="field-stack">
                    <div class="mini-field-label">指定段占比（%）</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.mixed_targeted_ratio_percent" :min="0" :max="100" :step="5" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                    <small>留空时按系统自动分配</small>
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">随机中主页占比（%）</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.mixed_home_feed_ratio_percent" :min="0" :max="100" :step="5" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">随机换词概率（%）</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.random_search_switch_probability_percent" :min="0" :max="100" :step="5" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                  </div>
                </div>
                <div class="toggle-pair">
                  <label><el-switch v-model="batchDefaults.post_register_nurture.browse_only" /> {{ isMixedFirstNurturePlan(batchDefaults.post_register_nurture) ? '指定段只浏览' : '随机养号（只浏览）' }}</label>
                  <label><el-switch v-model="batchDefaults.post_register_nurture.like" :disabled="batchDefaults.post_register_nurture.browse_only" /> 点赞</label>
                  <label><el-switch v-model="batchDefaults.post_register_nurture.collect" :disabled="batchDefaults.post_register_nurture.browse_only" /> 收藏</label>
                  <label><el-switch v-model="batchDefaults.post_register_nurture.follow_author" :disabled="batchDefaults.post_register_nurture.browse_only" /> 关注作者</label>
                  <label><el-switch v-model="batchDefaults.post_register_nurture.fail_pipeline_on_error" /> 养号失败即失败</label>
                </div>
                <div class="inline-field-group">
                  <div class="field-stack" v-if="!isMixedFirstNurturePlan(batchDefaults.post_register_nurture)">
                    <div class="mini-field-label">随机入口</div>
                    <el-select v-model="batchDefaults.post_register_nurture.browse_entry_mode" :disabled="!batchDefaults.post_register_nurture.browse_only" @change="autoEnableNurture(batchDefaults.post_register_nurture)">
                      <el-option label="搜索流" value="search" />
                      <el-option label="主页信息流" value="home_feed" />
                    </el-select>
                  </div>
                  <div class="field-stack" v-else>
                    <div class="mini-field-label">随机入口</div>
                    <div>自动混合：主页信息流 + 搜索流</div>
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">评论文案池</div>
                    <el-input
                      v-model="batchDefaults.post_register_nurture.comment_pool_text"
                      type="textarea"
                      :rows="3"
                      :disabled="batchDefaults.post_register_nurture.browse_only"
                      placeholder="一行一条评论；仅对命中的目标作者笔记生效"
                      @input="autoEnableNurture(batchDefaults.post_register_nurture)"
                    />
                  </div>
                  <div class="field-stack">
                    <div class="mini-field-label">最多评论</div>
                    <el-input-number v-model="batchDefaults.post_register_nurture.max_comments" :min="0" :max="20" :disabled="batchDefaults.post_register_nurture.browse_only" @change="autoEnableNurture(batchDefaults.post_register_nurture)" />
                  </div>
                </div>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>

        <div class="step-actions step-actions-between settings-footer-bar">
          <div class="settings-footer-note">{{ savedSettingsLabel || '修改后记得保存，避免下次重新配置。' }}</div>
          <div class="toolbar-actions">
            <el-button @click="closeSettingsPanel">返回批量注册</el-button>
            <el-button type="success" plain @click="saveWorkspaceSettings">保存当前设置</el-button>
            <el-button type="primary" @click="closeSettingsPanel">完成设置</el-button>
          </div>
        </div>
      </div>
    </el-drawer>

    <el-drawer v-model="stepDrawerVisible" size="42%" :title="drawerTitle">
      <div v-if="selectedDeviceDetail" class="drawer-meta">
        <el-tag :type="getTaskStatusType(selectedDeviceDetail.status)">{{ getTaskStatusText(selectedDeviceDetail.status) }}</el-tag>
        <span>当前进度：{{ selectedDeviceDetail.progress }}%</span>
        <span>步骤数：{{ selectedDeviceSteps.length }}</span>
        <span>尝试次数：{{ formatAttemptText(selectedDeviceDetail) }}</span>
        <el-tag
          v-if="resolveFailureCategory(selectedDeviceDetail)"
          size="small"
          :type="getFailureCategoryType(resolveFailureCategory(selectedDeviceDetail))"
        >
          {{ getFailureCategoryText(resolveFailureCategory(selectedDeviceDetail)) }}
        </el-tag>
      </div>

      <div v-if="selectedFailureSummary" class="drawer-error-card">
        <div class="drawer-error-head">
          <strong>失败原因</strong>
          <el-tag type="danger" size="small">{{ formatStageLabel(selectedFailureSummary.stage) }}</el-tag>
        </div>
        <div class="drawer-error-message">{{ selectedFailureSummary.error || selectedFailureSummary.message || '未知错误' }}</div>
        <div class="drawer-error-message drawer-error-action">{{ selectedFailureSummary.action_hint }}</div>
        <div class="toolbar-actions">
          <el-button
            v-if="selectedDeviceDetail?.status === 'failed'"
            size="small"
            type="warning"
            plain
            @click="retrySingleDevice(selectedDeviceDetail)"
            :loading="isRetryingDevice(selectedDeviceDetail)"
          >
            补跑这个账号
          </el-button>
        </div>
        <div class="drawer-error-time" v-if="selectedFailureSummary.updated_at">
          最后失败时间：{{ formatDateTime(selectedFailureSummary.updated_at) }}
        </div>
      </div>

      <el-empty v-if="!selectedDeviceSteps.length" description="暂无步骤明细" />

      <el-timeline v-else>
        <el-timeline-item
          v-for="step in selectedDeviceSteps"
          :key="step.id"
          :timestamp="formatDateTime(step.updated_at || step.created_at)"
          placement="top"
          :type="getTimelineType(step.status)"
        >
          <div class="timeline-head">
            <strong>{{ step.stage || 'log' }}</strong>
            <el-tag size="small" :type="getTaskStatusType(step.status)">{{ step.status }}</el-tag>
            <el-tag size="small" effect="plain">{{ step.progress }}%</el-tag>
          </div>
          <div class="timeline-message">{{ step.message }}</div>
          <div v-if="step.error && step.error !== step.message" class="timeline-error">{{ step.error }}</div>
        </el-timeline-item>
      </el-timeline>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import {
  fetchDeviceInventory,
  formatBusinessDisplayNameOrFallback,
  formatDateTime,
  getDeviceStatusMeta
} from '../data/controlCenter'
import {
  compactTaskSummary,
  getTaskReadableDetails,
  getTaskReadableTitle,
  normalizeTextList,
  normalizeTopicTextList,
  parsePublishCombinedText,
  truncateText
} from '../composables/useBatchRegisterText'
import { downloadTextFile, escapeCsvValue, readFileAsArrayBuffer, readFileAsText } from '../composables/useFileTransfer'
import { loadXlsx } from '../composables/useLazyXlsx'

const route = useRoute()
const router = useRouter()

const normalizeBenfuCityCatalog = (items = []) => {
  if (!Array.isArray(items)) return []
  return items
    .map((item) => {
      const cityid = Number(item?.cityid)
      if (!Number.isFinite(cityid) || cityid <= 0) return null
      const cityname = String(item?.cityname || '').trim()
      const region = String(item?.provider_region || '').trim()
      const cityLabel = String(item?.provider_city_label || '').trim()
      return {
        cityid,
        cityname,
        provider_region: region,
        provider_city_label: cityLabel,
        display_label: [cityLabel || cityname, region].filter(Boolean).join(' / ') + ` · ${cityid}`,
      }
    })
    .filter(Boolean)
}

const fallbackFlowSteps = [
  { key: 'connect_device', title: '连接云机设备', progress: 5, description: '连接 ADB / uiautomator2，确认设备在线。' },
  { key: 'init_sms_client', title: '初始化接码平台', progress: 10, description: '加载 GrizzlySMS / 5sim 客户端并校验 API Key。' },
  { key: 'purchase_number', title: '购买接码手机号', progress: 18, description: '按国家优先级购买可用号码。' },
  { key: 'launch_app', title: '启动小红书并处理弹窗', progress: 30, description: '冷启动小红书，处理同意/允许等弹窗。' },
  { key: 'navigate_login', title: '进入手机号登录', progress: 42, description: '进入“其他登录方式”，切换到手机号登录。' },
  { key: 'select_country', title: '切换国家与区号', progress: 52, description: '打开国家选择页，搜索并选择目标国家区号。' },
  { key: 'input_phone', title: '输入手机号', progress: 60, description: '清空输入框并填写接码手机号。' },
  { key: 'send_sms_request', title: '发送验证码请求', progress: 72, description: '点击“获取验证码/验证并登录”，并处理安全验证。' },
  { key: 'wait_sms_code', title: '等待短信验证码', progress: 82, description: '轮询接码平台，必要时触发重新发送。' },
  { key: 'submit_sms_code', title: '输入验证码并提交', progress: 90, description: '填写短信验证码并完成登录提交。' },
  { key: 'collect_account_record', title: '采集账号资料', progress: 96, description: '采集昵称、小红书号、手机号并写入报表。' },
  { key: 'post_register_profile', title: '设置昵称与头像', progress: 98, description: '注册成功后自动进入资料页，设置名称与头像。' },
  { key: 'post_register_nurture', title: '执行首轮养号', progress: 99, description: '注册成功后直接进入首轮混合养号，主页随机、搜索随机和指定搜索会在一次会话里交错执行。' },
  { key: 'post_register_publish', title: '兼容执行发笔记联动', progress: 100, description: '旧链路如已配置，仍可自动发布笔记并校验链接。' },
  { key: 'completed', title: '完整流程完成', progress: 100, description: '导入、注册、改资料完成后，账号会自动沉淀到账号池。' }
]

const liveFlowStatusTextMap = {
  pending: '未开始',
  running: '进行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已停止',
}

const liveFlowTagTypeMap = {
  pending: 'info',
  running: 'warning',
  completed: 'success',
  failed: 'danger',
  cancelled: 'info',
}

const DEFAULT_SMS_CATALOGS = {
  grizzly_sms: {
    provider: 'grizzly_sms',
    source: 'static',
    items: [
      { country: 'portugal', country_label: '葡萄牙', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'australia', country_label: '澳大利亚', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'england', country_label: '英国', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'france', country_label: '法国', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'morocco', country_label: '摩洛哥', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] }
    ]
  },
  fivesim: {
    provider: 'fivesim',
    source: 'fallback',
    items: [
      {
        country: 'unitedstates',
        country_label: '美国',
        best_operator: 'virtual51',
        best_operator_label: 'Virtual51',
        price: 0.041,
        count: null,
        operators: [
          { operator: 'virtual51', operator_label: 'Virtual51', price: 0.041, count: null, rate: null, is_recommended: true }
        ]
      },
      { country: 'england', country_label: '英国', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'australia', country_label: '澳大利亚', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'portugal', country_label: '葡萄牙', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'france', country_label: '法国', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] },
      { country: 'morocco', country_label: '摩洛哥', best_operator: 'any', best_operator_label: '自动匹配', price: null, count: null, operators: [] }
    ]
  }
}

const cloneSmsCatalog = (provider) => JSON.parse(JSON.stringify(DEFAULT_SMS_CATALOGS[provider] || DEFAULT_SMS_CATALOGS.grizzly_sms))

const ACCOUNT_IMPORT_BOOL_TRUE = new Set(['1', 'true', 'yes', 'y', 'on', 'enable', 'enabled', '是', '开', '开启', '启用'])
const ACCOUNT_IMPORT_BOOL_FALSE = new Set(['0', 'false', 'no', 'n', 'off', 'disable', 'disabled', '否', '关', '关闭', '停用'])
const ACCOUNT_IMPORT_TEMPLATE_ROWS = [
  {
    nickname: '园居改善_A01',
    avatar_path: '/data/uploads/avatar/a01.jpg',
    gender: 'female',
    age_range: '25-28',
    keyword_text: '家居,园林,苏州,豪宅',
    publish_enabled: 'TRUE',
    publish_title: '苏州改善盘实拍记录',
    publish_body: '今天继续看园林和公区细节，整体比预期更完整。',
    publish_topics: '苏州买房,园林,改善盘',
    publish_cover_image: '/data/uploads/post/a01_cover.jpg',
    publish_images: '/data/uploads/post/a01_2.jpg,/data/uploads/post/a01_3.jpg',
    nurture_enabled: 'TRUE',
    nurture_duration_minutes: 20,
    search_task_1_keyword: '中铁咏月台',
    search_task_1_target_users: '用户A,用户B',
    search_task_1_note_title_keywords: '户型,园林',
    search_task_2_keyword: '建发璟园',
    search_task_2_target_users: '用户C,用户D',
    search_task_2_note_title_keywords: '实景,样板间'
  },
  {
    nickname: '园居改善_A02',
    avatar_path: '/data/uploads/avatar/a02.jpg',
    gender: 'female',
    age_range: '29-32',
    keyword_text: '交付,社区,改善盘',
    publish_enabled: 'TRUE',
    publish_title: '交付后的微更新很加分',
    publish_body: '地贴、花境和景墙细节调整，让社区更有生活感。',
    publish_topics: '交付,社区,改善盘',
    publish_cover_image: '/data/uploads/post/a02_cover.jpg',
    publish_images: '/data/uploads/post/a02_2.jpg',
    nurture_enabled: 'TRUE',
    nurture_duration_minutes: 15,
    search_task_1_keyword: '中铁咏月台',
    search_task_1_target_users: '用户E',
    search_task_1_note_title_keywords: '实景',
    search_task_2_keyword: '建发璟园',
    search_task_2_target_users: '用户F,用户G',
    search_task_2_note_title_keywords: '公区,园林'
  }
]

const ACCOUNT_IMPORT_JSON_TEMPLATE = {
  accounts: [
    {
      profile: {
        enabled: true,
        nickname: '园居改善_A01',
        avatar_path: '/data/uploads/avatar/a01.jpg',
        gender: 'female',
        age_range: '25-28',
        keyword_text: '家居,园林,苏州,豪宅'
      },
      nurture: {
        enabled: true,
        duration_minutes: 20,
        search_tasks: [
          {
            keyword: '中铁咏月台',
            target_users: ['用户A', '用户B'],
            note_title_keywords: ['户型', '园林']
          },
          {
            keyword: '建发璟园',
            target_users: ['用户C', '用户D'],
            note_title_keywords: ['实景', '样板间']
          }
        ]
      },
      publish: {
        enabled: true,
        title: '苏州改善盘实拍记录',
        body: '今天继续看园林和公区细节，整体比预期更完整。',
        topics: ['苏州买房', '园林', '改善盘'],
        cover_image: '/data/uploads/post/a01_cover.jpg',
        images: [
          '/data/uploads/post/a01_2.jpg',
          '/data/uploads/post/a01_3.jpg'
        ]
      }
    }
  ]
}

const formatSmsPrice = (value) => {
  const price = Number(value)
  if (!Number.isFinite(price) || price <= 0) return ''
  return `$${price.toFixed(3)}`
}

const createEmptyProfilePlan = () => ({
  enabled: true,
  auto_nickname: true,
  auto_avatar: true,
  nickname: '',
  avatar_path: '',
  avatar_preview_url: '',
  generated_avatar_meta: null,
  gender: 'female',
  age_range: '25-28',
  keyword_text: '家居,园林,苏州,豪宅',
  remote_album_dir: '',
  skip_avatar: false,
  skip_nickname: false,
  fail_pipeline_on_error: false
})

const createEmptyPublishPlan = () => ({
  enabled: false,
  combined_text: '',
  title: '',
  body: '',
  topics_text: '',
  images_text: '',
  cover_image: '',
  cover_asset: null,
  image_assets: [],
  timeout_seconds: null,
  remote_album_dir: '/sdcard/DCIM/Camera',
  album_name: 'Camera',
  fail_pipeline_on_error: false
})

const createEmptyNurtureSearchTask = () => ({
  keyword: '',
  target_users_text: '',
  note_title_keywords_text: ''
})

const createEmptyNurturePlan = () => ({
  enabled: false,
  duration_minutes: 20,
  search_tasks: [createEmptyNurtureSearchTask()],
  proxy_provider: 'benfuip',
  benfuip_proxy_type: 'socks5',
  benfuip_ipids: [],
  benfuip_live_exchange: true,
  benfuip_change_cityid: 0,
  random_search_keywords_text: '',
  execution_strategy: 'single',
  targeted_task_limit: 2,
  mixed_targeted_ratio_percent: null,
  mixed_home_feed_ratio_percent: 62,
  random_search_switch_probability_percent: 75,
  target_notes_per_user: 1,
  search_max_scrolls: 18,
  min_dwell_seconds: 5,
  max_dwell_seconds: 12,
  min_note_swipes: 1,
  max_note_swipes: 4,
  max_iterations: 5,
  iteration_gap_seconds: 8,
  max_consecutive_failures: 0,
  like: true,
  collect: true,
  follow_author: true,
  browse_only: false,
  browse_entry_mode: 'search',
  comment_pool_text: '',
  max_comments: null,
  fail_pipeline_on_error: false
})

const createRecommendedFirstNurturePlan = () => ({
  ...createEmptyNurturePlan(),
  enabled: true,
  duration_minutes: 10,
  execution_strategy: 'mixed_first_session',
  targeted_task_limit: 2,
  target_notes_per_user: 3,
  search_max_scrolls: 14,
  min_dwell_seconds: 4,
  max_dwell_seconds: 9,
  min_note_swipes: 1,
  max_note_swipes: 3,
  max_iterations: 3,
  iteration_gap_seconds: 6,
  like: true,
  collect: true,
  max_comments: 1
})

const createFreshCloudConfig = (targetIndexes = []) => ({
  target_indexes: [...targetIndexes].map(item => Number(item)).filter(item => Number.isFinite(item) && item > 0),
  fresh_cloud_mode: 'existing_backup_slot',
  slot_bindings: [],
  template_cloud_name: '',
  template_backup_file: '',
  fresh_create_image: '',
  fresh_create_dns: '',
  local_model: '',
  cloud_name_prefix: 'xhs-reg',
  fresh_cloud_prepare_concurrency: 1,
  fresh_cloud_import_concurrency: 1,
  fresh_cloud_import_attempts: 3,
  fresh_cloud_import_retry_delay_seconds: 5,
  cleanup_stale_unregistered_clouds_before_import: true,
  delete_failed_fresh_cloud: true,
  switch_model_after_prepare: true,
  reset_app_on_fresh_cloud_initial: true
})

const createBatchDefaults = () => ({
  post_register_profile: createEmptyProfilePlan(),
  post_register_nurture: createRecommendedFirstNurturePlan(),
  post_register_publish: createEmptyPublishPlan()
})

const BATCH_REGISTER_SETTINGS_STORAGE_KEY = 'moyunteng:batch-register:workspace-settings:v2'

const getBatchRegisterStorage = () => {
  if (typeof window === 'undefined') return null
  try {
    return window.localStorage
  } catch (error) {
    return null
  }
}

const normalizePersistedProfilePlan = (value) => ({
  ...createEmptyProfilePlan(),
  ...(value || {})
})

const normalizePersistedPublishPlan = (value) => ({
  ...createEmptyPublishPlan(),
  ...(value || {}),
  cover_asset: normalizeUploadedAsset(value?.cover_asset),
  image_assets: dedupeUploadedAssets(value?.image_assets || [])
})

const normalizePersistedNurturePlan = (value) => ({
  ...createEmptyNurturePlan(),
  ...(value || {}),
  search_tasks: (Array.isArray(value?.search_tasks) && value.search_tasks.length
    ? value.search_tasks
    : createEmptyNurturePlan().search_tasks
  ).map((task) => ({
    ...createEmptyNurtureSearchTask(),
    ...(task || {})
  }))
})

const readSavedWorkspaceSettings = () => {
  const storage = getBatchRegisterStorage()
  if (!storage) return null
  try {
    const raw = storage.getItem(BATCH_REGISTER_SETTINGS_STORAGE_KEY)
    if (!raw) return null
    return JSON.parse(raw)
  } catch (error) {
    return null
  }
}

const createAccountPlan = ({ device = null, targetIndex = null, waveIndex = 1, accountIndex = null, workflowMode = 'fresh_cloud' } = {}) => ({
  plan_key: workflowMode === 'fresh_cloud' ? `account-${accountIndex}` : `device-${device?.id}`,
  account_index: workflowMode === 'fresh_cloud' ? accountIndex : null,
  wave_index: workflowMode === 'fresh_cloud' ? waveIndex : null,
  target_index: workflowMode === 'fresh_cloud' ? targetIndex : null,
  device_id: workflowMode === 'existing_devices' ? device?.id ?? null : null,
  device_group_name: workflowMode === 'existing_devices' ? (device?.group_name || '') : '',
  device_name: workflowMode === 'existing_devices'
    ? (device?.device_name || '')
    : (targetIndex ? `备份坑位 ${targetIndex} · 第 ${waveIndex} 波 · 账号 ${accountIndex}` : `自动空闲坑位 · 账号 ${accountIndex}`),
  profile: createEmptyProfilePlan(),
  nurture: createEmptyNurturePlan(),
  publish: createEmptyPublishPlan()
})

const clonePlan = (value) => JSON.parse(JSON.stringify(value))

const ensurePlanSection = (plan, key, factory) => {
  if (!plan || !key || typeof factory !== 'function') return null
  if (!plan[key] || typeof plan[key] !== 'object') {
    plan[key] = factory()
  }
  return plan[key]
}

const syncBatchPlanEnabled = (defaultKey, planKey, factory, enabled) => {
  const nextEnabled = !!enabled
  if (batchDefaults.value?.[defaultKey]) {
    batchDefaults.value[defaultKey].enabled = nextEnabled
  }
  accountPlans.value.forEach((plan) => {
    const section = ensurePlanSection(plan, planKey, factory)
    if (section) section.enabled = nextEnabled
  })
}

const syncBatchProfileField = (field, value) => {
  if (batchDefaults.value?.post_register_profile) {
    batchDefaults.value.post_register_profile[field] = value
  }
  accountPlans.value.forEach((plan) => {
    const profile = ensurePlanSection(plan, 'profile', createEmptyProfilePlan)
    if (profile) profile[field] = value
  })
}

const normalizeCategoryValues = (value = []) => {
  const bucket = Array.isArray(value) ? value : String(value || '').split(/[\n,，]+/)
  return [...new Set(bucket.map(item => String(item || '').trim()).filter(Boolean))]
}

const normalizeImportKey = (value) => String(value || '')
  .trim()
  .toLowerCase()
  .replace(/[\s_\-—–/\\|:：,.，;；()（）【】\[\]{}]+/g, '')

const normalizeImportRecord = (record) => {
  const normalized = new Map()
  if (!record || typeof record !== 'object') return normalized
  Object.entries(record).forEach(([key, value]) => {
    const normalizedKey = normalizeImportKey(key)
    if (!normalizedKey || normalized.has(normalizedKey)) return
    normalized.set(normalizedKey, value)
  })
  return normalized
}

const pickImportValue = (record, aliases = []) => {
  if (!record || typeof record !== 'object') return undefined
  for (const alias of aliases) {
    if (Object.prototype.hasOwnProperty.call(record, alias)) {
      return record[alias]
    }
  }
  const normalizedRecord = normalizeImportRecord(record)
  for (const alias of aliases) {
    const normalizedAlias = normalizeImportKey(alias)
    if (normalizedRecord.has(normalizedAlias)) {
      return normalizedRecord.get(normalizedAlias)
    }
  }
  return undefined
}

const parseImportBoolean = (value) => {
  if (typeof value === 'boolean') return value
  if (typeof value === 'number') return value !== 0
  const text = String(value ?? '').trim().toLowerCase()
  if (!text) return null
  if (ACCOUNT_IMPORT_BOOL_TRUE.has(text)) return true
  if (ACCOUNT_IMPORT_BOOL_FALSE.has(text)) return false
  return null
}

const parseImportNumber = (value) => {
  if (value === null || value === undefined || value === '') return null
  const numberValue = Number(String(value).trim())
  return Number.isFinite(numberValue) ? numberValue : null
}

const parseImportJson = (value) => {
  if (!value) return null
  if (typeof value === 'object') return value
  const text = String(value).trim()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch (error) {
    return null
  }
}

const parseImportTextList = (value) => {
  if (Array.isArray(value)) return value.map(item => String(item || '').trim()).filter(Boolean)
  const parsed = parseImportJson(value)
  if (Array.isArray(parsed)) return parsed.map(item => String(item || '').trim()).filter(Boolean)
  return normalizeTextList(value)
}

const normalizeImportedSearchTask = (task) => {
  if (!task || typeof task !== 'object') return null
  const keyword = String(task.keyword || task.search_keyword || task.searchKeyword || '').trim()
  const targetUsers = parseImportTextList(task.target_users ?? task.targetUsers ?? task.users ?? task.target_users_text)
  const noteTitleKeywords = parseImportTextList(task.note_title_keywords ?? task.noteTitleKeywords ?? task.title_keywords ?? task.note_title_keywords_text)
  if (!keyword && !targetUsers.length && !noteTitleKeywords.length) return null
  return {
    ...createEmptyNurtureSearchTask(),
    keyword,
    target_users_text: targetUsers.join('\n'),
    note_title_keywords_text: noteTitleKeywords.join('\n')
  }
}

const extractIndexedSearchTasks = (record) => {
  const taskMap = new Map()
  const entries = [...normalizeImportRecord(record).entries()]
  const definitions = [
    { patterns: [/^(?:nurture)?searchtask(\d+)(?:keyword|searchkeyword)$/, /^搜索任务(\d+)(?:搜索词|关键词)$/], field: 'keyword' },
    { patterns: [/^(?:nurture)?searchtask(\d+)(?:targetusers|targetuser|users)$/, /^搜索任务(\d+)(?:目标用户|用户)$/], field: 'target_users_text' },
    { patterns: [/^(?:nurture)?searchtask(\d+)(?:notetitlekeywords|titlekeywords)$/, /^搜索任务(\d+)(?:标题关键词|笔记标题关键词)$/], field: 'note_title_keywords_text' }
  ]
  entries.forEach(([normalizedKey, rawValue]) => {
    definitions.forEach(({ patterns, field }) => {
      patterns.forEach((pattern) => {
        const match = normalizedKey.match(pattern)
        if (!match) return
        const index = Number(match[1] || 0)
        if (!index) return
        const current = taskMap.get(index) || createEmptyNurtureSearchTask()
        if (field === 'keyword') {
          current.keyword = String(rawValue || '').trim()
        } else {
          current[field] = parseImportTextList(rawValue).join('\n')
        }
        taskMap.set(index, current)
      })
    })
  })
  return [...taskMap.entries()]
    .sort((left, right) => left[0] - right[0])
    .map(([, task]) => normalizeImportedSearchTask(task))
    .filter(Boolean)
}

const ensureNurtureSearchTasks = (plan) => {
  if (!plan) return [createEmptyNurtureSearchTask()]
  if (!Array.isArray(plan.search_tasks) || !plan.search_tasks.length) {
    plan.search_tasks = [createEmptyNurtureSearchTask()]
  }
  return plan.search_tasks
}

const addNurtureSearchTask = (plan) => {
  ensureNurtureSearchTasks(plan)
  plan.search_tasks.push(createEmptyNurtureSearchTask())
}

const removeNurtureSearchTask = (plan, index) => {
  ensureNurtureSearchTasks(plan)
  plan.search_tasks = plan.search_tasks.filter((_, currentIndex) => currentIndex !== index)
  if (!plan.search_tasks.length) {
    plan.search_tasks = [createEmptyNurtureSearchTask()]
  }
}

const normalizeUploadedAsset = (value) => {
  if (!value || typeof value !== 'object') return null
  const absolutePath = String(value.absolute_path || '').trim()
  const publicUrl = String(value.public_url || '').trim()
  if (!absolutePath && !publicUrl) return null
  return {
    absolute_path: absolutePath,
    public_url: publicUrl,
    filename: String(value.filename || value.original_name || '').trim(),
    original_name: String(value.original_name || '').trim(),
    kind: String(value.kind || '').trim(),
    size_bytes: Number(value.size_bytes || 0),
  }
}

const dedupeUploadedAssets = (items = []) => {
  const seen = new Set()
  return items
    .map(normalizeUploadedAsset)
    .filter(Boolean)
    .filter((item) => {
      const key = item.absolute_path || item.public_url
      if (!key || seen.has(key)) return false
      seen.add(key)
      return true
    })
}

const getPublicImageUrl = (value) => {
  const text = String(value || '').trim()
  if (!text) return ''
  if (/^https?:\/\//i.test(text)) return text
  if (text.startsWith('/message-assets/')) return text
  return ''
}

const getProfileAvatarPreview = (profile) => String(
  profile?.avatar_preview_url ||
  getPublicImageUrl(profile?.avatar_path) ||
  ''
).trim()
const getGeneratedAvatarKey = (profile) => String(profile?.generated_avatar_meta?.avatar_key || '').trim()
const getPublishPreviewImage = (publish) => {
  return String(
    publish?.cover_asset?.public_url ||
    publish?.image_assets?.[0]?.public_url ||
    ''
  ).trim()
}

const getPublishAssetCount = (publish) => {
  const coverCount = publish?.cover_asset ? 1 : 0
  const imageCount = Array.isArray(publish?.image_assets) ? publish.image_assets.length : 0
  return Math.min(coverCount + imageCount, 9)
}

const getPublishMediaEntries = (publish) => {
  const entries = []
  const coverUrl = String(
    publish?.cover_asset?.public_url ||
    getPublicImageUrl(publish?.cover_image) ||
    ''
  ).trim()
  if (coverUrl) {
    entries.push({
      key: `cover-${publish?.cover_asset?.absolute_path || publish?.cover_asset?.public_url || publish?.cover_image || 'manual'}`,
      role: 'cover',
      index: -1,
      url: coverUrl
    })
  }
  ;(Array.isArray(publish?.image_assets) ? publish.image_assets : []).forEach((asset, index) => {
    const url = String(asset?.public_url || '').trim()
    if (!url) return
    entries.push({
      key: `image-${asset.absolute_path || asset.public_url || index}`,
      role: 'image',
      index,
      url
    })
  })
  return entries
}

const collectExistingAvatarKeys = (plans = [], { excludePlanKey = '' } = {}) => {
  const keys = []
  const seen = new Set()
  for (const plan of Array.isArray(plans) ? plans : []) {
    if (excludePlanKey && String(plan?.plan_key || '') === String(excludePlanKey)) continue
    const key = getGeneratedAvatarKey(plan?.profile)
    if (!key || seen.has(key)) continue
    seen.add(key)
    keys.push(key)
  }
  return keys
}

const collectExistingNicknames = (plans = [], { excludePlanKey = '' } = {}) => {
  const nicknames = []
  const seen = new Set()
  for (const plan of Array.isArray(plans) ? plans : []) {
    if (excludePlanKey && String(plan?.plan_key || '') === String(excludePlanKey)) continue
    const nickname = String(plan?.profile?.nickname || '').trim()
    if (!nickname || seen.has(nickname)) continue
    seen.add(nickname)
    nicknames.push(nickname)
  }
  return nicknames
}

const applyPersonaToProfile = (profile, persona) => {
  if (!persona) return profile
  return {
    ...profile,
    enabled: true,
    auto_nickname: false,
    auto_avatar: false,
    nickname: String(persona.nickname || '').trim(),
    avatar_path: String(persona.avatar_path || '').trim(),
    avatar_preview_url: String(persona.avatar_url || '').trim(),
    generated_avatar_meta: persona.avatar_meta || null,
    gender: String(persona.gender || profile?.gender || 'female').trim(),
    age_range: String(persona.age_range || profile?.age_range || '25-28').trim(),
    keyword_text: String(persona.keyword_text || profile?.keyword_text || '').trim(),
  }
}

const applyUploadedAvatarToProfile = (profile, asset) => {
  if (!profile || !asset) return
  profile.enabled = true
  profile.auto_avatar = false
  profile.avatar_path = String(asset.absolute_path || '').trim()
  profile.avatar_preview_url = String(asset.public_url || '').trim()
  profile.generated_avatar_meta = null
}

const handleProfileAvatarUpload = async (option, profile) => {
  try {
    const asset = await uploadRegisterAsset(option.file, 'profile-avatar')
    if (!asset) throw new Error('头像上传结果为空')
    applyUploadedAvatarToProfile(profile, asset)
    option.onSuccess?.(asset)
  } catch (error) {
    option.onError?.(error)
  }
}

const clearProfileAvatar = (profile) => {
  if (!profile) return
  profile.avatar_path = ''
  profile.avatar_preview_url = ''
  profile.generated_avatar_meta = null
}

const handleProfileAvatarPathInput = (profile) => {
  if (!profile) return
  const path = String(profile.avatar_path || '').trim()
  if (!path) {
    profile.avatar_preview_url = ''
    return
  }
  const publicUrl = getPublicImageUrl(path)
  if (publicUrl) {
    profile.avatar_preview_url = publicUrl
    return
  }
  if (profile.avatar_preview_url && profile.avatar_preview_url !== path) {
    profile.avatar_preview_url = ''
  }
}

const serializeProfilePlan = (plan) => {
  if (!plan) return null
  const payload = {}
  if (plan.enabled) payload.enabled = true
  ;['gender', 'age_range', 'keyword_text', 'remote_album_dir'].forEach((key) => {
    if (String(plan[key] || '').trim()) payload[key] = String(plan[key]).trim()
  })
  if (!plan.auto_nickname && String(plan.nickname || '').trim()) payload.nickname = String(plan.nickname).trim()
  if (!plan.auto_avatar && String(plan.avatar_path || '').trim()) payload.avatar_path = String(plan.avatar_path).trim()
  if (String(plan.generated_avatar_meta?.avatar_key || '').trim()) payload.avatar_key = String(plan.generated_avatar_meta.avatar_key).trim()
  if (plan.skip_avatar) payload.skip_avatar = true
  if (plan.skip_nickname) payload.skip_nickname = true
  if (plan.fail_pipeline_on_error) payload.fail_pipeline_on_error = true

  const meaningful = Boolean(
    payload.enabled ||
    payload.nickname ||
    payload.avatar_path ||
    payload.gender ||
    payload.age_range ||
    payload.keyword_text ||
    plan.auto_nickname ||
    plan.auto_avatar ||
    payload.skip_avatar ||
    payload.skip_nickname ||
    payload.fail_pipeline_on_error
  )
  return meaningful ? payload : null
}

const serializePublishPlan = (plan) => {
  if (!plan) return null
  const payload = {}
  if (plan.enabled) payload.enabled = true
  ;['title', 'body'].forEach((key) => {
    if (String(plan[key] || '').trim()) payload[key] = String(plan[key]).trim()
  })
  payload.remote_album_dir = String(plan.remote_album_dir || '/sdcard/DCIM/Camera').trim()
  payload.album_name = String(plan.album_name || 'Camera').trim()
  const coverAssetPath = String(plan.cover_asset?.absolute_path || '').trim()
  const manualCoverPath = String(plan.cover_image || '').trim()
  if (manualCoverPath) {
    payload.cover_image = manualCoverPath
  } else if (coverAssetPath) {
    payload.cover_image = coverAssetPath
  }
  const topics = normalizeTopicTextList(plan.topics_text)
  const images = [
    ...normalizeTextList(plan.images_text),
    ...(Array.isArray(plan.image_assets) ? plan.image_assets.map(item => String(item?.absolute_path || '').trim()).filter(Boolean) : [])
  ]
  const uniqueImages = [...new Set(images)]
  if (topics.length) payload.topics = topics
  if (uniqueImages.length) payload.images = uniqueImages
  if (typeof plan.timeout_seconds === 'number' && Number.isFinite(plan.timeout_seconds)) {
    payload.timeout_seconds = plan.timeout_seconds
  }
  if (plan.fail_pipeline_on_error) payload.fail_pipeline_on_error = true

  const meaningful = Boolean(
    payload.enabled ||
    payload.title ||
    payload.body ||
    payload.cover_image ||
    (payload.topics && payload.topics.length) ||
    (payload.images && payload.images.length) ||
    payload.fail_pipeline_on_error
  )
  return meaningful ? payload : null
}

const autoEnablePublish = (publish) => {
  if (!publish || publish.enabled) return
  publish.enabled = true
}

const autoEnableNurture = (nurture) => {
  if (!nurture || nurture.enabled) return
  nurture.enabled = true
}

const isMixedFirstNurturePlan = (plan) => String(plan?.execution_strategy || 'single') === 'mixed_first_session'

const applyRecommendedFirstNurturePlan = (nurture, { preserveSearchTasks = true } = {}) => {
  if (!nurture) return
  const preservedTasks = preserveSearchTasks
    ? ensureNurtureSearchTasks(nurture).map((task) => ({
      ...createEmptyNurtureSearchTask(),
      ...(task || {})
    }))
    : [createEmptyNurtureSearchTask()]
  const preservedRandomKeywordsText = String(nurture.random_search_keywords_text || '').trim()
  const recommended = createRecommendedFirstNurturePlan()
  Object.assign(nurture, {
    ...recommended,
    search_tasks: preservedTasks.length ? preservedTasks : recommended.search_tasks,
    random_search_keywords_text: preservedRandomKeywordsText || recommended.random_search_keywords_text,
  })
}

const applyPublishCombinedInput = (publish) => {
  if (!publish) return
  const parsed = parsePublishCombinedText(publish.combined_text)
  if (!parsed) return
  if (parsed.title) publish.title = parsed.title
  if (parsed.body) publish.body = parsed.body
  if (parsed.topics?.length) publish.topics_text = parsed.topics.join('\n')
  autoEnablePublish(publish)
}

const getPlanEditorTab = (planKey) => {
  return planEditorTabMap.value?.[String(planKey || '')] || 'profile'
}

const setPlanEditorTab = (planKey, tabName = 'profile') => {
  const key = String(planKey || '').trim()
  if (!key) return
  planEditorTabMap.value = {
    ...planEditorTabMap.value,
    [key]: String(tabName || 'profile')
  }
}

const openSettingsPanel = (tab = 'register') => {
  settingsPanelTab.value = String(tab || 'register')
  router.push({
    name: 'BatchRegisterSettings',
    query: settingsPanelTab.value ? { tab: settingsPanelTab.value } : undefined,
  })
}

const closeSettingsPanel = () => {
  settingsPanelVisible.value = false
  if (isSettingsPage.value) {
    router.push({ name: 'BatchRegister' })
    return
  }
}

const focusTemplateSection = async (tab = 'publish') => {
  openSettingsPanel(tab)
  await nextTick()
}

const serializeNurturePlan = (plan) => {
  if (!plan) return null
  const payload = {}
  if (plan.enabled) payload.enabled = true
  const executionStrategy = isMixedFirstNurturePlan(plan) ? 'mixed_first_session' : 'single'
  payload.execution_strategy = executionStrategy
  if (typeof plan.targeted_task_limit === 'number' && Number.isFinite(plan.targeted_task_limit)) {
    payload.targeted_task_limit = Math.max(0, Math.min(10, Number(plan.targeted_task_limit)))
  }
  const homeFeedBrowseMode = !!plan.browse_only && String(plan.browse_entry_mode || 'search') === 'home_feed'
  const randomSearchKeywords = homeFeedBrowseMode ? [] : normalizeTextList(plan.random_search_keywords_text)
  const searchTasks = []
  if (!homeFeedBrowseMode) {
    for (const task of Array.isArray(plan.search_tasks) ? plan.search_tasks : []) {
      const keyword = String(task?.keyword || '').trim()
      const targetUsers = normalizeTextList(task?.target_users_text)
      const noteTitleKeywords = normalizeTextList(task?.note_title_keywords_text)
      if (!keyword) continue
      const item = {
        keyword,
      }
      if (targetUsers.length) item.target_users = targetUsers
      if (noteTitleKeywords.length) item.note_title_keywords = noteTitleKeywords
      searchTasks.push(item)
    }
    if (!searchTasks.length) {
      const keyword = String(plan.keyword || '').trim()
      const targetUsers = normalizeTextList(plan.target_users_text)
      const noteTitleKeywords = normalizeTextList(plan.note_title_keywords_text)
      if (keyword) {
        const item = {
          keyword,
        }
        if (targetUsers.length) item.target_users = targetUsers
        if (noteTitleKeywords.length) item.note_title_keywords = noteTitleKeywords
        searchTasks.push(item)
      }
    }
  }
  if (searchTasks.length) payload.search_tasks = searchTasks
  if (randomSearchKeywords.length) payload.random_search_keywords = randomSearchKeywords
  ;[
    'duration_minutes',
    'target_notes_per_user',
    'search_max_scrolls',
    'min_dwell_seconds',
    'max_dwell_seconds',
    'min_note_swipes',
    'max_note_swipes',
    'max_iterations',
    'iteration_gap_seconds',
    'max_consecutive_failures',
  ].forEach((key) => {
    const value = plan[key]
    if (typeof value === 'number' && Number.isFinite(value)) payload[key] = value
  })
  ;[
    'mixed_targeted_ratio_percent',
    'mixed_home_feed_ratio_percent',
    'random_search_switch_probability_percent',
  ].forEach((key) => {
    const value = plan[key]
    if (typeof value === 'number' && Number.isFinite(value)) payload[key] = value
  })
  if (plan.browse_only) {
    payload.browse_only = true
    payload.browse_entry_mode = homeFeedBrowseMode ? 'home_feed' : 'search'
    payload.like = false
    payload.collect = false
    payload.follow_author = false
  } else {
    if (plan.like === false) payload.like = false
    if (plan.collect === false) payload.collect = false
    payload.follow_author = plan.follow_author !== false
    const commentPool = normalizeTextList(plan.comment_pool_text)
    if (commentPool.length) payload.comment_pool = commentPool
    if (typeof plan.max_comments === 'number' && Number.isFinite(plan.max_comments)) payload.max_comments = plan.max_comments
  }
  payload.proxy_provider = String(plan.proxy_provider || 'benfuip')
  payload.benfuip_proxy_type = String(plan.benfuip_proxy_type || 'socks5')
  if (Array.isArray(plan.benfuip_ipids) && plan.benfuip_ipids.length) {
    payload.benfuip_ipids = normalizeTextList(plan.benfuip_ipids)
  }
  if (plan.benfuip_live_exchange) payload.benfuip_live_exchange = true
  if (plan.benfuip_city_mode === 'random') {
    payload.benfuip_change_cityid = 0
  } else if (plan.benfuip_city_mode === 'region_random') {
    const regions = normalizeTextList(plan.proxy_target_region)
    const regionBucket = regions.flatMap((region) => benfuCityCatalogByRegion.value[region] || [])
    payload.benfuip_change_cityid = regionBucket.length
      ? regionBucket[Math.floor(Math.random() * regionBucket.length)].cityid
      : 0
  } else if (typeof plan.benfuip_selected_cityid === 'number' && Number.isFinite(plan.benfuip_selected_cityid)) {
    payload.benfuip_change_cityid = plan.benfuip_selected_cityid
  } else if (typeof plan.benfuip_change_cityid === 'number' && Number.isFinite(plan.benfuip_change_cityid)) {
    payload.benfuip_change_cityid = plan.benfuip_change_cityid
  }
  if (plan.fail_pipeline_on_error) payload.fail_pipeline_on_error = true

  const meaningful = Boolean(
    payload.enabled ||
    payload.browse_only ||
    payload.execution_strategy === 'mixed_first_session' ||
    (payload.search_tasks && payload.search_tasks.length) ||
    payload.fail_pipeline_on_error
  )
  return meaningful ? payload : null
}

const mergeEffectivePlan = (defaultPlan, overridePlan, serializer) => {
  const base = serializer(defaultPlan)
  const override = serializer(overridePlan)
  if (!base && !override) return null
  return {
    ...(base || {}),
    ...(override || {})
  }
}

const buildTemplateDownloadName = (suffix) => `xhs-batch-account-template-${new Date().toISOString().slice(0, 10)}.${suffix}`

const buildTaskResultExportName = (scope, extension = 'csv') => {
  const batchId = String(currentTask.value?.batch_id || 'xhs-batch').trim()
  const dateText = new Date().toISOString().slice(0, 10)
  return `${batchId}-${scope}-results-${dateText}.${extension}`
}

const downloadAccountTemplate = async (format = 'xlsx') => {
  try {
    const XLSX = await loadXlsx()
    if (format === 'json') {
      downloadTextFile(
        JSON.stringify(ACCOUNT_IMPORT_JSON_TEMPLATE, null, 2),
        buildTemplateDownloadName('json'),
        'application/json;charset=utf-8'
      )
      ElMessage.success('已下载 JSON 模板')
      return
    }
    const worksheet = XLSX.utils.json_to_sheet(ACCOUNT_IMPORT_TEMPLATE_ROWS)
    const workbook = XLSX.utils.book_new()
    XLSX.utils.book_append_sheet(workbook, worksheet, 'accounts')
    if (format === 'csv') {
      const csvContent = XLSX.utils.sheet_to_csv(worksheet)
      downloadTextFile(csvContent, buildTemplateDownloadName('csv'), 'text/csv;charset=utf-8')
      ElMessage.success('已下载 CSV 模板')
      return
    }
    XLSX.writeFile(workbook, buildTemplateDownloadName('xlsx'))
    ElMessage.success('已下载 XLSX 模板')
  } catch (error) {
    ElMessage.error(`下载模板失败: ${normalizeError(error, '请稍后重试')}`)
  }
}

const buildImportedSearchTasks = (record, nestedPlan = null) => {
  const nestedTasks = Array.isArray(nestedPlan?.search_tasks)
    ? nestedPlan.search_tasks.map(normalizeImportedSearchTask).filter(Boolean)
    : []
  if (nestedTasks.length) return nestedTasks

  const directTasks = parseImportJson(pickImportValue(record, ['search_tasks', 'searchtasks', '养号任务', '搜索任务']))
  if (Array.isArray(directTasks)) {
    const parsedTasks = directTasks.map(normalizeImportedSearchTask).filter(Boolean)
    if (parsedTasks.length) return parsedTasks
  }

  const indexedTasks = extractIndexedSearchTasks(record)
  if (indexedTasks.length) return indexedTasks

  const keyword = String(pickImportValue(record, ['search_keyword', 'keyword', '搜索词', '养号搜索词']) || nestedPlan?.keyword || '').trim()
  const targetUsers = parseImportTextList(pickImportValue(record, ['target_users', 'target_user', '目标用户', '养号目标用户']) ?? nestedPlan?.target_users ?? nestedPlan?.target_user)
  const noteTitleKeywords = parseImportTextList(pickImportValue(record, ['note_title_keywords', 'title_keywords', '标题关键词', '笔记标题关键词']) ?? nestedPlan?.note_title_keywords)
  const singleTask = normalizeImportedSearchTask({
    keyword,
    target_users: targetUsers,
    note_title_keywords: noteTitleKeywords
  })
  return singleTask ? [singleTask] : []
}

const applyImportedProfilePlan = (basePlan, record) => {
  const nextPlan = {
    ...createEmptyProfilePlan(),
    ...(basePlan || {})
  }
  const nested = typeof record?.profile === 'object' && record.profile ? record.profile : {}
  const enabled = parseImportBoolean(pickImportValue(record, ['profile_enabled', '资料联动', '资料联动开启', 'enable_profile']) ?? nested.enabled)
  if (enabled !== null) nextPlan.enabled = enabled

  const autoNickname = parseImportBoolean(pickImportValue(record, ['auto_nickname', '自动生成昵称', 'profile_auto_nickname']) ?? nested.auto_nickname)
  if (autoNickname !== null) nextPlan.auto_nickname = autoNickname
  const autoAvatar = parseImportBoolean(pickImportValue(record, ['auto_avatar', '自动生成头像', 'profile_auto_avatar']) ?? nested.auto_avatar)
  if (autoAvatar !== null) nextPlan.auto_avatar = autoAvatar

  const nickname = String(pickImportValue(record, ['nickname', '昵称', '账号昵称']) ?? nested.nickname ?? '').trim()
  if (nickname) {
    nextPlan.nickname = nickname
    nextPlan.auto_nickname = false
    nextPlan.enabled = true
  }
  const avatarPath = String(pickImportValue(record, ['avatar_path', '头像路径', 'avatar']) ?? nested.avatar_path ?? '').trim()
  if (avatarPath) {
    nextPlan.avatar_path = avatarPath
    nextPlan.auto_avatar = false
    nextPlan.enabled = true
  }
  ;['gender', 'age_range', 'keyword_text', 'remote_album_dir'].forEach((key) => {
    const aliasMap = {
      gender: ['gender', '性别'],
      age_range: ['age_range', '年龄段', '年龄'],
      keyword_text: ['keyword_text', '人设关键词', 'profile_keywords'],
      remote_album_dir: ['remote_album_dir', '头像上传目录', '头像目录']
    }
    const value = String(pickImportValue(record, aliasMap[key]) ?? nested[key] ?? '').trim()
    if (value) {
      nextPlan[key] = value
      nextPlan.enabled = true
    }
  })

  const skipAvatar = parseImportBoolean(pickImportValue(record, ['skip_avatar', '只改昵称']) ?? nested.skip_avatar)
  if (skipAvatar !== null) nextPlan.skip_avatar = skipAvatar
  const skipNickname = parseImportBoolean(pickImportValue(record, ['skip_nickname', '只改头像']) ?? nested.skip_nickname)
  if (skipNickname !== null) nextPlan.skip_nickname = skipNickname
  const failOnError = parseImportBoolean(pickImportValue(record, ['profile_fail_pipeline_on_error', '资料失败即失败']) ?? nested.fail_pipeline_on_error)
  if (failOnError !== null) nextPlan.fail_pipeline_on_error = failOnError

  return nextPlan
}

const applyImportedPublishPlan = (basePlan, record) => {
  const nextPlan = {
    ...createEmptyPublishPlan(),
    ...(basePlan || {})
  }
  const nested = typeof record?.publish === 'object' && record.publish ? record.publish : {}
  const enabled = parseImportBoolean(pickImportValue(record, ['publish_enabled', '发文联动', '发文联动开启', 'enable_publish']) ?? nested.enabled)
  if (enabled !== null) nextPlan.enabled = enabled
  const title = String(pickImportValue(record, ['publish_title', 'title', '标题']) ?? nested.title ?? '').trim()
  const body = String(pickImportValue(record, ['publish_body', 'body', '正文']) ?? nested.body ?? '').trim()
  const coverImage = String(pickImportValue(record, ['publish_cover_image', 'cover_image', '封面路径', '封面']) ?? nested.cover_image ?? '').trim()
  const rawTopics = pickImportValue(record, ['publish_topics', 'topics', '话题']) ?? nested.topics
  const topics = Array.isArray(rawTopics)
    ? [...new Set(rawTopics.flatMap(item => normalizeTopicTextList(item)))]
    : normalizeTopicTextList(rawTopics)
  const images = parseImportTextList(pickImportValue(record, ['publish_images', 'images', '正文图片', '配图']) ?? nested.images)
  if (title) nextPlan.title = title
  if (body) nextPlan.body = body
  if (coverImage) nextPlan.cover_image = coverImage
  if (topics.length) nextPlan.topics_text = topics.join('\n')
  if (images.length) nextPlan.images_text = images.join('\n')
  if (title || body || coverImage || topics.length || images.length) nextPlan.enabled = true
  ;['remote_album_dir', 'album_name'].forEach((key) => {
    const aliasMap = {
      remote_album_dir: ['publish_remote_album_dir', 'remote_album_dir', '发文相册目录'],
      album_name: ['publish_album_name', 'album_name', '相册名']
    }
    const value = String(pickImportValue(record, aliasMap[key]) ?? nested[key] ?? '').trim()
    if (value) nextPlan[key] = value
  })
  const timeoutSeconds = parseImportNumber(pickImportValue(record, ['publish_timeout_seconds', 'timeout_seconds', '发文超时秒数']) ?? nested.timeout_seconds)
  if (timeoutSeconds !== null) nextPlan.timeout_seconds = timeoutSeconds
  const failOnError = parseImportBoolean(pickImportValue(record, ['publish_fail_pipeline_on_error', '发文失败即失败']) ?? nested.fail_pipeline_on_error)
  if (failOnError !== null) nextPlan.fail_pipeline_on_error = failOnError
  return nextPlan
}

const applyImportedNurturePlan = (basePlan, record) => {
  const nextPlan = {
    ...createEmptyNurturePlan(),
    ...(basePlan || {})
  }
  const nested = typeof record?.nurture === 'object' && record.nurture ? record.nurture : {}
  const enabled = parseImportBoolean(pickImportValue(record, ['nurture_enabled', '养号联动', '养号联动开启', 'enable_nurture']) ?? nested.enabled)
  if (enabled !== null) nextPlan.enabled = enabled
  const durationMinutes = parseImportNumber(pickImportValue(record, ['nurture_duration_minutes', 'duration_minutes', '养号时长', '养号时长分钟']) ?? nested.duration_minutes)
  if (durationMinutes !== null) {
    nextPlan.duration_minutes = durationMinutes
    nextPlan.enabled = true
  }
  const searchTasks = buildImportedSearchTasks(record, nested)
  if (searchTasks.length) {
    nextPlan.search_tasks = searchTasks
    nextPlan.enabled = true
  }
  const failOnError = parseImportBoolean(pickImportValue(record, ['nurture_fail_pipeline_on_error', '养号失败即失败']) ?? nested.fail_pipeline_on_error)
  if (failOnError !== null) nextPlan.fail_pipeline_on_error = failOnError
  return nextPlan
}

const applyImportedAccountRecord = (plan, record) => ({
  ...plan,
  profile: applyImportedProfilePlan(plan.profile, record),
  nurture: applyImportedNurturePlan(plan.nurture, record),
  publish: applyImportedPublishPlan(plan.publish, record)
})

const extractImportRecords = (payload) => {
  if (Array.isArray(payload)) return payload
  if (payload && typeof payload === 'object') {
    if (Array.isArray(payload.accounts)) return payload.accounts
    if (Array.isArray(payload.items)) return payload.items
  }
  return []
}

const parseImportedAccountFile = async (file) => {
  const extension = String(file?.name || '').split('.').pop()?.toLowerCase() || ''
  if (extension === 'json') {
    const content = await readFileAsText(file)
    const parsed = parseImportJson(content)
    const records = extractImportRecords(parsed)
    if (!records.length) {
      throw new Error('JSON 文件里没有找到 accounts 数组')
    }
    return records
  }

  const XLSX = await loadXlsx()
  const buffer = await readFileAsArrayBuffer(file)
  const workbook = XLSX.read(buffer, { type: 'array' })
  const firstSheetName = workbook.SheetNames?.[0]
  if (!firstSheetName) {
    throw new Error('文件里没有可读取的工作表')
  }
  const worksheet = workbook.Sheets[firstSheetName]
  const records = XLSX.utils.sheet_to_json(worksheet, { defval: '', raw: false })
  if (!records.length) {
    throw new Error('表格里没有数据行')
  }
  return records
}

const DEFAULT_TARGET_INDEX = null
const getPreferredTargetIndexes = (options = [], fallback = DEFAULT_TARGET_INDEX) => {
  const normalized = Array.isArray(options)
    ? options.map(item => Number(item)).filter(item => Number.isFinite(item) && item > 0)
    : []
  const normalizedFallback = Number(fallback)
  if (Number.isFinite(normalizedFallback) && normalized.includes(normalizedFallback)) return [normalizedFallback]
  return normalized.length ? [normalized[0]] : []
}

const isSubmitting = ref(false)
const accountImportInputRef = ref(null)
const importingAccountFile = ref(false)
const accountImportSummary = ref(null)
const retryingFailedBatch = ref(false)
const detailStatusFilter = ref('all')
const loadingDevices = ref(false)
const flowSteps = ref([...fallbackFlowSteps])
const workflowMode = ref('fresh_cloud')
const batchBootstrap = ref(null)
const targetSlotOptions = ref([])
const selectedTargetIndexes = ref([])
const batchScalePresets = [1, 2, 5]
const projectAccountCount = ref(1)
const accountPlanViewMode = ref('first_wave')
const registerCategoryMode = ref('slot')
const registerCustomCategories = ref([])

const devices = ref([])
const deviceSource = ref('api')
const registerApiReady = ref(true)
const selectedDevices = ref([])
const deviceSearch = ref('')
const deviceGroupFilter = ref('')
const deviceStatusFilter = ref('')
const batchDefaults = ref(createBatchDefaults())
const accountPlans = ref([])
const freshCloudConfig = ref(createFreshCloudConfig([]))
const defaultProxyTargetRegions = []
const proxyRegionOptions = ['江苏省', '浙江省', '上海市']
const proxyCitySuggestions = ['苏州市', '南京市', '无锡市', '常州市', '杭州市', '宁波市', '温州市', '嘉兴市', '绍兴市', '上海市']
const createRegisterConfig = () => ({
  registration_script: 'optimized',
  sms_country: 'portugal',
  sms_platform: 'grizzly_sms',
  sms_operator: 'any',
  captcha_solver: 'jshook',
  jshook_command: '',
  jshook_url: '',
  captcha_ai_url: 'http://127.0.0.1:18081/solve',
  captcha_ai_api_key: '',
  captcha_ai_timeout_seconds: 12,
  captcha_ai_prefer: true,
  captcha_upstream_base_url: '',
  captcha_upstream_api_key: '',
  captcha_upstream_model: 'gpt-5.4-mini',
  captcha_upstream_model_candidates: 'gpt-5.4-mini,gpt-5.4',
  captcha_upstream_attempts: 2,
  non_interactive: true,
  concurrent: 1,
  retry_times: 1,
  device_attempt_timeout_seconds: 2100,
  device_no_feedback_timeout_seconds: 420,
  device_watchdog_poll_seconds: 10,
  resume_enabled: true,
  assign_proxy_before_register: true,
  proxy_provider: 'benfuip',
  proxy_target_region: [],
  proxy_target_city: [],
  proxy_exclude_historical_used_ips: true,
  canghaiip_bandwidth_priority: [300, 200, 100],
  benfuip_api_base_url: 'https://api.benfuip.com',
  benfuip_userid: '',
  benfuip_apikey: '',
  benfuip_proxy_type: 'socks5',
  benfuip_ipids: [],
  benfuip_live_exchange: true,
  benfuip_city_mode: 'random',
  benfuip_selected_cityid: null,
  benfuip_change_cityid: 0,
  proxy_selection_attempts: 2,
  proxy_speedtest_retry_limit: 1,
})

const sanitizeRegisterConfig = (config = {}) => {
  const next = {
    ...createRegisterConfig(),
    ...clonePlan(config),
  }
  next.proxy_target_region = normalizeTextList(next.proxy_target_region)
  if (!next.proxy_target_region.length) {
    next.proxy_target_region = []
  }
  next.proxy_target_city = normalizeTextList(next.proxy_target_city)
  next.benfuip_ipids = normalizeTextList(next.benfuip_ipids)
  next.benfuip_city_mode = ['specified', 'region_random'].includes(next.benfuip_city_mode) ? next.benfuip_city_mode : 'random'
  next.benfuip_selected_cityid = typeof next.benfuip_selected_cityid === 'number' ? next.benfuip_selected_cityid : null
  next.proxy_exclude_historical_used_ips = true
  return next
}

const registerConfig = ref(sanitizeRegisterConfig())
const captchaAiTestLoading = ref(false)
const captchaAiSaveLoading = ref(false)
const captchaAiTestResult = ref(null)
const benfuCityCatalogLoading = ref(false)
const benfuCityCatalog = ref([])
const compactConsoleTab = ref('basic')
const showAdvancedWorkspace = ref(false)

const benfuCityCatalogByRegion = computed(() => {
  const grouped = {}
  for (const item of benfuCityCatalog.value) {
    const region = String(item?.provider_region || '未分组').trim() || '未分组'
    if (!grouped[region]) grouped[region] = []
    grouped[region].push(item)
  }
  return grouped
})

const benfuRegionCitySummary = computed(() => {
  const regions = normalizeTextList(registerConfig.value.proxy_target_region)
  if (!regions.length) return ''
  const labels = []
  for (const region of regions) {
    const bucket = benfuCityCatalogByRegion.value[region] || []
    if (bucket.length) {
      labels.push(`${region}：${bucket.map((item) => item.provider_city_label || item.cityname).join(' / ')}`)
    }
  }
  return labels.join('；')
})

const benfuCityCatalogGroups = computed(() => {
  const groups = []
  const grouped = benfuCityCatalogByRegion.value
  for (const region of Object.keys(grouped).sort()) {
    groups.push({
      region,
      items: [...grouped[region]].sort((a, b) => a.cityid - b.cityid)
    })
  }
  return groups
})

const benfuCityCatalogOptions = computed(() => benfuCityCatalogGroups.value.flatMap((group) => (
  group.items.map((item) => ({
    ...item,
    grouped_label: `${group.region} / ${item.provider_city_label || item.cityname} · ${item.cityid}`,
  }))
)))

const recentTasks = ref([])
const recentTasksLoading = ref(false)
const refreshingWorkspace = ref(false)
const currentTask = ref(null)
const currentTaskDetails = ref([])
const stepDrawerVisible = ref(false)
const settingsPanelVisible = ref(false)
const settingsPanelTab = ref('import')
const isSettingsPage = computed(() => route.name === 'BatchRegisterSettings')
const settingsPanelOpen = computed({
  get: () => settingsPanelVisible.value || isSettingsPage.value,
  set: (value) => {
    if (value) {
      settingsPanelVisible.value = true
      return
    }
    if (isSettingsPage.value) {
      router.push({ name: 'BatchRegister' })
      return
    }
    settingsPanelVisible.value = false
  },
})
const planEditorTabMap = ref({})
const expandedAccountPlanKeys = ref([])
const accountBrowserSearch = ref('')
const accountBrowserFilter = ref('all')
const selectedDeviceSteps = ref([])
const selectedDeviceDetail = ref(null)
const stepDrawerSummary = ref(null)
const retryingDeviceIds = ref({})
const liveFocusDeviceId = ref(null)
const liveFocusSteps = ref([])
const liveFocusSummary = ref(null)
const liveFocusLoading = ref(false)
const taskInsightsVisible = ref(false)
const taskTableVisible = ref(false)
const personaPreviewLoading = ref(false)
const personaPlanLoadingMap = ref({})
const smsCatalog = ref(cloneSmsCatalog('grizzly_sms'))
const smsCatalogLoading = ref(false)
const lastSavedSettingsAt = ref('')

let ws = null
let statusTimer = null
let heartbeatTimer = null

const groupOptions = computed(() => [...new Set(devices.value.map(item => item.group_name).filter(Boolean))])

const filteredDevices = computed(() => {
  const keyword = deviceSearch.value.trim().toLowerCase()
  return devices.value.filter((device) => {
    const matchSearch = keyword
      ? [device.device_name, device.current_account_name, device.ip_address, device.device_id]
          .some(field => String(field || '').toLowerCase().includes(keyword))
      : true
    const matchGroup = !deviceGroupFilter.value || device.group_name === deviceGroupFilter.value
    const matchStatus = !deviceStatusFilter.value || device.status === deviceStatusFilter.value
    return matchSearch && matchGroup && matchStatus
  })
})

const smsCountryOptions = computed(() => {
  return (smsCatalog.value?.items || []).map((item) => {
    const labelParts = [item.country_label || item.country]
    if (registerConfig.value.sms_platform === 'fivesim' && item.best_operator_label) {
      labelParts.push(item.best_operator_label)
    }
    if (item.price) {
      labelParts.push(formatSmsPrice(item.price))
    }
    if (item.count) {
      labelParts.push(`${item.count} 个`)
    }
    return {
      value: item.country,
      label: labelParts.filter(Boolean).join(' · '),
      raw: item,
    }
  })
})

const selectedSmsCountryMeta = computed(() => {
  return (smsCatalog.value?.items || []).find((item) => item.country === registerConfig.value.sms_country) || null
})

const smsOperatorOptions = computed(() => {
  if (registerConfig.value.sms_platform !== 'fivesim') return []
  const options = [{ value: 'any', label: '自动匹配（按国家最佳可用线路）' }]
  const seen = new Set(['any'])
  for (const item of selectedSmsCountryMeta.value?.operators || []) {
    const value = String(item.operator || 'any').trim() || 'any'
    if (seen.has(value)) continue
    seen.add(value)
    const labelParts = [item.operator_label || value]
    if (item.price) labelParts.push(formatSmsPrice(item.price))
    if (item.count) labelParts.push(`${item.count} 个`)
    options.push({
      value,
      label: labelParts.filter(Boolean).join(' · '),
      raw: item,
    })
  }
  return options
})

const selectedSmsOperatorMeta = computed(() => {
  return smsOperatorOptions.value.find((item) => item.value === registerConfig.value.sms_operator) || null
})

const estimatedMinutes = computed(() => {
  const slotCount = workflowMode.value === 'fresh_cloud' ? selectedTargetIndexes.value.length : selectedDevices.value.length
  const totalAccounts = workflowMode.value === 'fresh_cloud' ? plannedAccountCount.value : selectedDevices.value.length
  if (!slotCount || !totalAccounts) return 0
  const effectiveConcurrent = resolveEffectiveRegisterConcurrent()
  return Math.ceil((totalAccounts / effectiveConcurrent) * 4.5)
})
const selectableDeviceCount = computed(() => devices.value.filter(isDeviceSelectable).length)
const taskProgressValue = computed(() => Number(currentTask.value?.progress_percentage || 0))
const activeDetailCount = computed(() => currentTaskDetails.value.filter((item) => item.status === 'running').length)
const latestStageLabel = computed(() => formatStageLabel(currentTaskDetails.value.find((item) => item.current_stage)?.current_stage || '等待启动'))
const taskStatusLabel = computed(() => (currentTask.value ? getTaskStatusText(currentTask.value.status) : '待启动'))
const isCurrentTaskActive = computed(() => ['pending', 'running'].includes(String(currentTask.value?.status || '')))
const canPauseCurrentTask = computed(() => ['pending', 'running'].includes(String(currentTask.value?.status || '')))
const failedTaskDetails = computed(() => currentTaskDetails.value.filter((item) => item.status === 'failed'))
const successfulTaskDetails = computed(() => currentTaskDetails.value.filter((item) => item.status === 'success'))
const publishedTaskDetails = computed(() => currentTaskDetails.value.filter((item) => !!String(item.published_link || '').trim()))

const resolveEffectiveRegisterConcurrent = () => {
  const targetCount = workflowMode.value === 'fresh_cloud'
    ? (selectedTargetIndexes.value.length || plannedAccountCount.value)
    : selectedDevices.value.length
  const configured = Math.max(1, Number(registerConfig.value.concurrent || 1))
  if (targetCount <= 1) return 1
  if (configured > 1) return Math.min(configured, targetCount)
  return targetCount
}

const resolveEffectiveFreshCloudPrepareConcurrency = () => {
  const targetCount = selectedTargetIndexes.value.length || plannedAccountCount.value
  const configured = Math.max(1, Number(freshCloudConfig.value.fresh_cloud_prepare_concurrency || 1))
  if (targetCount <= 1) return 1
  if (configured > 1) return Math.min(configured, targetCount)
  return targetCount
}

const resolveEffectiveFreshCloudImportConcurrency = () => {
  const targetCount = selectedTargetIndexes.value.length || plannedAccountCount.value
  const configured = Math.max(1, Number(freshCloudConfig.value.fresh_cloud_import_concurrency || 1))
  if (targetCount <= 1) return 1
  if (configured > 1) return Math.min(configured, targetCount)
  return targetCount
}

const normalizeFreshCloudConcurrencyConfig = () => {
  if (workflowMode.value !== 'fresh_cloud') return
  const targetCount = selectedTargetIndexes.value.length || plannedAccountCount.value
  const safeParallel = Math.max(1, targetCount || 1)
  registerConfig.value.concurrent = safeParallel
  freshCloudConfig.value.fresh_cloud_prepare_concurrency = safeParallel
  freshCloudConfig.value.fresh_cloud_import_concurrency = safeParallel
}
const filteredCurrentTaskDetails = computed(() => {
  if (detailStatusFilter.value === 'failed') return failedTaskDetails.value
  if (detailStatusFilter.value === 'success') return successfulTaskDetails.value
  if (detailStatusFilter.value === 'running') {
    return currentTaskDetails.value.filter((item) => String(item.status || '') === 'running')
  }
  return currentTaskDetails.value
})
const liveFocusDevice = computed(() => currentTaskDetails.value.find((item) => item.device_id === liveFocusDeviceId.value) || null)
const liveRecentSteps = computed(() => [...liveFocusSteps.value].slice(-8).reverse())
const liveFlowPreview = computed(() => {
  const stageState = new Map()
  for (const step of liveFocusSteps.value) {
    const key = String(step.stage || '').trim()
    if (!key) continue
    const status = String(step.status || '').trim().toLowerCase()
    if (status === 'failed') {
      stageState.set(key, 'failed')
      continue
    }
    if (status === 'cancelled') {
      stageState.set(key, 'cancelled')
      continue
    }
    if (status === 'success' || status === 'completed') {
      if (stageState.get(key) !== 'failed') stageState.set(key, 'completed')
      continue
    }
    if (!stageState.has(key)) stageState.set(key, 'running')
  }

  const currentStage = String(liveFocusDevice.value?.current_stage || '').trim()
  const currentProgress = Number(liveFocusDevice.value?.progress || 0)
  const currentStatus = String(liveFocusDevice.value?.status || '').trim().toLowerCase()

  return flowSteps.value.map((item) => {
    let status = stageState.get(item.key) || 'pending'
    if (status === 'pending' && currentStatus === 'success' && currentProgress >= item.progress) {
      status = 'completed'
    } else if (status === 'pending' && currentStatus === 'cancelled' && currentStage === item.key) {
      status = 'cancelled'
    } else if (status === 'pending' && currentStage && currentStage === item.key) {
      status = currentStatus === 'failed' ? 'failed' : currentStatus === 'cancelled' ? 'cancelled' : 'running'
    } else if (status === 'pending' && currentProgress > item.progress && currentStatus !== 'failed' && currentStatus !== 'cancelled') {
      status = 'completed'
    }
    return {
      ...item,
      status,
    }
  })
})
const profileEnabledCount = computed(() => accountPlans.value.filter(plan => !!getEffectiveProfilePlan(plan)).length)
const nurtureEnabledCount = computed(() => accountPlans.value.filter(plan => !!getEffectiveNurturePlan(plan)).length)
const publishEnabledCount = computed(() => accountPlans.value.filter(plan => !!getEffectivePublishPlan(plan)).length)
const workspaceBackendState = computed(() => {
  if (!registerApiReady.value) return 'error'
  if (workflowMode.value === 'existing_devices' && deviceSource.value !== 'api') return 'error'
  return 'ready'
})
const plannedAccountCount = computed(() => {
  if (workflowMode.value !== 'fresh_cloud') return accountPlans.value.length
  const slotCount = Math.max(selectedTargetIndexes.value.length, 1)
  const perSlotCount = Math.max(1, Number(projectAccountCount.value || 1))
  return slotCount * perSlotCount
})
const plannedWaveCount = computed(() => {
  if (workflowMode.value !== 'fresh_cloud') return 1
  const slotCount = Math.max(selectedTargetIndexes.value.length, 1)
  return Math.max(1, Math.ceil(plannedAccountCount.value / slotCount))
})
const getRecommendedAccountPlanViewMode = (planCount = accountPlans.value.length) => {
  if (workflowMode.value !== 'fresh_cloud') return 'all'
  const normalizedCount = Math.max(Number(planCount || 0), 0)
  const slotCount = Math.max(selectedTargetIndexes.value.length || 0, 1)
  if (normalizedCount <= slotCount) return 'all'
  if (slotCount === 1 || normalizedCount <= 20) return 'all'
  return 'first_wave'
}
const firstWaveAccountPlanCount = computed(() => accountPlans.value.filter((plan) => Number(plan.wave_index || 1) === 1).length)
const firstTwentyAccountPlanCount = computed(() => Math.min(accountPlans.value.length, 20))
const displayedAccountPlans = computed(() => {
  if (workflowMode.value !== 'fresh_cloud' || accountPlanViewMode.value === 'all') return accountPlans.value
  if (accountPlanViewMode.value === 'first_20') return accountPlans.value.slice(0, 20)
  return accountPlans.value.filter((plan) => Number(plan.wave_index || 1) === 1)
})
const hiddenAccountPlanCount = computed(() => Math.max(accountPlans.value.length - displayedAccountPlans.value.length, 0))
const accountBrowserHasConstraint = computed(() => !!String(accountBrowserSearch.value || '').trim() || accountBrowserFilter.value !== 'all')
const filteredAccountPlans = computed(() => {
  const keyword = String(accountBrowserSearch.value || '').trim().toLowerCase()
  return displayedAccountPlans.value.filter((plan) => {
    if (accountBrowserFilter.value === 'pending' && getPlanReadySectionCount(plan) === 3) return false
    if (accountBrowserFilter.value === 'profile' && !getEffectiveProfilePlan(plan)) return false
    if (accountBrowserFilter.value === 'publish' && !getEffectivePublishPlan(plan)) return false
    if (accountBrowserFilter.value === 'nurture' && !getEffectiveNurturePlan(plan)) return false
    if (!keyword) return true
    const text = [
      getPlanDisplayTitle(plan),
      getPlanDisplayMeta(plan),
      getPlanCategorySummary(plan),
      plan?.profile?.nickname,
      plan?.device_name,
      plan?.device_group_name,
      plan?.device_id,
      plan?.target_index ? `坑位 ${plan.target_index}` : '',
      plan?.wave_index ? `第 ${plan.wave_index} 波` : '',
      plan?.account_index ? `账号 ${plan.account_index}` : '',
    ]
      .map((item) => String(item || '').toLowerCase())
      .join(' ')
    return text.includes(keyword)
  })
})
const accountBrowserFilterOptions = computed(() => {
  const plans = displayedAccountPlans.value
  return [
    { key: 'all', label: '全部', count: plans.length },
    { key: 'pending', label: '待补', count: plans.filter((plan) => getPlanReadySectionCount(plan) < 3).length },
    { key: 'profile', label: '资料', count: plans.filter((plan) => !!getEffectiveProfilePlan(plan)).length },
    { key: 'publish', label: '发文', count: plans.filter((plan) => !!getEffectivePublishPlan(plan)).length },
    { key: 'nurture', label: '养号', count: plans.filter((plan) => !!getEffectiveNurturePlan(plan)).length },
  ]
})
const launchTargetCount = computed(() => {
  if (workflowMode.value !== 'fresh_cloud') return selectedDevices.value.length
  return selectedTargetIndexes.value.length || plannedAccountCount.value
})
const workflowModeLabel = computed(() => workflowMode.value === 'fresh_cloud' ? '备份坑位注册' : '复用已有设备')
const launchTargetCountLabel = computed(() => (
  workflowMode.value === 'fresh_cloud' && !selectedTargetIndexes.value.length
    ? `${launchTargetCount.value} 个自动目标`
    : `${launchTargetCount.value} 个启动目标`
))
const launchRangeSummary = computed(() => {
  if (workflowMode.value !== 'fresh_cloud') {
    return `${selectedDevices.value.length} 台设备 · ${accountPlans.value.length} 个账号计划`
  }
  if (!selectedTargetIndexes.value.length) {
    return `自动空闲坑位 · ${plannedAccountCount.value} 个账号 · ${plannedWaveCount.value} 波自动排产`
  }
  return `${selectedTargetIndexes.value.length} 个坑位 · ${plannedAccountCount.value} 个账号 · ${plannedWaveCount.value} 波自动排产`
})
const workflowSummaryLabel = computed(() => {
  if (workflowMode.value === 'fresh_cloud') {
    if (!selectedTargetIndexes.value.length) return `自动选择空闲坑位，预计 ${plannedAccountCount.value} 个账号`
    return `使用 ${selectedTargetIndexes.value.length} 个备份坑位，自动拆成 ${plannedWaveCount.value} 波`
  }
  return `复用 ${selectedDevices.value.length} 台设备`
})
const slotBindingsByTarget = computed(() => {
  const rows = Array.isArray(freshCloudConfig.value?.slot_bindings)
    ? freshCloudConfig.value.slot_bindings
    : []
  const map = new Map()
  rows.forEach((item) => {
    const slot = Number(item?.slot ?? item?.target_index)
    if (!Number.isFinite(slot) || slot <= 0 || map.has(slot)) return
    map.set(slot, item)
  })
  return map
})
const isTargetSlotUnavailable = (slot) => {
  const binding = slotBindingsByTarget.value.get(Number(slot)) || {}
  return Boolean(binding.needs_order_id || binding.register_available === false)
}
const formatTargetSlotOption = (slot) => {
  const normalizedSlot = Number(slot)
  const binding = slotBindingsByTarget.value.get(normalizedSlot) || {}
  const host = String(binding.host_ip || binding.device_ip || '').trim()
  const localIndex = Number(binding.local_index || binding.index_num || 0)
  const unavailable = binding.needs_order_id || binding.register_available === false
  const suffix = unavailable ? ' · 未绑IP' : ''
  if (host && localIndex > 0) return `${host} · 坑位 ${localIndex}${suffix}`
  if (host) return `${host} · #${normalizedSlot}${suffix}`
  return `坑位 ${normalizedSlot}`
}
const formatTargetSlotCompact = (slot) => {
  const normalizedSlot = Number(slot)
  const binding = slotBindingsByTarget.value.get(normalizedSlot) || {}
  const host = String(binding.host_ip || binding.device_ip || '').trim()
  const localIndex = Number(binding.local_index || binding.index_num || 0)
  const hostTail = host.split('.').slice(-1)[0] || host
  const unavailable = binding.needs_order_id || binding.register_available === false
  if (hostTail && localIndex > 0) return `${hostTail}-${localIndex}${unavailable ? '(未绑)' : ''}`
  return `#${normalizedSlot}`
}
const registerCategorySuggestions = computed(() => normalizeCategoryValues(registerCustomCategories.value))
const canPrepareTargets = computed(() => {
  if (workflowMode.value === 'fresh_cloud') return plannedAccountCount.value > 0
  return deviceSource.value === 'api' && selectedDevices.value.length > 0
})
const canStartBatch = computed(() => workspaceBackendState.value === 'ready' && canPrepareTargets.value && accountPlans.value.length > 0)

const getPlanDisplayTitle = (plan) => {
  if (plan?.target_index) return `账号 ${plan.account_index || '--'}`
  if (workflowMode.value === 'fresh_cloud') return `账号 ${plan?.account_index || '--'}`
  return String(plan?.device_name || '未命名设备').trim() || '未命名设备'
}

const getPlanDisplayMeta = (plan) => {
  if (plan?.target_index) return `第 ${plan.wave_index || 1} 波 · 坑位 ${plan.target_index}`
  if (workflowMode.value === 'fresh_cloud') return '自动空闲坑位'
  return `设备 ID ${plan?.device_id || '--'}`
}

const getPlanPrimaryCategory = (plan) => {
  if (registerCategoryMode.value === 'custom') {
    return registerCustomCategories.value[0] || ''
  }
  if (workflowMode.value === 'fresh_cloud') {
    return plan?.target_index ? `坑位 ${plan.target_index}` : '自动空闲坑位'
  }
  return String(plan?.device_group_name || '').trim() || '复用设备'
}

const getPlanCategoryTags = (plan) => {
  if (registerCategoryMode.value === 'custom') {
    return normalizeCategoryValues(registerCustomCategories.value)
  }
  return normalizeCategoryValues([getPlanPrimaryCategory(plan)])
}

const getPlanCategorySummary = (plan) => {
  const tags = getPlanCategoryTags(plan)
  if (!tags.length) return '未分类'
  return tags.join(' · ')
}

const getPlanAvatarPreview = (plan) => getProfileAvatarPreview(getEffectiveProfilePlan(plan))

const getPlanAvatarInitial = (plan) => {
  if (workflowMode.value === 'fresh_cloud') return `A${plan?.account_index || ''}`.slice(0, 2)
  return String(plan?.device_name || '设').trim().slice(0, 1) || '设'
}

const getPlanSectionEnabled = (plan, section) => {
  if (section === 'profile') return !!getEffectiveProfilePlan(plan)
  if (section === 'publish') return !!getEffectivePublishPlan(plan)
  if (section === 'nurture') return !!getEffectiveNurturePlan(plan)
  return false
}

const getPlanReadySectionCount = (plan) => ['profile', 'publish', 'nurture']
  .filter((section) => getPlanSectionEnabled(plan, section))
  .length

const activeAccountPool = computed(() => {
  if (filteredAccountPlans.value.length) return filteredAccountPlans.value
  if (accountBrowserHasConstraint.value) return []
  if (displayedAccountPlans.value.length) return displayedAccountPlans.value
  return accountPlans.value
})

const activeAccountPlan = computed(() => {
  const explicitKey = String(expandedAccountPlanKeys.value?.[0] || '').trim()
  const pool = activeAccountPool.value
  return pool.find((plan) => String(plan?.plan_key || '') === explicitKey) || pool[0] || null
})

const activeAccountPlanKey = computed(() => String(activeAccountPlan.value?.plan_key || '').trim())
const activeAccountPlanIndex = computed(() => activeAccountPool.value.findIndex((plan) => String(plan?.plan_key || '') === activeAccountPlanKey.value))
const activeAccountPositionLabel = computed(() => activeAccountPool.value.length
  ? `${Math.max(activeAccountPlanIndex.value, 0) + 1} / ${activeAccountPool.value.length}`
  : '0 / 0'
)

const isActiveAccountPlan = (plan) => String(plan?.plan_key || '') === activeAccountPlanKey.value

const activatePlan = (plan) => {
  const key = String(plan?.plan_key || '').trim()
  if (!key) return
  expandedAccountPlanKeys.value = [key]
}

const moveActivePlan = (offset = 1) => {
  const pool = activeAccountPool.value
  if (!pool.length) return
  const currentIndex = activeAccountPlanIndex.value < 0 ? 0 : activeAccountPlanIndex.value
  const nextIndex = Math.min(Math.max(currentIndex + Number(offset || 0), 0), pool.length - 1)
  activatePlan(pool[nextIndex])
}


const registrationScriptLabel = computed(() => ({
  optimized: 'Optimized',
}[registerConfig.value.registration_script] || registerConfig.value.registration_script))

const smsCountryLabel = computed(() => selectedSmsCountryMeta.value?.country_label || registerConfig.value.sms_country)
const smsPlatformLabel = computed(() => ({ grizzly_sms: 'GrizzlySMS', fivesim: '5sim' }[registerConfig.value.sms_platform] || registerConfig.value.sms_platform))
const smsOperatorLabel = computed(() => {
  if (registerConfig.value.sms_platform !== 'fivesim') return '自动匹配'
  return selectedSmsOperatorMeta.value?.raw?.operator_label || selectedSmsOperatorMeta.value?.label || registerConfig.value.sms_operator || '自动匹配'
})
const captchaSolverLabel = computed(() => ({ openai: 'GPT-5.4 AI 自动处理', jshook: 'jshook 自动处理', manual: 'manual 人工处理' }[registerConfig.value.captcha_solver] || registerConfig.value.captcha_solver))
const formatTaskDeviceTitle = (row = {}) => {
  const host = String(row?.host_ip || row?.ip_address || '').trim()
  const localIndex = Number(row?.local_target_index || 0)
  const targetIndex = Number(row?.target_index || 0)
  if (host && localIndex > 0) return `${host} · 坑位 ${localIndex}`
  if (host && targetIndex > 0) return `${host} · 坑位 ${targetIndex}`
  if (targetIndex > 0) return `坑位 ${targetIndex}`
  return formatBusinessDisplayNameOrFallback(row?.device_name || row?.cloud_name || '', '未命名设备')
}
const formatTaskDeviceSubtitle = (row = {}) => {
  const parts = []
  const targetIndex = Number(row?.target_index || 0)
  const apiPort = row?.api_port || row?.port
  const cloudName = String(row?.cloud_name || row?.device_name || '').trim()
  if (targetIndex > 0) parts.push(`全局坑位 ${targetIndex}`)
  if (apiPort) parts.push(`端口 ${apiPort}`)
  if (cloudName && !/^\d{6,}$/.test(cloudName)) parts.push(cloudName)
  return parts.join(' · ') || '--'
}
const drawerTitle = computed(() => selectedDeviceDetail.value ? `${formatTaskDeviceTitle(selectedDeviceDetail.value)} · 注册步骤` : '注册步骤')
const savedSettingsLabel = computed(() => lastSavedSettingsAt.value ? `已保存 ${formatDateTime(lastSavedSettingsAt.value)}` : '')
const importModeLabel = computed(() => ({ existing_backup_slot: '备份坑位', create: '新建云机', copy: '复制母体', import: '完整备份导入' }[freshCloudConfig.value.fresh_cloud_mode] || '备份坑位'))
const importSettingsSummary = computed(() => `${importModeLabel.value} · ${targetSlotOptions.value.length || 0} 个坑位 · 并发 ${freshCloudConfig.value.fresh_cloud_prepare_concurrency}/${freshCloudConfig.value.fresh_cloud_import_concurrency}`)
const proxyRegionSummary = computed(() => normalizeTextList(registerConfig.value.proxy_target_region).join('/') || '江浙沪随机')
const proxyCitySummary = computed(() => normalizeTextList(registerConfig.value.proxy_target_city).join('/') || '省级随机')
const proxyProviderLabel = computed(() => ({
  benfuip: 'BenFuIP',
  canghaiip: 'CanghaiIP',
}[registerConfig.value.proxy_provider] || registerConfig.value.proxy_provider || '代理'))
const registerSettingsSummary = computed(() => `${smsCountryLabel.value} · ${smsPlatformLabel.value}${registerConfig.value.sms_platform === 'fivesim' ? ` · ${smsOperatorLabel.value}` : ''} · ${proxyProviderLabel.value} ${proxyRegionSummary.value}${normalizeTextList(registerConfig.value.proxy_target_city).length ? ` · ${proxyCitySummary.value}` : ''}${registerConfig.value.proxy_exclude_historical_used_ips ? ' · 历史IP去重' : ''} · 并发 ${registerConfig.value.concurrent}`)

watch(() => registerConfig.value.benfuip_city_mode, (mode) => {
  if (mode === 'random') {
    registerConfig.value.benfuip_change_cityid = 0
    registerConfig.value.benfuip_selected_cityid = null
  } else if (mode === 'region_random') {
    registerConfig.value.benfuip_change_cityid = null
    registerConfig.value.benfuip_selected_cityid = null
  } else if (mode === 'specified' && typeof registerConfig.value.benfuip_selected_cityid === 'number') {
    registerConfig.value.benfuip_change_cityid = registerConfig.value.benfuip_selected_cityid
  } else if (mode === 'specified' && !benfuCityCatalog.value.length) {
    refreshBenfuCityCatalog()
  }
})

watch(() => registerConfig.value.benfuip_selected_cityid, (cityid) => {
  if (registerConfig.value.benfuip_city_mode === 'specified' && typeof cityid === 'number') {
    registerConfig.value.benfuip_change_cityid = cityid
  }
})
const profileSettingsSummary = computed(() => summarizeProfilePlan({ profile: batchDefaults.value.post_register_profile }))
const publishSettingsSummary = computed(() => summarizePublishPlan({ publish: batchDefaults.value.post_register_publish }))
const nurtureSettingsSummary = computed(() => summarizeNurturePlan({ nurture: batchDefaults.value.post_register_nurture }))
const resourcePoolAvailableCount = computed(() => (
  workflowMode.value === 'fresh_cloud'
    ? targetSlotOptions.value.length
    : selectableDeviceCount.value
))
const historicalSuccessRateValue = computed(() => {
  let successCount = 0
  let settledCount = 0
  recentTasks.value.forEach((task) => {
    const success = Math.max(Number(task?.success_count || 0), 0)
    const failed = Math.max(Number(task?.failed_count || 0), 0)
    const settled = success + failed
    if (!settled) return
    successCount += success
    settledCount += settled
  })
  if (!settledCount) return null
  return Number(((successCount / settledCount) * 100).toFixed(1))
})
const historicalSuccessRateText = computed(() => historicalSuccessRateValue.value == null ? '--' : `${historicalSuccessRateValue.value}%`)
const recentSuccessTotal = computed(() => recentTasks.value.reduce((total, task) => total + Math.max(Number(task?.success_count || 0), 0), 0))
const todayRegisteredCount = computed(() => {
  const today = new Date().toISOString().slice(0, 10)
  return recentTasks.value.reduce((total, task) => {
    const created = String(task?.created_at || '').slice(0, 10)
    if (created !== today) return total
    return total + Math.max(Number(task?.success_count || 0), 0)
  }, 0)
})
const activeAutomationCount = computed(() => {
  let count = 0
  if (batchRandomIpEnabled.value) count += 1
  if (profileEnabledCount.value) count += 1
  if (batchPublishEnabled.value) count += 1
  if (batchNurtureEnabled.value) count += 1
  return count
})
const batchRandomIpEnabled = computed({
  get: () => !!registerConfig.value.assign_proxy_before_register,
  set: (value) => {
    const nextValue = !!value
    registerConfig.value.assign_proxy_before_register = nextValue
    if (nextValue) {
      if (!String(registerConfig.value.proxy_provider || '').trim()) {
        registerConfig.value.proxy_provider = 'benfuip'
      }
      if (registerConfig.value.proxy_provider === 'benfuip') {
        registerConfig.value.benfuip_live_exchange = true
      }
    }
  }
})
const batchRandomNicknameEnabled = computed({
  get: () => !!batchDefaults.value.post_register_profile.auto_nickname,
  set: (value) => {
    syncBatchProfileField('auto_nickname', !!value)
  }
})
const batchRandomAvatarEnabled = computed({
  get: () => !!batchDefaults.value.post_register_profile.auto_avatar,
  set: (value) => {
    syncBatchProfileField('auto_avatar', !!value)
  }
})
const batchPublishEnabled = computed({
  get: () => !!batchDefaults.value.post_register_publish.enabled,
  set: (value) => {
    syncBatchPlanEnabled('post_register_publish', 'publish', createEmptyPublishPlan, value)
  }
})
const batchNurtureEnabled = computed({
  get: () => !!batchDefaults.value.post_register_nurture.enabled,
  set: (value) => {
    syncBatchPlanEnabled('post_register_nurture', 'nurture', createEmptyNurturePlan, value)
  }
})
const randomIpSummary = computed(() => {
  if (!batchRandomIpEnabled.value) {
    return '不在注册前切换代理，沿用当前网络环境。'
  }
  const cityText = normalizeTextList(registerConfig.value.proxy_target_city).length ? ` · ${proxyCitySummary.value}` : ''
  const exchangeText = registerConfig.value.proxy_provider === 'benfuip' && registerConfig.value.benfuip_live_exchange ? ' · 注册前换线' : ''
  return `${proxyProviderLabel.value} · ${proxyRegionSummary.value}${cityText}${exchangeText}`
})
const batchIdentityModeLabel = computed(() => [
  batchRandomNicknameEnabled.value ? '随机名称' : '固定名称',
  batchRandomAvatarEnabled.value ? '随机头像' : '固定头像',
].join(' / '))
const batchProfileQuickSummary = computed(() => {
  const profile = batchDefaults.value.post_register_profile
  const nicknamePart = batchRandomNicknameEnabled.value
    ? '随机名称'
    : (String(profile.nickname || '').trim() || '固定名称待填写')
  const avatarPart = batchRandomAvatarEnabled.value
    ? '随机头像'
    : (String(profile.avatar_path || '').trim() ? '固定头像' : '固定头像待上传')
  const keywordPart = String(profile.keyword_text || '').trim() || '关键词待补充'
  return `${nicknamePart} · ${avatarPart} · ${keywordPart}`
})
const batchPublishQuickSummary = computed(() => {
  const publish = batchDefaults.value.post_register_publish
  const hasContent = Boolean(
    String(publish.title || '').trim() ||
    String(publish.body || '').trim() ||
    getPublishAssetCount(publish) ||
    normalizeTopicTextList(publish.topics_text).length
  )
  if (!batchPublishEnabled.value) {
    return hasContent ? '当前关闭，已保留笔记模板，后续可在详细设置里继续编辑。' : '关闭'
  }
  return hasContent ? publishSettingsSummary.value : '已开启，待补充标题、正文或素材。'
})
const batchNurtureQuickSummary = computed(() => (
  batchNurtureEnabled.value
    ? nurtureSettingsSummary.value
    : '关闭'
))
const launchEstimatedSuccessCount = computed(() => {
  if (!accountPlans.value.length) return null
  if (historicalSuccessRateValue.value == null) return null
  return Math.round(accountPlans.value.length * (historicalSuccessRateValue.value / 100))
})
const deviceAttemptTimeoutMinutes = computed({
  get: () => Math.max(10, Math.round(Number(registerConfig.value.device_attempt_timeout_seconds || 2100) / 60)),
  set: (value) => {
    registerConfig.value.device_attempt_timeout_seconds = Math.max(600, Math.round(Number(value || 35) * 60))
  }
})
const deviceNoFeedbackTimeoutMinutes = computed({
  get: () => Math.max(3, Math.round(Number(registerConfig.value.device_no_feedback_timeout_seconds || 420) / 60)),
  set: (value) => {
    registerConfig.value.device_no_feedback_timeout_seconds = Math.max(180, Math.round(Number(value || 7) * 60))
  }
})

const smsCatalogHint = computed(() => {
  if (registerConfig.value.sms_platform === 'fivesim') {
    const source = smsCatalog.value?.source === 'live' ? '已拉取 5sim 小红书实时国家/价格目录' : '当前使用内置兜底目录'
    const summary = selectedSmsCountryMeta.value
      ? `当前 ${selectedSmsCountryMeta.value.country_label || selectedSmsCountryMeta.value.country}${selectedSmsCountryMeta.value.best_operator_label ? ` · ${selectedSmsCountryMeta.value.best_operator_label}` : ''}${selectedSmsCountryMeta.value.price ? ` · ${formatSmsPrice(selectedSmsCountryMeta.value.price)}` : ''}`
      : '可直接选择美国 Virtual51，也可以刷新后选择其他国家。'
    return `${source}；${summary}`
  }
  return 'GrizzlySMS 继续使用固定国家集合；如果你后续也想做成动态目录，我可以再一起拉平。'
})
const enrichFailureSummary = (summary, row) => {
  if (!summary && !row?.failure_reason) return null
  const merged = {
    stage: summary?.stage || row?.failure_stage,
    error: summary?.error || row?.failure_reason || row?.error,
    message: summary?.message || row?.failure_message || row?.message,
    updated_at: summary?.updated_at || row?.failure_updated_at || row?.updated_at,
    attempts: row?.attempts,
    max_attempts: row?.max_attempts,
    error_category: row?.error_category || summary?.error_category,
  }
  return {
    ...merged,
    action_hint: getFailureActionHint(merged),
  }
}
const selectedFailureSummary = computed(() => {
  return enrichFailureSummary(stepDrawerSummary.value, selectedDeviceDetail.value)
})

const normalizeError = (error, fallback) => error?.response?.data?.detail || error?.message || fallback
const getWebSocketUrl = (path) => `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}${path}`
const isDeviceSelectable = (row) => row.status === 'online'
const hasProtectedRegisteredAccountMarker = (row) => {
  const text = String(row?.failure_reason || row?.error || row?.message || '').trim()
  if (!text) return false
  return text.includes('已标记为注册成功账号')
    || text.includes('禁止复用注册/清理数据')
    || text.includes('当前云机受保护')
    || text.includes('系统不会再清理/重置小红书')
}
const resolveFailureCategory = (row) => {
  if (hasProtectedRegisteredAccountMarker(row)) return 'protected_registered_account'
  const explicit = String(row?.error_category || row?.failure_category || '').trim()
  if (explicit) return explicit
  const text = String(row?.failure_reason || row?.error || row?.message || '').trim()
  if (!text) return ''
  if (text.includes('没有可用手机号') || text.includes('限流') || text.includes('no_numbers_exhausted')) return 'external_resource'
  if (text.includes('API Key') || text.includes('jshook') || text.includes('缺少')) return 'configuration'
  if (text.includes('长时间没有新的步骤更新')) return 'no_feedback'
  if (text.includes('执行时间过长') || text.includes('流程已运行')) return 'timeout'
  if (text.includes('自动恢复失败')) return 'recovery_failed'
  return 'environment'
}
const getFailureCategoryText = (category) => ({
  protected_registered_account: '成功账号保护',
  environment: '环境异常',
  timeout: '执行超时',
  no_feedback: '无反馈卡住',
  external_resource: '外部资源',
  configuration: '配置问题',
  recovery_failed: '恢复失败',
  unknown: '未分类异常',
}[category] || '异常')
const getFailureCategoryType = (category) => ({
  protected_registered_account: 'warning',
  environment: 'warning',
  timeout: 'warning',
  no_feedback: 'warning',
  external_resource: 'danger',
  configuration: 'danger',
  recovery_failed: 'danger',
  unknown: 'info',
}[category] || 'info')
const getFailureActionHint = (row) => {
  const category = resolveFailureCategory(row)
  if (category === 'protected_registered_account') return '该云机已标记为注册成功账号，系统不会再清理/重置小红书；如需继续资料/养号/发文，请直接补跑后续链路或改用新云机。'
  if (category === 'configuration') return '先修正 API Key / jshook / 设备配置，再补跑。'
  if (category === 'external_resource') return '等接码平台有号或解除限流后，再补跑失败账号。'
  if (category === 'recovery_failed') return '系统已尝试自动恢复但未成功，建议手动检查云机状态后补跑。'
  if (category === 'timeout' || category === 'no_feedback') return '这类通常可通过重置小红书、重启云机后补跑解决。'
  if (category === 'environment') return '优先直接补跑；系统下次会继续先重置小红书并重启云机。'
  return '建议先查看步骤明细，再决定是否补跑。'
}
const formatAttemptText = (row) => {
  const attempts = Number(row?.attempts || 0)
  const maxAttempts = Number(row?.max_attempts || 0)
  if (!attempts && !maxAttempts) return '--'
  if (attempts && maxAttempts) return `${attempts} / ${maxAttempts}`
  return `${attempts || maxAttempts}`
}
const isRetryingDevice = (row) => Boolean(retryingDeviceIds.value?.[row?.device_id])
const formatStageLabel = (stage) => {
  const key = String(stage || '').trim()
  if (!key) return '未知阶段'
  return flowSteps.value.find(item => item.key === key)?.title || key
}

const getTaskStatusType = (status) => ({
  pending: 'info',
  running: 'warning',
  success: 'success',
  completed: 'success',
  failed: 'danger',
  cancelled: 'info'
}[status] || 'info')

const getTaskStatusText = (status) => ({
  pending: '等待中',
  running: '进行中',
  success: '成功',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消'
}[status] || status)

const getTimelineType = (status) => ({
  success: 'success',
  failed: 'danger',
  running: 'primary'
}[status] || 'info')

const getEffectiveProfilePlan = (plan) => mergeEffectivePlan(
  batchDefaults.value.post_register_profile,
  plan?.profile,
  serializeProfilePlan
)

const getEffectiveNurturePlan = (plan) => mergeEffectivePlan(
  batchDefaults.value.post_register_nurture,
  plan?.nurture,
  serializeNurturePlan
)

const getEffectivePublishPlan = (plan) => mergeEffectivePlan(
  batchDefaults.value.post_register_publish,
  plan?.publish,
  serializePublishPlan
)

const summarizeProfilePlan = (plan) => {
  const effective = getEffectiveProfilePlan(plan)
  if (!effective) return '关闭'
  if (effective.skip_avatar) return `${effective.nickname || '自动生成昵称'} / 仅改昵称`
  if (effective.skip_nickname) return `${effective.avatar_path ? '自定义头像' : '自动生成头像'} / 仅改头像`
  return `${effective.nickname || '自动生成昵称'} / ${effective.avatar_path ? '自定义头像' : '自动生成头像'}`
}

const summarizePublishPlan = (plan) => {
  const effective = getEffectivePublishPlan(plan)
  if (!effective) return '关闭'
  const title = effective.title || truncateText(effective.body, 16) || '默认模板'
  const imageCount = (effective.images?.length || 0) + (effective.cover_image ? 1 : 0)
  return `${truncateText(title, 18)} / ${imageCount} 图 / ${(effective.topics?.length || 0)} 话题`
}

const summarizeNurturePlan = (plan) => {
  const effective = getEffectiveNurturePlan(plan)
  if (!effective) return '关闭'
  const searchTasks = Array.isArray(effective.search_tasks) ? effective.search_tasks : []
  const randomKeywordCount = Array.isArray(effective.random_search_keywords) ? effective.random_search_keywords.length : 0
  const taskCount = searchTasks.length
  const users = searchTasks.reduce((total, item) => total + (Array.isArray(item.target_users) ? item.target_users.length : 0), 0)
  if (String(effective.execution_strategy || 'single') === 'mixed_first_session') {
    const targetedLimit = Math.max(Number(effective.targeted_task_limit || 0), 0)
    const targetedTaskCount = Math.min(targetedLimit || 0, searchTasks.length) || 0
    const mixText = searchTasks.length
      ? `主页随机 / 搜索随机 / 指定搜索穿插${targetedTaskCount ? ` · ${targetedTaskCount} 组目标` : ''}`
      : '主页随机起步'
    const randomText = randomKeywordCount ? ` · 随机词池 ${randomKeywordCount} 个` : ''
    const interactionText = effective.browse_only
      ? '指定段只浏览'
      : `${effective.like === false ? '指定段不赞' : '指定段点赞'} · ${effective.collect === false ? '指定段不藏' : '指定段收藏'} · ${effective.follow_author === false ? '指定段不关注' : '指定段关注'}${(effective.comment_pool || []).length ? ' · 指定段评论' : ''}`
    return `${mixText}${randomText} / ${Number(effective.duration_minutes || 10)} 分钟 / ${interactionText}`
  }
  const interactionText = effective.browse_only
    ? (effective.browse_entry_mode === 'home_feed' ? '主页信息流只浏览' : '搜索流只浏览')
    : `${effective.like === false ? '不赞' : '点赞'} · ${effective.collect === false ? '不藏' : '收藏'} · ${effective.follow_author === false ? '不关注' : '关注'}${(effective.comment_pool || []).length ? ' · 评论' : ''}`
  const taskText = effective.browse_only && effective.browse_entry_mode === 'home_feed'
    ? '主页信息流'
    : `${taskCount || 0} 组搜索 / ${users} 用户${randomKeywordCount ? ` / ${randomKeywordCount} 个随机词` : ''}`
  return `${taskText} / ${Number(effective.duration_minutes || 20)} 分钟 / ${interactionText}`
}

const getProfileEditorAvatarStatus = (profile) => {
  if (profile?.auto_avatar) return '自动头像开启时不可上传'
  return getProfileAvatarPreview(profile) ? '已上传头像' : '未上传头像'
}

const getIncompleteNurturePlanLabel = (plan) => {
  const effective = getEffectiveNurturePlan(plan)
  if (!effective) return ''
  if (String(effective.execution_strategy || 'single') === 'mixed_first_session') return ''
  const searchTasks = Array.isArray(effective.search_tasks) ? effective.search_tasks : []
  const randomKeywordCount = Array.isArray(effective.random_search_keywords) ? effective.random_search_keywords.length : 0
  if (effective.browse_only && effective.browse_entry_mode === 'home_feed') return ''
  if (searchTasks.length) return ''
  if (randomKeywordCount) return ''
  return plan?.device_name || plan?.target_index ? `${plan.device_name || `坑位 ${plan.target_index}`}` : '默认养号模板'
}

const validateBatchBeforeSubmit = () => {
  if (workspaceBackendState.value !== 'ready') {
    ElMessage.error('注册后端当前不可用，请先恢复 API 服务后再启动')
    return false
  }
  if (workflowMode.value === 'existing_devices' && deviceSource.value !== 'api') {
    ElMessage.error('当前设备列表不是实时接口数据，已阻止任务启动')
    return false
  }
  if (workflowMode.value === 'existing_devices' && !selectedDevices.value.length) {
    ElMessage.error('请至少选择一台在线设备')
    return false
  }
  if (!accountPlans.value.length) {
    ElMessage.error('请先生成账号清单')
    return false
  }

  const invalidDefaultNurture = getIncompleteNurturePlanLabel({ nurture: batchDefaults.value.post_register_nurture, device_name: '默认养号模板' })
  if (invalidDefaultNurture) {
    ElMessage.error('默认养号模板至少需要一组搜索任务，或改成首轮混合方案 / 主页信息流随机养号')
    return false
  }

  const invalidAccount = accountPlans.value.find((plan) => getIncompleteNurturePlanLabel(plan))
  if (invalidAccount) {
    ElMessage.error(`${getIncompleteNurturePlanLabel(invalidAccount)} 的养号配置至少需要一组搜索任务，或改成首轮混合方案 / 主页信息流随机养号`)
    return false
  }
  return true
}

const syncAccountPlans = () => {
  const previousMap = new Map(accountPlans.value.map(plan => [String(plan.plan_key), plan]))
  const nextPlans = workflowMode.value === 'fresh_cloud'
    ? Array.from({ length: plannedAccountCount.value }, (_, index) => {
        const accountIndex = index + 1
        const selectedSlotCount = selectedTargetIndexes.value.length
        const slotCount = Math.max(selectedSlotCount, 1)
        const targetIndex = selectedSlotCount ? selectedTargetIndexes.value[index % slotCount] : null
        const waveIndex = selectedSlotCount ? Math.floor(index / slotCount) + 1 : 1
        const planKey = `account-${accountIndex}`
        const previous = previousMap.get(planKey)
        if (!previous) {
          return createAccountPlan({ targetIndex, waveIndex, accountIndex, workflowMode: 'fresh_cloud' })
        }
        return {
          ...previous,
          plan_key: planKey,
          account_index: accountIndex,
          wave_index: waveIndex,
          target_index: targetIndex,
          device_id: null,
          device_group_name: '',
          device_name: targetIndex
            ? `备份坑位 ${targetIndex} · 第 ${waveIndex} 波 · 账号 ${accountIndex}`
            : `自动空闲坑位 · 账号 ${accountIndex}`,
          profile: {
            ...createEmptyProfilePlan(),
            ...(previous.profile || {})
          },
          nurture: {
            ...createEmptyNurturePlan(),
            ...(previous.nurture || {})
          },
          publish: {
            ...createEmptyPublishPlan(),
            ...(previous.publish || {})
          }
        }
      })
    : selectedDevices.value.map((device) => {
        const planKey = `device-${device.id}`
        const previous = previousMap.get(planKey)
        if (!previous) {
          return createAccountPlan({ device, workflowMode: 'existing_devices' })
        }
        return {
          ...previous,
          plan_key: planKey,
          target_index: null,
          device_id: device.id,
          device_group_name: device.group_name || '',
          device_name: device.device_name,
          profile: {
            ...createEmptyProfilePlan(),
            ...(previous.profile || {})
          },
          nurture: {
            ...createEmptyNurturePlan(),
            ...(previous.nurture || {})
          },
          publish: {
            ...createEmptyPublishPlan(),
            ...(previous.publish || {})
          }
        }
      })
  if (workflowMode.value === 'fresh_cloud') {
    projectAccountCount.value = Math.max(1, Number(projectAccountCount.value || 1))
    const recommendedAccountPlanViewMode = getRecommendedAccountPlanViewMode(nextPlans.length)
    if (!accountPlanViewMode.value || (recommendedAccountPlanViewMode === 'all' && accountPlanViewMode.value !== 'all')) {
      accountPlanViewMode.value = recommendedAccountPlanViewMode
    }
    normalizeFreshCloudConcurrencyConfig()
  }
  accountPlans.value = nextPlans
}

const handleWorkflowModeChange = (value) => {
  workflowMode.value = value
  if (workflowMode.value === 'fresh_cloud') {
    selectedDevices.value = []
    freshCloudConfig.value.target_indexes = [...selectedTargetIndexes.value]
    projectAccountCount.value = Math.max(1, Number(projectAccountCount.value || 1))
    accountPlanViewMode.value = getRecommendedAccountPlanViewMode(plannedAccountCount.value)
  } else {
    selectedTargetIndexes.value = []
  }
  syncAccountPlans()
}

const handleTargetIndexesChange = (values) => {
  const nextTargets = []
  ;[...values].forEach((item) => {
    const target = Number(item)
    if (!target || isTargetSlotUnavailable(target) || nextTargets.includes(target)) return
    nextTargets.push(target)
  })
  selectedTargetIndexes.value = nextTargets
  freshCloudConfig.value.target_indexes = [...selectedTargetIndexes.value]
  if (workflowMode.value === 'fresh_cloud') {
    projectAccountCount.value = Math.max(1, Number(projectAccountCount.value || 1))
  }
  syncAccountPlans()
}

const applyBatchScalePreset = (count) => {
  const normalized = Math.max(1, Number(count || 1))
  projectAccountCount.value = normalized
  syncAccountPlans()
}

const handleProjectAccountCountChange = (value) => {
  const normalized = Math.max(1, Number(value || 1))
  projectAccountCount.value = normalized
  syncAccountPlans()
}

const triggerAccountImport = () => {
  accountImportInputRef.value?.click?.()
}

const applyImportedAccountRecords = (records, fileName) => {
  const sourceCount = records.length
  const previousPlanCount = accountPlans.value.length
  if (workflowMode.value === 'fresh_cloud') {
    const slotCount = Math.max(selectedTargetIndexes.value.length || sourceCount || 0, 1)
    projectAccountCount.value = Math.max(1, Math.ceil(sourceCount / slotCount))
    syncAccountPlans()
  } else if (!accountPlans.value.length) {
    throw new Error('请先在上一步选择设备，再导入账号清单')
  }

  const nextPlans = [...accountPlans.value]
  const applyCount = Math.min(nextPlans.length, sourceCount)
  for (let index = 0; index < applyCount; index += 1) {
    nextPlans[index] = applyImportedAccountRecord(nextPlans[index], records[index])
  }
  accountPlans.value = nextPlans
  if (workflowMode.value === 'fresh_cloud') {
    accountPlanViewMode.value = getRecommendedAccountPlanViewMode(accountPlans.value.length)
  }

  const truncatedCount = Math.max(sourceCount - applyCount, 0)
  accountImportSummary.value = {
    file_name: fileName,
    source_count: sourceCount,
    applied_count: applyCount,
    truncated_count: truncatedCount,
    expanded_count: workflowMode.value === 'fresh_cloud' ? Math.max(accountPlans.value.length - previousPlanCount, 0) : 0,
    result_account_count: accountPlans.value.length,
    imported_at: new Date().toISOString()
  }

  if (truncatedCount > 0) {
    ElMessage.warning(`已导入 ${applyCount} 个账号计划，超出的 ${truncatedCount} 行因为当前可用目标不足未套用`)
    return
  }
  ElMessage.success(`已从 ${fileName} 导入 ${applyCount} 个账号计划`)
}

const handleAccountImportChange = async (event) => {
  const file = event?.target?.files?.[0]
  if (!file) return
  try {
    importingAccountFile.value = true
    const records = await parseImportedAccountFile(file)
    if (!records.length) {
      throw new Error('文件里没有可用账号行')
    }
    applyImportedAccountRecords(records, file.name)
  } catch (error) {
    ElMessage.error(`导入账号清单失败: ${normalizeError(error, '请检查模板字段')}`)
  } finally {
    importingAccountFile.value = false
    if (event?.target) event.target.value = ''
  }
}

const openImportSettings = () => {
  openSettingsPanel('import')
}

const syncWorkspace = async () => {
  if (refreshingWorkspace.value) return
  refreshingWorkspace.value = true
  try {
    const results = await Promise.allSettled([
      axios.post('/api/v1/slots/sync').catch(() => null),
      loadDevices(),
      loadRegisterFlow(),
      loadBatchBootstrap(),
      loadRecentBatchTasks(),
    ])
    const failedCount = results.filter((item) => item.status === 'rejected').length
    if (failedCount === results.length) {
      ElMessage.warning('已尝试同步，但当前服务没有返回最新数据')
      return
    }
    if (failedCount > 0) {
      ElMessage.warning('基础数据已部分同步，仍有少量接口未响应')
      return
    }
    ElMessage.success('批量注册数据已同步')
  } finally {
    refreshingWorkspace.value = false
  }
}

watch(
  () => route.query.tab,
  (tab) => {
    if (typeof tab === 'string' && tab.trim()) {
      settingsPanelTab.value = tab.trim()
    }
  },
  { immediate: true }
)

const resetFreshCloudConfig = () => {
  const bootstrapFreshCloud = batchBootstrap.value?.fresh_cloud || {}
  freshCloudConfig.value = {
    ...createFreshCloudConfig(targetSlotOptions.value),
    ...bootstrapFreshCloud,
    target_indexes: [...selectedTargetIndexes.value],
  }
  ElMessage.success('已恢复导入默认设置')
}

const uploadRegisterAsset = async (file, kind) => {
  const formData = new FormData()
  formData.append('kind', kind)
  formData.append('file', file)
  const response = await axios.post('/api/v1/batch/register/assets/upload', formData, {
    headers: {
      'Content-Type': 'multipart/form-data'
    }
  })
  return normalizeUploadedAsset(response.data?.data)
}

const handlePublishAssetUpload = async (option, publish, assetType = 'image') => {
  try {
    const asset = await uploadRegisterAsset(option.file, assetType === 'cover' ? 'note-cover' : 'note-image')
    if (!asset) throw new Error('素材上传结果为空')
    if (assetType === 'cover') {
      publish.cover_asset = asset
      publish.cover_image = ''
    } else {
      publish.image_assets = dedupeUploadedAssets([...(publish.image_assets || []), asset]).slice(0, 9)
    }
    autoEnablePublish(publish)
    option.onSuccess?.(asset)
  } catch (error) {
    option.onError?.(error)
    ElMessage.error(`上传图片失败: ${normalizeError(error, '请稍后重试')}`)
  }
}

const removeCoverAsset = (publish) => {
  publish.cover_asset = null
  publish.cover_image = ''
}

const removePublishImageAsset = (publish, index) => {
  publish.image_assets = (publish.image_assets || []).filter((_, currentIndex) => currentIndex !== index)
}

const handleUnifiedPublishAssetUpload = async (option, publish) => {
  const shouldUseCoverSlot = !publish?.cover_asset && !String(publish?.cover_image || '').trim()
  await handlePublishAssetUpload(option, publish, shouldUseCoverSlot ? 'cover' : 'image')
}

const setPublishImageAsCover = (publish, index) => {
  if (!publish || !Array.isArray(publish.image_assets)) return
  const nextImages = [...publish.image_assets]
  const nextCover = nextImages[index]
  if (!nextCover) return
  const previousCover = publish.cover_asset
  nextImages.splice(index, 1)
  publish.cover_asset = nextCover
  publish.cover_image = ''
  publish.image_assets = dedupeUploadedAssets([
    ...(previousCover ? [previousCover] : []),
    ...nextImages
  ]).slice(0, 9)
  autoEnablePublish(publish)
}

const removePublishMediaEntry = (publish, item) => {
  if (!publish || !item) return
  if (item.role === 'cover') {
    removeCoverAsset(publish)
    return
  }
  removePublishImageAsset(publish, item.index)
}

const requestPersonaPreview = async ({
  count,
  gender,
  ageRange,
  keywordText,
  excludeAvatarKeys = [],
  excludeNicknames = []
}) => {
  const response = await axios.post('/api/v1/batch/register/persona-preview', {
    count,
    gender,
    age_range: ageRange,
    keyword_text: keywordText,
    exclude_avatar_keys: excludeAvatarKeys,
    exclude_nicknames: excludeNicknames,
  })
  return response.data?.data?.items || []
}

const requestPersonaPreviewBatch = async ({
  count,
  gender,
  ageRange,
  keywordText,
  excludeAvatarKeys = [],
  excludeNicknames = []
}) => {
  const items = []
  let remaining = Math.max(Number(count || 0), 0)
  let excludedAvatarKeys = Array.from(new Set(excludeAvatarKeys.map(item => String(item || '').trim()).filter(Boolean)))
  const excludedNicknames = new Set(excludeNicknames.map(item => String(item || '').trim()).filter(Boolean))
  while (remaining > 0) {
    const chunkCount = Math.min(50, remaining)
    const chunk = await requestPersonaPreview({
      count: chunkCount,
      gender,
      ageRange,
      keywordText,
      excludeAvatarKeys: excludedAvatarKeys,
      excludeNicknames: Array.from(excludedNicknames),
    })
    items.push(...chunk)
    excludedAvatarKeys = Array.from(new Set([
      ...excludedAvatarKeys,
      ...chunk.map(item => String(item?.avatar_meta?.avatar_key || '').trim()).filter(Boolean)
    ]))
    chunk
      .map(item => String(item?.nickname || '').trim())
      .filter(Boolean)
      .forEach(item => excludedNicknames.add(item))
    remaining -= chunk.length
    if (chunk.length < chunkCount) {
      throw new Error(`人设生成数量不足，期望 ${count} 个，实际返回 ${items.length} 个`)
    }
  }
  return items
}

const generatePersonaPreviewForAccounts = async () => {
  if (!accountPlans.value.length) {
    ElMessage.warning('请先生成账号清单')
    return
  }
  try {
    personaPreviewLoading.value = true
    const profileDefaults = batchDefaults.value.post_register_profile
    const personas = await requestPersonaPreviewBatch({
      count: accountPlans.value.length,
      gender: profileDefaults.gender,
      ageRange: profileDefaults.age_range,
      keywordText: profileDefaults.keyword_text,
      excludeAvatarKeys: collectExistingAvatarKeys(accountPlans.value),
      excludeNicknames: collectExistingNicknames(accountPlans.value),
    })
    accountPlans.value = accountPlans.value.map((plan, index) => ({
      ...plan,
      profile: applyPersonaToProfile(plan.profile, personas[index]),
    }))
    ElMessage.success(`已为 ${personas.length} 个账号生成不重复昵称和头像预览`)
  } catch (error) {
    ElMessage.error(`生成人设预览失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    personaPreviewLoading.value = false
  }
}

const generatePersonaPreviewForPlan = async (plan) => {
  const planKey = String(plan?.plan_key || '')
  if (!planKey) return
  try {
    personaPlanLoadingMap.value = { ...personaPlanLoadingMap.value, [planKey]: true }
    const effective = {
      ...batchDefaults.value.post_register_profile,
      ...(plan.profile || {}),
    }
    const [persona] = await requestPersonaPreview({
      count: 1,
      gender: effective.gender,
      ageRange: effective.age_range,
      keywordText: effective.keyword_text,
      excludeAvatarKeys: collectExistingAvatarKeys(accountPlans.value),
      excludeNicknames: collectExistingNicknames(accountPlans.value),
    })
    accountPlans.value = accountPlans.value.map((item) => (
      item.plan_key === planKey
        ? { ...item, profile: applyPersonaToProfile(item.profile, persona) }
        : item
    ))
    ElMessage.success(`已为 ${plan.device_name} 更新人设预览`)
  } catch (error) {
    ElMessage.error(`重生成人设失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    const next = { ...personaPlanLoadingMap.value }
    delete next[planKey]
    personaPlanLoadingMap.value = next
  }
}

const applyDefaultProfileToPlan = (plan, { silent = false } = {}) => {
  const defaultPayload = serializeProfilePlan(batchDefaults.value.post_register_profile)
  if (!defaultPayload) {
    if (!silent) ElMessage.warning('请先填写默认昵称/头像模板')
    return false
  }
  plan.profile = {
    ...plan.profile,
    ...clonePlan(batchDefaults.value.post_register_profile),
    enabled: true
  }
  if (!silent) ElMessage.success(`已为 ${getPlanDisplayTitle(plan)} 套用默认资料模板`)
  return true
}

const applyDefaultPublishToPlan = (plan, { silent = false } = {}) => {
  const defaultPayload = serializePublishPlan(batchDefaults.value.post_register_publish)
  if (!defaultPayload) {
    if (!silent) ElMessage.warning('请先填写默认发文模板')
    return false
  }
  plan.publish = {
    ...plan.publish,
    ...clonePlan(batchDefaults.value.post_register_publish),
    enabled: true
  }
  if (!silent) ElMessage.success(`已为 ${getPlanDisplayTitle(plan)} 套用默认发文模板`)
  return true
}

const applyDefaultNurtureToPlan = (plan, { silent = false } = {}) => {
  const defaultPayload = serializeNurturePlan(batchDefaults.value.post_register_nurture)
  if (!defaultPayload) {
    if (!silent) ElMessage.warning('请先填写默认养号模板')
    return false
  }
  plan.nurture = {
    ...plan.nurture,
    ...clonePlan(batchDefaults.value.post_register_nurture),
    enabled: true
  }
  if (!silent) ElMessage.success(`已为 ${getPlanDisplayTitle(plan)} 套用默认养号模板`)
  return true
}

const applyDefaultAllToPlan = (plan) => {
  if (!plan) return
  const appliedCount = [
    applyDefaultProfileToPlan(plan, { silent: true }),
    applyDefaultPublishToPlan(plan, { silent: true }),
    applyDefaultNurtureToPlan(plan, { silent: true }),
  ].filter(Boolean).length
  if (!appliedCount) {
    ElMessage.warning('默认资料、发文和养号模板都还没有可套用内容')
    return
  }
  ElMessage.success(`已为 ${getPlanDisplayTitle(plan)} 套用 ${appliedCount} 项默认模板`)
}

const resetPlanSection = (plan, section) => {
  if (!plan) return
  if (section === 'profile') {
    plan.profile = createEmptyProfilePlan()
    return
  }
  if (section === 'publish') {
    plan.publish = createEmptyPublishPlan()
    return
  }
  if (section === 'nurture') {
    plan.nurture = createEmptyNurturePlan()
  }
}

const confirmResetPlanSection = async (plan, section) => {
  if (!plan) return
  const sectionLabel = {
    profile: '资料设置',
    publish: '首发笔记',
    nurture: '首轮养号',
  }[section] || '当前设置'
  try {
    await ElMessageBox.confirm(
      `确认清空“${getPlanDisplayTitle(plan)}”的${sectionLabel}吗？`,
      '清空当前账号配置',
      {
        type: 'warning',
        confirmButtonText: '确认清空',
        cancelButtonText: '取消',
      }
    )
    resetPlanSection(plan, section)
    ElMessage.success(`已清空 ${getPlanDisplayTitle(plan)} 的${sectionLabel}`)
  } catch (error) {
    // ignore cancel
  }
}

const confirmResetEntirePlan = async (plan) => {
  if (!plan) return
  try {
    await ElMessageBox.confirm(
      `确认清空“${getPlanDisplayTitle(plan)}”的资料、发文和养号配置吗？`,
      '清空当前账号全部设置',
      {
        type: 'warning',
        confirmButtonText: '确认清空',
        cancelButtonText: '取消',
      }
    )
    resetPlanSection(plan, 'profile')
    resetPlanSection(plan, 'publish')
    resetPlanSection(plan, 'nurture')
    ElMessage.success(`已清空 ${getPlanDisplayTitle(plan)} 的整号配置`)
  } catch (error) {
    // ignore cancel
  }
}

const applyDefaultProfileToAccounts = () => {
  const applied = accountPlans.value.some((plan) => applyDefaultProfileToPlan(plan, { silent: true }))
  if (!applied) {
    ElMessage.warning('请先填写默认昵称/头像模板')
    return
  }
  ElMessage.success('已把默认资料模板套用到全部账号')
}

const applyDefaultPublishToAccounts = () => {
  const applied = accountPlans.value.some((plan) => applyDefaultPublishToPlan(plan, { silent: true }))
  if (!applied) {
    ElMessage.warning('请先填写默认发文模板')
    return
  }
  ElMessage.success('已把默认发文模板套用到全部账号')
}

const applyDefaultNurtureToAccounts = () => {
  const applied = accountPlans.value.some((plan) => applyDefaultNurtureToPlan(plan, { silent: true }))
  if (!applied) {
    ElMessage.warning('请先填写默认养号模板')
    return
  }
  ElMessage.success('已把默认养号模板套用到全部账号')
}

const buildDefaultsPayload = () => {
  const payload = {}
  const profile = serializeProfilePlan(batchDefaults.value.post_register_profile)
  const nurture = serializeNurturePlan(batchDefaults.value.post_register_nurture)
  const publish = serializePublishPlan(batchDefaults.value.post_register_publish)
  if (profile) payload.post_register_profile = profile
  if (nurture) payload.post_register_nurture = nurture
  if (publish) payload.post_register_publish = publish
  return payload
}

const buildAccountsPayload = () => accountPlans.value.map((plan) => {
  const categoryLabel = getPlanPrimaryCategory(plan)
  const categoryTags = getPlanCategoryTags(plan)
  const payload = {
    plan_key: plan.plan_key,
    account_index: plan.account_index,
    wave_index: plan.wave_index,
    device_id: plan.device_id,
    device_name: plan.device_name,
    target_index: plan.target_index,
    category_mode: registerCategoryMode.value,
    category_label: categoryLabel,
    category_tags: categoryTags,
  }
  if (registerCategoryMode.value === 'custom' && registerCustomCategories.value.length) {
    payload.custom_categories = normalizeCategoryValues(registerCustomCategories.value)
  }
  const profile = serializeProfilePlan(plan.profile)
  const nurture = serializeNurturePlan(plan.nurture)
  const publish = serializePublishPlan(plan.publish)
  if (profile) payload.profile = profile
  if (nurture) payload.nurture = nurture
  if (publish) payload.publish = publish
  return payload
})

const buildFreshCloudPayload = () => {
  if (workflowMode.value !== 'fresh_cloud') return undefined
  const payload = {
    ...freshCloudConfig.value,
    fresh_cloud_mode: 'existing_backup_slot',
    target_indexes: [...selectedTargetIndexes.value]
  }
  Object.keys(payload).forEach((key) => {
    const value = payload[key]
    if (value === '' || value === null || value === undefined) {
      delete payload[key]
    }
  })
  return payload
}

const clearMonitoring = () => {
  if (statusTimer) {
    window.clearInterval(statusTimer)
    statusTimer = null
  }
  if (heartbeatTimer) {
    window.clearInterval(heartbeatTimer)
    heartbeatTimer = null
  }
  if (ws) {
    ws.close()
    ws = null
  }
}

const resolveSmsCatalogCountry = (provider, preferredCountry = '') => {
  const items = smsCatalog.value?.items || []
  const preferred = String(preferredCountry || '').trim()
  if (preferred && items.some((item) => item.country === preferred)) {
    return preferred
  }
  if (provider === 'fivesim') {
    const usOption = items.find((item) => item.country === 'unitedstates')
    if (usOption) return usOption.country
  }
  return items[0]?.country || (provider === 'fivesim' ? 'unitedstates' : 'portugal')
}

const syncSmsOperatorSelection = () => {
  if (registerConfig.value.sms_platform !== 'fivesim') {
    registerConfig.value.sms_operator = 'any'
    return
  }
  const options = smsOperatorOptions.value
  if (!options.length) {
    registerConfig.value.sms_operator = 'any'
    return
  }
  if (options.some((item) => item.value === registerConfig.value.sms_operator)) {
    return
  }
  const recommended = options.find((item) => item.raw?.is_recommended)
  registerConfig.value.sms_operator = recommended?.value || selectedSmsCountryMeta.value?.best_operator || options[0].value
}

const loadSmsCatalog = async (provider = registerConfig.value.sms_platform, forceRefresh = false) => {
  smsCatalogLoading.value = true
  try {
    const response = await axios.get('/api/v1/batch/register/sms-catalog', {
      params: {
        provider,
        refresh: forceRefresh,
      },
    })
    smsCatalog.value = response.data?.data?.items?.length ? response.data.data : cloneSmsCatalog(provider)
  } catch (error) {
    smsCatalog.value = cloneSmsCatalog(provider)
    if (forceRefresh) {
      ElMessage.warning(`刷新接码国家目录失败，已回退内置列表：${normalizeError(error, '请稍后重试')}`)
    }
  } finally {
    registerConfig.value.sms_country = resolveSmsCatalogCountry(provider, registerConfig.value.sms_country)
    syncSmsOperatorSelection()
    smsCatalogLoading.value = false
  }
}

const refreshBenfuCityCatalog = async () => {
  benfuCityCatalogLoading.value = true
  try {
    const response = await axios.post('/api/v1/benfuip/city-catalog/refresh', {
      api_base_url: registerConfig.value.benfuip_api_base_url || undefined,
      userid: registerConfig.value.benfuip_userid || undefined,
      apikey: registerConfig.value.benfuip_apikey || undefined,
      proxy_type: registerConfig.value.benfuip_proxy_type || 'socks5',
    })
    const items = response.data?.data?.items || []
    benfuCityCatalog.value = normalizeBenfuCityCatalog(items)
    ElMessage.success(`已刷新奔富城市库，共 ${benfuCityCatalog.value.length} 个城市`)
  } catch (error) {
    console.error('刷新奔富城市库失败', error)
    ElMessage.error(error?.response?.data?.detail || error?.message || '刷新奔富城市库失败')
  } finally {
    benfuCityCatalogLoading.value = false
  }
}

const loadRegisterFlow = async () => {
  try {
    const response = await axios.get('/api/v1/batch/register/flow')
    flowSteps.value = response.data?.data?.length ? response.data.data : fallbackFlowSteps
    registerApiReady.value = true
  } catch (error) {
    flowSteps.value = fallbackFlowSteps
    registerApiReady.value = false
  }
}

const applyWorkspaceSettingsPayload = (payload = {}) => {
  if (payload?.register_config && typeof payload.register_config === 'object') {
    registerConfig.value = sanitizeRegisterConfig({
      ...registerConfig.value,
      ...clonePlan(payload.register_config),
    })
  }

  if (payload?.batch_defaults && typeof payload.batch_defaults === 'object') {
    const savedDefaultNurture = payload.batch_defaults.post_register_nurture
    batchDefaults.value = {
      post_register_profile: normalizePersistedProfilePlan(payload.batch_defaults.post_register_profile),
      post_register_nurture: normalizePersistedNurturePlan(
        savedDefaultNurture && Object.keys(savedDefaultNurture).length
          ? savedDefaultNurture
          : createRecommendedFirstNurturePlan()
      ),
      post_register_publish: normalizePersistedPublishPlan(payload.batch_defaults.post_register_publish),
    }
  }

  if (payload?.fresh_cloud && typeof payload.fresh_cloud === 'object') {
    const savedTargets = Array.isArray(payload.fresh_cloud.target_indexes)
      ? payload.fresh_cloud.target_indexes.map(item => Number(item)).filter(item => Number.isFinite(item) && item > 0)
      : []
    if (savedTargets.length) {
      selectedTargetIndexes.value = [...savedTargets]
    }
    freshCloudConfig.value = {
      ...freshCloudConfig.value,
      ...clonePlan(payload.fresh_cloud),
      target_indexes: [...selectedTargetIndexes.value],
    }
    projectAccountCount.value = Math.max(1, Number(projectAccountCount.value || 1))
  }

  normalizeFreshCloudConcurrencyConfig()

  lastSavedSettingsAt.value = String(payload?.saved_at || '').trim()
}

const saveWorkspaceSettings = () => {
  const storage = getBatchRegisterStorage()
  if (!storage) {
    ElMessage.error('当前环境不支持保存设置')
    return
  }
  const payload = {
    saved_at: new Date().toISOString(),
    register_config: clonePlan(registerConfig.value),
    batch_defaults: clonePlan(batchDefaults.value),
    fresh_cloud: {
      ...clonePlan(freshCloudConfig.value),
      fresh_cloud_mode: 'existing_backup_slot',
      target_indexes: [...selectedTargetIndexes.value],
    },
  }
  try {
    storage.setItem(BATCH_REGISTER_SETTINGS_STORAGE_KEY, JSON.stringify(payload))
    lastSavedSettingsAt.value = payload.saved_at
    ElMessage.success('已保存当前注册设置，下次进入会自动沿用')
  } catch (error) {
    ElMessage.error('保存设置失败，请检查浏览器存储权限')
  }
}

const restoreSavedWorkspaceSettings = async ({ silent = false } = {}) => {
  const payload = readSavedWorkspaceSettings()
  if (!payload) {
    if (!silent) {
      ElMessage.warning('还没有保存过注册设置')
    }
    return false
  }
  applyWorkspaceSettingsPayload(payload)
  await loadSmsCatalog(registerConfig.value.sms_platform)
  syncAccountPlans()
  if (!silent) {
    ElMessage.success('已恢复上次保存的设置')
  }
  return true
}

const applyResetWorkspaceSettings = async ({ silent = true } = {}) => {
  const restored = await restoreSavedWorkspaceSettings({ silent: true })
  if (!restored) {
    lastSavedSettingsAt.value = ''
  }
  if (!silent) {
    ElMessage.success(restored ? '已恢复保存设置' : '已恢复系统默认设置')
  }
}

const buildCaptchaAiSettingsPayload = () => ({
  captcha_ai_url: registerConfig.value.captcha_ai_url,
  captcha_ai_api_key: registerConfig.value.captcha_ai_api_key,
  captcha_ai_timeout_seconds: registerConfig.value.captcha_ai_timeout_seconds,
  captcha_ai_prefer: registerConfig.value.captcha_ai_prefer,
  captcha_upstream_base_url: registerConfig.value.captcha_upstream_base_url,
  captcha_upstream_api_key: registerConfig.value.captcha_upstream_api_key,
  captcha_upstream_model: registerConfig.value.captcha_upstream_model,
  captcha_upstream_model_candidates: registerConfig.value.captcha_upstream_model_candidates,
  captcha_upstream_attempts: registerConfig.value.captcha_upstream_attempts,
})

const saveCaptchaAiSettings = async () => {
  captchaAiSaveLoading.value = true
  try {
    const response = await axios.post('/api/v1/batch/register/captcha-ai/settings', buildCaptchaAiSettingsPayload())
    const data = response.data?.data || {}
    registerConfig.value = sanitizeRegisterConfig({
      ...registerConfig.value,
      ...data,
    })
    if (batchBootstrap.value?.captcha) {
      batchBootstrap.value.captcha = {
        ...batchBootstrap.value.captcha,
        ...data,
      }
    }
    ElMessage.success(response.data?.message || 'AI 配置已保存')
  } catch (error) {
    ElMessage.error(`保存 AI 配置失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    captchaAiSaveLoading.value = false
  }
}

const testCaptchaAiSettings = async () => {
  captchaAiTestLoading.value = true
  captchaAiTestResult.value = null
  try {
    const response = await axios.post('/api/v1/batch/register/captcha-ai/test', buildCaptchaAiSettingsPayload())
    const upstream = response.data?.data?.upstream || {}
    captchaAiTestResult.value = {
      success: !!response.data?.success,
      message: response.data?.message || (response.data?.success ? 'AI 配置可用' : 'AI 配置不可用'),
      model: upstream.model || registerConfig.value.captcha_upstream_model,
      detail: upstream.message || upstream.error || '',
    }
    if (response.data?.success) {
      ElMessage.success(captchaAiTestResult.value.message)
    } else {
      ElMessage.error(captchaAiTestResult.value.detail || captchaAiTestResult.value.message)
    }
  } catch (error) {
    const detail = normalizeError(error, '请稍后重试')
    captchaAiTestResult.value = {
      success: false,
      message: 'AI 配置不可用',
      model: registerConfig.value.captcha_upstream_model,
      detail,
    }
    ElMessage.error(`测试 AI 配置失败: ${detail}`)
  } finally {
    captchaAiTestLoading.value = false
  }
}

const loadBatchBootstrap = async () => {
  try {
    const response = await axios.get('/api/v1/batch/register/bootstrap')
    const data = response.data?.data || {}
    batchBootstrap.value = data
    workflowMode.value = data.workflow_mode || 'fresh_cloud'
    targetSlotOptions.value = data?.fresh_cloud?.target_slot_options?.length ? data.fresh_cloud.target_slot_options : targetSlotOptions.value
    const bootstrapFreshCloud = data?.fresh_cloud || {}
    freshCloudConfig.value = {
      ...createFreshCloudConfig(targetSlotOptions.value),
      ...bootstrapFreshCloud,
    }
    if (!registerConfig.value.jshook_command && data?.captcha?.jshook_command) {
      registerConfig.value.jshook_command = data.captcha.jshook_command
    }
    if (!registerConfig.value.jshook_url && data?.captcha?.jshook_url) {
      registerConfig.value.jshook_url = data.captcha.jshook_url
    }
    if (data?.captcha?.captcha_solver) {
      registerConfig.value.captcha_solver = data.captcha.captcha_solver
    }
    if ((!registerConfig.value.captcha_ai_url || registerConfig.value.captcha_ai_url === 'http://127.0.0.1:18081/solve') && data?.captcha?.captcha_ai_url) {
      registerConfig.value.captcha_ai_url = data.captcha.captcha_ai_url
    }
    if (!registerConfig.value.captcha_ai_api_key && data?.captcha?.captcha_ai_api_key) {
      registerConfig.value.captcha_ai_api_key = data.captcha.captcha_ai_api_key
    }
    if (typeof data?.captcha?.captcha_ai_timeout_seconds === 'number') {
      registerConfig.value.captcha_ai_timeout_seconds = data.captcha.captcha_ai_timeout_seconds
    }
    if (typeof data?.captcha?.captcha_ai_prefer === 'boolean') {
      registerConfig.value.captcha_ai_prefer = data.captcha.captcha_ai_prefer
    }
    if (!registerConfig.value.captcha_upstream_base_url && data?.captcha?.captcha_upstream_base_url) {
      registerConfig.value.captcha_upstream_base_url = data.captcha.captcha_upstream_base_url
    }
    if (!registerConfig.value.captcha_upstream_api_key && data?.captcha?.captcha_upstream_api_key) {
      registerConfig.value.captcha_upstream_api_key = data.captcha.captcha_upstream_api_key
    }
    if (data?.captcha?.captcha_upstream_model) {
      registerConfig.value.captcha_upstream_model = data.captcha.captcha_upstream_model
    }
    if (data?.captcha?.captcha_upstream_model_candidates) {
      registerConfig.value.captcha_upstream_model_candidates = data.captcha.captcha_upstream_model_candidates
    }
    if (typeof data?.captcha?.captcha_upstream_attempts === 'number') {
      registerConfig.value.captcha_upstream_attempts = data.captcha.captcha_upstream_attempts
    }
    if (data?.proxy) {
    if (typeof data.proxy.assign_proxy_before_register === 'boolean') {
      registerConfig.value.assign_proxy_before_register = data.proxy.assign_proxy_before_register
    }
    if (data.proxy.proxy_provider) {
      registerConfig.value.proxy_provider = data.proxy.proxy_provider
      }
    if (Array.isArray(data.proxy.proxy_target_region) && data.proxy.proxy_target_region.length) {
      registerConfig.value.proxy_target_region = [...data.proxy.proxy_target_region]
    }
    if (Array.isArray(data.proxy.proxy_target_city)) {
      registerConfig.value.proxy_target_city = [...data.proxy.proxy_target_city]
    }
    if (typeof data.proxy.proxy_exclude_historical_used_ips === 'boolean') {
      registerConfig.value.proxy_exclude_historical_used_ips = data.proxy.proxy_exclude_historical_used_ips
    }
    if (Array.isArray(data.proxy.canghaiip_bandwidth_priority) && data.proxy.canghaiip_bandwidth_priority.length) {
      registerConfig.value.canghaiip_bandwidth_priority = [...data.proxy.canghaiip_bandwidth_priority]
    }
    if (typeof data.proxy.benfuip_api_base_url === 'string' && data.proxy.benfuip_api_base_url) {
      registerConfig.value.benfuip_api_base_url = data.proxy.benfuip_api_base_url
    }
    if (typeof data.proxy.benfuip_userid === 'string' && data.proxy.benfuip_userid) {
      registerConfig.value.benfuip_userid = data.proxy.benfuip_userid
    }
    if (typeof data.proxy.benfuip_apikey === 'string' && data.proxy.benfuip_apikey) {
      registerConfig.value.benfuip_apikey = data.proxy.benfuip_apikey
    }
    if (typeof data.proxy.benfuip_proxy_type === 'string' && data.proxy.benfuip_proxy_type) {
      registerConfig.value.benfuip_proxy_type = data.proxy.benfuip_proxy_type
    }
    if (Array.isArray(data.proxy.benfuip_ipids)) {
      registerConfig.value.benfuip_ipids = [...data.proxy.benfuip_ipids]
    }
    if (typeof data.proxy.benfuip_live_exchange === 'boolean') {
      registerConfig.value.benfuip_live_exchange = data.proxy.benfuip_live_exchange
    }
    if (typeof data.proxy.benfuip_change_cityid === 'number') {
      registerConfig.value.benfuip_change_cityid = data.proxy.benfuip_change_cityid
      registerConfig.value.benfuip_city_mode = data.proxy.benfuip_change_cityid === 0 ? 'random' : 'specified'
      registerConfig.value.benfuip_selected_cityid = data.proxy.benfuip_change_cityid > 0 ? data.proxy.benfuip_change_cityid : null
    }
      if (typeof data.proxy.proxy_selection_attempts === 'number') {
        registerConfig.value.proxy_selection_attempts = data.proxy.proxy_selection_attempts
      }
      if (typeof data.proxy.proxy_speedtest_retry_limit === 'number') {
        registerConfig.value.proxy_speedtest_retry_limit = data.proxy.proxy_speedtest_retry_limit
      }
    }
    if (data?.recovery) {
      if (typeof data.recovery.retry_times === 'number') {
        registerConfig.value.retry_times = data.recovery.retry_times
      }
      if (typeof data.recovery.device_attempt_timeout_seconds === 'number') {
        registerConfig.value.device_attempt_timeout_seconds = data.recovery.device_attempt_timeout_seconds
      }
      if (typeof data.recovery.device_no_feedback_timeout_seconds === 'number') {
        registerConfig.value.device_no_feedback_timeout_seconds = data.recovery.device_no_feedback_timeout_seconds
      }
      if (typeof data.recovery.device_watchdog_poll_seconds === 'number') {
        registerConfig.value.device_watchdog_poll_seconds = data.recovery.device_watchdog_poll_seconds
      }
    }
    const savedWorkspaceSettings = readSavedWorkspaceSettings()
    if (savedWorkspaceSettings) {
      applyWorkspaceSettingsPayload(savedWorkspaceSettings)
    }
    registerConfig.value = sanitizeRegisterConfig(registerConfig.value)
    if (data?.sms_catalog?.items?.length && (!data.sms_catalog.provider || data.sms_catalog.provider === registerConfig.value.sms_platform)) {
      smsCatalog.value = data.sms_catalog
      registerConfig.value.sms_country = resolveSmsCatalogCountry(registerConfig.value.sms_platform, registerConfig.value.sms_country)
      syncSmsOperatorSelection()
    } else {
      await loadSmsCatalog(registerConfig.value.sms_platform)
    }
    const bootstrapDefaultTargets = Array.isArray(data?.fresh_cloud?.default_target_indexes)
      ? data.fresh_cloud.default_target_indexes.map(item => Number(item)).filter(item => Number.isFinite(item) && item > 0)
      : []
    selectedTargetIndexes.value = selectedTargetIndexes.value.length ? [...selectedTargetIndexes.value] : [...bootstrapDefaultTargets]
    freshCloudConfig.value.target_indexes = [...selectedTargetIndexes.value]
    projectAccountCount.value = Math.max(1, Number(projectAccountCount.value || 1))
    normalizeFreshCloudConcurrencyConfig()
    registerApiReady.value = true
  } catch (error) {
    batchBootstrap.value = null
    registerApiReady.value = false
    const savedWorkspaceSettings = readSavedWorkspaceSettings()
    if (savedWorkspaceSettings) {
      applyWorkspaceSettingsPayload(savedWorkspaceSettings)
    }
    await loadSmsCatalog(registerConfig.value.sms_platform)
  } finally {
    syncAccountPlans()
  }
}

const loadDevices = async () => {
  loadingDevices.value = true
  try {
    const result = await fetchDeviceInventory()
    devices.value = result.items
    deviceSource.value = result.source
    const onlineSelectedIds = new Set(result.items.map(item => item.id))
    selectedDevices.value = selectedDevices.value.filter(item => onlineSelectedIds.has(item.id))
    if (workflowMode.value === 'existing_devices') {
      syncAccountPlans()
    }
    if (result.source !== 'api' && workflowMode.value === 'existing_devices') {
      ElMessage.error('设备数据暂未同步完成，当前不能启动批量任务')
    }
  } finally {
    loadingDevices.value = false
  }
}

const handleDeviceSelectionChange = (selection) => {
  selectedDevices.value = selection
  if (workflowMode.value === 'existing_devices') {
    syncAccountPlans()
  }
}

const updateTaskProgress = (data) => {
  if (!currentTask.value || !data) return

  currentTask.value = { ...currentTask.value, ...data }

  if (data.device_id) {
    const index = currentTaskDetails.value.findIndex(item => item.device_id === data.device_id)
    const nextItem = {
      ...(currentTaskDetails.value[index] || {}),
      ...data,
      updated_at: new Date().toISOString()
    }
    if (index >= 0) currentTaskDetails.value.splice(index, 1, nextItem)
    else currentTaskDetails.value.unshift(nextItem)
  }

  syncLiveFocusDevice()
}

const syncLiveFocusDevice = () => {
  if (!currentTaskDetails.value.length) {
    liveFocusDeviceId.value = null
    liveFocusSteps.value = []
    liveFocusSummary.value = null
    return
  }

  const existing = currentTaskDetails.value.find((item) => item.device_id === liveFocusDeviceId.value)
  if (existing) return

  const preferred = currentTaskDetails.value.find((item) => item.status === 'running')
    || currentTaskDetails.value.find((item) => item.status === 'failed')
    || currentTaskDetails.value[0]
  liveFocusDeviceId.value = preferred?.device_id || null
}

const refreshLiveFocusSteps = async ({ silent = false } = {}) => {
  if (!currentTask.value?.batch_id || !liveFocusDevice.value?.device_id) {
    liveFocusSteps.value = []
    liveFocusSummary.value = null
    return
  }
  try {
    if (!silent) liveFocusLoading.value = true
    const response = await axios.get(`/api/v1/batch/register/${currentTask.value.batch_id}/details/${liveFocusDevice.value.device_id}/steps`)
    liveFocusSteps.value = response.data?.data?.steps || []
    liveFocusSummary.value = enrichFailureSummary(response.data?.data?.summary || null, liveFocusDevice.value)
    if (Array.isArray(response.data?.data?.flow_steps) && response.data.data.flow_steps.length) {
      flowSteps.value = response.data.data.flow_steps
    }
  } catch (error) {
    if (!silent) {
      ElMessage.error(`刷新实时步骤失败: ${normalizeError(error, '请稍后重试')}`)
    }
  } finally {
    if (!silent) liveFocusLoading.value = false
  }
}

const refreshTaskStatus = async () => {
  if (!currentTask.value?.batch_id) return
  const response = await axios.get(`/api/v1/batch/register/${currentTask.value.batch_id}`)
  currentTask.value = { ...currentTask.value, ...(response.data.data || {}) }
  if (Array.isArray(currentTask.value.flow_steps) && currentTask.value.flow_steps.length) {
    flowSteps.value = currentTask.value.flow_steps
  }
  if (['completed', 'failed', 'cancelled'].includes(currentTask.value.status)) clearMonitoring()
}

const loadRecentBatchTasks = async ({ autoRestore = false } = {}) => {
  recentTasksLoading.value = true
  try {
    const response = await axios.get('/api/v1/batch/tasks', {
      params: {
        task_type: 'register',
        limit: 12,
        offset: 0,
      },
    })
    recentTasks.value = response.data?.data || []
    if (autoRestore && !currentTask.value && recentTasks.value.length) {
      const preferred = recentTasks.value.find((item) => ['pending', 'running'].includes(String(item.status || '')))
        || recentTasks.value[0]
      if (preferred?.batch_id) {
        await loadTaskRecord(preferred.batch_id, { silent: true })
      }
    }
  } catch (error) {
    ElMessage.error(`加载历史任务失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    recentTasksLoading.value = false
  }
}

const loadTaskDetails = async () => {
  if (!currentTask.value?.batch_id) return
  const response = await axios.get(`/api/v1/batch/register/${currentTask.value.batch_id}/details`)
  currentTaskDetails.value = response.data.data || []
  syncLiveFocusDevice()
  await refreshLiveFocusSteps({ silent: true })
}

const loadTaskRecord = async (batchId, { silent = false } = {}) => {
  if (!batchId) return
  try {
    const response = await axios.get(`/api/v1/batch/register/${batchId}`)
    currentTask.value = response.data?.data || null
    detailStatusFilter.value = 'all'
    flowSteps.value = currentTask.value?.flow_steps?.length ? currentTask.value.flow_steps : flowSteps.value
    await loadTaskDetails()
    if (['pending', 'running'].includes(String(currentTask.value?.status || ''))) {
      startMonitoring(batchId)
    } else {
      clearMonitoring()
    }
    if (!silent) {
      ElMessage.success(`已加载任务 ${batchId}`)
    }
  } catch (error) {
    if (!silent) {
      ElMessage.error(`加载任务记录失败: ${normalizeError(error, '请稍后重试')}`)
    }
  } finally {
    await loadRecentBatchTasks()
  }
}

const openDeviceSteps = async (row) => {
  if (!currentTask.value?.batch_id) return
  selectedDeviceDetail.value = row
  const response = await axios.get(`/api/v1/batch/register/${currentTask.value.batch_id}/details/${row.device_id}/steps`)
  selectedDeviceSteps.value = response.data?.data?.steps || []
  stepDrawerSummary.value = response.data?.data?.summary || null
  stepDrawerVisible.value = true
}

const pauseBatchTask = async () => {
  if (!currentTask.value?.batch_id || !canPauseCurrentTask.value) return
  try {
    await ElMessageBox.confirm(
      '暂停会终止当前批次里正在执行的设备流程；如果已经写入 checkpoint，之后可以重新发起并继续。',
      '暂停/停止当前批次',
      {
        type: 'warning',
        confirmButtonText: '暂停/停止',
        cancelButtonText: '继续运行',
      }
    )
    await axios.post(`/api/v1/batch/register/${currentTask.value.batch_id}/pause`)
    ElMessage.success('已发送暂停/停止指令')
    await refreshTaskStatus()
    await loadTaskDetails()
    await loadRecentBatchTasks()
    clearMonitoring()
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(`暂停批次失败: ${normalizeError(error, '请稍后重试')}`)
  }
}

const exportTaskResults = (scope = 'all') => {
  const rows = scope === 'failed'
    ? failedTaskDetails.value
    : scope === 'success'
      ? successfulTaskDetails.value
      : scope === 'running'
        ? currentTaskDetails.value.filter((item) => String(item.status || '') === 'running')
        : currentTaskDetails.value

  if (!rows.length) {
    ElMessage.warning('当前没有可导出的结果')
    return
  }

  const headers = [
    'device_name',
    'host_ip',
    'local_target_index',
    'port',
    'target_index',
    'wave_index',
    'account_index',
    'status',
    'attempts',
    'max_attempts',
    'error_category',
    'progress',
    'current_stage',
    'registration_phone',
    'nickname',
    'xhs_user_id',
    'published_link',
    'failure_stage',
    'failure_reason',
    'checkpoint_path',
    'updated_at',
  ]
  const csvRows = [
    headers.join(','),
    ...rows.map((row) => headers.map((key) => escapeCsvValue(row?.[key] ?? '')).join(','))
  ]
  downloadTextFile(
    `\uFEFF${csvRows.join('\n')}`,
    buildTaskResultExportName(scope, 'csv'),
    'text/csv;charset=utf-8'
  )
  ElMessage.success(`已导出 ${rows.length} 条${scope === 'failed' ? '失败' : scope === 'success' ? '成功' : ''}结果`)
}

const retryFailedBatch = async () => {
  if (!currentTask.value?.batch_id || !failedTaskDetails.value.length) {
    ElMessage.warning('当前没有失败账号可补跑')
    return
  }
  try {
    await ElMessageBox.confirm(
      `将基于批次 ${currentTask.value.batch_id} 的原始配置，只补跑这次失败的 ${failedTaskDetails.value.length} 个账号。`,
      '一键补跑失败账号',
      {
        type: 'warning',
        confirmButtonText: '开始补跑',
        cancelButtonText: '取消',
      }
    )
    retryingFailedBatch.value = true
    const response = await axios.post(`/api/v1/batch/register/${currentTask.value.batch_id}/retry-failed`)
    if (!response.data?.success) {
      throw new Error(response.data?.message || '补跑批次创建失败')
    }
    currentTask.value = response.data.data
    currentTaskDetails.value = []
    detailStatusFilter.value = 'all'
    await loadTaskDetails()
    await loadRecentBatchTasks()
    startMonitoring(currentTask.value.batch_id)
    ElMessage.success(`已创建补跑批次 ${currentTask.value.batch_id}`)
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(`创建失败补跑批次失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    retryingFailedBatch.value = false
  }
}

const retrySingleDevice = async (row) => {
  if (!currentTask.value?.batch_id || !row?.device_id) {
    ElMessage.warning('当前账号记录不可补跑')
    return
  }
  try {
    await ElMessageBox.confirm(
      `将基于批次 ${currentTask.value.batch_id} 的原始配置，只补跑账号「${formatBusinessDisplayNameOrFallback(row.device_name, '该账号')}」。`,
      '补跑单个账号',
      {
        type: 'warning',
        confirmButtonText: '开始补跑',
        cancelButtonText: '取消',
      }
    )
    retryingDeviceIds.value = {
      ...retryingDeviceIds.value,
      [row.device_id]: true,
    }
    const response = await axios.post(`/api/v1/batch/register/${currentTask.value.batch_id}/retry-device/${row.device_id}`)
    if (!response.data?.success) {
      throw new Error(response.data?.message || '单账号补跑批次创建失败')
    }
    currentTask.value = response.data.data
    currentTaskDetails.value = []
    detailStatusFilter.value = 'all'
    await loadTaskDetails()
    await loadRecentBatchTasks()
    startMonitoring(currentTask.value.batch_id)
    ElMessage.success(`已为 ${formatBusinessDisplayNameOrFallback(row.device_name, '该账号')} 创建补跑批次 ${currentTask.value.batch_id}`)
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(`创建单账号补跑批次失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    retryingDeviceIds.value = {
      ...retryingDeviceIds.value,
      [row?.device_id]: false,
    }
  }
}

const connectWebSocket = (batchId) => {
  ws = new WebSocket(getWebSocketUrl(`/api/v1/ws/tasks/${batchId}`))

  ws.onmessage = (event) => {
    const message = JSON.parse(event.data)
    if (message.type === 'progress_update') {
      updateTaskProgress(message.data)
    }
  }

  ws.onclose = () => {
    ws = null
  }

  heartbeatTimer = window.setInterval(() => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'ping' }))
    }
  }, 30000)
}

const startMonitoring = (batchId) => {
  clearMonitoring()
  try {
    connectWebSocket(batchId)
  } catch (error) {
    ws = null
  }
  statusTimer = window.setInterval(async () => {
    try {
      await refreshTaskStatus()
      await loadTaskDetails()
    } catch (error) {
      console.error('任务状态刷新失败:', error)
    }
  }, 4000)
}

const startBatchRegister = async () => {
  if (!validateBatchBeforeSubmit()) return
  try {
    isSubmitting.value = true
    const defaultsPayload = buildDefaultsPayload()
    const accountsPayload = buildAccountsPayload()
    const freshCloudPayload = buildFreshCloudPayload()
    const effectiveFreshCloudPayload = freshCloudPayload
      ? {
          ...freshCloudPayload,
          fresh_cloud_prepare_concurrency: resolveEffectiveFreshCloudPrepareConcurrency(),
          fresh_cloud_import_concurrency: resolveEffectiveFreshCloudImportConcurrency(),
        }
      : undefined
    const response = await axios.post('/api/v1/batch/register', {
      workflow_mode: workflowMode.value,
      device_ids: selectedDevices.value.map(item => item.id),
      ...registerConfig.value,
      concurrent: resolveEffectiveRegisterConcurrent(),
      fresh_cloud: effectiveFreshCloudPayload,
      defaults: Object.keys(defaultsPayload).length ? defaultsPayload : undefined,
      accounts: accountsPayload
    })
    if (response.data.success) {
      currentTask.value = response.data.data
      currentTaskDetails.value = []
      flowSteps.value = currentTask.value.flow_steps?.length ? currentTask.value.flow_steps : flowSteps.value
      await loadTaskDetails()
      await loadRecentBatchTasks()
      startMonitoring(currentTask.value.batch_id)
      ElMessage.success('批量注册任务已启动')
    }
  } catch (error) {
    ElMessage.error(`启动批量注册失败: ${normalizeError(error, '请稍后重试')}`)
  } finally {
    isSubmitting.value = false
  }
}

const resetTask = async () => {
  clearMonitoring()
  currentTask.value = null
  currentTaskDetails.value = []
  liveFocusDeviceId.value = null
  liveFocusSteps.value = []
  liveFocusSummary.value = null
  settingsPanelTab.value = 'import'
  selectedDeviceSteps.value = []
  selectedDeviceDetail.value = null
  stepDrawerSummary.value = null
  personaPreviewLoading.value = false
  personaPlanLoadingMap.value = {}
  retryingFailedBatch.value = false
  retryingDeviceIds.value = {}
  detailStatusFilter.value = 'all'
  stepDrawerVisible.value = false
  settingsPanelVisible.value = false
  expandedAccountPlanKeys.value = []
  selectedDevices.value = []
  registerConfig.value = {
    ...createRegisterConfig(),
    jshook_command: batchBootstrap.value?.captcha?.jshook_command || createRegisterConfig().jshook_command,
    jshook_url: batchBootstrap.value?.captcha?.jshook_url || createRegisterConfig().jshook_url,
    captcha_ai_url: batchBootstrap.value?.captcha?.captcha_ai_url || createRegisterConfig().captcha_ai_url,
    captcha_ai_api_key: batchBootstrap.value?.captcha?.captcha_ai_api_key || createRegisterConfig().captcha_ai_api_key,
    captcha_ai_timeout_seconds: typeof batchBootstrap.value?.captcha?.captcha_ai_timeout_seconds === 'number'
      ? batchBootstrap.value.captcha.captcha_ai_timeout_seconds
      : createRegisterConfig().captcha_ai_timeout_seconds,
    captcha_ai_prefer: typeof batchBootstrap.value?.captcha?.captcha_ai_prefer === 'boolean'
      ? batchBootstrap.value.captcha.captcha_ai_prefer
      : createRegisterConfig().captcha_ai_prefer,
    captcha_upstream_base_url: batchBootstrap.value?.captcha?.captcha_upstream_base_url || createRegisterConfig().captcha_upstream_base_url,
    captcha_upstream_api_key: batchBootstrap.value?.captcha?.captcha_upstream_api_key || createRegisterConfig().captcha_upstream_api_key,
    captcha_upstream_model: batchBootstrap.value?.captcha?.captcha_upstream_model || createRegisterConfig().captcha_upstream_model,
    captcha_upstream_model_candidates: batchBootstrap.value?.captcha?.captcha_upstream_model_candidates || createRegisterConfig().captcha_upstream_model_candidates,
    captcha_upstream_attempts: typeof batchBootstrap.value?.captcha?.captcha_upstream_attempts === 'number'
      ? batchBootstrap.value.captcha.captcha_upstream_attempts
      : createRegisterConfig().captcha_upstream_attempts,
    concurrent: typeof batchBootstrap.value?.recovery?.concurrent === 'number'
      ? batchBootstrap.value.recovery.concurrent
      : createRegisterConfig().concurrent,
    retry_times: typeof batchBootstrap.value?.recovery?.retry_times === 'number'
      ? batchBootstrap.value.recovery.retry_times
      : createRegisterConfig().retry_times,
    device_attempt_timeout_seconds: typeof batchBootstrap.value?.recovery?.device_attempt_timeout_seconds === 'number'
      ? batchBootstrap.value.recovery.device_attempt_timeout_seconds
      : createRegisterConfig().device_attempt_timeout_seconds,
    device_no_feedback_timeout_seconds: typeof batchBootstrap.value?.recovery?.device_no_feedback_timeout_seconds === 'number'
      ? batchBootstrap.value.recovery.device_no_feedback_timeout_seconds
      : createRegisterConfig().device_no_feedback_timeout_seconds,
    device_watchdog_poll_seconds: typeof batchBootstrap.value?.recovery?.device_watchdog_poll_seconds === 'number'
      ? batchBootstrap.value.recovery.device_watchdog_poll_seconds
      : createRegisterConfig().device_watchdog_poll_seconds,
    proxy_provider: batchBootstrap.value?.proxy?.proxy_provider || createRegisterConfig().proxy_provider,
    proxy_target_region: Array.isArray(batchBootstrap.value?.proxy?.proxy_target_region) && batchBootstrap.value.proxy.proxy_target_region.length
      ? [...batchBootstrap.value.proxy.proxy_target_region]
      : [...createRegisterConfig().proxy_target_region],
    proxy_target_city: Array.isArray(batchBootstrap.value?.proxy?.proxy_target_city)
      ? [...batchBootstrap.value.proxy.proxy_target_city]
      : [...createRegisterConfig().proxy_target_city],
    benfuip_api_base_url: batchBootstrap.value?.proxy?.benfuip_api_base_url || createRegisterConfig().benfuip_api_base_url,
    benfuip_userid: batchBootstrap.value?.proxy?.benfuip_userid || createRegisterConfig().benfuip_userid,
    benfuip_apikey: batchBootstrap.value?.proxy?.benfuip_apikey || createRegisterConfig().benfuip_apikey,
    benfuip_proxy_type: batchBootstrap.value?.proxy?.benfuip_proxy_type || createRegisterConfig().benfuip_proxy_type,
    benfuip_ipids: Array.isArray(batchBootstrap.value?.proxy?.benfuip_ipids)
      ? [...batchBootstrap.value.proxy.benfuip_ipids]
      : [...createRegisterConfig().benfuip_ipids],
    benfuip_live_exchange: typeof batchBootstrap.value?.proxy?.benfuip_live_exchange === 'boolean'
      ? batchBootstrap.value.proxy.benfuip_live_exchange
      : createRegisterConfig().benfuip_live_exchange,
    benfuip_change_cityid: typeof batchBootstrap.value?.proxy?.benfuip_change_cityid === 'number'
      ? batchBootstrap.value.proxy.benfuip_change_cityid
      : createRegisterConfig().benfuip_change_cityid,
  }
  selectedTargetIndexes.value = Array.isArray(batchBootstrap.value?.fresh_cloud?.default_target_indexes)
    ? batchBootstrap.value.fresh_cloud.default_target_indexes.map(item => Number(item)).filter(item => Number.isFinite(item) && item > 0)
    : []
  freshCloudConfig.value.target_indexes = [...selectedTargetIndexes.value]
  projectAccountCount.value = 1
  normalizeFreshCloudConcurrencyConfig()
  accountPlans.value = []
  accountPlanViewMode.value = getRecommendedAccountPlanViewMode(projectAccountCount.value)
  accountImportSummary.value = null
  workflowMode.value = batchBootstrap.value?.workflow_mode || 'fresh_cloud'
  syncAccountPlans()
  await applyResetWorkspaceSettings()
}

watch(() => registerConfig.value.sms_platform, async (next, previous) => {
  if (!next || next === previous) return
  registerConfig.value.sms_country = ''
  registerConfig.value.sms_operator = 'any'
  await loadSmsCatalog(next)
})

watch(() => registerConfig.value.sms_country, () => {
  syncSmsOperatorSelection()
})

watch(isCurrentTaskActive, (active) => {
  if (active) {
    taskInsightsVisible.value = true
    taskTableVisible.value = true
  }
}, { immediate: true })

watch(liveFocusDeviceId, async (next, previous) => {
  if (!next || next === previous || !currentTask.value?.batch_id) return
  await refreshLiveFocusSteps({ silent: true })
})

watch(() => accountPlans.value.map((plan) => String(plan.plan_key || '')), (keys) => {
  const validKeys = new Set((keys || []).filter(Boolean))
  expandedAccountPlanKeys.value = expandedAccountPlanKeys.value.filter((key) => validKeys.has(key))
  if (!expandedAccountPlanKeys.value.length && keys?.length) {
    expandedAccountPlanKeys.value = [String(keys[0])]
  }
}, { immediate: true })

watch(() => displayedAccountPlans.value.map((plan) => String(plan.plan_key || '')), (keys) => {
  if (!keys?.length) return
  if (!keys.includes(activeAccountPlanKey.value)) {
    expandedAccountPlanKeys.value = [String(keys[0])]
  }
}, { immediate: true })

onMounted(async () => {
  await Promise.all([loadDevices(), loadRegisterFlow(), loadBatchBootstrap()])
  await loadRecentBatchTasks({ autoRestore: true })
})

onUnmounted(() => {
  clearMonitoring()
})
</script>

<style scoped>
.register-page {
  position: relative;
  gap: 22px;
}

.register-page::before {
  content: '';
  position: absolute;
  inset: -40px 0 auto;
  height: 320px;
  pointer-events: none;
  background:
    radial-gradient(circle at 12% 18%, rgba(105, 167, 255, 0.18), transparent 32%),
    radial-gradient(circle at 88% 10%, rgba(36, 193, 167, 0.14), transparent 28%);
  opacity: 0.9;
}

.register-cockpit {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
  border-radius: 28px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: linear-gradient(180deg, rgba(248, 250, 255, 0.98), rgba(244, 247, 252, 0.96));
  box-shadow: 0 20px 44px rgba(12, 34, 53, 0.08);
}

.register-cockpit__hero {
  display: grid;
  grid-template-columns: 220px repeat(6, minmax(0, 1fr));
  gap: 0;
  border-radius: 22px;
  overflow: hidden;
  background: linear-gradient(180deg, #13233b, #0f1c30);
  border: 1px solid rgba(255, 255, 255, 0.06);
}

.register-cockpit__hero-copy {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 112px;
  padding: 16px 18px;
  justify-content: center;
  border-right: 1px solid rgba(255, 255, 255, 0.08);
}

.register-cockpit__badge {
  display: inline-flex;
  width: fit-content;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.78);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.register-cockpit__hero-copy h2 {
  margin: 0;
  color: #f8fbff;
  font-size: 28px;
  line-height: 1.08;
  letter-spacing: -0.03em;
}

.register-cockpit__hero-copy p {
  margin: 0;
  color: rgba(226, 232, 240, 0.76);
  font-size: 12px;
  line-height: 1.65;
}

.register-cockpit__stats {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 0;
  min-width: 0;
}

.register-cockpit__stat {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  min-height: 112px;
  padding: 16px 14px;
  border-left: 1px solid rgba(255, 255, 255, 0.08);
  background: transparent;
}

.register-cockpit__stat span,
.register-cockpit__resource-cell span,
.register-cockpit__chain-head span,
.register-launch-pad__head span,
.register-launch-pad__metric span,
.register-launch-pad__row span,
.register-launch-pad__check span,
.register-cockpit__mode-card span,
.register-cockpit__field-label {
  color: #7487a4;
  font-size: 12px;
}

.register-cockpit__stat strong {
  color: #f8fbff;
  font-size: 30px;
  line-height: 1;
  letter-spacing: -0.04em;
}

.register-cockpit__stat small,
.register-cockpit__resource-cell small,
.register-cockpit__mode-card p,
.register-cockpit__resource-copy p,
.register-cockpit__section-head p,
.register-cockpit__chain-card p,
.register-detail-banner p {
  color: #617391;
  font-size: 13px;
  line-height: 1.72;
}

.register-cockpit__stat small {
  color: rgba(226, 232, 240, 0.62);
  font-size: 11px;
  line-height: 1.45;
}

.register-cockpit__layout {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) 370px;
  gap: 14px;
}

.register-cockpit__workspace {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.register-cockpit__panel,
.register-cockpit__detail-strip,
.register-detail-banner {
  padding: 16px 18px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(255, 255, 255, 0.92);
}

.register-cockpit__section-head,
.register-detail-banner {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.register-cockpit__section-head strong,
.register-cockpit__resource-copy strong,
.register-cockpit__detail-strip strong,
.register-detail-banner strong {
  color: #16233b;
  font-size: 18px;
}

.register-cockpit__section-head p,
.register-cockpit__resource-copy p,
.register-cockpit__detail-strip p,
.register-detail-banner p {
  margin: 6px 0 0;
}

.register-cockpit__section-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border-radius: 999px;
  background: #0f172a;
  color: #fff;
  font-size: 15px;
  font-weight: 700;
  flex: 0 0 auto;
}

.register-cockpit__mode-grid,
.register-cockpit__chain-grid,
.register-cockpit__resource-grid {
  display: grid;
  gap: 14px;
}

.register-cockpit__mode-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin-top: 18px;
}

.register-cockpit__mode-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 18px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  border-radius: 24px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.88), rgba(246, 249, 255, 0.92));
  text-align: left;
  cursor: pointer;
  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
}

.register-cockpit__mode-card strong {
  color: #15243b;
  font-size: 22px;
  line-height: 1.1;
}

.register-cockpit__mode-card:hover,
.register-cockpit__mode-card.is-active {
  transform: translateY(-1px);
  border-color: rgba(37, 99, 235, 0.38);
  box-shadow: 0 16px 30px rgba(37, 99, 235, 0.12);
}

.register-cockpit__resource-bar,
.register-cockpit__toggle-row,
.register-cockpit__chain-head,
.register-launch-pad__metrics,
.register-launch-pad__checks {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.register-cockpit__resource-bar {
  margin-top: 18px;
  padding: 16px 18px;
  border-radius: 22px;
  background: rgba(237, 242, 250, 0.88);
}

.register-cockpit__field-block {
  margin-top: 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.register-cockpit__slot-selector {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.register-cockpit__slot-selector :deep(.el-checkbox-button__inner) {
  min-width: 92px;
  border-radius: 16px !important;
  border: 1px solid rgba(12, 34, 53, 0.08) !important;
  box-shadow: none !important;
}

.register-cockpit__resource-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 16px;
}

.register-cockpit__resource-cell {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px 18px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(248, 250, 254, 0.96);
}

.register-cockpit__resource-cell strong,
.register-cockpit__chain-head strong,
.register-launch-pad__head strong,
.register-launch-pad__metric strong,
.register-launch-pad__row strong,
.register-launch-pad__check strong {
  color: #17263f;
  font-size: 20px;
  line-height: 1.2;
}

.register-cockpit__chain-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin-top: 18px;
}

.register-cockpit__chain-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 18px;
  border-radius: 24px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(249, 251, 255, 0.98);
}

.register-cockpit__chain-card--solid {
  background: linear-gradient(135deg, rgba(32, 82, 255, 0.06), rgba(113, 184, 255, 0.08));
}

.register-cockpit__chain-card--wide {
  grid-column: span 2;
}

.register-cockpit__chain-head em {
  padding: 6px 10px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.08);
  color: #44546f;
  font-size: 12px;
  font-style: normal;
  font-weight: 700;
}

.register-cockpit__chain-card p {
  margin: 0;
}

.register-cockpit__chain-meta {
  color: #43546f;
  font-size: 13px;
  font-weight: 600;
}

.register-cockpit__toggle-row {
  justify-content: flex-start;
  flex-wrap: wrap;
}

.register-cockpit__toggle-row label {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 16px;
  background: rgba(12, 34, 53, 0.05);
  color: #26364f;
  font-size: 13px;
  font-weight: 600;
}

.register-cockpit__chain-actions {
  margin-top: auto;
}

.register-cockpit__detail-strip {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.register-cockpit__panel--console {
  gap: 16px;
}

.register-cockpit__tabs {
  margin-top: 16px;
}

.register-cockpit__tabs :deep(.el-tabs__header) {
  margin: 0 0 14px;
}

.register-cockpit__tabs :deep(.el-tabs__nav-wrap::after) {
  background: rgba(12, 34, 53, 0.08);
}

.register-cockpit__form-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 14px;
}

.register-cockpit__field-span-2 {
  grid-column: span 2;
}

.register-cockpit__switch-cluster {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
}

.register-cockpit__switch-cluster label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 14px;
  background: rgba(12, 34, 53, 0.04);
  color: #2d3a51;
  font-size: 13px;
  font-weight: 600;
}

.register-cockpit__inline-action {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 40px;
  padding: 10px 12px;
  border-radius: 14px;
  background: rgba(12, 34, 53, 0.04);
  color: #617391;
  font-size: 13px;
}

.register-cockpit__support-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(280px, 0.8fr);
  gap: 14px;
  margin-top: 16px;
}

.register-cockpit__support-card {
  padding: 16px 18px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(248, 250, 254, 0.94);
}

.register-cockpit__summary-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 14px;
}

.register-cockpit__summary-row {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: 4px 10px;
  align-items: center;
}

.register-cockpit__summary-row span,
.register-cockpit__quantity-row span {
  color: #7487a4;
  font-size: 12px;
}

.register-cockpit__summary-row strong,
.register-cockpit__quantity-row strong {
  color: #16233b;
  font-size: 15px;
}

.register-cockpit__summary-row small {
  grid-column: 2;
  color: #617391;
  font-size: 12px;
  line-height: 1.65;
}

.register-cockpit__quantity-box {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 14px;
}

.register-cockpit__quantity-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid rgba(12, 34, 53, 0.08);
}

.register-cockpit__quantity-row:last-child {
  border-bottom: none;
}

.register-cockpit__quantity-value {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  min-width: 120px;
}

.register-cockpit__quantity-value strong {
  font-size: 18px;
  color: #16233b;
}

.register-cockpit__panel--compact-ops {
  gap: 16px;
}

.register-cockpit__ops-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 14px;
  margin-top: 16px;
}

.register-cockpit__ops-card {
  padding: 16px 18px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(248, 250, 254, 0.94);
}

.register-cockpit__task-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 14px;
}

.register-cockpit__task-item {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  padding: 12px 14px;
  border-radius: 16px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(255, 255, 255, 0.92);
  text-align: left;
  cursor: pointer;
}

.register-cockpit__task-item.is-active {
  border-color: rgba(37, 99, 235, 0.34);
  box-shadow: 0 10px 20px rgba(37, 99, 235, 0.08);
}

.register-cockpit__task-head,
.register-cockpit__current-task-head,
.register-cockpit__current-task-actions {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.register-cockpit__task-head strong,
.register-cockpit__current-task-head strong {
  color: #16233b;
  font-size: 14px;
}

.register-cockpit__task-meta,
.register-cockpit__current-task-head p {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin: 0;
  color: #617391;
  font-size: 12px;
}

.register-cockpit__current-task {
  display: flex;
  flex-direction: column;
  gap: 14px;
  margin-top: 14px;
}

.register-cockpit__task-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.register-cockpit__task-stats div {
  padding: 12px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.register-cockpit__task-stats span {
  color: #7487a4;
  font-size: 12px;
}

.register-cockpit__task-stats strong {
  display: block;
  margin-top: 6px;
  color: #16233b;
  font-size: 20px;
}

.register-launch-pad {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 24px 22px;
  border-radius: 32px;
  background:
    radial-gradient(circle at 88% 14%, rgba(90, 120, 255, 0.22), transparent 26%),
    linear-gradient(180deg, rgba(15, 23, 42, 0.98), rgba(22, 31, 55, 0.98));
  color: #fff;
  box-shadow: 0 24px 56px rgba(15, 23, 42, 0.24);
}

.register-launch-pad__head {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.register-launch-pad__head span {
  color: rgba(255, 211, 77, 0.92);
  letter-spacing: 0.08em;
  font-weight: 700;
}

.register-launch-pad__head strong {
  color: #fff;
  font-size: 20px;
}

.register-launch-pad__metrics {
  gap: 12px;
}

.register-launch-pad__metric {
  flex: 1 1 0;
  padding: 16px;
  border-radius: 22px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(255, 255, 255, 0.08);
}

.register-launch-pad__metric strong {
  display: block;
  margin-top: 8px;
  color: #60a5fa;
  font-size: 34px;
  letter-spacing: -0.04em;
}

.register-launch-pad__list,
.register-launch-pad__checks {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.register-launch-pad__row,
.register-launch-pad__check {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.register-launch-pad__row strong,
.register-launch-pad__check strong {
  color: #f8fbff;
  font-size: 15px;
}

.register-launch-pad__check {
  padding: 12px 14px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.04);
}

.register-launch-pad__check.is-on strong {
  color: #34d399;
}

.register-launch-pad__button {
  margin-top: 4px;
  height: 50px;
  border-radius: 18px;
}

.register-launch-pad__secondary {
  margin-top: -6px;
  border-radius: 16px;
}

.register-launch-pad__hint {
  margin: 0;
  color: rgba(226, 232, 240, 0.72);
  font-size: 12px;
  line-height: 1.8;
}

.register-detail-banner {
  align-items: center;
}

.register-detail-banner p {
  margin: 6px 0 0;
}

@media (max-width: 1280px) {
  .register-cockpit__hero,
  .register-cockpit__layout,
  .register-cockpit__detail-strip,
  .register-detail-banner {
    grid-template-columns: 1fr;
    flex-direction: column;
  }

  .register-cockpit__stats,
  .register-cockpit__resource-grid,
  .register-cockpit__mode-grid,
  .register-cockpit__chain-grid,
  .register-cockpit__support-grid,
  .register-cockpit__form-grid,
  .register-cockpit__ops-grid,
  .register-cockpit__task-stats {
    grid-template-columns: 1fr;
  }

  .register-cockpit__chain-card--wide {
    grid-column: span 1;
  }

  .register-cockpit__field-span-2 {
    grid-column: span 1;
  }
}

@media (max-width: 820px) {
  .register-cockpit {
    padding: 16px;
    border-radius: 24px;
  }

  .register-cockpit__hero-copy h2 {
    font-size: 32px;
  }

  .register-cockpit__stats {
    min-width: 0;
  }

  .register-cockpit__resource-bar,
  .register-cockpit__toggle-row,
  .register-launch-pad__metrics,
  .register-cockpit__detail-strip,
  .register-detail-banner,
  .register-cockpit__inline-action,
  .register-cockpit__switch-cluster,
  .register-cockpit__current-task-actions {
    flex-direction: column;
    align-items: flex-start;
  }

  .register-cockpit__summary-row {
    grid-template-columns: 1fr;
  }

  .register-cockpit__summary-row small {
    grid-column: auto;
  }
}

.register-hero-shell {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(320px, 0.8fr);
  gap: 18px;
  padding: 24px;
  border-radius: 30px;
  overflow: hidden;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background:
    linear-gradient(135deg, rgba(12, 34, 53, 0.98), rgba(22, 44, 70, 0.94) 52%, rgba(18, 63, 81, 0.92));
  box-shadow: 0 24px 60px rgba(12, 34, 53, 0.18);
}

.register-hero-shell::before,
.register-hero-shell::after {
  content: '';
  position: absolute;
  border-radius: 999px;
  filter: blur(2px);
}

.register-hero-shell::before {
  width: 260px;
  height: 260px;
  right: -80px;
  top: -120px;
  background: radial-gradient(circle, rgba(105, 167, 255, 0.28), transparent 70%);
}

.register-hero-shell::after {
  width: 220px;
  height: 220px;
  left: -60px;
  bottom: -120px;
  background: radial-gradient(circle, rgba(36, 193, 167, 0.2), transparent 72%);
}

.register-hero-main,
.register-hero-side {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.register-hero-kicker {
  display: inline-flex;
  width: fit-content;
  padding: 8px 14px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.76);
  font-size: 12px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}

.register-hero-copy h2 {
  margin: 0;
  max-width: 12em;
  color: #fff;
  font-size: 34px;
  line-height: 1.18;
  letter-spacing: -0.03em;
}

.register-hero-copy p {
  margin: 14px 0 0;
  max-width: 44em;
  color: rgba(255, 255, 255, 0.72);
  font-size: 14px;
  line-height: 1.85;
}

.register-hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.register-hero-flow {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.register-hero-flow-item,
.register-hero-stat,
.register-hero-pill {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(255, 255, 255, 0.09);
  background: rgba(255, 255, 255, 0.06);
  backdrop-filter: blur(14px);
}

.register-hero-flow-item span,
.register-hero-stat span,
.register-hero-status span,
.register-hero-pill span,
.register-hero-progress-head span {
  color: rgba(255, 255, 255, 0.58);
  font-size: 12px;
}

.register-hero-flow-item strong,
.register-hero-stat strong,
.register-hero-status strong,
.register-hero-pill strong,
.register-hero-progress-head strong {
  display: block;
  margin-top: 8px;
  color: #fff;
  font-size: 16px;
  line-height: 1.45;
}

.register-hero-stat-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.register-hero-stat small {
  display: block;
  margin-top: 8px;
  color: rgba(255, 255, 255, 0.54);
  font-size: 12px;
  line-height: 1.7;
}

.register-hero-status {
  padding: 18px;
  border-radius: 24px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.07);
  backdrop-filter: blur(18px);
}

.register-hero-status-head,
.register-hero-progress-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.register-hero-status p {
  margin: 14px 0 0;
  color: rgba(255, 255, 255, 0.7);
  font-size: 13px;
  line-height: 1.8;
}

.register-hero-status-pills {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-top: 18px;
}

.register-hero-progress {
  margin-top: 18px;
}

.register-hero-progress :deep(.el-progress-bar__outer) {
  background: rgba(255, 255, 255, 0.12);
}

.settings-priority-panel {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: linear-gradient(135deg, rgba(255, 255, 255, 0.86), rgba(246, 249, 255, 0.92));
}

.settings-priority-panel strong {
  color: var(--brand-ink);
  font-size: 16px;
}

.settings-priority-panel p {
  margin: 8px 0 0;
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.75;
}

.common-template-shell {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 20px;
  border-radius: 24px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(255, 255, 255, 0.8);
}

.template-command-strip {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(12, 34, 53, 0.03);
}

.template-command-copy strong {
  color: var(--brand-ink);
  font-size: 16px;
}

.template-command-copy p {
  margin: 8px 0 0;
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.7;
}

.launch-summary-grid,
.launch-readiness-grid,
.history-overview-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.launch-summary-card,
.history-overview-card,
.progress-meta-card {
  padding: 18px;
  border-radius: 22px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(255, 255, 255, 0.82);
}

.launch-summary-card--primary {
  background: linear-gradient(135deg, rgba(105, 167, 255, 0.14), rgba(36, 193, 167, 0.08));
  border-color: rgba(105, 167, 255, 0.22);
}

.launch-summary-card span,
.history-overview-card span,
.progress-meta-card span,
.launch-aside-flow-item {
  color: var(--text-subtle);
  font-size: 12px;
}

.launch-summary-card strong,
.history-overview-card strong,
.progress-meta-card strong {
  display: block;
  margin-top: 8px;
  color: var(--brand-ink);
  font-size: 18px;
  line-height: 1.45;
}

.launch-summary-card p,
.history-overview-card p {
  margin: 8px 0 0;
  color: var(--text-subtle);
  font-size: 12px;
  line-height: 1.75;
}

.launch-readiness-shell,
.launch-preview-block,
.history-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.launch-check-item {
  min-height: 132px;
}

.launch-preview-card {
  background: rgba(255, 255, 255, 0.76);
}

.launch-aside-flow {
  padding: 16px;
  border-radius: 22px;
  background: rgba(12, 34, 53, 0.04);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.launch-aside-flow-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.launch-aside-flow-item {
  padding: 12px 14px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.8);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.wizard-panel-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.wizard-header-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.register-command-deck {
  margin-bottom: 16px;
}

.register-command-deck .workspace-stat {
  min-height: 116px;
}

.register-step-focus {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 18px;
  border-radius: 24px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(12, 34, 53, 0.024);
}

.register-step-focus__copy {
  min-width: 0;
}

.register-step-focus__copy span,
.register-step-focus__progress-head span {
  color: #708194;
  font-size: 12px;
  font-weight: 700;
}

.register-step-focus__copy strong,
.register-step-focus__progress-head strong {
  display: block;
  margin-top: 8px;
  color: #112033;
  font-size: 17px;
  font-weight: 800;
  line-height: 1.35;
}

.register-step-focus__tag {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  padding: 7px 10px;
  border-radius: 999px;
  background: rgba(91, 128, 247, 0.1);
  color: #3d63d6;
  font-size: 12px;
  font-weight: 700;
}

.register-step-focus__copy p {
  margin: 8px 0 0;
  max-width: 760px;
  color: #617286;
  font-size: 13px;
  line-height: 1.75;
}

.register-step-focus__progress {
  width: min(320px, 100%);
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(12, 34, 53, 0.06);
  background: rgba(255, 255, 255, 0.72);
}

.register-step-focus__progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.flow-list,
.insight-list,
.selected-device-list,
.config-summary-list,
.launch-checklist {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.flow-card-item,
.insight-item,
.selected-device-item,
.mini-stat-card,
.config-summary-item,
.check-item,
.progress-stat-card {
  padding: 16px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.04);
}

.flow-card-item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 14px;
}

.flow-card-index {
  width: 42px;
  height: 42px;
  display: grid;
  place-items: center;
  border-radius: 14px;
  background: linear-gradient(135deg, rgba(105, 167, 255, 0.18), rgba(36, 193, 167, 0.14));
  color: var(--brand-ink);
  font-weight: 700;
}

.flow-card-head,
.insight-item,
.config-summary-item,
.progress-bar-head,
.progress-top,
.progress-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.flow-card-body p,
.register-note,
.selected-device-item span,
.check-item span,
.progress-subtitle,
.progress-meta,
.timeline-message {
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.7;
}

.insight-item span,
.config-summary-item span,
.mini-stat-card span,
.progress-stat-card span {
  color: var(--text-subtle);
  font-size: 12px;
}

.insight-item strong,
.config-summary-item strong,
.mini-stat-card strong,
.progress-stat-card strong {
  color: var(--brand-ink);
  font-size: 18px;
}

.wizard-panel :deep(.el-card__body) {
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.wizard-stepper {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.wizard-step {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  justify-content: center;
  padding: 14px 16px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  border-radius: 20px;
  background: rgba(255, 255, 255, 0.72);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.4);
  color: var(--brand-ink);
  cursor: pointer;
  transition: all 0.2s ease;
}

.wizard-step.active {
  background: linear-gradient(135deg, rgba(105, 167, 255, 0.18), rgba(36, 193, 167, 0.12));
  border-color: rgba(105, 167, 255, 0.28);
  transform: translateY(-1px);
}

.wizard-step.completed {
  border-color: rgba(36, 193, 167, 0.28);
}

.wizard-step-index {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border-radius: 12px;
  background: rgba(12, 34, 53, 0.08);
  font-weight: 700;
}

.source-mode-grid,
.fresh-layout-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.source-mode-card {
  appearance: none;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(12, 34, 53, 0.025);
  border-radius: 24px;
  padding: 20px;
  text-align: left;
  cursor: pointer;
  transition: all 0.2s ease;
}

.source-mode-card:hover,
.source-mode-card.active {
  border-color: rgba(105, 167, 255, 0.36);
  background: linear-gradient(135deg, rgba(105, 167, 255, 0.12), rgba(36, 193, 167, 0.08));
  transform: translateY(-1px);
}

.source-mode-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.source-mode-card p {
  margin: 0;
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.8;
}

.stage-shell {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(300px, 0.85fr);
  gap: 18px;
}

.config-shell--single,
.confirm-shell--single {
  grid-template-columns: minmax(0, 1fr);
}

.stage-main,
.stage-aside {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.stage-aside {
  padding: 18px;
  border-radius: 22px;
  background: linear-gradient(180deg, rgba(12, 34, 53, 0.04), rgba(12, 34, 53, 0.02));
  border: 1px solid rgba(12, 34, 53, 0.06);
  position: sticky;
  top: 18px;
  align-self: start;
}

.stage-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.stage-title {
  font-size: 22px;
  font-weight: 700;
  color: var(--brand-ink);
}

.stage-title-small {
  font-size: 18px;
}

.stage-subtitle,
.detail-title,
.drawer-meta {
  margin-top: 6px;
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.7;
}

.register-filters {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}

.filter-fluid {
  flex: 1;
  min-width: 240px;
}

.register-table {
  border-radius: 18px;
  overflow: hidden;
}

.register-table :deep(.el-table__inner-wrapper::before) {
  display: none;
}

.toolbar-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.config-command-bar {
  padding: 18px 20px;
  border-radius: 22px;
  background: linear-gradient(180deg, rgba(12, 34, 53, 0.045), rgba(12, 34, 53, 0.02));
  border: 1px solid rgba(12, 34, 53, 0.07);
}

.settings-overview-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.fresh-default-summary-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.settings-overview-card {
  padding: 16px 18px;
  border-radius: 20px;
  background: rgba(12, 34, 53, 0.035);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.compact-overview-card {
  padding: 14px 16px;
}

.import-defaults-card {
  gap: 12px;
}

.settings-overview-card span {
  color: var(--text-subtle);
  font-size: 12px;
}

.settings-overview-card strong {
  display: block;
  margin-top: 8px;
  color: var(--brand-ink);
  font-size: 15px;
  line-height: 1.5;
}

.settings-overview-card p {
  margin: 8px 0 0;
  color: var(--text-subtle);
  font-size: 12px;
  line-height: 1.7;
}

.settings-panel-shell {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 18px;
  border-radius: 24px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.82), rgba(248, 250, 255, 0.92));
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.settings-panel-shell--wide {
  padding: 8px 4px 4px;
  border: none;
  background: transparent;
}

.settings-shell-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.settings-tabs {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.settings-tabs :deep(.el-tabs__nav-wrap::after) {
  display: none;
}

.settings-tabs :deep(.el-tabs__header) {
  margin: 0;
}

.settings-tab-pane {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.config-form {
  padding: 18px;
  border-radius: 22px;
  background: rgba(12, 34, 53, 0.03);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.settings-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 16px;
}

.settings-span-2 {
  grid-column: 1 / -1;
}

.settings-template-shell {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.settings-template-card {
  background: rgba(255, 255, 255, 0.76);
}

.step-actions {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}

.step-actions-between {
  justify-content: space-between;
}

.aside-card-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.aside-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.aside-section-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--brand-ink);
}

.field-full {
  width: 100%;
}

.account-plan-shell,
.account-plan-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.section-block-head,
.plan-card-head,
.preview-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.plan-grid,
.account-preview-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.pipeline-preview {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pipeline-node {
  padding: 14px 16px;
  border-radius: 16px;
  background: rgba(12, 34, 53, 0.04);
  border: 1px dashed rgba(12, 34, 53, 0.1);
  color: var(--brand-ink);
  font-weight: 600;
}

.plan-card,
.plan-subcard,
.account-preview-card {
  padding: 18px;
  border-radius: 22px;
  background: rgba(12, 34, 53, 0.035);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.plan-subcard {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.plan-field-grid,
.toggle-pair {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.scale-preset-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.batch-planning-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.wave-preview-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wave-preview-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 14px;
  background: rgba(12, 34, 53, 0.04);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.bulk-import-card {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.bulk-import-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.bulk-import-hint-card {
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.03);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.bulk-import-hint-card span {
  display: block;
  color: var(--text-subtle);
  font-size: 12px;
}

.bulk-import-hint-card strong {
  display: block;
  margin-top: 8px;
  color: var(--brand-ink);
  font-size: 15px;
}

.bulk-import-hint-card p {
  margin: 8px 0 0;
  color: var(--text-subtle);
  font-size: 12px;
  line-height: 1.7;
}

.import-summary-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-radius: 16px;
  background: rgba(82, 196, 132, 0.08);
  border: 1px solid rgba(82, 196, 132, 0.18);
  color: var(--brand-ink);
  font-size: 13px;
}

.warning-text {
  color: var(--warning, #d97706);
}

.visually-hidden-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.account-list-hint {
  margin: 6px 0 12px;
}

.result-summary-panel {
  padding: 18px;
  border-radius: 22px;
  background: rgba(12, 34, 53, 0.03);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.result-summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.result-summary-card {
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.72);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.result-summary-card.failed {
  background: rgba(217, 83, 95, 0.06);
  border-color: rgba(217, 83, 95, 0.16);
}

.result-summary-card span {
  display: block;
  color: var(--text-subtle);
  font-size: 12px;
}

.result-summary-card strong {
  display: block;
  margin-top: 8px;
  color: var(--brand-ink);
  font-size: 24px;
}

.result-summary-card p {
  margin: 8px 0 0;
  color: var(--text-subtle);
  font-size: 12px;
  line-height: 1.7;
}

.result-filter-select {
  width: 148px;
}

.result-identity-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.result-identity-cell strong {
  color: var(--brand-ink);
  font-size: 13px;
}

.result-identity-cell span {
  color: var(--text-subtle);
  font-size: 12px;
}

.post-stage-tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.inline-link {
  color: var(--primary-color);
  text-decoration: none;
}

.inline-link:hover {
  text-decoration: underline;
}

.nurture-task-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.nurture-task-card {
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.03);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.nurture-task-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.nurture-simple-grid {
  margin-bottom: 12px;
}

.mini-field-label {
  font-size: 12px;
  color: var(--text-subtle);
}

.inline-field-group {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.inline-field-group-auto {
  grid-template-columns: minmax(0, 1fr) auto;
}

.inline-field-group-tight {
  align-items: end;
}

.toggle-pair label,
.inline-field-group-tight label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--text-subtle);
  font-size: 13px;
}

.toggle-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.persona-mode-grid {
  padding: 12px 14px;
  border-radius: 16px;
  background: rgba(12, 34, 53, 0.03);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.slot-selector {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.slot-selector :deep(.el-checkbox-button__inner) {
  border-radius: 14px;
}

.account-plan-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.account-plan-summary-strip {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.account-summary-identity,
.account-summary-item {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.04);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.account-summary-copy,
.account-summary-item {
  min-width: 0;
}

.account-summary-copy span,
.account-summary-item span {
  color: var(--text-subtle);
  font-size: 12px;
}

.account-summary-copy strong,
.account-summary-item strong {
  display: block;
  margin-top: 6px;
  color: var(--brand-ink);
  line-height: 1.5;
}

.account-summary-copy--profile {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
}

.account-summary-copy--profile strong {
  margin-top: 0;
}

.account-plan-editor-shell {
  border-top: 1px solid rgba(12, 34, 53, 0.08);
  padding-top: 14px;
}

.account-editor-pane {
  background: rgba(12, 34, 53, 0.03);
}

.account-editor-tabs :deep(.el-tabs__header),
.settings-template-tabs :deep(.el-tabs__header),
.common-template-tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}

.account-editor-tabs :deep(.el-tabs__nav-wrap::after),
.settings-template-tabs :deep(.el-tabs__nav-wrap::after),
.common-template-tabs :deep(.el-tabs__nav-wrap::after) {
  display: none;
}

.account-editor-tabs :deep(.el-tabs__nav),
.settings-template-tabs :deep(.el-tabs__nav),
.common-template-tabs :deep(.el-tabs__nav) {
  padding: 6px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.05);
}

.account-editor-tabs :deep(.el-tabs__item),
.settings-template-tabs :deep(.el-tabs__item),
.common-template-tabs :deep(.el-tabs__item) {
  height: 40px;
  border-radius: 12px;
  color: var(--text-subtle);
}

.account-editor-tabs :deep(.el-tabs__item.is-active),
.settings-template-tabs :deep(.el-tabs__item.is-active),
.common-template-tabs :deep(.el-tabs__item.is-active) {
  background: rgba(255, 255, 255, 0.9);
  color: var(--brand-ink);
  box-shadow: 0 8px 18px rgba(12, 34, 53, 0.06);
}

.account-editor-tabs :deep(.el-tabs__active-bar),
.settings-template-tabs :deep(.el-tabs__active-bar),
.common-template-tabs :deep(.el-tabs__active-bar) {
  display: none;
}

.account-plan-overview {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}

.persona-preview-pill {
  display: flex;
  align-items: center;
  gap: 14px;
}

.persona-avatar-shell,
.launch-preview-avatar {
  width: 52px;
  height: 52px;
  display: grid;
  place-items: center;
  border-radius: 16px;
  flex-shrink: 0;
  background: linear-gradient(135deg, rgba(105, 167, 255, 0.18), rgba(36, 193, 167, 0.14));
  color: var(--brand-ink);
  font-size: 14px;
  font-weight: 700;
  overflow: hidden;
}

.persona-avatar-shell--empty,
.launch-preview-avatar--empty {
  border: 1px dashed rgba(12, 34, 53, 0.12);
  background: rgba(12, 34, 53, 0.04);
}

.persona-avatar-preview {
  width: 52px;
  height: 52px;
  object-fit: cover;
  border-radius: 16px;
  flex-shrink: 0;
}

.persona-preview-copy {
  min-width: 0;
}

.account-plan-pill {
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.04);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.account-plan-pill span,
.wizard-dock-label,
.wizard-dock-stat span {
  color: var(--text-subtle);
  font-size: 12px;
}

.account-plan-pill strong,
.wizard-dock-summary strong,
.wizard-dock-stat strong {
  display: block;
  margin-top: 8px;
  color: var(--brand-ink);
}

.account-preview-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.profile-avatar-uploader {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(12, 34, 53, 0.03);
}

.profile-avatar-uploader--compact {
  padding: 18px;
  align-items: center;
}

.profile-inline-editor {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 4px 0;
}

.profile-avatar-copy {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
}

.profile-avatar-copy strong {
  color: var(--brand-ink);
  font-size: 16px;
}

.profile-avatar-copy span {
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.6;
}

.profile-avatar-stage {
  width: 84px;
  height: 84px;
  display: grid;
  place-items: center;
  border-radius: 24px;
  overflow: hidden;
  background: linear-gradient(135deg, rgba(105, 167, 255, 0.18), rgba(36, 193, 167, 0.14));
  color: var(--brand-ink);
  font-size: 24px;
  font-weight: 700;
  flex-shrink: 0;
}

.profile-avatar-stage img,
.launch-preview-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.profile-avatar-stage--empty {
  border: 1px dashed rgba(12, 34, 53, 0.12);
  background: rgba(12, 34, 53, 0.04);
}

.profile-avatar-stage--compact {
  width: 72px;
  height: 72px;
  border-radius: 20px;
  font-size: 20px;
}

.profile-inline-editor__status {
  color: var(--text-subtle);
  font-size: 12px;
  line-height: 1.6;
}

.profile-avatar-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 12px;
}

.launch-preview-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.launch-preview-row {
  display: grid;
  grid-template-columns: minmax(220px, 300px) minmax(0, 1fr);
  gap: 18px;
  padding: 18px;
  border-radius: 22px;
  background: rgba(255, 255, 255, 0.78);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.launch-preview-identity,
.launch-preview-copy {
  display: flex;
  gap: 14px;
}

.launch-preview-identity {
  align-items: center;
}

.launch-preview-copy {
  flex-direction: column;
  justify-content: center;
  gap: 6px;
  min-width: 0;
}

.launch-preview-copy span {
  color: var(--text-subtle);
  font-size: 13px;
}

.launch-preview-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.launch-preview-metrics .preview-line {
  align-items: flex-start;
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(12, 34, 53, 0.035);
}

.publish-studio-shell {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) 320px;
  gap: 18px;
  align-items: start;
}

.publish-template-card {
  grid-column: 1 / -1;
}

.default-publish-shell {
  grid-template-columns: minmax(360px, 420px) minmax(0, 1fr);
  gap: 22px;
  align-items: stretch;
}

.publish-studio-editor,
.publish-media-panel,
.publish-phone-preview {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.interactive-publish-preview {
  padding: 16px;
  border-radius: 24px;
  background: linear-gradient(180deg, rgba(12, 34, 53, 0.04), rgba(12, 34, 53, 0.02));
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.publish-media-panel {
  padding: 16px;
  border-radius: 20px;
  background: rgba(12, 34, 53, 0.03);
  border: 1px solid rgba(12, 34, 53, 0.06);
}

.publish-media-panel--flat {
  background: rgba(12, 34, 53, 0.02);
}

.publish-media-head,
.publish-phone-header,
.media-thumb-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.publish-media-grid,
.publish-inline-assets {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.publish-media-grid--unified {
  align-items: stretch;
}

.asset-upload-tile,
.media-thumb,
.mini-media-thumb {
  width: 112px;
  min-height: 112px;
  border-radius: 18px;
  border: 1px dashed rgba(12, 34, 53, 0.12);
  background: rgba(255, 255, 255, 0.8);
  overflow: hidden;
}

.asset-upload-tile {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 6px;
  padding: 14px;
  cursor: pointer;
  color: var(--text-subtle);
}

.asset-upload-tile--wide {
  width: 148px;
  min-height: 148px;
}

.asset-upload-tile strong {
  color: var(--brand-ink);
}

.cover-tile,
.cover-thumb {
  width: 148px;
  min-height: 148px;
}

.media-thumb,
.mini-media-thumb {
  position: relative;
}

.media-thumb img,
.mini-media-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.media-thumb-meta {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  padding: 8px 10px;
  background: linear-gradient(180deg, rgba(12, 34, 53, 0), rgba(12, 34, 53, 0.72));
  color: #fff;
}

.media-thumb-meta span {
  font-size: 12px;
}

.media-thumb--unified {
  width: 148px;
  min-height: 148px;
}

.media-thumb-meta--stacked {
  align-items: flex-start;
  flex-direction: column;
}

.media-thumb-badges {
  display: flex;
  align-items: center;
  gap: 8px;
}

.media-thumb-role {
  display: inline-flex;
  align-items: center;
  padding: 4px 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.18);
  font-size: 11px;
  letter-spacing: 0.02em;
}

.media-thumb-role--cover {
  background: rgba(93, 144, 255, 0.36);
}

.mini-upload-tile {
  width: 96px;
  min-height: 96px;
}

.mini-media-thumb {
  width: 96px;
  min-height: 96px;
}

.publish-inline-media {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.topic-chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.topic-chip {
  padding: 6px 10px;
  border-radius: 999px;
  background: rgba(12, 34, 53, 0.05);
  color: var(--text-subtle);
  font-size: 12px;
}

.phone-frame {
  min-height: 560px;
  padding: 14px;
  border-radius: 36px;
  background: #fff;
  border: 8px solid rgba(12, 34, 53, 0.75);
  box-shadow: 0 18px 36px rgba(12, 34, 53, 0.12);
}

.compose-phone-frame {
  width: min(100%, 372px);
  margin: 0 auto;
  min-height: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.phone-status-bar {
  text-align: center;
  color: var(--brand-ink);
  font-weight: 700;
  margin-bottom: 10px;
}

.phone-cover {
  height: 320px;
  border-radius: 24px;
  overflow: hidden;
  background: rgba(12, 34, 53, 0.04);
}

.phone-cover-upload {
  width: 100%;
  display: block;
}

.phone-cover-editable {
  position: relative;
  cursor: pointer;
  transition: transform 0.2s ease, box-shadow 0.2s ease;
}

.phone-cover-editable:hover {
  transform: translateY(-1px);
  box-shadow: 0 12px 24px rgba(12, 34, 53, 0.12);
}

.phone-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.phone-cover-overlay {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 18px 16px 14px;
  background: linear-gradient(180deg, rgba(12, 34, 53, 0), rgba(12, 34, 53, 0.72));
  color: #fff;
}

.phone-cover-overlay strong {
  font-size: 14px;
  font-weight: 700;
}

.phone-cover-overlay span {
  font-size: 12px;
  opacity: 0.86;
}

.phone-cover-placeholder {
  height: 100%;
  display: grid;
  place-items: center;
  text-align: center;
  color: var(--text-subtle);
  padding: 24px;
}

.phone-note-body {
  padding: 16px 6px 4px;
}

.editable-phone-note-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 10px 6px 2px;
}

.phone-note-body strong {
  display: block;
  color: var(--brand-ink);
  font-size: 16px;
  line-height: 1.6;
}

.phone-note-body p {
  margin-top: 10px;
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.8;
}

.phone-title-input :deep(.el-input__wrapper),
.phone-topic-input :deep(.el-input__wrapper) {
  background: transparent;
  box-shadow: none;
  padding: 0;
}

.phone-title-input :deep(.el-input__inner) {
  font-size: 22px;
  line-height: 1.35;
  font-weight: 700;
  color: var(--brand-ink);
}

.phone-body-input :deep(.el-textarea__inner) {
  min-height: 170px !important;
  padding: 0;
  border: none;
  resize: none;
  background: transparent;
  box-shadow: none;
  color: var(--text-subtle);
  font-size: 14px;
  line-height: 1.85;
}

.phone-body-input :deep(.el-input__count) {
  background: transparent;
  color: var(--text-subtle);
  right: 0;
}

.phone-topic-input :deep(.el-input__wrapper) {
  padding: 10px 14px;
  border-radius: 999px;
  background: rgba(12, 34, 53, 0.04);
}

.phone-topic-input :deep(.el-input__inner) {
  color: var(--text-subtle);
  font-size: 13px;
}

.preview-topics {
  margin-top: 0;
}

.preview-line span {
  color: var(--text-subtle);
  font-size: 12px;
}

.preview-line strong {
  color: var(--brand-ink);
  font-size: 13px;
  font-weight: 600;
}

.field-stack {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field-span-2 {
  grid-column: 1 / -1;
}

.compose-merge-field {
  margin-bottom: 14px;
}

.compose-merge-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.inline-switch {
  align-items: flex-start;
}

.hint {
  color: var(--text-subtle);
  font-size: 12px;
}

.readonly-metric {
  min-height: 32px;
  display: inline-flex;
  align-items: center;
  padding: 6px 12px;
  border-radius: 10px;
  background: rgba(12, 34, 53, 0.06);
  color: #17263f;
  font-size: 13px;
  font-weight: 700;
}

.summary-descriptions {
  margin-bottom: 4px;
}

.wizard-dock {
  position: sticky;
  bottom: 16px;
  z-index: 8;
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(280px, 0.9fr) auto;
  gap: 16px;
  align-items: center;
  padding: 16px 18px;
  border-radius: 24px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(255, 255, 255, 0.92);
  backdrop-filter: blur(18px);
  box-shadow: 0 18px 40px rgba(12, 34, 53, 0.12);
}

.wizard-dock-summary p {
  margin-top: 8px;
  color: var(--text-subtle);
  font-size: 13px;
  line-height: 1.7;
}

.wizard-dock-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(92px, 1fr));
  gap: 10px;
}

.wizard-dock-stat {
  padding: 12px 14px;
  border-radius: 16px;
  background: rgba(12, 34, 53, 0.04);
}

.wizard-dock-actions {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}

.check-item strong {
  display: block;
  color: var(--brand-ink);
}

.check-item span {
  display: block;
  margin-top: 8px;
}

.progress-panel :deep(.el-card__body) {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.history-panel :deep(.el-card__body) {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.progress-hero-shell {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(320px, 0.85fr);
  gap: 16px;
}

.progress-hero-main,
.progress-hero-side {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.progress-hero-main {
  padding: 20px;
  border-radius: 24px;
  background: linear-gradient(135deg, rgba(12, 34, 53, 0.06), rgba(105, 167, 255, 0.06));
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.progress-hero-side {
  padding: 18px;
  border-radius: 24px;
  background: rgba(12, 34, 53, 0.04);
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.progress-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.progress-meta-card--wide {
  grid-column: 1 / -1;
}

.progress-bar-wrap--embedded {
  background: rgba(255, 255, 255, 0.72);
}

.history-stack {
  gap: 16px;
}

.history-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.history-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 18px;
  border-radius: 20px;
  border: 1px solid rgba(12, 34, 53, 0.08);
  background: rgba(12, 34, 53, 0.035);
}

.history-item.active {
  border-color: rgba(91, 128, 247, 0.28);
  background: rgba(91, 128, 247, 0.08);
}

.history-main {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.history-head,
.history-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.history-meta {
  color: var(--text-subtle);
  font-size: 12px;
}

.progress-title {
  font-size: 26px;
  font-weight: 700;
  color: var(--brand-ink);
}

.progress-meta {
  flex-wrap: wrap;
  justify-content: flex-end;
}

.progress-stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.progress-stat-card.success strong {
  color: #1fa26c;
}

.progress-stat-card.failed strong {
  color: #d9535f;
}

.progress-stat-card.warning strong {
  color: #cf8b1f;
}

.failure-feedback-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.failure-feedback-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}

.failure-feedback-card,
.drawer-error-card {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(217, 83, 95, 0.18);
  background: rgba(217, 83, 95, 0.06);
}

.failure-feedback-head,
.drawer-error-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.failure-feedback-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.table-action-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.failure-reason-text,
.drawer-error-message,
.timeline-error {
  color: #b94755;
  font-size: 13px;
  line-height: 1.75;
}

.failure-reason-text,
.drawer-error-message {
  margin-top: 8px;
}

.failure-action-hint,
.drawer-error-action {
  margin-top: 8px;
  color: #7d5b16;
  font-size: 12px;
  line-height: 1.7;
}

.muted-inline,
.drawer-error-time {
  color: var(--text-subtle);
  font-size: 12px;
}

.progress-bar-wrap {
  padding: 18px;
  border-radius: 20px;
  background: rgba(12, 34, 53, 0.04);
}

.detail-toggle-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.live-progress-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.live-progress-head,
.live-card-meta,
.live-step-head,
.live-flow-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.live-device-select {
  min-width: 220px;
}

.live-progress-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr);
  gap: 16px;
}

.live-progress-card {
  padding: 18px;
  border-radius: 20px;
  background: rgba(12, 34, 53, 0.04);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.compact-error-card {
  margin-bottom: 4px;
}

.live-step-list,
.live-flow-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.live-step-item,
.live-flow-item {
  padding: 14px 16px;
  border-radius: 18px;
  background: #fff;
  border: 1px solid rgba(12, 34, 53, 0.08);
}

.live-step-message,
.live-step-time {
  font-size: 13px;
  line-height: 1.75;
}

.live-step-time {
  color: var(--text-subtle);
  margin-top: 6px;
}

.live-flow-item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 14px;
}

.live-flow-index {
  min-width: 56px;
  height: 40px;
  border-radius: 14px;
  display: grid;
  place-items: center;
  font-weight: 700;
  color: var(--primary-color);
  background: rgba(91, 128, 247, 0.12);
}

.live-flow-item.is-completed {
  border-color: rgba(31, 162, 108, 0.18);
  background: rgba(31, 162, 108, 0.06);
}

.live-flow-item.is-running {
  border-color: rgba(207, 139, 31, 0.18);
  background: rgba(207, 139, 31, 0.06);
}

.live-flow-item.is-failed {
  border-color: rgba(217, 83, 95, 0.18);
  background: rgba(217, 83, 95, 0.06);
}

.live-flow-item.is-cancelled {
  border-color: rgba(95, 109, 130, 0.18);
  background: rgba(95, 109, 130, 0.06);
}

.task-actions {
  justify-content: flex-start;
}

.detail-block {
  margin-top: 4px;
}

.drawer-meta {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.timeline-head {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.timeline-error {
  margin-top: 6px;
}

@media (max-width: 1280px) {
  .register-command-deck,
  .launch-summary-grid,
  .launch-readiness-grid,
  .history-overview-grid,
  .progress-hero-shell,
  .progress-meta-grid,
  .register-hero-shell,
  .register-hero-flow,
  .register-hero-status-pills,
  .progress-stats-grid,
  .live-progress-grid,
  .source-mode-grid,
  .fresh-layout-grid,
	  .fresh-default-summary-grid,
	  .settings-overview-grid,
	  .bulk-import-grid,
	  .result-summary-grid,
	  .plan-grid,
	  .account-preview-grid,
	  .account-plan-summary-strip,
	  .account-plan-overview,
	  .publish-studio-shell,
	  .publish-inline-media,
	  .wizard-dock,
  .wizard-dock-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .stage-shell {
    grid-template-columns: 1fr;
  }

  .default-publish-shell {
    grid-template-columns: 1fr;
  }

  .launch-preview-row,
  .launch-preview-metrics {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 768px) {
  .register-command-deck,
  .launch-summary-grid,
  .launch-readiness-grid,
  .history-overview-grid,
  .progress-hero-shell,
  .progress-meta-grid,
  .register-hero-shell,
  .register-hero-flow,
  .register-hero-stat-grid,
  .register-hero-status-pills,
  .wizard-stepper,
  .aside-card-grid,
  .progress-stats-grid,
  .live-progress-grid,
  .source-mode-grid,
  .fresh-layout-grid,
	  .fresh-default-summary-grid,
	  .settings-overview-grid,
	  .bulk-import-grid,
	  .result-summary-grid,
	  .plan-grid,
	  .account-preview-grid,
	  .account-plan-summary-strip,
	  .account-plan-overview,
	  .publish-studio-shell,
	  .publish-inline-media,
	  .wizard-dock,
  .wizard-dock-stats,
  .toggle-grid,
  .inline-field-group,
  .settings-form-grid {
    grid-template-columns: 1fr;
  }

  .flow-card-item,
  .history-item,
  .wizard-panel-header,
  .stage-header,
  .progress-top {
    grid-template-columns: 1fr;
    flex-direction: column;
    align-items: flex-start;
  }

  .wizard-header-meta {
    width: 100%;
  }

  .register-step-focus {
    flex-direction: column;
    align-items: flex-start;
  }

  .register-step-focus__progress {
    width: 100%;
  }

  .toolbar-actions {
    width: 100%;
    flex-wrap: wrap;
  }

	  .settings-priority-panel,
	  .template-command-strip,
	  .settings-shell-head,
	  .register-hero-status-head,
	  .profile-avatar-uploader {
    flex-direction: column;
    align-items: flex-start;
  }

  .register-hero-copy h2 {
    font-size: 28px;
  }

  .stage-aside,
  .wizard-dock {
    position: static;
  }

  .wizard-dock-actions {
    width: 100%;
    justify-content: flex-start;
  }

  .progress-meta {
    justify-content: flex-start;
  }
}


/* --- redesign register board overrides --- */
.register-page :deep(.el-input__wrapper),
.register-page :deep(.el-select__wrapper),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__wrapper) {
  background: rgba(12, 21, 35, 0.92);
  color: #eef5ff;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08) !important;
}

.register-page :deep(.el-input__wrapper.is-focus),
.register-page :deep(.el-select__wrapper.is-focused),
.register-page :deep(.el-textarea__inner:focus),
.register-page :deep(.el-input-number__wrapper:focus-within) {
  box-shadow: inset 0 0 0 1px rgba(86, 140, 255, 0.54) !important;
}

.register-page :deep(.el-input__inner),
.register-page :deep(.el-select__selected-item),
.register-page :deep(.el-select__placeholder),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__decrease),
.register-page :deep(.el-input-number__increase) {
  color: #eef5ff;
}

.register-page :deep(.el-button:not(.el-button--primary)) {
  background: rgba(255, 255, 255, 0.04);
  border-color: rgba(255, 255, 255, 0.08);
  color: #eef5ff;
}

.register-page :deep(.el-card.is-always-shadow.panel-card.wizard-panel) {
  border-color: rgba(255, 255, 255, 0.08) !important;
  background:
    radial-gradient(circle at top right, rgba(88, 133, 255, 0.14), transparent 28%),
    linear-gradient(180deg, rgba(8, 14, 25, 0.98), rgba(12, 20, 34, 0.96)) !important;
  box-shadow: 0 20px 48px rgba(4, 9, 18, 0.28) !important;
}

.register-page :deep(.el-card.is-always-shadow.panel-card.wizard-panel > .el-card__header),
.register-page :deep(.el-card.is-always-shadow.panel-card.wizard-panel > .el-card__body) {
  background: transparent !important;
  border-bottom-color: rgba(255, 255, 255, 0.08) !important;
}

.register-page :deep(.el-button--primary) {
  --el-button-bg-color: #4d79ff;
  --el-button-border-color: #4d79ff;
}

.wizard-panel,
.register-command-deck,
.register-step-focus,
.wizard-step,
.source-mode-card,
.stage-aside,
.plan-card,
.plan-subcard,
.config-command-bar,
.common-template-shell,
.template-command-strip,
.settings-overview-card,
.launch-summary-card,
.history-overview-card,
.progress-meta-card,
.flow-card-item,
.insight-item,
.selected-device-item,
.config-summary-item,
.check-item,
.progress-stat-card,
.launch-aside-flow,
.launch-aside-flow-item,
.live-progress-card,
.settings-template-card,
.settings-panel-shell,
.account-plan-card,
.bulk-import-hint-card,
.wizard-dock {
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(10, 17, 29, 0.88);
  box-shadow: 0 20px 48px rgba(4, 9, 18, 0.28);
}

.wizard-panel {
  border-color: rgba(255, 255, 255, 0.08);
  background:
    radial-gradient(circle at top right, rgba(88, 133, 255, 0.14), transparent 28%),
    linear-gradient(180deg, rgba(8, 14, 25, 0.98), rgba(12, 20, 34, 0.96));
}

.wizard-panel :deep(.el-card__header),
.wizard-panel :deep(.el-card__body) {
  background: transparent;
  border-bottom-color: rgba(255, 255, 255, 0.08);
}

.section-title,
.stage-title,
.stage-title-small,
.plan-card-head strong,
.source-mode-head strong,
.flow-card-body strong,
.insight-item strong,
.config-summary-item strong,
.mini-stat-card strong,
.progress-stat-card strong,
.register-step-focus__copy strong,
.register-step-focus__progress-head strong,
.template-command-copy strong,
.settings-shell-head strong,
.aside-section-title,
.wizard-dock-label,
.launch-summary-card strong,
.history-overview-card strong,
.progress-meta-card strong {
  color: #f7fbff;
}

.section-subtitle,
.stage-subtitle,
.hint,
.register-note,
.flow-card-body p,
.insight-item span,
.config-summary-item span,
.mini-stat-card span,
.progress-stat-card span,
.register-step-focus__copy span,
.register-step-focus__copy p,
.register-step-focus__progress-head span,
.template-command-copy p,
.launch-summary-card span,
.launch-summary-card p,
.history-overview-card span,
.history-overview-card p,
.progress-meta-card span,
.progress-subtitle,
.progress-meta,
.wizard-dock-summary,
.wizard-step,
.source-mode-card p,
.stage-aside,
.settings-overview-card span,
.settings-overview-card p {
  color: rgba(223, 233, 247, 0.66);
}

.wizard-step-index,
.flow-card-index {
  background: rgba(88, 133, 255, 0.16);
  color: #dce7ff;
}

.wizard-step.active,
.source-mode-card.active {
  background: rgba(88, 133, 255, 0.16);
  border-color: rgba(109, 150, 255, 0.18);
}

.register-page :deep(.el-card),
.register-page :deep(.el-table),
.register-page :deep(.el-table__inner-wrapper),
.register-page :deep(.el-table tr),
.register-page :deep(.el-table th.el-table__cell),
.register-page :deep(.el-table td.el-table__cell) {
  background: transparent;
}

.register-page :deep(.el-table th.el-table__cell),
.register-page :deep(.el-table td.el-table__cell),
.register-page :deep(.el-checkbox__label),
.register-page :deep(.el-radio__label),
.register-page :deep(.el-form-item__label) {
  color: #eef5ff;
}

.register-page :deep(.el-checkbox-button__inner) {
  border-color: rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
  color: #eef5ff;
}



/* --- design pass 2: lighter registration scaffolding --- */
.wizard-panel {
  border: 0 !important;
  background: transparent !important;
  box-shadow: none !important;
}

.wizard-panel :deep(.el-card__header) {
  padding-left: 0;
  padding-right: 0;
}

.wizard-panel :deep(.el-card__body) {
  padding-left: 0;
  padding-right: 0;
}

.wizard-stepper {
  padding: 6px;
  border-radius: 22px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
}

.wizard-step {
  border: 0;
  background: transparent;
  box-shadow: none;
}

.register-step-focus {
  padding: 14px 0 0;
  border: 0;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 0;
  background: transparent;
}

.plan-card,
.plan-subcard,
.stage-aside,
.settings-panel-shell,
.wizard-dock {
  box-shadow: none;
}


/* --- redesign v4: premium registration control board --- */
.register-page {
  gap: 18px;
}

.register-page::before {
  inset: -32px 0 auto;
  height: 220px;
  opacity: 0.58;
}

.wizard-panel :deep(.el-card__header) {
  padding-top: 0;
  padding-bottom: 10px;
}

.wizard-panel :deep(.el-card__body) {
  gap: 18px;
}

.wizard-panel-header {
  align-items: center;
  gap: 12px;
}

.section-title {
  color: rgba(223, 233, 247, 0.58);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.section-subtitle {
  margin-top: 6px;
  max-width: 720px;
  color: rgba(223, 233, 247, 0.7);
  font-size: 13px;
  line-height: 1.6;
}

.toolbar-actions {
  gap: 8px;
}

.toolbar-actions :deep(.el-button) {
  min-height: 38px;
}

.register-command-deck {
  grid-template-columns: minmax(0, 1.08fr) minmax(300px, 0.92fr);
  gap: 18px;
  padding: 20px 22px;
  margin-bottom: 10px;
  border-radius: 28px;
}

.register-command-deck .workspace-main {
  gap: 12px;
}

.register-command-deck .workspace-title {
  max-width: 16ch;
  font-size: clamp(24px, 2.6vw, 32px);
  line-height: 1.08;
  text-wrap: balance;
}

.register-command-deck .workspace-note {
  max-width: 520px;
  font-size: 13px;
  line-height: 1.62;
}

.register-command-deck .workspace-chip-row {
  gap: 8px;
}

.register-command-deck .workspace-chip {
  min-height: 30px;
  padding: 0 10px;
  font-size: 11px;
}

.register-hero-actions {
  gap: 10px;
}

.register-hero-actions :deep(.el-button) {
  min-height: 42px;
}

.register-hero-flow {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.register-hero-flow-item {
  padding: 10px 12px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.04);
  border-color: rgba(255, 255, 255, 0.06);
}

.register-hero-flow-item span {
  font-size: 11px;
}

.register-hero-flow-item strong {
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.45;
}

.register-command-deck .workspace-stat-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  align-content: start;
}

.register-command-deck .workspace-stat {
  min-height: 0;
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
}

.register-command-deck .workspace-stat span,
.register-command-deck .workspace-stat small {
  display: block;
  color: rgba(223, 233, 247, 0.6);
}

.register-command-deck .workspace-stat span {
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.register-command-deck .workspace-stat strong {
  display: block;
  margin-top: 8px;
  color: #f7fbff;
  font-size: 24px;
  line-height: 1;
  letter-spacing: -0.04em;
}

.register-command-deck .workspace-stat small {
  margin-top: 8px;
  font-size: 12px;
  line-height: 1.55;
}

.register-step-focus {
  gap: 14px;
  padding-top: 12px;
}

.register-step-focus__copy strong {
  font-size: 18px;
}

.register-step-focus__copy p {
  margin-top: 6px;
  max-width: 560px;
  font-size: 12px;
  line-height: 1.58;
}

.register-step-focus__progress {
  padding: 12px 14px;
  border-radius: 16px;
}

.wizard-stepper {
  gap: 8px;
  padding: 4px;
  border-radius: 20px;
}

.wizard-step {
  min-height: 48px;
  justify-content: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 16px;
}

.wizard-step-index {
  width: 34px;
  height: 34px;
  border-radius: 12px;
}

.stage-shell {
  gap: 18px;
}

.stage-header {
  align-items: center;
}

.stage-title {
  font-size: 20px;
  letter-spacing: -0.03em;
}

.stage-subtitle {
  margin-top: 6px;
  max-width: 560px;
  font-size: 12px;
  line-height: 1.58;
}

.source-mode-card {
  min-height: 0;
}

@media (max-width: 1360px) {
  .register-command-deck {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 960px) {
  .register-command-deck .workspace-stat-grid,
  .register-hero-flow {
    grid-template-columns: 1fr;
  }
}

/* --- redesign v7 editorial white batch register --- */
.register-page {
  color: #14171a;
}

.register-page::before {
  display: none;
}

.wizard-panel,
.register-command-deck,
.register-step-focus,
.wizard-step,
.source-mode-card,
.history-panel,
.progress-panel,
.live-progress-panel,
.stage-shell :deep(.el-card),
.confirm-shell :deep(.el-card),
.config-shell :deep(.el-card) {
  border: 1px solid rgba(17, 24, 39, 0.06);
  box-shadow: none;
}

.wizard-panel,
.history-panel,
.progress-panel {
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.wizard-panel :deep(.el-card__header),
.wizard-panel :deep(.el-card__body),
.history-panel :deep(.el-card__header),
.history-panel :deep(.el-card__body),
.progress-panel :deep(.el-card__header),
.progress-panel :deep(.el-card__body) {
  background: #ffffff;
}

.section-title,
.aside-section-title {
  color: #7a8695;
}

.section-subtitle,
.register-step-focus__copy span,
.register-step-focus__copy p,
.register-step-focus__progress-head span,
.source-mode-card p {
  color: rgba(15, 23, 42, 0.68);
}

.register-command-deck {
  background: linear-gradient(180deg, #ffffff 0%, #fbfbf8 100%);
}

.register-command-deck .workspace-title,
.register-step-focus__copy strong,
.register-step-focus__progress-head strong,
.stage-title {
  color: #111111;
}

.register-command-deck .workspace-chip {
  border-color: rgba(17, 24, 39, 0.07);
  background: #ffffff;
  color: #5f6c7b;
}

.register-hero-flow-item,
.register-command-deck .workspace-stat,
.register-step-focus,
.source-mode-card,
.live-progress-panel,
.wizard-step {
  background: #fbfbf8;
}

.wizard-stepper {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
}

.wizard-step {
  color: #6b7786;
}

.wizard-step-index {
  background: #ffffff;
  color: #111111;
}

.wizard-step.active,
.source-mode-card.active {
  border-color: rgba(183, 255, 44, 0.28);
  background: rgba(183, 255, 44, 0.16);
}

.wizard-step.completed {
  background: #f5f5f2;
}

.register-step-focus__tag {
  border-color: rgba(17, 24, 39, 0.06);
  background: #f5f5f2;
  color: #111111;
}

.register-page :deep(.el-input__wrapper),
.register-page :deep(.el-select__wrapper),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__wrapper) {
  background: #ffffff !important;
  box-shadow: inset 0 0 0 1px rgba(17, 24, 39, 0.08) !important;
}

/* --- redesign v8 white batch register cleanup --- */
.register-page .stage-shell {
  padding: 18px;
  border-radius: 28px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.register-page .stage-main,
.register-page .stage-aside {
  gap: 16px;
}

.register-page .plan-card,
.register-page .plan-subcard,
.register-page .settings-overview-card,
.register-page .wave-preview-item,
.register-page .pipeline-node,
.register-page .selected-device-item,
.register-page .mini-stat-card,
.register-page .aside-section,
.register-page .notice-banner,
.register-page .config-command-bar,
.register-page .bulk-import-hint-card,
.register-page .import-summary-bar,
.register-page .account-plan-summary-strip,
.register-page .account-editor-pane,
.register-page .launch-summary-card,
.register-page .launch-readiness-shell,
.register-page .launch-check-item,
.register-page .launch-preview-row,
.register-page .wizard-dock,
.register-page .wizard-dock-stat,
.register-page .detail-block,
.register-page .check-item,
.register-page .profile-avatar-stage,
.register-page .launch-preview-avatar {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  box-shadow: none;
}

.register-page .plan-card,
.register-page .detail-block,
.register-page .launch-readiness-shell,
.register-page .wizard-dock {
  border-radius: 24px;
}

.register-page .settings-overview-card,
.register-page .bulk-import-hint-card,
.register-page .wave-preview-item,
.register-page .pipeline-node,
.register-page .selected-device-item,
.register-page .mini-stat-card,
.register-page .launch-summary-card,
.register-page .launch-check-item,
.register-page .launch-preview-row,
.register-page .wizard-dock-stat {
  border-radius: 18px;
}

.register-page .source-mode-head strong,
.register-page .plan-card-head strong,
.register-page .detail-title,
.register-page .launch-preview-copy strong,
.register-page .preview-line strong,
.register-page .wizard-dock-stat strong,
.register-page .mini-stat-card strong,
.register-page .settings-overview-card strong,
.register-page .bulk-import-hint-card strong,
.register-page .selected-device-item strong,
.register-page .pipeline-node,
.register-page .launch-summary-card strong {
  color: #111111;
}

.register-page .settings-overview-card span,
.register-page .settings-overview-card p,
.register-page .bulk-import-hint-card span,
.register-page .bulk-import-hint-card p,
.register-page .wave-preview-item span,
.register-page .selected-device-item span,
.register-page .wizard-dock-label,
.register-page .wizard-dock-summary p,
.register-page .wizard-dock-stat span,
.register-page .notice-banner,
.register-page .hint,
.register-page .stage-subtitle,
.register-page .preview-line span,
.register-page .launch-summary-card span,
.register-page .launch-summary-card p,
.register-page .check-item span,
.register-page .mini-stat-card span,
.register-page .import-summary-bar span {
  color: rgba(15, 23, 42, 0.68);
}

.register-page .config-command-bar,
.register-page .notice-banner,
.register-page .wizard-dock {
  background: #fcfcfa;
}

/* --- final polish: batch register control deck --- */
.register-page {
  position: relative;
  gap: 22px;
  padding-bottom: 24px;
  color: #eef5ff;
}

.register-page::before {
  display: block;
  inset: -64px -12px auto;
  height: 320px;
  background:
    radial-gradient(circle at 8% 0%, rgba(92, 121, 255, 0.24), transparent 30%),
    radial-gradient(circle at 88% 10%, rgba(255, 255, 255, 0.08), transparent 26%),
    linear-gradient(180deg, rgba(255, 255, 255, 0.06), transparent 82%);
  opacity: 1;
}

.wizard-panel {
  background: transparent;
  box-shadow: none;
}

.wizard-panel :deep(.el-card__header) {
  padding: 0 2px 12px;
  background: transparent;
}

.wizard-panel :deep(.el-card__body) {
  gap: 22px;
  padding-left: 0;
  padding-right: 0;
  background: transparent;
}

.wizard-panel-header {
  position: relative;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  padding: 4px 4px 0;
}

.section-title {
  color: rgba(206, 218, 237, 0.56);
}

.section-subtitle {
  max-width: 60ch;
  color: rgba(222, 229, 241, 0.72);
  font-size: 13px;
  line-height: 1.64;
}

.toolbar-actions {
  justify-content: flex-end;
  gap: 10px;
}

.toolbar-actions :deep(.el-tag) {
  min-height: 38px;
  padding: 0 14px;
  border-color: rgba(255, 255, 255, 0.08) !important;
  background: rgba(255, 255, 255, 0.04) !important;
  color: #f5f8ff !important;
}

.register-page :deep(.el-button--primary) {
  background: linear-gradient(135deg, #5c7cff, #738bff) !important;
  border-color: transparent !important;
  color: #ffffff !important;
  box-shadow: 0 18px 32px rgba(76, 108, 255, 0.24);
}

.register-page :deep(.el-button--primary:hover),
.register-page :deep(.el-button--primary:focus) {
  background: linear-gradient(135deg, #6b88ff, #869aff) !important;
  border-color: transparent !important;
}

.register-page :deep(.el-button:not(.el-button--primary)) {
  background: rgba(255, 255, 255, 0.04) !important;
  border-color: rgba(255, 255, 255, 0.08) !important;
  color: #eef5ff !important;
  box-shadow: none;
}

.register-page :deep(.el-button:not(.el-button--primary):hover),
.register-page :deep(.el-button:not(.el-button--primary):focus) {
  background: rgba(255, 255, 255, 0.08) !important;
  border-color: rgba(140, 158, 255, 0.24) !important;
  color: #ffffff !important;
}

.register-page :deep(.el-input__wrapper),
.register-page :deep(.el-select__wrapper),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__wrapper) {
  background: rgba(255, 255, 255, 0.04) !important;
  color: #eef5ff !important;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.1) !important;
}

.register-page :deep(.el-input__wrapper.is-focus),
.register-page :deep(.el-select__wrapper.is-focused),
.register-page :deep(.el-textarea__inner:focus),
.register-page :deep(.el-input-number__wrapper:focus-within) {
  box-shadow: inset 0 0 0 1px rgba(116, 139, 255, 0.72), 0 0 0 4px rgba(92, 121, 255, 0.12) !important;
}

.register-page :deep(.el-input__inner),
.register-page :deep(.el-select__selected-item),
.register-page :deep(.el-select__placeholder),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__decrease),
.register-page :deep(.el-input-number__increase),
.register-page :deep(.el-checkbox__label),
.register-page :deep(.el-radio__label),
.register-page :deep(.el-form-item__label) {
  color: #eef5ff !important;
}

.register-page :deep(.el-tag) {
  border-color: rgba(255, 255, 255, 0.08) !important;
  background: rgba(255, 255, 255, 0.06) !important;
}

.register-command-deck {
  position: relative;
  overflow: hidden;
  grid-template-columns: minmax(0, 1.06fr) minmax(330px, 0.94fr);
  gap: 24px;
  padding: 28px;
  margin-bottom: 0;
  border-radius: 32px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background:
    radial-gradient(circle at 0% 0%, rgba(92, 121, 255, 0.22), transparent 28%),
    radial-gradient(circle at 100% 0%, rgba(255, 255, 255, 0.08), transparent 32%),
    linear-gradient(180deg, rgba(8, 13, 22, 0.98), rgba(10, 16, 28, 0.92));
  box-shadow: 0 30px 90px rgba(0, 0, 0, 0.34), inset 0 1px 0 rgba(255, 255, 255, 0.04);
}

.register-command-deck::before {
  content: '';
  position: absolute;
  inset: auto -12% -60% 42%;
  height: 360px;
  background: radial-gradient(circle, rgba(92, 121, 255, 0.24), transparent 58%);
  pointer-events: none;
}

.register-command-deck .workspace-main,
.register-command-deck .workspace-stat-grid {
  position: relative;
  z-index: 1;
}

.register-command-deck .workspace-main {
  gap: 14px;
}

.register-command-deck .workspace-kicker {
  min-height: 34px;
  padding: 0 14px;
  border-color: rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.05);
  color: rgba(244, 248, 255, 0.88);
  letter-spacing: 0.18em;
}

.register-command-deck .workspace-title {
  max-width: 11ch;
  color: #f7fbff;
  font-size: clamp(36px, 4vw, 54px);
  line-height: 0.94;
  letter-spacing: -0.065em;
  text-wrap: balance;
}

.register-command-deck .workspace-note {
  max-width: 56ch;
  color: rgba(223, 233, 247, 0.76);
  font-size: 14px;
  line-height: 1.72;
}

.register-command-deck .workspace-chip-row {
  gap: 10px;
}

.register-command-deck .workspace-chip {
  min-height: 34px;
  padding: 0 14px;
  border-color: rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.06);
  color: rgba(238, 244, 255, 0.78);
  font-size: 12px;
}

.register-hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding-top: 8px;
}

.register-hero-actions :deep(.el-button) {
  min-height: 46px;
  padding-inline: 20px;
  border-radius: 16px;
}

.register-hero-flow {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-top: 4px;
}

.register-hero-flow-item {
  position: relative;
  padding: 14px 16px;
  border-radius: 20px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(10px);
}

.register-hero-flow-item::before {
  content: '';
  position: absolute;
  top: 0;
  left: 16px;
  right: 16px;
  height: 2px;
  border-radius: 999px;
  background: linear-gradient(90deg, rgba(108, 146, 255, 0.92), rgba(255, 255, 255, 0.18));
}

.register-hero-flow-item span {
  display: block;
  color: rgba(208, 220, 239, 0.62);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.register-hero-flow-item strong {
  display: block;
  margin-top: 10px;
  color: #f7fbff;
  font-size: 14px;
  line-height: 1.45;
}

.register-command-deck .workspace-stat-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.register-command-deck .workspace-stat {
  min-height: 132px;
  padding: 18px;
  border-radius: 22px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.07), rgba(255, 255, 255, 0.03));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
}

.register-command-deck .workspace-stat:first-child {
  grid-column: 1 / -1;
  min-height: 148px;
  background: linear-gradient(135deg, rgba(91, 118, 255, 0.26), rgba(11, 17, 29, 0.96) 62%);
  border-color: rgba(144, 164, 255, 0.24);
}

.register-command-deck .workspace-stat span,
.register-command-deck .workspace-stat small {
  color: rgba(214, 223, 238, 0.68);
}

.register-command-deck .workspace-stat strong {
  margin-top: 10px;
  color: #f7fbff;
  font-size: clamp(28px, 3vw, 40px);
  line-height: 0.96;
  letter-spacing: -0.05em;
}

.register-command-deck .workspace-stat small {
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.58;
}

.register-step-focus {
  align-items: stretch;
  gap: 20px;
  padding: 18px 20px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 26px;
  background: linear-gradient(180deg, rgba(10, 16, 26, 0.92), rgba(10, 15, 24, 0.84));
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.18);
}

.register-step-focus__copy {
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.register-step-focus__copy span,
.register-step-focus__progress-head span {
  color: rgba(205, 217, 236, 0.58);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.register-step-focus__copy strong,
.register-step-focus__progress-head strong {
  color: #f7fbff;
}

.register-step-focus__copy strong {
  font-size: 20px;
}

.register-step-focus__copy p {
  margin-top: 8px;
  max-width: 64ch;
  color: rgba(219, 227, 241, 0.7);
  font-size: 13px;
  line-height: 1.62;
}

.register-step-focus__tag {
  margin-top: 12px;
  border-color: rgba(129, 147, 255, 0.2);
  background: rgba(92, 121, 255, 0.12);
  color: #dbe6ff;
}

.register-step-focus__progress {
  align-self: center;
  width: min(360px, 100%);
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
  box-shadow: none;
}

.register-step-focus :deep(.el-progress-bar__outer) {
  background: rgba(255, 255, 255, 0.08) !important;
}

.register-step-focus :deep(.el-progress-bar__inner) {
  background: linear-gradient(90deg, #78a2ff, #8cf2d2) !important;
}

.wizard-stepper {
  gap: 12px;
  padding: 0;
  border: 0;
  background: transparent;
}

.wizard-step {
  position: relative;
  min-height: 78px;
  justify-content: flex-start;
  gap: 12px;
  padding: 16px 18px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 24px;
  background: linear-gradient(180deg, rgba(10, 16, 26, 0.82), rgba(9, 14, 23, 0.78));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.03);
  color: rgba(231, 238, 248, 0.72);
  transition: transform 180ms ease, border-color 180ms ease, background 180ms ease, box-shadow 180ms ease;
}

.wizard-step:hover {
  transform: translateY(-1px);
  border-color: rgba(135, 155, 255, 0.22);
}

.wizard-step.active {
  background: linear-gradient(135deg, rgba(92, 121, 255, 0.24), rgba(11, 17, 28, 0.94) 65%);
  border-color: rgba(144, 164, 255, 0.28);
  box-shadow: 0 18px 36px rgba(32, 47, 96, 0.18);
  color: #ffffff;
}

.wizard-step.completed:not(.active) {
  border-color: rgba(92, 191, 157, 0.18);
  background: linear-gradient(180deg, rgba(10, 17, 27, 0.84), rgba(10, 15, 24, 0.76));
}

.wizard-step-index {
  width: 40px;
  height: 40px;
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.06);
  color: #f7fbff;
}

.wizard-step span:last-child {
  font-size: 15px;
  font-weight: 700;
  letter-spacing: -0.01em;
}

.stage-shell {
  gap: 24px;
}

.stage-main,
.stage-aside {
  gap: 18px;
}

.stage-aside,
.history-panel,
.progress-panel,
.live-progress-panel {
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: linear-gradient(180deg, rgba(10, 16, 26, 0.9), rgba(9, 14, 23, 0.84));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.03);
}

.stage-header {
  align-items: center;
  padding: 2px 2px 0;
}

.stage-title,
.aside-section-title {
  color: #f7fbff;
  font-size: 24px;
  letter-spacing: -0.04em;
}

.stage-subtitle {
  max-width: 64ch;
  color: rgba(218, 227, 241, 0.68);
  font-size: 13px;
  line-height: 1.66;
}

.source-mode-grid,
.fresh-layout-grid {
  gap: 18px;
}

.source-mode-card {
  position: relative;
  overflow: hidden;
  min-height: 188px;
  padding: 22px;
  border-radius: 26px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: linear-gradient(180deg, rgba(10, 16, 26, 0.9), rgba(9, 14, 23, 0.84));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.03);
}

.source-mode-card::before {
  content: '';
  position: absolute;
  inset: auto -30px -54px auto;
  width: 140px;
  height: 140px;
  border-radius: 999px;
  background: radial-gradient(circle, rgba(255, 255, 255, 0.08), transparent 68%);
  pointer-events: none;
}

.source-mode-card.active {
  border-color: rgba(144, 164, 255, 0.28);
  background: linear-gradient(135deg, rgba(92, 121, 255, 0.18), rgba(10, 15, 24, 0.94) 62%);
  box-shadow: 0 18px 36px rgba(32, 47, 96, 0.18);
}

.source-mode-head strong {
  color: #f7fbff;
  font-size: 18px;
  letter-spacing: -0.02em;
}

.source-mode-card p {
  color: rgba(221, 228, 241, 0.68);
  font-size: 13px;
  line-height: 1.78;
}

.plan-card,
.plan-subcard,
.settings-panel-shell,
.settings-overview-card,
.bulk-import-hint-card,
.account-preview-card,
.result-summary-card,
.nurture-task-card,
.live-progress-card,
.live-step-item,
.live-flow-item,
.history-item {
  border-radius: 26px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: linear-gradient(180deg, rgba(10, 16, 26, 0.9), rgba(9, 14, 23, 0.84));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.03);
}

.plan-card,
.plan-subcard {
  padding: 22px;
}

.plan-subcard {
  background: rgba(255, 255, 255, 0.04);
}

.plan-card-head strong,
.settings-overview-card strong,
.bulk-import-hint-card strong,
.result-summary-card strong,
.history-item strong,
.live-flow-item strong {
  color: #f7fbff;
}

.hint,
.mini-field-label,
.settings-overview-card span,
.settings-overview-card p,
.bulk-import-hint-card span,
.bulk-import-hint-card p,
.result-summary-card span,
.result-summary-card p,
.history-meta,
.muted-inline,
.drawer-meta,
.drawer-error-time {
  color: rgba(211, 221, 236, 0.64);
}

.slot-selector :deep(.el-checkbox-button__inner) {
  min-height: 42px;
  padding-inline: 16px;
  border-radius: 14px;
  border-color: rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
  color: #eef5ff;
  box-shadow: none;
}

.slot-selector :deep(.el-checkbox-button.is-checked .el-checkbox-button__inner) {
  background: linear-gradient(135deg, #5c7cff, #738bff);
  border-color: transparent;
  color: #ffffff;
  box-shadow: 0 12px 24px rgba(76, 108, 255, 0.22);
}

.scale-preset-row :deep(.el-button) {
  min-height: 38px;
}

.batch-planning-grid {
  gap: 14px;
}

@media (max-width: 1360px) {
  .register-command-deck {
    grid-template-columns: 1fr;
  }

  .register-command-deck .workspace-title {
    max-width: none;
  }

  .register-command-deck .workspace-stat:first-child {
    grid-column: auto;
  }
}

@media (max-width: 960px) {
  .wizard-panel-header,
  .register-step-focus {
    align-items: flex-start;
    flex-direction: column;
  }

  .toolbar-actions {
    justify-content: flex-start;
  }

  .register-command-deck {
    padding: 24px 20px;
  }

  .register-hero-flow,
  .register-command-deck .workspace-stat-grid,
  .source-mode-grid,
  .fresh-layout-grid {
    grid-template-columns: 1fr;
  }

  .register-step-focus__progress {
    width: 100%;
    align-self: stretch;
  }
}

@media (max-width: 768px) {
  .register-command-deck {
    padding: 22px 18px;
    border-radius: 26px;
  }

  .register-command-deck .workspace-title {
    font-size: clamp(30px, 12vw, 42px);
  }

  .wizard-step {
    min-height: 66px;
    padding: 14px 16px;
  }

  .source-mode-card,
  .plan-card,
  .plan-subcard {
    padding: 18px;
    border-radius: 22px;
  }

  .stage-title,
  .aside-section-title {
    font-size: 21px;
  }
}

/* --- redesign v9 final white register override --- */
.register-page {
  color: #14171a;
}

.register-page::before {
  display: none;
}

.wizard-panel,
.wizard-panel :deep(.el-card__header),
.wizard-panel :deep(.el-card__body) {
  background: transparent;
  box-shadow: none;
}

.register-command-deck,
.register-step-focus,
.stage-shell,
.history-panel,
.progress-panel,
.live-progress-panel {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.register-command-deck,
.register-step-focus,
.history-panel,
.progress-panel,
.live-progress-panel {
  color: #14171a;
}

.section-title,
.aside-section-title {
  color: #7a8695;
}

.section-subtitle,
.hint,
.mini-field-label,
.settings-overview-card span,
.settings-overview-card p,
.bulk-import-hint-card span,
.bulk-import-hint-card p,
.result-summary-card span,
.result-summary-card p,
.history-meta,
.muted-inline,
.drawer-meta,
.drawer-error-time,
.wizard-dock-label,
.wizard-dock-summary p,
.wizard-dock-stat span {
  color: rgba(15, 23, 42, 0.68);
}

.register-page :deep(.el-button--primary) {
  background: #161616 !important;
  border-color: #161616 !important;
  color: #ffffff !important;
  box-shadow: none !important;
}

.register-page :deep(.el-button--primary:hover),
.register-page :deep(.el-button--primary:focus) {
  background: #000000 !important;
  border-color: #000000 !important;
}

.register-page :deep(.el-button:not(.el-button--primary)) {
  background: #ffffff !important;
  border-color: rgba(17, 24, 39, 0.08) !important;
  color: #111111 !important;
}

.toolbar-actions :deep(.el-tag) {
  border-color: rgba(17, 24, 39, 0.06) !important;
  background: #f5f5f2 !important;
  color: #111111 !important;
}

.register-hero-flow-item,
.register-command-deck .workspace-stat,
.plan-card,
.plan-subcard,
.settings-overview-card,
.bulk-import-hint-card,
.result-summary-card,
.history-item,
.nurture-task-card,
.live-progress-card,
.live-step-item,
.live-flow-item,
.source-mode-card,
.wizard-step,
.wizard-dock,
.wizard-dock-stat {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  box-shadow: none;
}

.plan-card-head strong,
.settings-overview-card strong,
.bulk-import-hint-card strong,
.result-summary-card strong,
.history-item strong,
.live-flow-item strong,
.stage-title,
.register-command-deck .workspace-title,
.register-step-focus__copy strong,
.register-step-focus__progress-head strong {
  color: #111111;
}

.source-mode-card.active,
.wizard-step.active {
  border-color: rgba(183, 255, 44, 0.28);
  background: rgba(183, 255, 44, 0.16);
}

.slot-selector :deep(.el-checkbox-button__inner) {
  border-color: rgba(17, 24, 39, 0.08);
  background: #ffffff;
  color: #111111;
}

.slot-selector :deep(.el-checkbox-button.is-checked .el-checkbox-button__inner) {
  background: rgba(183, 255, 44, 0.24);
  border-color: rgba(183, 255, 44, 0.28);
  color: #111111;
  box-shadow: none;
}

/* --- redesign v10 editorial white register finishing --- */
.register-page .wizard-panel,
.register-page .history-panel,
.register-page .progress-panel {
  border: none;
  background: transparent;
  box-shadow: none;
}

.register-page .wizard-panel :deep(.el-card__header),
.register-page .wizard-panel :deep(.el-card__body),
.register-page .history-panel :deep(.el-card__header),
.register-page .history-panel :deep(.el-card__body),
.register-page .progress-panel :deep(.el-card__header),
.register-page .progress-panel :deep(.el-card__body) {
  background: transparent;
  box-shadow: none;
}

.register-page .wizard-panel-header,
.register-page .toolbar-row {
  align-items: flex-start;
}

.register-page .register-command-deck .workspace-kicker,
.register-page .register-command-deck .workspace-note,
.register-page .register-command-deck .workspace-chip,
.register-page .register-command-deck .workspace-stat span,
.register-page .register-command-deck .workspace-stat small,
.register-page .register-hero-flow-item span,
.register-page .section-subtitle,
.register-page .stage-subtitle,
.register-page .detail-title,
.register-page .register-note,
.register-page .check-item span,
.register-page .launch-summary-card span,
.register-page .launch-summary-card p,
.register-page .history-overview-card span,
.register-page .history-overview-card p,
.register-page .progress-meta-card span,
.register-page .progress-stat-card span,
.register-page .history-meta,
.register-page .live-step-message,
.register-page .live-step-time,
.register-page .live-flow-item .hint,
.register-page .result-identity-cell span {
  color: rgba(15, 23, 42, 0.66);
}

.register-page .register-command-deck,
.register-page .register-step-focus,
.register-page .launch-readiness-shell,
.register-page .launch-preview-block,
.register-page .result-summary-panel,
.register-page .progress-hero-main,
.register-page .progress-hero-side,
.register-page .history-overview-card,
.register-page .progress-meta-card,
.register-page .progress-stat-card,
.register-page .launch-summary-card,
.register-page .launch-preview-row,
.register-page .launch-preview-metrics .preview-line,
.register-page .check-item,
.register-page .history-item,
.register-page .progress-bar-wrap,
.register-page .failure-feedback-card,
.register-page .drawer-error-card,
.register-page .live-progress-card,
.register-page .live-step-item,
.register-page .live-flow-item,
.register-page .result-summary-card,
.register-page .nurture-task-card,
.register-page .plan-card,
.register-page .plan-subcard,
.register-page .settings-overview-card,
.register-page .bulk-import-hint-card,
.register-page .wizard-dock,
.register-page .wizard-dock-stat {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  box-shadow: none;
}

.register-page .stage-shell,
.register-page .stage-aside,
.register-page .history-panel,
.register-page .progress-panel,
.register-page .live-progress-panel {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
  box-shadow: 0 16px 34px rgba(15, 23, 42, 0.03);
}

.register-page .register-command-deck {
  background: linear-gradient(180deg, #ffffff 0%, #fbfbf8 100%);
}

.register-page .register-command-deck .workspace-kicker {
  border-color: rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
  color: #6b7786;
}

.register-page .register-command-deck .workspace-title,
.register-page .register-command-deck .workspace-stat strong,
.register-page .register-hero-flow-item strong,
.register-page .stage-title,
.register-page .aside-section-title,
.register-page .source-mode-head strong,
.register-page .launch-summary-card strong,
.register-page .history-overview-card strong,
.register-page .progress-meta-card strong,
.register-page .progress-title,
.register-page .progress-stat-card strong,
.register-page .live-flow-item strong,
.register-page .result-summary-card strong,
.register-page .history-item strong,
.register-page .result-identity-cell strong,
.register-page .wizard-dock-summary strong,
.register-page .wizard-dock-stat strong,
.register-page .check-item strong {
  color: #111111;
}

.register-page .register-command-deck .workspace-chip {
  border-color: rgba(17, 24, 39, 0.07);
  background: #ffffff;
}

.register-page .register-hero-flow-item {
  border-color: rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  backdrop-filter: none;
}

.register-page .register-hero-flow-item::before {
  background: linear-gradient(90deg, rgba(183, 255, 44, 0.9), rgba(17, 24, 39, 0.08));
}

.register-page .register-command-deck .workspace-stat:first-child {
  background: #fbfbf8;
  border-color: rgba(17, 24, 39, 0.06);
}

.register-page .register-step-focus {
  background: #ffffff;
}

.register-page .register-step-focus__copy span,
.register-page .register-step-focus__progress-head span {
  color: #7a8695;
}

.register-page .register-step-focus__copy p {
  color: rgba(15, 23, 42, 0.66);
}

.register-page .register-step-focus__tag {
  border-color: rgba(183, 255, 44, 0.28);
  background: rgba(183, 255, 44, 0.18);
  color: #556b0b;
}

.register-page .register-step-focus__progress {
  border-color: rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
}

.register-page .register-step-focus :deep(.el-progress-bar__outer) {
  background: #edf0e6 !important;
}

.register-page .register-step-focus :deep(.el-progress-bar__inner) {
  background: linear-gradient(90deg, #a9d600, #d4ff64) !important;
}

.register-page .wizard-step {
  border-color: rgba(17, 24, 39, 0.06);
  background: #ffffff;
  color: #111111;
  box-shadow: none;
}

.register-page .wizard-step:hover {
  border-color: rgba(17, 24, 39, 0.12);
}

.register-page .wizard-step.active {
  border-color: rgba(183, 255, 44, 0.3);
  background: rgba(183, 255, 44, 0.18);
  color: #111111;
  box-shadow: none;
}

.register-page .wizard-step.completed:not(.active) {
  border-color: rgba(17, 24, 39, 0.08);
  background: #f5f5f2;
}

.register-page .wizard-step-index {
  background: #f1f2ed;
  color: #111111;
}

.register-page .source-mode-card {
  border-color: rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  box-shadow: none;
}

.register-page .source-mode-card::before {
  background: radial-gradient(circle, rgba(183, 255, 44, 0.2), transparent 70%);
}

.register-page .source-mode-card p {
  color: rgba(15, 23, 42, 0.68);
}

.register-page .source-mode-card.active {
  border-color: rgba(25, 28, 34, 0.14);
  background: linear-gradient(135deg, #2c313a 0%, #14171c 100%);
  box-shadow: none;
}

.register-page .source-mode-card.active .source-mode-head strong,
.register-page .source-mode-card.active p {
  color: #ffffff;
}

.register-page .launch-summary-card--primary {
  border-color: rgba(183, 255, 44, 0.28);
  background: linear-gradient(135deg, rgba(183, 255, 44, 0.2), #ffffff 72%);
}

.register-page .history-item.active {
  border-color: rgba(183, 255, 44, 0.28);
  background: rgba(183, 255, 44, 0.14);
}

.register-page .progress-stat-card.success {
  background: rgba(31, 138, 91, 0.06);
  border-color: rgba(31, 138, 91, 0.12);
}

.register-page .progress-stat-card.failed,
.register-page .result-summary-card.failed,
.register-page .failure-feedback-card,
.register-page .drawer-error-card {
  background: rgba(178, 85, 95, 0.06);
  border-color: rgba(178, 85, 95, 0.14);
}

.register-page .progress-stat-card.warning {
  background: rgba(183, 255, 44, 0.14);
  border-color: rgba(183, 255, 44, 0.24);
}

.register-page .progress-bar-wrap,
.register-page .progress-bar-wrap--embedded {
  background: #fbfbf8;
}

.register-page .live-flow-index {
  color: #111111;
  background: rgba(183, 255, 44, 0.18);
}

.register-page .live-flow-item.is-completed {
  background: rgba(31, 138, 91, 0.06);
  border-color: rgba(31, 138, 91, 0.12);
}

.register-page .live-flow-item.is-running {
  background: rgba(183, 255, 44, 0.16);
  border-color: rgba(183, 255, 44, 0.24);
}

.register-page .live-flow-item.is-failed {
  background: rgba(178, 85, 95, 0.06);
  border-color: rgba(178, 85, 95, 0.14);
}

.register-page .live-flow-item.is-cancelled {
  background: #f3f4f0;
  border-color: rgba(17, 24, 39, 0.08);
}

.register-page .detail-toggle-row :deep(.el-button.is-text),
.register-page .detail-toggle-row :deep(.el-button--text) {
  color: #111111 !important;
}

.register-page :deep(.el-card.is-always-shadow.panel-card.wizard-panel) {
  border-color: rgba(17, 24, 39, 0.06) !important;
  background: #ffffff !important;
  box-shadow: 0 16px 34px rgba(15, 23, 42, 0.03) !important;
}

.register-page :deep(.el-card.is-always-shadow.panel-card.wizard-panel > .el-card__header),
.register-page :deep(.el-card.is-always-shadow.panel-card.wizard-panel > .el-card__body) {
  background: transparent !important;
  border-bottom-color: rgba(17, 24, 39, 0.06) !important;
}

.register-page :deep(.el-input__wrapper),
.register-page :deep(.el-select__wrapper),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__wrapper) {
  background: #ffffff !important;
  color: #111111 !important;
  box-shadow: inset 0 0 0 1px rgba(17, 24, 39, 0.08) !important;
}

.register-page :deep(.el-input__wrapper.is-focus),
.register-page :deep(.el-select__wrapper.is-focused),
.register-page :deep(.el-textarea__inner:focus),
.register-page :deep(.el-input-number__wrapper:focus-within) {
  box-shadow: inset 0 0 0 1px rgba(183, 255, 44, 0.48), 0 0 0 4px rgba(183, 255, 44, 0.14) !important;
}

.register-page :deep(.el-input__inner),
.register-page :deep(.el-select__selected-item),
.register-page :deep(.el-select__placeholder),
.register-page :deep(.el-textarea__inner),
.register-page :deep(.el-input-number__decrease),
.register-page :deep(.el-input-number__increase),
.register-page :deep(.el-checkbox__label),
.register-page :deep(.el-radio__label),
.register-page :deep(.el-form-item__label) {
  color: #111111 !important;
}

.register-page :deep(.el-tag) {
  border-color: rgba(17, 24, 39, 0.06) !important;
  background: #f5f5f2 !important;
  color: #111111 !important;
}


.settings-fullscreen-drawer :deep(.el-drawer) {
  background: linear-gradient(180deg, #f3f4ef 0%, #ecefe8 100%);
}

.settings-fullscreen-drawer :deep(.el-drawer__body) {
  padding: 24px;
  overflow: auto;
}

.register-page .settings-panel-shell.settings-panel-shell--wide {
  gap: 20px;
  padding: 0;
  border: none;
  background: transparent;
}

.settings-hero {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  padding: 30px 32px;
  border-radius: 30px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: linear-gradient(135deg, rgba(255, 255, 255, 0.96) 0%, rgba(245, 247, 241, 0.98) 100%);
  box-shadow: 0 24px 48px rgba(15, 23, 42, 0.05);
}

.settings-hero-copy {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 820px;
}

.settings-hero-kicker {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.22em;
  text-transform: uppercase;
  color: rgba(15, 23, 42, 0.46);
}

.settings-hero .stage-title-small {
  margin: 0;
  font-size: 34px;
  line-height: 1.1;
}

.settings-hero .stage-subtitle {
  margin: 0;
  max-width: 760px;
  font-size: 14px;
  line-height: 1.8;
  color: rgba(15, 23, 42, 0.64);
}

.settings-hero-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 14px;
  min-width: 320px;
}

.settings-save-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 40px;
  padding: 0 16px;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: rgba(255, 255, 255, 0.88);
  color: rgba(15, 23, 42, 0.72);
  font-size: 12px;
  font-weight: 600;
}

.settings-dashboard-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.settings-dashboard-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 132px;
  padding: 20px 22px;
  border-radius: 24px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: rgba(255, 255, 255, 0.84);
  box-shadow: 0 16px 34px rgba(15, 23, 42, 0.04);
}

.settings-dashboard-card span {
  font-size: 12px;
  color: rgba(15, 23, 42, 0.5);
}

.settings-dashboard-card strong {
  font-size: 20px;
  line-height: 1.35;
  color: #111111;
}

.settings-dashboard-card p {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: rgba(15, 23, 42, 0.62);
}

.settings-workspace-tabs {
  padding: 16px;
  border-radius: 30px;
  border: 1px solid rgba(17, 24, 39, 0.07);
  background: rgba(255, 255, 255, 0.7);
  box-shadow: 0 18px 38px rgba(15, 23, 42, 0.04);
}

.settings-workspace-tabs.el-tabs--left {
  display: flex;
  gap: 18px;
}

.settings-workspace-tabs :deep(.el-tabs__header) {
  width: 280px;
  margin: 0;
}

.settings-workspace-tabs :deep(.el-tabs__nav-wrap) {
  margin-right: 0;
}

.settings-workspace-tabs :deep(.el-tabs__nav-wrap::after),
.settings-workspace-tabs :deep(.el-tabs__active-bar) {
  display: none;
}

.settings-workspace-tabs :deep(.el-tabs__nav) {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.settings-workspace-tabs :deep(.el-tabs__item) {
  display: block;
  height: auto;
  padding: 0;
  color: inherit;
  text-align: left;
}

.settings-nav-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 16px 18px;
  border-radius: 22px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: rgba(255, 255, 255, 0.82);
  transition: border-color 0.2s ease, background 0.2s ease, transform 0.2s ease, box-shadow 0.2s ease;
}

.settings-workspace-tabs :deep(.el-tabs__item:hover .settings-nav-item) {
  transform: translateX(2px);
  border-color: rgba(17, 24, 39, 0.12);
  background: rgba(255, 255, 255, 0.96);
}

.settings-workspace-tabs :deep(.el-tabs__item.is-active .settings-nav-item) {
  border-color: rgba(183, 255, 44, 0.3);
  background: linear-gradient(135deg, rgba(183, 255, 44, 0.16), rgba(255, 255, 255, 0.98));
  box-shadow: 0 16px 28px rgba(183, 255, 44, 0.12);
  transform: none;
}

.settings-nav-kicker {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: rgba(15, 23, 42, 0.42);
}

.settings-nav-item strong {
  font-size: 16px;
  line-height: 1.2;
  color: #111111;
}

.settings-nav-item small {
  font-size: 12px;
  line-height: 1.6;
  color: rgba(15, 23, 42, 0.64);
}

.settings-workspace-tabs :deep(.el-tabs__content) {
  min-width: 0;
  padding-left: 6px;
}

.settings-tab-pane {
  min-height: 100%;
  gap: 20px;
  padding: 22px;
  border-radius: 26px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: linear-gradient(180deg, rgba(250, 251, 247, 0.96) 0%, rgba(255, 255, 255, 0.98) 100%);
}

.settings-tab-pane .section-block-head {
  align-items: flex-start;
  padding-bottom: 4px;
}

.settings-tab-pane .aside-section-title {
  font-size: 24px;
  line-height: 1.2;
  color: #111111;
}

.settings-tab-pane .stage-subtitle {
  margin-top: 8px;
  max-width: 760px;
  line-height: 1.75;
  color: rgba(15, 23, 42, 0.62);
}

.config-form--settings {
  padding: 24px 26px;
  border-radius: 28px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 18px 36px rgba(15, 23, 42, 0.04);
}

.config-form--settings :deep(.el-form-item) {
  margin-bottom: 18px;
}

.config-form--settings :deep(.el-form-item__label) {
  padding-bottom: 8px;
  line-height: 1.4;
  font-size: 12px;
  font-weight: 600;
  color: rgba(15, 23, 42, 0.52) !important;
}

.settings-tab-pane .inline-field-group {
  gap: 12px;
}

.settings-tab-pane .toggle-pair,
.settings-tab-pane .toggle-grid {
  gap: 12px;
}

.settings-tab-pane .toggle-pair label,
.settings-tab-pane .toggle-grid label {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-height: 52px;
  padding: 0 16px;
  border-radius: 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fafaf7;
  color: #111111;
}

.settings-tab-pane .plan-card.settings-template-card {
  padding: 24px 26px;
  border-radius: 28px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: rgba(255, 255, 255, 0.96) !important;
  box-shadow: 0 18px 36px rgba(15, 23, 42, 0.04);
}

.settings-tab-pane .plan-card-head {
  align-items: flex-start;
  margin-bottom: 18px;
}

.settings-tab-pane .plan-card-head strong {
  font-size: 18px;
}

.settings-tab-pane .hint,
.settings-tab-pane .mini-field-label {
  color: rgba(15, 23, 42, 0.62);
}

.settings-tab-pane .publish-phone-preview,
.settings-tab-pane .publish-media-panel,
.settings-tab-pane .profile-avatar-stage,
.settings-tab-pane .nurture-task-card {
  border-radius: 24px;
}

.step-actions.step-actions-between {
  position: sticky;
  bottom: 0;
  z-index: 3;
  padding: 18px 20px;
  border-radius: 24px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: rgba(255, 255, 255, 0.9);
  backdrop-filter: blur(18px);
  box-shadow: 0 18px 40px rgba(15, 23, 42, 0.06);
}

@media (max-width: 1360px) {
  .settings-dashboard-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .settings-hero {
    flex-direction: column;
  }

  .settings-hero-actions {
    min-width: 0;
    align-items: flex-start;
  }

  .settings-workspace-tabs :deep(.el-tabs__header) {
    width: 248px;
  }
}

@media (max-width: 1024px) {
  .settings-fullscreen-drawer :deep(.el-drawer__body) {
    padding: 16px;
  }

  .settings-hero,
  .settings-tab-pane,
  .config-form--settings,
  .settings-tab-pane .plan-card.settings-template-card {
    padding: 20px;
  }

  .settings-workspace-tabs.el-tabs--left {
    display: block;
  }

  .settings-workspace-tabs :deep(.el-tabs__header) {
    width: auto;
    margin-bottom: 14px;
  }

  .settings-workspace-tabs :deep(.el-tabs__nav) {
    flex-direction: row;
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 4px;
  }

  .settings-workspace-tabs :deep(.el-tabs__item) {
    flex: 0 0 240px;
  }

  .settings-workspace-tabs :deep(.el-tabs__content) {
    padding-left: 0;
  }
}

@media (max-width: 768px) {
  .settings-dashboard-grid {
    grid-template-columns: 1fr;
  }

  .settings-hero .stage-title-small {
    font-size: 28px;
  }

  .step-actions.step-actions-between {
    flex-direction: column;
    align-items: stretch;
  }

  .step-actions.step-actions-between .toolbar-actions {
    width: 100%;
    justify-content: stretch;
  }

  .step-actions.step-actions-between .toolbar-actions :deep(.el-button) {
    flex: 1;
  }
}

/* --- streamlined batch register workspace --- */
.register-page .wizard-panel--single-page :deep(.el-card__body) {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.register-page .register-command-bar {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.register-page .register-command-bar__summary {
  margin-top: 0;
}

.register-page .single-page-stage {
  display: grid;
  gap: 18px;
}

.register-page .stage-shell--resource {
  grid-template-columns: minmax(0, 1fr);
}

.register-page .stage-shell--embedded {
  grid-template-columns: minmax(0, 1fr);
}

.register-page .stage-shell--embedded .stage-aside--register {
  position: static;
  top: auto;
}

.register-page .launch-inline-status {
  display: grid;
  gap: 12px;
  padding: 18px 20px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 20px;
  background: #fbfbf8;
}

.register-page .launch-inline-status strong {
  color: #111111;
  font-size: 18px;
}

.register-page .launch-inline-status p {
  margin: 8px 0 0;
  color: rgba(15, 23, 42, 0.68);
  font-size: 13px;
  line-height: 1.7;
}

.register-page .wizard-panel-header--streamlined {
  align-items: center;
  margin-bottom: 20px;
}

.register-page .toolbar-actions--dense {
  gap: 10px;
  justify-content: flex-end;
}

.register-page .batch-control-shell {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 22px;
  margin-bottom: 26px;
  align-items: start;
}

.register-page .batch-control-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.register-page .batch-command-surface,
.register-page .control-rail-card,
.register-page .stage-rail-card,
.register-page .config-summary-card {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: linear-gradient(180deg, #ffffff 0%, #fbfbf8 100%);
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.register-page .batch-command-surface {
  padding: 28px;
  border-radius: 30px;
}

.register-page .batch-command-copy {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.register-page .batch-command-surface .workspace-kicker {
  width: fit-content;
  min-height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f4f5ef;
  color: #7c8794;
  letter-spacing: 0.16em;
}

.register-page .batch-command-surface .workspace-title {
  margin: 0;
  max-width: none;
  color: #111111;
  font-size: clamp(38px, 4vw, 56px);
  line-height: 0.96;
  letter-spacing: -0.06em;
}

.register-page .batch-command-surface .workspace-note {
  max-width: 56ch;
  margin: 0;
  color: rgba(15, 23, 42, 0.68);
  font-size: 14px;
  line-height: 1.7;
}

.register-page .workspace-chip-row--tight {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 18px;
}

.register-page .workspace-chip-row--tight .workspace-chip {
  min-height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.07);
  background: #ffffff;
  color: rgba(17, 24, 39, 0.78);
  font-size: 12px;
  font-weight: 600;
}

.register-page .batch-metric-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-top: 22px;
}

.register-page .batch-metric-card {
  min-height: 144px;
  padding: 18px;
  border-radius: 24px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 10px;
}

.register-page .batch-metric-card span,
.register-page .control-rail-card > span,
.register-page .stage-rail-label,
.register-page .config-summary-card span {
  color: #7a8695;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.register-page .batch-metric-card strong {
  color: #111111;
  font-size: clamp(28px, 3vw, 40px);
  line-height: 0.94;
  letter-spacing: -0.05em;
}

.register-page .batch-metric-card small,
.register-page .control-rail-card p,
.register-page .stage-rail-card p,
.register-page .config-summary-card p,
.register-page .wave-preview-item p {
  margin: 0;
  color: rgba(15, 23, 42, 0.66);
  font-size: 13px;
  line-height: 1.68;
}


.register-page .batch-control-rail {
  position: sticky;
  top: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.register-page .control-rail-card,
.register-page .stage-rail-card {
  padding: 22px;
  border-radius: 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.register-page .control-rail-card > strong,
.register-page .stage-rail-card > strong,
.register-page .config-summary-card strong {
  color: #111111;
  font-size: 20px;
  line-height: 1.25;
  letter-spacing: -0.03em;
}

.register-page .control-rail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.register-page .control-rail-progress {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
}

.register-page .control-rail-progress :deep(.el-progress-bar__outer) {
  background: #edf0e6 !important;
}

.register-page .control-rail-progress :deep(.el-progress-bar__inner) {
  background: linear-gradient(90deg, #a9d600, #d4ff64) !important;
}

.register-page .control-rail-flow {
  display: grid;
  gap: 10px;
}

.register-page .control-rail-flow-item {
  display: grid;
  grid-template-columns: 52px 1fr;
  gap: 12px;
  align-items: start;
  padding-top: 10px;
  border-top: 1px solid rgba(17, 24, 39, 0.06);
}

.register-page .control-rail-flow-item:first-child {
  padding-top: 0;
  border-top: none;
}

.register-page .control-rail-flow-item span {
  color: #7a8695;
  font-size: 12px;
  font-weight: 700;
}

.register-page .control-rail-flow-item strong {
  color: #111111;
  font-size: 14px;
  line-height: 1.5;
}

.register-page .stage-aside--register {
  position: sticky;
  top: 20px;
  align-self: start;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.register-page .stage-rail-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.register-page .stage-rail-card .mini-stat-card {
  min-height: 88px;
  padding: 16px;
  border-radius: 20px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
}

.register-page .stage-rail-card .mini-stat-card span {
  color: rgba(15, 23, 42, 0.62);
  font-size: 12px;
}

.register-page .stage-rail-card .mini-stat-card strong {
  color: #111111;
  font-size: 24px;
  letter-spacing: -0.04em;
}

.register-page .wave-preview-list,
.register-page .device-preview-list {
  display: grid;
  gap: 10px;
}

.register-page .wave-preview-item,
.register-page .device-preview-item {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
}

.register-page .wave-preview-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: baseline;
}

.register-page .wave-preview-head strong,
.register-page .device-preview-item strong {
  color: #111111;
  font-size: 15px;
}

.register-page .wave-preview-head span,
.register-page .device-preview-item span {
  color: rgba(15, 23, 42, 0.62);
  font-size: 12px;
}

.register-page .config-stage-top {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.register-page .config-summary-band {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.register-page .config-summary-card {
  padding: 18px;
  border-radius: 24px;
}

.register-page .bulk-import-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.register-page .bulk-import-brief {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.register-page .bulk-import-brief-item {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.register-page .bulk-import-brief-item span {
  color: rgba(15, 23, 42, 0.54);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.register-page .bulk-import-brief-item strong {
  color: #111111;
  font-size: 15px;
  line-height: 1.5;
}

.register-page .account-workspace-shell {
  display: grid;
  grid-template-columns: 340px minmax(0, 1fr);
  gap: 18px;
}

.register-page .account-browser-panel,
.register-page .account-editor-stage {
  padding: 20px;
  border-radius: 28px;
}

.register-page .account-browser-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  align-self: start;
  position: sticky;
  top: 20px;
}

.register-page .account-browser-head,
.register-page .account-editor-stage__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.register-page .account-browser-head strong,
.register-page .account-editor-stage .stage-title-small {
  color: #111111;
}

.register-page .account-browser-head p {
  margin: 6px 0 0;
  color: rgba(15, 23, 42, 0.62);
  font-size: 13px;
  line-height: 1.6;
}

.register-page .account-browser-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.register-page .account-browser-search {
  margin-top: 2px;
}

.register-page .account-browser-filter {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.register-page .account-browser-filter :deep(.el-button) {
  min-height: 34px;
  border-radius: 999px;
}

.register-page .account-browser-list {
  display: grid;
  gap: 10px;
  max-height: 980px;
  overflow: auto;
  padding-right: 4px;
}

.register-page .account-browser-empty {
  padding: 24px 0 8px;
}

.register-page .account-browser-item {
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  padding: 14px;
  border-radius: 20px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
  transition: border-color 180ms ease, transform 180ms ease, box-shadow 180ms ease;
}

.register-page .account-browser-item:hover {
  transform: translateY(-1px);
  border-color: rgba(17, 24, 39, 0.12);
}

.register-page .account-browser-item.active {
  border-color: rgba(183, 255, 44, 0.34);
  background: linear-gradient(135deg, rgba(183, 255, 44, 0.14), #ffffff 70%);
  box-shadow: 0 10px 26px rgba(183, 255, 44, 0.12);
}

.register-page .account-browser-item__marker {
  display: grid;
  place-items: center;
  width: 52px;
  height: 52px;
  border-radius: 16px;
  border: 1px dashed rgba(17, 24, 39, 0.12);
  background: #f7f7f2;
  color: #111111;
  font-size: 18px;
  font-weight: 700;
}

.register-page .account-browser-item__body {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.register-page .account-browser-item__title {
  display: flex;
  gap: 8px;
  align-items: baseline;
  justify-content: space-between;
}

.register-page .account-browser-item__title strong {
  min-width: 0;
  color: #111111;
  font-size: 16px;
  line-height: 1.35;
}

.register-page .account-browser-item__title span,
.register-page .account-browser-item__meta,
.register-page .account-browser-item__note {
  color: rgba(15, 23, 42, 0.6);
  font-size: 12px;
  font-weight: 600;
}

.register-page .account-browser-item__meta,
.register-page .account-browser-item__note {
  font-weight: 500;
}

.register-page .account-editor-stage {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.register-page .account-editor-tabs--stage {
  margin-top: 4px;
}

.register-page .account-editor-tabs--stage :deep(.el-tabs__header) {
  margin-bottom: 16px;
}

.register-page .account-editor-tabs--stage :deep(.el-tabs__item) {
  padding: 0 18px !important;
}

.register-page .toolbar-actions--section {
  gap: 8px;
}

.register-page .history-item {
  align-items: center;
  gap: 16px;
}

.register-page .history-main {
  min-width: 0;
}

.register-page .history-summary {
  min-height: 40px;
  color: rgba(15, 23, 42, 0.72);
  font-size: 13px;
  line-height: 1.64;
  display: -webkit-box;
  overflow: hidden;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}


@media (max-width: 1280px) {
  .register-page .batch-control-shell {
    grid-template-columns: 1fr;
  }

  .register-page .batch-control-rail,
  .register-page .stage-aside--register,
  .register-page .account-browser-panel {
    position: static;
  }

  .register-page .batch-metric-grid,
  .register-page .config-summary-band,
  .register-page .bulk-import-brief,
  .register-page .account-workspace-shell {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 860px) {
  .register-page .batch-command-surface {
    padding: 22px 18px;
    border-radius: 24px;
  }

  .register-page .batch-metric-grid,
  .register-page .wizard-stepper--surface,
  .register-page .config-summary-band,
  .register-page .bulk-import-brief,
  .register-page .stage-rail-stats,
  .register-page .account-workspace-shell {
    grid-template-columns: 1fr;
  }

  .register-page .wizard-dock--streamlined,
  .register-page .wizard-dock--streamlined .wizard-dock-summary {
    flex-direction: column;
    align-items: stretch;
  }

  .register-page .wizard-dock--streamlined {
    position: static;
  }

  .register-page .wizard-dock-actions {
    width: 100%;
    justify-content: stretch;
  }

  .register-page .wizard-dock-actions :deep(.el-button) {
    flex: 1;
  }

  .register-page .account-browser-head,
  .register-page .account-editor-stage__head {
    flex-direction: column;
  }

  .register-page .account-browser-item {
    grid-template-columns: 1fr;
  }

  .register-page .account-browser-item__marker {
    width: 44px;
    height: 44px;
  }

  .profile-inline-editor {
    flex-direction: column;
    align-items: flex-start;
  }
}


.settings-fullscreen-drawer:deep(.el-overlay),
:deep(.settings-fullscreen-drawer) {
  background: rgba(13, 18, 28, 0.28) !important;
}

:deep(.settings-fullscreen-drawer) {
  background: #f4f5f0 !important;
}

:deep(.settings-fullscreen-drawer .el-drawer__body) {
  padding: 0 !important;
  overflow: auto;
  background: #f4f5f0;
}

.register-page .settings-panel-shell.settings-panel-shell--wide {
  gap: 18px;
  min-height: 100%;
  padding: 24px 28px 20px;
  border: none;
  border-radius: 0;
  background: #f4f5f0;
}

.settings-toolbar {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(17, 24, 39, 0.08);
}

.settings-toolbar-copy {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.settings-toolbar .stage-title-small {
  margin: 0;
  font-size: 28px;
  line-height: 1.1;
  color: #111111;
}

.settings-toolbar .stage-subtitle {
  margin: 0;
  max-width: 920px;
  font-size: 13px;
  line-height: 1.7;
  color: rgba(15, 23, 42, 0.62);
}

.settings-toolbar-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px;
}

.settings-meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.settings-meta-pill {
  display: inline-flex;
  align-items: center;
  min-height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: rgba(255, 255, 255, 0.94);
  color: rgba(15, 23, 42, 0.74);
  font-size: 12px;
  line-height: 1.4;
}

.settings-inline-tabs {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.settings-inline-tabs :deep(.el-tabs__header) {
  margin: 0;
}

.settings-inline-tabs :deep(.el-tabs__nav-wrap::after),
.settings-inline-tabs :deep(.el-tabs__active-bar) {
  display: none;
}

.settings-inline-tabs :deep(.el-tabs__nav-scroll) {
  overflow: visible;
}

.settings-inline-tabs :deep(.el-tabs__nav) {
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  gap: 10px;
}

.settings-inline-tabs :deep(.el-tabs__item) {
  height: 38px;
  padding: 0 16px !important;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: rgba(255, 255, 255, 0.94);
  color: rgba(15, 23, 42, 0.72);
  font-size: 14px;
  font-weight: 600;
  transition: all 0.18s ease;
}

.settings-inline-tabs :deep(.el-tabs__item:hover) {
  color: #111111;
  border-color: rgba(17, 24, 39, 0.16);
}

.settings-inline-tabs :deep(.el-tabs__item.is-active) {
  background: #111111;
  border-color: #111111;
  color: #ffffff;
}

.settings-inline-tabs :deep(.el-tabs__content) {
  min-width: 0;
  overflow: visible;
}

.settings-inline-tabs .settings-tab-pane {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 0;
  min-height: auto;
  border: none;
  background: transparent;
}

.settings-inline-tabs .section-block-head {
  align-items: center;
  gap: 14px;
  padding: 2px 2px 0;
}

.settings-inline-tabs .aside-section-title {
  font-size: 22px;
  font-weight: 700;
  color: #111111;
}

.settings-inline-tabs .stage-subtitle {
  margin-top: 6px;
  max-width: 860px;
  line-height: 1.7;
  color: rgba(15, 23, 42, 0.6);
}

.settings-inline-tabs .config-form--settings,
.settings-inline-tabs .plan-card.settings-template-card {
  padding: 20px 22px;
  border-radius: 20px;
  border: 1px solid rgba(17, 24, 39, 0.07);
  background: #ffffff !important;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.03);
}

.settings-inline-tabs .config-form--settings :deep(.el-form-item) {
  margin-bottom: 18px;
}

.settings-inline-tabs .config-form--settings :deep(.el-form-item__label) {
  padding-bottom: 8px;
  font-size: 12px;
  font-weight: 600;
  color: rgba(15, 23, 42, 0.52) !important;
}

.settings-inline-tabs .inline-field-group {
  gap: 12px;
}

.settings-inline-tabs .toggle-pair,
.settings-inline-tabs .toggle-grid {
  gap: 12px;
}

.settings-inline-tabs .toggle-pair label,
.settings-inline-tabs .toggle-grid label {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-height: 48px;
  padding: 0 14px;
  border-radius: 16px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fafaf8;
  color: #111111;
}

.settings-inline-tabs .plan-card-head {
  align-items: flex-start;
  margin-bottom: 18px;
}

.settings-inline-tabs .plan-card-head strong {
  font-size: 18px;
  color: #111111;
}

.settings-inline-tabs .hint,
.settings-inline-tabs .mini-field-label {
  color: rgba(15, 23, 42, 0.6);
}

.settings-inline-tabs .publish-phone-preview,
.settings-inline-tabs .publish-media-panel,
.settings-inline-tabs .profile-avatar-stage,
.settings-inline-tabs .nurture-task-card {
  border-radius: 20px;
}

.settings-footer-bar {
  position: sticky;
  bottom: 0;
  z-index: 4;
  padding: 14px 18px;
  border-radius: 18px;
  border: 1px solid rgba(17, 24, 39, 0.08);
  background: rgba(255, 255, 255, 0.96);
  backdrop-filter: blur(12px);
  box-shadow: 0 10px 22px rgba(15, 23, 42, 0.05);
}

.settings-footer-note {
  font-size: 12px;
  color: rgba(15, 23, 42, 0.62);
}

@media (max-width: 960px) {
  .register-page .settings-panel-shell.settings-panel-shell--wide {
    padding: 18px 16px 16px;
  }

  .settings-toolbar {
    flex-direction: column;
  }

  .settings-toolbar-actions {
    justify-content: flex-start;
  }
}

@media (max-width: 768px) {
  .settings-inline-tabs :deep(.el-tabs__nav) {
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 4px;
  }

  .settings-footer-bar {
    flex-direction: column;
    align-items: stretch;
  }

  .settings-footer-bar .toolbar-actions {
    width: 100%;
  }

  .settings-footer-bar .toolbar-actions :deep(.el-button) {
    flex: 1;
  }
}




/* high-contrast hotfix for settings page */
.settings-fullscreen-drawer :deep(.el-overlay) {
  background: rgba(15, 23, 42, 0.12) !important;
}

.settings-fullscreen-drawer :deep(.el-drawer),
.settings-fullscreen-drawer :deep(.el-drawer__body) {
  background: #f7f8fb !important;
}

.settings-panel-shell.settings-panel-shell--wide {
  background: #f7f8fb !important;
  color: #111111 !important;
}

.settings-toolbar,
.settings-meta-row {
  position: relative;
  z-index: 1;
}

.settings-toolbar .stage-title-small,
.settings-inline-tabs .aside-section-title,
.settings-inline-tabs .plan-card-head strong,
.settings-inline-tabs .section-block-head strong {
  color: #111111 !important;
}

.settings-toolbar .stage-subtitle,
.settings-inline-tabs .stage-subtitle,
.settings-inline-tabs .hint,
.settings-inline-tabs .mini-field-label,
.settings-footer-note {
  color: #4b5563 !important;
}

.settings-meta-pill {
  background: #ffffff !important;
  border-color: #d7dde6 !important;
  color: #374151 !important;
  font-size: 13px !important;
  font-weight: 600 !important;
}

.settings-inline-tabs :deep(.el-tabs__item) {
  background: #ffffff !important;
  border-color: #d7dde6 !important;
  color: #374151 !important;
}

.settings-inline-tabs :deep(.el-tabs__item.is-active) {
  background: #111111 !important;
  border-color: #111111 !important;
  color: #ffffff !important;
}

.settings-inline-tabs .config-form--settings,
.settings-inline-tabs .plan-card.settings-template-card,
.settings-footer-bar {
  background: #ffffff !important;
  border-color: #dbe1ea !important;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.05) !important;
}

.settings-inline-tabs :deep(.el-form-item__label) {
  color: #374151 !important;
  font-size: 13px !important;
  font-weight: 700 !important;
}

.settings-inline-tabs :deep(.el-input__wrapper),
.settings-inline-tabs :deep(.el-select__wrapper),
.settings-inline-tabs :deep(.el-textarea__inner),
.settings-inline-tabs :deep(.el-input-number__wrapper) {
  background: #ffffff !important;
  box-shadow: inset 0 0 0 1px #dbe1ea !important;
}

.settings-inline-tabs :deep(.el-input__wrapper.is-focus),
.settings-inline-tabs :deep(.el-select__wrapper.is-focused),
.settings-inline-tabs :deep(.el-textarea__inner:focus),
.settings-inline-tabs :deep(.el-input-number__wrapper:focus-within) {
  box-shadow: inset 0 0 0 1px #111111, 0 0 0 3px rgba(17, 24, 39, 0.08) !important;
}

.settings-inline-tabs :deep(.el-input__inner),
.settings-inline-tabs :deep(.el-select__selected-item),
.settings-inline-tabs :deep(.el-select__placeholder),
.settings-inline-tabs :deep(.el-textarea__inner),
.settings-inline-tabs :deep(.el-input-number__decrease),
.settings-inline-tabs :deep(.el-input-number__increase) {
  color: #111111 !important;
}

/* --- 2026-04 practical task history rebuild --- */
.register-page .history-stack--compact {
  gap: 14px;
}

.register-page .history-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.register-page .history-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  flex: 1 1 680px;
}

.register-page .history-kpi {
  display: grid;
  gap: 6px;
  min-height: 0;
  padding: 12px 14px;
  border-radius: 14px;
  border: 1px solid #dbe3ea;
  background: #f8fafb;
}

.register-page .history-kpi span,
.register-page .history-toolbar__note {
  color: #64748b;
  font-size: 12px;
  line-height: 1.5;
}

.register-page .history-kpi strong {
  color: #111827;
  font-size: 24px;
  line-height: 1;
  letter-spacing: -0.04em;
}

.register-page .history-toolbar__note {
  flex: 0 1 260px;
  text-align: right;
}

.register-page .history-stack--cards {
  display: grid;
  gap: 14px;
}

.register-page .history-card {
  display: grid;
  gap: 14px;
  padding: 18px 20px;
  border-radius: 18px;
  border: 1px solid #dbe3ea;
  background: #ffffff;
  cursor: pointer;
  transition: border-color 0.18s ease, box-shadow 0.18s ease, background-color 0.18s ease;
}

.register-page .history-card:hover,
.register-page .history-card.active {
  border-color: rgba(47, 122, 108, 0.2);
  background: #f8fbfa;
  box-shadow: 0 8px 18px rgba(15, 23, 42, 0.04);
}

.register-page .history-card.is-failed {
  border-left: 3px solid rgba(220, 38, 38, 0.48);
}

.register-page .history-card__head,
.register-page .history-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.register-page .history-card__main {
  min-width: 0;
  flex: 1 1 360px;
  display: grid;
  gap: 8px;
}

.register-page .history-card__title-row,
.register-page .history-card__results {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.register-page .history-card__title-row strong {
  color: #111827;
  font-size: 18px;
  line-height: 1.25;
}

.register-page .history-card__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  color: #475569;
  font-size: 12px;
  line-height: 1.6;
}

.register-page .history-card__progress {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  border: 1px solid #dbe3ea;
  background: #f8fafb;
  color: #334155;
  font-size: 12px;
  font-weight: 700;
}

.register-page .history-card__summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.register-page .history-summary-pill {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  background: #f8fafb;
  border: 1px solid #dbe3ea;
  color: #334155;
  font-size: 12px;
  line-height: 1.4;
}

.register-page .history-summary-pill--empty {
  color: #64748b;
}

.register-page .history-stat-chip {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  background: rgba(47, 122, 108, 0.08);
  color: #255f54;
  font-size: 12px;
  font-weight: 700;
}

.register-page .history-stat-chip--danger {
  background: rgba(220, 38, 38, 0.08);
  color: #b91c1c;
}

.register-page .history-stat-chip--muted {
  background: #f1f5f9;
  color: #475569;
}

.register-page .history-card__progressbar {
  flex: 1 1 260px;
  display: grid;
  gap: 8px;
  min-width: 200px;
}

.register-page .history-card__progressbar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.register-page .history-card__progressbar-head span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.4;
}

.register-page .history-card__progressbar-head strong {
  color: #111827;
  font-size: 13px;
  line-height: 1;
}

.register-page .history-card__progressbar :deep(.el-progress-bar__outer) {
  background: #eef2f6 !important;
}

.register-page .history-card__progressbar :deep(.el-progress-bar__inner) {
  background: linear-gradient(90deg, #2f7a6c, #9ed4c7) !important;
}

.register-page .history-card__actions {
  display: flex;
  justify-content: flex-end;
}

@media (max-width: 1360px) {
  .register-page .history-kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .register-page .history-toolbar__note {
    text-align: left;
  }

  .register-page .history-card__head,
  .register-page .history-card__footer {
    align-items: stretch;
  }

  .register-page .history-card__actions {
    justify-content: flex-start;
  }
}

</style>
