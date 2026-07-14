<template>
  <div class="page-shell nurturing-center-page nurture-page">
    <el-alert
      v-if="loadErrorText"
      :title="loadErrorText"
      type="warning"
      :closable="false"
      show-icon
      class="page-alert"
    />

    <section class="nurture-hero">
      <div>
        <span class="hero-kicker">养号工作台</span>
        <h2>先放目标笔记，再选坑位和账号</h2>
        <p>按真实执行路径配置：系统读取目标笔记内容生成评论，找空闲坑位恢复号档后开始养号。</p>
      </div>
      <div class="hero-actions">
        <el-button @click="refreshWorkbench" :loading="loadingBootstrap">刷新数据</el-button>
        <el-button type="primary" size="large" :disabled="!launchReady" @click="startBatch" :loading="creatingBatch">
          {{ launchButtonText }}
        </el-button>
      </div>
    </section>

    <section class="nurture-metrics">
      <article class="metric-card metric-card--dark">
        <span>已选账号</span>
        <strong>{{ selectedAccountIds.length }}</strong>
        <small>{{ selectedSlotSummary }}</small>
      </article>
      <article class="metric-card">
        <span>目标笔记</span>
        <strong>{{ targetNoteUrlCount }}</strong>
        <small>{{ targetNoteUrlCount ? '评论按笔记内容 AI 生成' : '先粘贴小红书笔记链接' }}</small>
      </article>
      <article class="metric-card">
        <span>恢复坑位</span>
        <strong>{{ selectedRestoreSlots.length ? `${selectedRestoreSlots.length} 个` : '自动' }}</strong>
        <small>{{ selectedRestoreSlotSummary }}</small>
      </article>
      <article class="metric-card">
        <span>账号池</span>
        <strong>{{ totalRunnableAccountCount }}</strong>
        <small>可养 · {{ totalBlockedAccountCount }} 个不可选</small>
      </article>
    </section>

    <section class="flow-strip">
      <article v-for="item in launchChecklist" :key="item.key" class="flow-item" :class="{ complete: item.ready }">
        <i>{{ item.index }}</i>
        <div>
          <strong>{{ item.title }}</strong>
          <span>{{ item.detail }}</span>
        </div>
      </article>
    </section>

    <section class="nurture-workspace">
      <div class="main-stack">
        <el-card class="work-card">
          <template #header>
            <div class="card-head">
              <div class="card-title-block">
                <span class="section-index">01</span>
                <div>
                  <div class="card-title">目标笔记链接</div>
                  <div class="card-subtitle">粘贴要养的笔记链接，一行一个。搜索词只放在补充搜索里，不会拿目标链接当搜索词。</div>
                </div>
              </div>
            </div>
          </template>

          <div class="target-composer">
            <el-input
              v-model="form.target_note_urls_text"
              type="textarea"
              :rows="5"
              placeholder="粘贴小红书笔记链接，例如：http://xhslink.com/o/..."
            />
            <div class="target-meta">
              <span>{{ targetNoteUrlCount ? `已识别 ${targetNoteUrlCount} 条笔记链接` : '链接读取成功后会自动拿标题、正文和作者，用来生成评论与匹配目标笔记。' }}</span>
              <el-tag size="small" type="success">AI 评论默认开启</el-tag>
            </div>
          </div>
        </el-card>

        <el-card class="work-card restore-card">
          <template #header>
            <div class="card-head">
              <div class="card-title-block">
                <span class="section-index">02</span>
                <div>
                  <div class="card-title">恢复坑位</div>
                  <div class="card-subtitle">默认找没有任务的坑位；需要固定位置时，像注册页一样手动勾选。</div>
                </div>
              </div>
              <div class="card-actions">
                <el-button v-if="selectedRestoreSlotKeys.length" text @click="clearRestoreSlotSelection">恢复自动</el-button>
                <el-button plain @click="restoreSlotPickerExpanded = !restoreSlotPickerExpanded">
                  {{ restoreSlotPickerExpanded ? '隐藏坑位' : '选择坑位' }}
                </el-button>
              </div>
            </div>
          </template>

          <div class="restore-mode-grid">
            <button
              type="button"
              class="restore-mode"
              :class="{ active: !selectedRestoreSlots.length }"
              @click="clearRestoreSlotSelection"
            >
              <span>推荐</span>
              <strong>自动空闲坑位</strong>
              <small>{{ restoreSlotOptions.length ? `${restoreSlotOptions.length} 个候选坑位，系统排队恢复` : '暂无候选坑位，请刷新同步' }}</small>
            </button>
            <button
              type="button"
              class="restore-mode"
              :class="{ active: selectedRestoreSlots.length }"
              @click="restoreSlotPickerExpanded = true"
            >
              <span>手动</span>
              <strong>{{ selectedRestoreSlots.length ? `已选 ${selectedRestoreSlots.length} 个坑位` : '指定恢复坑位' }}</strong>
              <small>{{ selectedRestoreSlots.length ? selectedRestoreSlotSummary : '需要固定坑位时再勾选' }}</small>
            </button>
          </div>

          <div v-if="restoreSlotPickerExpanded || selectedRestoreSlotKeys.length" class="restore-slot-picker">
            <div class="inline-head">
              <div>
                <strong>可恢复坑位</strong>
                <span>不选择就是自动找空闲坑位；选择后会按这些坑位排队执行。</span>
              </div>
              <el-button v-if="selectedRestoreSlotKeys.length" text @click="clearRestoreSlotSelection">清空选择</el-button>
            </div>
            <el-alert
              v-if="restoreSlotSelectionWarning"
              :title="restoreSlotSelectionWarning"
              type="warning"
              :closable="false"
              show-icon
            />
            <div v-if="restoreSlotOptions.length" class="restore-slot-grid">
              <button
                v-for="slot in restoreSlotOptions"
                :key="slot.key"
                type="button"
                class="restore-slot"
                :class="{ selected: isRestoreSlotSelected(slot) }"
                @click="toggleRestoreSlotSelection(slot)"
              >
                <span>
                  <strong>{{ restoreSlotLabel(slot) }}</strong>
                  <small>{{ slot.cloud_name || '未命名云机' }}</small>
                </span>
                <em>{{ restoreSlotMeta(slot) }}</em>
              </button>
            </div>
            <el-empty v-else :image-size="72" description="当前没有可用空闲恢复坑位" />
          </div>
        </el-card>

        <el-card class="work-card account-card">
          <template #header>
            <div class="card-head">
              <div class="card-title-block">
                <span class="section-index">03</span>
                <div>
                  <div class="card-title">选择账号</div>
                  <div class="card-subtitle">默认只看未发过笔记的可养账号；账号头像、注册时间和当前席位会一起显示。</div>
                </div>
              </div>
              <div class="group-switch" role="tablist" aria-label="账号分组方式">
                <button type="button" :class="{ active: accountGroupMode === 'slot' }" @click="setAccountGroupMode('slot')">按席位</button>
                <button type="button" :class="{ active: accountGroupMode === 'custom' }" @click="setAccountGroupMode('custom')">按分类</button>
              </div>
            </div>
          </template>

          <div class="account-toolbar">
            <el-input v-model="accountSearch" clearable placeholder="搜索账号、手机、地区、席位或分类" class="account-search" />
            <el-select v-model="accountStatusFilter" placeholder="运行状态">
              <el-option v-for="item in accountStatusOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-select v-model="slotFilter" clearable placeholder="席位筛选">
              <el-option v-for="item in slotFilterOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-checkbox v-model="onlyFreshAccounts">只看未发笔记</el-checkbox>
            <el-checkbox v-model="onlySelected">只看已选</el-checkbox>
          </div>

          <div class="bulk-row">
            <div>
              <strong>{{ activeAccountGroup.title }}</strong>
              <span>{{ activeAccountGroup.description }}</span>
            </div>
            <div class="bulk-actions">
              <el-button v-if="pagedAccounts.length" plain @click="selectCurrentPage">选中本页</el-button>
              <el-button v-if="accountGroupFilteredAccounts.length" plain @click="selectAllVisible">选中当前组</el-button>
              <el-button v-if="selectedAccountIds.length" text @click="clearSelection">清空</el-button>
            </div>
          </div>

          <div v-if="accountGroupMode === 'custom'" class="category-bar">
            <div>
              <strong>自定义分类</strong>
              <span>先勾选账号，再归入项目组、城市组或阶段组。</span>
            </div>
            <div class="category-actions">
              <el-input v-model="customCategoryDraft" placeholder="新增分类，例如：苏州一组" clearable @keyup.enter="addCustomCategory" />
              <el-button @click="addCustomCategory">新增</el-button>
              <el-select
                v-model="bulkAssignCategory"
                clearable
                placeholder="已选账号归类"
                :disabled="!selectedAccountIds.length"
                @change="assignCategoryToSelected"
              >
                <el-option v-for="item in accountCategoryOptions" :key="item" :label="item" :value="item" />
              </el-select>
            </div>
          </div>

          <div class="account-layout">
            <aside class="group-sidebar">
              <button
                type="button"
                class="group-item"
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
                class="group-item"
                :class="{ active: activeAccountGroupKey === group.key }"
                @click="setActiveAccountGroup(group.key)"
              >
                <span>
                  <strong>{{ group.title }}</strong>
                  <small>{{ group.runnableCount }} 可养 · {{ group.blockedCount }} 不可选</small>
                </span>
                <b v-if="group.selectedCount">{{ group.selectedCount }}</b>
              </button>
            </aside>

            <section class="account-list">
              <div class="account-list-head">
                <span>{{ accountGroupFilteredAccounts.length }} 条</span>
                <span>{{ runnableAccountCount }} 可养</span>
                <span>{{ blockedAccountCount }} 不可选</span>
                <span v-if="warningAccountCount">{{ warningAccountCount }} 个环境提醒</span>
              </div>

              <div v-if="pagedAccounts.length" class="account-table">
                <div class="account-row account-row--head">
                  <div></div>
                  <div>账号</div>
                  <div>注册时间</div>
                  <div>{{ accountGroupMode === 'custom' ? '分类' : '席位' }}</div>
                  <div>状态</div>
                </div>
                <article
                  v-for="row in pagedAccounts"
                  :key="row.id"
                  class="account-row"
                  :class="{ selected: isAccountSelected(row), blocked: !canSelectAccount(row) }"
                >
                  <div class="check-cell">
                    <el-checkbox
                      :model-value="isAccountSelected(row)"
                      :disabled="!canSelectAccount(row)"
                      @change="toggleAccountSelection(row, $event)"
                    />
                  </div>

                  <div class="account-identity">
                    <div class="account-avatar">
                      <img v-if="accountAvatarUrl(row)" :src="accountAvatarUrl(row)" :alt="accountDisplayName(row)" @error="markAccountAvatarBroken(row)" />
                      <span v-else>{{ accountInitial(row) }}</span>
                    </div>
                    <div class="account-copy">
                      <strong>{{ accountDisplayName(row) }}</strong>
                      <span>{{ accountHandle(row) || row.phone || '未识别账号' }}</span>
                      <small>{{ compactEnvironmentLabel(row) }}</small>
                    </div>
                  </div>

                  <div class="account-register">
                    <strong>{{ formatRegisterDate(row) }}</strong>
                    <small>{{ registerDateSource(row) }}</small>
                  </div>

                  <div class="account-group-cell">
                    <template v-if="accountGroupMode === 'custom'">
                      <el-select :model-value="accountCategory(row)" size="small" filterable @change="setAccountCategory(row, $event)">
                        <el-option v-for="item in accountCategoryOptions" :key="item" :label="item" :value="item" />
                      </el-select>
                      <small>{{ slotLabel(row) }}</small>
                    </template>
                    <template v-else>
                      <span class="soft-pill">{{ slotLabel(row) }}</span>
                    </template>
                  </div>

                  <div class="account-state">
                    <div class="tag-row">
                      <el-tag size="small" :type="row.is_running ? 'success' : 'info'">{{ row.is_running ? '运行中' : '未运行' }}</el-tag>
                      <el-tag size="small" :type="canSelectAccount(row) ? 'success' : 'warning'">{{ canSelectAccount(row) ? '可养' : '不可选' }}</el-tag>
                    </div>
                    <small v-if="!canSelectAccount(row)">{{ accountBlockedReason(row) }}</small>
                    <small v-else-if="row.nurture_warning_reasons?.length">{{ row.nurture_warning_reasons.join('、') }}</small>
                  </div>
                </article>
              </div>

              <el-empty v-else :image-size="80" description="当前筛选下没有匹配账号" />

              <div class="pagination-row">
                <el-pagination
                  v-model:current-page="accountPage"
                  v-model:page-size="accountPageSize"
                  background
                  layout="total, sizes, prev, pager, next"
                  :page-sizes="[30, 50, 100, 200]"
                  :total="accountGroupFilteredAccounts.length"
                />
              </div>
            </section>
          </div>
        </el-card>

        <el-card class="work-card">
          <template #header>
            <div class="card-head">
              <div class="card-title-block">
                <span class="section-index">04</span>
                <div>
                  <div class="card-title">补充搜索任务</div>
                  <div class="card-subtitle">有目标链接时这里可以留空；需要指定搜索词时，只填写搜索词和目标用户。</div>
                </div>
              </div>
              <el-button @click="addSearchTask">新增搜索任务</el-button>
            </div>
          </template>

          <div class="search-task-layout">
            <div class="bulk-task">
              <strong>批量导入</strong>
              <span>每行一条；格式可写“搜索词｜目标用户｜标题关键词”。</span>
              <el-input
                v-model="searchTaskBulkInput"
                type="textarea"
                :rows="6"
                placeholder="建发朗月｜苏州璟园｜宋韵,院墅"
              />
              <el-button type="primary" plain @click="applyBulkSearchTasks">解析并合并</el-button>
            </div>
            <div class="task-preview">
              <div class="inline-head">
                <div>
                  <strong>执行预览</strong>
                  <span>{{ effectiveSearchTasks.length ? `将执行 ${effectiveSearchTasks.length} 组补充搜索` : '没有补充搜索任务' }}</span>
                </div>
              </div>
              <div v-if="effectiveSearchTasks.length" class="task-chip-list">
                <article v-for="task in effectiveSearchTasks" :key="`preview-${task.keyword}`" class="task-chip">
                  <strong>{{ task.keyword }}</strong>
                  <span>{{ task.target_users?.length ? `目标用户：${task.target_users.join('、')}` : '不指定用户' }}</span>
                  <small v-if="task.note_title_keywords?.length">标题关键词：{{ task.note_title_keywords.join(' / ') }}</small>
                </article>
              </div>
              <el-empty v-else :image-size="72" description="目标链接养号可不填搜索词" />
            </div>
          </div>

          <div class="search-task-list">
            <article v-for="task in searchTaskDrafts" :key="task.id" class="search-task-row">
              <div class="search-task-head">
                <strong>任务 {{ task.order }}</strong>
                <el-button v-if="searchTaskDrafts.length > 1" text type="danger" @click="removeSearchTask(task.id)">删除</el-button>
              </div>
              <div class="search-task-grid">
                <el-input v-model="task.keyword" placeholder="搜索词，例如：建发朗月" />
                <el-input v-model="task.targetUsersText" placeholder="目标用户，多个用逗号分隔" />
                <el-input v-model="task.noteTitleKeywordsText" placeholder="标题关键词，可留空" />
              </div>
            </article>
          </div>
        </el-card>

        <el-card v-if="activeBatchId" class="work-card">
          <template #header>
            <div class="card-head">
              <div class="card-title-block">
                <span class="section-index">05</span>
                <div>
                  <div class="card-title">实时批次进度</div>
                  <div class="card-subtitle">查看当前阶段、账号结果和最近消息。</div>
                </div>
              </div>
              <div class="card-actions">
                <el-button @click="refreshActiveBatch" :loading="batchRefreshing">刷新状态</el-button>
                <el-button v-if="canCancelActiveBatch" type="danger" plain @click="cancelActiveBatchAction">暂停批次</el-button>
              </div>
            </div>
          </template>

          <div class="batch-summary">
            <div>
              <span>批次号</span>
              <strong>{{ activeBatchId }}</strong>
            </div>
            <div>
              <span>状态</span>
              <strong>{{ statusLabel(activeBatchStatus?.status) }}</strong>
            </div>
            <div>
              <span>进度</span>
              <strong>{{ Math.round(activeBatchStatus?.progress_percentage || 0) }}%</strong>
            </div>
          </div>

          <el-table :data="batchDetails" size="small" class="batch-table">
            <el-table-column label="账号" min-width="180">
              <template #default="{ row }">
                <div class="table-stack">
                  <strong>{{ formatBusinessDisplayNameOrFallback(row.account_name || row.xhs_user_id || '', `账号 ${row.account_id}`) }}</strong>
                  <span>{{ row.xhs_user_id || row.phone || '--' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="当前步骤" min-width="140">
              <template #default="{ row }">{{ stepLabel(row.current_stage) || row.current_stage || '--' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="最近消息" min-width="240" show-overflow-tooltip>
              <template #default="{ row }">{{ row.message || row.error || '--' }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button text @click="openSteps(row)">看步骤</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </div>

      <aside class="launch-rail">
        <section class="launch-card launch-card--primary">
          <div class="launch-head">
            <span>启动检查</span>
            <strong>{{ launchReady ? '可以启动' : '待补齐' }}</strong>
          </div>
          <div class="launch-count">
            <strong>{{ selectedAccountIds.length }}</strong>
            <span>个账号将参与本批次</span>
          </div>
          <div class="launch-checks">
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
          <div class="rail-head">
            <strong>执行设置</strong>
            <span>{{ interactionSummary }}</span>
          </div>
          <el-collapse v-model="settingsPanels" class="settings-collapse">
            <el-collapse-item title="基础节奏" name="basic">
              <div class="settings-grid">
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
                  <span>排队并发</span>
                  <el-input-number v-model="form.concurrent" :min="1" :max="7" controls-position="right" />
                </label>
              </div>
            </el-collapse-item>
            <el-collapse-item title="互动与评论" name="interaction">
              <div class="switch-list">
                <label><span>默认随机互动</span><el-switch v-model="form.interaction_randomized" /></label>
                <label><span>只浏览</span><el-switch v-model="form.browse_only" /></label>
                <label><span>点赞</span><el-switch v-model="form.like" :disabled="form.browse_only" /></label>
                <label><span>收藏</span><el-switch v-model="form.collect" :disabled="form.browse_only" /></label>
                <label><span>关注作者</span><el-switch v-model="form.follow_author" :disabled="form.browse_only" /></label>
              </div>
              <div class="settings-grid settings-grid--full">
                <label>
                  <span>评论生成</span>
                  <el-select v-model="form.comment_generation_mode" :disabled="form.browse_only">
                    <el-option label="按笔记 AI 生成" value="ai_from_note" />
                    <el-option label="手动评论池" value="manual_pool" />
                    <el-option label="不评论" value="off" />
                  </el-select>
                </label>
                <label>
                  <span>评论风格</span>
                  <el-select v-model="form.comment_style" :disabled="form.browse_only || form.comment_generation_mode !== 'ai_from_note'">
                    <el-option label="自然" value="natural" />
                    <el-option label="真实路人" value="casual" />
                    <el-option label="种草口吻" value="positive" />
                  </el-select>
                </label>
                <label>
                  <span>点赞概率</span>
                  <el-input-number v-model="form.like_probability_percent" :min="0" :max="100" :step="5" controls-position="right" :disabled="!form.interaction_randomized || form.browse_only" placeholder="随机" />
                </label>
                <label>
                  <span>评论概率</span>
                  <el-input-number v-model="form.comment_probability_percent" :min="0" :max="100" :step="5" controls-position="right" :disabled="!form.interaction_randomized || form.browse_only || form.comment_generation_mode === 'off'" placeholder="随机" />
                </label>
              </div>
              <label class="field-stack">
                <span>手动评论池</span>
                <el-input
                  v-model="form.comment_pool_text"
                  type="textarea"
                  :rows="3"
                  :disabled="form.browse_only || form.comment_generation_mode !== 'manual_pool'"
                  placeholder="一行一条评论；默认建议使用 AI 根据笔记正文生成。"
                />
              </label>
            </el-collapse-item>
            <el-collapse-item title="随机浏览" name="random">
              <div class="settings-grid">
                <label>
                  <span>随机入口</span>
                  <el-select v-model="form.browse_entry_mode" :disabled="!form.browse_only">
                    <el-option label="搜索流" value="search" />
                    <el-option label="主页信息流" value="home_feed" />
                  </el-select>
                </label>
                <label>
                  <span>随机换词概率</span>
                  <el-input-number v-model="form.random_search_switch_probability_percent" :min="0" :max="100" :step="5" controls-position="right" />
                </label>
              </div>
              <label class="field-stack">
                <span>随机搜索词池</span>
                <el-input
                  v-model="form.random_search_keywords_text"
                  type="textarea"
                  :rows="3"
                  :disabled="isHomeFeedBrowseMode"
                  placeholder="一行一个随机搜索词；不会复用目标笔记链接。"
                />
              </label>
            </el-collapse-item>
          </el-collapse>
        </section>

        <section class="launch-card">
          <div class="rail-head">
            <strong>调度摘要</strong>
            <span>{{ restoreSlotModeSummary }}</span>
          </div>
          <div class="kv-list">
            <div><span>恢复坑位</span><strong>{{ selectedRestoreSlotSummary }}</strong></div>
            <div><span>账号席位</span><strong>{{ selectedSlotSummary }}</strong></div>
            <div><span>地区范围</span><strong>{{ selectedRegionSummary }}</strong></div>
            <div><span>完成后</span><strong>{{ form.stop_cloud_after_run ? '自动关机' : '保持运行' }}</strong></div>
          </div>
        </section>

        <section v-if="recentBatches.length" class="launch-card">
          <div class="rail-head">
            <strong>最近批次</strong>
            <span>快速回看状态</span>
          </div>
          <div class="recent-list">
            <article v-for="batch in visibleRecentBatches" :key="batch.batch_id" class="recent-row">
              <div>
                <strong>{{ shortBatchId(batch.batch_id) }}</strong>
                <span>{{ formatBatchTime(batch.updated_at || batch.created_at) }}</span>
              </div>
              <el-tag size="small" :type="statusTagType(batch.status)">{{ statusLabel(batch.status) }}</el-tag>
              <el-button text @click="loadBatch(batch.batch_id)">查看</el-button>
            </article>
          </div>
        </section>
      </aside>
    </section>

    <el-drawer v-model="stepsDrawerVisible" title="账号步骤详情" size="42%">
      <template v-if="stepsDrawer.account">
        <div class="drawer-account-head">
          <strong>{{ formatBusinessDisplayNameOrFallback(stepsDrawer.account.account_name || stepsDrawer.account.xhs_user_id || '', `账号 ${stepsDrawer.account.account_id}`) }}</strong>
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
              <span>{{ item.created_at || item.updated_at || '--' }}</span>
            </div>
            <p>{{ item.message || '--' }}</p>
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
  formatBusinessDisplayNameOrFallback,
  normalizeApiErrorMessage,
  normalizeBusinessDisplayName,
} from '../data/controlCenter'

const loadingBootstrap = ref(false)
const creatingBatch = ref(false)
const batchRefreshing = ref(false)
const loadErrorText = ref('')
const accounts = ref([])
const recentBatches = ref([])
const flowSteps = ref([])
const restoreSlotBindings = ref([])
const selectedRestoreSlotKeys = ref([])
const restoreSlotPickerExpanded = ref(false)
const selectedAccountIds = ref([])
const accountSearch = ref('')
const accountStatusFilter = ref('runnable')
const slotFilter = ref('')
const onlySelected = ref(false)
const onlyFreshAccounts = ref(true)
const accountGroupMode = ref('slot')
const activeAccountGroupKey = ref('all')
const accountPage = ref(1)
const accountPageSize = ref(50)
const customCategoryDraft = ref('')
const bulkAssignCategory = ref('')
const customCategories = ref(['重点养号', '新号冷启动', '稳定维护', '观察池'])
const accountCategoryMap = ref({})
const brokenAvatarKeys = ref(new Set())
const settingsPanels = ref(['basic'])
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
  target_note_urls_text: '',
  comment_generation_mode: 'ai_from_note',
  comment_style: 'natural',
  interaction_randomized: true,
  like_probability_percent: null,
  collect_probability_percent: null,
  comment_probability_percent: null,
  follow_probability_percent: null,
  concurrent: 1,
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
  follow_author: true,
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
  benfuip_live_exchange: true,
  benfuip_change_cityid: 0,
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

const accountStatusOptions = [
  { label: '全部账号', value: 'all' },
  { label: '可直接养号', value: 'runnable' },
  { label: '不可选', value: 'blocked' },
  { label: '运行中', value: 'running' },
  { label: '未运行', value: 'offline' }
]

const searchTaskDrafts = ref([])
const searchTaskBulkInput = ref('')
let searchTaskSeq = 0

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
  if (searchTaskDrafts.value.length <= 1) return
  searchTaskDrafts.value = searchTaskDrafts.value.filter((item) => item.id !== taskId)
  searchTaskDrafts.value.forEach((item, index) => {
    item.order = index + 1
  })
}

