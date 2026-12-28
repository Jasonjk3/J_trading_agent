<template>
  <el-drawer
    :model-value="modelValue"
    title="交易复盘"
    size="740px"
    destroy-on-close
    class="trade-review-drawer"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div v-loading="loadingDetail" class="drawer-body">
      <template v-if="activeTrade">
        <!-- 交易现场概览卡 -->
        <section class="trade-snapshot">
          <div class="snapshot-top">
            <div class="snapshot-title-group">
              <span class="snapshot-symbol">{{ activeTrade.symbol }}</span>
              <span class="action-badge" :class="actionBadgeClass(activeTrade.action)">
                {{ actionLabel(activeTrade.action) }}
              </span>
              <span v-if="activeTrade.instType" class="meta-chip">{{ activeTrade.instType }}</span>
              <span class="meta-chip" :class="activeTrade.source === 'agent' ? 'is-agent' : ''">
                {{ activeTrade.source === 'agent' ? `AI · ${activeTrade.agentContext?.agentName || 'Agent'}` : '手工交易' }}
              </span>
            </div>
            <div class="snapshot-pnl" :class="pnlClass(activeTrade.realizedPnl)">
              {{ formatSignedMoney(activeTrade.realizedPnl) }}
            </div>
          </div>

          <div class="snapshot-grid">
            <div class="metric-cell">
              <span class="metric-label">成交均价</span>
              <span class="metric-value">{{ formatNumber(activeTrade.price) }}</span>
            </div>
            <div class="metric-cell">
              <span class="metric-label">成交数量</span>
              <span class="metric-value">{{ formatNumber(activeTrade.quantity) }}</span>
            </div>
            <div class="metric-cell">
              <span class="metric-label">成交额</span>
              <span class="metric-value">{{ formatNumber(activeTrade.amount) }}</span>
            </div>
            <div class="metric-cell">
              <span class="metric-label">手续费</span>
              <span class="metric-value">
                {{ formatNumber(activeTrade.fee) }} {{ activeTrade.feeCcy || '' }}
              </span>
            </div>
          </div>

          <div class="snapshot-meta-row">
            <span>成交时间：{{ formatDateTime(activeTrade.executedAt) }}</span>
            <span>账户：{{ activeTrade.accountRemark }}</span>
            <span v-if="activeTrade.orderId">订单号：{{ activeTrade.orderId }}</span>
          </div>
        </section>

        <!-- K 线买卖点回放（可展开/收起） -->
        <section class="kline-section">
          <div class="kline-toggle-bar" @click="showKline = !showKline">
            <span class="kline-toggle-title">行情现场还原（K 线买卖点回放）</span>
            <span class="kline-toggle-btn">{{ showKline ? '收起图表' : '展开 K 线图' }}</span>
          </div>
          <TradeKlineReplayChart
            v-if="showKline"
            :trade-ids="[activeTrade.id]"
            :height="280"
          />
        </section>

        <!-- AI Agent 决策现场还原 -->
        <section v-if="activeTrade.agentContext" class="agent-context-box">
          <div class="section-head">
            <span class="section-label">AI 决策上下文还原</span>
            <span class="section-sub">{{ activeTrade.agentContext.agentName }}</span>
          </div>
          <p v-if="activeTrade.agentContext.reason" class="agent-reason">
            {{ activeTrade.agentContext.reason }}
          </p>
          <p v-if="activeTrade.agentContext.marketThesis" class="agent-thesis">
            <strong>市场观点：</strong>{{ activeTrade.agentContext.marketThesis }}
          </p>
          <div
            v-if="activeTrade.agentContext.chainOfThought && activeTrade.agentContext.chainOfThought.length"
            class="cot-block"
          >
            <div class="cot-title">思维链要点（{{ activeTrade.agentContext.chainOfThought.length }} 步）</div>
            <ul class="cot-list">
              <li v-for="(step, idx) in activeTrade.agentContext.chainOfThought" :key="idx">
                {{ formatCotStep(step) }}
              </li>
            </ul>
          </div>
        </section>

        <!-- AI 复盘诊断区块（Phase 3） -->
        <section class="ai-review-card">
          <div class="ai-card-head">
            <div class="ai-title-wrap">
              <span class="ai-badge">AI 复盘教练</span>
              <span v-if="aiModelName" class="ai-meta">
                {{ aiModelName }} · {{ formatDateTime(aiGeneratedAt) }}
              </span>
            </div>
            <div class="ai-head-ops">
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
                v-if="aiReviewMd"
                size="small"
                link
                type="primary"
                @click="adoptAiReviewToNotes"
              >
                追加到复盘笔记
              </el-button>
              <el-button
                size="small"
                type="primary"
                plain
                :loading="generatingAi"
                @click="handleGenerateAi"
              >
                {{ generatingAi ? 'AI 诊断中...' : aiReviewMd ? '重新 AI 诊断' : '一键 AI 诊断' }}
              </el-button>
            </div>
          </div>

          <div v-if="aiReviewMd" class="ai-card-body">
            <AssistantMarkdown :content="aiReviewMd" />
          </div>
          <p v-else class="ai-empty-hint">
            结合成交事实、窗口 K 线高低点、Agent 决策与你的自评笔记，自动输出客观执行评估与改进清单。
          </p>
        </section>

        <!-- 结构化复盘表单 -->
        <el-form label-position="top" class="review-form">
          <div class="form-row-two">
            <el-form-item label="执行纪律评分">
              <div class="rating-row">
                <el-rate
                  v-model="form.ratingValue"
                  :texts="['严重失控', '执行偏弱', '中规中矩', '纪律良好', '完美执行']"
                  show-text
                  clearable
                />
              </div>
            </el-form-item>
          </div>

          <el-form-item label="交易时情绪状态">
            <div class="emotion-pills">
              <button
                v-for="item in emotionOptions"
                :key="item.value"
                type="button"
                class="pill-btn"
                :class="[
                  item.tone === 'positive' ? 'is-positive' : 'is-negative',
                  { 'is-selected': form.emotion === item.value },
                ]"
                @click="toggleEmotion(item.value)"
              >
                {{ item.label }}
              </button>
            </div>
          </el-form-item>

          <el-form-item label="做对了什么（亮点标签）">
            <div class="tag-picker">
              <button
                v-for="tag in mergedPositiveTags"
                :key="tag"
                type="button"
                class="tag-pill is-positive"
                :class="{ 'is-selected': form.positiveTags.includes(tag) }"
                @click="toggleTag('positive', tag)"
              >
                + {{ tag }}
              </button>
              <div class="custom-tag-input">
                <el-input
                  v-model="customPosTag"
                  size="small"
                  placeholder="自定义亮点标签，回车添加"
                  @keyup.enter="addCustomTag('positive')"
                />
                <el-button size="small" @click="addCustomTag('positive')">添加</el-button>
              </div>
            </div>
          </el-form-item>

          <el-form-item label="错在哪了（问题/归因标签）">
            <div class="tag-picker">
              <button
                v-for="tag in mergedNegativeTags"
                :key="tag"
                type="button"
                class="tag-pill is-negative"
                :class="{ 'is-selected': form.negativeTags.includes(tag) }"
                @click="toggleTag('negative', tag)"
              >
                ! {{ tag }}
              </button>
              <div class="custom-tag-input">
                <el-input
                  v-model="customNegTag"
                  size="small"
                  placeholder="自定义问题标签，回车添加"
                  @keyup.enter="addCustomTag('negative')"
                />
                <el-button size="small" @click="addCustomTag('negative')">添加</el-button>
              </div>
            </div>
          </el-form-item>

          <el-form-item label="入场 / 操作逻辑简述">
            <el-input
              v-model="form.entryReason"
              type="textarea"
              :rows="2"
              maxlength="2000"
              show-word-limit
              placeholder="简述触发这笔交易的信号、依据或当时想法..."
            />
          </el-form-item>

          <el-form-item>
            <template #label>
              <div class="md-label-row">
                <span>复盘笔记（支持 Markdown）</span>
                <div class="md-tools">
                  <el-button link size="small" @click="applyTemplate">套用模板</el-button>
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
              :rows="7"
              maxlength="20000"
              placeholder="记录市场演变、计划与执行的偏差、核心反思..."
            />
            <div v-else class="md-preview-box">
              <AssistantMarkdown v-if="form.contentMd.trim()" :content="form.contentMd" />
              <div v-else class="md-empty">暂无复盘笔记内容</div>
            </div>
          </el-form-item>

          <el-form-item label="下次改进动作 / 交易纪律">
            <el-input
              v-model="form.improvementAction"
              type="textarea"
              :rows="2"
              maxlength="2000"
              placeholder="提炼 1~2 条具体可执行的改进动作，例如：突破回踩确认后再入场、单笔止损不超过 1.5%"
            />
          </el-form-item>
        </el-form>
      </template>
    </div>

    <template #footer>
      <div class="drawer-footer">
        <div>
          <el-popconfirm
            v-if="activeTrade?.reviewed"
            title="确定删除这条复盘记录吗？删除后可重新填写。"
            confirm-button-text="删除"
            cancel-button-text="取消"
            @confirm="handleDelete"
          >
            <template #reference>
              <el-button type="danger" plain :loading="deleting">删除复盘</el-button>
            </template>
          </el-popconfirm>
        </div>
        <div class="footer-actions">
          <el-button @click="$emit('update:modelValue', false)">取消</el-button>
          <el-button type="primary" :loading="saving" @click="handleSave">保存复盘</el-button>
        </div>
      </div>
    </template>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import AssistantMarkdown from '@/components/AssistantMarkdown.vue'
