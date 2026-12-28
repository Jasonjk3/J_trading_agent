<template>
  <el-form
    ref="formRef"
    :model="form"
    :rules="rules"
    label-position="top"
    class="ni-form"
    @submit.prevent
  >
    <section class="form-section">
      <div class="section-head">
        <h3>基础信息</h3>
        <p>为采集任务命名，便于在消息面分析与交易策略中快速识别。</p>
      </div>
      <div class="form-grid">
        <el-form-item label="任务名称" prop="name" class="col-span-2">
          <el-input v-model="form.name" placeholder="例如：加密数字货币宏观与监管动态" maxlength="80" show-word-limit />
        </el-form-item>
        <el-form-item label="备注" prop="remark" class="col-span-2">
          <el-input
            v-model="form.remark"
            type="textarea"
            :rows="2"
            placeholder="补充该 Agent 的关注重点或用途（可选）"
            maxlength="500"
            show-word-limit
          />
        </el-form-item>
      </div>
    </section>

    <section class="form-section">
      <div class="section-head">
        <h3>采集范围</h3>
        <p>选择关注的金融板块，可叠加自定义关键词与标的代码进一步聚焦检索。</p>
      </div>
      <div class="form-grid">
        <el-form-item label="金融方向" prop="sectors" class="col-span-2">
          <div class="sector-chip-group">
            <button
              v-for="opt in FINANCIAL_SECTOR_OPTIONS"
              :key="opt.value"
              type="button"
              class="sector-chip"
              :class="{ active: form.sectors.includes(opt.value) }"
              @click="toggleSector(opt.value)"
            >
              <span>{{ opt.label }}</span>
            </button>
          </div>
        </el-form-item>
        <el-form-item label="自定义关键词" prop="customKeywords">
          <el-input v-model="form.customKeywords" placeholder="空格或逗号分隔，如：降息 ETF 监管" clearable />
        </el-form-item>
        <el-form-item label="相关标的代码" prop="symbolCodes">
          <el-input v-model="form.symbolCodes" placeholder="如 BTC、ETH、600000（可选）" clearable />
        </el-form-item>
      </div>
    </section>

    <section class="form-section">
      <div class="section-head">
        <h3>采集引擎与调度</h3>
        <p>默认启用免 Key 多源实时 API 抓取（含华尔街见闻日历/ForexFactory/Odaily/PANews/Cointelegraph/Google News），告别旧闻与幻觉。</p>
      </div>
      <div class="form-grid">
        <el-form-item label="采集模式" prop="collectionMode" class="col-span-2">
          <div class="mode-option-list">
            <button
              v-for="opt in COLLECTION_MODE_OPTIONS"
              :key="opt.value"
              type="button"
              class="mode-option-card"
              :class="{ active: form.collectionMode === opt.value }"
              @click="onCollectionModeChange(opt.value)"
            >
              <div class="mode-option-title">
                <span>{{ opt.label }}</span>
                <span class="mode-badge">{{ opt.badge }}</span>
              </div>
              <p class="mode-option-desc">{{ opt.desc }}</p>
            </button>
          </div>
        </el-form-item>

        <el-form-item
          v-if="form.collectionMode !== 'api_only'"
          :label="form.collectionMode === 'api_hybrid' ? '研判大模型（用于情绪/星级/中文提炼，无需联网权限）' : 'LLM 模型（需开启联网搜索）'"
          prop="llmModelId"
          class="col-span-2"
        >
          <el-select
            v-model="form.llmModelId"
            :placeholder="form.collectionMode === 'api_hybrid' ? '请选择用于情绪与交易影响提炼的模型（任意模型均可）' : '请选择模型（推荐选择已开启「联网搜索」工具的模型）'"
            filterable
            clearable
            style="width: 100%"
            :loading="loadingModels"
          >
            <template v-if="sortedModels.length === 0 && !loadingModels" #empty>
              <span style="padding: 8px 12px; color: var(--el-text-color-secondary)">
                暂无可用模型，请先在「模型管理」中配置
              </span>
            </template>
            <el-option
              v-for="model in sortedModels"
              :key="model.id"
              :label="`${model.name} (${model.provider})`"
              :value="model.id"
            >
              <div class="model-option-row">
                <span>{{ model.name }} <span class="model-provider-sub">({{ model.provider }})</span></span>
                <span
                  v-if="modelHasTool(model, 'web_search')"
                  class="model-search-badge is-supported"
                >
                  联网搜索
                </span>
                <span v-else class="model-search-badge is-unsupported">普通模型</span>
              </div>
            </el-option>
          </el-select>
          <p v-if="form.collectionMode === 'api_hybrid'" class="form-hint is-ok">
            真实新闻与宏观日历已由免 Key 多源 API 抓取，任意大模型（如 DeepSeek / Qwen / GPT）均可做一次低成本批量情绪与交易影响提炼；留空则自动降级为 0 Token 规则打标。
          </p>
          <p v-else-if="selectedModel && !modelHasTool(selectedModel, 'web_search')" class="form-hint is-warn">
            当前所选模型尚未开启「联网搜索」工具，建议改用上方的「免 Key 多源实时 API」模式。
            <router-link to="/model-management" class="hint-link">前往模型管理</router-link>
          </p>
          <p v-else-if="selectedModel" class="form-hint is-ok">
            该模型已开启「联网搜索」工具，采集时将通过对话内嵌联网检索最新资讯。
          </p>
        </el-form-item>

        <el-form-item label="采集频率" prop="intervalMinutes" class="col-span-2">
          <div class="freq-box">
            <div class="freq-input-row">
              <span class="freq-prefix">每隔</span>
              <el-input-number
                v-model="intervalValue"
                :min="1"
                :max="maxUnitValue"
                :step="1"
                :precision="0"
                controls-position="right"
                class="freq-number"
                @change="onIntervalInputChange"
              />
              <el-select
                v-model="intervalUnit"
                class="freq-unit-select"
                @change="onIntervalUnitChange"
              >
                <el-option label="分钟" value="minute" />
                <el-option label="小时" value="hour" />
                <el-option label="天" value="day" />
              </el-select>
              <span class="freq-summary">
                当前：<strong>每 {{ formatIntervalMinutes(form.intervalMinutes) }}</strong>
                <span class="freq-minutes-raw">（{{ form.intervalMinutes }} 分钟）</span>
              </span>
            </div>

            <div class="freq-presets">
              <span class="preset-label">快捷周期：</span>
              <button
                v-for="preset in NEWS_INTERVAL_PRESETS"
                :key="preset.minutes"
                type="button"
                class="preset-chip"
                :class="{ active: form.intervalMinutes === preset.minutes }"
                @click="applyPreset(preset.minutes)"
              >
                {{ preset.label }}
              </button>
            </div>

            <p class="form-hint" :class="{ 'is-warn': form.intervalMinutes < 15 }">
              <template v-if="form.intervalMinutes < 15">
                提示：当前间隔低于 15 分钟，高频调用联网搜索模型可能产生较高费用。
              </template>
              <template v-else>
                支持 1 分钟 ～ 1 周（{{ MAX_NEWS_INTERVAL_MINUTES }} 分钟），建议日常场景设为 1 小时 ～ 1 天。
              </template>
            </p>
          </div>
        </el-form-item>

        <el-form-item label="单次条数上限" prop="maxItemsPerBatch">
          <el-input-number
            v-model="form.maxItemsPerBatch"
            :min="1"
            :max="50"
            :step="1"
            controls-position="right"
            style="width: 100%"
          />
        </el-form-item>

        <el-form-item label="采样温度" prop="temperature">
          <div class="temp-row">
            <el-slider v-model="form.temperature" :min="0" :max="1" :step="0.1" class="temp-slider" />
            <span class="temp-val">{{ (form.temperature ?? 0.3).toFixed(1) }}</span>
          </div>
        </el-form-item>

        <el-form-item v-if="!isEdit" class="col-span-2 start-switch-item">
          <div class="start-switch-row">
            <div>
              <div class="start-switch-title">创建后立即启动采集</div>
              <div class="start-switch-desc">开启后系统将立即纳入后台轮询并按设定周期自动采集资讯。</div>
            </div>
            <el-switch v-model="form.runOnCreate" />
          </div>
        </el-form-item>
      </div>
    </section>
  </el-form>
