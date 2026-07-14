<template>
  <div class="content-studio-page">
    <el-alert
      v-if="pageError"
      :title="pageError"
      type="warning"
      :closable="false"
      show-icon
      class="studio-alert"
    />

    <section class="studio-hero">
      <div class="studio-hero__copy">
        <span class="studio-hero__eyebrow">内容运营</span>
        <h2>{{ workspace.project?.name || '内容工坊' }}</h2>
        <p>
          {{ workspace.project
            ? '热点、对标、草稿和发布统一处理。'
            : '先选择项目，再处理热点、对标、草稿和发布。' }}
        </p>
        <div class="studio-hero__pill-row">
          <span class="studio-hero__pill">项目 {{ projects.length }}</span>
          <span class="studio-hero__pill">热点 {{ hotspotBoard.summary.total || workspace.project?.stats?.hotspot_count || 0 }}</span>
          <span class="studio-hero__pill">对标 {{ workspace.references.length }}</span>
          <span class="studio-hero__pill">草稿 {{ workspace.drafts.length }}</span>
        </div>
      </div>

      <div class="studio-hero__side">
        <div class="studio-hero__field">
          <span>当前内容项目</span>
          <el-select
            class="studio-hero__project"
            :model-value="activeProjectId"
            filterable
            placeholder="选择内容项目"
            @change="handleProjectSelect"
          >
            <el-option
              v-for="item in projects"
              :key="item.id"
              :label="projectOptionLabel(item)"
              :value="item.id"
            />
          </el-select>
        </div>

        <div class="studio-hero__actions">
          <el-button type="primary" @click="handlePrimaryFlowAction">{{ primaryFlowAction.label }}</el-button>
          <el-button @click="createProjectDialogVisible = true">新建项目</el-button>
          <el-button :loading="loadingBootstrap || loadingWorkspace" @click="refreshAll">刷新链路</el-button>
        </div>

        <div class="studio-hero__stats">
          <article class="studio-hero__stat">
            <span>内容赛道</span>
            <strong>{{ workspace.project?.track || '未设赛道' }}</strong>
            <small>{{ workspace.project?.target_audience || '待补目标人群' }}</small>
          </article>
          <article class="studio-hero__stat">
            <span>采集状态</span>
            <strong>{{ hotspotBoard.summary.total || 0 }}</strong>
            <small>可继续补全、导入和起稿</small>
          </article>
          <article class="studio-hero__stat">
            <span>草稿库存</span>
            <strong>{{ workspace.drafts.length }}</strong>
            <small>{{ workspace.project?.goal || '待补内容目标' }}</small>
          </article>
        </div>
      </div>
    </section>

    <section v-if="workspace.project" class="studio-flow" aria-label="内容创作流程">
      <button
        v-for="step in studioFlowSteps"
        :key="step.key"
        type="button"
        class="studio-flow__step"
        :class="{
          'studio-flow__step--done': step.done,
          'studio-flow__step--active': activeTab === step.tab
        }"
        @click="activeTab = step.tab"
      >
        <span>{{ step.index }}</span>
        <strong>{{ step.title }}</strong>
        <small>{{ step.description }}</small>
      </button>
    </section>

    <section v-if="workspace.project" class="strategy-board">
      <div class="strategy-board__head">
        <div>
          <span class="strategy-board__eyebrow">笔记策略</span>
          <h3>先定搜索词、人群痛点和点击理由</h3>
          <p>一篇小红书笔记先解决“谁会搜、为什么点、看完做什么”，再去找对标和生成草稿。</p>
        </div>
        <div class="strategy-board__actions">
          <el-button type="primary" @click="handleApplyStrategyToWorkflow">套用到创作链路</el-button>
          <el-button :disabled="!activeProjectId" @click="handleOpenReferenceResearch">找对标</el-button>
        </div>
      </div>

      <div class="strategy-layout">
        <section class="strategy-fields">
          <label class="strategy-field strategy-field--wide">
            <span>搜索关键词</span>
            <el-input v-model="strategyForm.keywordsText" type="textarea" :rows="3" resize="none" placeholder="每行一个：装修避坑 / 上海租房 / 小红书运营" />
          </label>
          <label class="strategy-field">
            <span>目标人群</span>
            <el-input v-model="strategyForm.audience" placeholder="例如：第一次装修的 90 后业主" />
          </label>
          <label class="strategy-field">
            <span>核心痛点</span>
            <el-input v-model="strategyForm.painPoint" placeholder="例如：怕踩坑、预算失控、看不懂报价" />
          </label>
          <label class="strategy-field">
            <span>使用场景</span>
            <el-input v-model="strategyForm.scene" placeholder="例如：收藏后按清单检查 / 私信领取资料" />
          </label>
          <label class="strategy-field">
            <span>点击承诺</span>
            <el-input v-model="strategyForm.promise" placeholder="例如：3 分钟看懂避坑清单" />
          </label>
          <label class="strategy-field">
            <span>封面钩子</span>
            <el-input v-model="strategyForm.coverHook" placeholder="例如：别再这样装！预算多花 30%" />
          </label>
          <label class="strategy-field">
            <span>正文结构</span>
            <el-select v-model="strategyForm.structure" placeholder="正文结构">
              <el-option label="痛点 - 原因 - 方法 - 行动" value="痛点-原因-方法-行动" />
              <el-option label="误区 - 对比 - 清单 - 收藏" value="误区-对比-清单-收藏" />
              <el-option label="场景 - 步骤 - 案例 - 私信" value="场景-步骤-案例-私信" />
              <el-option label="结论 - 证据 - 细节 - 评论" value="结论-证据-细节-评论" />
            </el-select>
          </label>
        </section>

        <aside class="strategy-aside">
          <div class="strategy-checklist">
            <div class="strategy-checklist__title">对标筛选</div>
            <label v-for="item in strategyChecklistOptions" :key="item.key" class="strategy-checkline">
              <input v-model="strategyForm.referenceFilters" type="checkbox" :value="item.key" />
              <span>{{ item.label }}</span>
            </label>
          </div>
          <div class="strategy-output">
            <div class="strategy-checklist__title">生成约束</div>
            <p>{{ strategyBriefSummary }}</p>
            <div class="analysis-pill-row">
              <span v-for="item in strategyBriefTags" :key="`strategy-tag-${item}`" class="analysis-pill">{{ item }}</span>
            </div>
          </div>
        </aside>
      </div>
    </section>

    <section class="studio-toolbar">
      <div class="studio-toolbar__left">
        <span class="studio-toolbar__section">
          {{ workspace.project ? '当前项目状态' : '内容链路待初始化' }}
        </span>
      </div>

      <div v-if="workspace.project" class="studio-toolbar__meta">
        <span>{{ workspace.project.track || '未设赛道' }}</span>
        <span v-if="workspace.project.target_audience">{{ workspace.project.target_audience }}</span>
        <span v-if="workspace.project.goal">{{ workspace.project.goal }}</span>
        <span>热点 {{ hotspotBoard.summary.total || workspace.project.stats?.hotspot_count || 0 }}</span>
        <span>对标 {{ workspace.references.length }}</span>
        <span>草稿 {{ workspace.drafts.length }}</span>
      </div>

      <div v-else class="studio-toolbar__empty">
        先选择或新建内容项目，再开始采集、对标和草稿生成。
      </div>
    </section>

    <div class="studio-grid" :class="{ 'studio-grid--hotspots': activeTab === 'hotspots' }">
      <section class="studio-main">
        <el-tabs v-model="activeTab" class="studio-tabs">
          <el-tab-pane label="热点池" name="hotspots">
            <div class="hotspot-shell">
              <section class="hotspot-commandbar">
                <div class="hotspot-commandbar__actions">
                  <el-button type="primary" :loading="harvestingHotspots" :disabled="!activeProjectId" @click="handleHarvestHotspots">开始采集</el-button>
                  <el-button :loading="hydratingHotspots" :disabled="!activeProjectId" @click="handleHydrateHotspots">补全{{ selectedHotspotIds.length ? '选中' : '最近' }}</el-button>
                  <el-button :loading="importingHotspots" :disabled="!selectedHotspotIds.length" @click="handleImportHotspots">导入对标</el-button>
                  <el-button :loading="loadingHotspots" :disabled="!activeProjectId" @click="loadHotspots(activeProjectId)">刷新列表</el-button>
                  <el-button type="primary" plain :loading="generatingHotspotDrafts" :disabled="!activeProjectId || !hasUsableHotspots" @click="handleGenerateDraftsFromHotspots">{{ hotspotDraftButtonLabel }}</el-button>
                </div>
                <div class="hotspot-commandbar__toggles">
                  <button type="button" class="text-button" @click="showHarvestSettings = !showHarvestSettings">
                    {{ showHarvestSettings ? '收起采集设置' : '采集设置' }}
                  </button>
                  <button type="button" class="text-button" @click="showAutoSettings = !showAutoSettings">
                    {{ showAutoSettings ? '收起自动任务' : '自动任务' }}
                  </button>
                </div>
              </section>

              <section v-if="showHarvestSettings || showAutoSettings" class="hotspot-settings-grid">
                <section v-if="showHarvestSettings" class="hotspot-section hotspot-section--primary">
                  <div class="hotspot-section__head">
                    <div>
                      <div class="panel-title">采集设置</div>
                    </div>
                  </div>

                  <label class="hotspot-field">
                    <span>关键词</span>
                    <el-input v-model="hotspotForm.keywordsText" type="textarea" :rows="4" resize="none" placeholder="每行一个：副业 / 小红书运营 / 装修避坑" />
                  </label>

                  <label class="hotspot-field">
                    <span>频道</span>
                    <el-input v-model="hotspotForm.channelsText" type="textarea" :rows="3" resize="none" placeholder="默认 homefeed_recommend；也可写频道名" />
                  </label>

                  <div class="hotspot-two-col">
                    <label class="hotspot-field">
                      <span>关键词条数</span>
                      <el-input-number v-model="hotspotForm.keywordLimit" :min="1" :max="20" controls-position="right" />
                    </label>
                    <label class="hotspot-field">
                      <span>推荐流条数</span>
                      <el-input-number v-model="hotspotForm.channelLimit" :min="1" :max="20" controls-position="right" />
                    </label>
                  </div>

                  <div class="hotspot-two-col">
                    <label class="hotspot-field">
                      <span>搜索排序</span>
                      <el-select v-model="hotspotForm.sortTypeChoice" placeholder="搜索排序">
                        <el-option label="最多点赞" :value="2" />
                        <el-option label="综合排序" :value="0" />
                        <el-option label="最新发布" :value="1" />
                        <el-option label="最多评论" :value="3" />
                        <el-option label="最多收藏" :value="4" />
                      </el-select>
                    </label>
                    <label class="hotspot-field">
                      <span>时间范围</span>
                      <el-select v-model="hotspotForm.noteTime" placeholder="时间范围">
                        <el-option label="不限" :value="0" />
                        <el-option label="一天内" :value="1" />
                        <el-option label="一周内" :value="2" />
                        <el-option label="半年内" :value="3" />
                      </el-select>
                    </label>
                  </div>

                  <div class="hotspot-checkline hotspot-checkline--stack">
                    <el-checkbox v-model="hotspotForm.forceDetail">采集时自动补全详情</el-checkbox>
                    <span>关闭时先快速找候选；开启后会同时补抓正文、附图、点赞、收藏、评论。</span>
                  </div>
                </section>

                <section v-if="showAutoSettings" class="hotspot-section">
                  <div class="hotspot-section__head">
                    <div class="panel-title">自动任务</div>
                    <el-switch v-model="autoHotspotForm.enabled" />
                  </div>

                  <div class="hotspot-two-col">
                    <label class="hotspot-field">
                      <span>小时</span>
                      <el-input-number v-model="autoHotspotForm.dailyHour" :min="0" :max="23" controls-position="right" />
                    </label>
                    <label class="hotspot-field">
                      <span>分钟</span>
                      <el-input-number v-model="autoHotspotForm.dailyMinute" :min="0" :max="59" controls-position="right" />
                    </label>
                  </div>
                  <div class="hotspot-two-col">
                    <label class="hotspot-field">
                      <span>取前几条</span>
                      <el-input-number v-model="autoHotspotForm.topHotspots" :min="1" :max="10" controls-position="right" />
                    </label>
                    <label class="hotspot-field">
                      <span>草稿数量</span>
                      <el-input-number v-model="autoHotspotForm.variantCount" :min="1" :max="5" controls-position="right" />
                    </label>
                  </div>
                  <label class="hotspot-field">
                    <span>目标字数</span>
                    <el-input-number v-model="autoHotspotForm.wordLimit" :min="80" :max="1200" controls-position="right" />
                  </label>
                  <div class="hotspot-checkline hotspot-checkline--stack">
                    <el-checkbox v-model="autoHotspotForm.strictMode">严格模式生成草稿</el-checkbox>
                  </div>
                  <div class="hotspot-action-stack hotspot-action-stack--inline">
                    <el-button :loading="savingAutoHotspotConfig" :disabled="!activeProjectId" @click="handleSaveAutoHotspotConfig">保存自动配置</el-button>
                    <el-button type="primary" plain :loading="runningAutoHotspotPipeline" :disabled="!activeProjectId" @click="handleRunAutoHotspotPipeline">立即跑一轮</el-button>
                  </div>
                  <div class="hotspot-run-card">
                    <span>{{ autoRunStatusMeta(workspace.project?.strategy_config?.auto_hotspot?.last_run_status).label }}</span>
                    <small>每天 {{ String(autoHotspotForm.dailyHour).padStart(2, '0') }}:{{ String(autoHotspotForm.dailyMinute).padStart(2, '0') }} · 最近 {{ formatTime(workspace.project?.strategy_config?.auto_hotspot?.last_run_at) }}</small>
                  </div>
                </section>
              </section>

              <div class="hotspot-workbench">
                <section class="hotspot-feed-panel">
                  <div class="hotspot-feed-head">
                    <div>
                      <div class="panel-title">热点列表</div>
                      <p>点一篇看详情，勾选后批量导入或生成草稿。</p>
                    </div>
                  </div>

                  <div class="hotspot-summary-strip">
                    <span><b>{{ hotspotBoard.summary.total || 0 }}</b> 条热点</span>
                    <span><b>{{ hotspotCompleteCount }}</b> 条完整</span>
                    <span><b>{{ selectedHotspotIds.length }}</b> 条已选</span>
                    <span><b>{{ hotspotBoard.summary.imported || 0 }}</b> 条已导入</span>
                    <span>登录态：{{ hotspotBoard.lastAuth.cookie_source || '待采集' }}</span>
                  </div>

                  <div class="hotspot-feed-grid-clean">
                    <article
                      v-for="item in hotspotBoard.items"
                      :key="item.id"
                      class="hotspot-note-card hotspot-note-card--clean"
                      :class="{ 'hotspot-note-card--active': activeHotspotId === item.id }"
                      @click="handleActiveHotspot(item.id)"
                    >
                      <div class="hotspot-note-card__media" :class="{ 'hotspot-note-card__media--empty': !hotspotPrimaryImage(item) }">
                        <img
                          v-if="hotspotPrimaryImage(item)"
                          :src="hotspotImageSrc(hotspotPrimaryImage(item))"
                          referrerpolicy="no-referrer"
                          alt="热点封面"
                          @error="handleHotspotAssetError($event, hotspotPrimaryImage(item))"
                        />
                        <span v-else>暂无封面</span>
                        <div class="hotspot-note-card__overlay">
                          <label class="reference-select hotspot-note-card__select" @click.stop>
                            <input :checked="selectedHotspotIds.includes(item.id)" type="checkbox" @change="toggleHotspotSelection(item.id)" />
                            <span>选中</span>
                          </label>
                          <el-tag size="small" :type="hotspotCompletenessMeta(item).type">{{ hotspotCompletenessMeta(item).label }}</el-tag>
                        </div>
                        <span v-if="hotspotImageList(item).length > 1" class="hotspot-note-card__image-count">{{ hotspotImageList(item).length }} 图</span>
                      </div>

                      <div class="hotspot-note-card__content">
                        <div class="hotspot-note-card__author">
                          <div class="hotspot-note-card__avatar">
                            <img
                              v-if="hotspotAuthorAvatar(item)"
                              :src="hotspotImageSrc(hotspotAuthorAvatar(item))"
                              referrerpolicy="no-referrer"
                              alt="作者头像"
                              @error="handleHotspotAssetError($event, hotspotAuthorAvatar(item))"
                            />
                            <span v-else>{{ hotspotAuthorInitial(item) }}</span>
                          </div>
                          <div class="hotspot-note-card__author-meta">
                            <strong>{{ item.author_name || '未知作者' }}</strong>
                            <small>{{ hotspotNoteTypeLabel(item) }} · {{ formatTime(item.published_at || item.updated_at) }}</small>
                          </div>
                        </div>

                        <strong class="hotspot-note-card__title">{{ item.title || '未命名热点' }}</strong>
                        <p class="hotspot-note-card__desc">{{ hotspotBodySummary(item) }}</p>

                        <div v-if="hotspotExtraImages(item).length" class="hotspot-note-card__thumbs hotspot-note-card__thumbs--compact">
                          <div v-for="(url, index) in hotspotExtraImages(item).slice(0, 3)" :key="`${item.id}-thumb-${index}`" class="hotspot-note-card__thumb">
                            <img
                              :src="hotspotImageSrc(url)"
                              referrerpolicy="no-referrer"
                              alt="附图缩略图"
                              @error="handleHotspotAssetError($event, url)"
                            />
                          </div>
                        </div>

                        <div class="hotspot-note-card__metrics hotspot-note-card__metrics--compact">
                          <span class="hotspot-metric"><i>❤</i><b>{{ formatMetricCount(hotspotMetric(item, 'liked_count')) }}</b></span>
                          <span class="hotspot-metric"><i>★</i><b>{{ formatMetricCount(hotspotMetric(item, 'collected_count')) }}</b></span>
                          <span class="hotspot-metric"><i>💬</i><b>{{ formatMetricCount(hotspotMetric(item, 'comment_count')) }}</b></span>
                        </div>
                      </div>
                    </article>
                    <el-empty v-if="!hotspotBoard.items.length && !loadingHotspots" description="先跑一次热点采集" :image-size="72" />
                  </div>
                </section>

                <aside class="hotspot-inspector-panel">
                  <div class="hotspot-inspector-panel__head">
                    <div>
                      <div class="panel-title">当前详情</div>
                      <div class="panel-subtitle">右边只看一篇，决定值不值得导入。</div>
                    </div>
                    <el-tag v-if="activeHotspot" size="small" :type="hotspotCompletenessMeta(activeHotspot).type">{{ hotspotCompletenessMeta(activeHotspot).label }}</el-tag>
                  </div>

                  <template v-if="activeHotspot">
                    <div class="hotspot-detail-cover hotspot-detail-cover--panel" :class="{ 'hotspot-detail-cover--empty': !hotspotPrimaryImage(activeHotspot) }">
                      <img
                        v-if="hotspotPrimaryImage(activeHotspot)"
                        :src="hotspotImageSrc(hotspotPrimaryImage(activeHotspot))"
                        referrerpolicy="no-referrer"
                        alt="当前热点封面"
                        @error="handleHotspotAssetError($event, hotspotPrimaryImage(activeHotspot))"
                      />
                      <span v-else>封面未抓到</span>
                    </div>

                    <div class="hotspot-detail-copy hotspot-detail-copy--panel">
                      <div class="hotspot-detail-author hotspot-detail-author--panel">
                        <div class="hotspot-note-card__avatar">
                          <img
                            v-if="hotspotAuthorAvatar(activeHotspot)"
                            :src="hotspotImageSrc(hotspotAuthorAvatar(activeHotspot))"
                            referrerpolicy="no-referrer"
                            alt="作者头像"
                            @error="handleHotspotAssetError($event, hotspotAuthorAvatar(activeHotspot))"
                          />
                          <span v-else>{{ hotspotAuthorInitial(activeHotspot) }}</span>
                        </div>
                        <div>
                          <strong>{{ activeHotspot.author_name || '未知作者' }}</strong>
                          <small>{{ hotspotNoteTypeLabel(activeHotspot) }} · {{ formatTime(activeHotspot.published_at || activeHotspot.updated_at) }}</small>
                        </div>
                      </div>

                      <h4>{{ activeHotspot.title || '未命名热点' }}</h4>
                      <div class="hotspot-note-card__metrics hotspot-note-card__metrics--detail">
                        <span class="hotspot-metric"><i>❤</i><b>{{ formatMetricCount(hotspotMetric(activeHotspot, 'liked_count')) }}</b><small>点赞</small></span>
                        <span class="hotspot-metric"><i>★</i><b>{{ formatMetricCount(hotspotMetric(activeHotspot, 'collected_count')) }}</b><small>收藏</small></span>
                        <span class="hotspot-metric"><i>💬</i><b>{{ formatMetricCount(hotspotMetric(activeHotspot, 'comment_count')) }}</b><small>评论</small></span>
                        <span class="hotspot-metric hotspot-metric--heat"><i>⚡</i><b>{{ formatMetricCount(activeHotspot.heat_score || 0) }}</b><small>热度</small></span>
                      </div>

                      <div class="reference-tags" v-if="(activeHotspot.tags || []).length">
                        <span v-for="tag in activeHotspot.tags || []" :key="`active-${activeHotspot.id}-${tag}`">#{{ tag }}</span>
                      </div>

                      <p class="hotspot-detail-body">{{ hotspotBodyDisplay(activeHotspot) }}</p>

                      <div class="hotspot-detail-gallery" v-if="hotspotImageList(activeHotspot).length > 1">
                        <button v-for="(url, index) in hotspotImageList(activeHotspot).slice(1, 7)" :key="`detail-image-${activeHotspot.id}-${index}`" type="button">
                          <img
                            :src="hotspotImageSrc(url)"
                            referrerpolicy="no-referrer"
                            :alt="`详情图 ${index + 1}`"
                            @error="handleHotspotAssetError($event, url)"
                          />
                        </button>
                      </div>

                      <div v-if="hotspotComments(activeHotspot).length" class="hotspot-detail-comments">
                        <div class="hotspot-detail-comments__title">热评</div>
                        <div v-for="comment in hotspotComments(activeHotspot)" :key="`${activeHotspot.id}-${comment.id || comment.content}`" class="hotspot-detail-comment">
                          <div class="hotspot-detail-comment__avatar">
                            <img
                              v-if="comment.user_avatar_url"
                              :src="hotspotImageSrc(comment.user_avatar_url)"
                              referrerpolicy="no-referrer"
                              alt="评论头像"
                              @error="handleHotspotAssetError($event, comment.user_avatar_url)"
                            />
                            <span v-else>{{ String(comment.user_name || '评').slice(0, 1) }}</span>
                          </div>
                          <div class="hotspot-detail-comment__body">
                            <div>
                              <strong>{{ comment.user_name || '热评用户' }}</strong>
                              <small v-if="Number(comment.like_count || 0)">{{ formatMetricCount(comment.like_count) }} 赞</small>
                            </div>
                            <p>{{ comment.content }}</p>
                          </div>
                        </div>
                      </div>

                      <div class="inline-actions inline-actions--tight hotspot-detail-actions">
                        <el-button size="small" :disabled="activeHotspot.status === 'imported'" @click="handleImportSingleHotspot(activeHotspot.id)">导入这篇</el-button>
                        <el-button size="small" :loading="hydratingHotspots" @click="handleHydrateSingleHotspot(activeHotspot.id)">重新补全</el-button>
                        <a class="link-button" :href="activeHotspot.source_url" target="_blank" rel="noopener noreferrer">打开原文</a>
                      </div>
                    </div>
                  </template>

                  <el-empty v-else description="先选一篇热点" :image-size="72" />
                </aside>
              </div>
            </div>
          </el-tab-pane>

          <el-tab-pane label="对标库" name="references">
            <div class="reference-workspace">
              <section class="reference-main">
                <header class="reference-header">
                  <div>
                    <h2 class="reference-title">对标库</h2>
                    <p class="reference-subtitle">{{ activeProjectName ? `当前项目：${activeProjectName}` : '这里先选素材，再做分析。' }}</p>
                  </div>
                  <div class="reference-summary">
                    <span>对标 {{ workspace.references.length }}</span>
                    <span>已选 {{ selectedReferenceIds.length }}</span>
                    <span>图像分析 {{ workspace.coverAnalyses.length }}</span>
                  </div>
                </header>

                <div v-if="latestAggregateAnalysis" class="reference-insight-bar">
                  <div class="reference-insight">
                    <strong>共性爆点</strong>
                    <span>{{ (latestAggregateAnalysis.analysis?.common_patterns || []).join(' · ') || '暂无' }}</span>
                  </div>
                  <div class="reference-insight">
                    <strong>创新建议</strong>
                    <span>{{ (latestAggregateAnalysis.analysis?.innovation_recommendations || []).join(' · ') || '暂无' }}</span>
                  </div>
                </div>

                <section class="reference-stream">
                  <article v-for="item in workspace.references" :key="item.id" class="reference-row">
                    <label class="reference-row__select">
                      <input :checked="selectedReferenceIds.includes(item.id)" type="checkbox" @change="toggleReferenceSelection(item.id)" />
                    </label>

                    <div class="reference-row__cover" :class="{ 'reference-row__cover--empty': !item.cover_image_url }">
                      <img v-if="item.cover_image_url" :src="hotspotImageSrc(item.cover_image_url)" referrerpolicy="no-referrer" alt="封面" />
                      <span v-else>无封面</span>
                    </div>

                    <div class="reference-row__content">
                      <div class="reference-row__top">
                        <strong>{{ item.title || '未命名对标' }}</strong>
                        <div class="reference-row__badges">
                          <el-tag size="small" :type="item.fetch_status === 'fetched' ? 'success' : 'warning'">
                            {{ item.fetch_status === 'fetched' ? '已解析' : '待补全' }}
                          </el-tag>
                          <span>{{ item.author_name || '未知作者' }}</span>
                        </div>
                      </div>

                      <p class="reference-row__body">{{ truncateText(item.body_text || item.fetch_error || '暂无正文', 160) }}</p>

                      <div class="reference-row__meta">
                        <div class="reference-tags">
                          <span v-for="tag in item.tags || []" :key="`${item.id}-${tag}`">#{{ tag }}</span>
                        </div>
                        <a class="link-button" :href="item.source_url" target="_blank" rel="noopener noreferrer">查看原链接</a>
                      </div>

                      <div v-if="analysisByReferenceId(item.id)" class="reference-row__analysis">
                        <span>钩子：{{ analysisByReferenceId(item.id).analysis?.hook_type || '未识别' }}</span>
                        <span>信任：{{ analysisByReferenceId(item.id).analysis?.trust_signal || '未识别' }}</span>
                        <p>{{ analysisByReferenceId(item.id).summary || '已生成分析摘要。' }}</p>
                      </div>
                    </div>

                    <div class="reference-row__actions">
                      <el-button size="small" :loading="analyzingReferenceId === item.id" @click="handleAnalyzeReference(item.id)">分析</el-button>
                    </div>
                  </article>
                  <el-empty v-if="!workspace.references.length && !loadingWorkspace" description="先导入几篇对标笔记" :image-size="72" />
                </section>
              </section>

              <aside class="reference-sidebar">
                <section class="panel-card reference-sidecard">
                  <div class="reference-sidecard__head">
                    <div class="panel-title">导入对标</div>
                    <el-button size="small" text :disabled="!selectedReferenceIds.length" :loading="aggregatingAnalysis" @click="handleAggregateAnalysis">批量分析</el-button>
                  </div>
                  <el-input
                    v-model="referenceImportText"
                    type="textarea"
                    :rows="5"
                    resize="none"
                    placeholder="粘贴小红书链接，每行一条"
                  />
                  <el-button type="primary" :loading="importingReferences" :disabled="!activeProjectId" @click="handleImportReferences">导入</el-button>
                </section>

                <section class="panel-card reference-sidecard">
                  <div class="reference-sidecard__head">
                    <div class="panel-title">抓爆款入库</div>
                    <el-button size="small" text :loading="harvestingReferences" :disabled="!activeProjectId" @click="handleHarvestReferences">一键抓取</el-button>
                  </div>
                  <div class="cover-form-grid">
                    <el-input v-model="referenceHarvestForm.keywordsText" type="textarea" :rows="3" resize="none" placeholder="关键词，每行一个" />
                    <el-input v-model="referenceHarvestForm.channelsText" type="textarea" :rows="2" resize="none" placeholder="频道，每行一个，默认推荐流" />
                    <el-input-number v-model="referenceHarvestForm.keywordLimit" :min="1" :max="20" />
                    <el-input-number v-model="referenceHarvestForm.channelLimit" :min="1" :max="20" />
                    <el-select v-model="referenceHarvestForm.sortTypeChoice" placeholder="搜索排序">
                      <el-option label="最多点赞" :value="2" />
                      <el-option label="综合排序" :value="0" />
                      <el-option label="最新发布" :value="1" />
                      <el-option label="最多评论" :value="3" />
                      <el-option label="最多收藏" :value="4" />
                    </el-select>
                    <el-select v-model="referenceHarvestForm.noteTime" placeholder="时间范围">
                      <el-option label="不限" :value="0" />
                      <el-option label="一天内" :value="1" />
                      <el-option label="一周内" :value="2" />
                      <el-option label="半年内" :value="3" />
                    </el-select>
                    <el-input-number v-model="referenceHarvestForm.importTopN" :min="1" :max="30" />
                  </div>
                  <div class="hotspot-checkline hotspot-checkline--stack">
                    <el-checkbox v-model="referenceHarvestForm.forceDetail">自动补全详情</el-checkbox>
                    <span>入库前会补正文、图片和评论；开启后候选列表也同步补全。</span>
                  </div>
                  <div class="inline-actions">
                    <el-button :loading="loadingHotspots" :disabled="!activeProjectId" @click="loadHotspots(activeProjectId)">先看热点池</el-button>
                  </div>
                </section>

                <section class="panel-card reference-sidecard">
                  <div class="reference-sidecard__head">
                    <div class="panel-title">参考图拆词</div>
                  </div>
                  <div class="cover-form-grid">
                    <input class="file-input" type="file" accept="image/*" @change="handleReferenceImageSelected" />
                    <el-select v-model="referenceImageForm.mode" placeholder="分析模式">
                      <el-option label="灵感借鉴" value="inspired" />
                      <el-option label="结构复刻" value="recreate" />
                      <el-option label="商业迁移" value="commercial" />
                      <el-option label="布局迁移" value="transfer" />
                    </el-select>
                    <el-input v-model="referenceImageForm.notes" placeholder="补充说明" />
                    <el-input v-model="referenceImageForm.focusText" type="textarea" :rows="2" resize="none" placeholder="重点关注项，每行一条" />
                  </div>
                  <div class="inline-actions">
                    <el-button type="primary" :loading="analyzingReferenceImage" :disabled="!referenceImageFile" @click="handleAnalyzeReferenceImage">上传并分析</el-button>
                    <span v-if="referenceImageFile" class="panel-subtitle">已选：{{ referenceImageFile.name }}</span>
                  </div>
                </section>

                <section class="panel-card reference-sidecard">
                  <div class="reference-sidecard__head">
                    <div class="panel-title">最近参考图分析</div>
                  </div>
                  <div class="topic-list topic-list--compact">
                    <div v-for="item in workspace.coverAnalyses" :key="`cover-analysis-${item.id}`" class="topic-row topic-row--stack">
                      <div>
                        <strong>{{ item.analysis?.summary || '参考图拆词' }}</strong>
                        <small>{{ item.mode }} · {{ item.analysis?.subject?.type || '未识别主体' }}</small>
                      </div>
                      <span>{{ item.analysis?.composition?.layout || '未识别构图' }}</span>
                    </div>
                  </div>
                  <el-empty v-if="!workspace.coverAnalyses.length && !loadingWorkspace" description="先上传一张参考图试试" :image-size="56" />
                </section>
              </aside>
            </div>
          </el-tab-pane>

          <el-tab-pane label="创作台" name="create">
            <div class="workspace-shell workspace-shell--create">
              <section class="workspace-primary workspace-primary--stack">
                <div class="workspace-header">
                  <div>
                    <div class="workspace-title">创作台</div>
                    <div class="workspace-subtitle">人设、简报、草稿放在一条链路里。</div>
                  </div>
                  <div class="analysis-pill-row">
                    <span class="analysis-pill">人设 {{ workspace.personas.length }}</span>
                    <span class="analysis-pill">简报 {{ workspace.briefs.length }}</span>
                    <span class="analysis-pill">草稿 {{ workspace.drafts.length }}</span>
                  </div>
                </div>

                <div class="create-stage-grid">
                  <section class="panel-card create-stage">
                    <div class="workspace-section-head">
                      <div>
                        <div class="panel-title">1. 提取人设</div>
                        <div class="panel-subtitle">从选中的对标里提取口吻。</div>
                      </div>
                    </div>
                    <el-input v-model="personaExtractName" placeholder="可选：给这个人设起个名字" />
                    <div class="inline-actions">
                      <el-button :disabled="!canUseReferenceSelection" :loading="extractingPersona" @click="handleExtractPersona(false)">保存为项目人设</el-button>
                      <el-button :disabled="!canUseReferenceSelection" :loading="extractingPersona" @click="handleExtractPersona(true)">保存为共享人设</el-button>
                      <span class="panel-subtitle">{{ referenceSelectionHint }}</span>
                    </div>
                    <div class="persona-list persona-list--workspace">
                      <button
                        v-for="persona in workspace.personas"
                        :key="persona.id"
                        class="persona-chip"
                        :class="{ 'persona-chip--active': selectedPersonaId === persona.id }"
                        @click="selectedPersonaId = persona.id"
                      >
                        <strong>{{ persona.name }}</strong>
                        <span>{{ persona.tone }}</span>
                      </button>
                    </div>
                  </section>

                  <section class="panel-card create-stage">
                    <div class="workspace-section-head">
                      <div>
                        <div class="panel-title">2. 生成简报</div>
                        <div class="panel-subtitle">先把人群、痛点、点击理由和正文结构写清楚。</div>
                      </div>
                      <el-button size="small" plain @click="handleApplyStrategyToWorkflow">套用策略板</el-button>
                    </div>
                    <div class="strategy-mini">
                      <strong>{{ strategyBriefSummary }}</strong>
                      <span>对标筛选：{{ activeReferenceFilterLabels }}</span>
                    </div>
                    <div class="form-grid">
                      <el-input v-model="briefForm.name" placeholder="简报名称（可选）" />
                      <el-input v-model="briefForm.topic" placeholder="本次选题" />
                      <el-input v-model="briefForm.goal" placeholder="目标，如涨粉/转化" />
                      <el-input v-model="briefForm.audience" placeholder="目标人群" />
                      <el-select v-model="briefForm.contentType" placeholder="内容类型">
                        <el-option label="清单" value="清单" />
                        <el-option label="避坑" value="避坑" />
                        <el-option label="对比" value="对比" />
                        <el-option label="经验" value="经验" />
                      </el-select>
                      <el-input v-model="briefForm.tone" placeholder="语气偏好" />
                      <el-input v-model="briefForm.innovationStrategy" placeholder="创新策略" />
                      <el-input v-model="briefForm.ctaStyle" placeholder="CTA，如收藏/评论/私信" />
                      <el-input v-model="briefForm.evidenceStyle" placeholder="证据方式，如经验/案例/步骤" />
                      <el-input v-model="briefForm.mustIncludeText" type="textarea" :rows="3" resize="none" placeholder="必须包含的要点，每行一条" />
                      <el-input v-model="briefForm.mustAvoidText" type="textarea" :rows="3" resize="none" placeholder="必须避免的内容，每行一条" />
                    </div>
                    <div class="inline-actions">
                      <el-button type="primary" :disabled="!canGenerateBrief" :loading="generatingBrief" @click="handleGenerateBrief">生成简报</el-button>
                      <el-button :disabled="!workspace.references.length" @click="handleAutoSelectReferences">自动选对标</el-button>
                      <span class="panel-subtitle">{{ referenceSelectionHint }}</span>
                    </div>

                    <div v-if="activeBrief" class="brief-preview">
                      <div class="brief-preview__head">
                        <strong>{{ activeBrief.name }}</strong>
                        <small>{{ activeBrief.brief?.topic }}</small>
                      </div>
                      <p>{{ activeBrief.brief?.innovation_strategy || '已生成创新简报。' }}</p>
                      <div class="analysis-pill-row">
                        <span class="analysis-pill">目标：{{ activeBrief.brief?.goal || '未设置' }}</span>
                        <span class="analysis-pill">人群：{{ activeBrief.brief?.audience || '未设置' }}</span>
                        <span class="analysis-pill">字数：{{ activeBrief.brief?.length_target || 300 }}</span>
                      </div>
                    </div>
                  </section>
                </div>

                <section class="panel-card create-stage create-stage--drafts">
                  <div class="workspace-section-head">
                    <div>
                      <div class="panel-title">3. 草稿工位</div>
                      <div class="panel-subtitle">先生成草稿，再到发布页继续编辑和派发。</div>
                    </div>
                    <div class="draft-settings draft-settings--workspace">
                      <el-input-number v-model="generationForm.variantCount" :min="1" :max="5" />
                      <el-input-number v-model="generationForm.wordLimit" :min="80" :max="1200" :step="20" />
                      <el-switch v-model="generationForm.strictMode" active-text="严谨模式" inactive-text="创意模式" />
                    </div>
                  </div>
                  <div class="inline-actions">
                    <el-button type="primary" :disabled="!selectedBriefId" :loading="generatingDrafts" @click="handleGenerateDrafts">生成草稿</el-button>
                  </div>
                  <div class="draft-card-grid draft-card-grid--workspace">
                    <article
                      v-for="item in workspace.drafts"
                      :key="item.id"
                      class="draft-card"
                      :class="{ 'draft-card--active': selectedDraftId === item.id }"
                      @click="handleDraftSelect(item.id)"
                    >
                      <div class="draft-card__head">
                        <strong>{{ item.title || '未命名草稿' }}</strong>
                        <el-tag size="small" :type="draftStatusMeta(item.status).type">{{ draftStatusMeta(item.status).label }}</el-tag>
                      </div>
                      <p>{{ truncateText(item.body_text, 120) }}</p>
                      <div class="draft-card__meta">
                        <span>版本 {{ item.version_no }}</span>
                        <span>{{ formatTime(item.updated_at) }}</span>
                      </div>
                    </article>
                  </div>
                  <el-empty v-if="!workspace.drafts.length && !loadingWorkspace" description="先生成几版草稿" :image-size="72">
                    <el-button type="primary" plain @click="handlePrimaryFlowAction">{{ primaryFlowAction.label }}</el-button>
                  </el-empty>
                </section>
              </section>
            </div>
          </el-tab-pane>

          <el-tab-pane label="发布与预览" name="publish">
            <div class="workspace-shell workspace-shell--publish">
              <section class="workspace-primary workspace-primary--stack">
                <div class="workspace-header">
                  <div>
                    <div class="workspace-title">发布工作台</div>
                    <div class="workspace-subtitle">左边挑草稿，右边修改并派发账号。</div>
                  </div>
                  <div class="analysis-pill-row">
                    <span class="analysis-pill">总指派 {{ workspace.dispatchSummary.total || 0 }}</span>
                    <span class="analysis-pill">排队 {{ workspace.dispatchSummary.queued || 0 }}</span>
                    <span class="analysis-pill">发布中 {{ workspace.dispatchSummary.publishing || 0 }}</span>
                    <span class="analysis-pill">已发布 {{ workspace.dispatchSummary.published || 0 }}</span>
                    <span class="analysis-pill">失败 {{ workspace.dispatchSummary.failed || 0 }}</span>
                  </div>
                </div>

                <div class="publish-board">
                  <section class="panel-card publish-column">
                    <div class="workspace-section-head">
                      <div class="panel-title">草稿队列</div>
                      <span class="panel-subtitle">{{ workspace.drafts.length }} 篇</span>
                    </div>
                    <div class="publish-list publish-list--drafts">
                      <div
                        v-for="item in workspace.drafts"
                        :key="`publish-${item.id}`"
                        class="publish-row publish-row--draft"
                        :class="{ 'publish-row--active': selectedDraftId === item.id }"
                        @click="handleDraftSelect(item.id)"
                      >
                        <div class="publish-row__main">
                          <strong>{{ item.title || '未命名草稿' }}</strong>
                          <small>{{ item.dispatch_account_name || '未指派账号' }}</small>
                          <div class="publish-row__meta">
                            <span>V{{ item.version_no || 1 }}</span>
                            <span>{{ (item.topics || []).length }} 话题</span>
                            <span>{{ (item.image_urls || []).length }} 图</span>
                          </div>
                        </div>
                        <div class="publish-row__actions">
                          <el-tag size="small" :type="draftStatusMeta(item.dispatch_status || item.status).type">{{ draftStatusMeta(item.dispatch_status || item.status).label }}</el-tag>
                          <el-button size="small" @click.stop="handleSyncDraft(item.id)">同步</el-button>
                          <el-button size="small" @click.stop="handleDuplicateDraft(item.id)">复制</el-button>
                        </div>
                      </div>
                    </div>
                    <el-empty v-if="!workspace.drafts.length && !loadingWorkspace" description="当前项目还没有草稿" :image-size="72">
                      <el-button type="primary" plain @click="activeTab = 'create'">去生成草稿</el-button>
                    </el-empty>
                  </section>

                  <section class="panel-card publish-column">
                    <div class="workspace-section-head">
                      <div class="panel-title">最近发布记录</div>
                      <span class="panel-subtitle">{{ workspace.dispatches.length }} 条</span>
                    </div>
                    <div class="publish-list">
                      <div v-for="record in workspace.dispatches" :key="record.client_note_id" class="publish-row">
                        <div>
                          <strong>{{ record.title || '未命名笔记' }}</strong>
                          <small>{{ record.account_name || '未识别账号' }} · 第 {{ record.attempt_count || 1 }} 次</small>
                        </div>
                        <div class="publish-row__actions">
                          <el-tag size="small" :type="draftStatusMeta(record.status).type">{{ draftStatusMeta(record.status).label }}</el-tag>
                          <span class="publish-row__time">{{ formatTime(record.updated_at || record.created_at) }}</span>
                          <a v-if="record.note_link" class="link-button" :href="record.note_link" target="_blank" rel="noopener noreferrer">查看链接</a>
                        </div>
                      </div>
                    </div>
                    <el-empty v-if="!workspace.dispatches.length && !loadingWorkspace" description="当前项目还没有发布记录" :image-size="72" />
                  </section>
                </div>
              </section>
            </div>
          </el-tab-pane>

          <el-tab-pane label="复盘" name="review">
            <div class="workspace-shell workspace-shell--review">
              <section class="workspace-primary workspace-primary--stack">
                <div class="workspace-header">
                  <div>
                    <div class="workspace-title">项目复盘</div>
                    <div class="workspace-subtitle">把结果变成下一轮可复用经验。</div>
                  </div>
                  <div class="inline-actions">
                    <el-button :loading="loadingReview" @click="loadProjectReview(activeProjectId)">刷新复盘</el-button>
                  </div>
                </div>

                <template v-if="projectReview">
                  <div class="review-metrics-grid review-metrics-grid--hero">
                    <div class="review-metric-card">
                      <strong>{{ projectReview.summary?.publish_success_rate || 0 }}%</strong>
                      <span>发布成功率</span>
                    </div>
                    <div class="review-metric-card">
                      <strong>{{ projectReview.summary?.cover_completion_rate || 0 }}%</strong>
                      <span>封面完成率</span>
                    </div>
                    <div class="review-metric-card">
                      <strong>{{ projectReview.summary?.image_completion_rate || 0 }}%</strong>
                      <span>正文配图率</span>
                    </div>
                    <div class="review-metric-card">
                      <strong>{{ projectReview.summary?.avg_title_length || 0 }}</strong>
                      <span>平均标题长度</span>
                    </div>
                    <div class="review-metric-card">
                      <strong>{{ projectReview.summary?.avg_body_length || 0 }}</strong>
                      <span>平均正文字数</span>
                    </div>
                    <div class="review-metric-card">
                      <strong>{{ projectReview.summary?.reference_analyzed || 0 }}/{{ projectReview.summary?.reference_total || 0 }}</strong>
                      <span>对标分析覆盖</span>
                    </div>
                  </div>

                  <div class="review-board">
                    <section class="panel-card review-column">
                      <div class="panel-title">结构概览</div>
                      <div class="analysis-pill-row">
                        <span v-for="(count, status) in projectReview.draft_status_breakdown || {}" :key="`draft-status-${status}`" class="analysis-pill">
                          {{ draftStatusMeta(status).label }} {{ count }}
                        </span>
                      </div>
                      <div class="analysis-pill-row">
                        <span v-for="(count, type) in projectReview.title_pattern_breakdown || {}" :key="`title-pattern-${type}`" class="analysis-pill">
                          {{ type }} {{ count }}
                        </span>
                      </div>
                      <div class="topic-list">
                        <div v-for="item in projectReview.top_topics || []" :key="`topic-${item.topic}`" class="topic-row">
                          <strong>#{{ item.topic }}</strong>
                          <span>{{ item.count }}</span>
                        </div>
                      </div>
                    </section>

                    <section class="panel-card review-column">
                      <div class="panel-title">账号表现</div>
                      <div class="topic-list">
                        <div v-for="item in projectReview.account_performance || []" :key="`account-${item.account_name}`" class="topic-row">
                          <div>
                            <strong>{{ item.account_name }}</strong>
                            <small>总计 {{ item.total }} · 已发 {{ item.published }} · 失败 {{ item.failed }}</small>
                          </div>
                          <el-tag size="small" type="success">{{ item.published }}</el-tag>
                        </div>
                      </div>
                      <div class="panel-title panel-title--sub">最近成功</div>
                      <div class="topic-list">
                        <div v-for="item in projectReview.recent_published || []" :key="`published-${item.client_note_id}`" class="topic-row">
                          <div>
                            <strong>{{ item.title || '未命名笔记' }}</strong>
                            <small>{{ item.account_name || '未识别账号' }} · {{ formatTime(item.updated_at || item.created_at) }}</small>
                          </div>
                          <a v-if="item.note_link" class="link-button" :href="item.note_link" target="_blank" rel="noopener noreferrer">查看</a>
                        </div>
                      </div>
                    </section>

                    <section class="panel-card review-column">
                      <div class="panel-title">失败与模板</div>
                      <div class="topic-list">
                        <div v-for="item in projectReview.recent_failed || []" :key="`failed-${item.client_note_id}`" class="topic-row">
                          <div>
                            <strong>{{ item.title || '未命名笔记' }}</strong>
                            <small>{{ item.account_name || '未识别账号' }} · {{ item.error_message || '未知错误' }}</small>
                          </div>
                          <el-tag size="small" type="danger">失败</el-tag>
                        </div>
                      </div>
                      <div class="inline-actions">
                        <el-button type="primary" :loading="creatingPlaybook" @click="handleSuggestPlaybook(false)">沉淀为项目模板</el-button>
                        <el-button :loading="creatingPlaybook" @click="handleSuggestPlaybook(true)">沉淀为共享模板</el-button>
                      </div>
                      <div class="topic-list">
                        <div v-for="item in availablePlaybooks" :key="`playbook-${item.id}`" class="topic-row">
                          <div>
                            <strong>{{ item.name }}</strong>
                            <small>{{ item.is_shared ? '共享模板' : '项目模板' }} · 使用 {{ item.usage_count || 0 }} 次</small>
                          </div>
                          <el-button size="small" @click="handleApplyPlaybook(item)">回填</el-button>
                        </div>
                      </div>
                    </section>
                  </div>
                </template>

                <el-empty v-else-if="!loadingReview" description="先生成一些草稿并发布，复盘数据才会更有价值" :image-size="72" />
              </section>
            </div>
          </el-tab-pane>
        </el-tabs>
      </section>

      <aside v-if="showPublishPreviewPane" class="studio-preview">
        <div class="panel-card preview-panel">
          <div class="workspace-section-head">
            <div>
              <div class="workspace-title workspace-title--aside">发布预览</div>
              <div class="workspace-subtitle">选中草稿后，在这里改内容、图片和发布账号。</div>
            </div>
          </div>

          <template v-if="selectedDraft">
            <div class="preview-phone">
              <div class="preview-phone__status">
                <span>9:41</span>
                <div class="preview-phone__signal">
                  <i></i><i></i><i></i><b></b>
                </div>
              </div>
              <div class="preview-phone__head">
                <div class="preview-phone__author">
                  <span class="preview-phone__avatar">{{ (selectedAccountName || '草').slice(0, 1) }}</span>
                  <div>
                    <strong>{{ selectedAccountName || '未选择账号' }}</strong>
                    <small>{{ formatTime(selectedDraft.updated_at || selectedDraft.created_at) }}</small>
                  </div>
                </div>
                <span class="preview-phone__badge">{{ draftStatusMeta(selectedDraft.dispatch_status || selectedDraft.status).label }}</span>
              </div>
              <div class="mobile-preview">
                <div class="mobile-preview__cover" :class="{ 'mobile-preview__cover--empty': !coverPreviewUrl }">
                  <img v-if="coverPreviewUrl" :src="hotspotImageSrc(coverPreviewUrl)" referrerpolicy="no-referrer" alt="预览封面" />
                  <span v-else>暂无封面</span>
                </div>
                <div class="mobile-preview__body mobile-preview__body--phone">
                  <strong class="mobile-preview__title">{{ editor.title || '填写标题会更容易被看见' }}</strong>
                  <p class="mobile-preview__copy">{{ bodyPreviewText }}</p>
                  <div v-if="editorTopicChips.length" class="mobile-preview__topics">
                    <span v-for="topic in editorTopicChips.slice(0, 4)" :key="`preview-topic-${topic}`">#{{ topic }}</span>
                  </div>
                  <div class="editor-meta-row">
                    <span>{{ previewImages.length }} 张图片</span>
                    <span>{{ bodyCount }} 字正文</span>
                  </div>
                </div>
              </div>
            </div>

            <div class="editor-section">
              <div class="editor-section__head">
                <div>
                  <strong>正文编辑</strong>
                  <span>标题、正文和话题在这里直接修改。</span>
                </div>
                <div class="editor-meta-row">
                  <span>标题 {{ titleCount }}/20</span>
                  <span>正文 {{ bodyCount }}</span>
                </div>
              </div>

              <div class="editor-form-grid">
                <el-input v-model="editor.title" maxlength="20" show-word-limit placeholder="标题（20 字内）" />
                <el-input v-model="editor.bodyText" type="textarea" :rows="8" resize="none" placeholder="正文内容" />
                <el-input v-model="editor.topicsText" type="textarea" :rows="3" resize="none" placeholder="每行一个话题，或写 #话题" />
              </div>
            </div>

            <div class="editor-section">
              <div class="editor-section__head">
                <div>
                  <strong>素材</strong>
                  <span>直接上传封面和正文图，不用手填 URL。</span>
                </div>
                <button type="button" class="text-button" @click="showRawAssetFields = !showRawAssetFields">
                  {{ showRawAssetFields ? '收起 URL' : '手动填 URL' }}
                </button>
              </div>

              <div class="asset-editor-grid">
                <div class="asset-card">
                  <div class="asset-card__head">
                    <strong>封面</strong>
                    <span>{{ coverPreviewUrl ? '已选择' : '未设置' }}</span>
                  </div>
                  <div class="asset-cover-stage" :class="{ 'asset-cover-stage--empty': !coverPreviewUrl }">
                    <img v-if="coverPreviewUrl" :src="hotspotImageSrc(coverPreviewUrl)" referrerpolicy="no-referrer" alt="封面预览" />
                    <span v-else>封面会显示在这里</span>
                  </div>
                  <div class="asset-card__actions">
                    <el-upload
                      class="asset-upload"
                      :show-file-list="false"
                      accept="image/*"
                      :disabled="uploadingCoverAsset"
                      :http-request="handleCoverUpload"
                    >
                      <div class="asset-upload__tile asset-upload__tile--cover">
                        <strong>{{ uploadingCoverAsset ? '封面上传中...' : '上传封面' }}</strong>
                        <span>点击直接选择图片</span>
                      </div>
                    </el-upload>
                    <el-button v-if="previewImages[0]" size="small" @click="handleApplyCoverAsset(null, previewImages[0])">用首图做封面</el-button>
                  </div>
                </div>

                <div class="asset-card">
                  <div class="asset-card__head">
                    <strong>正文图片</strong>
                    <span>{{ previewImages.length }} 张</span>
                  </div>
                  <el-upload
                    class="asset-upload"
                    :show-file-list="false"
                    accept="image/*"
                    multiple
                    :disabled="uploadingBodyAssets"
                    :http-request="handleBodyImageUpload"
                  >
                    <div class="asset-upload__tile">
                      <strong>{{ uploadingBodyAssets ? '图片上传中...' : '上传正文图' }}</strong>
                      <span>支持多选，上传后直接写入草稿</span>
                    </div>
                  </el-upload>
                  <div v-if="previewImages.length" class="asset-thumb-grid">
                    <div v-for="(image, index) in previewImages" :key="`${image}-${index}`" class="asset-thumb">
                      <img :src="hotspotImageSrc(image)" referrerpolicy="no-referrer" :alt="`正文图 ${index + 1}`" />
                      <div class="asset-thumb__meta">
                        <span>正文图 {{ index + 1 }}</span>
                        <div class="asset-thumb__actions">
                          <button type="button" class="mini-text-button" @click="handleApplyCoverAsset(null, image)">设为封面</button>
                          <button type="button" class="mini-text-button mini-text-button--danger" @click="handleRemoveEditorImage(index)">移除</button>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div v-else class="asset-thumb-grid asset-thumb-grid--empty">
                    <span>还没有正文图片，可直接上传或用 AI 正文配图生成。</span>
                  </div>
                </div>
              </div>

              <div v-if="showRawAssetFields" class="raw-asset-fields">
                <el-input v-model="editor.coverImageUrl" placeholder="封面图片 URL（可选）" />
                <el-input v-model="editor.imageUrlsText" type="textarea" :rows="3" resize="none" placeholder="正文图片 URL，每行一个（可选）" />
              </div>
            </div>

            <div class="inline-actions">
              <el-button :loading="savingDraft" @click="handleSaveDraft">保存草稿</el-button>
              <el-button @click="handleDuplicateDraft(selectedDraft.id)">复制新稿</el-button>
              <el-button :loading="syncingDraftId === selectedDraft.id" @click="handleSyncDraft(selectedDraft.id)">同步状态</el-button>
            </div>

              <div class="dispatch-panel cover-studio-panel">
                <div class="dispatch-panel__head">
                  <div>
                    <div class="panel-title">AI 封面工坊</div>
                    <div class="panel-subtitle">先出底图，再叠加标题。</div>
                  </div>
                  <el-tag size="small" type="info">{{ draftCoverMeta.cover_project_id ? `封面项目 ${draftCoverMeta.cover_project_id}` : '未生成' }}</el-tag>
                </div>

              <div class="cover-form-grid">
                <el-select v-model="coverForm.aspectRatio" placeholder="比例">
                  <el-option label="3:4（推荐）" value="3:4" />
                  <el-option label="4:5" value="4:5" />
                  <el-option label="1:1" value="1:1" />
                  <el-option label="9:16" value="9:16" />
                </el-select>
                <el-input-number v-model="coverForm.imageCount" :min="1" :max="8" />
                <el-select v-model="coverForm.styleStrength" placeholder="风格强度">
                  <el-option label="低" value="low" />
                  <el-option label="中" value="medium" />
                  <el-option label="高" value="high" />
                </el-select>
                <el-input v-model="coverForm.titleOverride" placeholder="封面标题（默认取草稿标题）" />
                <el-input v-model="coverForm.subtitle" placeholder="副标题（可选）" />
                <el-input v-model="coverForm.visualPreference" placeholder="视觉偏好，如高级感/冲击感" />
                <el-input v-model="coverForm.preferredHeadlineStyle" placeholder="标题风格，如数字型/对比型" />
                <el-input v-model="coverForm.benefit" placeholder="封面利益点（可选）" />
                <el-input v-model="coverForm.badgesText" type="textarea" :rows="2" resize="none" placeholder="封面角标，每行一个" />
              </div>

              <div v-if="coverTitleSuggestions.length" class="cover-suggestion-list">
                <button
                  v-for="(item, index) in coverTitleSuggestions"
                  :key="`cover-title-${index}`"
                  class="cover-suggestion-chip"
                  @click="handleUseSuggestedTitle(item.text)"
                >
                  <strong>{{ item.text }}</strong>
                  <span>{{ item.title_type }}</span>
                </button>
              </div>

              <div class="inline-actions">
                <el-button type="primary" :loading="generatingCover" @click="handleGenerateCover">生成封面</el-button>
                <span v-if="draftCoverMeta.selected_cover_url" class="panel-subtitle">当前已应用封面</span>
              </div>

              <div v-if="renderedCoverPreviews.length" class="cover-preview-grid">
                <button
                  v-for="(item, index) in renderedCoverPreviews"
                  :key="`render-preview-${index}`"
                  class="cover-preview-card"
                  @click="handleApplyCoverAsset(item.preview_asset?.id, item.preview_asset?.public_url || item.preview_asset?.file_path)"
                >
                  <div class="cover-preview-card__image">
                    <img :src="item.preview_asset?.public_url || item.preview_asset?.file_path" :alt="`封面预览 ${index + 1}`" />
                  </div>
                  <div class="cover-preview-card__meta">
                    <strong>程序排版预览 {{ index + 1 }}</strong>
                    <span>{{ item.preview_asset?.meta?.aspect_ratio || coverForm.aspectRatio }}</span>
                  </div>
                  <el-button
                    size="small"
                    type="primary"
                    plain
                    :loading="applyingCoverAssetId === item.preview_asset?.id"
                    @click.stop="handleApplyCoverAsset(item.preview_asset?.id, item.preview_asset?.public_url || item.preview_asset?.file_path)"
                  >
                    设为封面
                  </el-button>
                </button>
              </div>

              <div v-if="generatedBaseImages.length" class="cover-base-grid">
                <div v-for="(item, index) in generatedBaseImages" :key="`base-image-${index}`" class="cover-base-card">
                  <img v-if="item.url" :src="item.url" :alt="`底图 ${index + 1}`" />
                  <div class="cover-base-card__meta">
                    <strong>底图 {{ index + 1 }}</strong>
                    <span>{{ item.is_mock ? 'Mock / 可联调' : '真实底图' }}</span>
                  </div>
                </div>
              </div>
            </div>

              <div class="dispatch-panel cover-studio-panel">
                <div class="dispatch-panel__head">
                  <div>
                    <div class="panel-title">正文配图工坊</div>
                    <div class="panel-subtitle">给当前草稿直接补图。</div>
                  </div>
                  <el-tag size="small" type="info">{{ generatedBodyImages.length ? `已生成 ${generatedBodyImages.length} 张` : '未生成' }}</el-tag>
                </div>

              <div class="cover-form-grid">
                <el-select v-model="bodyImageForm.aspectRatio" placeholder="比例">
                  <el-option label="3:4（推荐）" value="3:4" />
                  <el-option label="4:5" value="4:5" />
                  <el-option label="1:1" value="1:1" />
                  <el-option label="9:16" value="9:16" />
                </el-select>
                <el-input-number v-model="bodyImageForm.imageCount" :min="1" :max="8" />
                <el-select v-model="bodyImageForm.styleStrength" placeholder="风格强度">
                  <el-option label="低" value="low" />
                  <el-option label="中" value="medium" />
                  <el-option label="高" value="high" />
                </el-select>
                <el-input-number v-model="bodyImageForm.autoApplyCount" :min="0" :max="8" />
                <el-select v-model="bodyImageForm.applyMode" placeholder="写入方式">
                  <el-option label="追加到正文图" value="append" />
                  <el-option label="替换正文图" value="replace" />
                </el-select>
                <el-input v-model="bodyImageForm.visualPreference" placeholder="视觉偏好，如真实感/生活化" />
                <el-input v-model="bodyImageForm.sceneHint" placeholder="场景提示，如桌面/产品/人物局部" />
                <el-input v-model="bodyImageForm.promptFocus" placeholder="重点表现，如步骤感/高级感/细节特写" />
              </div>

              <div class="inline-actions">
                <el-button type="primary" :loading="generatingBodyImages" @click="handleGenerateBodyImages">生成正文配图</el-button>
                <span v-if="draftImageMeta.selected_image_urls?.length" class="panel-subtitle">当前正文图 {{ draftImageMeta.selected_image_urls.length }} 张</span>
              </div>

              <div v-if="generatedBodyImages.length" class="cover-preview-grid">
                <button
                  v-for="(item, index) in generatedBodyImages"
                  :key="`body-image-${index}`"
                  class="cover-preview-card"
                  @click="handleApplyBodyImage(item.asset_id, item.url, 'append')"
                >
                  <div class="cover-preview-card__image">
                    <img :src="item.url" :alt="`正文配图 ${index + 1}`" />
                  </div>
                  <div class="cover-preview-card__meta">
                    <strong>正文图 {{ index + 1 }}</strong>
                    <span>{{ item.is_mock ? 'Mock / 可联调' : '真实底图' }}</span>
                  </div>
                  <div class="inline-actions inline-actions--tight">
                    <el-button
                      size="small"
                      type="primary"
                      plain
                      :loading="applyingBodyAssetId === item.asset_id"
                      @click.stop="handleApplyBodyImage(item.asset_id, item.url, 'append')"
                    >
                      追加
                    </el-button>
                    <el-button
                      size="small"
                      :loading="applyingBodyAssetId === item.asset_id"
                      @click.stop="handleApplyBodyImage(item.asset_id, item.url, 'replace')"
                    >
                      替换
                    </el-button>
                  </div>
                </button>
              </div>
            </div>

              <div class="dispatch-panel">
                <div class="dispatch-panel__head">
                  <div>
                    <div class="panel-title">指定发布账号</div>
                    <div class="panel-subtitle">一篇草稿只派一个账号。</div>
                  </div>
                  <el-tag size="small" :type="draftStatusMeta(selectedDraft.dispatch_status || selectedDraft.status).type">
                    {{ draftStatusMeta(selectedDraft.dispatch_status || selectedDraft.status).label }}
                </el-tag>
              </div>

              <el-select v-model="selectedAccountId" filterable clearable placeholder="选择唯一账号">
                <el-option v-for="account in publishableAccounts" :key="account.id" :label="accountOptionLabel(account)" :value="account.id" />
              </el-select>

              <div class="dispatch-summary" v-if="selectedAccount">
                <strong>{{ selectedAccountName }}</strong>
                <small>席位 {{ selectedAccount.current_slot_index || '--' }} · {{ selectedAccount.proxy_region || '未识别地区' }}</small>
              </div>

              <div class="analysis-pill-row" v-if="selectedDraft.dispatch_account_name || selectedDraft.dispatch_error || selectedDraft.note_link">
                <span v-if="selectedDraft.dispatch_account_name" class="analysis-pill">当前账号：{{ selectedDraft.dispatch_account_name }}</span>
                <span v-if="selectedDraft.note_link" class="analysis-pill">已回链</span>
              </div>

              <div v-if="selectedDraft.dispatch_error" class="dispatch-error">{{ selectedDraft.dispatch_error }}</div>

              <div class="inline-actions">
                <el-button type="primary" :loading="dispatching" :disabled="!selectedAccountId" @click="handleDispatchDraft">保存并指派发布</el-button>
                <a v-if="selectedDraft.note_link" class="link-button" :href="selectedDraft.note_link" target="_blank" rel="noopener noreferrer">打开已发布笔记</a>
              </div>
            </div>
          </template>

          <div v-else class="publish-empty-guide">
            <strong>{{ workspace.drafts.length ? '请选择一篇草稿' : '还没有可发布的草稿' }}</strong>
            <span>{{ workspace.drafts.length ? '左侧草稿队列点一下就能在这里编辑和指派账号。' : '先完成智能起稿，再回来编辑封面、正文和账号。' }}</span>
            <div class="inline-actions">
              <el-button v-if="workspace.drafts.length" type="primary" @click="handleDraftSelect(workspace.drafts[0].id)">选择第一篇草稿</el-button>
              <el-button v-else type="primary" @click="activeTab = 'create'">去创作台</el-button>
              <el-button v-if="!workspace.drafts.length" @click="activeTab = 'hotspots'">去热点池</el-button>
            </div>
          </div>
        </div>
      </aside>
    </div>

    <el-dialog v-model="createProjectDialogVisible" title="新建内容项目" width="520px">
      <div class="form-grid form-grid--dialog">
        <el-input v-model="newProjectForm.name" placeholder="项目名称" />
        <el-input v-model="newProjectForm.track" placeholder="赛道，例如护肤/副业/减脂" />
        <el-input v-model="newProjectForm.targetAudience" placeholder="目标人群" />
        <el-input v-model="newProjectForm.goal" placeholder="目标，例如涨粉/转化" />
      </div>
      <template #footer>
        <div class="dialog-footer">
          <el-button @click="createProjectDialogVisible = false">取消</el-button>
          <el-button type="primary" :loading="creatingProject" @click="handleCreateProject">创建并进入</el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import {
  applyContentDraftCover,
  applyContentDraftImage,
  analyzeProjectReferenceImage,
  fetchProjectHotspots,
  generateContentDraftCover,
  generateContentDraftImages,
  aggregateContentAnalyses,
  analyzeContentReference,
  createContentProject,
  duplicateContentDraft,
  extractContentPersona,
  fetchContentProjectReview,
  fetchContentProjectWorkspace,
  fetchContentStudioBootstrap,
  generateDraftsFromHotspots,
  generateContentBrief,
  generateContentDrafts,
  harvestProjectHotspots,
  harvestContentReferences,
  hydrateProjectHotspots,
  importProjectHotspots,
  runProjectAutoHotspotPipeline,
  suggestContentProjectPlaybook,
  syncContentDraftDispatchStatus,
  importContentReferences,
  updateContentProject,
  updateContentDraft,
} from '../data/contentStudio'
import {
  createDirectPublishRecord,
  fetchAccountOpsBootstrap,
  formatBusinessDisplayNameOrFallback,
  normalizeApiErrorMessage,
  uploadAccountOpsAsset,
} from '../data/controlCenter'