import TradeKlineReplayChart from './TradeKlineReplayChart.vue'
import {
  tradeTrajectoryApi,
  type ReviewPresetsRes,
  type TradeReviewItem,
  type TradeTrajectoryItem,
} from '@/api/tradeTrajectory'
import type { ModelItem } from '@/api/modelManagement'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    trade: TradeTrajectoryItem | null
    presets: ReviewPresetsRes | null
    models?: ModelItem[]
    selectedModelId?: number | null
    defaultOpenKline?: boolean
  }>(),
  { models: () => [], selectedModelId: null, defaultOpenKline: true }
)

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'update:selectedModelId': [value: number | null]
  saved: [tradeId: string, review: TradeReviewItem]
  deleted: [tradeId: string]
}>()

const loadingDetail = ref(false)
const saving = ref(false)
const deleting = ref(false)
const generatingAi = ref(false)
const showKline = ref(true)
const noteMode = ref<'edit' | 'preview'>('edit')
const activeTrade = ref<TradeTrajectoryItem | null>(null)
const customPosTag = ref('')
const customNegTag = ref('')
const aiReviewMd = ref('')
const aiModelName = ref('')
const aiGeneratedAt = ref<string | null>(null)

const form = reactive({
  ratingValue: 0,
  emotion: '' as string,
  positiveTags: [] as string[],
  negativeTags: [] as string[],
  entryReason: '',
  contentMd: '',
  improvementAction: '',
})