</template>

<script setup lang="ts">
import { ref, reactive, watch, onMounted, computed } from 'vue'
import type { FormInstance, FormRules } from 'element-plus'
import { modelManagementApi, modelHasTool, type ModelItem } from '@/api/modelManagement'
import {
  COLLECTION_MODE_OPTIONS,
  FINANCIAL_SECTOR_OPTIONS,
  MAX_NEWS_INTERVAL_MINUTES,
  NEWS_INTERVAL_PRESETS,
  formatIntervalMinutes,
  type NewsCollectionMode,
  type NewsIntelligenceAgentListItem,
  type CreateNewsIntelligenceAgentDto,
} from '@/api/newsIntelligence'

type IntervalUnit = 'minute' | 'hour' | 'day'

const UNIT_FACTORS: Record<IntervalUnit, number> = {
  minute: 1,
  hour: 60,
  day: 1440,
}

const props = defineProps<{
  editRecord?: NewsIntelligenceAgentListItem | null
}>()

const isEdit = computed(() => !!props.editRecord)

const formRef = ref<FormInstance>()
const loadingModels = ref(false)
const llmModels = ref<ModelItem[]>([])

const sortedModels = computed(() => {
  return [...llmModels.value].sort((a, b) => {
    const aHas = modelHasTool(a, 'web_search') ? 1 : 0
    const bHas = modelHasTool(b, 'web_search') ? 1 : 0
    return bHas - aHas
  })
})

