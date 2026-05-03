<template>
  <div class="page-shell nurture-page nurturing-center-page nurture-redesign-page">
    <el-alert
      v-if="loadErrorText"
      :title="loadErrorText"
      type="warning"
      :closable="false"
      show-icon
      class="page-alert nurture-alert"
    />

    <section class="nurture-hero">
      <div class="nurture-hero__copy">
        <span class="nurture-eyebrow">养号编排</span>
        <h2>批量养号</h2>
        <p>选账号、配任务、设节奏，再统一启动。</p>
        <div class="hero-chip-row">
          <span>{{ totalAccountCount }} 个账号</span>
          <span>{{ totalRunnableAccountCount }} 个可执行</span>
          <span>{{ selectedRegionSummary }}</span>
        </div>
      </div>
      <div class="nurture-hero__actions">
        <el-button @click="refreshWorkbench" :loading="loadingBootstrap">刷新账号</el-button>
        <el-button type="primary" size="large" :disabled="!launchReady" @click="startBatch" :loading="creatingBatch">
          {{ launchButtonText }}
        </el-button>
      </div>
    </section>

    <section class="nurture-metrics" aria-label="养号概览">
      <article class="metric-tile metric-tile--dark">
        <span>已选账号</span>
        <strong>{{ selectedAccountIds.length }}</strong>
        <small>{{ selectedSlotSummary }}</small>
      </article>
      <article class="metric-tile">
        <span>{{ isHomeFeedBrowseMode ? '随机养号入口' : '有效搜索任务' }}</span>
        <strong>{{ isHomeFeedBrowseMode ? '主页' : effectiveSearchTasks.length }}</strong>
        <small>{{ isHomeFeedBrowseMode ? '主页随机浏览已启用' : `${taskModeStats.userScoped} 组指定博主 · ${taskModeStats.randomOnly} 组随机养号` }}</small>
      </article>
      <article class="metric-tile">
        <span>执行节奏</span>
        <strong>{{ form.concurrent }} 并发</strong>
        <small>{{ form.duration_minutes }} 分钟 · {{ form.target_notes_per_user }} 篇/账号</small>
      </article>
      <article class="metric-tile">
        <span>账号状态</span>
        <strong>{{ totalRunningAccountCount }}</strong>
        <small>运行中 · {{ totalBlockedAccountCount }} 个仅展示</small>
      </article>
    </section>

    <section class="nurture-flow-strip" aria-label="启动步骤">
      <article v-for="item in launchChecklist" :key="item.key" class="flow-check" :class="{ complete: item.ready }">
        <i>{{ item.index }}</i>
        <div>
          <strong>{{ item.title }}</strong>
          <span>{{ item.detail }}</span>
        </div>
      </article>
    </section>

    <section class="nurture-workspace">
      <div class="nurture-main-stack">
        <el-card class="nurture-panel account-pool-card">
          <template #header>
            <div class="panel-heading account-pool-head">
              <div class="panel-title-block">
                <span class="section-index">01</span>
                <div>
                  <div class="card-title">选择账号</div>
                  <div class="card-subtitle">按席位或自定义分类快速缩小范围，勾选后右侧会实时更新启动检查。</div>
                </div>
              </div>
              <div class="card-actions account-pool-actions">
                <div class="pool-mode-switch" role="tablist" aria-label="账号分组方式">
                  <button type="button" :class="{ active: accountGroupMode === 'slot' }" @click="setAccountGroupMode('slot')">按席位</button>
                  <button type="button" :class="{ active: accountGroupMode === 'custom' }" @click="setAccountGroupMode('custom')">按分类</button>
                </div>
              </div>
            </div>
          </template>

          <div class="account-pool">
            <div class="account-command-bar">
              <div class="account-pool-filters">
                <el-input
                  v-model="accountSearch"
                  placeholder="搜索账号、手机、地区、席位或分类"
                  clearable
                  class="search-input account-pool-search"
                />
                <el-select v-model="accountStatusFilter" class="toolbar-select" placeholder="运行状态">
                  <el-option v-for="item in accountStatusOptions" :key="item.value" :label="item.label" :value="item.value" />
                </el-select>
                <el-select v-model="slotFilter" class="toolbar-select" placeholder="席位筛选" clearable>
                  <el-option v-for="item in slotFilterOptions" :key="item.value" :label="item.label" :value="item.value" />
                </el-select>
                <el-checkbox v-model="onlySelected" class="selected-filter-check">只看已选</el-checkbox>
              </div>
              <div class="account-pool-bulk-actions compact">
                <el-button v-if="pagedAccounts.length" plain @click="selectCurrentPage">选中本页</el-button>
                <el-button v-if="accountGroupFilteredAccounts.length" plain @click="selectAllVisible">选中当前组</el-button>
                <el-button v-if="selectedAccountIds.length" text @click="clearSelection">清空</el-button>
              </div>
            </div>

            <div v-if="accountGroupMode === 'custom'" class="category-manage-bar">
              <div class="category-manage-copy">
                <strong>自定义分类</strong>
                <span>先勾选账号，再归入项目组、城市组或阶段组。</span>
              </div>
              <div class="category-manage-actions">
                <el-input v-model="customCategoryDraft" placeholder="新增分类，例如：苏州一组" clearable @keyup.enter="addCustomCategory" />
                <el-button @click="addCustomCategory">新增</el-button>
                <el-select
                  v-model="bulkAssignCategory"
                  placeholder="已选账号归类"
                  clearable
                  :disabled="!selectedAccountIds.length"
                  @change="assignCategoryToSelected"
                >
                  <el-option v-for="item in accountCategoryOptions" :key="item" :label="item" :value="item" />
                </el-select>
              </div>
            </div>

            <div class="account-pool-body">
              <aside class="account-group-sidebar" aria-label="账号分组">
                <button
                  type="button"
                  class="group-nav-item"
                  :class="{ active: activeAccountGroupKey === 'all' }"
                  @click="setActiveAccountGroup('all')"
                >
                  <span>
                    <strong>全部账号</strong>
                    <small>{{ filteredAccounts.length }} 个 · {{ filteredSelectedCount }} 已选</small>
                  </span>
                  <b v-if="filteredSelectedCount">{{ filteredSelectedCount }}</b>
                </button>

                <button
                  v-for="group in accountGroups"
                  :key="group.key"
                  type="button"
                  class="group-nav-item"
                  :class="{ active: activeAccountGroupKey === group.key }"
                  @click="setActiveAccountGroup(group.key)"
                >
                  <span>
                    <strong>{{ group.title }}</strong>
                    <small>{{ group.runnableCount }} 可养 · {{ group.runningCount }} 运行中</small>
                  </span>
                  <b v-if="group.selectedCount">{{ group.selectedCount }}</b>
                </button>
              </aside>

              <section class="account-list-panel">
                <div class="account-list-summary compact">
                  <div>
                    <strong>{{ activeAccountGroup.title }}</strong>
                    <span>{{ activeAccountGroup.description }}</span>
                    <small v-if="warningAccountCount">
                      当前组有 {{ warningAccountCount }} 个账号存在环境预警，开始时会按现有云机环境执行。
                    </small>
                  </div>
                  <div class="account-list-metrics">
                    <span>{{ accountGroupFilteredAccounts.length }} 条</span>
                    <span>{{ runnableAccountCount }} 可养</span>
                    <span>{{ blockedAccountCount }} 仅展示</span>
                  </div>
                </div>

                <div class="account-table-lite" v-if="pagedAccounts.length">
                  <div class="account-table-lite-head">
                    <div></div>
                    <div>账号与环境</div>
                    <div>{{ accountGroupMode === 'custom' ? '分类' : '分组' }}</div>
                    <div>可执行状态</div>
                  </div>

                  <article
                    v-for="row in pagedAccounts"
                    :key="row.id"
                    class="account-table-lite-row"
                    :class="{ selected: isAccountSelected(row), blocked: !canSelectAccount(row), custom: accountGroupMode === 'custom' }"
                  >
                    <div class="account-row-check">
                      <el-checkbox
                        :model-value="isAccountSelected(row)"
                        :disabled="!canSelectAccount(row)"
                        @change="toggleAccountSelection(row, $event)"
                      />
                    </div>

                    <div class="account-row-main">
                      <div class="nurture-account-avatar">
                        <img v-if="row.avatar_url" :src="row.avatar_url" :alt="accountDisplayName(row)" />
                        <span v-else>{{ accountInitial(row) }}</span>
                      </div>
                      <div class="account-cell">
                        <strong>{{ accountDisplayName(row) }}</strong>
                        <span>{{ accountHandle(row) || row.phone || '未识别小红书号' }}</span>
                        <small>{{ compactEnvironmentLabel(row) }}</small>
                      </div>
                    </div>

                    <div class="account-row-group">
                      <template v-if="accountGroupMode === 'custom'">
                        <el-select :model-value="accountCategory(row)" size="small" filterable @change="setAccountCategory(row, $event)">
                          <el-option v-for="item in accountCategoryOptions" :key="item" :label="item" :value="item" />
                        </el-select>
                        <small>{{ slotLabel(row) }}</small>
                      </template>
                      <template v-else>
                        <span class="nurture-meta-pill">{{ slotLabel(row) }}</span>
                      </template>
                    </div>

                    <div class="account-row-status">
                      <div class="account-row-tags">
                        <el-tag size="small" :type="row.is_running ? 'success' : 'info'">
                          {{ row.is_running ? '运行中' : '未运行' }}
                        </el-tag>
                        <el-tag size="small" :type="canSelectAccount(row) ? 'success' : 'warning'">
                          {{ canSelectAccount(row) ? '可养' : '仅展示' }}
                        </el-tag>
                      </div>
                      <small v-if="!canSelectAccount(row)">{{ row.nurture_blocked_reason || '缺少可执行环境' }}</small>
                      <small v-else-if="row.nurture_warning_reasons?.length">{{ row.nurture_warning_reasons.join('、') }}</small>
                    </div>
                  </article>
                </div>

                <el-empty v-else :image-size="80" description="当前筛选下没有匹配账号" />

                <div class="account-list-footer">
                  <el-pagination
                    v-model:current-page="accountPage"
                    v-model:page-size="accountPageSize"
                    background
                    layout="total, sizes, prev, pager, next"
                    :page-sizes="[50, 100, 200]"
                    :total="accountGroupFilteredAccounts.length"
                  />
                </div>
              </section>
            </div>
          </div>
        </el-card>

        <el-card class="nurture-panel task-panel">
          <template #header>
            <div class="panel-heading">
              <div class="panel-title-block">
                <span class="section-index">02</span>
                <div>
                  <div class="card-title">编排搜索任务</div>
                  <div class="card-subtitle">批量粘贴后可逐条微调。</div>
                </div>
              </div>
              <div class="card-actions">
                <el-button @click="addSearchTask">新增搜索任务</el-button>
              </div>
            </div>
          </template>

          <div class="task-composer-grid">
            <div class="bulk-task-panel">
              <div class="bulk-task-copy">
                <strong>批量导入</strong>
                <span>每行一条，先写搜索词，再写目标或标题关键词。</span>
              </div>
              <el-input
                v-model="searchTaskBulkInput"
                type="textarea"
                :rows="7"
                placeholder="搜索词：中铁咏月台