const emotionOptions = computed(() => props.presets?.emotions || [])

const mergedPositiveTags = computed(() => {
  const base = [
    ...(props.presets?.positiveTags || []),
    ...(props.presets?.customPositiveTags || []),
    ...form.positiveTags,
  ]
  return Array.from(new Set(base))
})

const mergedNegativeTags = computed(() => {
  const base = [
    ...(props.presets?.negativeTags || []),
    ...(props.presets?.customNegativeTags || []),
    ...form.negativeTags,
  ]
  return Array.from(new Set(base))
})

function fillFormFromTrade(item: TradeTrajectoryItem | null) {
  const rev = item?.review
  form.ratingValue = rev?.rating ?? 0
  form.emotion = rev?.emotion || ''
  form.positiveTags = [...(rev?.positiveTags || [])]
  form.negativeTags = [...(rev?.negativeTags || [])]
  form.entryReason = rev?.entryReason || ''
  form.contentMd = rev?.contentMd || ''
  form.improvementAction = rev?.improvementAction || ''
  aiReviewMd.value = rev?.aiReviewMd || ''
  aiModelName.value = rev?.aiModelName || ''
  aiGeneratedAt.value = rev?.aiGeneratedAt || null
  noteMode.value = 'edit'
  customPosTag.value = ''
  customNegTag.value = ''
}

watch(
  () => [props.modelValue, props.trade?.id] as const,
  async ([visible, tradeId]) => {
    if (!visible || !tradeId) return
    showKline.value = props.defaultOpenKline
    activeTrade.value = props.trade
    fillFormFromTrade(props.trade)
    loadingDetail.value = true
    try {
      const detail = await tradeTrajectoryApi.getTradeDetail(tradeId)
      activeTrade.value = detail
      fillFormFromTrade(detail)
    } catch {
      // 保留列表传来的基础数据，避免阻塞用户复盘
    } finally {
      loadingDetail.value = false
    }
  },
  { immediate: true }
)

function toggleEmotion(val: string) {
  form.emotion = form.emotion === val ? '' : val
}

function toggleTag(kind: 'positive' | 'negative', tag: string) {
  const list = kind === 'positive' ? form.positiveTags : form.negativeTags
  const idx = list.indexOf(tag)
  if (idx >= 0) {
    list.splice(idx, 1)
  } else {
    if (list.length >= 12) {
      ElMessage.warning('每类标签最多选择 12 个')
      return
    }
    list.push(tag)
  }
}