const selectedModel = computed(() =>
  llmModels.value.find((m) => m.id === form.llmModelId) ?? null
)

const intervalUnit = ref<IntervalUnit>('hour')
const intervalValue = ref<number>(1)

const maxUnitValue = computed(() => Math.floor(MAX_NEWS_INTERVAL_MINUTES / UNIT_FACTORS[intervalUnit.value]))

const form = reactive<
  Omit<CreateNewsIntelligenceAgentDto, 'llmModelId'> & {
    collectionMode: NewsCollectionMode
    llmModelId?: number | null
    runOnCreate?: boolean
  }
>({
  name: '',
  remark: '',
  sectors: ['crypto', 'macro_calendar', 'macro'],
  customKeywords: '',
  symbolCodes: 'BTC,ETH',
  collectionMode: 'api_hybrid',
  llmModelId: undefined,
  intervalMinutes: 60,
  maxItemsPerBatch: 15,
  temperature: 0.3,
  runOnCreate: false,
})

const rules: FormRules = {
  name: [{ required: true, message: '请输入任务名称', trigger: 'blur' }],
  sectors: [
    {
      type: 'array',
      required: true,
      message: '请选择至少一个金融方向',
      trigger: 'change',
    },
  ],
  llmModelId: [
    {
      validator: (_rule, value, callback) => {
        if (form.collectionMode === 'llm_search' && !value) {
          callback(new Error('旧版 LLM 搜索模式必须选择模型'))
          return
        }
        callback()
      },
      trigger: 'change',
    },
  ],
  intervalMinutes: [
    { required: true, message: '请设置采集频率', trigger: 'change' },
    {
      validator: (_rule, value, callback) => {
        const n = Number(value)
        if (!Number.isFinite(n) || n < 1 || n > MAX_NEWS_INTERVAL_MINUTES) {
          callback(new Error(`采集间隔须在 1 分钟至 1 周（${MAX_NEWS_INTERVAL_MINUTES} 分钟）之间`))
          return
        }
        callback()
      },
      trigger: 'change',
    },
  ],
}

function syncUnitControlsFromMinutes(minutes: number) {
  const clamped = Math.min(MAX_NEWS_INTERVAL_MINUTES, Math.max(1, Math.round(minutes || 60)))
  if (clamped % 1440 === 0) {
    intervalUnit.value = 'day'
    intervalValue.value = clamped / 1440
  } else if (clamped % 60 === 0) {
    intervalUnit.value = 'hour'
    intervalValue.value = clamped / 60
  } else {
    intervalUnit.value = 'minute'
    intervalValue.value = clamped
  }
}