中铁咏月台｜晨晨
标题关键词：朗云,会所"
              />
              <div class="bulk-task-actions">
                <div class="bulk-task-hint">
                  推荐：先写搜索词，再写目标账号；标题关键词可选。
                </div>
                <el-button type="primary" plain @click="applyBulkSearchTasks">解析并合并</el-button>
              </div>
            </div>

            <div class="parsed-task-preview">
              <div class="preview-head">
                <strong>执行预览</strong>
                <span>{{ effectiveSearchTasks.length ? '将按这些任务执行。' : (isHomeFeedBrowseMode ? '将直接浏览主页信息流。' : '先输入搜索词。') }}</span>
              </div>
              <div v-if="effectiveSearchTasks.length" class="parsed-task-grid">
                <article v-for="task in effectiveSearchTasks" :key="`preview-${task.keyword}`" class="parsed-task-chip">
                  <div class="parsed-task-title">{{ task.keyword }}</div>
                  <div class="parsed-task-meta">
                    <template v-if="task.target_users?.length">指定博主 {{ task.target_users.length }} 个</template>
                    <template v-else>未指定博主</template>
                    <template v-if="task.note_title_keywords?.length"> · 标题关键词 {{ task.note_title_keywords.join(' / ') }}</template>
                    <template v-else> · 标题不限</template>
                  </div>
                  <div class="parsed-task-users">
                    <template v-if="task.target_users?.length">{{ task.target_users.join('、') }}</template>
                    <template v-else>{{ randomBrowseDescription }}</template>
                  </div>
                </article>
              </div>
              <el-empty v-else :image-size="72" :description="isHomeFeedBrowseMode ? '主页随机浏览已就绪' : '暂无搜索任务'" />
            </div>
          </div>

          <div class="search-task-list">
            <article v-for="task in searchTaskDrafts" :key="task.id" class="search-task-card">
              <div class="search-task-head">
                <strong>任务 {{ task.order }}</strong>
                <el-button v-if="searchTaskDrafts.length > 1" text type="danger" @click="removeSearchTask(task.id)">删除</el-button>
              </div>
              <div class="search-task-grid">
                <el-input v-model="task.keyword" placeholder="搜索词，例如：苏州大平层 / 朗云" />
                <el-input v-model="task.targetUsersText" placeholder="目标用户，多个用逗号分隔" />
                <el-input
                  v-model="task.noteTitleKeywordsText"
                  type="textarea"
                  :rows="2"
                  placeholder="指定笔记标题关键词，多个用逗号分隔；可留空。"
                />
              </div>
            </article>
          </div>
        </el-card>

        <el-card v-if="activeBatchId" class="nurture-panel live-batch-panel">
          <template #header>
            <div class="panel-heading">
              <div class="panel-title-block">
                <span class="section-index">03</span>
                <div>
                  <div class="card-title">实时批次进度</div>
                  <div class="card-subtitle">查看步骤、状态和账号结果。</div>
                </div>
              </div>
              <div class="card-actions">
                <el-button @click="refreshActiveBatch" :loading="batchRefreshing">刷新状态</el-button>
                <el-button v-if="canCancelActiveBatch" type="danger" plain @click="cancelActiveBatchAction">暂停批次</el-button>
              </div>
            </div>
          </template>

          <div class="batch-summary-strip">
            <div class="summary-pill">
              <span>批次号</span>
              <strong>{{ activeBatchId }}</strong>
            </div>
            <div class="summary-pill">
              <span>状态</span>
              <strong>{{ statusLabel(activeBatchStatus?.status) }}</strong>
            </div>
            <div class="summary-pill">
              <span>进度</span>
              <strong>{{ Math.round(activeBatchStatus?.progress_percentage || 0) }}%</strong>
            </div>
          </div>

          <div class="flow-track" v-if="activeFlowSteps.length">
            <article v-for="step in activeFlowSteps" :key="step.id" class="flow-step" :class="{ active: step.id === activeBatchStatus?.current_stage }">
              <div class="flow-step-index">{{ step.order || step.id }}</div>
              <div class="flow-step-body">
                <strong>{{ step.label }}</strong>
                <span>{{ step.description }}</span>
              </div>
            </article>
          </div>

          <div class="table-scroll-shell">
            <el-table :data="batchDetails" size="small">
              <el-table-column label="账号" min-width="180">
                <template #default="{ row }">
                  <div class="account-cell">
                    <strong>{{ row.account_name || row.xhs_user_id || `账号 ${row.account_id}` }}</strong>
                    <span>{{ row.xhs_user_id || row.phone || '--' }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="调度规划" min-width="170">
                <template #default="{ row }">
                  <div class="compact-stack">
                    <strong>{{ compactRegion(row.scheduled_proxy_region || row.proxy_region) }}</strong>
                    <span>
                      第 {{ row.planner_wave_index || '-' }} 波 · 队列 {{ row.planner_queue_index || '-' }}
                      <template v-if="row.scheduled_region_source === 'fallback'"> · 兜底地区</template>
                    </span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="当前步骤" min-width="160">
                <template #default="{ row }">{{ stepLabel(row.current_stage) || row.current_stage || '--' }}</template>
              </el-table-column>
              <el-table-column label="状态" width="120">
                <template #default="{ row }">
                  <el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="最近消息" min-width="220" show-overflow-tooltip>
                <template #default="{ row }">{{ row.message || row.error || '--' }}</template>
              </el-table-column>
              <el-table-column label="操作" width="100">
                <template #default="{ row }">
                  <el-button text @click="openSteps(row)">看步骤</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-card>
      </div>

      <aside class="nurture-launch-rail" aria-label="启动配置">
        <section class="launch-card launch-card--primary">
          <div class="launch-card-head">
            <span>启动检查</span>
            <strong>{{ launchReady ? '可以启动' : '待补齐' }}</strong>
          </div>
          <div class="launch-hero-number">
            <strong>{{ selectedAccountIds.length }}</strong>
            <span>个账号将参与本批次</span>
          </div>
          <div class="launch-checklist">
            <div v-for="item in launchChecklist" :key="`rail-${item.key}`" class="launch-check" :class="{ complete: item.ready }">
              <i></i>
              <div>
                <strong>{{ item.title }}</strong>
                <small>{{ item.detail }}</small>
              </div>
            </div>
          </div>
          <el-button type="primary" size="large" class="launch-button" :disabled="!launchReady" @click="startBatch" :loading="creatingBatch">
            {{ launchButtonText }}
          </el-button>
        </section>

        <section class="launch-card">
          <div class="rail-section-head">
            <strong>执行参数</strong>
            <span>{{ interactionSummary }}</span>
          </div>
          <div class="settings-grid">
            <label>
              <span>并发账号</span>
              <el-input-number v-model="form.concurrent" :min="1" :max="20" controls-position="right" />
            </label>
            <label>
              <span>总时长</span>
              <el-input-number v-model="form.duration_minutes" :min="1" :max="180" controls-position="right" />
            </label>
            <label>
              <span>每账号笔记</span>
              <el-input-number v-model="form.target_notes_per_user" :min="1" :max="20" controls-position="right" />
            </label>
            <label>
              <span>搜索滚动</span>
              <el-input-number v-model="form.search_max_scrolls" :min="1" :max="80" controls-position="right" />
            </label>
            <label>
              <span>停留最短</span>
              <el-input-number v-model="form.min_dwell_seconds" :min="1" :max="120" controls-position="right" />
            </label>
            <label>
              <span>停留最长</span>
              <el-input-number v-model="form.max_dwell_seconds" :min="1" :max="180" controls-position="right" />
            </label>
          </div>

          <div class="switch-list">
            <label><el-switch v-model="form.browse_only" /> 随机养号（只浏览）</label>
            <label><el-switch v-model="form.like" :disabled="form.browse_only" /> 点赞</label>
            <label><el-switch v-model="form.collect" :disabled="form.browse_only" /> 收藏</label>
            <label><el-switch v-model="form.stop_cloud_after_run" /> 完成后关机</label>
            <label><el-switch v-model="form.require_location_sync" /> 同步代理定位</label>
          </div>

          <div class="settings-grid">
            <label>
              <span>随机入口</span>
              <el-select v-model="form.browse_entry_mode" :disabled="!form.browse_only">
                <el-option label="搜索流" value="search" />
                <el-option label="主页信息流" value="home_feed" />
              </el-select>
            </label>
            <label class="settings-span-2">
              <span>随机搜索词池</span>
              <el-input
                v-model="form.random_search_keywords_text"
                type="textarea"
                :rows="3"
                :disabled="isHomeFeedBrowseMode"
                placeholder="一行一个随机搜索词；随机搜索阶段只会从这里挑词，不复用指定目标词。"
              />
            </label>
            <label class="settings-span-2">
              <span>评论文案池</span>
              <el-input
                v-model="form.comment_pool_text"
                type="textarea"
                :rows="3"
                :disabled="form.browse_only"
                placeholder="一行一条评论；仅对命中的目标作者笔记生效。随机养号时自动跳过评论。"
              />
            </label>
            <label>
              <span>最多评论</span>
              <el-input-number v-model="form.max_comments" :min="0" :max="20" controls-position="right" :disabled="form.browse_only" />
            </label>
            <label>
              <span>指定段占比</span>
              <el-input-number v-model="form.mixed_targeted_ratio_percent" :min="0" :max="100" :step="5" controls-position="right" />
            </label>
            <label>
              <span>随机中主页占比</span>
              <el-input-number v-model="form.mixed_home_feed_ratio_percent" :min="0" :max="100" :step="5" controls-position="right" />
            </label>
            <label>
              <span>随机换词概率</span>
              <el-input-number v-model="form.random_search_switch_probability_percent" :min="0" :max="100" :step="5" controls-position="right" />
            </label>
          </div>
        </section>

        <section class="launch-card launch-card--quiet">
          <div class="rail-section-head">
            <strong>调度摘要</strong>
            <span>按历史环境执行</span>
          </div>
          <div class="rail-kv-list">
            <div>
              <span>覆盖席位</span>
              <strong>{{ selectedSlotSummary }}</strong>
            </div>
            <div>
              <span>地区范围</span>
              <strong>{{ selectedRegionSummary }}</strong>
            </div>
            <div>
              <span>带宽优先</span>
              <strong>{{ bandwidthSummary || '默认' }}</strong>
            </div>
          </div>
        </section>

        <section v-if="recentBatches.length" class="launch-card recent-batches-card">
          <div class="rail-section-head">
            <strong>最近批次</strong>
            <span>快速回看状态</span>
          </div>
          <div class="recent-batch-list">
            <article v-for="batch in visibleRecentBatches" :key="batch.batch_id" class="recent-batch-row">
              <div class="recent-batch-main">
                <strong>{{ shortBatchId(batch.batch_id) }}</strong>
                <el-tag size="small" :type="statusTagType(batch.status)">{{ statusLabel(batch.status) }}</el-tag>
              </div>
              <span class="recent-batch-meta">{{ formatBatchTime(batch.updated_at || batch.created_at) }}</span>
              <el-button text @click="loadBatch(batch.batch_id)">查看</el-button>
            </article>
            <div v-if="recentBatches.length > visibleRecentBatches.length" class="recent-batch-more">
              还有 {{ recentBatches.length - visibleRecentBatches.length }} 个历史批次
            </div>
          </div>
        </section>
      </aside>
    </section>

    <el-drawer v-model="stepsDrawerVisible" title="账号步骤详情" size="42%">
      <template v-if="stepsDrawer.account">
        <div class="drawer-account-head">
          <strong>{{ stepsDrawer.account.account_name }}</strong>
          <span>{{ stepsDrawer.account.xhs_user_id || stepsDrawer.account.phone || `ID ${stepsDrawer.account.account_id}` }}</span>
        </div>
        <el-alert
          v-if="stepsDrawer.summary?.error"
          :title="stepsDrawer.summary.error"
          type="error"
          :closable="false"
          show-icon
          class="drawer-alert"
        />
        <div class="step-timeline">
          <div v-for="item in stepsDrawer.steps" :key="item.id" class="step-row" :class="item.status">
            <div class="step-meta">
              <strong>{{ stepLabel(item.stage) || item.stage || '步骤' }}</strong>
              <span>{{ item.created_at || item.updated_at || '—' }}</span>
            </div>
            <p>{{ item.message || '—' }}</p>
            <code v-if="item.payload && Object.keys(item.payload).length">{{ stringifyPayload(item.payload) }}</code>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import dayjs from 'dayjs'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  cancelNurturingBatch,
  createNurturingBatch,
  fetchNurturingBatchDetails,
  fetchNurturingBatchStatus,
  fetchNurturingBatchSteps,
  fetchNurturingBatches,
  fetchNurturingBootstrap,
  normalizeApiErrorMessage
} from '../data/controlCenter'

const loadingBootstrap = ref(false)
const creatingBatch = ref(false)
const historyLoading = ref(false)
const batchRefreshing = ref(false)
const loadErrorText = ref('')
const accountSearch = ref('')
const accountStatusFilter = ref('all')
const slotFilter = ref('')
const accountPage = ref(1)
const accountPageSize = ref(50)
const onlySelected = ref(false)
const accountGroupMode = ref('slot')
const activeAccountGroupKey = ref('all')
const customCategoryDraft = ref('')
const bulkAssignCategory = ref('')
const customCategories = ref(['重点养号', '新号冷启动', '稳定维护', '观察池'])
const accountCategoryMap = ref({})
const accounts = ref([])
const recentBatches = ref([])
const regionSuggestions = ref([])
const flowSteps = ref([])
const selectedAccountIds = ref([])
const activeBatchId = ref('')
const activeBatchStatus = ref(null)
const batchDetails = ref([])
const pollTimer = ref(null)
const stepsDrawerVisible = ref(false)
const hasAppliedWorkbenchSelection = ref(false)
const stepsDrawer = reactive({
  account: null,
  steps: [],
  summary: null
})

const STORAGE_KEYS = {
  preselectedAccounts: 'xhs-nurturing:preselected-accounts',
  customCategories: 'xhs-nurturing:custom-categories'
}

const DEFAULT_ACCOUNT_CATEGORY = '未分类'

const form = reactive({
  concurrent: 2,
  duration_minutes: 18,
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
  browse_only: false,
  browse_entry_mode: 'search',
  random_search_keywords_text: '',
  comment_pool_text: '',
  max_comments: null,
  stop_cloud_after_run: true,
  require_location_sync: true,
  proxy_provider: 'benfuip',
  proxy_protocol: 'socks5',
  proxy_type: 2,
  proxy_warmup_seconds: 3,
  benfuip_api_base_url: '',
  benfuip_userid: '',
  benfuip_apikey: '',
  benfuip_proxy_type: 'socks5',
  benfuip_ipids: [],
  benfuip_live_exchange: false,
  benfuip_change_cityid: null,
  canghaiip_exchange_attempts: 1,
  proxy_selection_attempts: 1,
  proxy_speedtest_retry_limit: 1,
  proxy_retry_only_on_speedtest: true,
  proxy_selection_retry_delay_seconds: 6,
  proxy_speedtest_settle_seconds: 8,
  proxy_same_ip_retest_attempts: 2,
  proxy_same_ip_retest_delay_seconds: 5,
  device_ready_timeout_seconds: 240,
  device_ready_check_interval_seconds: 5,
  device_ready_stable_checks: 1,
  fingerprint_sync_attempts: 2,
  fingerprint_sync_retry_delay_seconds: 2.5,
  continue_on_fingerprint_sync_error: true,
  proxy_bandwidth_priority: [300, 200, 100],
  fallback_target_region: []
})

const searchTaskDrafts = ref([])
const searchTaskBulkInput = ref('')
let searchTaskSeq = 0

const accountStatusOptions = [
  { label: '全部账号', value: 'all' },
  { label: '运行中', value: 'running' },
  { label: '未运行', value: 'offline' },
  { label: '可直接养号', value: 'runnable' },
  { label: '仅展示不可执行', value: 'blocked' }
]

const buildSearchTaskDraft = (payload = {}) => {
  searchTaskSeq += 1
  return {
    id: `search-task-${searchTaskSeq}`,
    order: searchTaskSeq,
    keyword: payload.keyword || '',
    targetUsersText: Array.isArray(payload.target_users) ? payload.target_users.join(', ') : (payload.targetUsersText || ''),
    noteTitleKeywordsText: Array.isArray(payload.note_title_keywords) ? payload.note_title_keywords.join(', ') : (payload.noteTitleKeywordsText || '')
  }
}

const resetSearchTasks = (tasks = []) => {
  searchTaskSeq = 0
  const normalized = Array.isArray(tasks) && tasks.length ? tasks : [{}]
  searchTaskDrafts.value = normalized.map((task) => buildSearchTaskDraft(task))
}

const addSearchTask = () => {
  searchTaskDrafts.value.push(buildSearchTaskDraft())
}

const removeSearchTask = (taskId) => {
  if (searchTaskDrafts.value.length <= 1) {
    return
  }
  searchTaskDrafts.value = searchTaskDrafts.value.filter((item) => item.id !== taskId)
  searchTaskDrafts.value.forEach((item, index) => {
    item.order = index + 1
  })
}

const normalizeListText = (value) => {
  return String(value || '')
    .split(/[,，\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

const buildMergedTaskMap = (tasks = []) => {
  const taskMap = new Map()
  const ensureTask = (keyword) => {
    const normalizedKeyword = String(keyword || '').trim()
    if (!normalizedKeyword) {
      return null
    }
    if (!taskMap.has(normalizedKeyword)) {
      taskMap.set(normalizedKeyword, {
        keyword: normalizedKeyword,
        target_users: [],
        note_title_keywords: []
      })
    }
    return taskMap.get(normalizedKeyword)
  }
  tasks.forEach((task) => {
    const target = ensureTask(task.keyword)
    if (!target) {
      return
    }
    normalizeListText(task.target_users || task.targetUsersText).forEach((user) => {
      if (!target.target_users.includes(user)) {
        target.target_users.push(user)
      }
    })
    normalizeListText(task.note_title_keywords || task.noteTitleKeywordsText).forEach((item) => {
      if (!target.note_title_keywords.includes(item)) {
        target.note_title_keywords.push(item)
      }
    })
  })
  return taskMap
}

const parseSearchTaskText = (rawText) => {
  const taskMap = new Map()
  const ensureTask = (keyword) => {
    const normalizedKeyword = String(keyword || '').trim()
    if (!normalizedKeyword) {
      return null
    }
    if (!taskMap.has(normalizedKeyword)) {
      taskMap.set(normalizedKeyword, {
        keyword: normalizedKeyword,
        target_users: [],
        note_title_keywords: []
      })
    }
    return taskMap.get(normalizedKeyword)
  }

  let currentKeyword = ''
  String(rawText || '')
    .split(/[\r\n]+/)
    .map((line) => line.trim())
    .filter(Boolean)
    .forEach((line) => {
      const normalizedLine = line.replace(/^[\s\d.\-—_、，,;；:：)\]】）>]+/, '').trim()
      if (!normalizedLine) {
        return
      }

      const keywordHeader = normalizedLine.match(/^(?:搜索词|关键词|关键字)\s*[:：]\s*(.+)$/i)
      if (keywordHeader) {
        currentKeyword = String(keywordHeader[1] || '').trim()
        ensureTask(currentKeyword)
        return
      }

      const titleHeader = normalizedLine.match(/^(?:标题关键词|笔记标题关键词|笔记标题|标题)\s*[:：]\s*(.+)$/i)
      if (titleHeader && currentKeyword) {
        const task = ensureTask(currentKeyword)
        if (!task) {
          return
        }
        normalizeListText(titleHeader[1]).forEach((item) => {
          if (!task.note_title_keywords.includes(item)) {
            task.note_title_keywords.push(item)
          }
        })
        return
      }

      if (currentKeyword) {
        const task = ensureTask(currentKeyword)
        if (!task) {
          return
        }
        if (!task.target_users.includes(normalizedLine)) {
          task.target_users.push(normalizedLine)
        }
        return
      }

      const segments = normalizedLine
        .split(/[|｜丨]+/)
        .map((segment) => segment.trim())
        .filter(Boolean)
      if (segments.length >= 2) {
        currentKeyword = segments[0]
        const task = ensureTask(currentKeyword)
        if (!task) {
          return
        }
        normalizeListText(segments[1]).forEach((user) => {
          if (!task.target_users.includes(user)) {
            task.target_users.push(user)
          }
        })
        normalizeListText(segments.slice(2).join('，')).forEach((item) => {
          if (!task.note_title_keywords.includes(item)) {
            task.note_title_keywords.push(item)
          }
        })
        return
      }

      if (!currentKeyword) {
        currentKeyword = normalizedLine
        ensureTask(currentKeyword)
      }
    })

  return [...taskMap.values()].filter((task) => task.keyword)
}

const applyBulkSearchTasks = () => {
  const parsedTasks = parseSearchTaskText(searchTaskBulkInput.value)
  if (!parsedTasks.length) {
    ElMessage.warning('没有识别出有效的搜索任务，请至少提供一个搜索词')
    return
  }
  const mergedTaskMap = buildMergedTaskMap([
    ...searchTaskDrafts.value.map((task) => ({
      keyword: String(task.keyword || '').trim(),
      target_users: normalizeListText(task.targetUsersText),
      note_title_keywords: normalizeListText(task.noteTitleKeywordsText)
    })),
    ...parsedTasks
  ])
  resetSearchTasks([...mergedTaskMap.values()])
  ElMessage.success(`已解析并合并 ${parsedTasks.length} 组批量任务，重复搜索词下的博主已自动归并`)
}

const normalizedSearchTasks = computed(() => {
  const merged = buildMergedTaskMap(
    searchTaskDrafts.value
    .map((task) => ({
      keyword: String(task.keyword || '').trim(),
      target_users: normalizeListText(task.targetUsersText),
      note_title_keywords: normalizeListText(task.noteTitleKeywordsText)
    }))
  )
  return [...merged.values()].filter((task) => task.keyword)
})

const effectiveSearchTasks = computed(() => {
  const mergedTaskMap = buildMergedTaskMap(normalizedSearchTasks.value)
  parseSearchTaskText(searchTaskBulkInput.value).forEach((task) => {
    const existing = mergedTaskMap.get(task.keyword) || {
      keyword: task.keyword,
      target_users: [],
      note_title_keywords: []
    }
    normalizeListText(task.target_users).forEach((user) => {
      if (!existing.target_users.includes(user)) {
        existing.target_users.push(user)
      }
    })
    normalizeListText(task.note_title_keywords).forEach((item) => {
      if (!existing.note_title_keywords.includes(item)) {
        existing.note_title_keywords.push(item)
      }
    })
    mergedTaskMap.set(task.keyword, existing)
  })
  return [...mergedTaskMap.values()].filter((task) => task.keyword)
})

const taskModeStats = computed(() => {
  const tasks = effectiveSearchTasks.value || []
  return {
    userScoped: tasks.filter((task) => (task.target_users || []).length > 0).length,
    titleScoped: tasks.filter((task) => (task.note_title_keywords || []).length > 0).length,
    randomOnly: tasks.filter((task) => !(task.target_users || []).length && !(task.note_title_keywords || []).length).length
  }
})

const isHomeFeedBrowseMode = computed(() => form.browse_only && form.browse_entry_mode === 'home_feed')

const randomBrowseDescription = computed(() => {
  if (isHomeFeedBrowseMode.value) {
    return '主页信息流随机浏览（不点赞 / 收藏 / 评论）'
  }
  if (form.browse_only) {
    return '按搜索词随机浏览笔记（不点赞 / 收藏 / 评论）'
  }
  return '按搜索词随机命中可互动笔记'
})

const accountDisplayName = (item = {}) => String(item.current_name || item.display_name || item.nickname || item.phone || '未命名账号').trim()
const accountHandle = (item = {}) => String(item.xhs_user_id || '').trim()
const accountInitial = (item = {}) => accountDisplayName(item).slice(0, 1).toUpperCase()
const compactRegion = (value) => String(value || '').replace(/省|市|自治区|特别行政区/g, '').replace(/\s+/g, '') || '未同步地区'
const isTechnicalEnvironmentLabel = (value) => {
  const text = String(value || '').trim()
  if (!text) return true
  if (text.length > 18) return true
  if (/^(xhs-reg-|import-reg-)/i.test(text)) return true
  if (/(slot|job|batch|task|snapshot|cloud)/i.test(text) && /[-_]/.test(text)) return true
  if ((text.match(/\d/g) || []).length >= 8) return true
  return false
}
const compactEnvironmentLabel = (item = {}) => {
  const region = compactRegion(item.proxy_region)
  const candidates = [
    item.current_cloud_name,
    item.current_device_name,
    item.local_device_name
  ]
    .map((value) => String(value || '').trim())
    .filter(Boolean)
  const duplicateValues = new Set([
    String(item.xhs_user_id || '').trim(),
    String(item.phone || '').trim(),
    String(item.current_name || '').trim(),
    String(item.nickname || '').trim(),
    String(item.display_name || '').trim()
  ].filter(Boolean))
  const envName = candidates.find((value) => !duplicateValues.has(value) && !isTechnicalEnvironmentLabel(value))
  return envName ? `${region} · ${envName}` : region
}
const normalizedSlotIndex = (value) => {
  const direct = Number(value)
  if (Number.isFinite(direct) && direct > 0) return direct
  const matched = String(value ?? '').match(/\d+/)
  return matched ? Number(matched[0]) : Number.POSITIVE_INFINITY
}
const slotLabel = (item = {}) => {
  const normalized = normalizedSlotIndex(item.current_slot_index)
  return Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? `席位 ${normalized}` : '未分配席位'
}

const slotKey = (item = {}) => {
  const normalized = normalizedSlotIndex(item.current_slot_index)
  return Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? `slot:${normalized}` : 'slot:unassigned'
}

const slotShortLabel = (item = {}) => {
  const normalized = normalizedSlotIndex(item.current_slot_index)
  return Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? `#${normalized}` : '未分配'
}

const normalizeCategoryName = (value) => String(value || '').trim().replace(/\s+/g, ' ')

const accountCategory = (item = {}) => {
  const mapped = normalizeCategoryName(accountCategoryMap.value[String(item.id)])
  if (mapped) {
    return mapped
  }
  const fromAccount = normalizeCategoryName(item.custom_category || item.category_name || item.category || item.group_name)
  return fromAccount || DEFAULT_ACCOUNT_CATEGORY
}

const accountCategoryOptions = computed(() => {
  const values = new Set([DEFAULT_ACCOUNT_CATEGORY, ...customCategories.value.map(normalizeCategoryName).filter(Boolean)])
  accounts.value.forEach((item) => {
    const category = accountCategory(item)
    if (category) {
      values.add(category)
    }
  })
  return [...values]
})

const persistCustomCategoryState = () => {
  if (typeof window === 'undefined') {
    return
  }
  window.localStorage.setItem(STORAGE_KEYS.customCategories, JSON.stringify({
    categories: customCategories.value,
    assignments: accountCategoryMap.value
  }))
}

const loadCustomCategoryState = () => {
  if (typeof window === 'undefined') {
    return
  }
  try {
    const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEYS.customCategories) || '{}')
    const categories = Array.isArray(parsed.categories) ? parsed.categories.map(normalizeCategoryName).filter(Boolean) : []
    if (categories.length) {
      customCategories.value = [...new Set([DEFAULT_ACCOUNT_CATEGORY, ...customCategories.value, ...categories])].filter((item) => item !== DEFAULT_ACCOUNT_CATEGORY)
    }
    if (parsed.assignments && typeof parsed.assignments === 'object') {
      accountCategoryMap.value = Object.fromEntries(
        Object.entries(parsed.assignments)
          .map(([key, value]) => [String(key), normalizeCategoryName(value)])
          .filter(([, value]) => Boolean(value))
      )
    }
  } catch {
    accountCategoryMap.value = {}
  }
}