const normalizeListText = (value) => String(value || '')
  .split(/[,，\n]+/)
  .map((item) => item.trim())
  .filter(Boolean)

const normalizeTargetNoteUrls = (value) => {
  const result = []
  const urlPattern = /https?:\/\/(?:www\.)?(?:xiaohongshu\.com|rednote\.com|xhslink\.com|xiaohongshu\.cn|xhslink\.cn)\/[^\s,，。；;!?！？]+/ig
  const matches = String(value || '').match(urlPattern) || []
  matches.forEach((item) => {
    const url = String(item || '').trim().replace(/[。,.，；;!?！？]+$/, '')
    if (url && !result.includes(url)) result.push(url)
  })
  return result
}

const buildMergedTaskMap = (tasks = []) => {
  const taskMap = new Map()
  const ensureTask = (keyword) => {
    const normalizedKeyword = String(keyword || '').trim()
    if (!normalizedKeyword) return null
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
    if (!target) return
    normalizeListText(task.target_users || task.targetUsersText).forEach((user) => {
      if (!target.target_users.includes(user)) target.target_users.push(user)
    })
    normalizeListText(task.note_title_keywords || task.noteTitleKeywordsText).forEach((item) => {
      if (!target.note_title_keywords.includes(item)) target.note_title_keywords.push(item)
    })
  })
  return taskMap
}