const route = useRoute()
const router = useRouter()
const VALID_TABS = new Set(['hotspots', 'references', 'create', 'publish', 'review'])
const ACTIVE_PROJECT_STORAGE_KEY = 'content-studio-active-project-id'

const parseProjectId = (value) => {
  const raw = Array.isArray(value) ? value[0] : value
  const numeric = Number(raw)
  return Number.isInteger(numeric) && numeric > 0 ? numeric : null
}

const readStoredProjectId = () => {
  if (typeof window === 'undefined') return null
  try {
    return parseProjectId(window.localStorage.getItem(ACTIVE_PROJECT_STORAGE_KEY))
  } catch {
    return null
  }
}

const persistProjectId = (projectId) => {
  if (typeof window === 'undefined') return
  try {
    const numericId = parseProjectId(projectId)
    if (numericId) {
      window.localStorage.setItem(ACTIVE_PROJECT_STORAGE_KEY, String(numericId))
    } else {
      window.localStorage.removeItem(ACTIVE_PROJECT_STORAGE_KEY)
    }
  } catch {
    // Ignore storage failures in private mode or restricted browser contexts.
  }
}

const normalizeQueryValue = (value) => {
  if (Array.isArray(value)) return value.map((item) => String(item)).join(',')
  return value === undefined || value === null ? '' : String(value)
}

