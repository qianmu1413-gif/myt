<template>
  <div class="page-shell resource-page backup-center-page">
    <section class="workspace-deck">
      <div class="workspace-main">
        <div class="workspace-kicker">备份中心</div>
        <h2 class="workspace-title">先选云机，再备份、监督和恢复。</h2>
        <p class="workspace-note">
          把单机、批量、全量备份与恢复校验放进一条连续运维链路。
        </p>
        <div class="workspace-chip-row">
          <span class="workspace-chip" :class="dataSource === 'api' ? 'workspace-chip--success' : 'workspace-chip--danger'">
            {{ dataSource === 'api' ? '真实云机数据在线' : '设备接口异常，显示回退结果' }}
          </span>
          <span class="workspace-chip">已选 {{ selectedRows.length }} 台</span>
          <span class="workspace-chip" :class="socketConnected ? 'workspace-chip--success' : ''">
            {{ socketConnected ? '实时监督已连接' : '实时监督重连中' }}
          </span>
        </div>
      </div>

      <div class="workspace-stat-grid">
        <article class="workspace-stat">
          <span>可备份云机</span>
          <strong>{{ clouds.length }}</strong>
          <small>当前可进入备份编排的实例</small>
        </article>
        <article class="workspace-stat">
          <span>已选云机</span>
          <strong>{{ selectedRows.length }}</strong>
          <small>批量备份与恢复操作的当前选择</small>
        </article>
        <article class="workspace-stat">
          <span>备份任务</span>
          <strong>{{ backupJobs.length }}</strong>
          <small>可查看清单、日志和成功结果</small>
        </article>
        <article class="workspace-stat">
          <span>恢复任务</span>
          <strong>{{ restoreJobs.length }}</strong>
          <small>导入后校验会统一在这里回看</small>
        </article>
      </div>
    </section>

    <el-alert
      v-if="loadIssueText"
      :title="loadIssueText"
      type="warning"
      :closable="false"
      show-icon
      class="page-alert"
    />

    <el-card class="panel-card">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">云机备份编排</div>
            <div class="section-subtitle">发起单机、批量或全量备份，并附带小红书只读侧车。</div>
          </div>
          <div class="toolbar-actions">
            <el-tag class="data-source-tag" :type="dataSource === 'api' ? 'success' : 'danger'">
              {{ dataSource === 'api' ? '当前展示真实云机数据' : '设备接口异常' }}
            </el-tag>
            <el-button :loading="syncingOfficial" @click="handleSyncOfficial">同步官方云机池</el-button>
            <el-button :loading="loadingClouds" @click="loadClouds">
              <el-icon><Refresh /></el-icon>
              刷新云机池
            </el-button>
            <el-button type="success" plain :disabled="selectedRows.length === 0" :loading="xhsSubmittingMode === 'batch'" @click="handleBatchXhsAppBackup">
              小红书批量备份已选
            </el-button>
            <el-button type="warning" plain :disabled="selectedRows.length === 0" :loading="submittingMode === 'batch'" @click="handleBatchBackup">
              批量备份已选
            </el-button>
            <el-button type="primary" :loading="submittingMode === 'all'" @click="handleBackupAll">全量备份</el-button>
          </div>
        </div>
      </template>

      <div class="filters">
        <el-input v-model="searchKeyword" placeholder="搜索云机名称、设备 ID、IP 或绑定账号" clearable class="filter-item filter-search" />
        <el-select v-model="statusFilter" clearable placeholder="云机状态" class="filter-item">
          <el-option label="在线" value="online" />
          <el-option label="忙碌" value="busy" />
          <el-option label="离线" value="offline" />
          <el-option label="异常" value="error" />
        </el-select>
        <el-select v-model="versionFilter" clearable placeholder="API 版本" class="filter-item">
          <el-option label="V2" value="v2" />
          <el-option label="V3" value="v3" />
        </el-select>
      </div>

      <el-table v-loading="loadingClouds" :data="filteredClouds" class="device-table" @selection-change="handleSelectionChange">
        <template #empty>
          <div class="table-empty-state">
            <el-empty :description="cloudEmptyText" :image-size="82" />
          </div>
        </template>
        <el-table-column type="selection" width="52" />
        <el-table-column label="云机信息" min-width="220">
          <template #default="{ row }">
            <div class="stack-cell">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                <strong>{{ row.device_name }}</strong>
                <el-tag
                  v-if="row.dedicated_xhs_cloud?.isDedicated"
                  size="small"
                  type="warning"
                  effect="plain"
                >
                  {{ row.dedicated_xhs_cloud.label }}
                </el-tag>
              </div>
              <span>{{ row.device_id || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="getDeviceStatusMeta(row.status).type">{{ getDeviceStatusMeta(row.status).label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="版本 / 端口" width="160">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ (row.api_version || 'v2').toUpperCase() }}</strong>
              <span>{{ row.ip_address || '--' }} : {{ row.port || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="group_name" label="分组" min-width="120" />
        <el-table-column label="绑定账号" min-width="180">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.current_account_name || '--' }}</strong>
              <span>{{ row.current_account_uid || '未绑定账号' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="最后心跳" width="130">
          <template #default="{ row }">{{ formatDateTime(row.last_heartbeat) }}</template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="210">
          <template #default="{ row }">
            <div class="row-actions row-actions-tight">
              <el-button size="small" type="success" plain :loading="xhsSubmittingMode === 'single:' + row.device_name" @click="handleSingleXhsAppBackup(row)">
                小红书备份
              </el-button>
              <el-button size="small" type="primary" plain :loading="submittingMode === 'single:' + row.device_name" @click="handleSingleBackup(row)">
                整机备份
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card class="panel-card">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">小红书备份监督台</div>
            <div class="section-subtitle">按固定流程执行精简完整的小红书备份：默认 strict clone、自动提取账号名和小红书号、优先保留恢复必需数据，包更小、恢复更稳。</div>
          </div>
          <div class="toolbar-actions">
            <el-button :loading="loadingXhsAppBackupJobs" @click="loadXhsAppBackupJobs">
              <el-icon><Refresh /></el-icon>
              刷新小红书备份
            </el-button>
          </div>
        </div>
      </template>

      <el-table :data="xhsAppBackupJobs" class="device-table">
        <template #empty>
          <div class="table-empty-state">
            <el-empty description="还没有小红书备份任务" :image-size="82" />
          </div>
        </template>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at, 'YYYY-MM-DD HH:mm:ss') }}</template>
        </el-table-column>
        <el-table-column label="任务" min-width="220">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.label || row.job_id }}</strong>
              <span>{{ modeLabel(row.mode) }} / {{ row.current_cloud_name || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="140">
          <template #default="{ row }">
            <el-tag :type="getBackupStatusMeta(row.status).type">{{ getBackupStatusMeta(row.status).label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="100">
          <template #default="{ row }">{{ normalizeProgress(row.progress_percentage) }}%</template>
        </el-table-column>
        <el-table-column label="账号摘要" min-width="220">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.items?.[0]?.account_display || '--' }}</strong>
              <span>{{ row.items?.[0]?.artifact_name || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="160">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" @click="openXhsAppBackupJob(row)">查看</el-button>
              <el-button size="small" :disabled="!row.manifest_url" @click="openManifest(row)">清单</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card class="panel-card">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">备份监督台</div>
            <div class="section-subtitle">查看备份包、小红书侧车和日志，并从成功项直接发起恢复导入。</div>
          </div>
          <div class="toolbar-actions">
            <el-tag class="data-source-tag" :type="socketConnected ? 'success' : 'warning'">
              {{ socketConnected ? '实时监督已连接' : '实时监督重连中' }}
            </el-tag>
            <el-button :loading="loadingJobs" @click="loadJobs">
              <el-icon><Refresh /></el-icon>
              刷新任务
            </el-button>
          </div>
        </div>
      </template>

      <el-table :data="backupJobs" class="device-table">
        <template #empty>
          <div class="table-empty-state">
            <el-empty description="还没有备份任务" :image-size="82" />
          </div>
        </template>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at, 'YYYY-MM-DD HH:mm:ss') }}</template>
        </el-table-column>
        <el-table-column label="任务" min-width="220">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.label || row.job_id }}</strong>
              <span>{{ modeLabel(row.mode) }} / {{ row.current_cloud_name || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="140">
          <template #default="{ row }">
            <el-tag :type="getBackupStatusMeta(row.status).type">{{ getBackupStatusMeta(row.status).label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="100">
          <template #default="{ row }">{{ normalizeProgress(row.progress_percentage) }}%</template>
        </el-table-column>
        <el-table-column label="统计" min-width="180">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>成功 {{ row.success_count }} / 失败 {{ row.failed_count }}</strong>
              <span>总数 {{ row.total_count }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="160">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" @click="openBackupJob(row)">查看</el-button>
              <el-button size="small" :disabled="!row.manifest_url" @click="openManifest(row)">清单</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card class="panel-card">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">导入恢复监督台</div>
            <div class="section-subtitle">导入前校验备份包，导入后校验设备探活和小红书快照。</div>
          </div>
          <div class="toolbar-actions">
            <el-button :loading="loadingRestoreJobs" @click="loadRestoreJobs">
              <el-icon><Refresh /></el-icon>
              刷新恢复任务
            </el-button>
          </div>
        </div>
      </template>

      <el-table :data="restoreJobs" class="device-table">
        <template #empty>
          <div class="table-empty-state">
            <el-empty description="还没有恢复任务" :image-size="82" />
          </div>
        </template>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">{{ formatDateTime(row.created_at, 'YYYY-MM-DD HH:mm:ss') }}</template>
        </el-table-column>
        <el-table-column label="来源备份" min-width="220">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.source_cloud_name || row.source_job_label || '--' }}</strong>
              <span>{{ row.source_artifact_name || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="目标云机" min-width="180">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.target_name || '--' }}</strong>
              <span>席位 {{ row.target_index || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="140">
          <template #default="{ row }">
            <el-tag :type="getRestoreStatusMeta(row.status).type">{{ getRestoreStatusMeta(row.status).label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="100">
          <template #default="{ row }">{{ normalizeProgress(row.progress_percentage) }}%</template>
        </el-table-column>
        <el-table-column label="校验结果" min-width="220">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ restoreComparisonSummary(row) }}</strong>
              <span>{{ row.stage || '--' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="120">
          <template #default="{ row }">
            <el-button size="small" @click="openRestoreJob(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-drawer v-model="detailVisible" size="70%" :title="activeJob?.label || activeJob?.job_id || '备份任务详情'">
      <template v-if="activeJob">
        <div class="detail-stack">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="任务 ID">{{ activeJob.job_id }}</el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="getBackupStatusMeta(activeJob.status).type">{{ getBackupStatusMeta(activeJob.status).label }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="模式">{{ modeLabel(activeJob.mode) }}</el-descriptions-item>
            <el-descriptions-item label="主机接口">{{ activeJob.host_api_url }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ formatDateTime(activeJob.created_at, 'YYYY-MM-DD HH:mm:ss') }}</el-descriptions-item>
            <el-descriptions-item label="完成时间">{{ formatDateTime(activeJob.finished_at, 'YYYY-MM-DD HH:mm:ss') }}</el-descriptions-item>
            <el-descriptions-item label="输出目录" :span="2">{{ activeJob.job_dir || '--' }}</el-descriptions-item>
          </el-descriptions>

          <div class="drawer-block">
            <div class="detail-label">备份文件</div>
            <el-table :data="activeJob.items" class="device-table">
              <el-table-column prop="cloud_name" label="云机" min-width="150" />
              <el-table-column label="状态" width="110">
                <template #default="{ row }">
                  <el-tag :type="getBackupStatusMeta(row.status).type">{{ getBackupStatusMeta(row.status).label }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="大小" width="120">
                <template #default="{ row }">{{ formatBytes(row.downloaded_size_bytes) }}</template>
              </el-table-column>
              <el-table-column label="小红书快照" min-width="220">
                <template #default="{ row }">
                  <div class="stack-cell">
                    <strong>{{ snapshotLabel(row.xhs_snapshot) }}</strong>
                    <span>{{ snapshotSubLabel(row.xhs_snapshot) }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="300" fixed="right">
                <template #default="{ row }">
                  <div class="row-actions row-actions-tight">
                    <el-button size="small" :disabled="!row.download_url" @click="downloadArtifact(row)">备份包</el-button>
                    <el-button size="small" :disabled="!row.xhs_snapshot?.download_url" @click="downloadXhsSidecar(row.xhs_snapshot)">侧车</el-button>
                    <el-button size="small" type="primary" plain :disabled="row.status !== 'success'" @click="openRestoreDialog(activeJob, row)">
                      恢复导入
                    </el-button>
                  </div>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <div class="drawer-block">
            <div class="detail-label">实时日志</div>
            <div class="job-log-list">
              <div v-for="log in activeJob.logs" :key="activeJob.job_id + '-' + log.timestamp + '-' + log.message" class="job-log-entry">
                <span>{{ formatDateTime(log.timestamp, 'YYYY-MM-DD HH:mm:ss') }}</span>
                <strong>{{ log.level?.toUpperCase?.() || 'INFO' }}</strong>
                <span>{{ log.message }}</span>
              </div>
            </div>
          </div>
        </div>
      </template>
    </el-drawer>

    <el-drawer v-model="xhsDetailVisible" size="70%" :title="activeXhsAppJob?.label || activeXhsAppJob?.job_id || '小红书备份详情'">
      <template v-if="activeXhsAppJob">
        <div class="detail-stack">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="任务 ID">{{ activeXhsAppJob.job_id }}</el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="getBackupStatusMeta(activeXhsAppJob.status).type">{{ getBackupStatusMeta(activeXhsAppJob.status).label }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="模式">{{ modeLabel(activeXhsAppJob.mode) }}</el-descriptions-item>
            <el-descriptions-item label="固定流程">{{ activeXhsAppJob.strict_clone ? 'strict clone' : '普通模式' }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ formatDateTime(activeXhsAppJob.created_at, 'YYYY-MM-DD HH:mm:ss') }}</el-descriptions-item>
            <el-descriptions-item label="完成时间">{{ formatDateTime(activeXhsAppJob.finished_at, 'YYYY-MM-DD HH:mm:ss') }}</el-descriptions-item>
            <el-descriptions-item label="输出目录" :span="2">{{ activeXhsAppJob.job_dir || '--' }}</el-descriptions-item>
          </el-descriptions>

          <div class="drawer-block">
            <div class="detail-label">备份文件</div>
            <el-table :data="activeXhsAppJob.items" class="device-table">
              <el-table-column prop="cloud_name" label="云机" min-width="150" />
              <el-table-column label="状态" width="110">
                <template #default="{ row }">
                  <el-tag :type="getBackupStatusMeta(row.status).type">{{ getBackupStatusMeta(row.status).label }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="账号" min-width="180">
                <template #default="{ row }">
                  <div class="stack-cell">
                    <strong>{{ row.account_display || snapshotLabel(row.source_xhs_snapshot) }}</strong>
                    <span>{{ row.account_red_id || row.account_user_id || '--' }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="大小" width="120">
                <template #default="{ row }">{{ formatBytes(row.archive_size_bytes) }}</template>
              </el-table-column>
              <el-table-column label="快照" min-width="220">
                <template #default="{ row }">
                  <div class="stack-cell">
                    <strong>{{ snapshotLabel(row.source_xhs_snapshot) }}</strong>
                    <span>{{ snapshotSubLabel(row.source_xhs_snapshot) }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="240" fixed="right">
                <template #default="{ row }">
                  <div class="row-actions row-actions-tight">
                    <el-button size="small" :disabled="!row.download_url" @click="downloadXhsAppArtifact(row)">备份包</el-button>
                    <el-button size="small" :disabled="!row.source_xhs_snapshot?.download_url" @click="downloadXhsSidecar(row.source_xhs_snapshot)">侧车</el-button>
                  </div>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <div class="drawer-block">
            <div class="detail-label">实时日志</div>
            <div class="job-log-list">
              <div v-for="log in activeXhsAppJob.logs" :key="activeXhsAppJob.job_id + '-' + log.timestamp + '-' + log.message" class="job-log-entry">
                <span>{{ formatDateTime(log.timestamp, 'YYYY-MM-DD HH:mm:ss') }}</span>
                <strong>{{ log.level?.toUpperCase?.() || 'INFO' }}</strong>
                <span>{{ log.message }}</span>
              </div>
            </div>
          </div>
        </div>
      </template>
    </el-drawer>

    <el-dialog v-model="restoreDialogVisible" title="从备份恢复新云机" width="640px" destroy-on-close>
      <div v-if="restoreSourceItem" class="detail-stack">
        <el-descriptions :column="2" border>
          <el-descriptions-item label="来源云机">{{ restoreSourceItem.cloud_name || '--' }}</el-descriptions-item>
          <el-descriptions-item label="备份文件">{{ restoreSourceItem.artifact_name || '--' }}</el-descriptions-item>
          <el-descriptions-item label="小红书快照">{{ snapshotLabel(restoreSourceItem.xhs_snapshot) }}</el-descriptions-item>
          <el-descriptions-item label="快照摘要">{{ snapshotSubLabel(restoreSourceItem.xhs_snapshot) }}</el-descriptions-item>
        </el-descriptions>

        <el-form label-width="120px" class="restore-form">
          <el-form-item label="目标云机名称">
            <el-input v-model="restoreForm.target_name" placeholder="例如：xhs-restore-001" />
          </el-form-item>
          <el-form-item label="目标席位">
            <el-input-number v-model="restoreForm.target_index" :min="1" :max="9999" controls-position="right" />
          </el-form-item>
          <el-form-item label="导入后启动"><el-switch v-model="restoreForm.auto_start" /></el-form-item>
          <el-form-item label="校验备份包"><el-switch v-model="restoreForm.verify_checksum" /></el-form-item>
          <el-form-item label="校验小红书快照"><el-switch v-model="restoreForm.verify_xhs_snapshot" /></el-form-item>
        </el-form>
      </div>

      <template #footer>
        <div class="row-actions">
          <el-button @click="restoreDialogVisible = false">取消</el-button>
          <el-button type="primary" :loading="restoreSubmitting" @click="submitRestoreJob">开始恢复</el-button>
        </div>
      </template>
    </el-dialog>

    <el-drawer v-model="restoreDetailVisible" size="62%" :title="activeRestoreJob?.label || activeRestoreJob?.job_id || '恢复任务详情'">
      <template v-if="activeRestoreJob">
        <div class="detail-stack">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="任务 ID">{{ activeRestoreJob.job_id }}</el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="getRestoreStatusMeta(activeRestoreJob.status).type">{{ getRestoreStatusMeta(activeRestoreJob.status).label }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="来源云机">{{ activeRestoreJob.source_cloud_name || '--' }}</el-descriptions-item>
            <el-descriptions-item label="目标云机">{{ activeRestoreJob.target_name || '--' }} @ {{ activeRestoreJob.target_index || '--' }}</el-descriptions-item>
            <el-descriptions-item label="当前阶段">{{ activeRestoreJob.stage || '--' }}</el-descriptions-item>
            <el-descriptions-item label="校验结果">{{ restoreComparisonSummary(activeRestoreJob) }}</el-descriptions-item>
          </el-descriptions>

          <div class="drawer-block">
            <div class="detail-label">恢复后小红书快照</div>
            <div class="stack-cell">
              <strong>{{ snapshotLabel(activeRestoreJob.restored_xhs_snapshot) }}</strong>
              <span>{{ snapshotSubLabel(activeRestoreJob.restored_xhs_snapshot) }}</span>
            </div>
            <div class="row-actions row-actions-tight">
              <el-button size="small" :disabled="!activeRestoreJob.restored_xhs_snapshot?.download_url" @click="downloadXhsSidecar(activeRestoreJob.restored_xhs_snapshot)">
                下载恢复侧车
              </el-button>
            </div>
            <div v-if="activeRestoreJob.comparison?.warnings?.length" class="warning-list">
              <div v-for="item in activeRestoreJob.comparison.warnings" :key="item" class="warning-item">{{ item }}</div>
            </div>
          </div>

          <div class="drawer-block">
            <div class="detail-label">实时日志</div>
            <div class="job-log-list">
              <div v-for="log in activeRestoreJob.logs" :key="activeRestoreJob.job_id + '-' + log.timestamp + '-' + log.message" class="job-log-entry">
                <span>{{ formatDateTime(log.timestamp, 'YYYY-MM-DD HH:mm:ss') }}</span>
                <strong>{{ log.level?.toUpperCase?.() || 'INFO' }}</strong>
                <span>{{ log.message }}</span>
              </div>
            </div>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import {
  createBackupJob,
  createRestoreJob,
  createXhsAppBackupJob,
  fetchBackupJobDetail,
  fetchBackupJobs,
  fetchDeviceInventory,
  fetchRestoreJobDetail,
  fetchRestoreJobs,
  fetchXhsAppBackupJobDetail,
  fetchXhsAppBackupJobs,
  formatDateTime,
  getBackupStatusMeta,
  getDeviceStatusMeta,
  getRestoreStatusMeta,
  normalizeBackupJob,
  normalizeRestoreJob,
  normalizeXhsAppBackupJob,
  recognizeDeviceInstances,
  syncOfficialDeviceInventory
} from '../data/controlCenter'

const rawCloudRecords = ref([])
const backupJobs = ref([])
const xhsAppBackupJobs = ref([])
const restoreJobs = ref([])
const selectedRows = ref([])
const searchKeyword = ref('')
const statusFilter = ref('')
const versionFilter = ref('')
const dataSource = ref('api')
const cloudLoadErrorText = ref('')
const jobLoadErrorText = ref('')
const xhsJobLoadErrorText = ref('')
const restoreLoadErrorText = ref('')
const loadingClouds = ref(false)
const loadingJobs = ref(false)
const loadingXhsAppBackupJobs = ref(false)
const loadingRestoreJobs = ref(false)
const syncingOfficial = ref(false)
const submittingMode = ref('')
const xhsSubmittingMode = ref('')
const socketConnected = ref(false)
const detailVisible = ref(false)
const activeJob = ref(null)
const xhsDetailVisible = ref(false)
const activeXhsAppJob = ref(null)
const restoreDialogVisible = ref(false)
const restoreSubmitting = ref(false)
const restoreSourceJob = ref(null)
const restoreSourceItem = ref(null)
const restoreDetailVisible = ref(false)
const activeRestoreJob = ref(null)
const restoreForm = ref({
  target_name: '',
  target_index: 1,
  auto_start: true,
  verify_checksum: true,
  verify_xhs_snapshot: true
})

let backupSocket = null
let heartbeatTimer = null
let reconnectTimer = null
let manualSocketClose = false

const clouds = computed(() => recognizeDeviceInstances(rawCloudRecords.value))
const queuedJobs = computed(() => backupJobs.value.filter((job) => job.status === 'queued'))
const runningJobs = computed(() => backupJobs.value.filter((job) => job.status === 'running'))

const filteredClouds = computed(() => {
  return clouds.value.filter((item) => {
    const keyword = searchKeyword.value.trim().toLowerCase()
    const matchesKeyword = keyword
      ? [item.device_name, item.device_id, item.ip_address, item.current_account_name, item.current_account_uid].some((field) => String(field || '').toLowerCase().includes(keyword))
      : true
    const matchesStatus = statusFilter.value ? item.status === statusFilter.value : true
    const matchesVersion = versionFilter.value ? item.api_version === versionFilter.value : true
    return matchesKeyword && matchesStatus && matchesVersion
  })
})

const cloudEmptyText = computed(() => {
  if (searchKeyword.value || statusFilter.value || versionFilter.value) return '没有匹配条件的云机'
  return loadingClouds.value ? '正在加载云机池' : '当前没有可备份云机'
})
const loadIssueText = computed(() => [cloudLoadErrorText.value, jobLoadErrorText.value, xhsJobLoadErrorText.value, restoreLoadErrorText.value].filter(Boolean).join('；'))

const sortJobs = (jobs) => [...jobs].sort((left, right) => String(right.created_at || '').localeCompare(String(left.created_at || '')))
const previewLogs = (logs = []) => [...logs].slice(-4).reverse()
const summaryEntries = (summary = {}) => Object.entries(summary || {}).map(([key, value]) => ({ key, value }))
const normalizeProgress = (value) => Math.max(0, Math.min(100, Math.round(Number(value || 0) || 0)))

const progressBarStatus = (status) => {
  if (status === 'failed' || status === 'interrupted') return 'exception'
  if (status === 'completed') return 'success'
  return undefined
}

const formatBytes = (value) => {
  const bytes = Number(value || 0)
  if (!bytes) return '--'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = bytes
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${size.toFixed(index > 1 ? 2 : 0)} ${units[index]}`
}

const modeLabel = (mode) => ({ single: '单机备份', batch: '批量备份', all: '全量备份' }[mode] || mode || '--')

const snapshotLabel = (snapshot = {}) => {
  if (!snapshot || !snapshot.status || snapshot.status === 'skipped') return '未生成快照'
  if (snapshot.status === 'warning') return '快照有告警'
  if (snapshot.status === 'failed') return '快照失败'
  const owner = snapshot.owner_profile || {}
  return owner.owner_user_id || owner.owner_name || '快照已生成'
}

const snapshotSubLabel = (snapshot = {}) => {
  if (!snapshot || snapshot.status === 'skipped') return '未提取到可比较的小红书只读资料'
  const display = String(snapshot.account_display || '').trim()
  if (display) return display
  const owner = snapshot.owner_profile || {}
  const fields = [owner.owner_name, owner.owner_red_id || owner.owner_user_id].filter(Boolean)
  if (fields.length) return fields.join(' / ')
  if (snapshot.warnings?.length) return snapshot.warnings[0]
  return `侧车 ${snapshot.artifact_name || '--'}`
}

const restoreComparisonSummary = (job = {}) => job.comparison?.summary || (job.verify_xhs_snapshot ? '待校验' : '未开启快照校验')

const handleSelectionChange = (rows) => { selectedRows.value = rows }

const loadClouds = async () => {
  loadingClouds.value = true
  try {
    const result = await fetchDeviceInventory({ managedOnly: false, syncOfficial: false })
    rawCloudRecords.value = result.items
    dataSource.value = result.source
    cloudLoadErrorText.value = result.source === 'error' ? (result.message || '云机池接口异常，当前列表可能不完整') : ''
  } finally {
    loadingClouds.value = false
  }
}

const loadJobs = async () => {
  loadingJobs.value = true
  try {
    const result = await fetchBackupJobs({ limit: 50 })
    backupJobs.value = sortJobs(result.items)
    jobLoadErrorText.value = result.source === 'error' ? (result.message || '备份任务接口异常') : ''
  } finally {
    loadingJobs.value = false
  }
}

const loadXhsAppBackupJobs = async () => {
  loadingXhsAppBackupJobs.value = true
  try {
    const result = await fetchXhsAppBackupJobs({ limit: 50 })
    xhsAppBackupJobs.value = sortJobs(result.items)
    xhsJobLoadErrorText.value = result.source === 'error' ? (result.message || '小红书备份任务接口异常') : ''
  } finally {
    loadingXhsAppBackupJobs.value = false
  }
}

const loadRestoreJobs = async () => {
  loadingRestoreJobs.value = true
  try {
    const result = await fetchRestoreJobs({ limit: 50 })
    restoreJobs.value = sortJobs(result.items)
    restoreLoadErrorText.value = result.source === 'error' ? (result.message || '恢复任务接口异常') : ''
  } finally {
    loadingRestoreJobs.value = false
  }
}

const upsertJob = (job) => {
  const normalizedJob = normalizeBackupJob(job)
  backupJobs.value = sortJobs([normalizedJob, ...backupJobs.value.filter((item) => item.job_id !== normalizedJob.job_id)])
  if (activeJob.value?.job_id === normalizedJob.job_id) activeJob.value = normalizedJob
}

const upsertRestoreJob = (job) => {
  const normalizedJob = normalizeRestoreJob(job)
  restoreJobs.value = sortJobs([normalizedJob, ...restoreJobs.value.filter((item) => item.job_id !== normalizedJob.job_id)])
  if (activeRestoreJob.value?.job_id === normalizedJob.job_id) activeRestoreJob.value = normalizedJob
}

const upsertXhsAppBackupJob = (job) => {
  const normalizedJob = normalizeXhsAppBackupJob(job)
  xhsAppBackupJobs.value = sortJobs([normalizedJob, ...xhsAppBackupJobs.value.filter((item) => item.job_id !== normalizedJob.job_id)])
  if (activeXhsAppJob.value?.job_id === normalizedJob.job_id) activeXhsAppJob.value = normalizedJob
}

const handleSyncOfficial = async () => {
  syncingOfficial.value = true
  try {
    const result = await syncOfficialDeviceInventory()
    ElMessage.success(result.message || '官方云机池已同步')
    await loadClouds()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '同步官方云机池失败')
  } finally {
    syncingOfficial.value = false
  }
}

const createLabel = (mode, cloudNames) => {
  const timestamp = new Date().toISOString().slice(0, 19).replaceAll(':', '-')
  if (mode === 'single') return 'single-' + cloudNames[0] + '-' + timestamp
  if (mode === 'batch') return 'batch-' + cloudNames.length + '-clouds-' + timestamp
  return 'all-clouds-' + timestamp
}

const submitBackup = async ({ mode, cloudNames, confirmTitle, confirmMessage, loadingKey }) => {
  try {
    await ElMessageBox.confirm(confirmMessage, confirmTitle, { type: 'warning', confirmButtonText: '开始备份', cancelButtonText: '取消' })
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    throw error
  }

  submittingMode.value = loadingKey
  try {
    const job = await createBackupJob({ mode, cloud_names: cloudNames, label: createLabel(mode, cloudNames) })
    upsertJob(job)
    ElMessage.success(modeLabel(mode) + '任务已加入队列')
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '创建备份任务失败')
  } finally {
    submittingMode.value = ''
  }
}

const handleSingleBackup = async (row) => {
  await submitBackup({
    mode: 'single',
    cloudNames: [row.device_name],
    confirmTitle: '单机备份',
    confirmMessage: '将为云机“' + row.device_name + '”创建一个可复用备份包，是否继续？',
    loadingKey: 'single:' + row.device_name
  })
}

const handleBatchBackup = async () => {
  const cloudNames = [...new Set(selectedRows.value.map((item) => item.device_name).filter(Boolean))]
  if (cloudNames.length === 0) {
    ElMessage.warning('请先选择至少一台云机')
    return
  }
  await submitBackup({
    mode: 'batch',
    cloudNames,
    confirmTitle: '批量备份',
    confirmMessage: '将把已选中的 ' + cloudNames.length + ' 台云机加入备份队列，是否继续？',
    loadingKey: 'batch'
  })
}

const handleBackupAll = async () => {
  await submitBackup({
    mode: 'all',
    cloudNames: [],
    confirmTitle: '全量备份',
    confirmMessage: '将把当前官方主机接口返回的全部云机加入备份队列。这个过程可能持续较久并占用大量磁盘空间，是否继续？',
    loadingKey: 'all'
  })
}

const createXhsBackupLabel = (mode, cloudNames) => {
  const timestamp = new Date().toISOString().slice(0, 19).replaceAll(':', '-')
  if (mode === 'single') return 'xhs-single-' + cloudNames[0] + '-' + timestamp
  return 'xhs-batch-' + cloudNames.length + '-clouds-' + timestamp
}

const submitXhsAppBackup = async ({ mode, cloudNames, confirmTitle, confirmMessage, loadingKey }) => {
  try {
    await ElMessageBox.confirm(confirmMessage, confirmTitle, { type: 'warning', confirmButtonText: '开始备份', cancelButtonText: '取消' })
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    throw error
  }

  xhsSubmittingMode.value = loadingKey
  try {
    const job = await createXhsAppBackupJob({ mode, cloud_names: cloudNames, label: createXhsBackupLabel(mode, cloudNames), strict_clone: true })
    upsertXhsAppBackupJob(job)
    ElMessage.success('小红书备份任务已加入队列')
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '创建小红书备份任务失败')
  } finally {
    xhsSubmittingMode.value = ''
  }
}

const handleSingleXhsAppBackup = async (row) => {
  await submitXhsAppBackup({
    mode: 'single',
    cloudNames: [row.device_name],
    confirmTitle: '小红书备份',
    confirmMessage: '将按固定流程为云机“' + row.device_name + '”创建小红书备份包，并自动写入昵称和小红书号，是否继续？',
    loadingKey: 'single:' + row.device_name
  })
}

const handleBatchXhsAppBackup = async () => {
  const cloudNames = [...new Set(selectedRows.value.map((item) => item.device_name).filter(Boolean))]
  if (cloudNames.length === 0) {
    ElMessage.warning('请先选择至少一台云机')
    return
  }
  await submitXhsAppBackup({
    mode: 'batch',
    cloudNames,
    confirmTitle: '批量小红书备份',
    confirmMessage: '将按固定流程把已选中的 ' + cloudNames.length + ' 台云机加入小红书备份队列，是否继续？',
    loadingKey: 'batch'
  })
}

const openManifest = (job) => {
  if (!job.manifest_url) {
    ElMessage.warning('当前任务还没有可用清单')
    return
  }
  window.open(job.manifest_url, '_blank')
}

const downloadArtifact = (item) => {
  if (!item.download_url) {
    ElMessage.warning('该云机尚未生成可下载的备份文件')
    return
  }
  window.open(item.download_url, '_blank')
}

const downloadXhsSidecar = (snapshot) => {
  if (!snapshot?.download_url) {
    ElMessage.warning('当前没有可下载的小红书侧车')
    return
  }
  window.open(snapshot.download_url, '_blank')
}

const downloadXhsAppArtifact = (item) => {
  if (!item.download_url) {
    ElMessage.warning('该小红书备份包尚未生成')
    return
  }
  window.open(item.download_url, '_blank')
}

const openBackupJob = async (job) => {
  try {
    activeJob.value = await fetchBackupJobDetail(job.job_id)
    detailVisible.value = true
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '读取任务详情失败')
  }
}

const openXhsAppBackupJob = async (job) => {
  try {
    activeXhsAppJob.value = await fetchXhsAppBackupJobDetail(job.job_id)
    xhsDetailVisible.value = true
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '读取小红书备份详情失败')
  }
}

const buildDefaultRestoreName = (item) => {
  const base = String(item?.cloud_name || 'xhs-restore').replace(/[^\w\-.]+/g, '-').replace(/^-+|-+$/g, '') || 'xhs-restore'
  return base + '-restore-' + new Date().toISOString().slice(11, 19).replaceAll(':', '')
}

const openRestoreDialog = (job, item) => {
  restoreSourceJob.value = job
  restoreSourceItem.value = item
  restoreForm.value = {
    target_name: buildDefaultRestoreName(item),
    target_index: Number(item?.index_num || 1),
    auto_start: true,
    verify_checksum: true,
    verify_xhs_snapshot: true
  }
  restoreDialogVisible.value = true
}

const submitRestoreJob = async () => {
  if (!restoreSourceJob.value || !restoreSourceItem.value) {
    ElMessage.warning('未选择来源备份文件')
    return
  }
  if (!restoreForm.value.target_name.trim()) {
    ElMessage.warning('请填写目标云机名称')
    return
  }
  if (!Number.isFinite(Number(restoreForm.value.target_index)) || Number(restoreForm.value.target_index) <= 0) {
    ElMessage.warning('请填写有效的目标席位')
    return
  }

  restoreSubmitting.value = true
  try {
    const job = await createRestoreJob({
      source_job_id: restoreSourceJob.value.job_id,
      artifact_name: restoreSourceItem.value.artifact_name,
      target_name: restoreForm.value.target_name.trim(),
      target_index: Number(restoreForm.value.target_index),
      auto_start: restoreForm.value.auto_start,
      verify_checksum: restoreForm.value.verify_checksum,
      verify_xhs_snapshot: restoreForm.value.verify_xhs_snapshot
    })
    upsertRestoreJob(job)
    restoreDialogVisible.value = false
    ElMessage.success('恢复任务已加入队列')
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '创建恢复任务失败')
  } finally {
    restoreSubmitting.value = false
  }
}

const openRestoreJob = async (job) => {
  try {
    activeRestoreJob.value = await fetchRestoreJobDetail(job.job_id)
    restoreDetailVisible.value = true
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '读取恢复任务详情失败')
  }
}

const clearSocketTimers = () => {
  if (heartbeatTimer) {
    window.clearInterval(heartbeatTimer)
    heartbeatTimer = null
  }
  if (reconnectTimer) {
    window.clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
}

const connectBackupSocket = () => {
  clearSocketTimers()
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  backupSocket = new WebSocket(protocol + '://' + window.location.host + '/api/v1/ws/backups')

  backupSocket.onopen = () => {
    socketConnected.value = true
    heartbeatTimer = window.setInterval(() => {
      if (backupSocket?.readyState === WebSocket.OPEN) backupSocket.send(JSON.stringify({ type: 'ping' }))
    }, 30000)
  }

  backupSocket.onmessage = (event) => {
    try {
      const message = JSON.parse(event.data)
      if (message.type === 'backup_snapshot') backupJobs.value = sortJobs((message.data || []).map((item) => normalizeBackupJob(item)))
      if (message.type === 'backup_job_update' && message.data) upsertJob(message.data)
      if (message.type === 'xhs_app_backup_snapshot') xhsAppBackupJobs.value = sortJobs((message.data || []).map((item) => normalizeXhsAppBackupJob(item)))
      if (message.type === 'xhs_app_backup_job_update' && message.data) upsertXhsAppBackupJob(message.data)
      if (message.type === 'restore_snapshot') restoreJobs.value = sortJobs((message.data || []).map((item) => normalizeRestoreJob(item)))
      if (message.type === 'restore_job_update' && message.data) upsertRestoreJob(message.data)
    } catch (error) {
      console.error('解析备份监督消息失败', error)
    }
  }

  backupSocket.onerror = () => {
    socketConnected.value = false
  }

  backupSocket.onclose = () => {
    socketConnected.value = false
    clearSocketTimers()
    if (!manualSocketClose) reconnectTimer = window.setTimeout(() => connectBackupSocket(), 3000)
  }
}

onMounted(async () => {
  await Promise.all([loadClouds(), loadJobs(), loadXhsAppBackupJobs(), loadRestoreJobs()])
  connectBackupSocket()
})

onBeforeUnmount(() => {
  manualSocketClose = true
  clearSocketTimers()
  if (backupSocket) {
    backupSocket.close()
    backupSocket = null
  }
})
</script>

<style scoped>
.metric-forest { background: linear-gradient(135deg, #1f5a4a, #4d9074); }
.metric-amber { background: linear-gradient(135deg, #bc7a2d, #e0a741); }
.metric-brick { background: linear-gradient(135deg, #974e3a, #d37f57); }
.metric-ocean { background: linear-gradient(135deg, #30586d, #638da5); }
.page-alert { margin-bottom: 18px; }
.filters { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 18px; }
.filter-item { width: 160px; }
.filter-search { width: 340px; }
.device-table :deep(.el-table__cell) { padding: 16px 0; }
.stack-cell { display: flex; flex-direction: column; gap: 4px; }
.stack-cell strong { font-size: 14px; font-weight: 700; }
.stack-cell span { color: var(--text-subtle); font-size: 12px; }
.row-actions, .toolbar-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.row-actions-tight { gap: 6px; }
.detail-stack { display: flex; flex-direction: column; gap: 20px; }
.drawer-block { display: flex; flex-direction: column; gap: 12px; }
.detail-label { font-size: 14px; font-weight: 700; }
.restore-form { margin-top: 8px; }
.restore-table { margin-top: 18px; }
.restore-summary-grid, .snapshot-compare-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.snapshot-panel { display: flex; flex-direction: column; gap: 10px; padding: 16px; border-radius: 16px; background: rgba(31, 60, 57, 0.05); }
.snapshot-panel-title { font-weight: 700; font-size: 14px; }
.snapshot-panel-text { color: var(--text-subtle); font-size: 12px; line-height: 1.7; }
.warning-list { display: flex; flex-direction: column; gap: 8px; }
.warning-item { padding: 10px 12px; border-radius: 12px; background: rgba(188, 122, 45, 0.12); color: #8d5b1b; font-size: 12px; line-height: 1.7; }
@media (max-width: 1280px) { .restore-summary-grid, .snapshot-compare-grid { grid-template-columns: 1fr; } }
@media (max-width: 900px) { .filter-item, .filter-search { width: 100%; } }

/* --- redesign v11 backup center editorial refinement --- */
.backup-center-page .stack-cell {
  gap: 6px;
}

.backup-center-page .stack-cell strong {
  font-size: 15px;
  letter-spacing: -0.01em;
}

.backup-center-page .row-actions {
  justify-content: flex-end;
}

.backup-center-page .snapshot-panel {
  gap: 12px;
  padding: 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 22px;
  background: #fbfbf8;
}

.backup-center-page .snapshot-panel-title {
  color: #111111;
}

.backup-center-page .warning-item {
  border: 1px solid rgba(183, 255, 44, 0.24);
  background: rgba(183, 255, 44, 0.16);
  color: #556b0b;
}

.backup-center-page .restore-form {
  padding: 16px 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 22px;
  background: #fbfbf8;
}

.backup-center-page .detail-stack {
  gap: 20px;
}
</style>