function addCustomTag(kind: 'positive' | 'negative') {
  const inputRef = kind === 'positive' ? customPosTag : customNegTag
  const tag = inputRef.value.trim()
  if (!tag) return
  const list = kind === 'positive' ? form.positiveTags : form.negativeTags
  if (!list.includes(tag)) {
    if (list.length >= 12) {
      ElMessage.warning('每类标签最多选择 12 个')
      return
    }
    list.push(tag)
  }
  inputRef.value = ''
}

function applyTemplate() {
  const tpl = props.presets?.markdownTemplate || ''
  if (!tpl) return
  if (form.contentMd.trim()) {
    form.contentMd = `${form.contentMd.trim()}\n\n${tpl}`
  } else {
    form.contentMd = tpl
  }
  noteMode.value = 'edit'
}

async function handleGenerateAi() {
  if (!activeTrade.value) return
  generatingAi.value = true
  try {
    const res = await tradeTrajectoryApi.generateTradeAiReview(activeTrade.value.id, {
      llmModelId: props.selectedModelId ?? undefined,
      saveToReview: true,
    })
    aiReviewMd.value = res.aiReviewMd
    aiModelName.value = res.modelName
    aiGeneratedAt.value = res.generatedAt
    if (res.review) {
      activeTrade.value = {
        ...activeTrade.value,
        reviewed: true,
        review: res.review,
      }
      emit('saved', activeTrade.value.id, res.review)
    }
    ElMessage.success('AI 复盘诊断已生成并保存')
  } finally {
    generatingAi.value = false
  }
}

function formatModelLabel(m: ModelItem): string {
  const name = m.name || m.model_id
  return m.is_default ? `${name}（默认）` : name
}

function adoptAiReviewToNotes() {
  if (!aiReviewMd.value.trim()) return
  const block = `---\n**AI 复盘诊断摘要（${aiModelName.value || 'AI'}）**\n\n${aiReviewMd.value.trim()}`
  form.contentMd = form.contentMd.trim() ? `${form.contentMd.trim()}\n\n${block}` : block
  noteMode.value = 'edit'
  ElMessage.success('已追加到复盘笔记，点击「保存复盘」即可持久化')
}

async function handleSave() {
  if (!activeTrade.value) return
  const hasAnyContent =
    form.ratingValue > 0 ||
    !!form.emotion ||
    form.positiveTags.length > 0 ||
    form.negativeTags.length > 0 ||
    !!form.entryReason.trim() ||
    !!form.contentMd.trim() ||
    !!form.improvementAction.trim()

  if (!hasAnyContent) {
    ElMessage.warning('请至少填写评分、情绪、标签或复盘笔记中的一项')
    return
  }

  saving.value = true
  try {
    const saved = await tradeTrajectoryApi.upsertReview(activeTrade.value.id, {
      rating: form.ratingValue > 0 ? form.ratingValue : null,
      emotion: form.emotion || null,
      positiveTags: form.positiveTags,
      negativeTags: form.negativeTags,
      entryReason: form.entryReason.trim() || null,
      contentMd: form.contentMd.trim() || null,
      improvementAction: form.improvementAction.trim() || null,
    })
    ElMessage.success('复盘已保存')
    emit('saved', activeTrade.value.id, saved)
    emit('update:modelValue', false)
  } finally {
    saving.value = false
  }
}

async function handleDelete() {
  if (!activeTrade.value) return
  deleting.value = true
  try {
    await tradeTrajectoryApi.deleteReview(activeTrade.value.id)
    ElMessage.success('复盘记录已删除')
    emit('deleted', activeTrade.value.id)
    emit('update:modelValue', false)
  } finally {
    deleting.value = false
  }
}

function actionLabel(action: string): string {
  const map: Record<string, string> = {
    open_long: '开多',
    close_long: '平多',
    open_short: '开空',
    close_short: '平空',
    buy: '买入',
    sell: '卖出',
  }
  return map[action] || action
}

function actionBadgeClass(action: string): string {
  if (action === 'open_long' || action === 'buy' || action === 'close_short') return 'is-long'
  return 'is-short'
}

function pnlClass(pnlStr: string): string {
  const val = Number(pnlStr)
  if (!Number.isFinite(val) || val === 0) return 'is-flat'
  return val > 0 ? 'is-profit' : 'is-loss'
}

function formatNumber(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === '') return '-'
  const num = Number(val)
  if (!Number.isFinite(num)) return String(val)
  return num.toLocaleString('en-US', { maximumFractionDigits: 6 })
}