const syncStudioQuery = (patch = {}) => {
  const nextQuery = {
    ...route.query,
    ...patch,
  }
  delete nextQuery.projectId
  Object.keys(nextQuery).forEach((key) => {
    if (nextQuery[key] === undefined || nextQuery[key] === null || nextQuery[key] === '') {
      delete nextQuery[key]
    }
  })
  const currentKeys = Object.keys(route.query).sort()
  const nextKeys = Object.keys(nextQuery).sort()
  const isSame = currentKeys.length === nextKeys.length && nextKeys.every((key, index) => (
    key === currentKeys[index] && normalizeQueryValue(route.query[key]) === normalizeQueryValue(nextQuery[key])
  ))
  if (!isSame) {
    router.replace({ query: nextQuery }).catch(() => {})
  }
}

const resolveRouteTab = () => {
  const requestedTab = String(route.query.tab || '')
  return VALID_TABS.has(requestedTab) ? requestedTab : null
}

const setActiveProjectId = (projectId, { syncRoute = true } = {}) => {
  const numericId = parseProjectId(projectId)
  activeProjectId.value = numericId
  persistProjectId(numericId)
  if (syncRoute) {
    syncStudioQuery({
      tab: activeTab.value,
      project_id: numericId ? String(numericId) : undefined,
    })
  }
}

