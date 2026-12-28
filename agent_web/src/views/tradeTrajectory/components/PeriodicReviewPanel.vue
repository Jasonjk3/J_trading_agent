<template>
  <div class="periodic-panel">
    <!-- 顶部周期导航条 -->
    <div class="period-nav-card">
      <div class="nav-left">
        <el-radio-group v-model="periodType" @change="onPeriodTypeChange">
          <el-radio-button label="daily">日复盘</el-radio-button>
          <el-radio-button label="weekly">周复盘</el-radio-button>
          <el-radio-button label="monthly">月复盘</el-radio-button>
        </el-radio-group>

        <div class="period-stepper">
          <el-button size="small" :icon="ArrowLeft" @click="shiftPeriod(-1)" />
          <span class="period-label">{{ workspace?.period.label || periodKey }}</span>
          <el-button size="small" :icon="ArrowRight" @click="shiftPeriod(1)" />
          <el-button size="small" @click="jumpToCurrent">当前</el-button>
        </div>
      </div>

      <div class="nav-right">
        <span v-if="workspace?.review" class="saved-badge">
          已保存 · {{ formatDateTime(workspace.review.updatedAt || workspace.review.reviewedAt) }}
        </span>
        <span v-else class="unsaved-badge">本周期尚未归档复盘</span>
      </div>
    </div>

    <div v-loading="loading" class="workspace-body">
      <!-- 周期自动 KPI 概览 -->
      <div v-if="workspace" class="period-kpi-grid">
        <div class="pk-card">
          <span class="pk-label">周期成交笔数</span>
          <span class="pk-val">{{ workspace.stats.totalTrades }}</span>
          <span class="pk-sub">平仓 {{ workspace.stats.closedTrades }} 笔</span>
        </div>
        <div class="pk-card">
          <span class="pk-label">周期净盈亏</span>
          <span class="pk-val" :class="pnlClass(workspace.stats.totalRealizedPnl)">
            {{ formatSignedMoney(workspace.stats.totalRealizedPnl) }}
          </span>
          <span class="pk-sub">盈 {{ workspace.stats.winCount }} / 亏 {{ workspace.stats.lossCount }}</span>
        </div>
        <div class="pk-card">
          <span class="pk-label">平仓胜率 / 盈亏比</span>
          <span class="pk-val">{{ workspace.stats.winRate.toFixed(1) }}%</span>
          <span class="pk-sub">
            盈亏比 {{ workspace.stats.profitFactor === null ? '∞' : workspace.stats.profitFactor.toFixed(2) }}
          </span>
        </div>
        <div class="pk-card">
          <span class="pk-label">单笔复盘覆盖率</span>
          <span class="pk-val">{{ workspace.stats.reviewCompletionRate.toFixed(1) }}%</span>
          <span class="pk-sub">已复盘 {{ workspace.stats.reviewedCount }} / {{ workspace.stats.totalTrades }}</span>
        </div>
        <div class="pk-card">
          <span class="pk-label">平均执行纪律分</span>
          <span class="pk-val">
            {{ workspace.stats.avgRating !== null ? `${workspace.stats.avgRating.toFixed(1)} ★` : '-' }}
          </span>
          <span class="pk-sub">累计手续费 {{ formatNumber(workspace.stats.totalFee) }}</span>
        </div>
      </div>

      <!-- 主内容两列布局：左自动数据洞察，右复盘编辑器 -->
      <div v-if="workspace" class="workspace-split">
        <!-- 左列：周期交易洞察 -->
        <div class="insight-col">
          <!-- 最佳 & 最差交易 Top 3 -->
          <div class="panel-box">
            <h4 class="box-title">本周期关键交易（最佳 / 最差 Top 3）</h4>
            <div class="top-trades-grid">
              <div class="top-group">
                <div class="top-group-head is-profit">盈利 Top 3</div>
                <template v-if="workspace.topWinners.length">
                  <div
                    v-for="t in workspace.topWinners"
                    :key="t.id"
                    class="top-trade-row"
                    @click="$emit('open-trade-review', t)"
                  >
                    <div class="tt-left">
                      <span class="tt-sym">{{ t.symbol }}</span>
                      <span class="tt-time">{{ formatShortTime(t.executedAt) }}</span>
                    </div>
                    <span class="tt-pnl is-profit">{{ formatSignedMoney(t.realizedPnl) }}</span>
                  </div>
                </template>
                <div v-else class="mini-empty">本周期暂无盈利成交</div>
              </div>

              <div class="top-group">
                <div class="top-group-head is-loss">亏损 Top 3</div>
                <template v-if="workspace.topLosers.length">
                  <div
                    v-for="t in workspace.topLosers"
                    :key="t.id"
                    class="top-trade-row"
                    @click="$emit('open-trade-review', t)"
                  >
                    <div class="tt-left">
                      <span class="tt-sym">{{ t.symbol }}</span>
                      <span class="tt-time">{{ formatShortTime(t.executedAt) }}</span>
                    </div>
                    <span class="tt-pnl is-loss">{{ formatSignedMoney(t.realizedPnl) }}</span>
                  </div>
                </template>
                <div v-else class="mini-empty">本周期暂无亏损成交</div>
              </div>
            </div>
          </div>

          <!-- 复盘标签与情绪分布 -->
          <div class="panel-box">
            <h4 class="box-title">本周期复盘归因统计</h4>
            <div class="tag-stat-section">
              <div class="sub-head">高频问题标签</div>
              <div v-if="workspace.negativeTagStats.length" class="stat-pill-list">
                <span v-for="item in workspace.negativeTagStats" :key="item.tag" class="stat-pill is-negative">
                  {{ item.tag }} ×{{ item.count }}（{{ formatSignedMoney(item.totalPnl) }}）
                </span>
              </div>
              <div v-else class="mini-empty">暂无问题标签统计（完成单笔复盘后自动汇总）</div>
            </div>

            <div class="tag-stat-section">
              <div class="sub-head">高频亮点标签</div>
              <div v-if="workspace.positiveTagStats.length" class="stat-pill-list">
                <span v-for="item in workspace.positiveTagStats" :key="item.tag" class="stat-pill is-positive">
                  {{ item.tag }} ×{{ item.count }}（{{ formatSignedMoney(item.totalPnl) }}）
                </span>
              </div>
              <div v-else class="mini-empty">暂无亮点标签统计</div>
            </div>

            <div v-if="workspace.emotionStats.length" class="tag-stat-section">
              <div class="sub-head">情绪表现分布</div>
              <div class="stat-pill-list">
                <span v-for="emo in workspace.emotionStats" :key="emo.emotion" class="stat-pill is-neutral">
                  {{ emotionLabel(emo.emotion) }} {{ emo.count }} 次 · 均盈亏 {{ formatSignedMoney(emo.avgPnl) }}
                </span>
              </div>
            </div>
          </div>

          <!-- 品种盈亏明细 -->
          <div class="panel-box">
            <h4 class="box-title">交易对表现拆分</h4>
            <el-table
              v-if="workspace.symbolBreakdown.length"
              :data="workspace.symbolBreakdown"
              size="small"
              class="sym-table"
            >
              <el-table-column prop="symbol" label="交易对" min-width="130" />
              <el-table-column prop="tradeCount" label="笔数" width="68" align="right" />
              <el-table-column label="胜率" width="76" align="right">
                <template #default="{ row }">{{ row.winRate.toFixed(1) }}%</template>
              </el-table-column>
              <el-table-column label="净盈亏" min-width="105" align="right">
                <template #default="{ row }">
                  <span :class="pnlClass(row.realizedPnl)" class="num-bold">
                    {{ formatSignedMoney(row.realizedPnl) }}
                  </span>
                </template>
              </el-table-column>
            </el-table>
            <div v-else class="mini-empty">该周期内暂无实盘成交记录</div>
          </div>
        </div>

        <!-- 右列：周期复盘编辑器 -->
        <div class="editor-col">
          <div class="panel-box">
            <div class="editor-head">
              <h4 class="box-title">周期复盘文档</h4>
              <div class="editor-head-ops">
                <el-select
                  :model-value="selectedModelId"
                  placeholder="默认模型"
                  size="small"
                  clearable
                  filterable
                  style="width: 175px"
                  @update:model-value="$emit('update:selectedModelId', $event ?? null)"
                >
                  <el-option
                    v-for="m in models"
                    :key="m.id"
                    :label="formatModelLabel(m)"
                    :value="m.id"
                  >
                    <div class="model-opt-row">
                      <span>{{ m.name || m.model_id }}</span>
                      <span class="model-opt-tag">{{ m.is_default ? '默认' : m.provider }}</span>
                    </div>
                  </el-option>
                </el-select>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="generatingAi"
                  @click="handleGenerateAiReport"
                >
                  {{ generatingAi ? 'AI 生成中...' : aiSummaryMd ? '重新生成 AI 报告' : 'AI 生成周期报告' }}
                </el-button>
                <el-popconfirm
                  v-if="workspace.review"
                  title="确定删除本周期的复盘文档吗？"
                  confirm-button-text="删除"
                  cancel-button-text="取消"
                  @confirm="handleDelete"
                >
                  <template #reference>
                    <el-button size="small" type="danger" plain :loading="deleting">删除</el-button>
                  </template>
                </el-popconfirm>
                <el-button size="small" type="primary" :loading="saving" @click="handleSave">
                  保存周期复盘
                </el-button>
              </div>
            </div>

            <!-- AI 周期复盘报告展示区（Phase 3） -->
            <div v-if="aiSummaryMd" class="ai-periodic-box">
              <div class="ai-periodic-head">
                <div class="ai-periodic-title">
                  <span class="ai-pill">AI 周期报告</span>
                  <span v-if="aiModelName" class="ai-periodic-meta">
                    {{ aiModelName }} · {{ formatDateTime(aiGeneratedAt) }}
                  </span>
                </div>
                <el-button link size="small" type="primary" @click="adoptAiSummaryToNotes">
                  追加到复盘笔记
                </el-button>
              </div>
              <div class="ai-periodic-content">
                <AssistantMarkdown :content="aiSummaryMd" />
              </div>
            </div>

            <el-form label-position="top" class="periodic-form">
              <div class="form-row-head">
                <el-form-item label="复盘标题" style="flex: 1">
                  <el-input
                    v-model="form.title"
                    maxlength="120"
                    :placeholder="`${workspace.period.label}复盘`"
                  />
                </el-form-item>
                <el-form-item label="周期执行评分">
                  <el-rate v-model="form.ratingValue" clearable />
                </el-form-item>
              </div>

              <el-form-item label="本周期做得好的地方（保留优势）">
                <el-input
                  v-model="form.highlights"
                  type="textarea"
                  :rows="2"
                  maxlength="4000"
                  placeholder="总结本周期带来正期望的操作、仓位管理或纪律执行..."
                />
              </el-form-item>

              <el-form-item label="本周期暴露的核心问题">
                <el-input
                  v-model="form.mistakes"
                  type="textarea"
                  :rows="2"
                  maxlength="4000"
                  placeholder="记录造成回撤或偏离交易系统的核心原因..."
                />
              </el-form-item>

              <el-form-item>
                <template #label>
                  <div class="md-head-row">
                    <span>详细复盘笔记（Markdown）</span>
                    <div class="md-head-tools">
                      <el-button link size="small" @click="applyTemplate">套用周期模板</el-button>
                      <el-radio-group v-model="noteMode" size="small">
                        <el-radio-button label="edit">编辑</el-radio-button>
                        <el-radio-button label="preview">预览</el-radio-button>
                      </el-radio-group>
                    </div>
                  </div>
                </template>
                <el-input
                  v-if="noteMode === 'edit'"
                  v-model="form.contentMd"
                  type="textarea"
                  :rows="8"
                  maxlength="30000"
                  placeholder="可记录资金曲线变化、典型案例、心态演变..."
                />
                <div v-else class="md-preview">
                  <AssistantMarkdown v-if="form.contentMd.trim()" :content="form.contentMd" />
                  <div v-else class="mini-empty">暂无复盘笔记内容</div>
                </div>
              </el-form-item>

              <el-form-item label="下一周期交易计划与风控底线">
                <el-input
                  v-model="form.nextPlan"
                  type="textarea"
                  :rows="2"
                  maxlength="4000"
                  placeholder="写下下一周期必须遵守的 1~3 条硬性规则..."
                />
              </el-form-item>
            </el-form>
          </div>
        </div>
      </div>

      <!-- 历史周期复盘归档 -->
      <div class="panel-box archive-box">
        <div class="archive-head">
          <h4 class="box-title">历史周期复盘归档</h4>
          <el-select
            v-model="archiveTypeFilter"
            placeholder="全部粒度"
            clearable
            size="small"
            style="width: 120px"
            @change="fetchArchiveList"
          >
            <el-option label="日复盘" value="daily" />
            <el-option label="周复盘" value="weekly" />
            <el-option label="月复盘" value="monthly" />
          </el-select>
        </div>

        <div v-if="archiveList.length" class="archive-list">
          <div
            v-for="item in archiveList"
            :key="item.id"
            class="archive-row"
            :class="{
              'is-active':
                item.periodType === periodType &&
                item.periodKey === workspace?.period.periodKey &&
                (item.accountId || '') === (accountId || ''),
            }"
            @click="loadArchivedReview(item)"
          >
            <div class="ar-left">
              <span class="ar-type">{{ periodTypeLabel(item.periodType) }}</span>
              <span class="ar-key">{{ item.periodKey }}</span>
              <span class="ar-title">{{ item.title || '周期复盘' }}</span>
              <span class="ar-acc">{{ item.accountRemark || '全部实盘账户' }}</span>
            </div>
            <div class="ar-right">
              <span v-if="item.rating" class="ar-stars">{{ '★'.repeat(item.rating) }}</span>
              <span
                v-if="item.summarySnapshot?.totalRealizedPnl !== undefined"
                class="ar-pnl"
                :class="pnlClass(String(item.summarySnapshot.totalRealizedPnl))"
              >
                {{ formatSignedMoney(String(item.summarySnapshot.totalRealizedPnl)) }}
              </span>
              <span class="ar-date">{{ formatDateTime(item.updatedAt || item.reviewedAt) }}</span>
            </div>
          </div>
        </div>
        <div v-else class="mini-empty">暂无已保存的周期复盘记录</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import AssistantMarkdown from '@/components/AssistantMarkdown.vue'