const parseSearchTaskText = (rawText) => {
  const taskMap = new Map()
  const ensureTask = (keyword) => {
    const normalizedKeyword = String(keyword || '').trim()
    if (!normalizedKeyword) return null
    if (!taskMap.has(normalizedKeyword)) {
      taskMap.set(normalizedKeyword, {
        keyword: normalizedKeyword,
        target_users: [],
        note_title_keywords: []
      })
    }
    return taskMap.get(normalizedKeyword)
  }

  String(rawText || '').split(/[\r\n]+/).map((line) => line.trim()).filter(Boolean).forEach((line) => {
    const segments = line.split(/[|｜丨]+/).map((segment) => segment.trim()).filter(Boolean)
    const keyword = segments[0] || ''
    const task = ensureTask(keyword)
    if (!task) return
    normalizeListText(segments[1] || '').forEach((user) => {
      if (!task.target_users.includes(user)) task.target_users.push(user)
    })
    normalizeListText(segments.slice(2).join('，')).forEach((item) => {
      if (!task.note_title_keywords.includes(item)) task.note_title_keywords.push(item)
    })
  })
  return [...taskMap.values()].filter((task) => task.keyword)
}

const applyBulkSearchTasks = () => {
  const parsedTasks = parseSearchTaskText(searchTaskBulkInput.value)
  if (!parsedTasks.length) {
    ElMessage.warning('没有识别出有效搜索任务')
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
  ElMessage.success(`已合并 ${parsedTasks.length} 组搜索任务`)
}

const normalizedSearchTasks = computed(() => {
  const merged = buildMergedTaskMap(searchTaskDrafts.value.map((task) => ({
    keyword: String(task.keyword || '').trim(),
    target_users: normalizeListText(task.targetUsersText),
    note_title_keywords: normalizeListText(task.noteTitleKeywordsText)
  })))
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
      if (!existing.target_users.includes(user)) existing.target_users.push(user)
    })
    normalizeListText(task.note_title_keywords).forEach((item) => {
      if (!existing.note_title_keywords.includes(item)) existing.note_title_keywords.push(item)
    })
    mergedTaskMap.set(task.keyword, existing)
  })
  return [...mergedTaskMap.values()].filter((task) => task.keyword)
})