const addCustomCategory = () => {
  const category = normalizeCategoryName(customCategoryDraft.value)
  if (!category) {
    ElMessage.warning('请输入分类名称')
    return
  }
  if (!customCategories.value.includes(category) && category !== DEFAULT_ACCOUNT_CATEGORY) {
    customCategories.value = [...customCategories.value, category]
    persistCustomCategoryState()
  }
  customCategoryDraft.value = ''
  accountGroupMode.value = 'custom'
  activeAccountGroupKey.value = `category:${category}`
  accountPage.value = 1
}

const setAccountCategory = (account, category) => {
  const nextCategory = normalizeCategoryName(category) || DEFAULT_ACCOUNT_CATEGORY
  if (!account?.id) {
    return
  }
  if (nextCategory !== DEFAULT_ACCOUNT_CATEGORY && !customCategories.value.includes(nextCategory)) {
    customCategories.value = [...customCategories.value, nextCategory]
  }
  accountCategoryMap.value = {
    ...accountCategoryMap.value,
    [String(account.id)]: nextCategory
  }
  persistCustomCategoryState()
}

const assignCategoryToSelected = (category) => {
  const nextCategory = normalizeCategoryName(category)
  if (!nextCategory) {
    return
  }
  const selectedSet = selectedAccountIdSet.value
  accounts.value.forEach((account) => {
    if (selectedSet.has(account.id)) {
      accountCategoryMap.value[String(account.id)] = nextCategory
    }
  })
  if (nextCategory !== DEFAULT_ACCOUNT_CATEGORY && !customCategories.value.includes(nextCategory)) {
    customCategories.value = [...customCategories.value, nextCategory]
  }
  accountCategoryMap.value = { ...accountCategoryMap.value }
  persistCustomCategoryState()
  ElMessage.success(`已将 ${selectedAccountIds.value.length} 个账号归入「${nextCategory}」`)
  bulkAssignCategory.value = ''
  accountGroupMode.value = 'custom'
  activeAccountGroupKey.value = `category:${nextCategory}`
  accountPage.value = 1
}

const groupKeyForAccount = (item = {}, mode = accountGroupMode.value) => {
  if (mode === 'custom') {
    return `category:${accountCategory(item)}`
  }
  return slotKey(item)
}

const createAccountGroup = (key, firstAccount = {}) => {
  if (accountGroupMode.value === 'custom') {
    const category = key.replace(/^category:/, '') || DEFAULT_ACCOUNT_CATEGORY
    const categoryIndex = category === DEFAULT_ACCOUNT_CATEGORY ? 99999 : customCategories.value.indexOf(category)
    return {
      key,
      title: category,
      badge: category === DEFAULT_ACCOUNT_CATEGORY ? '未归类' : '分类',
      sortIndex: categoryIndex >= 0 ? categoryIndex : 90000,
      accounts: []
    }
  }

  const normalized = normalizedSlotIndex(firstAccount.current_slot_index)
  const hasSlot = Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY
  return {
    key,
    title: hasSlot ? `席位 ${normalized}` : '未分配席位',
    badge: hasSlot ? `#${normalized}` : '未分配',
    sortIndex: hasSlot ? normalized : 99999,
    accounts: []
  }
}

const decorateAccountGroup = (group) => {
  const selectedSet = selectedAccountIdSet.value
  const regions = [...new Set(group.accounts.map((item) => compactRegion(item.proxy_region)).filter(Boolean))]
  const selectedCount = group.accounts.filter((item) => selectedSet.has(item.id)).length
  const runnableCount = group.accounts.filter((item) => canSelectAccount(item)).length
  const runningCount = group.accounts.filter((item) => item.is_running).length
  const blockedCount = group.accounts.length - runnableCount
  const regionText = regions.length ? regions.slice(0, 3).join(' / ') : '未同步地区'
  return {
    ...group,
    selectedCount,
    runnableCount,
    runningCount,
    blockedCount,
    description: accountGroupMode.value === 'custom'
      ? `${group.accounts.length} 个账号 · ${regionText}`
      : `${group.accounts.length} 个账号 · ${regionText} · ${runningCount ? `${runningCount} 个运行中` : '暂无运行中'}`
  }
}

const buildAccountGroups = (source = []) => {
  const map = new Map()

  if (accountGroupMode.value === 'custom') {
    accountCategoryOptions.value.forEach((category) => {
      const key = `category:${category}`
      if (!map.has(key)) {
        map.set(key, createAccountGroup(key, {}))
      }
    })
  }

  source.forEach((account) => {
    const key = groupKeyForAccount(account)
    if (!map.has(key)) {
      map.set(key, createAccountGroup(key, account))
    }
    map.get(key).accounts.push(account)
  })
  return [...map.values()]
    .map(decorateAccountGroup)
    .sort((left, right) => {
      if (left.sortIndex !== right.sortIndex) return left.sortIndex - right.sortIndex
      return left.title.localeCompare(right.title, 'zh-CN')
    })
}

const setAccountGroupMode = (mode) => {
  accountGroupMode.value = mode === 'custom' ? 'custom' : 'slot'
  activeAccountGroupKey.value = 'all'
  accountPage.value = 1
}

const setActiveAccountGroup = (key) => {
  activeAccountGroupKey.value = key || 'all'
  accountPage.value = 1
}

const compareAccountsBySlot = (left, right) => {
  const leftSlot = normalizedSlotIndex(left?.current_slot_index)
  const rightSlot = normalizedSlotIndex(right?.current_slot_index)
  if (leftSlot !== rightSlot) return leftSlot - rightSlot
  if (Boolean(left?.is_running) !== Boolean(right?.is_running)) return Number(Boolean(right?.is_running)) - Number(Boolean(left?.is_running))
  return accountDisplayName(left).localeCompare(accountDisplayName(right), 'zh-CN')
}

const canSelectAccount = (account = {}) => Boolean(account?.nurture_runnable)

const selectedAccountIdSet = computed(() => new Set(selectedAccountIds.value))

const slotFilterOptions = computed(() => {
  const map = new Map()
  accounts.value.forEach((item) => {
    const normalized = normalizedSlotIndex(item.current_slot_index)
    const key = Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? String(normalized) : 'unassigned'
    if (!map.has(key)) {
      map.set(key, {
        value: key,
        label: Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? `席位 ${normalized}` : '未分配席位',
        sortIndex: normalized,
        count: 0
      })
    }
    map.get(key).count += 1
  })
  return [...map.values()]
    .sort((left, right) => {
      if (left.sortIndex === right.sortIndex) return left.label.localeCompare(right.label, 'zh-CN')
      return left.sortIndex - right.sortIndex
    })
    .map((item) => ({
      value: item.value,
      label: `${item.label}（${item.count}）`
    }))
})

const filteredAccounts = computed(() => {
  const keyword = accountSearch.value.trim().toLowerCase()
  const selectedSet = selectedAccountIdSet.value
  return accounts.value.filter((item) => {
    if (onlySelected.value && !selectedSet.has(item.id)) {
      return false
    }
    if (slotFilter.value) {
      const normalized = normalizedSlotIndex(item.current_slot_index)
      const key = Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? String(normalized) : 'unassigned'
      if (key !== slotFilter.value) {
        return false
      }
    }
    if (accountStatusFilter.value === 'running' && !item.is_running) {
      return false
    }
    if (accountStatusFilter.value === 'offline' && item.is_running) {
      return false
    }
    if (accountStatusFilter.value === 'runnable' && !canSelectAccount(item)) {
      return false
    }
    if (accountStatusFilter.value === 'blocked' && canSelectAccount(item)) {
      return false
    }
    if (!keyword) {
      return true
    }
    const haystack = [
      item.current_name,
      item.display_name,
      item.nickname,
      item.xhs_user_id,
      item.phone,
      item.proxy_region,
      item.current_cloud_name,
      item.current_device_name,
      item.current_slot_index,
      accountCategory(item),
      item.nurture_blocked_reason,
      ...(item.nurture_warning_reasons || [])
    ].join(' ').toLowerCase()
    return haystack.includes(keyword)
  }).slice().sort(compareAccountsBySlot)
})

const accountGroups = computed(() => buildAccountGroups(filteredAccounts.value))

const filteredSelectedCount = computed(() => {
  const selectedSet = selectedAccountIdSet.value
  return filteredAccounts.value.filter((item) => selectedSet.has(item.id)).length
})

const accountGroupFilteredAccounts = computed(() => {
  if (activeAccountGroupKey.value === 'all') {
    return filteredAccounts.value
  }
  return filteredAccounts.value.filter((item) => groupKeyForAccount(item) === activeAccountGroupKey.value)
})

const runnableAccountCount = computed(() => accountGroupFilteredAccounts.value.filter((item) => canSelectAccount(item)).length)
const blockedAccountCount = computed(() => accountGroupFilteredAccounts.value.length - runnableAccountCount.value)
const warningAccountCount = computed(() => accountGroupFilteredAccounts.value.filter((item) => canSelectAccount(item) && item.nurture_warning_reasons?.length).length)

const totalAccountPages = computed(() => Math.max(1, Math.ceil(accountGroupFilteredAccounts.value.length / accountPageSize.value)))
const pagedAccounts = computed(() => {
  const safePage = Math.min(accountPage.value, totalAccountPages.value)
  const start = (safePage - 1) * accountPageSize.value
  return accountGroupFilteredAccounts.value.slice(start, start + accountPageSize.value)
})

const activeAccountGroup = computed(() => {
  if (activeAccountGroupKey.value === 'all') {
    const modeText = accountGroupMode.value === 'custom' ? '按自定义分类筛选' : '按席位顺序排列'
    return {
      title: '全部账号',
      description: `${modeText} · 当前筛选 ${accountGroupFilteredAccounts.value.length} 个账号`
    }
  }
  const group = accountGroups.value.find((item) => item.key === activeAccountGroupKey.value)
  if (group) {
    return group
  }
  return { title: '当前分组', description: '这个分组下暂时没有匹配账号' }
})

const selectedAccounts = computed(() => {
  return accounts.value.filter((item) => selectedAccountIdSet.value.has(item.id))
})

const totalAccountCount = computed(() => accounts.value.length)
const totalRunnableAccountCount = computed(() => accounts.value.filter((item) => canSelectAccount(item)).length)
const totalRunningAccountCount = computed(() => accounts.value.filter((item) => item.is_running).length)
const totalBlockedAccountCount = computed(() => Math.max(0, totalAccountCount.value - totalRunnableAccountCount.value))

const visibleRecentBatches = computed(() => recentBatches.value.slice(0, 6))

const selectedSlotSummary = computed(() => {
  const values = [...new Set(selectedAccounts.value.map((item) => normalizedSlotIndex(item.current_slot_index)).filter((item) => Number.isFinite(item) && item !== Number.POSITIVE_INFINITY))].sort((a, b) => a - b)
  return values.length ? values.map((item) => `席位${item}`).join(' / ') : '未选择'
})

const selectedRegionSummary = computed(() => {
  const values = [...new Set(selectedAccounts.value.map((item) => item.proxy_region).filter(Boolean))]
  return values.length ? values.slice(0, 3).join(' / ') : '按账号历史省份'
})

const bandwidthSummary = computed(() => {
  return (form.proxy_bandwidth_priority || []).map((item) => `${item}M`).join(' → ')
})

const interactionSummary = computed(() => {
  if (form.browse_only) {
    return form.browse_entry_mode === 'home_feed' ? '随机养号 · 主页信息流' : '随机养号 · 搜索流'
  }
  const actions = []
  if (form.like) actions.push('点赞')
  if (form.collect) actions.push('收藏')
  if (normalizeListText(form.comment_pool_text).length) actions.push('评论')
  return actions.length ? actions.join(' + ') : '只浏览不互动'
})

const randomSearchKeywordCount = computed(() => normalizeListText(form.random_search_keywords_text).length)

const launchReady = computed(() => selectedAccountIds.value.length > 0 && (isHomeFeedBrowseMode.value || effectiveSearchTasks.value.length > 0 || randomSearchKeywordCount.value > 0))

const launchButtonText = computed(() => {
  if (!selectedAccountIds.value.length) {
    return '先选择账号'
  }
  if (!isHomeFeedBrowseMode.value && !effectiveSearchTasks.value.length && randomSearchKeywordCount.value <= 0) {
    return '先配置任务'
  }
  return '开始批量养号'
})

const launchChecklist = computed(() => [
  {
    key: 'accounts',
    index: '1',
    title: '选择账号',
    detail: selectedAccountIds.value.length
      ? `已选 ${selectedAccountIds.value.length} 个账号，覆盖 ${selectedSlotSummary.value}`
      : '从账号池勾选至少 1 个可养账号',
    ready: selectedAccountIds.value.length > 0
  },
  {
    key: 'tasks',
    index: '2',
    title: '配置搜索任务',
    detail: isHomeFeedBrowseMode.value
      ? '主页信息流随机浏览，无需额外搜索词'
      : (effectiveSearchTasks.value.length
        ? `${effectiveSearchTasks.value.length} 组任务，${taskModeStats.value.userScoped} 组指定博主`
        : (randomSearchKeywordCount.value > 0
          ? `${randomSearchKeywordCount.value} 个随机搜索词待执行`
          : '粘贴或新增至少 1 个搜索词')),
    ready: isHomeFeedBrowseMode.value || effectiveSearchTasks.value.length > 0 || randomSearchKeywordCount.value > 0
  },
  {
    key: 'rhythm',
    index: '3',
    title: '确认执行节奏',
    detail: `${form.concurrent} 并发 · ${form.duration_minutes} 分钟 · ${interactionSummary.value}`,
    ready: true
  }
])