const activeTab = ref(resolveRouteTab() || 'hotspots')
const loadingBootstrap = ref(false)
const loadingWorkspace = ref(false)
const creatingProject = ref(false)
const importingReferences = ref(false)
const aggregatingAnalysis = ref(false)
const analyzingReferenceId = ref(null)
const extractingPersona = ref(false)
const generatingBrief = ref(false)
const generatingDrafts = ref(false)
const savingDraft = ref(false)
const syncingDraftId = ref(null)
const dispatching = ref(false)
const uploadingCoverAsset = ref(false)
const uploadingBodyAssets = ref(false)
const generatingCover = ref(false)
const applyingCoverAssetId = ref(null)
const generatingBodyImages = ref(false)
const applyingBodyAssetId = ref(null)
const loadingReview = ref(false)
const loadingHotspots = ref(false)
const analyzingReferenceImage = ref(false)
const creatingPlaybook = ref(false)
const harvestingHotspots = ref(false)
const hydratingHotspots = ref(false)
const importingHotspots = ref(false)
const savingAutoHotspotConfig = ref(false)
const generatingHotspotDrafts = ref(false)
const runningAutoHotspotPipeline = ref(false)
const pageError = ref('')
const createProjectDialogVisible = ref(false)
const showRawAssetFields = ref(false)
const showHarvestSettings = ref(false)
const showAutoSettings = ref(false)

const projects = ref([])
const activeProjectId = ref(parseProjectId(route.query.project_id) || parseProjectId(route.query.projectId) || readStoredProjectId())
const publishableAccounts = ref([])
const selectedHotspotIds = ref([])
const activeHotspotId = ref(null)
const expandedHotspotIds = ref([])
const selectedReferenceIds = ref([])
const selectedPersonaId = ref(null)
const selectedBriefId = ref(null)
const selectedDraftId = ref(null)
const referenceImportText = ref('')
const personaExtractName = ref('')
const projectReview = ref(null)
const referenceImageFile = ref(null)
const harvestingReferences = ref(false)
const hotspotBoard = reactive({
  items: [],
  jobs: [],
  summary: {
    total: 0,
    imported: 0,
    max_heat_score: 0,
  },
  defaults: {
    keywords: [],
    channels: [],
  },
  availableChannels: [],
  lastAuth: {},
})

const workspace = reactive({
  project: null,
  references: [],
  analyses: [],
  personas: [],
  briefs: [],
  drafts: [],
  playbooks: [],
  dispatches: [],
  dispatchSummary: {
    total: 0,
    queued: 0,
    publishing: 0,
    published: 0,
    failed: 0,
  },
  coverProjectId: null,
  coverAnalyses: [],
  coverGenerations: [],
})

const briefForm = reactive({
  name: '',
  topic: '',
  goal: '',
  audience: '',
  contentType: '清单',
  tone: '',
  innovationStrategy: '借结构不借内容，借情绪不借案例',
  ctaStyle: '收藏',
  evidenceStyle: '经验',
  mustIncludeText: '',
  mustAvoidText: '',
})

const generationForm = reactive({
  variantCount: 3,
  wordLimit: 300,
  strictMode: true,
})

const newProjectForm = reactive({
  name: '',
  track: '',
  targetAudience: '',
  goal: '',
})

const editor = reactive({
  title: '',
  bodyText: '',
  topicsText: '',
  coverImageUrl: '',
  imageUrlsText: '',
})

const coverForm = reactive({
  aspectRatio: '3:4',
  imageCount: 4,
  styleStrength: 'medium',
  titleOverride: '',
  subtitle: '',
  preferredHeadlineStyle: '',
  visualPreference: '',
  benefit: '',
  badgesText: '',
})

const bodyImageForm = reactive({
  aspectRatio: '3:4',
  imageCount: 4,
  styleStrength: 'medium',
  visualPreference: '',
  sceneHint: '',
  promptFocus: '',
  autoApplyCount: 3,
  applyMode: 'append',
})

const referenceImageForm = reactive({
  mode: 'inspired',
  notes: '',
  focusText: '',
})

const strategyForm = reactive({
  keywordsText: '',
  audience: '',
  painPoint: '',
  scene: '',
  promise: '',
  coverHook: '',
  structure: '痛点-原因-方法-行动',
  referenceFilters: ['highCollect', 'strongCover', 'commentNeeds'],
})

const referenceHarvestForm = reactive({
  keywordsText: '',
  channelsText: '',
  keywordLimit: 6,
  channelLimit: 6,
  sortTypeChoice: 2,
  noteTime: 0,
  forceDetail: false,
  importTopN: 12,
})

const hotspotForm = reactive({
  keywordsText: '',
  channelsText: '',
  keywordLimit: 6,
  channelLimit: 6,
  sortTypeChoice: 2,
  noteTime: 0,
  forceDetail: false,
})

const autoHotspotForm = reactive({
  enabled: false,
  dailyHour: 9,
  dailyMinute: 0,
  topHotspots: 3,
  variantCount: 3,
  wordLimit: 300,
  strictMode: true,
})

const strategyChecklistOptions = [
  { key: 'highCollect', label: '收藏高，说明信息密度够' },
  { key: 'strongCover', label: '封面一眼能看懂利益点' },
  { key: 'commentNeeds', label: '评论区有追问或真实需求' },
  { key: 'sameAudience', label: '人群和自己的账号一致' },
  { key: 'recent', label: '近期发布，话题还没冷' },
]