const isHomeFeedBrowseMode = computed(() => form.browse_only && form.browse_entry_mode === 'home_feed')
const targetNoteUrls = computed(() => normalizeTargetNoteUrls(form.target_note_urls_text))
const targetNoteUrlCount = computed(() => targetNoteUrls.value.length)
const randomSearchKeywordCount = computed(() => normalizeListText(form.random_search_keywords_text).length)
const hasLaunchTarget = computed(() => targetNoteUrlCount.value > 0 || isHomeFeedBrowseMode.value || effectiveSearchTasks.value.length > 0 || randomSearchKeywordCount.value > 0)

const accountDisplayName = (item = {}) => formatBusinessDisplayNameOrFallback(
  item.current_name || item.display_name || item.nickname || item.phone || item.xhs_user_id,
  '未命名账号'
)
const accountHandle = (item = {}) => normalizeBusinessDisplayName(item.xhs_user_id) || String(item.xhs_user_id || '').trim()
const accountInitial = (item = {}) => accountDisplayName(item).slice(0, 1).toUpperCase()
const postedNoteCount = (item = {}) => Number(item.notes_count ?? item.note_count ?? item.published_note_count ?? item.publish_count ?? 0)
const hasPublishedNotes = (item = {}) => postedNoteCount(item) > 0
const accountBlockedReason = (item = {}) => {
  if (hasPublishedNotes(item)) return `已发过 ${postedNoteCount(item)} 篇笔记，不用于养号`
  return item.nurture_blocked_reason || '缺少可执行环境'
}