const activeFlowSteps = computed(() => {
  return (activeBatchStatus.value?.flow_steps || flowSteps.value || []).map((item) => ({ ...item }))
})

const canCancelActiveBatch = computed(() => {
  return ['pending', 'running'].includes(String(activeBatchStatus.value?.status || '').toLowerCase())
})

const statusLabel = (status) => ({
  pending: '等待中',
  running: '进行中',
  warning: '告警',
  completed: '已完成',
  completed_with_failures: '完成（含失败）',
  success: '成功',
  failed: '失败',
  cancelled: '已暂停'
}[String(status || '').toLowerCase()] || (status || '未知'))

const statusTagType = (status) => ({
  pending: 'info',
  running: 'warning',
  warning: 'warning',
  completed: 'success',
  completed_with_failures: 'warning',
  success: 'success',
  failed: 'danger',
  cancelled: 'info'
}[String(status || '').toLowerCase()] || 'info')

const shortBatchId = (batchId) => {
  const text = String(batchId || '').trim()
  if (!text) return '批次'
  const normalized = text.replace(/^nurture_/i, '')
  return `批次 ${normalized.slice(0, 8)}`
}

const formatBatchTime = (value) => {
  if (!value) return '未知时间'
  const parsed = dayjs(value)
  return parsed.isValid() ? parsed.format('MM-DD HH:mm') : String(value)
}

const stepLabel = (stageId) => {
  const match = activeFlowSteps.value.find((item) => item.id === stageId) || flowSteps.value.find((item) => item.id === stageId)
  return match?.label || stageId
}

const formatIpHistory = (row) => {
  const items = [row.current_ip, ...(row.ip_history || [])].filter(Boolean)
  return items.length ? items.slice(0, 3).join(' → ') : '暂无历史地址'
}

const stringifyPayload = (payload) => {
  try {
    return JSON.stringify(payload, null, 2)
  } catch (error) {
    return String(payload)
  }
}

const applyWorkbenchPreselection = async () => {
  if (hasAppliedWorkbenchSelection.value || typeof window === 'undefined') {
    return
  }
  let parsed = []
  try {
    parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEYS.preselectedAccounts) || '[]')
  } catch (error) {
    parsed = []
  }
  const normalizedIds = Array.isArray(parsed)
    ? parsed.map((item) => Number(item)).filter((item) => Number.isFinite(item))
    : []
  if (!normalizedIds.length) {
    hasAppliedWorkbenchSelection.value = true
    window.localStorage.removeItem(STORAGE_KEYS.preselectedAccounts)
    return
  }
  const availableIds = new Set(accounts.value.map((item) => Number(item.id)).filter((item) => Number.isFinite(item)))
  selectedAccountIds.value = normalizedIds.filter((item) => availableIds.has(item))
  hasAppliedWorkbenchSelection.value = true
  window.localStorage.removeItem(STORAGE_KEYS.preselectedAccounts)
  if (selectedAccountIds.value.length) {
    ElMessage.success(`已从首页带入 ${selectedAccountIds.value.length} 个账号，可直接开始配置养号任务`)
  }
}

const hydrateDefaults = (defaults = {}) => {
  Object.assign(form, {
    concurrent: defaults.concurrent ?? 2,
    duration_minutes: defaults.duration_minutes ?? 18,
    mixed_targeted_ratio_percent: typeof defaults.mixed_targeted_ratio_percent === 'number' ? defaults.mixed_targeted_ratio_percent : null,
    mixed_home_feed_ratio_percent: defaults.mixed_home_feed_ratio_percent ?? 62,
    random_search_switch_probability_percent: defaults.random_search_switch_probability_percent ?? 75,
    target_notes_per_user: defaults.target_notes_per_user ?? 1,
    search_max_scrolls: defaults.search_max_scrolls ?? 18,
    min_dwell_seconds: defaults.min_dwell_seconds ?? 5,
    max_dwell_seconds: defaults.max_dwell_seconds ?? 12,
    min_note_swipes: defaults.min_note_swipes ?? 1,
    max_note_swipes: defaults.max_note_swipes ?? 4,
    max_iterations: defaults.max_iterations ?? 5,
    iteration_gap_seconds: defaults.iteration_gap_seconds ?? 8,
    max_consecutive_failures: defaults.max_consecutive_failures ?? 0,
    like: defaults.like ?? true,
    collect: defaults.collect ?? true,
    browse_only: defaults.browse_only ?? false,
    browse_entry_mode: defaults.browse_entry_mode ?? 'search',
    random_search_keywords_text: Array.isArray(defaults.random_search_keywords) ? defaults.random_search_keywords.join('\n') : (defaults.random_search_keywords_text || ''),
    comment_pool_text: Array.isArray(defaults.comment_pool) ? defaults.comment_pool.join('\n') : (defaults.comment_pool_text || ''),
    max_comments: typeof defaults.max_comments === 'number' ? defaults.max_comments : null,
    stop_cloud_after_run: defaults.stop_cloud_after_run ?? true,
    require_location_sync: defaults.require_location_sync ?? true,
    proxy_protocol: defaults.proxy_protocol ?? 'socks5',
    proxy_type: defaults.proxy_type ?? 2,
    proxy_warmup_seconds: defaults.proxy_warmup_seconds ?? 3,
    benfuip_api_base_url: defaults.benfuip_api_base_url ?? '',
    benfuip_userid: defaults.benfuip_userid ?? '',
    benfuip_apikey: defaults.benfuip_apikey ?? '',
    canghaiip_exchange_attempts: defaults.canghaiip_exchange_attempts ?? 1,
    proxy_selection_attempts: defaults.proxy_selection_attempts ?? 1,
    proxy_speedtest_retry_limit: defaults.proxy_speedtest_retry_limit ?? 1,
    proxy_retry_only_on_speedtest: defaults.proxy_retry_only_on_speedtest ?? true,
    proxy_selection_retry_delay_seconds: defaults.proxy_selection_retry_delay_seconds ?? 6,
    proxy_speedtest_settle_seconds: defaults.proxy_speedtest_settle_seconds ?? 8,
    proxy_same_ip_retest_attempts: defaults.proxy_same_ip_retest_attempts ?? 2,
    proxy_same_ip_retest_delay_seconds: defaults.proxy_same_ip_retest_delay_seconds ?? 5,
    device_ready_timeout_seconds: defaults.device_ready_timeout_seconds ?? 240,
    device_ready_check_interval_seconds: defaults.device_ready_check_interval_seconds ?? 5,
    device_ready_stable_checks: defaults.device_ready_stable_checks ?? 1,
    fingerprint_sync_attempts: defaults.fingerprint_sync_attempts ?? 2,
    fingerprint_sync_retry_delay_seconds: defaults.fingerprint_sync_retry_delay_seconds ?? 2.5,
    continue_on_fingerprint_sync_error: defaults.continue_on_fingerprint_sync_error ?? true,
    proxy_bandwidth_priority: defaults.proxy_bandwidth_priority ?? [300, 200, 100],
    fallback_target_region: defaults.fallback_target_region ?? []
  })
  searchTaskBulkInput.value = defaults.search_task_text || ''
  resetSearchTasks(defaults.search_tasks || [])
}

const refreshWorkbench = async () => {
  loadingBootstrap.value = true
  try {
    const result = await fetchNurturingBootstrap()
    accounts.value = result.data.accounts || []
    const availableIds = new Set(accounts.value.map((item) => item.id))
    selectedAccountIds.value = selectedAccountIds.value.filter((item) => availableIds.has(item))
    recentBatches.value = result.data.recent_batches || []
    flowSteps.value = result.data.flow_steps || []
    regionSuggestions.value = result.data.region_suggestions || []
    hydrateDefaults(result.data.defaults || {})
    loadErrorText.value = result.message || ''

    const runningBatch = recentBatches.value.find((item) => ['pending', 'running'].includes(String(item.status || '').toLowerCase()))
    if (runningBatch?.batch_id) {
      await loadBatch(runningBatch.batch_id, { silent: true })
    }

    await applyWorkbenchPreselection()
  } catch (error) {
    loadErrorText.value = normalizeApiErrorMessage(error, '养号工作台初始化失败')
  } finally {
    loadingBootstrap.value = false
  }
}

const isAccountSelected = (account) => selectedAccountIdSet.value.has(account?.id)

const toggleAccountSelection = (account, checked) => {
  if (!canSelectAccount(account)) {
    return
  }
  const next = new Set(selectedAccountIds.value)
  if (checked) {
    next.add(account.id)
  } else {
    next.delete(account.id)
  }
  selectedAccountIds.value = [...next]
}

const selectCurrentPage = () => {
  const next = new Set(selectedAccountIds.value)
  pagedAccounts.value.forEach((account) => {
    if (canSelectAccount(account)) {
      next.add(account.id)
    }
  })
  selectedAccountIds.value = [...next]
}

const selectAllVisible = () => {
  const next = new Set(selectedAccountIds.value)
  accountGroupFilteredAccounts.value.forEach((item) => {
    if (canSelectAccount(item)) {
      next.add(item.id)
    }
  })
  selectedAccountIds.value = [...next]
}

const clearSelection = () => {
  selectedAccountIds.value = []
}

const buildPayload = () => {
  return {
    account_ids: selectedAccountIds.value,
    concurrent: form.concurrent,
    search_tasks: isHomeFeedBrowseMode.value ? [] : effectiveSearchTasks.value,
    search_task_text: isHomeFeedBrowseMode.value ? '' : searchTaskBulkInput.value,
    random_search_keywords: isHomeFeedBrowseMode.value ? [] : normalizeListText(form.random_search_keywords_text),
    duration_minutes: form.duration_minutes,
    mixed_targeted_ratio_percent: typeof form.mixed_targeted_ratio_percent === 'number' ? form.mixed_targeted_ratio_percent : null,
    mixed_home_feed_ratio_percent: typeof form.mixed_home_feed_ratio_percent === 'number' ? form.mixed_home_feed_ratio_percent : 62,
    random_search_switch_probability_percent: typeof form.random_search_switch_probability_percent === 'number' ? form.random_search_switch_probability_percent : 75,
    target_notes_per_user: form.target_notes_per_user,
    search_max_scrolls: form.search_max_scrolls,
    min_dwell_seconds: form.min_dwell_seconds,
    max_dwell_seconds: form.max_dwell_seconds,
    min_note_swipes: form.min_note_swipes,
    max_note_swipes: form.max_note_swipes,
    max_iterations: form.max_iterations,
    iteration_gap_seconds: form.iteration_gap_seconds,
    max_consecutive_failures: form.max_consecutive_failures,
    like: form.browse_only ? false : form.like,
    collect: form.browse_only ? false : form.collect,
    browse_only: form.browse_only,
    browse_entry_mode: form.browse_entry_mode,
    comment_pool: form.browse_only ? [] : normalizeListText(form.comment_pool_text),
    max_comments: form.browse_only ? null : (typeof form.max_comments === 'number' ? form.max_comments : null),
    stop_cloud_after_run: form.stop_cloud_after_run,
    require_location_sync: form.require_location_sync,
    proxy_provider: form.proxy_provider,
    proxy_protocol: form.proxy_protocol,
    proxy_type: form.proxy_type,
    proxy_warmup_seconds: form.proxy_warmup_seconds,
    benfuip_api_base_url: form.benfuip_api_base_url,
    benfuip_userid: form.benfuip_userid,
    benfuip_apikey: form.benfuip_apikey,
    benfuip_proxy_type: form.benfuip_proxy_type,
    benfuip_ipids: Array.isArray(form.benfuip_ipids) ? form.benfuip_ipids : [],
    benfuip_live_exchange: !!form.benfuip_live_exchange,
    benfuip_change_cityid: typeof form.benfuip_change_cityid === 'number' ? form.benfuip_change_cityid : null,
    canghaiip_exchange_attempts: form.canghaiip_exchange_attempts,
    proxy_selection_attempts: form.proxy_selection_attempts,
    proxy_speedtest_retry_limit: form.proxy_speedtest_retry_limit,
    proxy_retry_only_on_speedtest: form.proxy_retry_only_on_speedtest,
    proxy_selection_retry_delay_seconds: form.proxy_selection_retry_delay_seconds,
    proxy_speedtest_settle_seconds: form.proxy_speedtest_settle_seconds,
    proxy_same_ip_retest_attempts: form.proxy_same_ip_retest_attempts,
    proxy_same_ip_retest_delay_seconds: form.proxy_same_ip_retest_delay_seconds,
    device_ready_timeout_seconds: form.device_ready_timeout_seconds,
    device_ready_check_interval_seconds: form.device_ready_check_interval_seconds,
    device_ready_stable_checks: form.device_ready_stable_checks,
    fingerprint_sync_attempts: form.fingerprint_sync_attempts,
    fingerprint_sync_retry_delay_seconds: form.fingerprint_sync_retry_delay_seconds,
    continue_on_fingerprint_sync_error: form.continue_on_fingerprint_sync_error,
    proxy_bandwidth_priority: form.proxy_bandwidth_priority,
    fallback_target_region: form.fallback_target_region
  }
}

const startBatch = async () => {
  if (!selectedAccountIds.value.length) {
    ElMessage.warning('请先选择至少一个账号')
    return
  }
  if (!isHomeFeedBrowseMode.value && !effectiveSearchTasks.value.length && randomSearchKeywordCount.value <= 0) {
    ElMessage.warning('请至少配置一组搜索词或随机搜索词池')
    return
  }
  creatingBatch.value = true
  try {
    const payload = buildPayload()
    const response = await createNurturingBatch(payload)
    const planner = response.data?.planner || {}
    const waveCount = Number((planner.waves || []).length || 0)
    const regionCount = Number((planner.region_groups || []).length || 0)
    ElMessage.success(
      response.message || (waveCount
        ? `批量养号任务已创建，已按历史地区排成 ${waveCount} 波调度`
        : '批量养号任务已创建')
    )
    if (waveCount || regionCount) {
      ElMessage.info(`本批次规划：${regionCount || 0} 个地区分组，${waveCount || 0} 波调度，并发已按可用席位自动收敛`)
    }
    if (Number(response.data?.preflight?.warning_account_count || 0) > 0) {
      ElMessage.warning(`本批次有 ${response.data.preflight.warning_account_count} 个账号存在历史地址预警，系统已按保护策略继续执行`)
    }
    activeBatchId.value = response.data.batch_id
    await loadBatch(activeBatchId.value, { silent: true })
    await loadRecentBatches()
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '创建养号批次失败'))
  } finally {
    creatingBatch.value = false
  }
}

const refreshActiveBatch = async () => {
  if (!activeBatchId.value) {
    return
  }
  batchRefreshing.value = true
  try {
    await Promise.all([loadBatchStatus(activeBatchId.value), loadBatchDetails(activeBatchId.value)])
  } finally {
    batchRefreshing.value = false
  }
}

const loadBatchStatus = async (batchId) => {
  const response = await fetchNurturingBatchStatus(batchId)
  activeBatchStatus.value = response.data
  return response.data
}

const loadBatchDetails = async (batchId) => {
  const response = await fetchNurturingBatchDetails(batchId)
  batchDetails.value = response.data || []
  return batchDetails.value
}

const loadBatch = async (batchId, { silent = false } = {}) => {
  if (!batchId) {
    return
  }
  activeBatchId.value = batchId
  try {
    await Promise.all([loadBatchStatus(batchId), loadBatchDetails(batchId)])
    startPolling()
    if (!silent) {
      ElMessage.success(`已切换到批次 ${batchId}`)
    }
  } catch (error) {
    if (!silent) {
      ElMessage.error(normalizeApiErrorMessage(error, '加载养号批次失败'))
    }
  }
}

const loadRecentBatches = async () => {
  historyLoading.value = true
  try {
    const response = await fetchNurturingBatches({ limit: 12, offset: 0 })
    recentBatches.value = response.data || []
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '获取养号历史失败'))
  } finally {
    historyLoading.value = false
  }
}

const cancelActiveBatchAction = async () => {
  if (!activeBatchId.value) {
    return
  }
  try {
    await ElMessageBox.confirm('暂停后当前账号会尽快终止，未执行账号不会继续开始。确认暂停？', '暂停批次', {
      type: 'warning'
    })
  } catch {
    return
  }
  try {
    await cancelNurturingBatch(activeBatchId.value)
    ElMessage.success('已发送暂停请求')
    await refreshActiveBatch()
    await loadRecentBatches()
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '暂停养号批次失败'))
  }
}

const openSteps = async (row) => {
  try {
    const response = await fetchNurturingBatchSteps(activeBatchId.value, row.account_id)
    stepsDrawer.account = row
    stepsDrawer.steps = response.data.steps || []
    stepsDrawer.summary = response.data.summary || null
    stepsDrawerVisible.value = true
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '获取账号步骤失败'))
  }
}