const parseLines = (text) => {
  return String(text || '')
    .split(/\n+/)
    .map((item) => String(item || '').replace(/^#/, '').trim())
    .filter(Boolean)
}

const parseImageUrlsText = (text) => {
  return [...new Set(
    String(text || '')
      .split(/\n+/)
      .map((item) => String(item || '').trim())
      .filter(Boolean)
  )]
}

const setEditorImageUrls = (items = []) => {
  editor.imageUrlsText = [...new Set((items || []).map((item) => String(item || '').trim()).filter(Boolean))].join('\n')
}

const latestAggregateAnalysis = computed(() => {
  return [...workspace.analyses].find((item) => item.analysis_type === 'aggregate') || null
})

const showPublishPreviewPane = computed(() => activeTab.value === 'publish')

const activeBrief = computed(() => {
  return workspace.briefs.find((item) => item.id === selectedBriefId.value) || workspace.briefs[0] || null
})

const selectedDraft = computed(() => {
  return workspace.drafts.find((item) => item.id === selectedDraftId.value) || null
})

const draftCoverMeta = computed(() => selectedDraft.value?.cover_generation_meta || {})
const coverTitleSuggestions = computed(() => draftCoverMeta.value?.strategy?.title_suggestions || [])
const generatedBaseImages = computed(() => draftCoverMeta.value?.generation?.images || [])
const renderedCoverPreviews = computed(() => draftCoverMeta.value?.rendered_previews || [])
const draftImageMeta = computed(() => selectedDraft.value?.image_generation_meta || {})
const generatedBodyImages = computed(() => draftImageMeta.value?.generation?.images || [])
const availablePlaybooks = computed(() => workspace.playbooks || [])
const previewImages = computed(() => parseImageUrlsText(editor.imageUrlsText))
const coverPreviewUrl = computed(() => editor.coverImageUrl || previewImages.value[0] || '')
const editorTopicChips = computed(() => parseLines(editor.topicsText))
const bodyPreviewText = computed(() => {
  const content = String(editor.bodyText || '').trim()
  if (!content) return '输入正文描述，预览会实时显示在这里。'
  return content.length > 110 ? `${content.slice(0, 110)}…` : content
})
const strategyKeywords = computed(() => parseLines(strategyForm.keywordsText))
const strategyBriefTags = computed(() => [
  strategyForm.audience || workspace.project?.target_audience || '未定人群',
  strategyForm.structure || '未定结构',
  strategyForm.promise || workspace.project?.goal || '未定点击承诺',
].filter(Boolean))
const activeReferenceFilterLabels = computed(() => strategyChecklistOptions
  .filter((item) => strategyForm.referenceFilters.includes(item.key))
  .map((item) => item.label.replace(/，.*/, ''))
  .join(' / ') || '按同人群、强封面、高收藏筛选')
const strategyBriefSummary = computed(() => {
  const topic = strategyKeywords.value[0] || workspace.project?.track || workspace.project?.name || '当前选题'
  const audience = strategyForm.audience || workspace.project?.target_audience || '目标人群'
  const painPoint = strategyForm.painPoint || '一个明确痛点'
  const promise = strategyForm.promise || workspace.project?.goal || '一个可兑现的结果'
  return `${topic}｜给${audience}解决${painPoint}，封面先交代${promise}。`
})

const titleCount = computed(() => String(editor.title || '').length)
const bodyCount = computed(() => String(editor.bodyText || '').length)
const selectedAccountId = ref(null)
const selectedAccount = computed(() => publishableAccounts.value.find((item) => Number(item.id) === Number(selectedAccountId.value)) || null)
const selectedAccountName = computed(() => {
  const account = selectedAccount.value
  if (!account) return ''
  return formatBusinessDisplayNameOrFallback(
    account.current_name || account.display_name || account.nickname || account.xhs_user_id,
    `账号 ${account.id}`
  )
})

const activeHotspot = computed(() => hotspotBoard.items.find((item) => item.id === activeHotspotId.value) || hotspotBoard.items[0] || null)
const hotspotCompleteCount = computed(() => hotspotBoard.items.filter((item) => hotspotCompletenessMeta(item).label === '已补全').length)
const activeProjectName = computed(() => projects.value.find((item) => Number(item.id) === Number(activeProjectId.value))?.name || workspace.project?.name || '')
const defaultReferenceIds = computed(() => [...workspace.references]
  .sort((left, right) => (
    new Date(right.updated_at || right.created_at || 0).getTime() - new Date(left.updated_at || left.created_at || 0).getTime()
    || Number(right.id || 0) - Number(left.id || 0)
  ))
  .map((item) => item.id)
  .filter(Boolean)
  .slice(0, 3))
const usableReferenceIds = computed(() => workspace.references.map((item) => item.id).filter(Boolean))
const effectiveReferenceIds = computed(() => (
  selectedReferenceIds.value.length ? selectedReferenceIds.value : defaultReferenceIds.value
))
const canUseReferenceSelection = computed(() => Boolean(effectiveReferenceIds.value.length))
const canGenerateBrief = computed(() => Boolean(activeProjectId.value && canUseReferenceSelection.value))
const hasUsableHotspots = computed(() => Boolean(
  selectedHotspotIds.value.length
  || hotspotBoard.items.length
  || hotspotBoard.summary.total
  || workspace.project?.stats?.hotspot_count
))
const referenceSelectionHint = computed(() => {
  if (selectedReferenceIds.value.length) return `已选 ${selectedReferenceIds.value.length} 篇对标`
  if (defaultReferenceIds.value.length) return '未手动勾选时，会默认使用最近 3 篇对标'
  return '先去对标库导入或从热点导入对标'
})
const hotspotDraftButtonLabel = computed(() => (
  selectedHotspotIds.value.length ? `按选中 ${selectedHotspotIds.value.length} 条生成草稿` : '按热度生成草稿'
))
const studioFlowSteps = computed(() => [
  {
    key: 'hotspots',
    tab: 'hotspots',
    index: 1,
    title: '找热点',
    description: hotspotBoard.summary.total || workspace.project?.stats?.hotspot_count
      ? `${hotspotBoard.summary.total || workspace.project?.stats?.hotspot_count} 条可用`
      : '采集或补全选题',
    done: Boolean(hotspotBoard.summary.total || workspace.project?.stats?.hotspot_count),
  },
  {
    key: 'references',
    tab: 'references',
    index: 2,
    title: '选对标',
    description: workspace.references.length ? `${workspace.references.length} 篇对标` : '导入爆款样本',
    done: Boolean(workspace.references.length),
  },
  {
    key: 'create',
    tab: 'create',
    index: 3,
    title: '生成草稿',
    description: workspace.drafts.length ? `${workspace.drafts.length} 篇草稿` : '简报到草稿',
    done: Boolean(workspace.drafts.length),
  },
  {
    key: 'publish',
    tab: 'publish',
    index: 4,
    title: '发布交付',
    description: workspace.dispatchSummary.total ? `${workspace.dispatchSummary.total} 条指派` : '编辑并派发账号',
    done: Boolean(workspace.dispatchSummary.total),
  },
])
const primaryFlowAction = computed(() => {
  if (!workspace.project) return { label: '新建项目', tab: null, action: 'create-project' }
  if (!workspace.references.length && !(hotspotBoard.summary.total || workspace.project?.stats?.hotspot_count)) {
    return { label: '开始采集热点', tab: 'hotspots', action: 'tab' }
  }
  if (!workspace.references.length) return { label: '导入对标', tab: 'references', action: 'tab' }
  if (!workspace.drafts.length) return { label: '生成草稿', tab: 'create', action: 'tab' }
  return { label: '编辑发布', tab: 'publish', action: 'tab' }
})


watch(activeTab, (value) => {
  syncStudioQuery({
    tab: value,
    project_id: activeProjectId.value ? String(activeProjectId.value) : undefined,
  })
  if (value === 'review' && activeProjectId.value) {
    loadProjectReview(activeProjectId.value)
  }
  if (value === 'hotspots' && activeProjectId.value) {
    loadHotspots(activeProjectId.value)
  }
})

watch(
  () => [route.query.tab, route.query.project_id, route.query.projectId],
  async () => {
    const nextTab = resolveRouteTab()
    if (nextTab && nextTab !== activeTab.value) {
      activeTab.value = nextTab
    }

    const nextProjectId = parseProjectId(route.query.project_id) || parseProjectId(route.query.projectId)
    if (nextProjectId && nextProjectId !== activeProjectId.value) {
      setActiveProjectId(nextProjectId, { syncRoute: false })
      selectedHotspotIds.value = []
      selectedReferenceIds.value = []
      await loadWorkspace(nextProjectId)
      if (activeTab.value === 'hotspots') await loadHotspots(nextProjectId)
      if (activeTab.value === 'review') await loadProjectReview(nextProjectId)
    }
  }
)

const applyHotspotBoard = (payload = {}) => {
  hotspotBoard.items = payload.items || []
  hotspotBoard.jobs = payload.jobs || []
  hotspotBoard.summary = payload.summary || {
    total: 0,
    imported: 0,
    max_heat_score: 0,
  }
  hotspotBoard.defaults = payload.defaults || {
    keywords: [],
    channels: [],
  }
  hotspotBoard.availableChannels = payload.available_channels || []
  hotspotBoard.lastAuth = payload.last_auth || {}

  if (!hotspotForm.keywordsText.trim() && hotspotBoard.defaults.keywords?.length) {
    hotspotForm.keywordsText = hotspotBoard.defaults.keywords.join('\n')
  }
  if (!hotspotForm.channelsText.trim() && hotspotBoard.defaults.channels?.length) {
    hotspotForm.channelsText = hotspotBoard.defaults.channels.join('\n')
  }
  selectedHotspotIds.value = selectedHotspotIds.value.filter((item) => hotspotBoard.items.some((hotspot) => hotspot.id === item))
  expandedHotspotIds.value = expandedHotspotIds.value.filter((item) => hotspotBoard.items.some((hotspot) => hotspot.id === item))
  if (!hotspotBoard.items.some((hotspot) => hotspot.id === activeHotspotId.value)) {
    activeHotspotId.value = hotspotBoard.items[0]?.id || null
  }
}

const applyAutoHotspotConfig = (project) => {
  const config = project?.strategy_config?.auto_hotspot || {}
  if (Array.isArray(config.keywords)) {
    hotspotForm.keywordsText = config.keywords.join('\n')
  }
  if (Array.isArray(config.channels)) {
    hotspotForm.channelsText = config.channels.join('\n')
  }
  if (Number.isFinite(Number(config.keyword_limit))) {
    hotspotForm.keywordLimit = Number(config.keyword_limit)
  }
  if (Number.isFinite(Number(config.channel_limit))) {
    hotspotForm.channelLimit = Number(config.channel_limit)
  }
  if (Number.isFinite(Number(config.sort_type_choice))) {
    hotspotForm.sortTypeChoice = Number(config.sort_type_choice)
  }
  if (Number.isFinite(Number(config.note_time))) {
    hotspotForm.noteTime = Number(config.note_time)
  }
  if (typeof config.force_detail === 'boolean') {
    hotspotForm.forceDetail = config.force_detail
  }
  autoHotspotForm.enabled = Boolean(config.enabled)
  autoHotspotForm.dailyHour = Number.isFinite(Number(config.daily_hour)) ? Number(config.daily_hour) : 9
  autoHotspotForm.dailyMinute = Number.isFinite(Number(config.daily_minute)) ? Number(config.daily_minute) : 0
  autoHotspotForm.topHotspots = Number.isFinite(Number(config.top_hotspots)) ? Number(config.top_hotspots) : 3
  autoHotspotForm.variantCount = Number.isFinite(Number(config.variant_count)) ? Number(config.variant_count) : 3
  autoHotspotForm.wordLimit = Number.isFinite(Number(config.word_limit)) ? Number(config.word_limit) : 300
  autoHotspotForm.strictMode = config.strict_mode !== false

  if (!referenceHarvestForm.keywordsText.trim() && hotspotForm.keywordsText.trim()) {
    referenceHarvestForm.keywordsText = hotspotForm.keywordsText
  }
  if (!referenceHarvestForm.channelsText.trim() && hotspotForm.channelsText.trim()) {
    referenceHarvestForm.channelsText = hotspotForm.channelsText
  }
  if (Number.isFinite(Number(hotspotForm.keywordLimit))) {
    referenceHarvestForm.keywordLimit = Number(hotspotForm.keywordLimit)
  }
  if (Number.isFinite(Number(hotspotForm.channelLimit))) {
    referenceHarvestForm.channelLimit = Number(hotspotForm.channelLimit)
  }
  if (Number.isFinite(Number(hotspotForm.sortTypeChoice))) {
    referenceHarvestForm.sortTypeChoice = Number(hotspotForm.sortTypeChoice)
  }
  if (Number.isFinite(Number(hotspotForm.noteTime))) {
    referenceHarvestForm.noteTime = Number(hotspotForm.noteTime)
  }
  referenceHarvestForm.forceDetail = hotspotForm.forceDetail
}

const applyProjectStrategyDefaults = (project) => {
  if (!project) return
  if (!strategyForm.keywordsText.trim()) {
    const keywords = [
      project.track,
      ...(Array.isArray(project.strategy_config?.auto_hotspot?.keywords) ? project.strategy_config.auto_hotspot.keywords : []),
    ].filter(Boolean)
    strategyForm.keywordsText = [...new Set(keywords)].slice(0, 5).join('\n')
  }
  if (!strategyForm.audience && project.target_audience) {
    strategyForm.audience = project.target_audience
  }
  if (!strategyForm.promise && project.goal) {
    strategyForm.promise = project.goal
  }
  if (!strategyForm.coverHook && project.track) {
    strategyForm.coverHook = `${project.track}避坑清单`
  }
}

const applyWorkspace = (payload = {}) => {
  workspace.project = payload.project || null
  workspace.references = payload.references || []
  workspace.analyses = payload.analyses || []
  workspace.personas = payload.personas || []
  workspace.briefs = payload.briefs || []
  workspace.drafts = payload.drafts || []
  workspace.playbooks = payload.playbooks || []
  workspace.dispatches = payload.dispatches || []
  workspace.dispatchSummary = payload.dispatch_summary || {
    total: 0,
    queued: 0,
    publishing: 0,
    published: 0,
    failed: 0,
  }
  workspace.coverProjectId = payload.cover_project_id || null
  workspace.coverAnalyses = payload.cover_analyses || []
  workspace.coverGenerations = payload.cover_generations || []
  applyAutoHotspotConfig(workspace.project)
  applyProjectStrategyDefaults(workspace.project)

  if (selectedPersonaId.value && !workspace.personas.some((item) => item.id === selectedPersonaId.value)) {
    selectedPersonaId.value = workspace.personas[0]?.id || null
  }
  if (!selectedPersonaId.value && workspace.personas.length) {
    selectedPersonaId.value = workspace.personas[0].id
  }

  if (selectedBriefId.value && !workspace.briefs.some((item) => item.id === selectedBriefId.value)) {
    selectedBriefId.value = workspace.briefs[0]?.id || null
  }
  if (!selectedBriefId.value && workspace.briefs.length) {
    selectedBriefId.value = workspace.briefs[0].id
  }

  if (selectedDraftId.value && !workspace.drafts.some((item) => item.id === selectedDraftId.value)) {
    selectedDraftId.value = workspace.drafts[0]?.id || null
  }
  if (!selectedDraftId.value && workspace.drafts.length) {
    handleDraftSelect(workspace.drafts[0].id, false)
  }
  if (selectedDraftId.value) {
    const activeDraft = workspace.drafts.find((item) => item.id === selectedDraftId.value)
    if (activeDraft) {
      fillEditorFromDraft(activeDraft)
    }
  }

  if (!workspace.drafts.length) {
    selectedDraftId.value = null
    resetEditor()
  }
}

const accountOptionLabel = (account) => {
  const base = formatBusinessDisplayNameOrFallback(
    account.current_name || account.display_name || account.nickname || account.xhs_user_id,
    `账号 ${account.id}`
  )
  return `${base} · 席位 ${account.current_slot_index || '--'} · ${account.proxy_region || '未识别地区'}`
}

const projectOptionLabel = (project) => {
  const name = project?.name || '未命名项目'
  const referenceCount = Number(project?.stats?.reference_count || 0)
  const hotspotCount = Number(project?.stats?.hotspot_count || 0)
  const stats = []
  if (referenceCount > 0) stats.push(`${referenceCount} 对标`)
  if (hotspotCount > 0) stats.push(`${hotspotCount} 热点`)
  return stats.length ? `${name}（${stats.join(' · ')}）` : name
}

const draftStatusMeta = (status) => {
  const normalized = String(status || '').toLowerCase()
  if (normalized === 'published') return { label: '已发布', type: 'success' }
  if (normalized === 'failed') return { label: '发布失败', type: 'danger' }
  if (normalized === 'queued' || normalized === 'publishing' || normalized === 'dispatched') return { label: '已指派', type: 'warning' }
  if (normalized === 'ready') return { label: '待发布', type: 'info' }
  return { label: '草稿', type: 'info' }
}

const truncateText = (text, limit = 120) => {
  const value = String(text || '').replace(/\s+/g, ' ').trim()
  if (value.length <= limit) return value
  return `${value.slice(0, limit)}...`
}

const formatTime = (value) => {
  if (!value) return '--'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '--'
  return `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

const analysisByReferenceId = (referenceId) => {
  return workspace.analyses.find((item) => item.analysis_type === 'single' && item.reference_note_id === referenceId) || null
}

const hotspotStatusMeta = (status) => {
  const normalized = String(status || '').toLowerCase()
  if (normalized === 'generated') return { label: '已生成草稿', type: 'success' }
  if (normalized === 'imported') return { label: '已导入对标', type: 'success' }
  return { label: '已采集', type: 'warning' }
}

const hotspotJobStatusMeta = (status) => {
  const normalized = String(status || '').toLowerCase()
  if (normalized === 'success') return { label: '成功', type: 'success' }
  if (normalized === 'partial') return { label: '部分成功', type: 'warning' }
  if (normalized === 'failed') return { label: '失败', type: 'danger' }
  return { label: '运行中', type: 'info' }
}

const autoRunStatusMeta = (status) => {
  const normalized = String(status || '').toLowerCase()
  if (normalized === 'success') return { label: '最近执行成功', type: 'success' }
  if (normalized === 'failed') return { label: '最近执行失败', type: 'danger' }
  if (normalized === 'empty') return { label: '最近无可用热点', type: 'warning' }
  return { label: '尚未自动运行', type: 'info' }
}

const hotspotEngagementText = (item) => {
  const engagement = item?.engagement || {}
  const liked = Number(engagement.liked_count || engagement.likedCount || 0)
  const collected = Number(engagement.collected_count || engagement.collectedCount || 0)
  const comment = Number(engagement.comment_count || engagement.commentCount || 0)
  return `赞 ${liked} · 藏 ${collected} · 评 ${comment}`
}

const formatMetricCount = (value) => {
  const count = Number(value || 0)
  if (!Number.isFinite(count)) return '0'
  if (count >= 10000) return `${(count / 10000).toFixed(count >= 100000 ? 0 : 1)}w`
  if (count >= 1000) return `${(count / 1000).toFixed(count >= 10000 ? 0 : 1)}k`
  return String(count)
}

const hotspotMetric = (item, key) => {
  const engagement = item?.engagement || {}
  return Number(
    engagement?.[key]
    || engagement?.[key.replace(/_([a-z])/g, (_, char) => char.toUpperCase())]
    || 0
  )
}

const normalizeHotspotAssetUrl = (url) => {
  const value = String(url || '').trim()
  if (!value) return ''
  if (value.startsWith('//')) return `https:${value}`
  if (value.startsWith('http://')) return value.replace(/^http:\/\//i, 'https://')
  return value
}

const isXhsAssetUrl = (url) => {
  try {
    const parsed = new URL(normalizeHotspotAssetUrl(url))
    return /(^|\.)(xhscdn|rednotecdn|xiaohongshu)\.com$/i.test(parsed.hostname)
  } catch (error) {
    return false
  }
}

const hotspotImageSrc = (url) => {
  const value = normalizeHotspotAssetUrl(url)
  if (!value) return ''
  if (value.startsWith('/api/') || value.startsWith('data:') || value.startsWith('blob:')) return value
  if (!isXhsAssetUrl(value)) return value
  return `/api/v1/xhs-hotspots/image-proxy?url=${encodeURIComponent(value)}`
}

const handleHotspotAssetError = (event, rawUrl) => {
  const target = event?.target
  if (!target) return
  const raw = normalizeHotspotAssetUrl(rawUrl)
  if (raw && target.dataset?.fallbackTried !== '1' && target.src !== raw) {
    target.dataset.fallbackTried = '1'
    target.src = raw
    return
  }
  target.style.visibility = 'hidden'
}

const hotspotImageList = (item) => {
  const sourceMeta = item?.source_meta || {}
  const metaImages = Array.isArray(sourceMeta.image_urls) ? sourceMeta.image_urls : []
  return [...new Set(
    [
      item?.cover_image_url,
      sourceMeta.cover_image_url,
      sourceMeta.cover,
      ...((item?.image_urls || []).map((url) => String(url || '').trim())),
      ...(metaImages.map((url) => String(url || '').trim())),
    ].map(normalizeHotspotAssetUrl).filter(Boolean)
  )]
}

const hotspotPrimaryImage = (item) => hotspotImageList(item)[0] || ''

const hotspotExtraImages = (item) => hotspotImageList(item).slice(1, 5)

const hotspotAuthorAvatar = (item) => normalizeHotspotAssetUrl(item?.source_meta?.author_avatar_url || '')

const hotspotComments = (item) => {
  const comments = Array.isArray(item?.comment_preview)
    ? item.comment_preview
    : Array.isArray(item?.source_meta?.comment_preview)
      ? item.source_meta.comment_preview
      : []
  return comments
    .map((comment, index) => ({
      id: comment?.id || `${index}`,
      user_name: String(comment?.user_name || comment?.nickname || '').trim(),
      user_avatar_url: normalizeHotspotAssetUrl(comment?.user_avatar_url || comment?.avatar_url || ''),
      content: String(comment?.content || '').trim(),
      like_count: Number(comment?.like_count || 0),
    }))
    .filter((comment) => comment.content)
    .slice(0, 3)
}

const hotspotAuthorInitial = (item) => {
  const value = String(item?.author_name || item?.title || '热').trim()
  return value.slice(0, 1).toUpperCase()
}

const normalizeHotspotBody = (value, { stripTopics = false, singleLine = false } = {}) => {
  let text = String(value || '')
    .replace(/\[(话题|超话|地点|表情|用户)\]/g, '')
    .replace(/[\u200B-\u200D\uFEFF]/g, '')
    .replace(/\r/g, '')

  if (stripTopics) {
    text = text.replace(/#[^#\n]+#/g, ' ')
  }

  text = text
    .replace(/\n{3,}/g, '\n\n')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\s+([,.!?，。！？])/g, '$1')
    .trim()

  if (singleLine) {
    text = text.replace(/\n+/g, ' ')
  }
  return text
}

const hotspotBodyDisplay = (item) => {
  const value = normalizeHotspotBody(item?.body_text || '')
  return value || '正文详情暂未抓到，可以先点“重新补全”继续抓取。'
}

const hotspotBodySummary = (item) => {
  const body = normalizeHotspotBody(item?.body_text || '', { stripTopics: true, singleLine: true })
  if (!body) return '正文还没抓完整，建议先补全后再判断是否值得导入。'
  return body.length > 84 ? `${body.slice(0, 84)}…` : body
}

const hotspotNoteTypeLabel = (item) => {
  const type = String(item?.source_meta?.note_type || '').trim().toLowerCase()
  if (type === 'video') return '视频笔记'
  if (type === 'normal') return '图文笔记'
  return '热点笔记'
}

const hotspotCompletenessMeta = (item) => {
  const hasImage = hotspotImageList(item).length > 0
  const hasBody = normalizeHotspotBody(item?.body_text || '', { stripTopics: true, singleLine: true }).length > 0
  const hasMetric = ['liked_count', 'collected_count', 'comment_count'].some((key) => hotspotMetric(item, key) > 0)
  if (hasImage && hasBody && hasMetric) return { label: '已补全', type: 'success' }
  if (!hasImage) return { label: '缺封面', type: 'danger' }
  if (!hasBody) return { label: '缺正文', type: 'warning' }
  if (!hasMetric) return { label: '缺互动', type: 'info' }
  return { label: '待补全', type: 'warning' }
}

const handleActiveHotspot = (hotspotId) => {
  activeHotspotId.value = hotspotId
}

const handlePrimaryFlowAction = () => {
  const action = primaryFlowAction.value
  if (action.action === 'create-project') {
    createProjectDialogVisible.value = true
    return
  }
  if (action.tab) {
    activeTab.value = action.tab
  }
}

const resetEditor = () => {
  editor.title = ''
  editor.bodyText = ''
  editor.topicsText = ''
  editor.coverImageUrl = ''
  editor.imageUrlsText = ''
  showRawAssetFields.value = false
  selectedAccountId.value = null
}

const fillEditorFromDraft = (draft) => {
  editor.title = draft.title || ''
  editor.bodyText = draft.body_text || ''
  editor.topicsText = (draft.topics || []).map((item) => `#${item}`).join('\n')
  editor.coverImageUrl = draft.cover_image_url || ''
  setEditorImageUrls(draft.image_urls || [])
  selectedAccountId.value = draft.dispatch_account_id || null
}

const handleDraftSelect = (draftId, switchTab = true) => {
  selectedDraftId.value = draftId
  const draft = workspace.drafts.find((item) => item.id === draftId)
  if (draft) {
    fillEditorFromDraft(draft)
    if (switchTab) activeTab.value = 'publish'
  }
}

const handleRemoveEditorImage = (index) => {
  const nextImages = [...previewImages.value]
  nextImages.splice(index, 1)
  setEditorImageUrls(nextImages)
}

const handleCoverUpload = async (option) => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    option?.onError?.(new Error('draft required'))
    return
  }
  uploadingCoverAsset.value = true
  try {
    const asset = await uploadAccountOpsAsset(option.file, 'content-studio-cover')
    await handleApplyCoverAsset(null, asset.public_url || asset.absolute_path || '')
    option?.onSuccess?.(asset)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '上传封面失败')
    option?.onError?.(error)
  } finally {
    uploadingCoverAsset.value = false
  }
}

const handleBodyImageUpload = async (option) => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    option?.onError?.(new Error('draft required'))
    return
  }
  uploadingBodyAssets.value = true
  try {
    const asset = await uploadAccountOpsAsset(option.file, 'content-studio-image')
    await handleApplyBodyImage(null, asset.public_url || asset.absolute_path || '', 'append')
    option?.onSuccess?.(asset)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '上传正文图片失败')
    option?.onError?.(error)
  } finally {
    uploadingBodyAssets.value = false
  }
}

const toggleReferenceSelection = (referenceId) => {
  if (selectedReferenceIds.value.includes(referenceId)) {
    selectedReferenceIds.value = selectedReferenceIds.value.filter((item) => item !== referenceId)
  } else {
    selectedReferenceIds.value = [...selectedReferenceIds.value, referenceId]
  }
}

const toggleHotspotSelection = (hotspotId) => {
  if (selectedHotspotIds.value.includes(hotspotId)) {
    selectedHotspotIds.value = selectedHotspotIds.value.filter((item) => item !== hotspotId)
  } else {
    selectedHotspotIds.value = [...selectedHotspotIds.value, hotspotId]
  }
}

const handleAutoSelectReferences = () => {
  if (!workspace.references.length) {
    ElMessage.warning('请先导入对标')
    activeTab.value = 'references'
    return
  }
  selectedReferenceIds.value = defaultReferenceIds.value
  ElMessage.success(`已选择 ${selectedReferenceIds.value.length} 篇对标`)
}

const handleApplyStrategyToWorkflow = () => {
  const keywordsText = strategyForm.keywordsText.trim()
  const audience = strategyForm.audience.trim()
  const painPoint = strategyForm.painPoint.trim()
  const scene = strategyForm.scene.trim()
  const promise = strategyForm.promise.trim()
  const coverHook = strategyForm.coverHook.trim()
  const structure = strategyForm.structure.trim()
  const mustInclude = [
    painPoint && `明确痛点：${painPoint}`,
    scene && `使用场景：${scene}`,
    promise && `点击承诺：${promise}`,
    coverHook && `封面钩子：${coverHook}`,
    structure && `正文结构：${structure}`,
  ].filter(Boolean)

  if (keywordsText) {
    hotspotForm.keywordsText = keywordsText
    referenceHarvestForm.keywordsText = keywordsText
  }
  if (audience) briefForm.audience = audience
  if (promise) briefForm.goal = promise
  if (coverHook) {
    briefForm.topic = coverHook
    coverForm.titleOverride = coverHook
  } else if (strategyKeywords.value[0]) {
    briefForm.topic = strategyKeywords.value[0]
  }
  if (painPoint || promise) {
    coverForm.benefit = promise || painPoint
  }
  briefForm.innovationStrategy = `对标只借结构和情绪，不搬运案例；围绕${painPoint || '用户痛点'}给出可执行答案。`
  briefForm.ctaStyle = scene.includes('私信') ? '私信' : '收藏'
  briefForm.evidenceStyle = structure.includes('清单') ? '清单/步骤' : '经验/案例/步骤'
  briefForm.mustIncludeText = [...new Set([
    ...parseLines(briefForm.mustIncludeText),
    ...mustInclude,
  ])].join('\n')
  briefForm.mustAvoidText = [...new Set([
    ...parseLines(briefForm.mustAvoidText),
    '不要照搬对标原文或案例',
    '不要写泛泛而谈的空话',
    '不要标题党但正文兑现不了',
  ])].join('\n')
  coverForm.visualPreference = coverForm.visualPreference || '小红书真实感、信息明确、封面一眼能读懂'
  coverForm.preferredHeadlineStyle = coverForm.preferredHeadlineStyle || '痛点型 / 清单型 / 对比型'
  bodyImageForm.sceneHint = bodyImageForm.sceneHint || scene || '真实使用场景'
  bodyImageForm.promptFocus = bodyImageForm.promptFocus || [painPoint, promise].filter(Boolean).join('，')
  showHarvestSettings.value = true
  ElMessage.success('已把笔记策略同步到采集、简报和封面表单')
}

const handleOpenReferenceResearch = () => {
  handleApplyStrategyToWorkflow()
  activeTab.value = workspace.references.length ? 'references' : 'hotspots'
  if (!workspace.references.length && !hotspotBoard.items.length) {
    ElMessage.info('先按关键词采集热点，再把合适的笔记导入对标')
  }
}