function onIntervalInputChange(val: number | undefined) {
  const safeVal = Math.max(1, Math.min(maxUnitValue.value, Math.round(val || 1)))
  intervalValue.value = safeVal
  form.intervalMinutes = Math.min(MAX_NEWS_INTERVAL_MINUTES, Math.max(1, safeVal * UNIT_FACTORS[intervalUnit.value]))
  formRef.value?.validateField('intervalMinutes').catch(() => {})
}

function onIntervalUnitChange(unit: IntervalUnit) {
  const factor = UNIT_FACTORS[unit]
  const converted = Math.max(1, Math.round(form.intervalMinutes / factor))
  const capped = Math.min(Math.floor(MAX_NEWS_INTERVAL_MINUTES / factor), converted)
  intervalValue.value = capped
  form.intervalMinutes = Math.min(MAX_NEWS_INTERVAL_MINUTES, Math.max(1, capped * factor))
  formRef.value?.validateField('intervalMinutes').catch(() => {})
}

function applyPreset(minutes: number) {
  form.intervalMinutes = minutes
  syncUnitControlsFromMinutes(minutes)
  formRef.value?.validateField('intervalMinutes').catch(() => {})
}

function toggleSector(code: string) {
  const idx = form.sectors.indexOf(code)
  if (idx >= 0) form.sectors.splice(idx, 1)
  else form.sectors.push(code)
  formRef.value?.validateField('sectors').catch(() => {})
}

function onCollectionModeChange(mode: NewsCollectionMode) {
  form.collectionMode = mode
  if (mode === 'api_only') {
    form.llmModelId = undefined
  }
  formRef.value?.validateField('llmModelId').catch(() => {})
}

function syncFromRecord() {
  const r = props.editRecord
  if (!r) {
    form.name = ''
    form.remark = ''
    form.sectors = ['crypto', 'macro_calendar', 'macro']
    form.customKeywords = ''
    form.symbolCodes = 'BTC,ETH'
    form.collectionMode = 'api_hybrid'
    form.llmModelId = undefined
    form.intervalMinutes = 60
    form.maxItemsPerBatch = 15
    form.temperature = 0.3
    form.runOnCreate = false
    syncUnitControlsFromMinutes(form.intervalMinutes)
    return
  }
  form.name = r.name
  form.remark = r.remark || ''
  form.sectors = [...(r.sectors || [])]
  form.customKeywords = r.customKeywords || ''
  form.symbolCodes = r.symbolCodes || ''
  form.collectionMode = (r.collectionMode as NewsCollectionMode) || 'api_hybrid'
  form.llmModelId = r.llmModelId ?? undefined
  form.intervalMinutes = Math.min(MAX_NEWS_INTERVAL_MINUTES, Math.max(1, r.intervalMinutes || 60))
  form.maxItemsPerBatch = r.maxItemsPerBatch ?? 15
  form.temperature = r.temperature ?? 0.3
  syncUnitControlsFromMinutes(form.intervalMinutes)
}

watch(
  () => props.editRecord,
  () => syncFromRecord(),
  { immediate: true }
)

async function loadModels() {
  loadingModels.value = true
  try {
    const res = await modelManagementApi.getModels({ is_active: true })
    llmModels.value = res.items || []
  } catch {
    llmModels.value = []
  } finally {
    loadingModels.value = false
  }
}

onMounted(() => {
  loadModels()
})

async function validateAndEmit(): Promise<boolean> {
  const ok = await formRef.value?.validate().catch(() => false)
  if (!ok) return false
  const payload: CreateNewsIntelligenceAgentDto = {
    name: form.name.trim(),
    remark: form.remark?.trim() || undefined,
    sectors: [...form.sectors],
    customKeywords: form.customKeywords?.trim() || undefined,
    symbolCodes: form.symbolCodes?.trim() || undefined,
    collectionMode: form.collectionMode,
    llmModelId: form.collectionMode === 'api_only' ? null : (form.llmModelId ?? null),
    intervalMinutes: form.intervalMinutes,
    maxItemsPerBatch: form.maxItemsPerBatch,
    temperature: form.temperature,
    runOnCreate: form.runOnCreate,
  }
  emit('submit', payload)
  return true
}

const emit = defineEmits<{
  submit: [payload: CreateNewsIntelligenceAgentDto]
}>()