const stopPolling = () => {
  if (pollTimer.value) {
    clearInterval(pollTimer.value)
    pollTimer.value = null
  }
}

const startPolling = () => {
  stopPolling()
  if (!activeBatchId.value) {
    return
  }
  pollTimer.value = setInterval(async () => {
    if (!activeBatchId.value) {
      return
    }
    try {
      const status = await loadBatchStatus(activeBatchId.value)
      await loadBatchDetails(activeBatchId.value)
      if (!['pending', 'running'].includes(String(status?.status || '').toLowerCase())) {
        stopPolling()
        await loadRecentBatches()
      }
    } catch {
      stopPolling()
    }
  }, 8000)
}

watch([accountSearch, accountStatusFilter, slotFilter, onlySelected], () => {
  accountPage.value = 1
})

watch(accountGroups, (groups) => {
  if (activeAccountGroupKey.value !== 'all' && !groups.some((group) => group.key === activeAccountGroupKey.value)) {
    activeAccountGroupKey.value = 'all'
  }
})

watch(accountPageSize, () => {
  accountPage.value = 1
})

watch(totalAccountPages, (value) => {
  if (accountPage.value > value) {
    accountPage.value = value
  }
})

onMounted(async () => {
  loadCustomCategoryState()
  await refreshWorkbench()
})

onBeforeUnmount(() => {
  stopPolling()
})
</script>

<style scoped>
.nurture-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding-bottom: 92px;
}

.top-alert {
  margin-bottom: -4px;
}

.hero-slab {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(320px, 0.9fr);
  gap: 18px;
  padding: 24px;
  border-radius: 28px;
  background: linear-gradient(180deg, rgba(255,255,255,0.98), rgba(247,250,255,0.96));
  border: 1px solid rgba(15, 39, 68, 0.08);
  box-shadow: 0 14px 42px rgba(9, 26, 54, 0.08);
}

.hero-copy {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.hero-badge {
  display: inline-flex;
  width: fit-content;
  padding: 7px 12px;
  border-radius: 999px;
  background: rgba(91, 140, 255, 0.12);
  color: #335ec9;
  font-size: 12px;
  font-weight: 700;
}

.hero-title {
  margin: 0;
  font-size: 34px;
  line-height: 1.18;
  color: #122033;
}

.hero-subtitle {
  margin: 0;
  max-width: 760px;
  color: #607287;
  font-size: 14px;
  line-height: 1.75;
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 6px;
}

.hero-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.hero-stat {
  padding: 16px;
  border-radius: 20px;
  border: 1px solid rgba(15, 39, 68, 0.07);
  background: rgba(245, 248, 253, 0.92);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hero-stat span,
.hero-stat small {
  color: #607287;
  font-size: 12px;
  line-height: 1.6;
}

.hero-stat strong {
  font-size: 26px;
  color: #122033;
}

.workflow-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.workflow-step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.86);
  border: 1px solid rgba(15, 39, 68, 0.07);
}

.workflow-step.active {
  background: rgba(91, 140, 255, 0.10);
  border-color: rgba(91, 140, 255, 0.24);
}

.workflow-index {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #122033;
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  flex-shrink: 0;
}

.workflow-step.active .workflow-index {
  background: #5b8cff;
}

.workflow-step strong {
  display: block;
  color: #122033;
  font-size: 14px;
}

.workflow-step span {
  display: block;
  margin-top: 4px;
  color: #607287;
  font-size: 12px;
  line-height: 1.6;
}

.workspace-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 18px;
  align-items: start;
}