function formatSignedMoney(val: string): string {
  const num = Number(val)
  if (!Number.isFinite(num) || num === 0) return '0.00'
  const sign = num > 0 ? '+' : ''
  return `${sign}${num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    hour12: false,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

function formatCotStep(step: unknown): string {
  if (typeof step === 'string') return step
  if (step && typeof step === 'object') {
    const obj = step as Record<string, unknown>
    return String(obj.content || obj.thought || obj.summary || obj.title || JSON.stringify(obj))
  }
  return String(step)
}
</script>

<style scoped>
.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.trade-snapshot {
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 16px;
}

.snapshot-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.snapshot-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.snapshot-symbol {
  font-size: 16px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.action-badge {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}

.action-badge.is-long {
  color: var(--color-profit);
  background: var(--color-profit-bg);
  border: 1px solid var(--color-profit-border);
}

.action-badge.is-short {
  color: var(--color-loss);
  background: var(--color-loss-bg);
  border: 1px solid var(--color-loss-border);
}

.meta-chip {
  font-size: 11px;
  font-weight: 500;
  color: var(--color-text-secondary);
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-xs);
  padding: 2px 7px;
}

.meta-chip.is-agent {
  color: var(--color-primary);
  background: var(--color-info-bg);
  border-color: var(--color-info-border);
}

.snapshot-pnl {
  font-size: 18px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.snapshot-pnl.is-profit {
  color: var(--color-profit);
}

.snapshot-pnl.is-loss {
  color: var(--color-loss);
}

.snapshot-pnl.is-flat {
  color: var(--color-text-muted);
}

.snapshot-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  padding: 12px 0;
  border-top: 1px solid var(--color-border);
  border-bottom: 1px solid var(--color-border);
}

.metric-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.metric-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.metric-value {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.snapshot-meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--color-text-muted);
}

.kline-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kline-toggle-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  cursor: pointer;
}

.kline-toggle-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.kline-toggle-btn {
  font-size: 12px;
  color: var(--color-primary);
  font-weight: 600;
}

.ai-review-card {
  border: 1px solid var(--color-info-border);
  border-radius: var(--radius-lg);
  background: #F8FAFF;
  padding: 14px 16px;
}

.ai-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.ai-title-wrap,
.ai-head-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ai-badge {
  font-size: 12px;
  font-weight: 700;
  color: var(--color-primary-dark);
  background: #FFFFFF;
  border: 1px solid var(--color-info-border);
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.ai-meta {
  font-size: 11px;
  color: var(--color-text-muted);
}

.ai-card-body {
  margin-top: 12px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: #FFFFFF;
  border: 1px solid var(--color-border-light);
}

.ai-empty-hint {
  margin-top: 8px;
  font-size: 12px;
  color: var(--color-text-muted);
  line-height: 1.5;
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

.agent-context-box {
  background: #F8FAFF;
  border: 1px solid var(--color-info-border);
  border-radius: var(--radius-lg);
  padding: 14px 16px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.section-label {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-primary-dark);
}

.section-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.agent-reason,
.agent-thesis {
  font-size: 13px;
  line-height: 1.6;
  color: var(--color-text-secondary);
  margin-bottom: 6px;
}

.cot-block {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--color-info-border);
}

.cot-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  margin-bottom: 4px;
}

.cot-list {
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.rating-row {
  display: flex;
  align-items: center;
}

.emotion-pills,
.tag-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.pill-btn,
.tag-pill {
  cursor: pointer;
  border-radius: var(--radius-full);
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 500;
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  color: var(--color-text-secondary);
  transition: all var(--transition-fast);
}

.pill-btn:hover,
.tag-pill:hover {
  border-color: var(--color-border-strong);
  color: var(--color-text-primary);
}

.pill-btn.is-positive.is-selected,
.tag-pill.is-positive.is-selected {
  color: var(--color-profit);
  background: var(--color-profit-bg);
  border-color: var(--color-profit);
  font-weight: 600;
}

.pill-btn.is-negative.is-selected,
.tag-pill.is-negative.is-selected {
  color: var(--color-loss);
  background: var(--color-loss-bg);
  border-color: var(--color-loss);
  font-weight: 600;
}

.custom-tag-input {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 240px;
}

.md-label-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.md-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.md-preview-box {
  width: 100%;
  min-height: 168px;
  padding: 14px 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
}

.md-empty {
  color: var(--color-text-muted);
  font-size: 13px;
}

.drawer-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.footer-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
</style>