const handleReferenceImageSelected = (event) => {
  const file = event?.target?.files?.[0] || null
  referenceImageFile.value = file
}

const updateDraftInWorkspace = (draft) => {
  workspace.drafts = workspace.drafts.map((item) => (item.id === draft.id ? draft : item))
  if (!workspace.drafts.some((item) => item.id === draft.id)) {
    workspace.drafts.unshift(draft)
  }
  if (selectedDraftId.value === draft.id) {
    fillEditorFromDraft(draft)
  }
}

const loadProjectReview = async (projectId) => {
  if (!projectId) return
  loadingReview.value = true
  try {
    const response = await fetchContentProjectReview(projectId)
    projectReview.value = response.data || null
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '加载项目复盘失败')
  } finally {
    loadingReview.value = false
  }
}

const loadHotspots = async (projectId) => {
  if (!projectId) return
  loadingHotspots.value = true
  try {
    const response = await fetchProjectHotspots(projectId)
    applyHotspotBoard(response.data || {})
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '加载热点池失败')
  } finally {
    loadingHotspots.value = false
  }
}

const loadWorkspace = async (projectId) => {
  if (!projectId) return
  loadingWorkspace.value = true
  pageError.value = ''
  try {
    const response = await fetchContentProjectWorkspace(projectId)
    applyWorkspace(response.data || {})
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '内容工坊项目加载失败')
  } finally {
    loadingWorkspace.value = false
  }
}

const loadBootstrap = async () => {
  loadingBootstrap.value = true
  try {
    const [bootstrap, accountBootstrap] = await Promise.all([
      fetchContentStudioBootstrap(),
      fetchAccountOpsBootstrap(),
    ])
    projects.value = bootstrap.data?.projects || []
    publishableAccounts.value = (accountBootstrap.data?.accounts || [])
      .filter((item) => item.operation_flags?.can_publish)
      .sort((left, right) => String(left.current_name || '').localeCompare(String(right.current_name || ''), 'zh-CN'))

    if (projects.value.length) {
      const availableIds = new Set(projects.value.map((item) => Number(item.id)))
      const queryProjectId = parseProjectId(route.query.project_id) || parseProjectId(route.query.projectId)
      const storedProjectId = readStoredProjectId()
      const bestReferenceProject = [...projects.value]
        .filter((item) => Number(item.stats?.reference_count || 0) > 0)
        .sort((left, right) => (
          Number(right.stats?.reference_count || 0) - Number(left.stats?.reference_count || 0)
          || Number(right.stats?.hotspot_count || 0) - Number(left.stats?.hotspot_count || 0)
          || Number(right.id || 0) - Number(left.id || 0)
        ))[0]
      const resolvedProjectId = [queryProjectId, activeProjectId.value, storedProjectId, bestReferenceProject?.id, projects.value[0]?.id]
        .map(parseProjectId)
        .find((projectId) => projectId && availableIds.has(projectId))
      if (resolvedProjectId) {
        setActiveProjectId(resolvedProjectId)
      }
    }
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '内容工坊初始化失败')
  } finally {
    loadingBootstrap.value = false
  }
}

const refreshAll = async () => {
  await loadBootstrap()
  if (activeProjectId.value) {
    await loadWorkspace(activeProjectId.value)
    if (activeTab.value === 'hotspots') {
      await loadHotspots(activeProjectId.value)
    }
    if (activeTab.value === 'review') {
      await loadProjectReview(activeProjectId.value)
    }
  }
}

const handleProjectSelect = async (projectId) => {
  setActiveProjectId(projectId)
  selectedHotspotIds.value = []
  selectedReferenceIds.value = []
  await loadWorkspace(projectId)
  if (activeTab.value === 'hotspots') {
    await loadHotspots(projectId)
  }
  if (activeTab.value === 'review') {
    await loadProjectReview(projectId)
  }
}

const handleCreateProject = async () => {
  if (!newProjectForm.name.trim()) {
    ElMessage.warning('请先填写项目名称')
    return
  }
  creatingProject.value = true
  try {
    const response = await createContentProject({
      name: newProjectForm.name,
      track: newProjectForm.track,
      target_audience: newProjectForm.targetAudience,
      goal: newProjectForm.goal,
    })
    projects.value.unshift(response.data)
    createProjectDialogVisible.value = false
    newProjectForm.name = ''
    newProjectForm.track = ''
    newProjectForm.targetAudience = ''
    newProjectForm.goal = ''
    setActiveProjectId(response.data.id)
    await loadWorkspace(response.data.id)
    if (activeTab.value === 'hotspots') {
      await loadHotspots(response.data.id)
    }
    if (activeTab.value === 'review') {
      await loadProjectReview(response.data.id)
    }
    ElMessage.success('项目已创建')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '创建内容项目失败')
  } finally {
    creatingProject.value = false
  }
}

const handleHarvestHotspots = async () => {
  if (!activeProjectId.value) {
    ElMessage.warning('请先选择一个项目')
    return
  }
  harvestingHotspots.value = true
  try {
    const response = await harvestProjectHotspots({
      project_id: activeProjectId.value,
      keywords: parseLines(hotspotForm.keywordsText),
      channels: parseLines(hotspotForm.channelsText),
      keyword_limit: hotspotForm.keywordLimit,
      channel_limit: hotspotForm.channelLimit,
      sort_type_choice: hotspotForm.sortTypeChoice,
      note_time: hotspotForm.noteTime,
      force_detail: hotspotForm.forceDetail,
    })
    await loadHotspots(activeProjectId.value)
    const summary = response.data?.summary || {}
    const detailText = hotspotForm.forceDetail ? '，已补正文和评论' : '，当前为快速候选模式'
    ElMessage.success(`热点采集完成：新增 ${summary.created_count || 0} 条，更新 ${summary.updated_count || 0} 条${detailText}`)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '采集热点失败')
  } finally {
    harvestingHotspots.value = false
  }
}

const handleHydrateHotspots = async () => {
  if (!activeProjectId.value) {
    ElMessage.warning('请先选择一个项目')
    return
  }
  hydratingHotspots.value = true
  try {
    const response = await hydrateProjectHotspots({
      project_id: activeProjectId.value,
      hotspot_ids: selectedHotspotIds.value,
      limit: 12,
    })
    await loadHotspots(activeProjectId.value)
    const summary = response.data?.summary || {}
    ElMessage.success(`已补全 ${summary.updated_count || 0} 条热点详情`)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '补全热点详情失败')
  } finally {
    hydratingHotspots.value = false
  }
}

const handleHydrateSingleHotspot = async (hotspotId) => {
  selectedHotspotIds.value = [hotspotId]
  await handleHydrateHotspots()
  activeHotspotId.value = hotspotId
}

const handleImportHotspots = async () => {
  if (!activeProjectId.value || !selectedHotspotIds.value.length) {
    ElMessage.warning('请先选中至少一条热点')
    return
  }
  importingHotspots.value = true
  try {
    const response = await importProjectHotspots({
      project_id: activeProjectId.value,
      hotspot_ids: selectedHotspotIds.value,
    })
    await Promise.all([
      loadHotspots(activeProjectId.value),
      loadWorkspace(activeProjectId.value),
    ])
    const summary = response.data?.summary || {}
    ElMessage.success(`已导入对标：新增 ${summary.imported_count || 0} 条，已存在 ${summary.existing_count || 0} 条`)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '导入热点到对标库失败')
  } finally {
    importingHotspots.value = false
  }
}

const handleImportSingleHotspot = async (hotspotId) => {
  selectedHotspotIds.value = [hotspotId]
  await handleImportHotspots()
}

const handleSaveAutoHotspotConfig = async () => {
  if (!workspace.project?.id) {
    ElMessage.warning('请先选择项目')
    return
  }
  savingAutoHotspotConfig.value = true
  try {
    const strategyConfig = {
      ...(workspace.project.strategy_config || {}),
      auto_hotspot: {
        ...(workspace.project.strategy_config?.auto_hotspot || {}),
        enabled: autoHotspotForm.enabled,
        daily_hour: Number(autoHotspotForm.dailyHour || 9),
        daily_minute: Number(autoHotspotForm.dailyMinute || 0),
        top_hotspots: Number(autoHotspotForm.topHotspots || 3),
        keywords: parseLines(hotspotForm.keywordsText),
        channels: parseLines(hotspotForm.channelsText),
        keyword_limit: Number(hotspotForm.keywordLimit || 6),
        channel_limit: Number(hotspotForm.channelLimit || 6),
        sort_type_choice: Number(hotspotForm.sortTypeChoice || 2),
        note_time: Number(hotspotForm.noteTime || 0),
        force_detail: hotspotForm.forceDetail,
        variant_count: Number(autoHotspotForm.variantCount || 3),
        word_limit: Number(autoHotspotForm.wordLimit || 300),
        strict_mode: autoHotspotForm.strictMode,
        length_target: Number(autoHotspotForm.wordLimit || 300),
      },
    }
    const response = await updateContentProject(workspace.project.id, {
      strategy_config: strategyConfig,
    })
    workspace.project = response.data
    projects.value = projects.value.map((item) => (item.id === response.data.id ? response.data : item))
    applyAutoHotspotConfig(response.data)
    ElMessage.success('自动热点配置已保存')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '保存自动热点配置失败')
  } finally {
    savingAutoHotspotConfig.value = false
  }
}

const handleGenerateDraftsFromHotspots = async () => {
  if (!activeProjectId.value) {
    ElMessage.warning('请先选择项目')
    return
  }
  if (!hasUsableHotspots.value) {
    ElMessage.warning('请先采集热点，再按热度生成草稿')
    return
  }
  generatingHotspotDrafts.value = true
  try {
    const response = await generateDraftsFromHotspots({
      project_id: activeProjectId.value,
      hotspot_ids: selectedHotspotIds.value,
      top_n: Number(autoHotspotForm.topHotspots || 3),
      variant_count: Number(autoHotspotForm.variantCount || 3),
      word_limit: Number(autoHotspotForm.wordLimit || 300),
      strict_mode: autoHotspotForm.strictMode,
      length_target: Number(autoHotspotForm.wordLimit || 300),
    })
    await Promise.all([
      loadWorkspace(activeProjectId.value),
      loadHotspots(activeProjectId.value),
    ])
    const firstDraftId = response.data?.drafts?.[0]?.id
    if (firstDraftId) handleDraftSelect(firstDraftId, false)
    activeTab.value = firstDraftId ? 'publish' : 'create'
    const draftCount = Number(response.data?.summary?.draft_count || response.data?.drafts?.length || 0)
    if (draftCount > 0) {
      ElMessage.success(`已从热点生成 ${draftCount} 篇草稿`)
    } else {
      ElMessage.warning('这批热点还没有生成草稿，建议先补全热点详情后再试')
    }
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '根据热点生成草稿失败')
  } finally {
    generatingHotspotDrafts.value = false
  }
}

const handleRunAutoHotspotPipeline = async () => {
  if (!activeProjectId.value) {
    ElMessage.warning('请先选择项目')
    return
  }
  runningAutoHotspotPipeline.value = true
  try {
    const response = await runProjectAutoHotspotPipeline(activeProjectId.value)
    await Promise.all([
      loadWorkspace(activeProjectId.value),
      loadHotspots(activeProjectId.value),
    ])
    const firstDraftId = response.data?.pipeline?.drafts?.[0]?.id
    if (firstDraftId) handleDraftSelect(firstDraftId, false)
    activeTab.value = firstDraftId ? 'publish' : 'create'
    const draftCount = Number(response.data?.summary?.draft_count || response.data?.pipeline?.drafts?.length || 0)
    if (draftCount > 0) {
      ElMessage.success(`自动链路完成：生成 ${draftCount} 篇草稿`)
    } else {
      ElMessage.warning('自动链路完成，但没有生成可用草稿')
    }
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '执行自动热点链路失败')
  } finally {
    runningAutoHotspotPipeline.value = false
  }
}

const handleImportReferences = async () => {
  if (!activeProjectId.value || !referenceImportText.value.trim()) {
    ElMessage.warning('请先选择项目并粘贴对标链接')
    return
  }
  importingReferences.value = true
  try {
    const response = await importContentReferences({
      project_id: activeProjectId.value,
      raw_text: referenceImportText.value,
    })
    referenceImportText.value = ''
    await loadWorkspace(activeProjectId.value)
    const summary = response.data?.summary || {}
    ElMessage.success(`导入完成：新增 ${summary.imported_count || 0} 条，已存在 ${summary.existing_count || 0} 条`)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '导入对标失败')
  } finally {
    importingReferences.value = false
  }
}

const handleHarvestReferences = async () => {
  if (!activeProjectId.value) {
    ElMessage.warning('请先选择一个项目')
    return
  }
  harvestingReferences.value = true
  try {
    const response = await harvestContentReferences({
      project_id: activeProjectId.value,
      keywords: parseLines(referenceHarvestForm.keywordsText),
      channels: parseLines(referenceHarvestForm.channelsText),
      keyword_limit: Number(referenceHarvestForm.keywordLimit || 6),
      channel_limit: Number(referenceHarvestForm.channelLimit || 6),
      sort_type_choice: Number(referenceHarvestForm.sortTypeChoice || 2),
      note_time: Number(referenceHarvestForm.noteTime || 0),
      force_detail: referenceHarvestForm.forceDetail,
      import_top_n: Number(referenceHarvestForm.importTopN || 12),
    })
    await loadWorkspace(activeProjectId.value)
    await loadHotspots(activeProjectId.value)
    const summary = response.data?.summary || {}
    ElMessage.success(`已抓取并入库：新增 ${summary.imported_count || 0} 条，已存在 ${summary.existing_count || 0} 条`)
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '抓取爆款并导入对标失败')
  } finally {
    harvestingReferences.value = false
  }
}

const handleAnalyzeReference = async (referenceId) => {
  analyzingReferenceId.value = referenceId
  try {
    await analyzeContentReference(referenceId)
    await loadWorkspace(activeProjectId.value)
    ElMessage.success('已生成爆点分析')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '分析对标失败')
  } finally {
    analyzingReferenceId.value = null
  }
}

const handleAggregateAnalysis = async () => {
  if (!activeProjectId.value || !selectedReferenceIds.value.length) {
    ElMessage.warning('请先选中至少一篇对标')
    return
  }
  aggregatingAnalysis.value = true
  try {
    await aggregateContentAnalyses({
      project_id: activeProjectId.value,
      reference_ids: selectedReferenceIds.value,
    })
    await loadWorkspace(activeProjectId.value)
    ElMessage.success('已完成聚合分析')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '批量聚合分析失败')
  } finally {
    aggregatingAnalysis.value = false
  }
}

const handleExtractPersona = async (shared) => {
  const referenceIds = effectiveReferenceIds.value
  if (!activeProjectId.value || !referenceIds.length) {
    ElMessage.warning('请先导入或选中至少一篇对标')
    return
  }
  extractingPersona.value = true
  try {
    const response = await extractContentPersona({
      project_id: activeProjectId.value,
      reference_ids: referenceIds,
      name: personaExtractName.value,
      is_shared: shared,
    })
    personaExtractName.value = ''
    await loadWorkspace(activeProjectId.value)
    selectedPersonaId.value = response.data?.id || selectedPersonaId.value
    ElMessage.success(shared ? '已保存为共享人设' : '已保存为项目人设')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '提取人设失败')
  } finally {
    extractingPersona.value = false
  }
}

const handleGenerateBrief = async () => {
  const referenceIds = effectiveReferenceIds.value
  if (!activeProjectId.value || !referenceIds.length) {
    ElMessage.warning('请先导入或选中对标后再生成简报')
    return
  }
  generatingBrief.value = true
  try {
    const response = await generateContentBrief({
      project_id: activeProjectId.value,
      reference_ids: referenceIds,
      persona_id: selectedPersonaId.value,
      name: briefForm.name,
      topic: briefForm.topic,
      goal: briefForm.goal,
      audience: briefForm.audience,
      content_type: briefForm.contentType,
      tone: briefForm.tone,
      innovation_strategy: briefForm.innovationStrategy,
      must_include: parseLines(briefForm.mustIncludeText),
      must_avoid: parseLines(briefForm.mustAvoidText),
      cta_style: briefForm.ctaStyle,
      evidence_style: briefForm.evidenceStyle,
      length_target: generationForm.wordLimit,
    })
    await loadWorkspace(activeProjectId.value)
    selectedBriefId.value = response.data?.id || selectedBriefId.value
    activeTab.value = 'create'
    ElMessage.success('已生成创新简报')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '生成创新简报失败')
  } finally {
    generatingBrief.value = false
  }
}

const handleGenerateDrafts = async () => {
  if (!activeProjectId.value || !selectedBriefId.value) {
    ElMessage.warning('请先生成或选择一个简报')
    return
  }
  generatingDrafts.value = true
  try {
    const response = await generateContentDrafts({
      project_id: activeProjectId.value,
      creative_brief_id: selectedBriefId.value,
      persona_id: selectedPersonaId.value,
      variant_count: generationForm.variantCount,
      word_limit: generationForm.wordLimit,
      strict_mode: generationForm.strictMode,
    })
    await loadWorkspace(activeProjectId.value)
    const firstDraftId = response.data?.drafts?.[0]?.id
    if (firstDraftId) handleDraftSelect(firstDraftId)
    ElMessage.success('已生成草稿')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '生成草稿失败')
  } finally {
    generatingDrafts.value = false
  }
}

const handleSaveDraft = async (showMessage = true) => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    return false
  }
  savingDraft.value = true
  try {
    const response = await updateContentDraft(selectedDraft.value.id, {
      title: editor.title,
      body_text: editor.bodyText,
      topics: parseLines(editor.topicsText),
      cover_image_url: editor.coverImageUrl,
      image_urls: previewImages.value,
      status: 'ready',
    })
    updateDraftInWorkspace(response.data)
    if (showMessage) ElMessage.success('草稿已保存')
    return true
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '保存草稿失败')
    return false
  } finally {
    savingDraft.value = false
  }
}

const handleDuplicateDraft = async (draftId) => {
  try {
    const response = await duplicateContentDraft(draftId)
    workspace.drafts.unshift(response.data)
    handleDraftSelect(response.data.id)
    ElMessage.success('已复制为新稿')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '复制草稿失败')
  }
}

const handleSyncDraft = async (draftId) => {
  syncingDraftId.value = draftId
  try {
    const response = await syncContentDraftDispatchStatus(draftId)
    updateDraftInWorkspace(response.data)
    if (activeProjectId.value) {
      await loadWorkspace(activeProjectId.value)
    }
    ElMessage.success('已同步草稿发布状态')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '同步草稿状态失败')
  } finally {
    syncingDraftId.value = null
  }
}

const handleDispatchDraft = async () => {
  if (!selectedDraft.value || !selectedAccountId.value) {
    ElMessage.warning('请先选择草稿和账号')
    return
  }
  const saved = await handleSaveDraft(false)
  if (!saved) return

  dispatching.value = true
  try {
    await createDirectPublishRecord({
      client_note_id: selectedDraft.value.client_note_id,
      source_project_id: `content-project-${activeProjectId.value}`,
      source_project_name: workspace.project?.name || '内容工坊',
      account_id: selectedAccountId.value,
      note_title: editor.title,
      note_body: editor.bodyText,
      topics: parseLines(editor.topicsText),
      cover_image: editor.coverImageUrl || undefined,
      image_urls: previewImages.value,
      timeout_seconds: 420,
    })
    await handleSyncDraft(selectedDraft.value.id)
    activeTab.value = 'publish'
    ElMessage.success('已提交到单账号发布链路')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '指派发布失败')
  } finally {
    dispatching.value = false
  }
}

const handleUseSuggestedTitle = (text) => {
  const value = String(text || '').trim()
  if (!value) return
  coverForm.titleOverride = value
  if (!editor.title) {
    editor.title = value
  }
}

const handleGenerateCover = async () => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    return
  }
  generatingCover.value = true
  try {
    const response = await generateContentDraftCover(selectedDraft.value.id, {
      aspect_ratio: coverForm.aspectRatio,
      image_count: coverForm.imageCount,
      style_strength: coverForm.styleStrength,
      title_override: coverForm.titleOverride || editor.title || undefined,
      subtitle: coverForm.subtitle || undefined,
      preferred_headline_style: coverForm.preferredHeadlineStyle || undefined,
      visual_preference: coverForm.visualPreference || undefined,
      benefit: coverForm.benefit || undefined,
      badges: parseLines(coverForm.badgesText),
      auto_apply_first: true,
    })
    if (response.data?.draft) {
      updateDraftInWorkspace(response.data.draft)
      fillEditorFromDraft(response.data.draft)
    }
    ElMessage.success('已生成封面底图和程序排版预览')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '生成封面失败')
  } finally {
    generatingCover.value = false
  }
}

const handleApplyCoverAsset = async (assetId, assetUrl) => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    return
  }
  applyingCoverAssetId.value = assetId || '__manual__'
  try {
    const response = await applyContentDraftCover(selectedDraft.value.id, {
      asset_id: assetId || undefined,
      asset_url: assetUrl || undefined,
    })
    updateDraftInWorkspace(response.data)
    fillEditorFromDraft(response.data)
    ElMessage.success('已应用为当前封面')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '应用封面失败')
  } finally {
    applyingCoverAssetId.value = null
  }
}