const localAssetToPublicUrl = (value) => {
  const text = String(value || '').trim()
  if (!text) return ''
  if (/^https?:\/\//i.test(text) || text.startsWith('/message-assets/')) return text
  const marker = '/run-logs/'
  const index = text.indexOf(marker)
  if (index >= 0) return `/message-assets/${text.slice(index + marker.length)}`
  return ''
}

const accountAvatarKey = (item = {}) => String(item.id ?? item.xhs_user_id ?? item.phone ?? '')
const accountAvatarUrl = (item = {}) => {
  const key = accountAvatarKey(item)
  if (key && brokenAvatarKeys.value.has(key)) return ''
  const candidates = [
    item.avatar_url,
    item.profile_avatar_url,
    item.owner_avatar_url,
    item.peer_avatar_url,
    item.avatar_local_path,
    item.profile_avatar_local_path,
    item.owner_avatar_local_path
  ]
  for (const value of candidates) {
    const resolved = localAssetToPublicUrl(value)
    if (resolved) return resolved
  }
  return ''
}

const markAccountAvatarBroken = (item = {}) => {
  const key = accountAvatarKey(item)
  if (!key) return
  brokenAvatarKeys.value = new Set([...brokenAvatarKeys.value, key])
}

const registerDateValue = (item = {}) => item.register_date || item.registered_at || item.created_at || item.created_time || item.createdAt
const formatRegisterDate = (item = {}) => {
  const value = registerDateValue(item)
  if (!value) return '未记录'
  const parsed = dayjs(value)
  return parsed.isValid() ? parsed.format('YYYY-MM-DD HH:mm') : String(value)
}
const registerDateSource = (item = {}) => registerDateValue(item) ? '注册时间' : '暂无注册时间'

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
  const candidates = [item.current_cloud_name, item.current_device_name, item.local_device_name]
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

const normalizeRestoreSlotKey = (slot = {}) => {
  const explicitKey = String(slot.key || slot.slot_key || '').trim()
  if (explicitKey) return explicitKey
  const hostIp = String(slot.host_ip || '').trim()
  const slotIndex = normalizedSlotIndex(slot.slot || slot.slot_index || slot.target_index || slot.index_num || slot.local_index)
  const cloudName = String(slot.cloud_name || slot.device_name || '').trim()
  return hostIp && Number.isFinite(slotIndex) && slotIndex !== Number.POSITIVE_INFINITY
    ? `${hostIp}:${slotIndex}:${cloudName}`
    : ''
}

const restoreSlotOptions = computed(() => {
  const seen = new Set()
  return (restoreSlotBindings.value || [])
    .map((item) => {
      const key = normalizeRestoreSlotKey(item)
      return {
        ...item,
        key,
        slot: Number.isFinite(normalizedSlotIndex(item.slot || item.slot_index || item.target_index || item.index_num))
          ? normalizedSlotIndex(item.slot || item.slot_index || item.target_index || item.index_num)
          : null,
        local_index: Number.isFinite(normalizedSlotIndex(item.local_index))
          ? normalizedSlotIndex(item.local_index)
          : null
      }
    })
    .filter((item) => {
      if (!item.key || seen.has(item.key)) return false
      seen.add(item.key)
      return true
    })
    .sort((left, right) => {
      const leftSlot = normalizedSlotIndex(left.slot || left.slot_index || left.target_index || left.local_index)
      const rightSlot = normalizedSlotIndex(right.slot || right.slot_index || right.target_index || right.local_index)
      if (leftSlot !== rightSlot) return leftSlot - rightSlot
      return String(left.cloud_name || '').localeCompare(String(right.cloud_name || ''), 'zh-CN')
    })
})

const selectedRestoreSlotSet = computed(() => new Set(selectedRestoreSlotKeys.value))
const selectedRestoreSlots = computed(() => restoreSlotOptions.value.filter((slot) => selectedRestoreSlotSet.value.has(slot.key)))
const restoreSlotLabel = (slot = {}) => {
  const slotIndex = normalizedSlotIndex(slot.slot || slot.slot_index || slot.target_index || slot.index_num || slot.local_index)
  return Number.isFinite(slotIndex) && slotIndex !== Number.POSITIVE_INFINITY ? `坑位 ${slotIndex}` : '未识别坑位'
}
const restoreSlotMeta = (slot = {}) => {
  const parts = []
  if (slot.host_ip) parts.push(slot.host_ip)
  if (slot.order_id) parts.push(`order ${slot.order_id}`)
  if (slot.is_running || String(slot.status || '').toLowerCase() === 'running') parts.push('运行中')
  return parts.join(' · ') || '空闲可恢复'
}
const isRestoreSlotSelected = (slot = {}) => selectedRestoreSlotSet.value.has(slot.key)
const toggleRestoreSlotSelection = (slot = {}) => {
  if (!slot.key) return
  const next = new Set(selectedRestoreSlotKeys.value)
  if (next.has(slot.key)) next.delete(slot.key)
  else next.add(slot.key)
  selectedRestoreSlotKeys.value = [...next]
}
const clearRestoreSlotSelection = () => {
  selectedRestoreSlotKeys.value = []
}
const selectedRestoreSlotSummary = computed(() => {
  if (!selectedRestoreSlots.value.length) return restoreSlotOptions.value.length ? '自动分配空闲坑位' : '暂无空闲恢复坑位'
  return selectedRestoreSlots.value.map((slot) => restoreSlotLabel(slot)).join(' / ')
})
const restoreSlotModeSummary = computed(() => selectedRestoreSlots.value.length ? `手动指定 ${selectedRestoreSlots.value.length} 个坑位` : '自动分配空闲坑位')
const restoreSlotSelectionWarning = computed(() => {
  if (!selectedRestoreSlots.value.length) return ''
  if (selectedAccountIds.value.length > selectedRestoreSlots.value.length) {
    return `已选 ${selectedAccountIds.value.length} 个账号，但只指定了 ${selectedRestoreSlots.value.length} 个坑位；系统会按这些坑位排队恢复。`
  }
  return ''
})

const slotLabel = (item = {}) => {
  const normalized = normalizedSlotIndex(item.current_slot_index)
  return Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? `席位 ${normalized}` : '未分配席位'
}
const slotKey = (item = {}) => {
  const normalized = normalizedSlotIndex(item.current_slot_index)
  return Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? `slot:${normalized}` : 'slot:unassigned'
}

const normalizeCategoryName = (value) => String(value || '').trim().replace(/\s+/g, ' ')
const accountCategory = (item = {}) => {
  const mapped = normalizeCategoryName(accountCategoryMap.value[String(item.id)])
  if (mapped) return mapped
  const fromAccount = normalizeCategoryName(item.custom_category || item.category_name || item.category || item.group_name)
  return fromAccount || DEFAULT_ACCOUNT_CATEGORY
}
const accountCategoryOptions = computed(() => {
  const values = new Set([DEFAULT_ACCOUNT_CATEGORY, ...customCategories.value.map(normalizeCategoryName).filter(Boolean)])
  accounts.value.forEach((item) => {
    const category = accountCategory(item)
    if (category) values.add(category)
  })
  return [...values]
})
const persistCustomCategoryState = () => {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(STORAGE_KEYS.customCategories, JSON.stringify({
    categories: customCategories.value,
    assignments: accountCategoryMap.value
  }))
}
const loadCustomCategoryState = () => {
  if (typeof window === 'undefined') return
  try {
    const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEYS.customCategories) || '{}')
    const categories = Array.isArray(parsed.categories) ? parsed.categories.map(normalizeCategoryName).filter(Boolean) : []
    if (categories.length) customCategories.value = [...new Set([DEFAULT_ACCOUNT_CATEGORY, ...customCategories.value, ...categories])].filter((item) => item !== DEFAULT_ACCOUNT_CATEGORY)
    if (parsed.assignments && typeof parsed.assignments === 'object') {
      accountCategoryMap.value = Object.fromEntries(Object.entries(parsed.assignments)
        .map(([key, value]) => [String(key), normalizeCategoryName(value)])
        .filter(([, value]) => Boolean(value)))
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
  if (!account?.id) return
  if (nextCategory !== DEFAULT_ACCOUNT_CATEGORY && !customCategories.value.includes(nextCategory)) {
    customCategories.value = [...customCategories.value, nextCategory]
  }
  accountCategoryMap.value = { ...accountCategoryMap.value, [String(account.id)]: nextCategory }
  persistCustomCategoryState()
}
const assignCategoryToSelected = (category) => {
  const nextCategory = normalizeCategoryName(category)
  if (!nextCategory) return
  const selectedSet = selectedAccountIdSet.value
  accounts.value.forEach((account) => {
    if (selectedSet.has(account.id)) accountCategoryMap.value[String(account.id)] = nextCategory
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

const groupKeyForAccount = (item = {}, mode = accountGroupMode.value) => mode === 'custom' ? `category:${accountCategory(item)}` : slotKey(item)
const createAccountGroup = (key, firstAccount = {}) => {
  if (accountGroupMode.value === 'custom') {
    const category = key.replace(/^category:/, '') || DEFAULT_ACCOUNT_CATEGORY
    const categoryIndex = category === DEFAULT_ACCOUNT_CATEGORY ? 99999 : customCategories.value.indexOf(category)
    return {
      key,
      title: category,
      sortIndex: categoryIndex >= 0 ? categoryIndex : 90000,
      accounts: []
    }
  }
  const normalized = normalizedSlotIndex(firstAccount.current_slot_index)
  const hasSlot = Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY
  return {
    key,
    title: hasSlot ? `席位 ${normalized}` : '未分配席位',
    sortIndex: hasSlot ? normalized : 99999,
    accounts: []
  }
}
const canSelectAccount = (account = {}) => Boolean(account?.nurture_runnable) && !hasPublishedNotes(account)
const selectedAccountIdSet = computed(() => new Set(selectedAccountIds.value))
const decorateAccountGroup = (group) => {
  const selectedSet = selectedAccountIdSet.value
  const regions = [...new Set(group.accounts.map((item) => compactRegion(item.proxy_region)).filter(Boolean))]
  const selectedCount = group.accounts.filter((item) => selectedSet.has(item.id)).length
  const runnableCount = group.accounts.filter((item) => canSelectAccount(item)).length
  const blockedCount = group.accounts.length - runnableCount
  const regionText = regions.length ? regions.slice(0, 3).join(' / ') : '未同步地区'
  return {
    ...group,
    selectedCount,
    runnableCount,
    blockedCount,
    description: `${group.accounts.length} 个账号 · ${regionText}`
  }
}
const buildAccountGroups = (source = []) => {
  const map = new Map()
  if (accountGroupMode.value === 'custom') {
    accountCategoryOptions.value.forEach((category) => {
      const key = `category:${category}`
      if (!map.has(key)) map.set(key, createAccountGroup(key, {}))
    })
  }
  source.forEach((account) => {
    const key = groupKeyForAccount(account)
    if (!map.has(key)) map.set(key, createAccountGroup(key, account))
    map.get(key).accounts.push(account)
  })
  return [...map.values()].map(decorateAccountGroup).sort((left, right) => {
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
  return [...map.values()].sort((left, right) => {
    if (left.sortIndex === right.sortIndex) return left.label.localeCompare(right.label, 'zh-CN')
    return left.sortIndex - right.sortIndex
  }).map((item) => ({ value: item.value, label: `${item.label}（${item.count}）` }))
})

const filteredAccounts = computed(() => {
  const keyword = accountSearch.value.trim().toLowerCase()
  const selectedSet = selectedAccountIdSet.value
  return accounts.value.filter((item) => {
    if (onlySelected.value && !selectedSet.has(item.id)) return false
    if (onlyFreshAccounts.value && hasPublishedNotes(item)) return false
    if (slotFilter.value) {
      const normalized = normalizedSlotIndex(item.current_slot_index)
      const key = Number.isFinite(normalized) && normalized !== Number.POSITIVE_INFINITY ? String(normalized) : 'unassigned'
      if (key !== slotFilter.value) return false
    }
    if (accountStatusFilter.value === 'running' && !item.is_running) return false
    if (accountStatusFilter.value === 'offline' && item.is_running) return false
    if (accountStatusFilter.value === 'runnable' && !canSelectAccount(item)) return false
    if (accountStatusFilter.value === 'blocked' && canSelectAccount(item)) return false
    if (!keyword) return true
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
      accountBlockedReason(item),
      ...(item.nurture_warning_reasons || [])
    ].join(' ').toLowerCase()
    return haystack.includes(keyword)
  }).slice().sort(compareAccountsBySlot)
})
const accountGroups = computed(() => buildAccountGroups(filteredAccounts.value))
const filteredSelectedCount = computed(() => filteredAccounts.value.filter((item) => selectedAccountIdSet.value.has(item.id)).length)
const accountGroupFilteredAccounts = computed(() => {
  if (activeAccountGroupKey.value === 'all') return filteredAccounts.value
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
  return accountGroups.value.find((item) => item.key === activeAccountGroupKey.value) || { title: '当前分组', description: '这个分组下暂时没有匹配账号' }
})
const selectedAccounts = computed(() => accounts.value.filter((item) => selectedAccountIdSet.value.has(item.id)))
const totalAccountCount = computed(() => accounts.value.length)
const totalRunnableAccountCount = computed(() => accounts.value.filter((item) => canSelectAccount(item)).length)
const totalBlockedAccountCount = computed(() => Math.max(0, totalAccountCount.value - totalRunnableAccountCount.value))
const selectedSlotSummary = computed(() => {
  const values = [...new Set(selectedAccounts.value.map((item) => normalizedSlotIndex(item.current_slot_index)).filter((item) => Number.isFinite(item) && item !== Number.POSITIVE_INFINITY))].sort((a, b) => a - b)
  return values.length ? values.map((item) => `席位${item}`).join(' / ') : '未选择'
})
const selectedRegionSummary = computed(() => {
  const values = [...new Set(selectedAccounts.value.map((item) => item.proxy_region).filter(Boolean))]
  return values.length ? values.slice(0, 3).join(' / ') : '按账号历史省份'
})
const interactionSummary = computed(() => {
  if (form.browse_only) return form.browse_entry_mode === 'home_feed' ? '随机养号 · 主页信息流' : '随机养号 · 搜索流'
  const actions = []
  if (form.like) actions.push('点赞')
  if (form.collect) actions.push('收藏')
  if (form.follow_author) actions.push('关注')
  if (form.comment_generation_mode === 'ai_from_note' && targetNoteUrlCount.value) actions.push('AI评论')
  else if (normalizeListText(form.comment_pool_text).length) actions.push('评论')
  return actions.length ? actions.join(' + ') : '只浏览不互动'
})

const launchReady = computed(() => selectedAccountIds.value.length > 0 && hasLaunchTarget.value)
const launchButtonText = computed(() => {
  if (!targetNoteUrlCount.value && !hasLaunchTarget.value) return '先填写目标笔记'
  if (!selectedAccountIds.value.length) return '先选择账号'
  return '开始养号'
})
const launchChecklist = computed(() => [
  {
    key: 'target',
    index: '1',
    title: '目标笔记',
    detail: targetNoteUrlCount.value
      ? `${targetNoteUrlCount.value} 条目标链接，评论按正文生成`
      : (isHomeFeedBrowseMode.value ? '主页随机浏览，无需目标链接' : '粘贴至少 1 条目标笔记链接'),
    ready: hasLaunchTarget.value
  },
  {
    key: 'slots',
    index: '2',
    title: '恢复坑位',
    detail: selectedRestoreSlotSummary.value,
    ready: true
  },
  {
    key: 'accounts',
    index: '3',
    title: '选择账号',
    detail: selectedAccountIds.value.length ? `已选 ${selectedAccountIds.value.length} 个账号，覆盖 ${selectedSlotSummary.value}` : '从账号池勾选至少 1 个可养账号',
    ready: selectedAccountIds.value.length > 0
  },
  {
    key: 'run',
    index: '4',
    title: '恢复后执行',
    detail: `${form.duration_minutes} 分钟 · ${interactionSummary.value}`,
    ready: true
  }
])

const visibleRecentBatches = computed(() => recentBatches.value.slice(0, 6))
const activeFlowSteps = computed(() => (activeBatchStatus.value?.flow_steps || flowSteps.value || []).map((item) => ({ ...item })))
const canCancelActiveBatch = computed(() => ['pending', 'running'].includes(String(activeBatchStatus.value?.status || '').toLowerCase()))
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
  return `批次 ${text.replace(/^nurture_/i, '').slice(0, 8)}`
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
const stringifyPayload = (payload) => {
  try {
    return JSON.stringify(payload, null, 2)
  } catch {
    return String(payload)
  }
}

const hydrateDefaults = (defaults = {}) => {
  Object.assign(form, {
    target_note_urls_text: Array.isArray(defaults.target_note_urls) ? defaults.target_note_urls.join('\n') : (defaults.target_note_urls_text || ''),
    comment_generation_mode: defaults.comment_generation_mode ?? 'ai_from_note',
    comment_style: defaults.comment_style ?? 'natural',
    interaction_randomized: defaults.interaction_randomized ?? true,
    like_probability_percent: typeof defaults.like_probability_percent === 'number' ? defaults.like_probability_percent : null,
    collect_probability_percent: typeof defaults.collect_probability_percent === 'number' ? defaults.collect_probability_percent : null,
    comment_probability_percent: typeof defaults.comment_probability_percent === 'number' ? defaults.comment_probability_percent : null,
    follow_probability_percent: typeof defaults.follow_probability_percent === 'number' ? defaults.follow_probability_percent : null,
    concurrent: defaults.concurrent ?? 1,
    duration_minutes: defaults.duration_minutes ?? 18,
    target_notes_per_user: defaults.target_notes_per_user ?? 1,
    search_max_scrolls: defaults.search_max_scrolls ?? 18,
    min_dwell_seconds: defaults.min_dwell_seconds ?? 5,
    max_dwell_seconds: defaults.max_dwell_seconds ?? 12,
    like: defaults.like ?? true,
    collect: defaults.collect ?? true,
    follow_author: defaults.follow_author ?? true,
    browse_only: defaults.browse_only ?? false,
    browse_entry_mode: defaults.browse_entry_mode ?? 'search',
    random_search_keywords_text: Array.isArray(defaults.random_search_keywords) ? defaults.random_search_keywords.join('\n') : (defaults.random_search_keywords_text || ''),
    comment_pool_text: Array.isArray(defaults.comment_pool) ? defaults.comment_pool.join('\n') : (defaults.comment_pool_text || ''),
    max_comments: typeof defaults.max_comments === 'number' ? defaults.max_comments : null,
    stop_cloud_after_run: defaults.stop_cloud_after_run ?? true,
    require_location_sync: defaults.require_location_sync ?? true,
    fallback_target_region: defaults.fallback_target_region ?? []
  })
  searchTaskBulkInput.value = defaults.search_task_text || ''
  resetSearchTasks(defaults.search_tasks || [])
}

const applyWorkbenchPreselection = async () => {
  if (hasAppliedWorkbenchSelection.value || typeof window === 'undefined') return
  let parsed = []
  try {
    parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEYS.preselectedAccounts) || '[]')
  } catch {
    parsed = []
  }
  const normalizedIds = Array.isArray(parsed) ? parsed.map((item) => Number(item)).filter((item) => Number.isFinite(item)) : []
  hasAppliedWorkbenchSelection.value = true
  window.localStorage.removeItem(STORAGE_KEYS.preselectedAccounts)
  if (!normalizedIds.length) return
  const availableIds = new Set(accounts.value.filter(canSelectAccount).map((item) => Number(item.id)).filter((item) => Number.isFinite(item)))
  selectedAccountIds.value = normalizedIds.filter((item) => availableIds.has(item))
  if (selectedAccountIds.value.length) ElMessage.success(`已带入 ${selectedAccountIds.value.length} 个可养账号`)
}

const refreshWorkbench = async () => {
  loadingBootstrap.value = true
  try {
    const result = await fetchNurturingBootstrap()
    accounts.value = result.data.accounts || []
    restoreSlotBindings.value = result.data.slot_bindings || []
    const availableRestoreSlotKeys = new Set(restoreSlotBindings.value.map((item) => normalizeRestoreSlotKey(item)).filter(Boolean))
    selectedRestoreSlotKeys.value = selectedRestoreSlotKeys.value.filter((key) => availableRestoreSlotKeys.has(key))
    const selectableIds = new Set(accounts.value.filter(canSelectAccount).map((item) => item.id))
    selectedAccountIds.value = selectedAccountIds.value.filter((item) => selectableIds.has(item))
    recentBatches.value = result.data.recent_batches || []
    flowSteps.value = result.data.flow_steps || []
    hydrateDefaults(result.data.defaults || {})
    loadErrorText.value = result.message || ''
    const runningBatch = recentBatches.value.find((item) => ['pending', 'running'].includes(String(item.status || '').toLowerCase()))
    if (runningBatch?.batch_id) await loadBatch(runningBatch.batch_id, { silent: true })
    await applyWorkbenchPreselection()
  } catch (error) {
    loadErrorText.value = normalizeApiErrorMessage(error, '养号工作台初始化失败')
  } finally {
    loadingBootstrap.value = false
  }
}

const isAccountSelected = (account) => selectedAccountIdSet.value.has(account?.id)
const toggleAccountSelection = (account, checked) => {
  if (!canSelectAccount(account)) return
  const next = new Set(selectedAccountIds.value)
  if (checked) next.add(account.id)
  else next.delete(account.id)
  selectedAccountIds.value = [...next]
}
const selectCurrentPage = () => {
  const next = new Set(selectedAccountIds.value)
  pagedAccounts.value.forEach((account) => {
    if (canSelectAccount(account)) next.add(account.id)
  })
  selectedAccountIds.value = [...next]
}
const selectAllVisible = () => {
  const next = new Set(selectedAccountIds.value)
  accountGroupFilteredAccounts.value.forEach((item) => {
    if (canSelectAccount(item)) next.add(item.id)
  })
  selectedAccountIds.value = [...next]
}
const clearSelection = () => {
  selectedAccountIds.value = []
}

const buildPayload = () => {
  const urls = targetNoteUrls.value
  return {
    account_ids: selectedAccountIds.value,
    concurrent: form.concurrent,
    search_tasks: isHomeFeedBrowseMode.value ? [] : effectiveSearchTasks.value,
    search_task_text: isHomeFeedBrowseMode.value ? '' : searchTaskBulkInput.value,
    random_search_keywords: isHomeFeedBrowseMode.value ? [] : normalizeListText(form.random_search_keywords_text),
    target_note_urls: urls,
    target_notes_text: String(form.target_note_urls_text || '').trim(),
    target_note_source: urls.length ? 'note_link' : 'search_task',
    restore_slot_keys: selectedRestoreSlotKeys.value,
    restore_slot_indexes: selectedRestoreSlots.value
      .map((slot) => normalizedSlotIndex(slot.slot || slot.slot_index || slot.target_index || slot.index_num || slot.local_index))
      .filter((slotIndex) => Number.isFinite(slotIndex) && slotIndex !== Number.POSITIVE_INFINITY),
    comment_generation_mode: form.comment_generation_mode,
    comment_style: form.comment_style,
    interaction_randomized: !!form.interaction_randomized,
    like_probability_percent: typeof form.like_probability_percent === 'number' ? form.like_probability_percent : null,
    collect_probability_percent: typeof form.collect_probability_percent === 'number' ? form.collect_probability_percent : null,
    comment_probability_percent: typeof form.comment_probability_percent === 'number' ? form.comment_probability_percent : null,
    follow_probability_percent: typeof form.follow_probability_percent === 'number' ? form.follow_probability_percent : null,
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
    follow_author: form.browse_only ? false : form.follow_author,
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
  if (!hasLaunchTarget.value) {
    ElMessage.warning('请先粘贴目标笔记链接')
    return
  }
  creatingBatch.value = true
  try {
    const response = await createNurturingBatch(buildPayload())
    ElMessage.success(response.message || '批量养号任务已创建并开始排队')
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
  if (!activeBatchId.value) return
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
  if (!batchId) return
  activeBatchId.value = batchId
  try {
    await Promise.all([loadBatchStatus(batchId), loadBatchDetails(batchId)])
    startPolling()
    if (!silent) ElMessage.success(`已切换到批次 ${batchId}`)
  } catch (error) {
    if (!silent) ElMessage.error(normalizeApiErrorMessage(error, '加载养号批次失败'))
  }
}
const loadRecentBatches = async () => {
  try {
    const response = await fetchNurturingBatches({ limit: 12, offset: 0 })
    recentBatches.value = response.data || []
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '获取养号历史失败'))
  }
}
const cancelActiveBatchAction = async () => {
  if (!activeBatchId.value) return
  try {
    await ElMessageBox.confirm('暂停后当前账号会尽快终止，未执行账号不会继续开始。确认暂停？', '暂停批次', { type: 'warning' })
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
  if (!activeBatchId.value) return
  pollTimer.value = setInterval(async () => {
    if (!activeBatchId.value) return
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

watch([accountSearch, accountStatusFilter, slotFilter, onlySelected, onlyFreshAccounts], () => {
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
  if (accountPage.value > value) accountPage.value = value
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
  --ink: #16211a;
  --muted: rgba(22, 33, 26, 0.62);
  --line: rgba(22, 33, 26, 0.1);
  --paper: rgba(255, 255, 255, 0.96);
  --soft: #f7f6ef;
  --green: #245c4d;
  --lime: #c8f169;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-bottom: 92px;
  color: var(--ink);
}

.page-alert {
  margin: 0;
}

.nurture-hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 20px;
  align-items: end;
  padding: 28px;
  border: 1px solid rgba(255, 255, 255, 0.42);
  border-radius: 28px;
  background: linear-gradient(135deg, #fbfaf4 0%, #edf5ed 52%, #dceee0 100%);
  box-shadow: 0 18px 52px rgba(36, 92, 77, 0.1);
}

.hero-kicker {
  width: fit-content;
  min-height: 28px;
  display: inline-flex;
  align-items: center;
  padding: 0 12px;
  border-radius: 999px;
  background: rgba(36, 92, 77, 0.1);
  color: var(--green);
  font-size: 12px;
  font-weight: 900;
}

.nurture-hero h2 {
  margin: 12px 0 8px;
  color: #0f1b16;
  font-size: clamp(32px, 4vw, 54px);
  line-height: 1;
  letter-spacing: 0;
}

.nurture-hero p {
  margin: 0;
  color: var(--muted);
  font-size: 14px;
  line-height: 1.75;
}

.hero-actions,
.card-actions,
.bulk-actions,
.category-actions,
.tag-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.nurture-metrics,
.flow-strip {
  display: grid;
  gap: 12px;
}

.nurture-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.metric-card,
.flow-item,
.work-card,
.launch-card,
.restore-mode,
.restore-slot,
.bulk-task,
.task-preview,
.task-chip,
.search-task-row,
.batch-summary > div {
  border: 1px solid var(--line);
  background: var(--paper);
  box-shadow: 0 14px 36px rgba(22, 33, 26, 0.05);
}

.metric-card {
  min-height: 120px;
  display: grid;
  gap: 8px;
  align-content: space-between;
  padding: 18px;
  border-radius: 22px;
}

.metric-card--dark {
  background: linear-gradient(145deg, #14231c, #21382f);
  color: #fff;
}

.metric-card span,
.metric-card small,
.flow-item span,
.card-subtitle,
.target-meta,
.inline-head span,
.bulk-task span,
.task-chip span,
.task-chip small,
.account-copy span,
.account-copy small,
.account-register small,
.account-state small,
.account-group-cell small,
.rail-head span,
.kv-list span,
.recent-row span,
.table-stack span {
  color: var(--muted);
  font-size: 12px;
  line-height: 1.55;
}

.metric-card--dark span,
.metric-card--dark small {
  color: rgba(255, 255, 255, 0.68);
}

.metric-card strong {
  color: var(--ink);
  font-size: 34px;
  line-height: 1;
}

.metric-card--dark strong {
  color: #fff;
}

.flow-strip {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.flow-item {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 76px;
  padding: 14px 16px;
  border-radius: 20px;
}

.flow-item i,
.section-index {
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  border-radius: 999px;
  background: rgba(22, 33, 26, 0.08);
  color: rgba(22, 33, 26, 0.62);
  font-style: normal;
  font-size: 12px;
  font-weight: 900;
}

.flow-item.complete i,
.section-index {
  background: var(--green);
  color: #fff;
}

.flow-item div {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.flow-item strong,
.card-title,
.inline-head strong,
.bulk-task strong,
.task-chip strong,
.account-copy strong,
.account-register strong,
.rail-head strong,
.kv-list strong,
.recent-row strong,
.table-stack strong {
  color: var(--ink);
}

.nurture-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 370px;
  gap: 16px;
  align-items: start;
}

.main-stack,
.launch-rail {
  display: grid;
  gap: 16px;
  min-width: 0;
}

.launch-rail {
  position: sticky;
  top: 18px;
}

.work-card {
  overflow: hidden;
  border-radius: 24px;
}

.work-card :deep(.el-card__header) {
  padding: 20px 22px 16px;
  border-bottom: 1px solid var(--line);
}

.work-card :deep(.el-card__body) {
  padding: 18px;
}

.card-head,
.card-title-block,
.inline-head,
.search-task-head,
.rail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.card-title-block {
  justify-content: flex-start;
}

.card-title {
  font-size: 20px;
  font-weight: 900;
}

.target-composer,
.restore-slot-picker,
.bulk-task,
.task-preview,
.search-task-row,
.table-stack,
.drawer-account-head,
.step-timeline {
  display: grid;
  gap: 12px;
}

.target-meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
}

.restore-mode-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.restore-mode {
  min-height: 106px;
  display: grid;
  gap: 6px;
  align-content: center;
  padding: 16px;
  border-radius: 18px;
  text-align: left;
  cursor: pointer;
}

.restore-mode.active {
  border-color: rgba(36, 92, 77, 0.4);
  background: #f4fbef;
}

.restore-mode span {
  color: var(--green);
  font-size: 12px;
  font-weight: 900;
}

.restore-mode strong {
  color: var(--ink);
  font-size: 18px;
}

.restore-mode small {
  color: var(--muted);
  line-height: 1.5;
}

.restore-slot-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 10px;
}

.restore-slot {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 12px;
  border-radius: 16px;
  text-align: left;
  cursor: pointer;
}

.restore-slot.selected {
  border-color: rgba(36, 92, 77, 0.45);
  background: #f4fbef;
}

.restore-slot span {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.restore-slot em {
  color: var(--muted);
  font-size: 12px;
  font-style: normal;
}

.group-switch {
  display: inline-flex;
  gap: 4px;
  padding: 5px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--soft);
}

.group-switch button {
  min-width: 78px;
  height: 34px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  font-weight: 900;
  cursor: pointer;
}

.group-switch button.active {
  background: var(--ink);
  color: #fff;
}

.account-toolbar {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) 150px 150px auto auto;
  gap: 10px;
  align-items: center;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}

.bulk-row,
.category-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 14px;
  align-items: center;
  padding: 14px 0;
}

.bulk-row > div:first-child,
.category-bar > div:first-child {
  display: grid;
  gap: 4px;
}

.bulk-row span,
.category-bar span,
.account-list-head span {
  color: var(--muted);
  font-size: 12px;
}

.category-bar {
  padding: 14px;
  border-radius: 18px;
  background: rgba(215, 244, 223, 0.38);
}

.category-actions .el-input,
.category-actions .el-select {
  width: 210px;
}

.account-layout {
  display: grid;
  grid-template-columns: 230px minmax(0, 1fr);
  min-height: 520px;
  border: 1px solid var(--line);
  border-radius: 20px;
  overflow: hidden;
}

.group-sidebar {
  max-height: 760px;
  overflow: auto;
  padding: 10px;
  border-right: 1px solid var(--line);
  background: var(--soft);
}

.group-item {
  width: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 10px;
  border: 1px solid transparent;
  border-radius: 14px;
  background: transparent;
  color: var(--ink);
  text-align: left;
  cursor: pointer;
}

.group-item + .group-item {
  margin-top: 6px;
}

.group-item.active {
  border-color: rgba(36, 92, 77, 0.16);
  background: #fff;
}

.group-item span {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.group-item strong,
.group-item small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.group-item small {
  color: var(--muted);
  font-size: 11px;
}

.group-item b {
  min-width: 26px;
  height: 22px;
  display: grid;
  place-items: center;
  border-radius: 999px;
  background: var(--green);
  color: #fff;
  font-size: 11px;
}

.account-list {
  min-width: 0;
  padding: 14px;
  background: #fff;
}

.account-list-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.account-list-head span {
  min-height: 28px;
  display: inline-flex;
  align-items: center;
  padding: 0 10px;
  border-radius: 999px;
  background: var(--soft);
  font-weight: 800;
}

.account-table {
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 18px;
}

.account-row {
  min-width: 930px;
  display: grid;
  grid-template-columns: 44px minmax(280px, 1.7fr) minmax(150px, 0.9fr) minmax(150px, 0.9fr) minmax(210px, 1.05fr);
  gap: 14px;
  align-items: center;
  padding: 13px 16px;
  border-bottom: 1px solid rgba(22, 33, 26, 0.07);
  background: #fff;
}

.account-row:last-child {
  border-bottom: 0;
}

.account-row--head {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--soft);
  color: rgba(22, 33, 26, 0.56);
  font-size: 12px;
  font-weight: 900;
}

.account-row.selected {
  background: rgba(215, 244, 223, 0.58);
}

.account-row.blocked {
  background: #fbfaf5;
  opacity: 0.72;
}

.check-cell {
  display: flex;
  justify-content: center;
}

.account-identity {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.account-avatar {
  width: 46px;
  height: 46px;
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 16px;
  background: linear-gradient(135deg, #d7f4df, #c8f169);
  color: var(--ink);
  font-size: 18px;
  font-weight: 900;
}

.account-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.account-copy,
.account-register,
.account-group-cell,
.account-state {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.account-copy span,
.account-copy small,
.account-state small,
.account-group-cell small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.soft-pill {
  width: fit-content;
  min-height: 28px;
  display: inline-flex;
  align-items: center;
  padding: 0 10px;
  border-radius: 999px;
  background: var(--soft);
  color: rgba(22, 33, 26, 0.72);
  font-size: 12px;
  font-weight: 900;
}

.pagination-row {
  display: flex;
  justify-content: flex-end;
  padding-top: 14px;
}

.search-task-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(320px, 0.95fr);
  gap: 14px;
}

.bulk-task,
.task-preview {
  padding: 16px;
  border-radius: 18px;
  background: #fbfaf4;
}

.task-chip-list,
.search-task-list {
  display: grid;
  gap: 10px;
}

.task-chip,
.search-task-row {
  padding: 13px 14px;
  border-radius: 16px;
  background: #fff;
}

.search-task-list {
  margin-top: 14px;
}

.search-task-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.batch-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.batch-summary > div {
  display: grid;
  gap: 6px;
  padding: 14px;
  border-radius: 16px;
}

.batch-table {
  width: 100%;
}

.launch-card {
  display: grid;
  gap: 16px;
  padding: 18px;
  border-radius: 24px;
}

.launch-card--primary {
  overflow: hidden;
  background: linear-gradient(145deg, #112019, #1f392f);
  color: #fff;
}

.launch-head,
.launch-count {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
}

.launch-head span,
.launch-count span,
.launch-check small {
  color: rgba(255, 255, 255, 0.66);
  font-size: 12px;
}

.launch-head strong,
.launch-count strong,
.launch-check strong {
  color: #fff;
}

.launch-count strong {
  font-size: 58px;
  line-height: 0.9;
}

.launch-checks {
  display: grid;
  gap: 10px;
}

.launch-check {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr);
  gap: 10px;
  align-items: flex-start;
  padding: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.055);
}

.launch-check i {
  width: 18px;
  height: 18px;
  margin-top: 2px;
  border-radius: 50%;
  border: 2px solid rgba(255, 255, 255, 0.28);
}

.launch-check.complete i {
  border-color: var(--lime);
  background: var(--lime);
  box-shadow: inset 0 0 0 4px #1f392f;
}

.launch-button {
  width: 100%;
  min-height: 46px;
}

.settings-collapse {
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.settings-collapse :deep(.el-collapse-item__header) {
  background: transparent;
}

.settings-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.settings-grid--full {
  margin-top: 12px;
}

.settings-grid label,
.field-stack {
  display: grid;
  gap: 8px;
  min-width: 0;
}

.settings-grid label > span,
.field-stack > span {
  color: var(--muted);
  font-size: 12px;
  font-weight: 800;
}

.settings-grid :deep(.el-input-number) {
  width: 100%;
}

.switch-list {
  display: grid;
  gap: 10px;
}

.switch-list label {
  min-height: 40px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: #fbfaf4;
}

.kv-list {
  display: grid;
  gap: 10px;
}

.kv-list div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
}

.kv-list div:last-child {
  border-bottom: 0;
}

.kv-list strong {
  text-align: right;
}

.recent-list {
  display: grid;
  gap: 8px;
}

.recent-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: #fbfaf4;
}

.recent-row > div:first-child {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.drawer-account-head {
  margin-bottom: 14px;
}

.step-row {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: #fbfaf4;
}

.step-row.success {
  background: rgba(31, 179, 120, 0.08);
}

.step-row.failed {
  background: rgba(244, 92, 92, 0.08);
}

.step-row.running,
.step-row.warning {
  background: rgba(245, 166, 35, 0.1);
}

.step-meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.step-row p {
  margin: 8px 0 0;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.7;
}

.step-row code {
  display: block;
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(22, 33, 26, 0.06);
  color: #1d3147;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  line-height: 1.7;
}

@media (max-width: 1380px) {
  .nurture-workspace {
    grid-template-columns: 1fr;
  }

  .launch-rail {
    position: static;
  }
}

@media (max-width: 1180px) {
  .nurture-hero,
  .card-head,
  .bulk-row,
  .category-bar,
  .account-layout,
  .search-task-layout {
    grid-template-columns: 1fr;
  }

  .nurture-metrics,
  .flow-strip,
  .restore-mode-grid,
  .batch-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .account-toolbar {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .group-sidebar {
    max-height: none;
    border-right: 0;
    border-bottom: 1px solid var(--line);
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 6px;
  }

  .group-item + .group-item {
    margin-top: 0;
  }
}

@media (max-width: 720px) {
  .nurture-hero {
    padding: 22px;
  }

  .nurture-hero h2 {
    font-size: 34px;
  }

  .nurture-metrics,
  .flow-strip,
  .restore-mode-grid,
  .batch-summary,
  .settings-grid,
  .account-toolbar,
  .search-task-grid,
  .recent-row {
    grid-template-columns: 1fr;
  }

  .hero-actions,
  .card-actions,
  .bulk-actions,
  .category-actions,
  .group-switch {
    width: 100%;
    flex-direction: column;
    align-items: stretch;
  }

  .group-switch button,
  .category-actions .el-input,
  .category-actions .el-select {
    width: 100%;
  }
}
</style>