import {
  tradeTrajectoryApi,
  type PeriodicReviewItem,
  type PeriodicWorkspaceRes,
  type ReviewPeriodType,
  type ReviewPresetsRes,
  type TradeTrajectoryItem,
} from '@/api/tradeTrajectory'
import type { ModelItem } from '@/api/modelManagement'

const props = withDefaults(
  defineProps<{
    accountId: string
    presets: ReviewPresetsRes | null
    models?: ModelItem[]
    selectedModelId?: number | null
  }>(),
  { models: () => [], selectedModelId: null }
)

defineEmits<{
  'open-trade-review': [trade: TradeTrajectoryItem]
  'update:selectedModelId': [value: number | null]
}>()

const loading = ref(false)
const saving = ref(false)
const deleting = ref(false)
const generatingAi = ref(false)
const periodType = ref<ReviewPeriodType>('weekly')
const periodKey = ref<string>('')
const noteMode = ref<'edit' | 'preview'>('edit')
const workspace = ref<PeriodicWorkspaceRes | null>(null)
const aiSummaryMd = ref('')
const aiModelName = ref('')
const aiGeneratedAt = ref<string | null>(null)

const archiveTypeFilter = ref<'' | ReviewPeriodType>('')
const archiveList = ref<PeriodicReviewItem[]>([])