defineExpose({ validateAndEmit })
</script>

<style scoped>
.ni-form {
  width: 100%;
  padding-bottom: 12px;
}

.mode-option-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
  width: 100%;
}

.mode-option-card {
  text-align: left;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--color-border);
  background: var(--color-bg-card);
  cursor: pointer;
  transition: all 0.16s ease;
}

.mode-option-card:hover {
  border-color: var(--color-primary);
}

.mode-option-card.active {
  border-color: var(--color-primary);
  background: rgba(64, 158, 255, 0.08);
  box-shadow: 0 0 0 1px rgba(64, 158, 255, 0.2);
}

.mode-option-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
  margin-bottom: 4px;
}

.mode-badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(64, 158, 255, 0.14);
  color: var(--color-primary);
  white-space: nowrap;
}

.mode-option-desc {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.45;
  color: var(--color-text-muted);
}

.form-section {
  padding-bottom: 24px;
  margin-bottom: 24px;
  border-bottom: 1px solid var(--color-border-light);
}

.form-section:last-child {
  border-bottom: none;
  margin-bottom: 4px;
}

.section-head {
  margin-bottom: 16px;
}

.section-head h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.section-head p {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--color-text-muted);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 20px;
}

.col-span-2 {
  grid-column: span 2;
}

.sector-chip-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.sector-chip {
  display: inline-flex;
  align-items: center;
  height: 34px;
  padding: 0 14px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  background: var(--color-bg-card);
  color: var(--color-text-secondary);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.sector-chip:hover {
  border-color: var(--color-border-active);
  color: var(--color-primary);
  background: var(--color-primary-ghost);
}

.sector-chip.active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
  color: var(--color-primary);
  font-weight: 600;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.14);
}

.freq-box {
  width: 100%;
  padding: 14px 16px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
}

.freq-input-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.freq-prefix {
  font-size: 13px;
  font-weight: 500;
  color: var(--color-text-secondary);
}

.freq-number {
  width: 130px;
}

.freq-unit-select {
  width: 96px;
}

.freq-summary {
  margin-left: 6px;
  font-size: 13px;
  color: var(--color-text-secondary);
}

.freq-summary strong {
  color: var(--color-primary);
  font-weight: 600;
}

.freq-minutes-raw {
  font-size: 12px;
  color: var(--color-text-muted);
}

.freq-presets {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 12px;
}

.preset-label {
  font-size: 12px;
  color: var(--color-text-muted);
  margin-right: 2px;
}

.preset-chip {
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-bg-card);
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.preset-chip:hover {
  border-color: var(--color-border-active);
  color: var(--color-primary);
}

.preset-chip.active {
  border-color: var(--color-primary);
  background: var(--color-primary);
  color: #ffffff;
}

.form-hint {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--color-text-muted);
  line-height: 1.45;
}

.form-hint.is-warn {
  color: var(--color-warning);
}

.form-hint.is-ok {
  color: var(--color-profit);
}

.hint-link {
  color: var(--color-primary);
  text-decoration: none;
  font-weight: 600;
  margin-left: 4px;
}

.hint-link:hover {
  text-decoration: underline;
}

.model-option-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
}

.model-provider-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.model-search-badge {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  flex-shrink: 0;
}

.model-search-badge.is-supported {
  background: var(--color-primary-ghost);
  color: var(--color-primary);
  border: 1px solid #dbeafe;
}

.model-search-badge.is-unsupported {
  background: #f1f5f9;
  color: var(--color-text-muted);
}

.temp-row {
  display: flex;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding-left: 4px;
}

.temp-slider {
  flex: 1;
}

.temp-val {
  min-width: 34px;
  text-align: right;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.start-switch-item {
  margin-bottom: 0;
}

.start-switch-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 16px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
}

.start-switch-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-text-primary);
  line-height: 1.4;
}

.start-switch-desc {
  margin-top: 2px;
  font-size: 12px;
  color: var(--color-text-muted);
  line-height: 1.45;
}

@media (max-width: 720px) {
  .form-grid {
    grid-template-columns: 1fr;
  }

  .col-span-2 {
    grid-column: span 1;
  }
}
</style>
