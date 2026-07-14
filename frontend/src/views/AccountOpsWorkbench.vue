<template>
  <div class="ops-shell account-ops-page">
    <section class="ops-topbar">
      <div>
        <div class="ops-kicker">批量发布</div>
        <h2>面向已注册账号批量发布、养号和追踪。</h2>
        <p>先筛账号，再套模板；异常到任务里追踪。</p>
      </div>
      <div class="ops-topbar__actions">
        <el-button plain @click="goBackToAccounts">返回账号</el-button>
        <el-button @click="refreshWorkbench" :loading="loadingBootstrap">刷新资产</el-button>
        <el-button @click="settingsDrawerVisible = true">批量发布设置</el-button>
      </div>
    </section>

    <section class="ops-summary-row">
      <article class="summary-pill summary-pill--ink">
        <span>账号</span>
        <strong>{{ metrics.totalAccounts }}</strong>
        <small>可发文 {{ metrics.publishable }} · 可养号 {{ metrics.nurturable }}</small>
      </article>
      <article class="summary-pill summary-pill--blue">
        <span>当前选择</span>
        <strong>{{ selectedAccountIds.length }}</strong>
        <small>{{ selectedReadyLabel }}</small>
      </article>
      <article class="summary-pill summary-pill--violet">
        <span>默认发文</span>
        <strong>{{ publishTemplateSummary }}</strong>
        <small>模板优先，少量账号再覆盖</small>
      </article>
      <article class="summary-pill summary-pill--amber">
        <span>最近任务</span>
        <strong>{{ recentBatches.length }}</strong>
        <small>发文 / 养号统一进入任务</small>
      </article>
    </section>

    <el-alert
      v-if="loadErrorText"
      :title="loadErrorText"
      type="warning"
      :closable="false"
      show-icon
      class="ops-alert"
    />

    <div class="ops-mode-switcher">
      <button type="button" :class="['mode-chip', { active: viewMode === 'workbench' }]" @click="viewMode = 'workbench'">批量发布</button>
      <button type="button" :class="['mode-chip', { active: viewMode === 'tasks' }]" @click="viewMode = 'tasks'">任务</button>
    </div>

    <section v-if="viewMode === 'workbench'" class="ops-workbench-grid">
      <aside class="ops-panel ops-panel--accounts">
        <div class="panel-head">
          <div>
            <div class="panel-title">账号</div>
            <div class="panel-subtitle">按昵称、小红书号、席位、风险和当前状态筛选，支持多选。</div>
          </div>
          <div class="panel-head__actions">
            <el-button link @click="selectAllFiltered">全选筛选结果</el-button>
            <el-button link @click="clearSelection">清空</el-button>
          </div>
        </div>

        <div class="filter-stack">
          <el-input v-model="filters.search" clearable placeholder="搜索昵称 / 小红书号 / 手机 / 备注 / 标签" />
          <div class="filter-row">
            <el-select v-model="filters.readiness" clearable placeholder="可用状态">
              <el-option label="可发文" value="can_publish" />
              <el-option label="可养号" value="can_nurture" />
              <el-option label="离线" value="offline" />
              <el-option label="需关注" value="needs_attention" />
            </el-select>
            <el-select v-model="filters.risk" clearable placeholder="风险等级">
              <el-option label="低风险" value="low" />
              <el-option label="中风险" value="medium" />
              <el-option label="高风险" value="high" />
            </el-select>
          </div>
          <div class="filter-row">
            <el-select v-model="filters.status" clearable placeholder="账号状态">
              <el-option label="正常" value="active" />
              <el-option label="待完善" value="pending" />
              <el-option label="异常" value="banned" />
            </el-select>
            <el-select v-model="filters.slot" clearable filterable placeholder="席位">
              <el-option v-for="slot in slotOptions" :key="slot" :label="`席位 ${slot}`" :value="slot" />
            </el-select>
          </div>
          <div class="filter-preset-row">
            <el-button size="small" plain @click="saveCurrentFilterPreset">保存常用筛选</el-button>
            <el-button size="small" plain @click="resetFilters">重置</el-button>
          </div>
          <div class="preset-chip-row preset-chip-row--system">
            <button type="button" class="preset-chip" :class="{ 'preset-chip--active': filters.readiness === 'can_publish' }" @click="applyQuickFilter('can_publish')">
              只看可发文
            </button>
            <button type="button" class="preset-chip" :class="{ 'preset-chip--active': filters.readiness === 'can_nurture' }" @click="applyQuickFilter('can_nurture')">
              只看可养号
            </button>
            <button type="button" class="preset-chip" :class="{ 'preset-chip--active': !filters.readiness }" @click="applyQuickFilter('')">
              显示全部
            </button>
          </div>
          <div v-if="savedFilterPresets.length" class="preset-chip-row">
            <button
              v-for="preset in savedFilterPresets"
              :key="preset.id"
              type="button"
              class="preset-chip"
              @click="applyFilterPreset(preset.id)"
            >
              {{ preset.name }}
            </button>
          </div>
        </div>

        <div class="account-list">
          <button
            v-for="account in filteredAccounts"
            :key="account.id"
            type="button"
            class="account-row"
            :class="{
              'account-row--selected': selectedAccountIds.includes(account.id),
              'account-row--active': focusedAccountId === account.id
            }"
            @click="focusAccount(account.id)"
          >
            <label class="account-row__checkbox" @click.stop>
              <el-checkbox :model-value="selectedAccountIds.includes(account.id)" @change="toggleAccountSelection(account.id)" />
            </label>
            <el-avatar :size="40" :src="account.avatar_url || ''">
              {{ getAccountAvatarText(account) }}
            </el-avatar>
            <div class="account-row__copy">
              <strong>{{ getAccountPrimaryName(account) }}</strong>
              <span>{{ getAccountSecondaryName(account) }}</span>
              <small>席位 {{ account.current_slot_index || '--' }} · {{ account.proxy_region || '未识别地区' }}</small>
            </div>
            <div class="account-row__meta">
              <el-tag size="small" :type="getRiskLevelMeta(account.risk_level).type">{{ getRiskLevelMeta(account.risk_level).label }}</el-tag>
              <el-tag size="small" :type="account.operation_flags?.can_publish ? 'success' : 'info'">{{ account.operation_flags?.can_publish ? '可发文' : '待补环境' }}</el-tag>
              <el-tag size="small" v-if="account.operation_flags?.can_nurture" type="warning">可养号</el-tag>
            </div>
          </button>
          <el-empty v-if="!filteredAccounts.length" description="没有匹配条件的账号" :image-size="72" />
        </div>
      </aside>

      <section class="ops-panel ops-panel--editor">
        <div class="panel-head panel-head--sticky">
          <div>
            <div class="panel-title">批量发布编辑器</div>
            <div class="panel-subtitle">默认模板先覆盖整批，当前账号再做单独覆盖。整段文案会自动拆成标题、正文和话题。</div>
          </div>
          <div class="panel-head__actions ops-run-actions">
            <el-button type="primary" @click="applyDefaultsToSelected" :disabled="!selectedAccountIds.length">套用默认模板到已选账号</el-button>
            <el-button type="success" @click="startPublishBatch" :loading="publishingBatch" :disabled="!selectedAccountIds.length">启动批量发文</el-button>
            <el-button type="warning" plain @click="startNurtureBatch" :loading="nurturingBatch" :disabled="!selectedAccountIds.length">启动批量养号</el-button>
          </div>
        </div>

        <div class="editor-section editor-section--default">
          <div class="section-title-row">
            <div>
              <strong>默认模板</strong>
              <span>作为整批账号的基础稿；没有单独覆盖的账号会直接按这里执行。</span>
            </div>
            <el-radio-group v-model="editorMode" size="small">
              <el-radio-button value="publish">发文模板</el-radio-button>
              <el-radio-button value="nurture">养号模板</el-radio-button>
            </el-radio-group>
          </div>

          <div v-if="editorMode === 'publish'" class="publish-editor">
            <div class="editor-grid">
              <div class="editor-block editor-block--compose">
                <div class="mini-label">整段文案输入</div>
                <el-input
                  v-model="defaults.publish.combined_text"
                  type="textarea"
                  :rows="6"
                  resize="none"
                  placeholder="第一行默认标题；其余正文；#后内容识别为话题。失焦后自动拆分到右侧字段。"
                  @blur="applyCombinedInput(defaults.publish)"
                />
                <div class="editor-actions-inline">
                  <span>示例：第一行标题，第二段正文，末尾直接写 #苏州买房 #大平层</span>
                  <el-button link type="primary" @click="applyCombinedInput(defaults.publish)">解析到字段</el-button>
                </div>
              </div>
              <div class="editor-block">
                <div class="mini-label">标题</div>
                <el-input v-model="defaults.publish.title" maxlength="20" placeholder="标题" />
                <div class="mini-label">正文</div>
                <el-input v-model="defaults.publish.body" type="textarea" :rows="5" maxlength="1000" show-word-limit placeholder="正文内容" />
                <div class="mini-label">话题</div>
                <el-input v-model="defaults.publish.topics_text" type="textarea" :rows="3" placeholder="支持直接粘贴：建发朗云 #朗云 #苏州买房" />
              </div>
            </div>

            <div class="editor-grid editor-grid--media">
              <div class="editor-block">
                <div class="mini-label">封面</div>
                <el-upload class="cover-uploader" :show-file-list="false" accept="image/*" :http-request="(option) => handleAssetUpload(option, defaults.publish, 'cover')">
                  <div class="cover-stage" :class="{ filled: !!getPreviewCover(defaults.publish) }">
                    <img v-if="getPreviewCover(defaults.publish)" :src="getPreviewCover(defaults.publish)" alt="默认封面" />
                    <span v-else>点击上传封面</span>
                  </div>
                </el-upload>
              </div>
              <div class="editor-block">
                <div class="mini-label">正文图片</div>
                <div class="asset-grid">
                  <div v-for="(asset, index) in defaults.publish.image_assets" :key="`${asset.absolute_path}-${index}`" class="asset-thumb">
                    <img :src="asset.public_url" :alt="asset.filename || `图 ${index + 1}`" />
                    <button type="button" @click="removeImageAsset(defaults.publish, index)">移除</button>
                  </div>
                  <el-upload v-if="(defaults.publish.image_assets || []).length < 9" :show-file-list="false" accept="image/*" multiple :http-request="(option) => handleAssetUpload(option, defaults.publish, 'image')">
                    <div class="asset-thumb asset-thumb--upload">添加图片</div>
                  </el-upload>
                </div>
              </div>
            </div>
          </div>

          <div v-else class="nurture-editor">
            <div class="editor-grid editor-grid--two">
              <div class="editor-block">
                <div class="mini-label">时长 / 节奏</div>
                <div class="inline-number-row">
                  <label>总时长<el-input-number v-model="defaults.nurture.duration_minutes" :min="1" :max="180" /></label>
                  <label>每博主笔记数<el-input-number v-model="defaults.nurture.target_notes_per_user" :min="1" :max="6" /></label>
                </div>
                <div class="inline-toggle-row">
                  <label><el-switch v-model="defaults.nurture.browse_only" /> 随机养号（只浏览）</label>
                  <label><el-switch v-model="defaults.nurture.like" :disabled="defaults.nurture.browse_only" /> 点赞</label>
                  <label><el-switch v-model="defaults.nurture.collect" :disabled="defaults.nurture.browse_only" /> 收藏</label>
                  <label><el-switch v-model="defaults.nurture.follow_author" :disabled="defaults.nurture.browse_only" /> 关注作者</label>
                  <label><el-switch v-model="defaults.nurture.enabled" /> 启用养号</label>
                </div>
                <div class="inline-number-row">
                  <label>随机入口
                    <el-select v-model="defaults.nurture.browse_entry_mode" :disabled="!defaults.nurture.browse_only">
                      <el-option label="搜索流" value="search" />
                      <el-option label="主页信息流" value="home_feed" />
                    </el-select>
                  </label>
                </div>
              </div>
              <div class="editor-block">
                <div class="mini-label">整段搜索任务</div>
                <el-input
                  v-model="defaults.nurture.search_task_text"
                  type="textarea"
                  :rows="6"
                  placeholder="搜索词：建发朗云\n博主A\n博主B\n标题关键词：会所,公区"
                  @blur="applyNurtureText(defaults.nurture)"
                />
              </div>
            </div>
            <div class="editor-grid editor-grid--two">
              <div class="editor-block">
                <div class="mini-label">评论文案池</div>
                <el-input
                  v-model="defaults.nurture.comment_pool_text"
                  type="textarea"
                  :rows="4"
                  :disabled="defaults.nurture.browse_only"
                  placeholder="一行一条评论；仅对命中的目标作者笔记生效"
                />
              </div>
              <div class="editor-block">
                <div class="mini-label">最多评论</div>
                <el-input-number v-model="defaults.nurture.max_comments" :min="0" :max="20" :disabled="defaults.nurture.browse_only" />
              </div>
            </div>
            <div class="editor-grid editor-grid--two">
              <div class="editor-block">
                <div class="mini-label">随机搜索词池</div>
                <el-input
                  v-model="defaults.nurture.random_search_keywords_text"
                  type="textarea"
                  :rows="4"
                  placeholder="一行一个随机搜索词；随机搜索阶段只会从这里挑词，不复用指定目标词。"
                />
              </div>
              <div class="editor-block">
                <div class="mini-label">混合占比</div>
                <div class="inline-number-row">
                  <label>指定占比<el-input-number v-model="defaults.nurture.mixed_targeted_ratio_percent" :min="0" :max="100" :step="5" /></label>
                  <label>主页占比<el-input-number v-model="defaults.nurture.mixed_home_feed_ratio_percent" :min="0" :max="100" :step="5" /></label>
                  <label>换词概率<el-input-number v-model="defaults.nurture.random_search_switch_probability_percent" :min="0" :max="100" :step="5" /></label>
                </div>
              </div>
            </div>
            <div class="nurture-task-chips">
              <article v-for="(task, index) in effectiveDefaultNurtureTasks" :key="`${task.keyword}-${index}`" class="nurture-chip-card">
                <strong>{{ task.keyword }}</strong>
                <span>{{ task.target_users?.length ? `指定博主 ${task.target_users.length} 个` : (defaults.nurture.browse_only ? (defaults.nurture.browse_entry_mode === 'home_feed' ? '主页随机养号' : '搜索随机养号') : '随机互动') }}</span>
                <small>{{ task.note_title_keywords?.length ? `标题 ${task.note_title_keywords.join(' / ')}` : '标题不限' }}</small>
              </article>
              <el-empty v-if="!effectiveDefaultNurtureTasks.length" :description="defaults.nurture.browse_only && defaults.nurture.browse_entry_mode === 'home_feed' ? '主页信息流随机养号已就绪' : '先输入搜索任务'" :image-size="60" />
            </div>
          </div>
        </div>

        <div class="editor-section editor-section--override">
          <div class="section-title-row">
            <div>
              <strong>账号覆盖区</strong>
              <span>只对当前聚焦账号生效；不覆盖的字段会继续沿用默认模板。</span>
            </div>
            <div class="focus-account-chip" v-if="focusedAccount">
              <el-avatar :size="34" :src="focusedAccount.avatar_url || ''">{{ getAccountAvatarText(focusedAccount) }}</el-avatar>
              <div>
                <strong>{{ getAccountPrimaryName(focusedAccount) }}</strong>
                <span>{{ getAccountSecondaryName(focusedAccount) }}</span>
              </div>
            </div>
          </div>

          <el-empty v-if="!focusedAccount" description="先从左侧账号选择一个账号" :image-size="76" />

          <template v-else>
            <div class="override-header">
              <label><el-switch v-model="currentPublishOverride.enabled" /> 当前账号单独发文</label>
              <label><el-switch v-model="currentNurtureOverride.enabled" /> 当前账号单独养号</label>
              <el-button link type="danger" @click="resetFocusedOverride">清空当前账号覆盖</el-button>
            </div>

            <div class="publish-editor publish-editor--override">
              <div class="editor-grid">
                <div class="editor-block editor-block--compose">
                  <div class="mini-label">当前账号整段文案</div>
                  <el-input
                    v-model="currentPublishOverride.combined_text"
                    type="textarea"
                    :rows="5"
                    resize="none"
                    placeholder="当前账号需要单独标题、正文、话题时，整段粘贴到这里"
                    @blur="applyCombinedInput(currentPublishOverride)"
                  />
                  <div class="editor-actions-inline">
                    <span>没填的字段会继续沿用默认模板</span>
                    <el-button link type="primary" @click="applyCombinedInput(currentPublishOverride)">解析到字段</el-button>
                  </div>
                </div>
                <div class="editor-block">
                  <div class="mini-label">标题</div>
                  <el-input v-model="currentPublishOverride.title" maxlength="20" placeholder="当前账号标题" />
                  <div class="mini-label">正文</div>
                  <el-input v-model="currentPublishOverride.body" type="textarea" :rows="4" placeholder="当前账号正文" />
                  <div class="mini-label">话题</div>
                  <el-input v-model="currentPublishOverride.topics_text" type="textarea" :rows="3" placeholder="当前账号话题" />
                </div>
              </div>

              <div class="editor-grid editor-grid--media">
                <div class="editor-block">
                  <div class="mini-label">封面</div>
                  <el-upload class="cover-uploader" :show-file-list="false" accept="image/*" :http-request="(option) => handleAssetUpload(option, currentPublishOverride, 'cover')">
                    <div class="cover-stage" :class="{ filled: !!getPreviewCover(currentPublishOverride) }">
                      <img v-if="getPreviewCover(currentPublishOverride)" :src="getPreviewCover(currentPublishOverride)" alt="账号封面" />
                      <span v-else>上传当前账号封面</span>
                    </div>
                  </el-upload>
                </div>
                <div class="editor-block">
                  <div class="mini-label">正文图片</div>
                  <div class="asset-grid">
                    <div v-for="(asset, index) in currentPublishOverride.image_assets" :key="`${asset.absolute_path}-${index}`" class="asset-thumb">
                      <img :src="asset.public_url" :alt="asset.filename || `图 ${index + 1}`" />
                      <button type="button" @click="removeImageAsset(currentPublishOverride, index)">移除</button>
                    </div>
                    <el-upload v-if="(currentPublishOverride.image_assets || []).length < 9" :show-file-list="false" accept="image/*" multiple :http-request="(option) => handleAssetUpload(option, currentPublishOverride, 'image')">
                      <div class="asset-thumb asset-thumb--upload">添加图片</div>
                    </el-upload>
                  </div>
                </div>
              </div>
            </div>

            <el-collapse class="override-nurture-collapse">
              <el-collapse-item title="当前账号养号覆盖" name="nurture-override">
                <div class="editor-grid editor-grid--two">
                  <div class="editor-block">
                    <div class="mini-label">时长 / 行为</div>
                    <div class="inline-number-row">
                      <label>总时长<el-input-number v-model="currentNurtureOverride.duration_minutes" :min="1" :max="180" /></label>
                      <label>每博主笔记数<el-input-number v-model="currentNurtureOverride.target_notes_per_user" :min="1" :max="6" /></label>
                    </div>
                    <div class="inline-toggle-row">
                      <label><el-switch v-model="currentNurtureOverride.browse_only" /> 随机养号（只浏览）</label>
                      <label><el-switch v-model="currentNurtureOverride.like" :disabled="currentNurtureOverride.browse_only" /> 点赞</label>
                      <label><el-switch v-model="currentNurtureOverride.collect" :disabled="currentNurtureOverride.browse_only" /> 收藏</label>
                      <label><el-switch v-model="currentNurtureOverride.follow_author" :disabled="currentNurtureOverride.browse_only" /> 关注作者</label>
                    </div>
                    <div class="inline-number-row">
                      <label>随机入口
                        <el-select v-model="currentNurtureOverride.browse_entry_mode" :disabled="!currentNurtureOverride.browse_only">
                          <el-option label="搜索流" value="search" />
                          <el-option label="主页信息流" value="home_feed" />
                        </el-select>
                      </label>
                    </div>
                  </div>
                  <div class="editor-block">
                    <div class="mini-label">搜索任务</div>
                    <el-input v-model="currentNurtureOverride.search_task_text" type="textarea" :rows="6" placeholder="当前账号需要单独搜索词 / 博主 / 标题关键词时写在这里" @blur="applyNurtureText(currentNurtureOverride)" />
                    <div class="editor-actions-inline">
                      <label><el-switch v-model="currentNurtureOverride.clear_default_search_tasks" /> 清空默认搜索任务</label>
                    </div>
                  </div>
                </div>
                <div class="editor-grid editor-grid--two">
                  <div class="editor-block">
                    <div class="mini-label">评论文案池</div>
                    <el-input
                      v-model="currentNurtureOverride.comment_pool_text"
                      type="textarea"
                      :rows="4"
                      :disabled="currentNurtureOverride.browse_only"
                      placeholder="一行一条评论；仅对命中的目标作者笔记生效"
                    />
                    <div class="editor-actions-inline">
                      <label><el-switch v-model="currentNurtureOverride.clear_default_comment_pool" /> 清空默认评论配置</label>
                    </div>
                  </div>
                  <div class="editor-block">
                    <div class="mini-label">最多评论</div>
                    <el-input-number v-model="currentNurtureOverride.max_comments" :min="0" :max="20" :disabled="currentNurtureOverride.browse_only" />
                  </div>
                </div>
                <div class="editor-grid editor-grid--two">
                  <div class="editor-block">
                    <div class="mini-label">随机搜索词池</div>
                    <el-input
                      v-model="currentNurtureOverride.random_search_keywords_text"
                      type="textarea"
                      :rows="4"
                      placeholder="一行一个随机搜索词；随机搜索阶段只会从这里挑词，不复用指定目标词。"
                    />
                    <div class="editor-actions-inline">
                      <label><el-switch v-model="currentNurtureOverride.clear_default_random_search_keywords" /> 清空默认随机词池</label>
                    </div>
                  </div>
                  <div class="editor-block">
                    <div class="mini-label">混合占比</div>
                    <div class="inline-number-row">
                      <label>指定占比<el-input-number v-model="currentNurtureOverride.mixed_targeted_ratio_percent" :min="0" :max="100" :step="5" /></label>
                      <label>主页占比<el-input-number v-model="currentNurtureOverride.mixed_home_feed_ratio_percent" :min="0" :max="100" :step="5" /></label>
                      <label>换词概率<el-input-number v-model="currentNurtureOverride.random_search_switch_probability_percent" :min="0" :max="100" :step="5" /></label>
                    </div>
                  </div>
                </div>
              </el-collapse-item>
            </el-collapse>
          </template>
        </div>
      </section>

      <aside class="ops-panel ops-panel--preview">
        <div class="panel-head">
          <div>
            <div class="panel-title">实时预览</div>
            <div class="panel-subtitle">手机预览固定在右侧，随当前账号与模板变化同步刷新。</div>
          </div>
          <el-radio-group v-model="previewMode" size="small">
            <el-radio-button value="note">笔记</el-radio-button>
            <el-radio-button value="cover">封面</el-radio-button>
            <el-radio-button value="account">账号</el-radio-button>
          </el-radio-group>
        </div>

        <div class="phone-preview-card">
          <div class="phone-frame phone-frame--ops">
            <div class="phone-status">9:41</div>
            <template v-if="previewMode === 'account'">
              <div class="account-preview-pane">
                <el-avatar :size="64" :src="focusedAccount?.avatar_url || effectivePublishPlan.cover_asset?.public_url || ''">
                  {{ getAccountAvatarText(focusedAccount) }}
                </el-avatar>
                <strong>{{ focusedAccount ? getAccountPrimaryName(focusedAccount) : '未选择账号' }}</strong>
                <span>{{ focusedAccount ? getAccountSecondaryName(focusedAccount) : '先从左侧选择一个账号' }}</span>
                <small>席位 {{ focusedAccount?.current_slot_index || '--' }} · {{ focusedAccount?.proxy_region || '未识别地区' }}</small>
              </div>
            </template>
            <template v-else>
              <div class="phone-cover-stage" :class="{ filled: !!previewCoverImage }">
                <img v-if="previewCoverImage" :src="previewCoverImage" alt="预览封面" />
                <span v-else>封面会显示在这里</span>
              </div>
              <div v-if="previewMode === 'note'" class="phone-body-pane">
                <strong>{{ effectivePublishPlan.title || '标题预览' }}</strong>
                <p>{{ effectivePublishPlan.body || '正文会同步显示在这里，方便你确认模板和账号覆盖后的最终效果。' }}</p>
                <div class="phone-topic-row">
                  <span v-for="topic in normalizedPreviewTopics.slice(0, 6)" :key="topic">#{{ topic }}</span>
                  <span v-if="!normalizedPreviewTopics.length">#话题预览</span>
                </div>
              </div>
            </template>
          </div>
        </div>

        <div class="preview-inspector">
          <div class="inspector-card">
            <span>当前账号</span>
            <strong>{{ focusedAccount ? getAccountPrimaryName(focusedAccount) : '未选择账号' }}</strong>
            <small>{{ focusedAccount ? getAccountSecondaryName(focusedAccount) : '左侧点击一个账号后，可在中间做单独覆盖。' }}</small>
          </div>
          <div class="inspector-card">
            <span>模板结果</span>
            <strong>{{ effectivePublishPlan.title || '未填写标题' }}</strong>
            <small>{{ normalizedPreviewTopics.length }} 个话题 · {{ previewImageCount }} 张图</small>
          </div>
          <div class="inspector-card">
            <span>最近批次</span>
            <strong>{{ activeBatch?.batch_id || '未选择' }}</strong>
            <small>{{ activeBatch?.summary || '右下方可快速切到任务查看执行细节。' }}</small>
          </div>
        </div>

        <div class="quick-batch-list">
          <div class="quick-batch-head">
            <strong>最近任务</strong>
            <el-button link @click="viewMode = 'tasks'">打开任务</el-button>
          </div>
          <button
            v-for="item in recentBatches.slice(0, 5)"
            :key="item.batch_id"
            type="button"
            class="quick-batch-row"
            :class="{ 'quick-batch-row--active': activeBatchId === item.batch_id }"
            @click="openBatch(item.batch_id)"
          >
            <div>
              <strong>{{ item.task_type === 'publish' ? '发文批次' : '养号批次' }}</strong>
              <span>{{ item.summary }}</span>
            </div>
            <el-tag size="small" :type="getTaskStatusMeta(item.status).type">{{ getTaskStatusMeta(item.status).label }}</el-tag>
          </button>
        </div>
      </aside>
    </section>

    <section v-else class="ops-task-center">
      <div class="task-center-grid">
        <aside class="ops-panel task-panel task-panel--list">
          <div class="panel-head">
            <div>
              <div class="panel-title">任务</div>
              <div class="panel-subtitle">发文 / 养号统一回到这里查看进度、失败原因和结果链接。</div>
            </div>
            <div class="panel-head__actions">
              <el-button @click="refreshTaskCenter" :loading="batchLoading">刷新</el-button>
            </div>
          </div>
          <div class="filter-row task-filter-row">
            <el-select v-model="batchFilterType" clearable placeholder="任务类型" @change="refreshTaskCenter">
              <el-option label="全部" value="" />
              <el-option label="发文" value="publish" />
              <el-option label="养号" value="nurture" />
            </el-select>
          </div>
          <div class="task-batch-list">
            <button
              v-for="item in recentBatches"
              :key="item.batch_id"
              type="button"
              class="task-batch-card"
              :class="{ 'task-batch-card--active': activeBatchId === item.batch_id }"
              @click="openBatch(item.batch_id)"
            >
              <div class="task-batch-card__head">
                <strong>{{ item.batch_id }}</strong>
                <el-tag size="small" :type="getTaskStatusMeta(item.status).type">{{ getTaskStatusMeta(item.status).label }}</el-tag>
              </div>
              <p>{{ item.summary }}</p>
              <small>{{ formatDateTime(item.created_at, 'MM-DD HH:mm:ss') }} · {{ item.task_type === 'publish' ? '批量发文' : '批量养号' }}</small>
            </button>
            <el-empty v-if="!recentBatches.length" description="还没有批量发布批次" :image-size="72" />
          </div>
        </aside>

        <section class="ops-panel task-panel task-panel--detail">
          <div class="panel-head">
            <div>
              <div class="panel-title">批次详情</div>
              <div class="panel-subtitle">看总体进度、账号级步骤、失败原因和发文链接。</div>
            </div>
            <div class="panel-head__actions" v-if="activeBatch">
              <el-tag :type="getTaskStatusMeta(activeBatch.status).type">{{ getTaskStatusMeta(activeBatch.status).label }}</el-tag>
              <el-button v-if="isBatchCancellable" type="danger" plain @click="pauseActiveBatch">暂停批次</el-button>
              <el-button plain @click="retryFailedAccounts" :disabled="!activeBatchDetailRows.some(item => item.status === 'failed')">重试失败账号</el-button>
              <el-button plain @click="exportBatchResults" :disabled="!activeBatchDetailRows.length">导出结果</el-button>
            </div>
          </div>

          <div v-if="activeBatch" class="task-metric-grid">
            <article class="task-metric-card">
              <span>总数</span>
              <strong>{{ activeBatch.total_count }}</strong>
              <small>{{ activeBatch.summary }}</small>
            </article>
            <article class="task-metric-card">
              <span>进度</span>
              <strong>{{ Math.round(activeBatch.progress_percentage || 0) }}%</strong>
              <small>成功 {{ activeBatch.success_count || 0 }} / 失败 {{ activeBatch.failed_count || 0 }}</small>
            </article>
            <article class="task-metric-card">
              <span>开始时间</span>
              <strong>{{ formatDateTime(activeBatch.started_at || activeBatch.created_at, 'MM-DD HH:mm:ss') }}</strong>
              <small>{{ formatDateTime(activeBatch.completed_at, 'MM-DD HH:mm:ss') || '进行中' }}</small>
            </article>
          </div>

          <el-table v-if="activeBatchDetailRows.length" :data="activeBatchDetailRows" size="large" row-key="account_id" class="task-detail-table">
            <el-table-column label="账号" min-width="220">
              <template #default="{ row }">
                <div class="table-account-cell">
                  <strong>{{ formatBusinessDisplayNameOrFallback(row.account_name || row.xhs_user_id || '', `账号 ${row.account_id}`) }}</strong>
                  <span>{{ row.xhs_user_id || row.phone || `账号 ${row.account_id}` }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="getTaskStatusMeta(row.status).type">{{ getTaskStatusMeta(row.status).label }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="当前步骤" min-width="160">
              <template #default="{ row }">
                {{ row.current_stage || '--' }}
              </template>
            </el-table-column>
            <el-table-column label="失败原因" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">{{ row.failure_reason || row.message || '--' }}</template>
            </el-table-column>
            <el-table-column label="笔记链接" min-width="200" show-overflow-tooltip>
              <template #default="{ row }">
                <a v-if="row.published_link" :href="row.published_link" target="_blank" rel="noreferrer">{{ row.published_link }}</a>
                <span v-else>--</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="140" fixed="right">
              <template #default="{ row }">
                <el-button size="small" @click="openStepDrawer(row)">查看步骤</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-else description="打开一个批次后，这里会显示账号级明细。" :image-size="72" />
        </section>
      </div>
    </section>

    <el-drawer v-model="settingsDrawerVisible" size="420px" title="批量发布设置" destroy-on-close>
      <div class="settings-drawer-stack">
        <div class="settings-group">
          <strong>发布设置</strong>
          <label>批量发文并发<el-input-number v-model="settings.publishConcurrent" :min="1" :max="10" /></label>
          <label>默认发布超时<el-input-number v-model="defaults.publish.timeout_seconds" :min="30" :max="900" /></label>
          <label>图片目录<el-input v-model="defaults.publish.remote_album_dir" placeholder="/sdcard/DCIM/Camera" /></label>
          <label>图片分组<el-input v-model="defaults.publish.album_name" placeholder="Camera" /></label>
        </div>
        <div class="settings-group">
          <strong>养号设置</strong>
          <label>批量养号并发<el-input-number v-model="settings.nurtureConcurrent" :min="1" :max="10" /></label>
          <label>默认时长<el-input-number v-model="defaults.nurture.duration_minutes" :min="1" :max="180" /></label>
          <label><el-switch v-model="defaults.nurture.stop_cloud_after_run" /> 完成后关闭云机</label>
          <label><el-switch v-model="defaults.nurture.require_location_sync" /> 同步代理定位</label>
        </div>
        <div class="settings-group">
          <strong>素材设置</strong>
          <label>上传上限<el-input-number v-model="settings.maxImageUploads" :min="1" :max="9" /></label>
          <small>注册相关接码、代理、机型等低频参数，统一在批量注册页的“注册参数设置”里维护。</small>
        </div>
      </div>
    </el-drawer>

    <el-drawer v-model="stepDrawerVisible" size="560px" title="账号步骤详情" destroy-on-close>
      <template v-if="stepDrawerAccount">
        <div class="step-drawer-head">
          <strong>{{ formatBusinessDisplayNameOrFallback(stepDrawerAccount.account_name || stepDrawerAccount.xhs_user_id || '', `账号 ${stepDrawerAccount.account_id}`) }}</strong>
          <span>{{ stepDrawerAccount.xhs_user_id || stepDrawerAccount.phone || `账号 ${stepDrawerAccount.account_id}` }}</span>
        </div>
        <div class="step-summary-card" v-if="stepSummary">
          <strong>{{ stepSummary.stage || '失败摘要' }}</strong>
          <p>{{ stepSummary.error || stepSummary.message }}</p>
          <small>{{ formatDateTime(stepSummary.updated_at, 'MM-DD HH:mm:ss') }}</small>
        </div>
        <div class="step-timeline">
          <article v-for="item in stepRows" :key="item.id" class="step-row" :class="`tone-${item.status}`">
            <div class="step-row__meta">
              <strong>{{ item.stage }}</strong>
              <span>{{ item.progress }}%</span>
            </div>
            <p>{{ item.message }}</p>
            <small>{{ formatDateTime(item.created_at, 'MM-DD HH:mm:ss') }}</small>
          </article>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createAccountOpsNurtureBatch,
  createAccountOpsPublishBatch,
  fetchAccountOpsBatchDetails,
  fetchAccountOpsBatches,
  fetchAccountOpsBatchStatus,
  fetchAccountOpsBatchSteps,
  fetchAccountOpsBootstrap,
  formatBusinessDisplayNameOrFallback,
  formatDateTime,
  getAccountStatusMeta,
  getRiskLevelMeta,
  getTaskStatusMeta,
  normalizeApiErrorMessage,
  normalizeBusinessDisplayName,
  pauseAccountOpsBatch,
  retryFailedAccountOpsBatch,
  uploadAccountOpsAsset,
} from '../data/controlCenter'

const router = useRouter()
const OPS_FILTER_STORAGE_KEY = 'moyunteng-account-ops-filter-presets'
const OPS_PRESELECTED_STORAGE_KEY = 'xhs-account-ops:preselected-accounts'
const OPS_FOCUSED_ACCOUNT_STORAGE_KEY = 'xhs-account-ops:focused-account'

function goBackToAccounts() {
  router.push('/dashboard')
}

const loadingBootstrap = ref(false)
const loadErrorText = ref('')
const viewMode = ref('workbench')
const editorMode = ref('publish')
const previewMode = ref('note')
const accounts = ref([])
const recentBatches = ref([])
const selectedAccountIds = ref([])
const focusedAccountId = ref(null)
const savedFilterPresets = ref([])
const settingsDrawerVisible = ref(false)
const batchLoading = ref(false)
const publishingBatch = ref(false)
const nurturingBatch = ref(false)
const batchFilterType = ref('')
const activeBatchId = ref('')
const activeBatch = ref(null)
const activeBatchDetailRows = ref([])
const stepDrawerVisible = ref(false)
const stepDrawerAccount = ref(null)
const stepRows = ref([])
const stepSummary = ref(null)

const defaults = reactive({
  publish: createPublishPlan(),
  nurture: createNurturePlan(),
})
const settings = reactive({
  publishConcurrent: 2,
  nurtureConcurrent: 2,
  maxImageUploads: 9,
})
const filters = reactive({
  search: '',
  readiness: 'can_publish',
  risk: '',
  status: '',
  slot: '',
})
const overrides = reactive({})

function createPublishPlan(seed = {}) {
  return {
    enabled: seed.enabled ?? true,
    mode: seed.mode || 'publish',
    title: seed.title || '',
    body: seed.body || '',
    combined_text: seed.combined_text || '',
    topics_text: seed.topics_text || '',
    cover_image: seed.cover_image || '',
    cover_asset: seed.cover_asset || null,
    image_assets: Array.isArray(seed.image_assets) ? [...seed.image_assets] : [],
    images_text: seed.images_text || '',
    remote_album_dir: seed.remote_album_dir || '/sdcard/DCIM/Camera',
    album_name: seed.album_name || 'Camera',
    timeout_seconds: Number(seed.timeout_seconds || 420),
  }
}

function createNurturePlan(seed = {}) {
  return {
    enabled: seed.enabled ?? false,
    search_task_text: seed.search_task_text || '',
    random_search_keywords_text: Array.isArray(seed.random_search_keywords) ? seed.random_search_keywords.join('\n') : (seed.random_search_keywords_text || ''),
    clear_default_search_tasks: !!(Array.isArray(seed.clear_inherited_fields) && seed.clear_inherited_fields.includes('search_tasks')),
    clear_default_random_search_keywords: !!(Array.isArray(seed.clear_inherited_fields) && seed.clear_inherited_fields.includes('random_search_keywords')),
    clear_default_comment_pool: !!(Array.isArray(seed.clear_inherited_fields) && seed.clear_inherited_fields.includes('comment_pool')),
    duration_minutes: Number(seed.duration_minutes || 18),
    mixed_targeted_ratio_percent: typeof seed.mixed_targeted_ratio_percent === 'number' ? seed.mixed_targeted_ratio_percent : null,
    mixed_home_feed_ratio_percent: Number(seed.mixed_home_feed_ratio_percent ?? 62),
    random_search_switch_probability_percent: Number(seed.random_search_switch_probability_percent ?? 75),
    target_notes_per_user: Number(seed.target_notes_per_user || 1),
    like: seed.like ?? true,
    collect: seed.collect ?? true,
    follow_author: seed.follow_author ?? true,
    browse_only: seed.browse_only ?? false,
    browse_entry_mode: seed.browse_entry_mode || 'search',
    comment_pool_text: Array.isArray(seed.comment_pool) ? seed.comment_pool.join('\n') : (seed.comment_pool_text || ''),
    max_comments: typeof seed.max_comments === 'number' ? seed.max_comments : null,
    stop_cloud_after_run: seed.stop_cloud_after_run ?? true,
    require_location_sync: seed.require_location_sync ?? true,
    proxy_provider: seed.proxy_provider || 'benfuip',
    proxy_protocol: seed.proxy_protocol || 'socks5',
    proxy_type: Number(seed.proxy_type ?? 2),
    proxy_warmup_seconds: Number(seed.proxy_warmup_seconds ?? 3),
    benfuip_api_base_url: seed.benfuip_api_base_url || '',
    benfuip_userid: seed.benfuip_userid || '',
    benfuip_apikey: seed.benfuip_apikey || '',
    benfuip_proxy_type: seed.benfuip_proxy_type || 'socks5',
    benfuip_ipids: Array.isArray(seed.benfuip_ipids) ? [...seed.benfuip_ipids] : [],
    benfuip_live_exchange: seed.benfuip_live_exchange ?? true,
    benfuip_change_cityid: typeof seed.benfuip_change_cityid === 'number' ? seed.benfuip_change_cityid : 0,
    canghaiip_exchange_attempts: Number(seed.canghaiip_exchange_attempts ?? 1),
    proxy_selection_attempts: Number(seed.proxy_selection_attempts ?? 1),
    proxy_speedtest_retry_limit: Number(seed.proxy_speedtest_retry_limit ?? 1),
    proxy_retry_only_on_speedtest: seed.proxy_retry_only_on_speedtest ?? true,
    proxy_selection_retry_delay_seconds: Number(seed.proxy_selection_retry_delay_seconds ?? 6),
    proxy_speedtest_settle_seconds: Number(seed.proxy_speedtest_settle_seconds ?? 8),
    proxy_same_ip_retest_attempts: Number(seed.proxy_same_ip_retest_attempts ?? 2),
    proxy_same_ip_retest_delay_seconds: Number(seed.proxy_same_ip_retest_delay_seconds ?? 5),
    device_ready_timeout_seconds: Number(seed.device_ready_timeout_seconds ?? 240),
    device_ready_check_interval_seconds: Number(seed.device_ready_check_interval_seconds ?? 5),
    device_ready_stable_checks: Number(seed.device_ready_stable_checks ?? 1),
    fingerprint_sync_attempts: Number(seed.fingerprint_sync_attempts ?? 2),
    fingerprint_sync_retry_delay_seconds: Number(seed.fingerprint_sync_retry_delay_seconds ?? 2.5),
    continue_on_fingerprint_sync_error: seed.continue_on_fingerprint_sync_error ?? true,
    proxy_bandwidth_priority: Array.isArray(seed.proxy_bandwidth_priority) ? [...seed.proxy_bandwidth_priority] : [300, 200, 100],
    fallback_target_region: Array.isArray(seed.fallback_target_region) ? [...seed.fallback_target_region] : [],
    search_tasks: Array.isArray(seed.search_tasks) ? seed.search_tasks.map(normalizeNurtureTask) : [],
  }
}

function normalizeNurtureTask(task = {}) {
  return {
    keyword: String(task.keyword || '').trim(),
    target_users: normalizeTextList(task.target_users || task.target_users_text || ''),
    note_title_keywords: normalizeTextList(task.note_title_keywords || task.note_title_keywords_text || ''),
  }
}

function normalizeTextList(value) {
  if (!value) return []
  if (Array.isArray(value)) {
    return [...new Set(value.map(item => String(item || '').trim()).filter(Boolean))]
  }
  return [...new Set(String(value).split(/[\n,，]+/).map(item => item.trim()).filter(Boolean))]
}

function looksLikeOpaqueId(value) {
  const text = String(value || '').trim()
  if (!text) return false
  return /^[a-f0-9]{16,}$/i.test(text)
}

function getAccountPrimaryName(account) {
  if (!account) return '未选择账号'
  const candidates = [
    account.current_name,
    account.display_name,
    account.nickname,
    account.phone,
    account.xhs_user_id,
  ].map(item => String(item || '').trim()).filter(Boolean)
  const readable = candidates.find(item => !looksLikeOpaqueId(item))
  if (readable) return readable
  const fallback = String(account.id || account.xhs_user_id || '').trim()
  return fallback ? `账号 ${fallback.slice(-6)}` : '待识别账号'
}

function getAccountSecondaryName(account) {
  if (!account) return '先从左侧选择一个账号'
  const candidates = [
    account.xhs_user_id,
    account.phone,
    account.nickname,
    account.display_name,
  ].map(item => String(item || '').trim()).filter(Boolean)
  const primary = getAccountPrimaryName(account)
  const readable = candidates.find(item => item !== primary && !looksLikeOpaqueId(item))
  if (readable) return readable
  const fallback = String(account.id || account.xhs_user_id || '').trim()
  return fallback ? `内部ID ${fallback.slice(-6)}` : '未识别小红书号'
}

function getAccountAvatarText(account) {
  return getAccountPrimaryName(account).slice(0, 1)
}

function normalizeTopics(value) {
  const topicSet = new Set()
  for (const raw of normalizeTextList(value)) {
    const cleaned = String(raw || '').replace(/^(?:话题|topics?)\s*[:：]\s*/i, '').trim()
    if (!cleaned) continue
    if (cleaned.includes('#')) {
      cleaned.split('#').map(item => item.trim()).filter(Boolean).forEach(item => topicSet.add(item))
    } else {
      topicSet.add(cleaned)
    }
  }
  return [...topicSet]
}

function parseCombinedText(value) {
  const text = String(value || '').replace(/\r\n/g, '\n').trim()
  if (!text) {
    return { title: '', body: '', topics: [] }
  }
  const lines = text.split('\n')
  let title = ''
  const bodyLines = []
  const topicSet = new Set()

  for (const raw of lines) {
    const line = String(raw || '').trim()
    if (!line) {
      if (bodyLines.length) bodyLines.push('')
      continue
    }
    if (/^(?:标题|title)\s*[:：]/i.test(line)) {
      title = line.replace(/^(?:标题|title)\s*[:：]\s*/i, '').trim()
      continue
    }
    if (/^(?:话题|topics?)\s*[:：]/i.test(line)) {
      normalizeTopics(line).forEach(topic => topicSet.add(topic))
      continue
    }
    if (!title) {
      title = line
      continue
    }
    ;[...line.matchAll(/(?:^|\s)#([^#\n]+?)(?=(?:\s#)|$)/g)].forEach(match => {
      const topic = String(match[1] || '').trim()
      if (topic) topicSet.add(topic)
    })
    const cleaned = line.replace(/(?:^|\s)#([^#\n]+?)(?=(?:\s#)|$)/g, '').trim()
    if (cleaned) bodyLines.push(cleaned)
  }

  while (title && bodyLines.length && bodyLines[0].trim() === title) {
    bodyLines.shift()
  }

  return {
    title,
    body: bodyLines.join('\n').trim(),
    topics: [...topicSet],
  }
}

function applyCombinedInput(plan) {
  if (!plan) return
  const parsed = parseCombinedText(plan.combined_text)
  if (parsed.title) plan.title = parsed.title
  if (parsed.body) plan.body = parsed.body
  if (parsed.topics.length) plan.topics_text = parsed.topics.join('\n')
}

function applyNurtureText(plan) {
  if (!plan) return
  plan.search_tasks = parseNurtureText(plan.search_task_text)
}

function parseNurtureText(value) {
  const lines = String(value || '').replace(/\r\n/g, '\n').split('\n')
  const bucket = []
  let current = null
  for (const raw of lines) {
    const line = String(raw || '').trim()
    if (!line) continue
    const keywordMatch = line.match(/^(?:搜索词|关键词|关键字)\s*[:：]\s*(.+)$/i)
    if (keywordMatch) {
      if (current?.keyword) bucket.push(current)
      current = { keyword: keywordMatch[1].trim(), target_users: [], note_title_keywords: [] }
      continue
    }
    const titleMatch = line.match(/^(?:标题关键词|笔记标题关键词|标题)\s*[:：]\s*(.+)$/i)
    if (titleMatch && current) {
      current.note_title_keywords = normalizeTextList(titleMatch[1])
      continue
    }
    if (!current) {
      const parts = line.split(/[|｜丨]/).map(item => item.trim()).filter(Boolean)
      if (parts.length) {
        current = {
          keyword: parts[0],
          target_users: parts[1] ? [parts[1]] : [],
          note_title_keywords: parts.length > 2 ? normalizeTextList(parts.slice(2).join(',')) : [],
        }
      }
      continue
    }
    current.target_users.push(line)
  }
  if (current?.keyword) bucket.push(current)
  return bucket.map(normalizeNurtureTask).filter(item => item.keyword)
}

function dedupeAssets(items = []) {
  const seen = new Set()
  return (items || []).filter(item => {
    const key = String(item?.absolute_path || '')
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function getPreviewCover(plan) {
  return plan?.cover_asset?.public_url || plan?.image_assets?.[0]?.public_url || ''
}

function getPlanOverride(accountId) {
  const key = String(accountId)
  if (!overrides[key]) {
    overrides[key] = {
      publish: createPublishPlan({ enabled: false }),
      nurture: createNurturePlan({ enabled: false }),
    }
  }
  return overrides[key]
}

const slotOptions = computed(() => {
  return [...new Set(accounts.value.map(item => item.current_slot_index).filter(item => item !== null && item !== undefined && item !== ''))]
    .sort((a, b) => Number(a) - Number(b))
})

const filteredAccounts = computed(() => {
  const keyword = String(filters.search || '').trim().toLowerCase()
  return accounts.value.filter(account => {
    const matchesKeyword = keyword
      ? [
          account.current_name,
          account.nickname,
          account.display_name,
          account.xhs_user_id,
          account.phone,
          account.remark,
          ...(account.tags || []),
        ].some(field => String(field || '').toLowerCase().includes(keyword))
      : true
    const readiness = account.operation_flags?.readiness || ''
    const matchesReadiness = !filters.readiness || (
      filters.readiness === 'can_publish' ? account.operation_flags?.can_publish :
      filters.readiness === 'can_nurture' ? account.operation_flags?.can_nurture :
      readiness === filters.readiness
    )
    const matchesRisk = !filters.risk || account.risk_level === filters.risk
    const matchesStatus = !filters.status || account.status === filters.status
    const matchesSlot = !filters.slot || Number(account.current_slot_index) === Number(filters.slot)
    return matchesKeyword && matchesReadiness && matchesRisk && matchesStatus && matchesSlot
  })
})

const focusedAccount = computed(() => accounts.value.find(item => item.id === focusedAccountId.value) || null)
const currentOverride = computed(() => (focusedAccount.value ? getPlanOverride(focusedAccount.value.id) : { publish: createPublishPlan(), nurture: createNurturePlan() }))
const currentPublishOverride = computed(() => currentOverride.value.publish)
const currentNurtureOverride = computed(() => currentOverride.value.nurture)
const effectivePublishPlan = computed(() => {
  const base = createPublishPlan(defaults.publish)
  const override = currentPublishOverride.value || {}
  const merged = {
    ...base,
    ...override,
    cover_asset: override.cover_asset || base.cover_asset,
    image_assets: dedupeAssets([...(override.image_assets || [])]),
    timeout_seconds: Number(override.timeout_seconds || base.timeout_seconds || 420),
  }
  return merged
})
const normalizedPreviewTopics = computed(() => normalizeTopics(effectivePublishPlan.value.topics_text))
const previewCoverImage = computed(() => getPreviewCover(effectivePublishPlan.value))
const previewImageCount = computed(() => {
  return (effectivePublishPlan.value.image_assets?.length || 0) + (effectivePublishPlan.value.cover_asset ? 1 : 0)
})
const metrics = computed(() => ({
  totalAccounts: accounts.value.length,
  publishable: accounts.value.filter(item => item.operation_flags?.can_publish).length,
  nurturable: accounts.value.filter(item => item.operation_flags?.can_nurture).length,
}))
const selectedReadyLabel = computed(() => {
  const selected = accounts.value.filter(item => selectedAccountIds.value.includes(item.id))
  const publishable = selected.filter(item => item.operation_flags?.can_publish).length
  const nurturable = selected.filter(item => item.operation_flags?.can_nurture).length
  return `可发文 ${publishable} · 可养号 ${nurturable}`
})
const publishTemplateSummary = computed(() => {
  const topicCount = normalizeTopics(defaults.publish.topics_text).length
  const imageCount = (defaults.publish.image_assets?.length || 0) + (defaults.publish.cover_asset ? 1 : 0)
  return `${defaults.publish.title || '未填标题'} · ${imageCount} 图 / ${topicCount} 话题`
})
const effectiveDefaultNurtureTasks = computed(() => {
  if (defaults.nurture.search_tasks?.length) return defaults.nurture.search_tasks
  return parseNurtureText(defaults.nurture.search_task_text)
})
const activeBatchStatus = computed(() => activeBatch.value?.status || '')
const isBatchCancellable = computed(() => ['pending', 'running'].includes(activeBatchStatus.value))

function toggleAccountSelection(accountId) {
  if (selectedAccountIds.value.includes(accountId)) {
    selectedAccountIds.value = selectedAccountIds.value.filter(item => item !== accountId)
    if (focusedAccountId.value === accountId && selectedAccountIds.value.length) {
      focusedAccountId.value = selectedAccountIds.value[0]
    }
    return
  }
  selectedAccountIds.value = [...selectedAccountIds.value, accountId]
  focusedAccountId.value = accountId
}

function focusAccount(accountId) {
  focusedAccountId.value = accountId
  if (!selectedAccountIds.value.includes(accountId)) {
    selectedAccountIds.value = [...selectedAccountIds.value, accountId]
  }
}

function selectAllFiltered() {
  selectedAccountIds.value = filteredAccounts.value.map(item => item.id)
  if (!focusedAccountId.value && selectedAccountIds.value.length) {
    focusedAccountId.value = selectedAccountIds.value[0]
  }
}

function clearSelection() {
  selectedAccountIds.value = []
  focusedAccountId.value = null
}

function applyDefaultsToSelected() {
  selectedAccountIds.value.forEach(accountId => {
    const plan = getPlanOverride(accountId)
    plan.publish = createPublishPlan({ ...defaults.publish, enabled: true })
    plan.nurture = createNurturePlan({ ...defaults.nurture, enabled: defaults.nurture.enabled })
  })
  ElMessage.success(`已把默认模板套用到 ${selectedAccountIds.value.length} 个账号`)
}

function resetFocusedOverride() {
  if (!focusedAccount.value) return
  const plan = getPlanOverride(focusedAccount.value.id)
  plan.publish = createPublishPlan({ enabled: false })
  plan.nurture = createNurturePlan({ enabled: false })
  ElMessage.success('已清空当前账号覆盖')
}

async function handleAssetUpload(option, plan, type) {
  try {
    const asset = await uploadAccountOpsAsset(option.file, type === 'cover' ? 'ops-cover' : 'ops-image')
    if (type === 'cover') {
      plan.cover_asset = asset
      plan.cover_image = asset.absolute_path
    } else {
      plan.image_assets = dedupeAssets([...(plan.image_assets || []), asset]).slice(0, settings.maxImageUploads)
    }
    option.onSuccess?.(asset)
  } catch (error) {
    option.onError?.(error)
    ElMessage.error(normalizeApiErrorMessage(error, '上传素材失败'))
  }
}

function removeImageAsset(plan, index) {
  plan.image_assets = (plan.image_assets || []).filter((_, currentIndex) => currentIndex !== index)
}

function buildPublishPayload(plan) {
  return {
    enabled: !!plan.enabled,
    mode: plan.mode || 'publish',
    title: String(plan.title || '').trim(),
    body: String(plan.body || '').trim(),
    combined_text: String(plan.combined_text || '').trim(),
    topics_text: String(plan.topics_text || '').trim(),
    cover_image: String(plan.cover_asset?.absolute_path || plan.cover_image || '').trim(),
    cover_asset: plan.cover_asset || undefined,
    image_assets: dedupeAssets(plan.image_assets || []),
    images_text: String(plan.images_text || '').trim(),
    remote_album_dir: String(plan.remote_album_dir || '/sdcard/DCIM/Camera').trim(),
    album_name: String(plan.album_name || 'Camera').trim(),
    timeout_seconds: Number(plan.timeout_seconds || 420),
  }
}

function buildNurturePayload(plan) {
  const homeFeedBrowseMode = !!plan.browse_only && String(plan.browse_entry_mode || 'search') === 'home_feed'
  const clearInheritedFields = []
  if (plan.clear_default_search_tasks) {
    clearInheritedFields.push(
      'search_tasks',
      'search_task_text',
      'search_tasks_text',
      'search_plan_text',
      'keyword',
      'target_users',
      'target_user',
      'note_title_keywords',
    )
  }
  if (plan.clear_default_random_search_keywords) {
    clearInheritedFields.push('random_search_keywords', 'random_search_keyword_text')
  }
  if (plan.clear_default_comment_pool) {
    clearInheritedFields.push('comment_pool', 'comment_pool_text', 'max_comments')
  }
  return {
    enabled: !!plan.enabled,
    search_task_text: homeFeedBrowseMode ? '' : String(plan.search_task_text || '').trim(),
    search_tasks: homeFeedBrowseMode ? [] : (plan.search_tasks || []).map(normalizeNurtureTask).filter(item => item.keyword),
    random_search_keywords: homeFeedBrowseMode ? [] : normalizeTextList(plan.random_search_keywords_text),
    duration_minutes: Number(plan.duration_minutes || 18),
    mixed_targeted_ratio_percent: typeof plan.mixed_targeted_ratio_percent === 'number' ? plan.mixed_targeted_ratio_percent : null,
    mixed_home_feed_ratio_percent: Number(plan.mixed_home_feed_ratio_percent ?? 62),
    random_search_switch_probability_percent: Number(plan.random_search_switch_probability_percent ?? 75),
    target_notes_per_user: Number(plan.target_notes_per_user || 1),
    like: plan.browse_only ? false : !!plan.like,
    collect: plan.browse_only ? false : !!plan.collect,
    follow_author: plan.browse_only ? false : plan.follow_author !== false,
    browse_only: !!plan.browse_only,
    browse_entry_mode: String(plan.browse_entry_mode || 'search'),
    comment_pool: plan.browse_only ? [] : normalizeTextList(plan.comment_pool_text),
    max_comments: plan.browse_only ? null : (typeof plan.max_comments === 'number' ? plan.max_comments : null),
    stop_cloud_after_run: !!plan.stop_cloud_after_run,
    require_location_sync: !!plan.require_location_sync,
    proxy_provider: String(plan.proxy_provider || 'benfuip'),
    proxy_protocol: String(plan.proxy_protocol || 'socks5'),
    proxy_type: Number(plan.proxy_type ?? 2),
    proxy_warmup_seconds: Number(plan.proxy_warmup_seconds ?? 3),
    benfuip_api_base_url: String(plan.benfuip_api_base_url || '').trim(),
    benfuip_userid: String(plan.benfuip_userid || '').trim(),
    benfuip_apikey: String(plan.benfuip_apikey || '').trim(),
    benfuip_proxy_type: String(plan.benfuip_proxy_type || 'socks5'),
    benfuip_ipids: Array.isArray(plan.benfuip_ipids) ? [...plan.benfuip_ipids] : [],
    benfuip_live_exchange: !!plan.benfuip_live_exchange,
    benfuip_change_cityid: typeof plan.benfuip_change_cityid === 'number' ? plan.benfuip_change_cityid : null,
    canghaiip_exchange_attempts: Number(plan.canghaiip_exchange_attempts ?? 1),
    proxy_selection_attempts: Number(plan.proxy_selection_attempts ?? 1),
    proxy_speedtest_retry_limit: Number(plan.proxy_speedtest_retry_limit ?? 1),
    proxy_retry_only_on_speedtest: plan.proxy_retry_only_on_speedtest ?? true,
    proxy_selection_retry_delay_seconds: Number(plan.proxy_selection_retry_delay_seconds ?? 6),
    proxy_speedtest_settle_seconds: Number(plan.proxy_speedtest_settle_seconds ?? 8),
    proxy_same_ip_retest_attempts: Number(plan.proxy_same_ip_retest_attempts ?? 2),
    proxy_same_ip_retest_delay_seconds: Number(plan.proxy_same_ip_retest_delay_seconds ?? 5),
    device_ready_timeout_seconds: Number(plan.device_ready_timeout_seconds ?? 240),
    device_ready_check_interval_seconds: Number(plan.device_ready_check_interval_seconds ?? 5),
    device_ready_stable_checks: Number(plan.device_ready_stable_checks ?? 1),
    fingerprint_sync_attempts: Number(plan.fingerprint_sync_attempts ?? 2),
    fingerprint_sync_retry_delay_seconds: Number(plan.fingerprint_sync_retry_delay_seconds ?? 2.5),
    continue_on_fingerprint_sync_error: plan.continue_on_fingerprint_sync_error ?? true,
    proxy_bandwidth_priority: Array.isArray(plan.proxy_bandwidth_priority) ? [...plan.proxy_bandwidth_priority] : [300, 200, 100],
    fallback_target_region: Array.isArray(plan.fallback_target_region) ? [...plan.fallback_target_region] : [],
    clear_inherited_fields: [...new Set(clearInheritedFields)],
  }
}

function buildOverridePayload() {
  return selectedAccountIds.value.map(accountId => {
    const plan = getPlanOverride(accountId)
    return {
      account_id: accountId,
      publish: buildPublishPayload(plan.publish),
      nurture: buildNurturePayload(plan.nurture),
    }
  })
}

async function startPublishBatch() {
  if (!selectedAccountIds.value.length) {
    ElMessage.warning('请先选择要发文的账号')
    return
  }
  publishingBatch.value = true
  try {
    const payload = {
      account_ids: selectedAccountIds.value,
      concurrent: Number(settings.publishConcurrent || 2),
      defaults: {
        publish: buildPublishPayload(defaults.publish),
        nurture: buildNurturePayload(defaults.nurture),
      },
      overrides: buildOverridePayload(),
    }
    const response = await createAccountOpsPublishBatch(payload)
    ElMessage.success(response.message || '批量发文任务已创建')
    const batchId = response.data?.batch_id
    if (batchId) {
      viewMode.value = 'tasks'
      await refreshTaskCenter()
      await openBatch(batchId)
    }
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '创建批量发文任务失败'))
  } finally {
    publishingBatch.value = false
  }
}

async function startNurtureBatch() {
  if (!selectedAccountIds.value.length) {
    ElMessage.warning('请先选择要养号的账号')
    return
  }
  nurturingBatch.value = true
  try {
    const payload = {
      account_ids: selectedAccountIds.value,
      concurrent: Number(settings.nurtureConcurrent || 2),
      defaults: {
        publish: buildPublishPayload(defaults.publish),
        nurture: buildNurturePayload(defaults.nurture),
      },
      overrides: buildOverridePayload(),
    }
    const response = await createAccountOpsNurtureBatch(payload)
    ElMessage.success(response.message || '批量养号任务已创建')
    const batchId = response.data?.batch_id
    if (batchId) {
      viewMode.value = 'tasks'
      await refreshTaskCenter()
      await openBatch(batchId)
    }
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '创建批量养号任务失败'))
  } finally {
    nurturingBatch.value = false
  }
}

async function refreshWorkbench() {
  loadingBootstrap.value = true
  try {
    const result = await fetchAccountOpsBootstrap()
    accounts.value = result.data.accounts || []
    recentBatches.value = result.data.recent_batches || []
    Object.assign(defaults.publish, createPublishPlan(result.data.defaults?.publish || {}))
    Object.assign(defaults.nurture, createNurturePlan(result.data.defaults?.nurture || {}))
    settings.publishConcurrent = Number(result.data.defaults?.settings?.publish_concurrent || 2)
    settings.nurtureConcurrent = Number(result.data.defaults?.settings?.nurture_concurrent || 2)
    settings.maxImageUploads = Number(result.data.defaults?.settings?.max_image_uploads || 9)
    loadErrorText.value = result.source === 'error' ? (result.message || '批量发布页初始化失败') : ''
    if (!focusedAccountId.value && accounts.value.length) {
      focusAccount(accounts.value[0].id)
    }
  } finally {
    loadingBootstrap.value = false
  }
}

async function refreshTaskCenter() {
  batchLoading.value = true
  try {
    const response = await fetchAccountOpsBatches({ limit: 20, offset: 0, taskType: batchFilterType.value })
    recentBatches.value = response.data || []
    if (activeBatchId.value) {
      await openBatch(activeBatchId.value, { silent: true })
    }
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '刷新任务失败'))
  } finally {
    batchLoading.value = false
  }
}