const form = reactive({
  title: '',
  ratingValue: 0,
  highlights: '',
  mistakes: '',
  contentMd: '',
  nextPlan: '',
})

function formatDailyKey(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function formatMonthlyKey(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  return `${y}-${m}`
}

function formatIsoWeekKey(d: Date): string {
  const target = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()))
  const dayNum = target.getUTCDay() || 7
  target.setUTCDate(target.getUTCDate() + 4 - dayNum)
  const yearStart = new Date(Date.UTC(target.getUTCFullYear(), 0, 1))
  const weekNo = Math.ceil(((target.getTime() - yearStart.getTime()) / 86400000 + 1) / 7)
  return `${target.getUTCFullYear()}-W${String(weekNo).padStart(2, '0')}`
}

function currentKeyFor(type: ReviewPeriodType): string {
  const now = new Date()
  if (type === 'daily') return formatDailyKey(now)
  if (type === 'monthly') return formatMonthlyKey(now)
  return formatIsoWeekKey(now)
}

function shiftPeriod(delta: number) {
  const baseIso = workspace.value?.period.startTime
  const baseDate = baseIso ? new Date(baseIso) : new Date()
  if (periodType.value === 'daily') {
    baseDate.setDate(baseDate.getDate() + delta)
    periodKey.value = formatDailyKey(baseDate)
  } else if (periodType.value === 'weekly') {
    baseDate.setDate(baseDate.getDate() + delta * 7)
    periodKey.value = formatIsoWeekKey(baseDate)
  } else {
    baseDate.setMonth(baseDate.getMonth() + delta)
    periodKey.value = formatMonthlyKey(baseDate)
  }
  fetchWorkspace()
}