const handleGenerateBodyImages = async () => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    return
  }
  generatingBodyImages.value = true
  try {
    const response = await generateContentDraftImages(selectedDraft.value.id, {
      aspect_ratio: bodyImageForm.aspectRatio,
      image_count: bodyImageForm.imageCount,
      style_strength: bodyImageForm.styleStrength,
      visual_preference: bodyImageForm.visualPreference || undefined,
      scene_hint: bodyImageForm.sceneHint || undefined,
      prompt_focus: bodyImageForm.promptFocus || undefined,
      auto_apply_count: bodyImageForm.autoApplyCount,
      apply_mode: bodyImageForm.applyMode,
    })
    if (response.data?.draft) {
      updateDraftInWorkspace(response.data.draft)
      fillEditorFromDraft(response.data.draft)
    }
    const appliedCount = response.data?.applied_urls?.length || 0
    ElMessage.success(appliedCount ? `已生成正文配图，并自动写入 ${appliedCount} 张` : '已生成正文配图')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '生成正文配图失败')
  } finally {
    generatingBodyImages.value = false
  }
}

const handleApplyBodyImage = async (assetId, assetUrl, mode = 'append') => {
  if (!selectedDraft.value) {
    ElMessage.warning('请先选择一篇草稿')
    return
  }
  applyingBodyAssetId.value = assetId || '__manual__'
  try {
    const response = await applyContentDraftImage(selectedDraft.value.id, {
      asset_id: assetId || undefined,
      asset_url: assetUrl || undefined,
      mode,
    })
    updateDraftInWorkspace(response.data)
    fillEditorFromDraft(response.data)
    ElMessage.success(mode === 'replace' ? '已替换正文图片' : '已追加到正文图片')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '应用正文图片失败')
  } finally {
    applyingBodyAssetId.value = null
  }
}

const handleAnalyzeReferenceImage = async () => {
  if (!activeProjectId.value || !referenceImageFile.value) {
    ElMessage.warning('请先选择项目并上传参考图')
    return
  }
  analyzingReferenceImage.value = true
  try {
    await analyzeProjectReferenceImage(activeProjectId.value, {
      image: referenceImageFile.value,
      mode: referenceImageForm.mode,
      notes: referenceImageForm.notes || undefined,
      focus: parseLines(referenceImageForm.focusText),
    })
    referenceImageFile.value = null
    referenceImageForm.notes = ''
    referenceImageForm.focusText = ''
    await loadWorkspace(activeProjectId.value)
    ElMessage.success('已完成参考图拆词分析')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '参考图分析失败')
  } finally {
    analyzingReferenceImage.value = false
  }
}

const handleApplyPlaybook = (playbook) => {
  const briefTemplate = playbook?.brief_template || {}
  const coverTemplate = playbook?.cover_template || {}
  const imageTemplate = playbook?.image_template || {}

  briefForm.name = playbook?.name || briefForm.name
  briefForm.topic = briefTemplate.topic || briefForm.topic
  briefForm.goal = briefTemplate.goal || briefForm.goal
  briefForm.audience = briefTemplate.audience || briefForm.audience
  briefForm.contentType = briefTemplate.content_type || briefForm.contentType
  briefForm.tone = briefTemplate.tone || briefForm.tone
  briefForm.innovationStrategy = briefTemplate.innovation_strategy || briefForm.innovationStrategy
  briefForm.ctaStyle = briefTemplate.cta_style || briefForm.ctaStyle
  briefForm.evidenceStyle = briefTemplate.evidence_style || briefForm.evidenceStyle
  briefForm.mustIncludeText = Array.isArray(briefTemplate.must_include) ? briefTemplate.must_include.join('\n') : briefForm.mustIncludeText
  briefForm.mustAvoidText = Array.isArray(briefTemplate.must_avoid) ? briefTemplate.must_avoid.join('\n') : briefForm.mustAvoidText

  coverForm.titleOverride = coverTemplate.title_override || coverForm.titleOverride
  coverForm.visualPreference = coverTemplate.visual_preference || coverForm.visualPreference
  coverForm.preferredHeadlineStyle = coverTemplate.preferred_headline_style || coverForm.preferredHeadlineStyle
  coverForm.benefit = coverTemplate.benefit || coverForm.benefit
  coverForm.badgesText = Array.isArray(coverTemplate.badges) ? coverTemplate.badges.filter(Boolean).join('\n') : coverForm.badgesText
  coverForm.aspectRatio = coverTemplate.aspect_ratio || coverForm.aspectRatio
  coverForm.styleStrength = coverTemplate.style_strength || coverForm.styleStrength

  bodyImageForm.visualPreference = imageTemplate.visual_preference || bodyImageForm.visualPreference
  bodyImageForm.sceneHint = imageTemplate.scene_hint || bodyImageForm.sceneHint
  bodyImageForm.promptFocus = imageTemplate.prompt_focus || bodyImageForm.promptFocus
  bodyImageForm.aspectRatio = imageTemplate.aspect_ratio || bodyImageForm.aspectRatio
  bodyImageForm.styleStrength = imageTemplate.style_strength || bodyImageForm.styleStrength
  bodyImageForm.applyMode = imageTemplate.apply_mode || bodyImageForm.applyMode
  bodyImageForm.autoApplyCount = imageTemplate.auto_apply_count || bodyImageForm.autoApplyCount

  activeTab.value = 'create'
  ElMessage.success('已把模板回填到创作表单')
}

const handleSuggestPlaybook = async (shared = false) => {
  if (!activeProjectId.value) {
    ElMessage.warning('请先选择项目')
    return
  }
  creatingPlaybook.value = true
  try {
    const response = await suggestContentProjectPlaybook(activeProjectId.value, {
      is_shared: shared,
    })
    await loadWorkspace(activeProjectId.value)
    if (activeTab.value === 'review') {
      await loadProjectReview(activeProjectId.value)
    }
    if (response.data) {
      handleApplyPlaybook(response.data)
    }
    ElMessage.success(shared ? '已沉淀为共享模板' : '已沉淀为项目模板')
  } catch (error) {
    pageError.value = normalizeApiErrorMessage(error, '沉淀模板失败')
  } finally {
    creatingPlaybook.value = false
  }
}

onMounted(async () => {
  await loadBootstrap()
  if (activeProjectId.value) {
    await loadWorkspace(activeProjectId.value)
    if (activeTab.value === 'hotspots') {
      await loadHotspots(activeProjectId.value)
    }
    if (activeTab.value === 'review') {
      await loadProjectReview(activeProjectId.value)
    }
  } else {
    resetEditor()
  }
})
</script>

<style scoped>
.content-studio-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.studio-hero,
.studio-toolbar,
.panel-card,
.studio-main,
.studio-preview,
.analysis-callout {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 20px;
  box-shadow: 0 10px 30px rgba(15, 23, 42, 0.04);
}

.studio-hero {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(340px, 0.92fr);
  align-items: stretch;
  gap: 18px;
  min-height: 308px;
  padding: 22px 24px;
  position: relative;
  overflow: hidden;
  border: 1px solid rgba(17, 24, 39, 0.08);
  border-radius: 30px;
  background:
    linear-gradient(135deg, rgba(18, 22, 33, 0.98), rgba(28, 32, 45, 0.96) 48%, rgba(63, 44, 14, 0.92));
  box-shadow: 0 28px 60px rgba(17, 24, 39, 0.16);
}

.studio-hero::after {
  content: '';
  position: absolute;
  top: -72px;
  right: -64px;
  width: 220px;
  height: 220px;
  border-radius: 999px;
  background: radial-gradient(circle, rgba(250, 204, 21, 0.26), rgba(228, 160, 58, 0.08) 48%, transparent 72%);
  pointer-events: none;
}

.studio-hero__copy,
.studio-hero__side {
  position: relative;
  z-index: 1;
}

.studio-hero__copy {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 14px;
  min-height: 100%;
}

.studio-hero__eyebrow,
.studio-toolbar__section {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.08);
  color: #f4c166;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.studio-hero__copy h2 {
  margin: 0;
  max-width: 10em;
  color: #ffffff;
  font-size: clamp(32px, 4vw, 44px);
  line-height: 1.02;
  letter-spacing: -0.05em;
}

.studio-hero__copy p,
.studio-toolbar__empty {
  color: rgba(255, 255, 255, 0.72);
  font-size: 14px;
  line-height: 1.8;
}

.studio-hero__pill-row,
.studio-hero__actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.studio-hero__pill {
  display: inline-flex;
  align-items: center;
  min-height: 34px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.08);
  color: rgba(255, 255, 255, 0.88);
  font-size: 12px;
  font-weight: 700;
}

.studio-hero__side {
  display: grid;
  gap: 14px;
  align-content: start;
  min-height: 100%;
}

.studio-hero__field,
.studio-hero__stat {
  padding: 16px 18px;
  border-radius: 22px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.08);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(10px);
}

.studio-hero__field {
  display: grid;
  gap: 10px;
}

.studio-hero__field > span,
.studio-hero__stat span {
  color: rgba(255, 255, 255, 0.54);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.studio-hero__project {
  width: 100%;
}

.studio-hero__stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.studio-hero__stat {
  min-height: 116px;
  display: grid;
  align-content: start;
  gap: 10px;
}

.studio-hero__stat strong {
  color: #ffffff;
  font-size: 24px;
  line-height: 1.08;
  letter-spacing: -0.04em;
}

.studio-hero__stat small {
  color: rgba(255, 255, 255, 0.7);
  font-size: 12px;
  line-height: 1.7;
}

.studio-toolbar,
.panel-subtitle,
.reference-meta p,
.analysis-block p,
.dispatch-error,
small {
  color: #6b7280;
}

.studio-toolbar,
.studio-toolbar__actions,
.studio-toolbar__meta,
.inline-actions,
.publish-row__actions,
.dialog-footer,
.editor-meta-row,
 .analysis-pill-row {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.studio-toolbar {
  justify-content: space-between;
  padding: 10px 14px;
}

.studio-flow {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.studio-flow__step {
  min-width: 0;
  min-height: 86px;
  padding: 14px;
  border: 1px solid #eef2f7;
  border-radius: 18px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 4px 10px;
  align-items: start;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.04);
  transition: border-color 0.2s ease, box-shadow 0.2s ease, transform 0.2s ease;
}

.studio-flow__step:hover {
  border-color: #ffb6c2;
  transform: translateY(-1px);
}

.studio-flow__step span {
  grid-row: span 2;
  width: 28px;
  height: 28px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  font-weight: 800;
}

.studio-flow__step strong {
  color: #111827;
  font-size: 14px;
  line-height: 1.3;
}

.studio-flow__step small {
  color: #64748b;
  font-size: 12px;
  line-height: 1.45;
}

.studio-flow__step--done span {
  background: #fff1f4;
  color: #ff2442;
}

.studio-flow__step--active {
  border-color: #ff2442;
  box-shadow: 0 14px 28px rgba(255, 36, 66, 0.08);
}

.strategy-board {
  display: grid;
  gap: 16px;
  padding: 18px;
  border: 1px solid #e8edf3;
  border-radius: 24px;
  background: #fff;
  box-shadow: 0 14px 34px rgba(15, 23, 42, 0.05);
}

.strategy-board__head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
}

.strategy-board__eyebrow {
  color: #ff2442;
  font-size: 12px;
  font-weight: 800;
}

.strategy-board h3 {
  margin: 4px 0 6px;
  color: #111827;
  font-size: 24px;
  line-height: 1.15;
}

.strategy-board p,
.strategy-output p {
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
}

.strategy-board__actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.strategy-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 16px;
  align-items: start;
}

.strategy-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.strategy-field {
  display: grid;
  gap: 7px;
  color: #475569;
  font-size: 12px;
  font-weight: 700;
}

.strategy-field--wide {
  grid-row: span 2;
}

.strategy-aside,
.strategy-checklist,
.strategy-output,
.strategy-mini {
  display: grid;
  gap: 10px;
}

.strategy-checklist,
.strategy-output,
.strategy-mini {
  padding: 12px;
  border-radius: 16px;
  background: #f8fafc;
  border: 1px solid #edf2f7;
}

.strategy-checklist__title {
  color: #111827;
  font-size: 13px;
  font-weight: 800;
}

.strategy-checkline {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  color: #475569;
  font-size: 12px;
  line-height: 1.5;
}

.strategy-mini strong {
  color: #111827;
  font-size: 13px;
  line-height: 1.6;
}

.strategy-mini span {
  color: #64748b;
  font-size: 12px;
}

.studio-toolbar__left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  flex: 0 0 auto;
}

.studio-toolbar__project {
  width: 280px;
  max-width: 100%;
}

.studio-toolbar__meta {
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.studio-toolbar__meta span {
  display: inline-flex;
  align-items: center;
  padding: 6px 10px;
  border-radius: 999px;
  background: #f8fafc;
  font-size: 12px;
  color: #475569;
}

.studio-alert {
  margin-bottom: 4px;
}

.studio-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 16px;
  align-items: start;
}

.studio-main,
.studio-preview {
  padding: 18px;
}

.studio-preview {
  position: sticky;
  top: 18px;
}

.sidebar-head,
.dispatch-panel__head,
.brief-preview__head,
.reference-card__head,
.reference-card__body,
.publish-row,
.draft-card__head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.panel-title {
  font-size: 16px;
  font-weight: 700;
  color: #111827;
}

.panel-title--sub {
  margin-top: 6px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.section-head--compact {
  align-items: flex-start;
}

.reference-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 18px;
  align-items: start;
}

.reference-main,
.reference-sidebar {
  min-width: 0;
}

.reference-main {
  display: grid;
  gap: 16px;
}

.reference-sidebar {
  position: sticky;
  top: 18px;
  display: grid;
  gap: 16px;
}

.reference-header,
.reference-sidecard__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.reference-title {
  margin: 0;
  font-size: 30px;
  line-height: 1.05;
  color: #111827;
  font-weight: 800;
}

.reference-subtitle {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
}

.reference-summary {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.reference-summary span {
  padding: 6px 10px;
  border-radius: 999px;
  background: #f8fafc;
  font-size: 12px;
  color: #475569;
}

.reference-insight-bar {
  display: grid;
  gap: 10px;
  padding: 14px 16px;
  border-radius: 18px;
  border: 1px solid #eef2f7;
  background: #fcfcfd;
}

.reference-insight {
  display: grid;
  gap: 4px;
}

.reference-insight strong {
  font-size: 13px;
  color: #111827;
}

.reference-insight span {
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
}

.reference-stream {
  display: grid;
  gap: 12px;
}

.reference-row {
  display: grid;
  grid-template-columns: 28px 88px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: start;
  padding: 14px;
  border: 1px solid #eef2f7;
  border-radius: 18px;
  background: #fff;
}

.reference-row__select {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding-top: 6px;
}

.reference-row__cover {
  width: 88px;
  aspect-ratio: 3 / 4;
  border-radius: 14px;
  overflow: hidden;
  background: #f3f4f6;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #9ca3af;
  font-size: 12px;
}

.reference-row__cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.reference-row__content {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.reference-row__top,
.reference-row__meta {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.reference-row__top strong {
  font-size: 17px;
  color: #111827;
  line-height: 1.45;
}

.reference-row__badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: #6b7280;
  font-size: 12px;
}

.reference-row__body {
  margin: 0;
  color: #4b5563;
  font-size: 13px;
  line-height: 1.75;
}

.reference-row__analysis {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border-radius: 14px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 12px;
}

.reference-row__analysis p {
  margin: 0;
  color: #7c2d12;
  line-height: 1.65;
}

.reference-row__actions {
  display: grid;
  gap: 8px;
  align-content: start;
}

.reference-sidecard {
  gap: 14px;
}

.workspace-shell {
  display: grid;
  gap: 16px;
}

.workspace-shell--references {
  grid-template-columns: minmax(0, 1fr) 320px;
  align-items: start;
}

.workspace-shell--publish,
.workspace-shell--create,
.workspace-shell--review {
  grid-template-columns: 1fr;
}

.workspace-primary,
.workspace-sidebar {
  min-width: 0;
}

.workspace-sidebar {
  position: sticky;
  top: 18px;
}

.workspace-primary--stack,
.workspace-sidebar {
  display: grid;
  gap: 16px;
}

.workspace-header,
.workspace-section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.workspace-title {
  font-size: 28px;
  line-height: 1.1;
  font-weight: 800;
  color: #111827;
}

.workspace-title--aside {
  font-size: 22px;
}

.workspace-subtitle {
  margin-top: 4px;
  color: #64748b;
  font-size: 13px;
}

.project-list,
.reference-list,
.publish-list,
.persona-list,
.draft-card-grid {
  display: grid;
  gap: 12px;
}

.project-card,
.persona-chip {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  width: 100%;
  padding: 14px;
  border-radius: 16px;
  border: 1px solid #e5e7eb;
  background: #f8fafc;
  cursor: pointer;
  transition: all 0.2s ease;
}

.project-card:hover,
.persona-chip:hover,
.draft-card:hover {
  border-color: #ff9aac;
  transform: translateY(-1px);
}

.project-card--active,
.persona-chip--active,
.draft-card--active {
  border-color: #ff2442;
  background: #fff1f4;
}

.project-card__meta,
.draft-card__meta {
  display: flex;
  gap: 12px;
  font-size: 12px;
  color: #6b7280;
}

.link-button {
  color: #ff2442;
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
}

.link-button:hover {
  text-decoration: underline;
}

.studio-tabs :deep(.el-tabs__nav-wrap::after) {
  background: transparent;
}

.create-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.create-grid--refined {
  align-items: start;
}

.reference-top-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.panel-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
}

.import-panel,
.publish-list-card,
.publish-summary-card {
  margin-bottom: 16px;
}

.publish-summary-card {
  flex-direction: row;
  justify-content: space-between;
  align-items: center;
}

.analysis-callout {
  margin-bottom: 16px;
  padding: 14px 16px;
}

.analysis-callout--compact {
  border-radius: 18px;
}

.analysis-grid,
.form-grid,
.draft-settings,
.cover-form-grid {
  display: grid;
  gap: 12px;
}

.form-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.form-grid--dialog {
  grid-template-columns: 1fr;
}

.cover-form-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.reference-card,
.draft-card {
  border: 1px solid #eef2f7;
  border-radius: 16px;
  padding: 12px;
  background: #fff;
}

.reference-list {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.reference-list--workspace {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.reference-card--workspace {
  display: grid;
  gap: 10px;
}

.hotspot-feed-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(288px, 1fr));
  gap: 16px;
}

.hotspot-note-card {
  display: grid;
  gap: 12px;
  padding: 12px;
  border-radius: 22px;
  border: 1px solid #eef2f7;
  background: #fff;
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.06);
}

.hotspot-note-card__media {
  position: relative;
  width: 100%;
  aspect-ratio: 3 / 4;
  border-radius: 18px;
  overflow: hidden;
  background: #f3f4f6;
  display: flex;
  align-items: center;
  justify-content: center;
}

.hotspot-note-card__media img,
.hotspot-note-card__avatar img,
.hotspot-note-card__thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.hotspot-note-card__media--empty {
  color: #9ca3af;
  font-size: 12px;
}

.hotspot-note-card__overlay {
  position: absolute;
  top: 12px;
  left: 12px;
  right: 12px;
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: flex-start;
}

.hotspot-note-card__select {
  padding: 6px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.92);
  backdrop-filter: blur(12px);
}

.hotspot-note-card__image-count {
  position: absolute;
  right: 12px;
  bottom: 12px;
  padding: 6px 10px;
  border-radius: 999px;
  background: rgba(17, 24, 39, 0.72);
  color: #fff;
  font-size: 12px;
  font-weight: 700;
}

.hotspot-note-card__content,
.hotspot-note-card__author-meta {
  display: grid;
  gap: 8px;
}

.hotspot-note-card__author {
  display: flex;
  align-items: center;
  gap: 10px;
}

.hotspot-note-card__author-meta {
  min-width: 0;
  flex: 1;
}

.hotspot-note-card__author-meta strong,
.hotspot-note-card__title {
  color: #111827;
}

.hotspot-note-card__author-meta strong {
  font-size: 14px;
}

.hotspot-note-card__avatar {
  width: 38px;
  height: 38px;
  border-radius: 999px;
  overflow: hidden;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #ff2442 0%, #ff8aa2 100%);
  color: #fff;
  font-size: 16px;
  font-weight: 700;
}

.hotspot-note-card__title {
  font-size: 16px;
  line-height: 1.5;
}

.hotspot-note-card__desc {
  margin: 0;
  color: #4b5563;
  font-size: 13px;
  line-height: 1.8;
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
  white-space: pre-wrap;
}

.hotspot-note-card__desc--expanded {
  display: block;
  -webkit-line-clamp: initial;
  overflow: visible;
}