async function openBatch(batchId, { silent = false } = {}) {
  if (!batchId) return
  try {
    const [statusResponse, detailResponse] = await Promise.all([
      fetchAccountOpsBatchStatus(batchId),
      fetchAccountOpsBatchDetails(batchId),
    ])
    activeBatchId.value = batchId
    activeBatch.value = statusResponse.data || null
    activeBatchDetailRows.value = detailResponse.data || []
  } catch (error) {
    if (!silent) {
      ElMessage.error(normalizeApiErrorMessage(error, '获取批次详情失败'))
    }
  }
}

async function openStepDrawer(row) {
  stepDrawerAccount.value = row
  stepDrawerVisible.value = true
  try {
    const response = await fetchAccountOpsBatchSteps(activeBatchId.value, row.account_id)
    stepRows.value = response.data?.steps || []
    stepSummary.value = response.data?.summary || null
  } catch (error) {
    stepRows.value = []
    stepSummary.value = null
    ElMessage.error(normalizeApiErrorMessage(error, '获取账号步骤失败'))
  }
}

async function pauseActiveBatch() {
  if (!activeBatchId.value) return
  try {
    await ElMessageBox.confirm('确认暂停当前批次吗？正在运行的账号会尽快中断并标记为已暂停。', '暂停批次', { type: 'warning' })
    const response = await pauseAccountOpsBatch(activeBatchId.value)
    ElMessage.success(response.message || '已请求暂停')
    await refreshTaskCenter()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error(normalizeApiErrorMessage(error, '暂停批次失败'))
    }
  }
}