function jumpToCurrent() {
  periodKey.value = currentKeyFor(periodType.value)
  fetchWorkspace()
}

function onPeriodTypeChange() {
  periodKey.value = currentKeyFor(periodType.value)
  fetchWorkspace()
}

function fillForm(ws: PeriodicWorkspaceRes | null) {
  const rev = ws?.review
  form.title = rev?.title || ''
  form.ratingValue = rev?.rating ?? 0
  form.highlights = rev?.highlights || ''
  form.mistakes = rev?.mistakes || ''
  form.contentMd = rev?.contentMd || ''
  form.nextPlan = rev?.nextPlan || ''
  aiSummaryMd.value = rev?.aiSummaryMd || ''
  aiModelName.value = rev?.aiModelName || ''
  aiGeneratedAt.value = rev?.aiGeneratedAt || null
  noteMode.value = 'edit'
}

async function fetchWorkspace() {
  loading.value = true
  try {
    const res = await tradeTrajectoryApi.getPeriodicWorkspace({
      periodType: periodType.value,
      periodKey: periodKey.value || undefined,
      accountId: props.accountId || undefined,
    })
    workspace.value = res
    periodKey.value = res.period.periodKey
    fillForm(res)
  } finally {
    loading.value = false
  }
}

async function fetchArchiveList() {
  try {
    const res = await tradeTrajectoryApi.listPeriodicReviews({
      periodType: archiveTypeFilter.value || undefined,
      page: 1,
      pageSize: 30,
    })
    archiveList.value = res.list || []
  } catch {
    archiveList.value = []
  }
}