.xhs-text-button {
  appearance: none;
  border: none;
  padding: 0;
  background: transparent;
  color: #ff2442;
  font-size: 13px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.hotspot-note-card__thumbs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.hotspot-note-card__thumb {
  aspect-ratio: 1 / 1;
  border-radius: 12px;
  overflow: hidden;
  background: #f3f4f6;
}

.hotspot-note-card__metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.hotspot-metric {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
}

.hotspot-metric i {
  font-style: normal;
}

.hotspot-metric b {
  color: #111827;
  font-weight: 700;
}

.hotspot-metric--heat {
  background: #fff5f5;
  color: #c2410c;
}

.file-input {
  width: 100%;
  padding: 12px 14px;
  border: 1px dashed #d1d5db;
  border-radius: 14px;
  background: #f8fafc;
  color: #6b7280;
}

.reference-select {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #6b7280;
}

.reference-card__body {
  align-items: flex-start;
}

.reference-cover {
  width: 92px;
  height: 122px;
  border-radius: 14px;
  overflow: hidden;
  background: #f3f4f6;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.reference-cover img,
.mobile-preview__cover img,
.asset-cover-stage img,
.asset-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.reference-cover--empty,
.mobile-preview__cover--empty,
.asset-cover-stage--empty {
  color: #9ca3af;
  font-size: 12px;
}

.reference-meta {
  display: grid;
  gap: 6px;
}

.reference-tags,
.analysis-pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.reference-tags span,
.analysis-pill {
  padding: 4px 10px;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
}

.analysis-block {
  padding: 12px 14px;
  border-radius: 14px;
  background: #fff7ed;
}

.analysis-block__title {
  font-size: 13px;
  font-weight: 700;
  color: #9a3412;
  margin-bottom: 8px;
}

.persona-list {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.draft-card-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.draft-card-grid--workspace {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.draft-card {
  cursor: pointer;
}

.draft-card p {
  color: #4b5563;
  min-height: 56px;
}

.mobile-preview {
  display: grid;
  gap: 14px;
}

.preview-panel {
  gap: 16px;
}

.create-stage-grid,
.publish-board,
.review-board {
  display: grid;
  gap: 16px;
}

.create-stage-grid,
.publish-board {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.review-board {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.create-stage,
.publish-column,
.review-column {
  min-width: 0;
}

.draft-settings--workspace {
  align-items: center;
}

.topic-list--compact .topic-row {
  padding: 8px 10px;
}

.topic-row--stack {
  align-items: flex-start;
}

.preview-phone {
  padding: 14px;
  border-radius: 26px;
  border: 1px solid #eef2f7;
  background: linear-gradient(180deg, #ffffff 0%, #fff7f8 100%);
  display: grid;
  gap: 12px;
}

.preview-phone__status,
.preview-phone__head,
.editor-section__head,
.asset-card__head,
.asset-card__actions,
.asset-thumb__meta,
.asset-thumb__actions,
.publish-row__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.preview-phone__status {
  font-size: 12px;
  font-weight: 700;
  color: #111827;
}

.preview-phone__signal {
  display: inline-flex;
  align-items: flex-end;
  gap: 3px;
}

.preview-phone__signal i,
.preview-phone__signal b {
  display: block;
  width: 4px;
  background: #111827;
  border-radius: 999px;
}

.preview-phone__signal i:nth-child(1) {
  height: 10px;
}

.preview-phone__signal i:nth-child(2) {
  height: 14px;
}

.preview-phone__signal i:nth-child(3) {
  height: 18px;
}

.preview-phone__signal b {
  width: 18px;
  height: 10px;
  border-radius: 999px;
}

.preview-phone__author {
  display: flex;
  align-items: center;
  gap: 10px;
}

.preview-phone__author strong {
  display: block;
  color: #111827;
  font-size: 14px;
}

.preview-phone__avatar,
.preview-phone__badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
}

.preview-phone__avatar {
  width: 36px;
  height: 36px;
  background: linear-gradient(135deg, #ff2442 0%, #ff8aa2 100%);
  color: #fff;
  font-size: 16px;
  font-weight: 700;
}

.preview-phone__badge {
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid rgba(255, 36, 66, 0.14);
  background: rgba(255, 36, 66, 0.08);
  color: #ff2442;
  font-size: 12px;
  font-weight: 700;
}

.mobile-preview__cover {
  width: 100%;
  aspect-ratio: 4 / 5;
  border-radius: 18px;
  overflow: hidden;
  background: #f3f4f6;
  display: flex;
  align-items: center;
  justify-content: center;
}

.mobile-preview__body {
  display: grid;
  gap: 10px;
}

.mobile-preview__body--phone {
  padding: 2px 4px 0;
}

.mobile-preview__title {
  font-size: 20px;
  line-height: 1.35;
  color: #111827;
}

.mobile-preview__copy {
  margin: 0;
  color: #4b5563;
  font-size: 13px;
  line-height: 1.8;
  display: -webkit-box;
  -webkit-line-clamp: 5;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mobile-preview__topics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.mobile-preview__topics span {
  padding: 4px 10px;
  border-radius: 999px;
  background: #fff;
  border: 1px solid #ffe1e7;
  color: #ff2442;
  font-size: 12px;
  font-weight: 600;
}

.editor-section {
  display: grid;
  gap: 12px;
  padding: 14px;
  border-radius: 18px;
  border: 1px solid #eef2f7;
  background: #fcfcfd;
}

.editor-section__head strong,
.asset-card__head strong {
  display: block;
  color: #111827;
  font-size: 14px;
}

.editor-section__head span,
.asset-card__head span {
  color: #6b7280;
  font-size: 12px;
}

.editor-form-grid,
.raw-asset-fields {
  display: grid;
  gap: 10px;
}

.asset-editor-grid {
  display: grid;
  gap: 12px;
}

.asset-card {
  display: grid;
  gap: 10px;
  padding: 12px;
  border-radius: 16px;
  border: 1px solid #edf1f5;
  background: #fff;
}

.asset-cover-stage {
  width: 100%;
  aspect-ratio: 4 / 5;
  border-radius: 16px;
  overflow: hidden;
  background: #f3f4f6;
  display: flex;
  align-items: center;
  justify-content: center;
}

.asset-upload {
  width: 100%;
}

.asset-upload :deep(.el-upload) {
  width: 100%;
  display: block;
}

.asset-upload__tile {
  display: grid;
  gap: 4px;
  place-items: center;
  min-height: 92px;
  padding: 14px;
  border-radius: 16px;
  border: 1px dashed #ffb6c2;
  background: linear-gradient(180deg, #fff9fa 0%, #fff 100%);
  text-align: center;
  color: #6b7280;
}

.asset-upload__tile strong {
  color: #111827;
}

.asset-thumb-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.asset-thumb-grid--empty {
  grid-template-columns: 1fr;
  padding: 12px 14px;
  border-radius: 14px;
  background: #f8fafc;
  color: #6b7280;
  font-size: 12px;
}

.asset-thumb {
  overflow: hidden;
  border: 1px solid #edf1f5;
  border-radius: 16px;
  background: #fff;
}

.asset-thumb img {
  display: block;
  aspect-ratio: 4 / 5;
}

.asset-thumb__meta {
  padding: 10px;
  align-items: flex-start;
}

.asset-thumb__meta span {
  color: #111827;
  font-size: 12px;
  font-weight: 600;
}

.text-button,
.mini-text-button {
  padding: 0;
  border: 0;
  background: transparent;
  color: #ff2442;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.mini-text-button--danger {
  color: #be123c;
}

.publish-list--drafts {
  gap: 10px;
}

.publish-row--draft {
  padding: 14px;
  border: 1px solid #edf1f5;
  border-radius: 16px;
  background: #fff;
  cursor: pointer;
  transition: border-color 0.2s ease, transform 0.2s ease, box-shadow 0.2s ease;
}

.publish-row--draft:hover {
  border-color: #ffb6c2;
  transform: translateY(-1px);
}

.publish-row--active {
  border-color: #ff2442;
  background: #fff5f7;
  box-shadow: 0 12px 24px rgba(255, 36, 66, 0.08);
}

.publish-row__main {
  display: grid;
  gap: 6px;
}

.publish-row__meta {
  justify-content: flex-start;
  gap: 8px;
}

.publish-row__meta span {
  padding: 4px 8px;
  border-radius: 999px;
  background: #f8fafc;
  color: #6b7280;
  font-size: 12px;
}

.dispatch-panel {
  margin-top: 6px;
  padding-top: 12px;
  border-top: 1px solid #eef2f7;
  display: grid;
  gap: 12px;
}

.review-metrics-grid,
.review-grid {
  display: grid;
  gap: 12px;
  margin-bottom: 16px;
}

.review-metrics-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.review-metrics-grid--hero {
  margin-bottom: 0;
}

.review-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.review-metric-card {
  border: 1px solid #eef2f7;
  border-radius: 16px;
  background: linear-gradient(135deg, #fff 0%, #fff7f8 100%);
  padding: 14px;
  display: grid;
  gap: 6px;
}

.review-metric-card strong {
  font-size: 24px;
  line-height: 1;
  color: #111827;
}

.review-metric-card span,
.topic-row span {
  font-size: 12px;
  color: #6b7280;
}

.topic-list {
  display: grid;
  gap: 10px;
}

.topic-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  padding: 10px 12px;
  border-radius: 14px;
  background: #f8fafc;
}

.cover-studio-panel {
  margin-top: 14px;
}

.cover-suggestion-list,
.cover-preview-grid,
.cover-base-grid {
  display: grid;
  gap: 10px;
}

.cover-suggestion-chip,
.cover-preview-card {
  width: 100%;
  border: 1px solid #e5e7eb;
  border-radius: 16px;
  background: #fff;
  cursor: pointer;
  padding: 12px;
  text-align: left;
  transition: all 0.2s ease;
}

.cover-suggestion-chip:hover,
.cover-preview-card:hover {
  border-color: #ff9aac;
  transform: translateY(-1px);
}

.cover-suggestion-chip {
  display: grid;
  gap: 4px;
}

.cover-suggestion-chip span,
.cover-base-card__meta span,
.cover-preview-card__meta span,
.publish-row__time {
  font-size: 12px;
  color: #6b7280;
}

.cover-preview-card {
  display: grid;
  gap: 10px;
}

.cover-preview-card__image,
.cover-base-card img {
  width: 100%;
  border-radius: 14px;
  overflow: hidden;
  background: #f3f4f6;
}

.cover-preview-card__image {
  aspect-ratio: 3 / 4;
}

.cover-preview-card__image img,
.cover-base-card img {
  width: 100%;
  display: block;
  object-fit: cover;
}

.cover-preview-card__meta,
.cover-base-card__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.inline-actions--tight {
  justify-content: flex-start;
}

.cover-base-card {
  border: 1px solid #eef2f7;
  border-radius: 16px;
  padding: 10px;
  background: #f8fafc;
  display: grid;
  gap: 8px;
}

.dispatch-summary {
  display: grid;
  gap: 4px;
  padding: 12px 14px;
  border-radius: 14px;
  background: #f8fafc;
}

.dispatch-error {
  padding: 10px 12px;
  border-radius: 12px;
  background: #fff1f2;
  color: #be123c;
}

.publish-empty-guide {
  display: grid;
  gap: 10px;
  padding: 18px;
  border: 1px dashed #ffd0d8;
  border-radius: 18px;
  background: #fff8fa;
}

.publish-empty-guide strong {
  color: #111827;
  font-size: 16px;
}

.publish-empty-guide span {
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
}

.publish-row {
  padding: 10px 0;
  border-bottom: 1px solid #f1f5f9;
  align-items: center;
}

.publish-list--drafts .publish-row {
  border-bottom: none;
}

.publish-row:last-child {
  border-bottom: none;
}

.editor-meta-row {
  justify-content: space-between;
  font-size: 12px;
  color: #6b7280;
}

.job-list {
  display: grid;
  gap: 12px;
}

.job-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  padding: 12px 14px;
  border-radius: 14px;
  background: #f8fafc;
}

.job-row strong {
  display: block;
  font-size: 14px;
  color: #111827;
}

.job-row small,
.job-row__meta span {
  font-size: 12px;
  color: #6b7280;
}

.job-row__meta {
  display: flex;
  align-items: center;
  gap: 10px;
}

@media (max-width: 1440px) {
  .studio-grid {
    grid-template-columns: minmax(0, 1fr) 320px;
  }

  .reference-workspace,
  .workspace-shell--references {
    grid-template-columns: 1fr;
  }

  .review-board {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 1180px) {
  .studio-hero {
    grid-template-columns: 1fr;
  }

  .studio-hero__stats {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 760px) {
  .studio-hero {
    padding: 18px;
  }

  .strategy-board__head {
    display: grid;
  }

  .strategy-board__actions {
    justify-content: flex-start;
  }

  .studio-hero__copy h2 {
    max-width: none;
    font-size: 28px;
  }

  .studio-toolbar {
    align-items: flex-start;
  }
}

@media (max-width: 1200px) {
  .studio-toolbar {
    align-items: flex-start;
  }

  .studio-toolbar__left,
  .studio-toolbar__project {
    width: 100%;
  }

  .studio-grid {
    grid-template-columns: 1fr;
  }

  .studio-preview {
    position: static;
  }

  .studio-flow,
  .strategy-layout,
  .strategy-fields,
  .create-grid,
  .draft-card-grid,
  .persona-list,
  .reference-list,
  .form-grid,
  .cover-form-grid,
  .reference-top-grid,
  .create-stage-grid,
  .publish-board,
  .review-board,
  .draft-card-grid--workspace,
  .reference-list--workspace,
  .review-metrics-grid,
  .review-grid,
  .asset-thumb-grid {
    grid-template-columns: 1fr;
  }

  .reference-sidebar {
    position: static;
  }

  .reference-row {
    grid-template-columns: 1fr;
  }

  .reference-row__select {
    justify-content: flex-start;
    padding-top: 0;
  }

  .workspace-sidebar {
    position: static;
  }
}
</style>

<style scoped>
/* Hotspot workspace redesign */
.studio-grid--hotspots {
  grid-template-columns: 1fr;
}

.studio-grid--hotspots .studio-main {
  min-width: 0;
}

.hotspot-shell {
  display: grid;
  gap: 14px;
}

.hotspot-commandbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid #eef2f7;
  border-radius: 18px;
  background: #fcfcfd;
}

.hotspot-commandbar__actions,
.hotspot-commandbar__toggles {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.hotspot-commandbar :deep(.el-button) {
  min-width: 0;
}

.hotspot-settings-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.hotspot-workbench {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 14px;
  align-items: start;
}

.hotspot-section,
.hotspot-feed-panel,
.hotspot-inspector-panel {
  border: 1px solid #eef2f7;
  border-radius: 24px;
  background: #fff;
  box-shadow: 0 14px 34px rgba(15, 23, 42, 0.05);
}

.hotspot-section,
.hotspot-inspector-panel,
.hotspot-feed-panel {
  padding: 16px;
}

.hotspot-section {
  display: grid;
  gap: 14px;
}

.hotspot-section--primary {
  border-color: rgba(255, 36, 66, 0.16);
  background: linear-gradient(180deg, #fff 0%, #fff8f9 100%);
}

.hotspot-section__head,
.hotspot-feed-head,
.hotspot-inspector-panel__head,
.hotspot-head-actions,
.hotspot-checkline,
.hotspot-job-row,
.hotspot-detail-author--panel {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.hotspot-eyebrow {
  color: #ff2442;
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.hotspot-field {
  display: grid;
  gap: 7px;
  color: #475569;
  font-size: 12px;
  font-weight: 700;
}

.hotspot-field :deep(.el-input-number),
.hotspot-field :deep(.el-select) {
  width: 100%;
}

.hotspot-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.hotspot-checkline {
  justify-content: flex-start;
  color: #94a3b8;
  font-size: 12px;
}

.hotspot-checkline--stack {
  display: grid;
  gap: 6px;
}

.hotspot-action-stack {
  display: grid;
  gap: 8px;
}

.hotspot-action-stack--inline {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.hotspot-action-stack :deep(.el-button) {
  width: 100%;
  margin-left: 0;
}

.hotspot-run-card {
  display: grid;
  gap: 4px;
  padding: 12px;
  border-radius: 16px;
  background: #f8fafc;
  color: #475569;
}

.hotspot-run-card span {
  color: #111827;
  font-weight: 700;
}

.hotspot-job-list {
  display: grid;
  gap: 10px;
}

.hotspot-job-row {
  align-items: flex-start;
  padding: 10px 0;
  border-top: 1px solid #f1f5f9;
}

.hotspot-job-row:first-child {
  border-top: 0;
}

.hotspot-job-row div {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.hotspot-job-row strong {
  color: #111827;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hotspot-feed-panel {
  min-width: 0;
}

.hotspot-feed-head {
  align-items: flex-start;
  margin-bottom: 14px;
}

.hotspot-feed-head p,
.hotspot-inspector-panel__head .panel-subtitle {
  margin: 0;
  color: #64748b;
}

.hotspot-summary-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}

.hotspot-summary-strip span {
  display: inline-flex;
  gap: 6px;
  align-items: baseline;
  padding: 8px 12px;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
}

.hotspot-summary-strip b {
  color: #111827;
  font-size: 15px;
}

.hotspot-feed-grid-clean {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
  align-items: start;
}

.hotspot-note-card--clean {
  gap: 8px;
  padding: 10px;
  border-radius: 18px;
  max-width: 320px;
}

.hotspot-note-card--clean .hotspot-note-card__media {
  aspect-ratio: 1 / 1.04;
  border-radius: 16px;
}

.hotspot-note-card__media img,
.hotspot-note-card__avatar img,
.hotspot-note-card__thumb img,
.hotspot-detail-cover img,
.hotspot-detail-gallery img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.hotspot-note-card__overlay {
  align-items: flex-start;
}

.hotspot-note-card__author {
  align-items: center;
}

.hotspot-note-card__author-meta strong {
  font-size: 14px;
}

.hotspot-note-card__desc {
  font-size: 12px;
  line-height: 1.65;
  color: #475569;
  display: block;
  min-height: 40px;
  max-height: 60px;
  overflow: hidden;
}

.hotspot-note-card--clean .hotspot-note-card__title {
  font-size: 15px;
  line-height: 1.4;
}

.hotspot-note-card__thumbs--compact {
  display: none;
}

.hotspot-note-card__metrics--compact {
  gap: 8px;
}

.hotspot-metric {
  min-width: 0;
}

.hotspot-inspector-panel {
  display: grid;
  gap: 14px;
  position: sticky;
  top: 18px;
  align-self: start;
}

.hotspot-inspector-panel__head {
  align-items: flex-start;
}

.hotspot-detail-cover--panel {
  min-height: 320px;
  border-radius: 20px;
  overflow: hidden;
  background: #f1f5f9;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #94a3b8;
}

.hotspot-detail-copy--panel {
  display: grid;
  gap: 12px;
}

.hotspot-detail-author--panel {
  justify-content: flex-start;
}

.hotspot-detail-author--panel > div:nth-child(2) {
  display: grid;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.hotspot-detail-copy--panel h4 {
  margin: 0;
  color: #111827;
  font-size: 20px;
  line-height: 1.35;
}

.hotspot-detail-body {
  margin: 0;
  color: #334155;
  font-size: 14px;
  line-height: 1.9;
  white-space: pre-wrap;
  word-break: break-word;
}

.hotspot-detail-gallery {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.hotspot-detail-gallery button {
  aspect-ratio: 1 / 1;
  padding: 0;
  border: 0;
  border-radius: 14px;
  overflow: hidden;
  background: #f1f5f9;
  cursor: pointer;
}

.hotspot-detail-comments {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e5e7eb;
  border-radius: 14px;
  background: #f8fafc;
}

.hotspot-detail-comments__title {
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
}

.hotspot-detail-comment {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  gap: 8px;
  align-items: flex-start;
}

.hotspot-detail-comment__avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  overflow: hidden;
  background: #e2e8f0;
  color: #64748b;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
}

.hotspot-detail-comment__avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.hotspot-detail-comment__body {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.hotspot-detail-comment__body > div {
  display: flex;
  gap: 8px;
  align-items: center;
}

.hotspot-detail-comment__body strong {
  color: #334155;
  font-size: 12px;
}

.hotspot-detail-comment__body small {
  color: #94a3b8;
  font-size: 12px;
}

.hotspot-detail-comment__body p {
  margin: 0;
  color: #111827;
  font-size: 13px;
  line-height: 1.55;
  word-break: break-word;
}

.hotspot-detail-actions {
  padding-top: 4px;
}

@media (max-width: 1200px) {
  .hotspot-workbench {
    grid-template-columns: 1fr;
  }

  .hotspot-settings-grid,
  .hotspot-action-stack--inline {
    grid-template-columns: 1fr;
  }

  .hotspot-commandbar,
  .hotspot-commandbar__actions,
  .hotspot-commandbar__toggles {
    align-items: stretch;
  }

  .hotspot-inspector-panel {
    position: static;
  }

  .hotspot-feed-grid-clean,
  .hotspot-two-col,
  .hotspot-detail-gallery {
    grid-template-columns: 1fr;
  }

  .hotspot-note-card--clean {
    max-width: 100%;
  }
}
</style>