async function retryFailedAccounts() {
  if (!activeBatchId.value) return
  try {
    const response = await retryFailedAccountOpsBatch(activeBatchId.value)
    ElMessage.success(response.message || '补跑任务已创建')
    viewMode.value = 'tasks'
    await refreshTaskCenter()
    const batchId = response.data?.batch_id
    if (batchId) await openBatch(batchId)
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '补跑失败账号失败'))
  }
}

function exportBatchResults() {
  if (!activeBatchDetailRows.value.length) return
  const headers = ['账号', '小红书号', '状态', '当前步骤', '失败原因', '笔记链接', '更新时间']
  const rows = activeBatchDetailRows.value.map(item => [
    item.account_name || '',
    item.xhs_user_id || item.phone || '',
    getTaskStatusMeta(item.status).label,
    item.current_stage || '',
    item.failure_reason || item.message || '',
    item.published_link || '',
    formatDateTime(item.updated_at, 'YYYY-MM-DD HH:mm:ss'),
  ])
  const csv = [headers, ...rows]
    .map(line => line.map(value => `"${String(value || '').replaceAll('"', '""')}"`).join(','))
    .join('\n')
  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `account-ops-${activeBatchId.value}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

function loadSavedPresets() {
  try {
    const parsed = JSON.parse(localStorage.getItem(OPS_FILTER_STORAGE_KEY) || '[]')
    savedFilterPresets.value = Array.isArray(parsed) ? parsed : []
  } catch {
    savedFilterPresets.value = []
  }
}

function consumeIncomingSelection() {
  try {
    const parsed = JSON.parse(localStorage.getItem(OPS_PRESELECTED_STORAGE_KEY) || '[]')
    const normalizedIds = Array.isArray(parsed)
      ? [...new Set(parsed.map(item => Number(item)).filter(item => Number.isFinite(item)))]
      : []
    const focused = Number(localStorage.getItem(OPS_FOCUSED_ACCOUNT_STORAGE_KEY) || 0)
    localStorage.removeItem(OPS_PRESELECTED_STORAGE_KEY)
    localStorage.removeItem(OPS_FOCUSED_ACCOUNT_STORAGE_KEY)
    return {
      ids: normalizedIds,
      focused: Number.isFinite(focused) && focused > 0 ? focused : null,
    }
  } catch {
    localStorage.removeItem(OPS_PRESELECTED_STORAGE_KEY)
    localStorage.removeItem(OPS_FOCUSED_ACCOUNT_STORAGE_KEY)
    return { ids: [], focused: null }
  }
}

function applyIncomingSelection(selection = { ids: [], focused: null }) {
  const availableIds = new Set(accounts.value.map(item => Number(item.id)).filter(item => Number.isFinite(item)))
  const nextIds = (selection.ids || []).filter(item => availableIds.has(Number(item)))
  if (nextIds.length) {
    selectedAccountIds.value = nextIds
  }
  const focusedCandidate = selection.focused && availableIds.has(Number(selection.focused))
    ? Number(selection.focused)
    : (nextIds[0] || null)
  if (focusedCandidate) {
    focusedAccountId.value = focusedCandidate
  }
}

function persistSavedPresets() {
  localStorage.setItem(OPS_FILTER_STORAGE_KEY, JSON.stringify(savedFilterPresets.value.slice(0, 8)))
}

async function saveCurrentFilterPreset() {
  try {
    const { value } = await ElMessageBox.prompt('给当前筛选起个名字，后面可以一键套用。', '保存常用筛选', {
      inputPlaceholder: '例如：苏州可发文 / 高风险离线账号',
      confirmButtonText: '保存',
      cancelButtonText: '取消',
    })
    const name = String(value || '').trim()
    if (!name) return
    savedFilterPresets.value = [
      {
        id: `${Date.now()}`,
        name,
        filters: { ...filters },
      },
      ...savedFilterPresets.value,
    ].slice(0, 8)
    persistSavedPresets()
    ElMessage.success('已保存常用筛选')
  } catch {}
}

function applyFilterPreset(presetId) {
  const preset = savedFilterPresets.value.find(item => item.id === presetId)
  if (!preset) return
  Object.assign(filters, preset.filters || {})
}

function applyQuickFilter(readiness = '') {
  filters.readiness = readiness
}

function resetFilters() {
  Object.assign(filters, { search: '', readiness: 'can_publish', risk: '', status: '', slot: '' })
}

watch(selectedAccountIds, (value) => {
  if (!value.length) {
    focusedAccountId.value = null
    return
  }
  if (!value.includes(focusedAccountId.value)) {
    focusedAccountId.value = value[0]
  }
})

onMounted(async () => {
  loadSavedPresets()
  const incomingSelection = consumeIncomingSelection()
  await refreshWorkbench()
  applyIncomingSelection(incomingSelection)
})
</script>

<style scoped>
.ops-shell {
  display: grid;
  gap: 18px;
  padding-bottom: 28px;
}

.ops-topbar {
  display: flex;
  justify-content: space-between;
  gap: 20px;
  align-items: flex-start;
  padding: 4px 0 2px;
}

.ops-topbar h2 {
  margin: 6px 0 8px;
  font-size: 30px;
  line-height: 1.16;
  color: #0f172a;
}

.ops-topbar p,
.panel-subtitle,
.summary-pill small,
.inspector-card small,
.task-metric-card small,
.step-summary-card small {
  color: #64748b;
}

.ops-kicker {
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #2563eb;
}

.ops-topbar__actions {
  display: flex;
  gap: 12px;
}

.ops-summary-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.summary-pill {
  border-radius: 24px;
  padding: 18px 20px;
  display: grid;
  gap: 6px;
  color: #fff;
}

.summary-pill span,
.summary-pill small {
  color: rgba(255, 255, 255, 0.8);
}

.summary-pill strong {
  font-size: 24px;
  line-height: 1.1;
}

.summary-pill--ink { background: linear-gradient(135deg, #0f172a, #334155); }
.summary-pill--blue { background: linear-gradient(135deg, #2563eb, #3b82f6); }
.summary-pill--violet { background: linear-gradient(135deg, #6d28d9, #8b5cf6); }
.summary-pill--amber { background: linear-gradient(135deg, #b45309, #f59e0b); }

.ops-mode-switcher {
  display: flex;
  gap: 10px;
}

.mode-chip {
  border: 0;
  border-radius: 999px;
  padding: 10px 16px;
  background: #e2e8f0;
  color: #475569;
  font-weight: 600;
  cursor: pointer;
}

.mode-chip.active {
  background: #0f172a;
  color: #fff;
}

.ops-workbench-grid {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr) 360px;
  gap: 18px;
  align-items: start;
}

.ops-panel {
  border-radius: 28px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid rgba(148, 163, 184, 0.18);
  box-shadow: 0 22px 60px rgba(15, 23, 42, 0.08);
  padding: 22px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 18px;
}

.panel-head--sticky {
  position: sticky;
  top: 0;
  z-index: 5;
  background: linear-gradient(180deg, rgba(255,255,255,0.98), rgba(255,255,255,0.92));
  padding-bottom: 14px;
}

.panel-title {
  font-size: 18px;
  font-weight: 700;
  color: #0f172a;
}

.panel-head__actions,
.filter-row,
.inline-number-row,
.inline-toggle-row,
.editor-actions-inline,
.filter-preset-row,
.ops-run-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.filter-stack {
  display: grid;
  gap: 12px;
  margin-bottom: 18px;
}

.preset-chip-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.preset-chip-row--system {
  margin-bottom: 4px;
}

.preset-chip {
  border: 0;
  border-radius: 999px;
  background: #eff6ff;
  color: #2563eb;
  padding: 6px 12px;
  cursor: pointer;
  font-weight: 600;
}

.preset-chip--active {
  background: linear-gradient(135deg, #2563eb, #4f46e5);
  color: #fff;
  box-shadow: 0 10px 18px rgba(37, 99, 235, 0.18);
}

.account-list,
.task-batch-list,
.quick-batch-list {
  display: grid;
  gap: 10px;
  max-height: 980px;
  overflow: auto;
}

.account-row,
.quick-batch-row,
.task-batch-card {
  width: 100%;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 22px;
  background: #fff;
  padding: 14px;
  display: grid;
  gap: 10px;
  text-align: left;
  cursor: pointer;
}

.account-row {
  grid-template-columns: auto auto minmax(0, 1fr) auto;
  align-items: center;
}

.account-row--selected,
.quick-batch-row--active,
.task-batch-card--active {
  border-color: rgba(59, 130, 246, 0.48);
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.12);
}

.account-row--active {
  background: #f8fbff;
}

.account-row__copy,
.table-account-cell,
.focus-account-chip,
.quick-batch-row > div,
.task-batch-card {
  display: grid;
  gap: 4px;
}

.account-row__copy strong,
.table-account-cell strong,
.focus-account-chip strong,
.quick-batch-row strong,
.task-batch-card strong {
  color: #0f172a;
}

.account-row__copy span,
.account-row__copy small,
.table-account-cell span,
.focus-account-chip span,
.quick-batch-row span,
.task-batch-card p,
.task-batch-card small,
.quick-batch-row span {
  color: #64748b;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.account-row__meta {
  display: grid;
  gap: 6px;
  justify-items: end;
}

.editor-section {
  display: grid;
  gap: 16px;
  margin-bottom: 18px;
}

.section-title-row {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: center;
}

.section-title-row strong {
  display: block;
  font-size: 18px;
  color: #0f172a;
  margin-bottom: 4px;
}

.section-title-row span {
  color: #64748b;
}

.publish-editor,
.nurture-editor {
  display: grid;
  gap: 14px;
}

.editor-grid {
  display: grid;
  grid-template-columns: 1.1fr 0.9fr;
  gap: 14px;
}

.editor-grid--two,
.editor-grid--media {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.editor-block {
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 22px;
  padding: 16px;
  display: grid;
  gap: 12px;
  background: rgba(248, 250, 252, 0.65);
}

.editor-block--compose {
  background: linear-gradient(180deg, rgba(239, 246, 255, 0.95), rgba(248, 250, 252, 0.88));
}

.mini-label {
  font-size: 12px;
  font-weight: 700;
  color: #475569;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.cover-stage,
.phone-cover-stage {
  border-radius: 26px;
  min-height: 240px;
  background: #e2e8f0;
  display: grid;
  place-items: center;
  color: #64748b;
  overflow: hidden;
}

.cover-stage.filled,
.phone-cover-stage.filled {
  background: #0f172a;
}

.cover-stage img,
.phone-cover-stage img,
.asset-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.asset-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.asset-thumb {
  border-radius: 18px;
  min-height: 112px;
  background: #e2e8f0;
  position: relative;
  overflow: hidden;
  border: 1px dashed rgba(148, 163, 184, 0.4);
}

.asset-thumb button {
  position: absolute;
  right: 8px;
  bottom: 8px;
  border: 0;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.72);
  color: #fff;
  padding: 4px 8px;
  cursor: pointer;
}

.asset-thumb--upload {
  display: grid;
  place-items: center;
  color: #475569;
  font-weight: 600;
}

.focus-account-chip {
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  padding: 10px 12px;
  border-radius: 18px;
  background: #f8fafc;
}

.override-header {
  display: flex;
  gap: 16px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.override-nurture-collapse :deep(.el-collapse-item__wrap) {
  border-bottom: 0;
}

.phone-preview-card {
  display: grid;
  justify-items: center;
  margin-bottom: 16px;
}

.phone-frame--ops {
  width: 310px;
  min-height: 620px;
  border-radius: 40px;
  border: 10px solid #334155;
  background: linear-gradient(180deg, #ffffff, #f8fafc);
  padding: 18px;
  display: grid;
  align-content: start;
  gap: 16px;
}

.phone-status {
  text-align: center;
  font-weight: 700;
  color: #0f172a;
}

.phone-body-pane {
  display: grid;
  gap: 12px;
}

.phone-body-pane strong {
  font-size: 24px;
  line-height: 1.2;
  color: #0f172a;
}

.phone-body-pane p,
.account-preview-pane span,
.account-preview-pane small {
  color: #475569;
  line-height: 1.6;
}

.phone-topic-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.phone-topic-row span {
  border-radius: 999px;
  background: #eff6ff;
  color: #2563eb;
  padding: 6px 10px;
  font-size: 12px;
  font-weight: 600;
}

.account-preview-pane {
  min-height: 420px;
  display: grid;
  place-items: center;
  gap: 10px;
  text-align: center;
}

.preview-inspector {
  display: grid;
  gap: 10px;
  margin-bottom: 14px;
}

.inspector-card,
.task-metric-card,
.step-summary-card {
  border-radius: 20px;
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.16);
  display: grid;
  gap: 6px;
}

.task-center-grid {
  display: grid;
  grid-template-columns: 340px minmax(0, 1fr);
  gap: 18px;
}

.task-metric-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.task-detail-table :deep(.el-table__cell) {
  vertical-align: top;
}

.settings-drawer-stack,
.settings-group,
.step-timeline {
  display: grid;
  gap: 12px;
}

.settings-group label {
  display: grid;
  gap: 8px;
  color: #0f172a;
}

.step-row {
  border-radius: 18px;
  padding: 14px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: #fff;
}

.step-row__meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}

.step-row.tone-failed {
  border-color: rgba(239, 68, 68, 0.3);
  background: rgba(254, 242, 242, 0.8);
}

.step-row.tone-success {
  border-color: rgba(34, 197, 94, 0.28);
  background: rgba(240, 253, 244, 0.85);
}

.step-row.tone-running {
  border-color: rgba(59, 130, 246, 0.28);
  background: rgba(239, 246, 255, 0.85);
}

@media (max-width: 1480px) {
  .ops-workbench-grid,
  .task-center-grid,
  .ops-summary-row,
  .editor-grid,
  .editor-grid--two,
  .editor-grid--media,
  .task-metric-grid {
    grid-template-columns: 1fr;
  }

  .phone-frame--ops {
    width: 100%;
    max-width: 360px;
  }
}

/* --- redesign v3 account ops board --- */
.ops-shell {
  gap: 20px;
}

.ops-topbar {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) auto;
  gap: 18px;
  align-items: start;
  padding: 28px;
  border-radius: 30px;
  border: 1px solid rgba(148, 163, 184, 0.12);
  background:
    linear-gradient(180deg, rgba(10, 18, 32, 0.9), rgba(12, 21, 36, 0.86)),
    radial-gradient(circle at top right, rgba(121, 169, 255, 0.14), transparent 42%);
  box-shadow: 0 24px 56px rgba(2, 7, 17, 0.24);
}

.ops-kicker {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(121, 169, 255, 0.18);
  background: rgba(121, 169, 255, 0.12);
  color: #dbeafe;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.ops-topbar h2 {
  margin: 12px 0 10px;
  max-width: 780px;
  font-size: clamp(34px, 3vw, 46px);
  line-height: 0.98;
  letter-spacing: -0.06em;
  color: var(--text-primary);
}

.ops-topbar p,
.panel-subtitle,
.summary-pill small,
.inspector-card small,
.task-metric-card small,
.step-summary-card small,
.section-title-row span,
.account-row__copy span,
.account-row__copy small,
.table-account-cell span,
.focus-account-chip span,
.quick-batch-row span,
.task-batch-card p,
.task-batch-card small,
.editor-actions-inline span,
.phone-body-pane p,
.account-preview-pane span,
.account-preview-pane small,
.step-row__meta {
  color: var(--text-secondary);
}

.ops-topbar__actions,
.ops-run-actions {
  align-items: flex-start;
}

.ops-summary-row {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.summary-pill {
  border-radius: 24px;
  padding: 18px 20px;
  border: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(255, 255, 255, 0.04) !important;
  color: var(--text-primary);
  box-shadow: 0 18px 40px rgba(2, 7, 17, 0.16);
}

.summary-pill span,
.summary-pill small {
  color: var(--text-tertiary);
}

.summary-pill strong {
  font-size: 28px;
  line-height: 1;
  letter-spacing: -0.05em;
}

.ops-mode-switcher {
  display: inline-flex;
  width: fit-content;
  gap: 8px;
  padding: 6px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(10, 18, 32, 0.82);
}

.mode-chip {
  background: transparent;
  color: var(--text-tertiary);
}

.mode-chip.active {
  background: rgba(121, 169, 255, 0.16);
  color: #f8fbff;
}

.ops-workbench-grid {
  grid-template-columns: 320px minmax(0, 1fr) 360px;
  gap: 18px;
}

.ops-panel,
.editor-block,
.inspector-card,
.task-metric-card,
.step-summary-card,
.step-row,
.account-row,
.quick-batch-row,
.task-batch-card,
.focus-account-chip,
.cover-stage,
.phone-cover-stage,
.asset-thumb,
.phone-frame--ops,
.account-preview-pane {
  border-color: rgba(148, 163, 184, 0.12);
  background: rgba(255, 255, 255, 0.04);
  color: var(--text-primary);
  box-shadow: none;
}

.ops-panel {
  border-radius: 28px;
  background: linear-gradient(180deg, rgba(10, 18, 32, 0.88), rgba(12, 21, 36, 0.86));
  box-shadow: 0 22px 48px rgba(2, 7, 17, 0.22);
}

.panel-head--sticky {
  top: -8px;
  background: linear-gradient(180deg, rgba(10, 18, 32, 0.98), rgba(10, 18, 32, 0.88));
}

.panel-title,
.section-title-row strong,
.account-row__copy strong,
.table-account-cell strong,
.focus-account-chip strong,
.quick-batch-row strong,
.task-batch-card strong,
.phone-body-pane strong,
.settings-group label {
  color: var(--text-primary);
}

.preset-chip,
.phone-topic-row span {
  background: rgba(121, 169, 255, 0.14);
  color: #dbeafe;
}

.account-row--selected,
.quick-batch-row--active,
.task-batch-card--active,
.account-row--active {
  border-color: rgba(121, 169, 255, 0.2);
  background: rgba(121, 169, 255, 0.12);
  box-shadow: inset 0 0 0 1px rgba(121, 169, 255, 0.12);
}

.account-list,
.task-batch-list,
.quick-batch-list {
  max-height: 880px;
}

.account-row__meta {
  justify-items: end;
}

.editor-block--compose {
  background: linear-gradient(180deg, rgba(20, 30, 48, 0.9), rgba(12, 21, 36, 0.82));
}

.cover-stage,
.phone-cover-stage,
.asset-thumb,
.asset-thumb--upload,
.phone-frame--ops,
.account-preview-pane {
  color: var(--text-tertiary);
}

.asset-thumb button {
  background: rgba(8, 14, 24, 0.82);
}

.focus-account-chip,
.inspector-card,
.task-metric-card,
.step-summary-card {
  background: rgba(255, 255, 255, 0.04);
}

.phone-frame--ops {
  border: 1px solid rgba(148, 163, 184, 0.16);
}

.step-row.tone-failed {
  background: rgba(251, 113, 133, 0.12);
}

.step-row.tone-success {
  background: rgba(52, 211, 153, 0.12);
}

.step-row.tone-running {
  background: rgba(121, 169, 255, 0.12);
}

@media (max-width: 1480px) {
  .ops-topbar,
  .ops-summary-row,
  .ops-workbench-grid,
  .task-center-grid,
  .editor-grid,
  .editor-grid--two,
  .editor-grid--media,
  .task-metric-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* --- redesign v7 editorial white account ops --- */
.ops-shell {
  gap: 18px;
  color: #14171a;
}

.ops-topbar,
.ops-panel,
.summary-pill,
.ops-mode-switcher,
.editor-block,
.inspector-card,
.task-metric-card,
.step-summary-card,
.step-row,
.account-row,
.quick-batch-row,
.task-batch-card,
.focus-account-chip,
.cover-stage,
.phone-cover-stage,
.asset-thumb,
.asset-thumb--upload,
.phone-frame--ops,
.account-preview-pane {
  border-color: rgba(17, 24, 39, 0.06);
  box-shadow: none;
}

.ops-topbar,
.ops-panel {
  border-radius: 28px;
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.035);
}

.ops-topbar {
  padding: 24px;
}

.ops-kicker {
  border-color: rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
  color: #6b7786;
}

.ops-topbar h2,
.panel-title,
.section-title-row strong,
.account-row__copy strong,
.table-account-cell strong,
.focus-account-chip strong,
.quick-batch-row strong,
.task-batch-card strong,
.phone-body-pane strong,
.settings-group label {
  color: #111111;
}

.ops-topbar p,
.panel-subtitle,
.summary-pill small,
.inspector-card small,
.task-metric-card small,
.step-summary-card small,
.section-title-row span,
.account-row__copy span,
.account-row__copy small,
.table-account-cell span,
.focus-account-chip span,
.quick-batch-row span,
.task-batch-card p,
.task-batch-card small,
.editor-actions-inline span,
.phone-body-pane p,
.account-preview-pane span,
.account-preview-pane small,
.step-row__meta {
  color: rgba(15, 23, 42, 0.68);
}

.summary-pill {
  border-radius: 22px;
  background: #fbfbf8 !important;
}

.summary-pill span,
.summary-pill small {
  color: #7a8695;
}

.ops-mode-switcher {
  padding: 6px;
  border-radius: 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
}

.mode-chip {
  color: #6b7786;
}

.mode-chip.active {
  background: rgba(183, 255, 44, 0.24);
  color: #111111;
}

.ops-panel,
.editor-block,
.inspector-card,
.task-metric-card,
.step-summary-card,
.step-row,
.account-row,
.quick-batch-row,
.task-batch-card,
.focus-account-chip,
.cover-stage,
.phone-cover-stage,
.asset-thumb,
.asset-thumb--upload,
.phone-frame--ops,
.account-preview-pane {
  background: #fbfbf8;
}

.panel-head--sticky {
  background: #ffffff;
}

.preset-chip,
.phone-topic-row span {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f3f4f0;
  color: #5f6c7b;
}

.preset-chip--active,
.account-row--selected,
.quick-batch-row--active,
.task-batch-card--active,
.account-row--active {
  border-color: rgba(183, 255, 44, 0.28);
  background: rgba(183, 255, 44, 0.16);
  box-shadow: inset 3px 0 0 #b7ff2c;
}

.editor-block--compose,
.phone-frame--ops,
.account-preview-pane {
  background: #fcfcfa;
}

.asset-thumb button {
  background: rgba(17, 24, 39, 0.82);
}

.step-row.tone-failed {
  background: rgba(178, 85, 95, 0.08);
}

.step-row.tone-success {
  background: rgba(31, 138, 91, 0.08);
}

.step-row.tone-running {
  background: rgba(183, 255, 44, 0.16);
}


/* --- redesign v12 account ops editorial refinement --- */
.account-ops-page .ops-summary-row {
  gap: 10px;
}

.account-ops-page .summary-pill {
  min-height: 126px;
}

.account-ops-page .ops-mode-switcher {
  border-radius: 20px;
}

.account-ops-page .filter-stack {
  padding: 14px 16px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 24px;
  background: #fbfbf8;
}

.account-ops-page .filter-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.account-ops-page .filter-preset-row {
  justify-content: space-between;
}

.account-ops-page .account-row {
  gap: 12px;
}

.account-ops-page .ops-panel--preview {
  position: sticky;
  top: 24px;
  align-self: start;
}

.account-ops-page .account-list {
  max-height: calc(100vh - 340px);
}

.account-ops-page .ops-panel--editor .panel-head__actions :deep(.el-button) {
  min-height: 40px;
}

@media (min-width: 1240px) {
  .account-ops-page .ops-summary-row {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .account-ops-page .ops-workbench-grid {
    grid-template-columns: 290px minmax(0, 1fr) 340px;
  }

  .account-ops-page .editor-grid {
    grid-template-columns: minmax(0, 1fr) minmax(320px, 0.86fr);
  }

  .account-ops-page .editor-grid--two,
  .account-ops-page .editor-grid--media {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (min-width: 1080px) and (max-width: 1239px) {
  .account-ops-page .ops-summary-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .account-ops-page .ops-workbench-grid {
    grid-template-columns: 300px minmax(0, 1fr);
  }

  .account-ops-page .ops-panel--preview {
    grid-column: 1 / -1;
    position: static;
  }

  .account-ops-page .editor-grid,
  .account-ops-page .editor-grid--two,
  .account-ops-page .editor-grid--media {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 1079px) {
  .account-ops-page .filter-row {
    grid-template-columns: 1fr;
  }

  .account-ops-page .filter-preset-row {
    justify-content: flex-start;
  }
}

/* --- redesign v12b account ops layout correction --- */
@media (min-width: 1440px) {
  .account-ops-page .ops-summary-row {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .account-ops-page .ops-workbench-grid {
    grid-template-columns: 290px minmax(0, 1fr) 340px;
  }

  .account-ops-page .editor-grid {
    grid-template-columns: minmax(0, 1fr) minmax(320px, 0.86fr);
  }

  .account-ops-page .editor-grid--two,
  .account-ops-page .editor-grid--media {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .account-ops-page .ops-panel--preview {
    position: sticky;
    top: 24px;
  }
}

@media (min-width: 1100px) and (max-width: 1439px) {
  .account-ops-page .ops-summary-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .account-ops-page .ops-workbench-grid {
    grid-template-columns: 300px minmax(0, 1fr);
  }

  .account-ops-page .ops-panel--preview {
    grid-column: 1 / -1;
    position: static;
  }

  .account-ops-page .editor-grid,
  .account-ops-page .editor-grid--two,
  .account-ops-page .editor-grid--media {
    grid-template-columns: 1fr;
  }
}

</style>