function applyTemplate() {
  const tpl = workspace.value?.markdownTemplate || ''
  if (!tpl) return
  form.contentMd = form.contentMd.trim() ? `${form.contentMd.trim()}\n\n${tpl}` : tpl
  noteMode.value = 'edit'
}

async function handleGenerateAiReport() {
  if (!workspace.value) return
  generatingAi.value = true
  try {
    const res = await tradeTrajectoryApi.generatePeriodicAiReport({
      periodType: workspace.value.period.periodType,
      periodKey: workspace.value.period.periodKey,
      accountId: props.accountId || null,
      llmModelId: props.selectedModelId ?? undefined,
      saveToReview: true,
    })
    aiSummaryMd.value = res.aiSummaryMd
    aiModelName.value = res.modelName
    aiGeneratedAt.value = res.generatedAt
    ElMessage.success('AI 周期复盘报告已生成并保存')
    await Promise.all([fetchWorkspace(), fetchArchiveList()])
  } finally {
    generatingAi.value = false
  }
}

function formatModelLabel(m: ModelItem): string {
  const name = m.name || m.model_id
  return m.is_default ? `${name}（默认）` : name
}

function adoptAiSummaryToNotes() {
  if (!aiSummaryMd.value.trim()) return
  const block = `---\n**AI 周期复盘报告（${aiModelName.value || 'AI'}）**\n\n${aiSummaryMd.value.trim()}`
  form.contentMd = form.contentMd.trim() ? `${form.contentMd.trim()}\n\n${block}` : block
  noteMode.value = 'edit'
  ElMessage.success('已追加到复盘笔记，点击「保存周期复盘」即可持久化')
}