.workspace-main,
.workspace-side {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.surface-card {
  border: 1px solid rgba(15, 39, 68, 0.08);
  border-radius: 24px;
  box-shadow: 0 14px 42px rgba(9, 26, 54, 0.06);
  overflow: hidden;
  background: rgba(255, 255, 255, 0.98);
}

:deep(.surface-card .el-card__header) {
  padding: 22px 24px 16px;
  border-bottom: 1px solid rgba(15, 39, 68, 0.06);
}

:deep(.surface-card .el-card__body) {
  padding: 20px 24px 24px;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
}

.card-title {
  font-size: 22px;
  font-weight: 700;
  color: #122033;
}

.card-subtitle {
  margin-top: 6px;
  color: #607287;
  font-size: 13px;
  line-height: 1.7;
}

.card-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.search-input {
  width: 320px;
}

.substrip,
.selection-snapshot,
.progress-overview {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 14px;
  align-items: center;
}

.substrip {
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(245, 248, 253, 0.98);
  border: 1px solid rgba(15, 39, 68, 0.06);
  margin-bottom: 14px;
}

.substrip-copy,
.account-cell,
.compact-stack,
.pane-head,
.preview-head {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.substrip-copy strong,
.account-cell strong,
.compact-stack strong,
.task-preview-main strong,
.snapshot-item strong,
.overview-metric strong,
.ready-row strong {
  color: #122033;
}

.substrip-copy span,
.account-cell span,
.compact-stack span,
.pane-head span,
.snapshot-item span,
.overview-metric span,
.ready-row span,
.task-preview-main span,
.task-preview-detail,
.preview-head span {
  color: #607287;
  font-size: 12px;
  line-height: 1.65;
}

.nurture-account-cell {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.nurture-account-avatar {
  width: 48px;
  height: 48px;
  border-radius: 16px;
  overflow: hidden;
  background: linear-gradient(135deg, rgba(183, 255, 44, 0.18), rgba(15, 23, 42, 0.08));
  color: #111111;
  font-size: 18px;
  font-weight: 700;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
}

.nurture-account-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.nurture-account-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.nurture-meta-pill {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 0 8px;
  border-radius: 999px;
  background: #f4f6f1;
  color: #5d6978;
  font-size: 11px;
  font-weight: 600;
}

.substrip-actions {
  display: flex;
  gap: 8px;
}

.selection-snapshot,
.progress-overview {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-bottom: 14px;
}

.snapshot-item,
.overview-metric {
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(245, 248, 253, 0.98);
  border: 1px solid rgba(15, 39, 68, 0.06);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.planner-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(320px, 0.92fr);
  gap: 16px;
  margin-bottom: 18px;
}

.planner-pane {
  padding: 18px;
  border-radius: 20px;
  background: rgba(248, 250, 255, 0.96);
  border: 1px solid rgba(15, 39, 68, 0.06);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hint-box {
  padding: 14px 16px;
  border-radius: 16px;
  background: rgba(91, 140, 255, 0.08);
  color: #42576f;
  font-size: 12px;
  line-height: 1.7;
}

.hint-box ul,
.guide-list {
  margin: 8px 0 0;
  padding-left: 18px;
}

.hint-title,
.settings-title {
  font-size: 13px;
  font-weight: 700;
  color: #122033;
}

.inline-actions,
.primary-actions,
.startbar-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.task-preview-list,
.manual-task-list,
.step-timeline {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.task-preview-item,
.manual-task-item,
.step-row,
.example-block {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(15, 39, 68, 0.06);
  background: rgba(248, 250, 255, 0.96);
}

.task-preview-main {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.task-preview-detail {
  margin-top: 8px;
}

.manual-edit-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 12px;
}

.manual-edit-head strong {
  color: #122033;
}

.manual-edit-head span {
  color: #607287;
  font-size: 12px;
}

.manual-task-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.manual-task-grid,
.settings-grid.two {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.flow-line {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.flow-node {
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid rgba(15, 39, 68, 0.06);
  background: rgba(248, 250, 255, 0.96);
  display: flex;
  gap: 12px;
}

.flow-node.active {
  background: rgba(91, 140, 255, 0.10);
  border-color: rgba(91, 140, 255, 0.18);
}

.flow-dot {
  min-width: 54px;
  height: 32px;
  border-radius: 999px;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 700;
  background: #122033;
  color: #fff;
}

.flow-node.active .flow-dot {
  background: #5b8cff;
}

.flow-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.flow-copy strong {
  color: #122033;
}

.flow-copy span {
  color: #607287;
  font-size: 12px;
  line-height: 1.6;
}

.guide-list {
  color: #42576f;
  font-size: 13px;
  line-height: 1.75;
}

.ready-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 18px;
  padding: 14px 16px;
  border-radius: 18px;
  background: rgba(248, 250, 255, 0.96);
  border: 1px solid rgba(15, 39, 68, 0.06);
}

.ready-row,
.settings-kv {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.sticky-panel {
  position: sticky;
  top: 20px;
}

.settings-group {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.settings-group + .settings-group {
  margin-top: 22px;
  padding-top: 22px;
  border-top: 1px solid rgba(15, 39, 68, 0.06);
}

.field-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field-block > span {
  color: #607287;
  font-size: 12px;
}

.field-block.full {
  margin-top: 4px;
}

.toggle-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.strategy-panel {
  padding: 14px 16px;
  border-radius: 16px;
  background: rgba(91, 140, 255, 0.08);
  color: #42576f;
  font-size: 13px;
  line-height: 1.8;
}

.example-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.example-block strong {
  color: #122033;
}

.example-block code,
.step-row code {
  display: block;
  padding: 10px 12px;
  border-radius: 12px;
  background: rgba(15, 39, 68, 0.06);
  color: #1d3147;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  line-height: 1.7;
}

.sticky-startbar {
  position: sticky;
  bottom: 16px;
  z-index: 12;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 14px 16px;
  border-radius: 22px;
  border: 1px solid rgba(15, 39, 68, 0.08);
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 14px 42px rgba(9, 26, 54, 0.10);
  backdrop-filter: blur(14px);
}

.startbar-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.startbar-copy strong {
  color: #122033;
}

.startbar-copy span {
  color: #607287;
  font-size: 12px;
  line-height: 1.6;
}

.wide-button {
  width: 100%;
}

.drawer-account-head {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 14px;
}

.drawer-account-head strong,
.step-meta strong {
  color: #122033;
}

.drawer-account-head span,
.step-meta span,
.step-row p {
  color: #607287;
}

.step-row.success {
  background: rgba(31, 179, 120, 0.08);
}

.step-row.failed {
  background: rgba(244, 92, 92, 0.08);
}

.step-row.running {
  background: rgba(245, 166, 35, 0.10);
}

.step-row.warning {
  background: rgba(245, 166, 35, 0.10);
}

.step-meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.step-row p {
  margin: 10px 0 0;
  font-size: 13px;
  line-height: 1.7;
}

:deep(.soft-table .el-table),
:deep(.soft-table .el-table__inner-wrapper),
:deep(.soft-table .el-table th.el-table__cell),
:deep(.soft-table .el-table tr),
:deep(.soft-table .el-table td.el-table__cell) {
  background: transparent;
}

:deep(.soft-table .el-table th.el-table__cell) {
  color: #607287;
  font-weight: 600;
}

:deep(.soft-table .el-table td.el-table__cell) {
  color: #122033;
}

:deep(.soft-table .el-table__body tr:hover > td.el-table__cell) {
  background: rgba(91, 140, 255, 0.05) !important;
}

@media (max-width: 1360px) {
  .workspace-grid,
  .hero-slab,
  .planner-grid {
    grid-template-columns: 1fr;
  }

  .sticky-panel {
    position: static;
  }
}

@media (max-width: 1180px) {
  .workflow-strip,
  .hero-stats,
  .selection-snapshot,
  .progress-overview,
  .flow-line,
  .manual-task-grid,
  .settings-grid.two {
    grid-template-columns: 1fr 1fr;
  }

  .card-head,
  .substrip,
  .sticky-startbar {
    flex-direction: column;
    align-items: stretch;
  }

  .search-input {
    width: 100%;
  }
}

@media (max-width: 768px) {
  .workflow-strip,
  .hero-stats,
  .selection-snapshot,
  .progress-overview,
  .flow-line,
  .manual-task-grid,
  .settings-grid.two {
    grid-template-columns: 1fr;
  }

  .hero-title {
    font-size: 28px;
  }

  .inline-actions,
  .primary-actions,
  .startbar-actions,
  .substrip-actions,
  .card-actions {
    flex-direction: column;
    align-items: stretch;
  }
}

/* --- redesign v4: premium nurturing workbench --- */
.nurture-page {
  gap: 18px;
  padding-bottom: 92px;
}

.nurture-page .studio-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 16px;
  align-items: end;
  padding: 20px 22px;
  border-radius: 28px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background:
    radial-gradient(circle at top right, rgba(121, 169, 255, 0.14), transparent 32%),
    linear-gradient(180deg, rgba(8, 14, 25, 0.98), rgba(12, 20, 34, 0.96));
  box-shadow: 0 24px 60px rgba(4, 9, 18, 0.28);
}

.nurture-page .header-copy {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.nurture-page .header-kicker {
  display: inline-flex;
  width: fit-content;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(121, 169, 255, 0.18);
  background: rgba(121, 169, 255, 0.12);
  color: #b9ccff;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.nurture-page .header-title {
  margin: 0;
  max-width: 16ch;
  color: #f7fbff;
  font-size: clamp(28px, 3vw, 36px);
  line-height: 1.06;
  text-wrap: balance;
}

.nurture-page .header-subtitle {
  margin: 0;
  max-width: 560px;
  color: rgba(223, 233, 247, 0.7);
  font-size: 13px;
  line-height: 1.62;
}

.nurture-page .header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.nurture-page .header-actions :deep(.el-button) {
  min-height: 42px;
}

.nurture-page .headline-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.nurture-page .metric-card,
.nurture-page .selection-toolbar,
.nurture-page .batch-summary-strip,
.nurture-page .summary-pill,
.nurture-page .bulk-task-panel,
.nurture-page .parsed-task-chip,
.nurture-page .search-task-card,
.nurture-page .task-preview-item,
.nurture-page .manual-task-item,
.nurture-page .step-row,
.nurture-page .example-block,
.nurture-page .strategy-panel,
.nurture-page .sticky-startbar,
.nurture-page .substrip,
.nurture-page .snapshot-item,
.nurture-page .overview-metric,
.nurture-page .flow-node,
.nurture-page .planner-pane,
.nurture-page .ready-panel {
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(255, 255, 255, 0.04);
  box-shadow: none;
}

.nurture-page .metric-card {
  padding: 14px 16px;
  border-radius: 18px;
}

.nurture-page .metric-label,
.nurture-page .metric-note,
.nurture-page .card-subtitle,
.nurture-page .selection-note,
.nurture-page .preview-head span,
.nurture-page .parsed-task-meta,
.nurture-page .parsed-task-users,
.nurture-page .bulk-task-copy span,
.nurture-page .bulk-task-hint,
.nurture-page .account-cell span,
.nurture-page .compact-stack span,
.nurture-page .substrip-copy span,
.nurture-page .snapshot-item span,
.nurture-page .overview-metric span,
.nurture-page .flow-copy span,
.nurture-page .hint-box,
.nurture-page .guide-list,
.nurture-page .ready-row span,
.nurture-page .startbar-copy span,
.nurture-page .drawer-account-head span,
.nurture-page .step-meta span,
.nurture-page .step-row p,
.nurture-page .field-block > span,
.nurture-page .settings-kv span {
  color: rgba(223, 233, 247, 0.66);
}

.nurture-page .metric-value,
.nurture-page .card-title,
.nurture-page .bulk-task-copy strong,
.nurture-page .preview-head strong,
.nurture-page .parsed-task-title,
.nurture-page .search-task-head strong,
.nurture-page .account-cell strong,
.nurture-page .compact-stack strong,
.nurture-page .substrip-copy strong,
.nurture-page .snapshot-item strong,
.nurture-page .overview-metric strong,
.nurture-page .flow-copy strong,
.nurture-page .hint-title,
.nurture-page .settings-title,
.nurture-page .ready-row strong,
.nurture-page .startbar-copy strong,
.nurture-page .drawer-account-head strong,
.nurture-page .step-meta strong,
.nurture-page .manual-edit-head strong,
.nurture-page .example-block strong {
  color: #f7fbff;
}

.nurture-page .metric-value {
  font-size: 24px;
  line-height: 1;
}

.nurture-page .card-title {
  font-size: 18px;
  letter-spacing: -0.02em;
}

.nurture-page .card-head,
.nurture-page .substrip,
.nurture-page .sticky-startbar {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
}

.nurture-page .card-actions,
.nurture-page .selection-actions,
.nurture-page .header-actions,
.nurture-page .bulk-task-actions,
.nurture-page .startbar-actions,
.nurture-page .substrip-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}

.nurture-page .batch-summary-strip,
.nurture-page .parsed-task-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.nurture-page .summary-pill {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px 16px;
  border-radius: 18px;
}

.nurture-page .studio-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(320px, 0.86fr);
  gap: 18px;
  align-items: start;
}

.nurture-page .main-column,
.nurture-page .side-column {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.nurture-page .search-input {
  width: 320px;
}

.nurture-page .slot-group-list {
  display: grid;
  gap: 12px;
}

.nurture-page .slot-group-card {
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 24px;
  background: #fbfbf8;
  overflow: hidden;
}

.nurture-page .slot-group-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
  padding: 16px 18px;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
  background: #f7f8f3;
}

.nurture-page .slot-group-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.nurture-page .slot-group-title {
  font-weight: 700;
  color: #111111;
}

.nurture-page .slot-group-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  color: rgba(15, 23, 42, 0.62);
  font-size: 12px;
  line-height: 1.6;
}

.nurture-page .slot-group-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

.nurture-page .slot-account-list {
  display: flex;
  flex-direction: column;
}

.nurture-page .slot-account-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  padding: 16px 18px;
  border-top: 1px solid rgba(17, 24, 39, 0.05);
  transition: background 0.18s ease, border-color 0.18s ease;
}

.nurture-page .slot-account-row:first-child {
  border-top: none;
}

.nurture-page .slot-account-row.selected {
  background: rgba(183, 255, 44, 0.10);
}

.nurture-page .slot-account-row.running {
  border-left: 3px solid rgba(52, 199, 89, 0.36);
  padding-left: 15px;
}

.nurture-page .slot-account-check {
  align-self: flex-start;
  padding-top: 12px;
}

.nurture-page .slot-account-status {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.nurture-page .table-scroll-shell {
  width: 100%;
  overflow-x: auto;
}

.nurture-page .table-scroll-shell :deep(.el-table) {
  min-width: 640px;
}

.nurture-page :deep(.el-table),
.nurture-page :deep(.el-table__inner-wrapper),
.nurture-page :deep(.el-table tr),
.nurture-page :deep(.el-table th.el-table__cell),
.nurture-page :deep(.el-table td.el-table__cell) {
  background: transparent;
}

.nurture-page :deep(.el-table th.el-table__cell) {
  color: rgba(223, 233, 247, 0.58);
}

.nurture-page :deep(.el-table td.el-table__cell) {
  color: #eef5ff;
}

.nurture-page :deep(.el-table__body tr:hover > td.el-table__cell) {
  background: rgba(121, 169, 255, 0.05) !important;
}

.nurture-page .nurture-account-table :deep(.el-table__row .el-table__cell) {
  padding-top: 14px;
  padding-bottom: 14px;
}

.nurture-page :deep(.el-progress-bar__outer) {
  background: rgba(255, 255, 255, 0.08);
}

.nurture-page .workflow-index,
.nurture-page .flow-dot {
  background: rgba(121, 169, 255, 0.18);
  color: #f7fbff;
}

.nurture-page .workflow-step.active,
.nurture-page .flow-node.active {
  background: rgba(121, 169, 255, 0.12);
  border-color: rgba(121, 169, 255, 0.18);
}

.nurture-page .strategy-panel,
.nurture-page .hint-box {
  color: rgba(223, 233, 247, 0.72);
}

@media (max-width: 1360px) {
  .nurture-page .studio-layout,
  .nurture-page .headline-metrics {
    grid-template-columns: 1fr 1fr;
  }
}

@media (max-width: 960px) {
  .nurture-page .studio-header,
  .nurture-page .card-head,
  .nurture-page .substrip,
  .nurture-page .sticky-startbar,
  .nurture-page .slot-group-head,
  .nurture-page .slot-account-row {
    grid-template-columns: 1fr;
    flex-direction: column;
    align-items: stretch;
  }

  .nurture-page .batch-summary-strip,
  .nurture-page .parsed-task-grid,
  .nurture-page .headline-metrics,
  .nurture-page .studio-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .nurture-page .search-input {
    width: 100%;
  }

  .nurture-page .table-scroll-shell {
    padding-bottom: 4px;
  }

  .nurture-page .slot-account-row {
    gap: 10px;
  }

  .nurture-page .slot-account-check {
    padding-top: 0;
  }

  .nurture-page .slot-account-status {
    justify-content: flex-start;
  }
}

/* --- redesign v7 editorial white nurturing center --- */
.nurture-page {
  gap: 18px;
  color: #14171a;
}

.nurture-page .studio-header,
.nurture-page .workbench-card,
.nurture-page .settings-card,
.nurture-page .task-preview-item,
.nurture-page .manual-task-item,
.nurture-page .step-row,
.nurture-page .example-block,
.nurture-page .strategy-panel,
.nurture-page .sticky-startbar,
.nurture-page .substrip,
.nurture-page .snapshot-item,
.nurture-page .overview-metric,
.nurture-page .flow-node,
.nurture-page .planner-pane,
.nurture-page .ready-panel,
.nurture-page .metric-card,
.nurture-page .summary-pill {
  border: 1px solid rgba(17, 24, 39, 0.06);
  box-shadow: none;
}

.nurture-page .studio-header,
.nurture-page .workbench-card,
.nurture-page .settings-card {
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.nurture-page .studio-header {
  padding: 24px;
  border-radius: 28px;
}

.nurture-page .header-kicker {
  border-color: rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
  color: #6b7786;
}

.nurture-page .header-title,
.nurture-page .metric-value,
.nurture-page .card-title,
.nurture-page .bulk-task-copy strong,
.nurture-page .preview-head strong,
.nurture-page .parsed-task-title,
.nurture-page .search-task-head strong,
.nurture-page .account-cell strong,
.nurture-page .compact-stack strong,
.nurture-page .substrip-copy strong,
.nurture-page .snapshot-item strong,
.nurture-page .overview-metric strong,
.nurture-page .flow-copy strong,
.nurture-page .hint-title,
.nurture-page .settings-title,
.nurture-page .ready-row strong,
.nurture-page .startbar-copy strong,
.nurture-page .drawer-account-head strong,
.nurture-page .step-meta strong,
.nurture-page .manual-edit-head strong,
.nurture-page .example-block strong {
  color: #111111;
}

.nurture-page .header-subtitle,
.nurture-page .metric-label,
.nurture-page .metric-note,
.nurture-page .card-subtitle,
.nurture-page .selection-note,
.nurture-page .preview-head span,
.nurture-page .parsed-task-meta,
.nurture-page .parsed-task-users,
.nurture-page .bulk-task-copy span,
.nurture-page .bulk-task-hint,
.nurture-page .account-cell span,
.nurture-page .compact-stack span,
.nurture-page .substrip-copy span,
.nurture-page .snapshot-item span,
.nurture-page .overview-metric span,
.nurture-page .flow-copy span,
.nurture-page .hint-box,
.nurture-page .guide-list,
.nurture-page .ready-row span,
.nurture-page .startbar-copy span,
.nurture-page .drawer-account-head span,
.nurture-page .step-meta span,
.nurture-page .step-row p,
.nurture-page .field-block > span,
.nurture-page .settings-kv span {
  color: rgba(15, 23, 42, 0.68);
}

.nurture-page .nurture-meta-pill {
  background: #f4f5ef;
  color: #5f6c7b;
}

.nurture-page .metric-card,
.nurture-page .summary-pill,
.nurture-page .task-preview-item,
.nurture-page .manual-task-item,
.nurture-page .example-block,
.nurture-page .strategy-panel,
.nurture-page .sticky-startbar,
.nurture-page .substrip,
.nurture-page .snapshot-item,
.nurture-page .overview-metric,
.nurture-page .flow-node,
.nurture-page .planner-pane,
.nurture-page .ready-panel,
.nurture-page .step-row {
  background: #fbfbf8;
}

.nurture-page .workflow-step.active,
.nurture-page .flow-node.active {
  background: rgba(183, 255, 44, 0.16);
  border-color: rgba(183, 255, 44, 0.28);
}

.nurture-page .workflow-index,
.nurture-page .flow-dot {
  background: rgba(183, 255, 44, 0.24);
  color: #111111;
}

.nurture-page :deep(.el-table__body tr:hover > td.el-table__cell) {
  background: #fafaf7 !important;
}

.nurture-page :deep(.el-progress-bar__outer) {
  background: #eceee8;
}


/* --- redesign v12 nurturing center editorial refinement --- */
.nurturing-center-page .studio-header {
  padding: 24px 26px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 18px;
  align-items: end;
}

.nurturing-center-page .header-copy {
  max-width: 760px;
}

.nurturing-center-page .header-actions {
  align-items: flex-start;
}

.nurturing-center-page .metric-card,
.nurturing-center-page .search-task-card,
.nurturing-center-page .settings-card,
.nurturing-center-page .ready-panel {
  background: #fbfbf8;
}

.nurturing-center-page .sticky-card {
  position: sticky;
  top: 24px;
}

.nurturing-center-page .search-task-list {
  display: grid;
  gap: 10px;
}

.nurturing-center-page .footer-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

@media (min-width: 1180px) {
  .nurturing-center-page .studio-layout {
    grid-template-columns: minmax(0, 1fr) 320px;
  }

  .nurturing-center-page .headline-metrics {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (min-width: 900px) and (max-width: 1179px) {
  .nurturing-center-page .studio-layout {
    grid-template-columns: minmax(0, 1fr) 320px;
  }

  .nurturing-center-page .headline-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

/* --- nurturing center dense account list refinement --- */
.nurturing-center-page .toolbar-select {
  width: 150px;
}

.nurturing-center-page .nurture-account-board {
  display: grid;
  gap: 14px;
}

.nurturing-center-page .nurture-account-board-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
}

.nurturing-center-page .nurture-account-board-note {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nurturing-center-page .nurture-account-board-note strong,
.nurturing-center-page .device-copy strong {
  color: #111111;
}

.nurturing-center-page .nurture-account-board-note span,
.nurturing-center-page .nurture-account-board-stats span,
.nurturing-center-page .device-copy span,
.nurturing-center-page .execution-state small,
.nurturing-center-page .settings-row span {
  color: rgba(15, 23, 42, 0.68);
  font-size: 12px;
  line-height: 1.65;
}

.nurturing-center-page .nurture-account-board-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.nurturing-center-page .nurture-account-board-stats span {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 10px;
  border-radius: 999px;
  background: #f3f4ef;
}

.nurturing-center-page .flat-account-table-shell {
  overflow: auto;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 24px;
  background: #fbfbf8;
}

.nurturing-center-page .flat-account-table {
  min-width: 1024px;
}

.nurturing-center-page .flat-account-head,
.nurturing-center-page .flat-account-row {
  display: grid;
  grid-template-columns: 48px minmax(240px, 2.3fr) 96px 88px minmax(220px, 1.7fr) 120px minmax(180px, 1.5fr);
  gap: 12px;
  align-items: center;
  padding: 14px 18px;
}

.nurturing-center-page .flat-account-head {
  position: sticky;
  top: 0;
  z-index: 2;
  background: #f3f4ef;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
}

.nurturing-center-page .flat-account-head .cell {
  color: rgba(15, 23, 42, 0.56);
  font-size: 12px;
  font-weight: 700;
}

.nurturing-center-page .flat-account-row {
  border-top: 1px solid rgba(17, 24, 39, 0.05);
  background: #ffffff;
}

.nurturing-center-page .flat-account-row:first-of-type {
  border-top: none;
}

.nurturing-center-page .flat-account-row.selected {
  background: rgba(183, 255, 44, 0.10);
}

.nurturing-center-page .flat-account-row.blocked {
  background: #fafaf7;
}

.nurturing-center-page .cell {
  min-width: 0;
}

.nurturing-center-page .cell-region,
.nurturing-center-page .cell-slot,
.nurturing-center-page .cell-runtime {
  white-space: nowrap;
}

.nurturing-center-page .execution-state,
.nurturing-center-page .device-copy {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.nurturing-center-page .execution-state small,
.nurturing-center-page .device-copy span {
  word-break: break-word;
}

.nurturing-center-page .nurture-account-board-footer {
  display: flex;
  justify-content: flex-end;
}

.nurturing-center-page .settings-list {
  display: grid;
  gap: 10px;
}

.nurturing-center-page .settings-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  padding: 12px 14px;
  border-radius: 16px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
}

.nurturing-center-page .settings-row strong {
  color: #111111;
  max-width: 60%;
  text-align: right;
  line-height: 1.55;
  word-break: break-word;
}

@media (min-width: 1501px) {
  .nurturing-center-page .studio-layout {
    grid-template-columns: minmax(0, 1fr) 340px;
  }
}

@media (max-width: 1500px) {
  .nurturing-center-page .studio-layout {
    grid-template-columns: 1fr;
  }

  .nurturing-center-page .sticky-card {
    position: static;
    top: auto;
  }
}

@media (max-width: 1360px) {
  .nurturing-center-page .flat-account-table {
    min-width: 0;
  }

  .nurturing-center-page .flat-account-head,
  .nurturing-center-page .flat-account-row {
    grid-template-columns: 48px minmax(240px, 2.6fr) 96px 88px minmax(220px, 1.9fr);
  }

  .nurturing-center-page .cell-region,
  .nurturing-center-page .cell-device {
    display: none;
  }
}

@media (max-width: 1120px) {
  .nurturing-center-page .nurture-account-board-head,
  .nurturing-center-page .nurture-account-board-footer {
    flex-direction: column;
    align-items: stretch;
  }

  .nurturing-center-page .toolbar-select {
    width: 100%;
  }
}


/* --- redesign v16: clean account pool for large batches --- */
.nurturing-center-page .studio-layout {
  grid-template-columns: 1fr;
}

.nurturing-center-page .main-column {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.nurturing-center-page .studio-topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 18px 22px;
  border-radius: 24px;
  background: #ffffff;
  border: 1px solid rgba(17, 24, 39, 0.06);
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.nurturing-center-page .studio-topbar-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nurturing-center-page .studio-topbar-copy h1 {
  margin: 0;
  color: #111111;
  font-size: 28px;
  line-height: 1.12;
}

.nurturing-center-page .studio-topbar-copy p {
  margin: 0;
  color: rgba(15, 23, 42, 0.62);
  font-size: 13px;
  line-height: 1.6;
}

.nurturing-center-page .studio-topbar-actions,
.nurturing-center-page .quickbar-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.nurturing-center-page .account-pool-card :deep(.el-card__body) {
  padding: 0;
}

.nurturing-center-page .account-pool-head {
  align-items: center;
}

.nurturing-center-page .account-pool-actions {
  align-items: center;
}

.nurturing-center-page .pool-mode-switch {
  display: inline-flex;
  gap: 2px;
  padding: 4px;
  border-radius: 999px;
  background: #f1f2ed;
  border: 1px solid rgba(17, 24, 39, 0.07);
}

.nurturing-center-page .pool-mode-switch button {
  border: 0;
  min-width: 72px;
  height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  background: transparent;
  color: rgba(15, 23, 42, 0.62);
  font-size: 13px;
  font-weight: 800;
  cursor: pointer;
}

.nurturing-center-page .pool-mode-switch button.active {
  background: #111111;
  color: #fff;
}

.nurturing-center-page .account-pool {
  background: #ffffff;
}

.nurturing-center-page .account-pool-toolbar {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
  background: #fcfcf9;
}

.nurturing-center-page .account-pool-filters,
.nurturing-center-page .account-pool-bulk-actions,
.nurturing-center-page .category-manage-actions,
.nurturing-center-page .account-list-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.nurturing-center-page .account-pool-filters {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(280px, 1.6fr) 150px 150px auto;
  gap: 10px;
  align-items: center;
}

.nurturing-center-page .account-pool-search {
  width: 100%;
}

.nurturing-center-page .account-pool-bulk-actions.compact {
  gap: 4px 12px;
  justify-content: flex-end;
  align-self: start;
}

.nurturing-center-page .account-pool-bulk-actions.compact span {
  color: rgba(15, 23, 42, 0.58);
  font-size: 12px;
  line-height: 1.5;
}

.nurturing-center-page .category-manage-bar {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) auto;
  gap: 14px;
  align-items: center;
  padding: 14px 18px;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
  background: #f7f8f3;
}

.nurturing-center-page .category-manage-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nurturing-center-page .category-manage-copy strong {
  color: #111111;
  font-size: 13px;
}

.nurturing-center-page .category-manage-copy span {
  color: rgba(15, 23, 42, 0.62);
  font-size: 12px;
  line-height: 1.6;
}

.nurturing-center-page .category-manage-actions .el-input,
.nurturing-center-page .category-manage-actions .el-select {
  width: 210px;
}

.nurturing-center-page .account-pool-body {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  min-height: 520px;
}

.nurturing-center-page .account-group-sidebar {
  border-right: 1px solid rgba(17, 24, 39, 0.06);
  background: #fbfbf8;
  padding: 10px;
  max-height: 760px;
  overflow: auto;
}

.nurturing-center-page .group-nav-item {
  width: 100%;
  border: 0;
  border-radius: 10px;
  background: transparent;
  padding: 8px 10px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  text-align: left;
  cursor: pointer;
  color: #111111;
}

.nurturing-center-page .group-nav-item + .group-nav-item {
  margin-top: 2px;
}

.nurturing-center-page .group-nav-item:hover {
  background: rgba(255, 255, 255, 0.7);
}

.nurturing-center-page .group-nav-item.active {
  background: #ffffff;
  box-shadow: inset 0 0 0 1px rgba(17, 24, 39, 0.08);
}

.nurturing-center-page .group-nav-item span {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nurturing-center-page .group-nav-item strong {
  color: inherit;
  font-size: 13px;
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.nurturing-center-page .group-nav-item small {
  color: rgba(15, 23, 42, 0.58);
  font-size: 11px;
  line-height: 1.45;
}

.nurturing-center-page .group-nav-item b {
  min-width: 52px;
  min-height: 20px;
  padding: 0 8px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: rgba(15, 23, 42, 0.06);
  color: rgba(15, 23, 42, 0.72);
  font-size: 10px;
  font-weight: 800;
  white-space: nowrap;
}

.nurturing-center-page .account-list-panel {
  min-width: 0;
  padding: 14px;
  background: #ffffff;
}

.nurturing-center-page .account-list-summary {
  display: flex;
  justify-content: flex-start;
  gap: 8px;
  align-items: flex-start;
  margin-bottom: 8px;
  padding: 0 0 8px;
  border: 0;
  border-radius: 0;
  background: transparent;
}

.nurturing-center-page .account-list-summary > div:first-child {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.nurturing-center-page .account-list-summary strong {
  color: #111111;
  font-size: 15px;
}

.nurturing-center-page .account-list-summary small {
  color: #9a6b2f;
  font-size: 11px;
  line-height: 1.5;
}

.nurturing-center-page .account-list-summary span,
.nurturing-center-page .account-list-metrics span {
  color: rgba(15, 23, 42, 0.62);
  font-size: 12px;
  line-height: 1.55;
}

.nurturing-center-page .account-list-summary.compact {
  padding-bottom: 8px;
}

.nurturing-center-page .account-list-metrics span {
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  background: #f0f1eb;
  font-weight: 700;
}

.nurturing-center-page .account-table-lite {
  width: 100%;
  overflow: auto;
  border: 1px solid rgba(17, 24, 39, 0.07);
  border-radius: 18px;
  background: #ffffff;
}

.nurturing-center-page .account-table-lite-head,
.nurturing-center-page .account-table-lite-row {
  min-width: 680px;
  display: grid;
  grid-template-columns: 44px minmax(260px, 2.1fr) minmax(120px, 0.9fr) minmax(180px, 1.2fr);
  gap: 12px;
  align-items: center;
  padding: 12px 14px;
}

.nurturing-center-page .account-table-lite-head {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #f2f3ee;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
  color: rgba(15, 23, 42, 0.56);
  font-size: 12px;
  font-weight: 800;
}

.nurturing-center-page .account-table-lite-row {
  border-bottom: 1px solid rgba(17, 24, 39, 0.055);
  transition: background 0.16s ease;
}

.nurturing-center-page .account-table-lite-row:last-child {
  border-bottom: 0;
}

.nurturing-center-page .account-table-lite-row:hover {
  background: #fbfbf8;
}

.nurturing-center-page .account-table-lite-row.selected {
  background: rgba(183, 255, 44, 0.12);
}

.nurturing-center-page .account-table-lite-row.blocked {
  background: #fafaf7;
  opacity: 0.72;
}

.nurturing-center-page .account-row-check {
  display: flex;
  align-items: center;
  justify-content: center;
}

.nurturing-center-page .account-row-main {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.nurturing-center-page .account-row-group,
.nurturing-center-page .account-row-status {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.nurturing-center-page .account-row-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.nurturing-center-page .account-row-group small,
.nurturing-center-page .account-row-status small,
.nurturing-center-page .account-cell small {
  color: rgba(15, 23, 42, 0.58);
  font-size: 11px;
  line-height: 1.45;
  word-break: break-word;
}

.nurturing-center-page .selected-filter-check {
  margin-left: 2px;
  white-space: nowrap;
}

.nurturing-center-page .account-list-footer {
  display: flex;
  justify-content: flex-end;
  padding-top: 14px;
}

.nurturing-center-page .nurture-quickbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
  border-radius: 20px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
}

.nurturing-center-page .quickbar-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  flex: 1;
}

.nurturing-center-page .quickbar-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.nurturing-center-page .quickbar-item span {
  color: rgba(15, 23, 42, 0.56);
  font-size: 11px;
}

.nurturing-center-page .quickbar-item strong {
  color: #111111;
  font-size: 14px;
  line-height: 1.4;
  word-break: break-word;
}

.nurturing-center-page .recent-batches-card {
  margin-top: 0;
}

.nurturing-center-page .recent-batch-list {
  display: grid;
  gap: 8px;
}

.nurturing-center-page .recent-batch-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 12px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 14px;
  background: #fbfbf8;
}

.nurturing-center-page .recent-batch-main {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.nurturing-center-page .recent-batch-main strong {
  color: #111111;
  font-size: 13px;
  line-height: 1.4;
}

.nurturing-center-page .recent-batch-meta,
.nurturing-center-page .recent-batch-more {
  color: rgba(15, 23, 42, 0.58);
  font-size: 12px;
  line-height: 1.5;
}

.nurturing-center-page .recent-batch-more {
  padding: 4px 2px 0;
}

@media (max-width: 1500px) {
  .nurturing-center-page .account-pool-filters {
    grid-template-columns: minmax(220px, 1fr) 140px 140px auto;
  }
}

@media (max-width: 1180px) {
  .nurturing-center-page .studio-topbar,
  .nurturing-center-page .account-pool-toolbar,
  .nurturing-center-page .account-list-summary,
  .nurturing-center-page .category-manage-bar,
  .nurturing-center-page .nurture-quickbar {
    flex-direction: column;
    align-items: stretch;
  }

  .nurturing-center-page .account-pool-body {
    grid-template-columns: 1fr;
  }

  .nurturing-center-page .account-pool-filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .nurturing-center-page .quickbar-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .nurturing-center-page .account-group-sidebar {
    max-height: none;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 6px;
    border-right: 0;
    border-bottom: 1px solid rgba(17, 24, 39, 0.06);
  }

  .nurturing-center-page .group-nav-item + .group-nav-item {
    margin-top: 0;
  }

  .nurturing-center-page .account-pool-search {
    width: 100%;
  }
}

@media (max-width: 720px) {
  .nurturing-center-page .studio-topbar-actions,
  .nurturing-center-page .account-pool-filters,
  .nurturing-center-page .account-pool-bulk-actions,
  .nurturing-center-page .category-manage-actions,
  .nurturing-center-page .account-pool-actions {
    flex-direction: column;
    align-items: stretch;
  }

  .nurturing-center-page .pool-mode-switch,
  .nurturing-center-page .category-manage-actions .el-input,
  .nurturing-center-page .category-manage-actions .el-select,
  .nurturing-center-page .studio-topbar-actions .el-button,
  .nurturing-center-page .quickbar-actions .el-button,
  .nurturing-center-page .account-pool-filters .el-input,
  .nurturing-center-page .account-pool-filters .el-select {
    width: 100%;
  }

  .nurturing-center-page .pool-mode-switch button {
    flex: 1;
  }

  .nurturing-center-page .quickbar-metrics {
    grid-template-columns: 1fr;
  }

  .nurturing-center-page .account-pool-filters {
    grid-template-columns: 1fr;
  }

  .nurturing-center-page .recent-batch-row {
    grid-template-columns: 1fr;
    align-items: flex-start;
  }
}

/* --- 2026 nurture redesign: command workspace --- */
.nurture-redesign-page {
  --nurture-ink: #17211b;
  --nurture-muted: rgba(23, 33, 27, 0.62);
  --nurture-soft: rgba(23, 33, 27, 0.08);
  --nurture-line: rgba(23, 33, 27, 0.1);
  --nurture-paper: rgba(255, 255, 255, 0.94);
  --nurture-cream: #f6f5ee;
  --nurture-mint: #d7f4df;
  --nurture-green: #245c4d;
  --nurture-lime: #c8f169;
  gap: 16px !important;
  color: var(--nurture-ink) !important;
}

.nurture-redesign-page .nurture-alert {
  margin: 0 !important;
}

.nurture-redesign-page .nurture-hero {
  position: relative;
  overflow: hidden;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 20px;
  align-items: end;
  min-height: 210px;
  padding: 28px;
  border: 1px solid rgba(255, 255, 255, 0.42);
  border-radius: 34px;
  background:
    radial-gradient(circle at 88% 18%, rgba(200, 241, 105, 0.5), transparent 25%),
    radial-gradient(circle at 8% 4%, rgba(215, 244, 223, 0.88), transparent 30%),
    linear-gradient(135deg, #fbfaf4 0%, #edf5ed 52%, #dceee0 100%);
  box-shadow: 0 24px 70px rgba(36, 92, 77, 0.12);
}

.nurture-redesign-page .nurture-hero::after {
  content: '';
  position: absolute;
  right: 32px;
  top: 28px;
  width: 230px;
  height: 120px;
  border-radius: 999px;
  border: 1px solid rgba(36, 92, 77, 0.12);
  background:
    linear-gradient(90deg, rgba(255, 255, 255, 0.62) 1px, transparent 1px),
    linear-gradient(rgba(255, 255, 255, 0.62) 1px, transparent 1px);
  background-size: 28px 28px;
  transform: rotate(-11deg);
  opacity: 0.52;
  pointer-events: none;
}

.nurture-redesign-page .nurture-hero__copy,
.nurture-redesign-page .nurture-hero__actions {
  position: relative;
  z-index: 1;
}

.nurture-redesign-page .nurture-hero__copy {
  display: grid;
  gap: 12px;
  max-width: 760px;
}

.nurture-redesign-page .nurture-eyebrow {
  width: fit-content;
  min-height: 30px;
  display: inline-flex;
  align-items: center;
  padding: 0 12px;
  border-radius: 999px;
  background: rgba(36, 92, 77, 0.1);
  color: #245c4d;
  font-size: 11px;
  font-weight: 900;
  letter-spacing: 0.14em;
}

.nurture-redesign-page .nurture-hero h2 {
  margin: 0;
  max-width: 13ch;
  color: #0f1b16;
  font-size: clamp(34px, 4vw, 58px);
  line-height: 0.95;
  letter-spacing: -0.075em;
}

.nurture-redesign-page .nurture-hero p {
  max-width: 68ch;
  margin: 0;
  color: var(--nurture-muted);
  font-size: 14px;
  line-height: 1.75;
}

.nurture-redesign-page .hero-chip-row,
.nurture-redesign-page .nurture-hero__actions,
.nurture-redesign-page .card-actions,
.nurture-redesign-page .account-pool-bulk-actions,
.nurture-redesign-page .category-manage-actions,
.nurture-redesign-page .account-list-metrics,
.nurture-redesign-page .account-row-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.nurture-redesign-page .hero-chip-row span,
.nurture-redesign-page .nurture-meta-pill {
  display: inline-flex !important;
  align-items: center !important;
  min-height: 32px !important;
  padding: 0 12px !important;
  border-radius: 999px !important;
  border: 1px solid rgba(36, 92, 77, 0.12) !important;
  background: rgba(255, 255, 255, 0.62) !important;
  color: rgba(23, 33, 27, 0.72) !important;
  font-size: 12px !important;
  font-weight: 800 !important;
}

.nurture-redesign-page .nurture-hero__actions {
  justify-content: flex-end;
}

.nurture-redesign-page .nurture-metrics,
.nurture-redesign-page .nurture-flow-strip {
  display: grid;
  gap: 12px;
}

.nurture-redesign-page .nurture-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.nurture-redesign-page .metric-tile,
.nurture-redesign-page .flow-check,
.nurture-redesign-page .nurture-panel,
.nurture-redesign-page .launch-card,
.nurture-redesign-page .bulk-task-panel,
.nurture-redesign-page .parsed-task-chip,
.nurture-redesign-page .search-task-card,
.nurture-redesign-page .summary-pill {
  border: 1px solid var(--nurture-line) !important;
  background: var(--nurture-paper) !important;
  box-shadow: 0 18px 46px rgba(23, 33, 27, 0.055) !important;
}

.nurture-redesign-page .metric-tile {
  min-height: 128px;
  display: grid;
  gap: 8px;
  align-content: space-between;
  padding: 18px;
  border-radius: 26px;
}

.nurture-redesign-page .metric-tile--dark {
  background:
    radial-gradient(circle at 92% 10%, rgba(200, 241, 105, 0.34), transparent 36%),
    linear-gradient(145deg, #14231c, #21382f) !important;
  color: #ffffff !important;
}

.nurture-redesign-page .metric-tile span,
.nurture-redesign-page .metric-tile small {
  color: var(--nurture-muted);
  font-size: 12px;
  line-height: 1.55;
}

.nurture-redesign-page .metric-tile--dark span,
.nurture-redesign-page .metric-tile--dark small {
  color: rgba(255, 255, 255, 0.68);
}

.nurture-redesign-page .metric-tile strong {
  color: var(--nurture-ink);
  font-size: clamp(26px, 3vw, 38px);
  line-height: 1;
  letter-spacing: -0.06em;
}

.nurture-redesign-page .metric-tile--dark strong {
  color: #ffffff;
}

.nurture-redesign-page .nurture-flow-strip {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.nurture-redesign-page .flow-check {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 76px;
  padding: 14px 16px;
  border-radius: 24px;
}

.nurture-redesign-page .flow-check i,
.nurture-redesign-page .section-index,
.nurture-redesign-page .flow-step-index {
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  border-radius: 999px;
  background: rgba(23, 33, 27, 0.08);
  color: rgba(23, 33, 27, 0.62);
  font-style: normal;
  font-size: 12px;
  font-weight: 900;
}

.nurture-redesign-page .flow-check.complete i,
.nurture-redesign-page .flow-step.active .flow-step-index {
  background: var(--nurture-green);
  color: #ffffff;
}

.nurture-redesign-page .flow-check div {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.nurture-redesign-page .flow-check strong,
.nurture-redesign-page .card-title,
.nurture-redesign-page .account-cell strong,
.nurture-redesign-page .compact-stack strong,
.nurture-redesign-page .bulk-task-copy strong,
.nurture-redesign-page .preview-head strong,
.nurture-redesign-page .parsed-task-title,
.nurture-redesign-page .search-task-head strong,
.nurture-redesign-page .rail-section-head strong,
.nurture-redesign-page .recent-batch-main strong {
  color: var(--nurture-ink) !important;
}

.nurture-redesign-page .flow-check span,
.nurture-redesign-page .card-subtitle,
.nurture-redesign-page .account-cell span,
.nurture-redesign-page .account-cell small,
.nurture-redesign-page .compact-stack span,
.nurture-redesign-page .bulk-task-copy span,
.nurture-redesign-page .bulk-task-hint,
.nurture-redesign-page .preview-head span,
.nurture-redesign-page .parsed-task-meta,
.nurture-redesign-page .parsed-task-users,
.nurture-redesign-page .account-row-status small,
.nurture-redesign-page .account-row-group small,
.nurture-redesign-page .recent-batch-meta,
.nurture-redesign-page .recent-batch-more {
  color: var(--nurture-muted) !important;
}

.nurture-redesign-page .nurture-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 370px;
  gap: 16px;
  align-items: start;
}

.nurture-redesign-page .nurture-main-stack,
.nurture-redesign-page .nurture-launch-rail {
  display: grid;
  gap: 16px;
  min-width: 0;
}

.nurture-redesign-page .nurture-launch-rail {
  position: sticky;
  top: 18px;
}

.nurture-redesign-page .nurture-panel {
  overflow: hidden;
  border-radius: 28px !important;
}

.nurture-redesign-page .nurture-panel :deep(.el-card__header) {
  padding: 20px 22px 16px !important;
  border-bottom: 1px solid var(--nurture-line) !important;
}

.nurture-redesign-page .nurture-panel :deep(.el-card__body) {
  padding: 0 !important;
}

.nurture-redesign-page .panel-heading,
.nurture-redesign-page .panel-title-block,
.nurture-redesign-page .preview-head,
.nurture-redesign-page .search-task-head,
.nurture-redesign-page .rail-section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.nurture-redesign-page .panel-title-block {
  justify-content: flex-start;
}

.nurture-redesign-page .section-index {
  background: var(--nurture-ink);
  color: #ffffff;
}

.nurture-redesign-page .card-title {
  font-size: 20px !important;
  font-weight: 900 !important;
  letter-spacing: -0.04em !important;
}

.nurture-redesign-page .card-subtitle {
  margin-top: 5px;
  font-size: 13px !important;
  line-height: 1.62 !important;
}

.nurture-redesign-page .pool-mode-switch {
  display: inline-flex;
  gap: 4px;
  padding: 5px;
  border-radius: 999px;
  border: 1px solid var(--nurture-line);
  background: var(--nurture-cream);
}

.nurture-redesign-page .pool-mode-switch button {
  min-width: 82px;
  height: 36px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--nurture-muted);
  font-size: 13px;
  font-weight: 900;
  cursor: pointer;
  transition: background 0.18s ease, color 0.18s ease, transform 0.18s ease;
}

.nurture-redesign-page .pool-mode-switch button.active {
  background: var(--nurture-ink);
  color: #ffffff;
  transform: translateY(-1px);
}

.nurture-redesign-page .account-pool {
  background: #ffffff;
}

.nurture-redesign-page .account-command-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 14px;
  align-items: center;
  padding: 16px 18px;
  border-bottom: 1px solid var(--nurture-line);
  background: linear-gradient(180deg, #fffef9, #fbfaf4);
}

.nurture-redesign-page .account-pool-filters {
  display: grid !important;
  grid-template-columns: minmax(260px, 1fr) 150px 150px auto !important;
  gap: 10px !important;
  align-items: center !important;
}

.nurture-redesign-page .account-pool-search {
  width: 100% !important;
}

.nurture-redesign-page .toolbar-select {
  width: 100% !important;
}

.nurture-redesign-page .category-manage-bar {
  display: grid;
  grid-template-columns: minmax(240px, 1fr) auto;
  gap: 14px;
  align-items: center;
  padding: 14px 18px;
  border-bottom: 1px solid var(--nurture-line);
  background: rgba(215, 244, 223, 0.42);
}

.nurture-redesign-page .category-manage-copy {
  display: grid;
  gap: 4px;
}

.nurture-redesign-page .category-manage-copy strong {
  color: var(--nurture-ink);
}

.nurture-redesign-page .category-manage-copy span {
  color: var(--nurture-muted);
  font-size: 12px;
  line-height: 1.6;
}

.nurture-redesign-page .category-manage-actions .el-input,
.nurture-redesign-page .category-manage-actions .el-select {
  width: 220px;
}

.nurture-redesign-page .account-pool-body {
  display: grid !important;
  grid-template-columns: 238px minmax(0, 1fr) !important;
  min-height: 600px;
}

.nurture-redesign-page .account-group-sidebar {
  max-height: 820px;
  overflow: auto;
  padding: 12px;
  border-right: 1px solid var(--nurture-line);
  background:
    linear-gradient(180deg, rgba(246, 245, 238, 0.95), rgba(255, 255, 255, 0.95));
}

.nurture-redesign-page .group-nav-item {
  width: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 11px 12px;
  border: 1px solid transparent;
  border-radius: 16px;
  background: transparent;
  color: var(--nurture-ink);
  text-align: left;
  cursor: pointer;
  transition: background 0.18s ease, border-color 0.18s ease, transform 0.18s ease;
}

.nurture-redesign-page .group-nav-item + .group-nav-item {
  margin-top: 6px;
}

.nurture-redesign-page .group-nav-item:hover {
  background: rgba(255, 255, 255, 0.72);
  transform: translateX(2px);
}

.nurture-redesign-page .group-nav-item.active {
  border-color: rgba(36, 92, 77, 0.16);
  background: #ffffff;
  box-shadow: 0 10px 24px rgba(23, 33, 27, 0.07);
}

.nurture-redesign-page .group-nav-item span {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.nurture-redesign-page .group-nav-item strong {
  overflow: hidden;
  color: var(--nurture-ink);
  font-size: 13px;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nurture-redesign-page .group-nav-item small {
  overflow: hidden;
  color: var(--nurture-muted);
  font-size: 11px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nurture-redesign-page .group-nav-item b {
  min-width: 28px;
  height: 24px;
  display: grid;
  place-items: center;
  border-radius: 999px;
  background: var(--nurture-green);
  color: #ffffff;
  font-size: 11px;
}

.nurture-redesign-page .account-list-panel {
  min-width: 0;
  padding: 16px;
  background: #ffffff;
}

.nurture-redesign-page .account-list-summary {
  display: grid !important;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 14px;
  align-items: start;
  margin: 0 0 12px !important;
  padding: 0 !important;
  border: 0 !important;
  background: transparent !important;
}

.nurture-redesign-page .account-list-summary > div:first-child {
  display: grid;
  gap: 4px;
}

.nurture-redesign-page .account-list-summary strong {
  color: var(--nurture-ink);
  font-size: 16px;
}

.nurture-redesign-page .account-list-summary span {
  color: var(--nurture-muted);
  font-size: 12px;
  line-height: 1.55;
}

.nurture-redesign-page .account-list-summary small {
  color: #8a5c13;
  font-size: 11px;
}

.nurture-redesign-page .account-list-metrics span {
  min-height: 30px;
  padding: 0 10px;
  border-radius: 999px;
  background: var(--nurture-cream);
  color: rgba(23, 33, 27, 0.7);
  font-size: 12px;
  font-weight: 800;
}

.nurture-redesign-page .account-table-lite {
  overflow: auto;
  border: 1px solid var(--nurture-line);
  border-radius: 22px;
  background: #ffffff;
}

.nurture-redesign-page .account-table-lite-head,
.nurture-redesign-page .account-table-lite-row {
  min-width: 760px;
  display: grid !important;
  grid-template-columns: 44px minmax(300px, 2fr) minmax(140px, 0.8fr) minmax(210px, 1fr) !important;
  gap: 14px !important;
  align-items: center;
  padding: 13px 16px !important;
}

.nurture-redesign-page .account-table-lite-head {
  position: sticky;
  top: 0;
  z-index: 1;
  border-bottom: 1px solid var(--nurture-line);
  background: var(--nurture-cream);
  color: rgba(23, 33, 27, 0.52);
  font-size: 12px;
  font-weight: 900;
}

.nurture-redesign-page .account-table-lite-row {
  border-bottom: 1px solid rgba(23, 33, 27, 0.07);
  background: #ffffff;
  transition: background 0.18s ease, transform 0.18s ease;
}

.nurture-redesign-page .account-table-lite-row:last-child {
  border-bottom: 0;
}

.nurture-redesign-page .account-table-lite-row:hover {
  background: #fbfaf4;
}

.nurture-redesign-page .account-table-lite-row.selected {
  background: rgba(215, 244, 223, 0.55);
}

.nurture-redesign-page .account-table-lite-row.blocked {
  background: #faf9f2;
  opacity: 0.68;
}

.nurture-redesign-page .account-row-check {
  display: flex;
  justify-content: center;
}

.nurture-redesign-page .account-row-main {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.nurture-redesign-page .nurture-account-avatar {
  width: 46px;
  height: 46px;
  border-radius: 16px;
  background:
    radial-gradient(circle at 25% 20%, #ffffff, transparent 42%),
    linear-gradient(135deg, var(--nurture-mint), var(--nurture-lime));
  color: var(--nurture-ink);
  font-weight: 900;
}

.nurture-redesign-page .account-cell,
.nurture-redesign-page .account-row-group,
.nurture-redesign-page .account-row-status,
.nurture-redesign-page .bulk-task-copy,
.nurture-redesign-page .compact-stack {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.nurture-redesign-page .account-cell span,
.nurture-redesign-page .account-cell small,
.nurture-redesign-page .account-row-group small,
.nurture-redesign-page .account-row-status small {
  overflow: hidden;
  text-overflow: ellipsis;
}

.nurture-redesign-page .account-list-footer {
  display: flex;
  justify-content: flex-end;
  padding-top: 14px;
}

.nurture-redesign-page .task-panel :deep(.el-card__body),
.nurture-redesign-page .live-batch-panel :deep(.el-card__body) {
  padding: 18px !important;
}

.nurture-redesign-page .task-composer-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(320px, 0.95fr);
  gap: 14px;
  align-items: stretch;
}

.nurture-redesign-page .bulk-task-panel,
.nurture-redesign-page .parsed-task-preview {
  display: grid !important;
  gap: 14px !important;
  align-content: start;
  padding: 16px !important;
  border-radius: 22px !important;
  background: #fbfaf4 !important;
}

.nurture-redesign-page .parsed-task-preview {
  border: 1px solid var(--nurture-line);
}

.nurture-redesign-page .bulk-task-actions {
  display: grid !important;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px !important;
  align-items: center;
}

.nurture-redesign-page .parsed-task-grid {
  display: grid !important;
  grid-template-columns: 1fr !important;
  gap: 10px !important;
}

.nurture-redesign-page .parsed-task-chip {
  display: grid;
  gap: 6px;
  padding: 13px 14px !important;
  border-radius: 18px !important;
  background: #ffffff !important;
}

.nurture-redesign-page .search-task-list {
  display: grid !important;
  gap: 10px !important;
  margin-top: 14px;
}

.nurture-redesign-page .search-task-card {
  display: grid;
  gap: 12px;
  padding: 14px !important;
  border-radius: 20px !important;
  background: #ffffff !important;
}

.nurture-redesign-page .search-task-grid {
  display: grid;
  grid-template-columns: minmax(180px, 0.85fr) minmax(180px, 0.85fr) minmax(240px, 1.3fr);
  gap: 10px;
}

.nurture-redesign-page .launch-card {
  display: grid;
  gap: 16px;
  padding: 18px;
  border-radius: 28px;
}

.nurture-redesign-page .launch-card--primary {
  overflow: hidden;
  background:
    radial-gradient(circle at top right, rgba(200, 241, 105, 0.34), transparent 34%),
    linear-gradient(145deg, #112019, #1f392f) !important;
  color: #ffffff;
}

.nurture-redesign-page .launch-card-head,
.nurture-redesign-page .launch-hero-number {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
}

.nurture-redesign-page .launch-card-head span,
.nurture-redesign-page .launch-hero-number span {
  color: rgba(255, 255, 255, 0.66);
  font-size: 12px;
}

.nurture-redesign-page .launch-card-head strong {
  color: #ffffff;
  font-size: 14px;
}

.nurture-redesign-page .launch-hero-number strong {
  color: #ffffff;
  font-size: 58px;
  line-height: 0.9;
  letter-spacing: -0.07em;
}

.nurture-redesign-page .launch-checklist {
  display: grid;
  gap: 10px;
}

.nurture-redesign-page .launch-check {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr);
  gap: 10px;
  align-items: flex-start;
  padding: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.055);
}

.nurture-redesign-page .launch-check i {
  width: 18px;
  height: 18px;
  margin-top: 2px;
  border-radius: 50%;
  border: 2px solid rgba(255, 255, 255, 0.28);
}

.nurture-redesign-page .launch-check.complete i {
  border-color: var(--nurture-lime);
  background: var(--nurture-lime);
  box-shadow: inset 0 0 0 4px #1f392f;
}

.nurture-redesign-page .launch-check div {
  display: grid;
  gap: 3px;
}

.nurture-redesign-page .launch-check strong {
  color: #ffffff;
  font-size: 13px;
}

.nurture-redesign-page .launch-check small {
  color: rgba(255, 255, 255, 0.62);
  font-size: 12px;
  line-height: 1.5;
}

.nurture-redesign-page .launch-button {
  width: 100%;
  min-height: 46px;
}

.nurture-redesign-page .rail-section-head {
  align-items: baseline;
}

.nurture-redesign-page .rail-section-head span {
  color: var(--nurture-muted);
  font-size: 12px;
}

.nurture-redesign-page .settings-grid {
  display: grid !important;
  grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
  gap: 10px !important;
}

.nurture-redesign-page .settings-grid label {
  display: grid;
  gap: 8px;
  min-width: 0;
}

.nurture-redesign-page .settings-grid label > span {
  color: var(--nurture-muted);
  font-size: 12px;
  font-weight: 800;
}

.nurture-redesign-page .settings-grid :deep(.el-input-number) {
  width: 100%;
}

.nurture-redesign-page .switch-list {
  display: grid;
  gap: 10px;
}

.nurture-redesign-page .switch-list label {
  min-height: 40px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 10px;
  border: 1px solid var(--nurture-line);
  border-radius: 16px;
  background: #fbfaf4;
  color: var(--nurture-ink);
  font-size: 13px;
  font-weight: 800;
}

.nurture-redesign-page .rail-kv-list {
  display: grid;
  gap: 10px;
}

.nurture-redesign-page .rail-kv-list div {
  display: grid;
  gap: 4px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--nurture-line);
}

.nurture-redesign-page .rail-kv-list div:last-child {
  padding-bottom: 0;
  border-bottom: 0;
}

.nurture-redesign-page .rail-kv-list span {
  color: var(--nurture-muted);
  font-size: 12px;
}

.nurture-redesign-page .rail-kv-list strong {
  color: var(--nurture-ink);
  font-size: 13px;
  line-height: 1.55;
  word-break: break-word;
}

.nurture-redesign-page .recent-batch-list {
  display: grid;
  gap: 8px;
}

.nurture-redesign-page .recent-batch-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 6px 10px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid var(--nurture-line);
  border-radius: 16px;
  background: #fbfaf4;
}

.nurture-redesign-page .recent-batch-main {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.nurture-redesign-page .recent-batch-meta {
  grid-column: 1;
  font-size: 12px;
}

.nurture-redesign-page .recent-batch-row .el-button {
  grid-row: 1 / span 2;
  grid-column: 2;
}

.nurture-redesign-page .batch-summary-strip {
  display: grid !important;
  grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
  gap: 10px !important;
  margin-bottom: 14px;
}

.nurture-redesign-page .summary-pill {
  display: grid;
  gap: 6px;
  padding: 14px 16px !important;
  border-radius: 18px !important;
  background: #fbfaf4 !important;
}

.nurture-redesign-page .summary-pill span {
  color: var(--nurture-muted);
  font-size: 12px;
}

.nurture-redesign-page .summary-pill strong {
  color: var(--nurture-ink);
  word-break: break-word;
}

.nurture-redesign-page .flow-track {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.nurture-redesign-page .flow-step {
  display: flex;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--nurture-line);
  border-radius: 18px;
  background: #fbfaf4;
}

.nurture-redesign-page .flow-step.active {
  border-color: rgba(36, 92, 77, 0.24);
  background: rgba(215, 244, 223, 0.5);
}

.nurture-redesign-page .flow-step-body {
  display: grid;
  gap: 4px;
}

.nurture-redesign-page .flow-step-body strong {
  color: var(--nurture-ink);
  font-size: 13px;
}

.nurture-redesign-page .flow-step-body span {
  color: var(--nurture-muted);
  font-size: 12px;
  line-height: 1.45;
}

.nurture-redesign-page .table-scroll-shell {
  overflow-x: auto;
  border: 1px solid var(--nurture-line);
  border-radius: 20px;
}

.nurture-redesign-page :deep(.el-table),
.nurture-redesign-page :deep(.el-table__inner-wrapper),
.nurture-redesign-page :deep(.el-table tr),
.nurture-redesign-page :deep(.el-table th.el-table__cell),
.nurture-redesign-page :deep(.el-table td.el-table__cell) {
  background: transparent !important;
}

.nurture-redesign-page :deep(.el-table th.el-table__cell) {
  color: var(--nurture-muted) !important;
  font-weight: 800;
}

.nurture-redesign-page :deep(.el-table td.el-table__cell) {
  color: var(--nurture-ink) !important;
}

.nurture-redesign-page :deep(.el-table__body tr:hover > td.el-table__cell) {
  background: rgba(215, 244, 223, 0.28) !important;
}

.nurture-redesign-page :deep(.el-input__wrapper),
.nurture-redesign-page :deep(.el-textarea__inner),
.nurture-redesign-page :deep(.el-select__wrapper),
.nurture-redesign-page :deep(.el-input-number__wrapper) {
  border-radius: 14px !important;
  box-shadow: 0 0 0 1px var(--nurture-line) inset !important;
}

.nurture-redesign-page :deep(.el-input__wrapper:hover),
.nurture-redesign-page :deep(.el-textarea__inner:hover),
.nurture-redesign-page :deep(.el-select__wrapper:hover),
.nurture-redesign-page :deep(.el-input-number__wrapper:hover) {
  box-shadow: 0 0 0 1px rgba(36, 92, 77, 0.22) inset !important;
}

@media (max-width: 1180px) {
  .nurture-redesign-page .nurture-workspace {
    grid-template-columns: minmax(0, 1fr);
  }

  .nurture-redesign-page .nurture-launch-rail {
    position: static;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .nurture-redesign-page .launch-card--primary {
    grid-row: span 2;
  }
}

@media (max-width: 1180px) {
  .nurture-redesign-page .nurture-hero,
  .nurture-redesign-page .account-command-bar,
  .nurture-redesign-page .category-manage-bar,
  .nurture-redesign-page .account-list-summary,
  .nurture-redesign-page .task-composer-grid {
    grid-template-columns: 1fr !important;
  }

  .nurture-redesign-page .nurture-metrics,
  .nurture-redesign-page .nurture-flow-strip,
  .nurture-redesign-page .nurture-launch-rail {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .nurture-redesign-page .nurture-hero__actions,
  .nurture-redesign-page .account-pool-bulk-actions,
  .nurture-redesign-page .account-list-metrics {
    justify-content: flex-start;
  }

  .nurture-redesign-page .account-pool-body {
    grid-template-columns: 1fr !important;
  }

  .nurture-redesign-page .account-group-sidebar {
    max-height: none;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 8px;
    border-right: 0;
    border-bottom: 1px solid var(--nurture-line);
  }

  .nurture-redesign-page .group-nav-item + .group-nav-item {
    margin-top: 0;
  }
}

@media (max-width: 820px) {
  .nurture-redesign-page .nurture-metrics,
  .nurture-redesign-page .nurture-flow-strip,
  .nurture-redesign-page .nurture-launch-rail,
  .nurture-redesign-page .account-pool-filters,
  .nurture-redesign-page .settings-grid,
  .nurture-redesign-page .search-task-grid,
  .nurture-redesign-page .batch-summary-strip {
    grid-template-columns: 1fr !important;
  }

  .nurture-redesign-page .nurture-hero {
    min-height: 0;
    padding: 22px;
    border-radius: 28px;
  }

  .nurture-redesign-page .nurture-hero h2 {
    max-width: none;
    font-size: 38px;
  }

  .nurture-redesign-page .panel-heading,
  .nurture-redesign-page .panel-title-block,
  .nurture-redesign-page .bulk-task-actions,
  .nurture-redesign-page .category-manage-actions,
  .nurture-redesign-page .account-pool-bulk-actions {
    flex-direction: column;
    align-items: stretch;
  }

  .nurture-redesign-page .category-manage-actions .el-input,
  .nurture-redesign-page .category-manage-actions .el-select,
  .nurture-redesign-page .pool-mode-switch,
  .nurture-redesign-page .pool-mode-switch button,
  .nurture-redesign-page .nurture-hero__actions .el-button,
  .nurture-redesign-page .account-pool-bulk-actions .el-button {
    width: 100%;
  }

  .nurture-redesign-page .pool-mode-switch button {
    flex: 1;
  }

  .nurture-redesign-page .account-table-lite-head,
  .nurture-redesign-page .account-table-lite-row {
    min-width: 700px;
  }
}

</style>