async function handleSave() {
  if (!workspace.value) return
  const hasContent =
    !!form.title.trim() ||
    form.ratingValue > 0 ||
    !!form.highlights.trim() ||
    !!form.mistakes.trim() ||
    !!form.contentMd.trim() ||
    !!form.nextPlan.trim()

  if (!hasContent) {
    ElMessage.warning('请至少填写评分、亮点、问题、复盘笔记或下周期计划中的一项')
    return
  }

  saving.value = true
  try {
    await tradeTrajectoryApi.upsertPeriodicReview({
      periodType: workspace.value.period.periodType,
      periodKey: workspace.value.period.periodKey,
      accountId: props.accountId || null,
      title: form.title.trim() || null,
      rating: form.ratingValue > 0 ? form.ratingValue : null,
      highlights: form.highlights.trim() || null,
      mistakes: form.mistakes.trim() || null,
      contentMd: form.contentMd.trim() || null,
      nextPlan: form.nextPlan.trim() || null,
    })
    ElMessage.success('周期复盘已保存')
    await Promise.all([fetchWorkspace(), fetchArchiveList()])
  } finally {
    saving.value = false
  }
}

async function handleDelete() {
  const id = workspace.value?.review?.id
  if (!id) return
  deleting.value = true
  try {
    await tradeTrajectoryApi.deletePeriodicReview(id)
    ElMessage.success('周期复盘已删除')
    await Promise.all([fetchWorkspace(), fetchArchiveList()])
  } finally {
    deleting.value = false
  }
}

function loadArchivedReview(item: PeriodicReviewItem) {
  periodType.value = item.periodType as ReviewPeriodType
  periodKey.value = item.periodKey
  fetchWorkspace()
}

function periodTypeLabel(type: string): string {
  if (type === 'daily') return '日复盘'
  if (type === 'weekly') return '周复盘'
  if (type === 'monthly') return '月复盘'
  return type
}

function emotionLabel(value: string): string {
  const hit = props.presets?.emotions.find((e) => e.value === value)
  return hit ? hit.label : value
}

function pnlClass(val: string): string {
  const n = Number(val)
  if (!Number.isFinite(n) || n === 0) return 'is-flat'
  return n > 0 ? 'is-profit' : 'is-loss'
}

function formatNumber(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === '') return '-'
  const n = Number(val)
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 6 }) : String(val)
}

function formatSignedMoney(val: string): string {
  const n = Number(val)
  if (!Number.isFinite(n) || n === 0) return '0.00'
  return `${n > 0 ? '+' : ''}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`
}

function formatShortTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

watch(
  () => props.accountId,
  () => {
    fetchWorkspace()
  }
)

defineExpose({
  refresh: () => Promise.all([fetchWorkspace(), fetchArchiveList()]),
})

onMounted(() => {
  periodKey.value = currentKeyFor(periodType.value)
  Promise.all([fetchWorkspace(), fetchArchiveList()])
})
</script>

<style scoped>
.periodic-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.period-nav-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px 20px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--color-border);
  background: var(--color-bg-card);
  box-shadow: var(--shadow-card);
}

.nav-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
}

.period-stepper {
  display: flex;
  align-items: center;
  gap: 8px;
}

.period-label {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
  min-width: 160px;
  text-align: center;
}

.saved-badge {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-profit);
  background: var(--color-profit-bg);
  border: 1px solid var(--color-profit-border);
  padding: 4px 10px;
  border-radius: var(--radius-full);
}

.unsaved-badge {
  font-size: 12px;
  color: var(--color-text-muted);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  padding: 4px 10px;
  border-radius: var(--radius-full);
}

.workspace-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.period-kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}

.pk-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.pk-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.pk-val {
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.pk-val.is-profit { color: var(--color-profit); }
.pk-val.is-loss { color: var(--color-loss); }

.pk-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.workspace-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 16px;
  align-items: start;
}

.insight-col,
.editor-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-box {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-card);
}

.box-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
  margin-bottom: 12px;
}

.top-trades-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.top-group {
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.top-group-head {
  font-size: 12px;
  font-weight: 700;
}

.top-group-head.is-profit { color: var(--color-profit); }
.top-group-head.is-loss { color: var(--color-loss); }

.top-trade-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: #FFFFFF;
  border: 1px solid var(--color-border-light);
  cursor: pointer;
  transition: border-color var(--transition-fast);
}

.top-trade-row:hover {
  border-color: var(--color-primary);
}

.tt-left {
  display: flex;
  flex-direction: column;
}

.tt-sym {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.tt-time {
  font-size: 11px;
  color: var(--color-text-muted);
}

.tt-pnl {
  font-size: 12px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.tt-pnl.is-profit { color: var(--color-profit); }
.tt-pnl.is-loss { color: var(--color-loss); }

.tag-stat-section {
  margin-bottom: 12px;
}

.tag-stat-section:last-child {
  margin-bottom: 0;
}

.sub-head {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  margin-bottom: 6px;
}

.stat-pill-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.stat-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: var(--radius-full);
}

.stat-pill.is-negative {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.stat-pill.is-positive {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.stat-pill.is-neutral {
  color: var(--color-text-secondary);
  background: var(--color-bg-hover);
}

.num-bold {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.num-bold.is-profit { color: var(--color-profit); }
.num-bold.is-loss { color: var(--color-loss); }
.num-bold.is-flat { color: var(--color-text-muted); }

.mini-empty {
  font-size: 12px;
  color: var(--color-text-muted);
  padding: 6px 0;
}

.editor-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.editor-head .box-title {
  margin-bottom: 0;
}

.editor-head-ops {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ai-periodic-box {
  margin-bottom: 14px;
  border: 1px solid var(--color-info-border);
  border-radius: var(--radius-md);
  background: #F8FAFF;
  padding: 12px 14px;
}

.ai-periodic-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.ai-periodic-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ai-pill {
  font-size: 11px;
  font-weight: 700;
  color: var(--color-primary-dark);
  background: #FFFFFF;
  border: 1px solid var(--color-info-border);
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.ai-periodic-meta {
  font-size: 11px;
  color: var(--color-text-muted);
}

.ai-periodic-content {
  background: #FFFFFF;
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  max-height: 360px;
  overflow-y: auto;
}

.model-opt-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.model-opt-tag {
  font-size: 11px;
  color: var(--color-text-muted);
}

.form-row-head {
  display: flex;
  align-items: flex-start;
  gap: 16px;
}

.md-head-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.md-head-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.md-preview {
  width: 100%;
  min-height: 180px;
  padding: 14px 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
}

.archive-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.archive-head .box-title {
  margin-bottom: 0;
}

.archive-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.archive-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-light);
  background: var(--color-bg-secondary);
  cursor: pointer;
  transition: all var(--transition-fast);
}

.archive-row:hover,
.archive-row.is-active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
}

.ar-left,
.ar-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
}

.ar-type {
  font-weight: 700;
  color: var(--color-primary);
  background: #FFFFFF;
  border: 1px solid var(--color-info-border);
  padding: 1px 7px;
  border-radius: var(--radius-xs);
}

.ar-key {
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.ar-title {
  color: var(--color-text-primary);
  font-weight: 600;
}

.ar-acc,
.ar-date {
  color: var(--color-text-muted);
}

.ar-stars {
  color: var(--color-warning);
}

.ar-pnl {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.ar-pnl.is-profit { color: var(--color-profit); }
.ar-pnl.is-loss { color: var(--color-loss); }
.ar-pnl.is-flat { color: var(--color-text-muted); }

@media (max-width: 1180px) {
  .workspace-split {
    grid-template-columns: 1fr;
  }
  .period-kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .top-trades-grid,
  .period-kpi-grid {
    grid-template-columns: 1fr;
  }
}
</style>
