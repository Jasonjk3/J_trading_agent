<template>
  <el-drawer
    :model-value="modelValue"
    title="4H+ 主作战计划工作台（手工编排 / 外部顶级模型导入）"
    size="800px"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="mp-drawer">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="mp-banner"
        title="主脑核心使命：只捕捉 4H/1D 级别以上的高价值大波段（建议 TP2 ≥ 2.5R）。发布并锁定后，将由 DeepSeek 辅助执行层 + 1 分钟零 Token 哨兵 + OKX 原生 OCO 7×24h 严格代打。"
      />

      <el-tabs v-model="activeTab" class="mp-tabs">
        <!-- Tab 1: 可视化 4H+ 波段编排 -->
        <el-tab-pane label="可视化编排 & 实时预演" name="form">
          <el-form label-position="top" size="small" class="mp-form">
            <div class="mp-section">
              <div class="mp-section-head">
                <span class="mp-section-title">1. 大周期战略锚（4H / 1D 方向与证伪熔断线）</span>
              </div>
              <el-row :gutter="12">
                <el-col :span="8">
                  <el-form-item label="战略方向">
                    <el-select v-model="draft.strategic_view.bias" style="width: 100%">
                      <el-option label="看空主跌浪 (Bearish)" value="bearish" />
                      <el-option label="看多主升浪 (Bullish)" value="bullish" />
                      <el-option label="大区间震荡 (Neutral)" value="neutral" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :span="8">
                  <el-form-item label="核心证伪熔断价（击穿自动撤单）">
                    <el-input-number
                      v-model="draft.strategic_view.falsification_price"
                      :min="0"
                      :controls="false"
                      placeholder="如 1665"
                      style="width: 100%"
                    />
                  </el-form-item>
                </el-col>
                <el-col :span="8">
                  <el-form-item label="计划来源标注">
                    <el-input
                      v-model="draft.planner_model_name"
                      placeholder="如 Claude Opus / 人工主计划"
                    />
                  </el-form-item>
                </el-col>
              </el-row>
              <el-row :gutter="12">
                <el-col :span="12">
                  <el-form-item label="本版作战摘要">
                    <el-input
                      v-model="draft.revision_summary"
                      placeholder="如：4H阻力带1520-1545反抽做空，止损1588，TP2看1360"
                    />
                  </el-form-item>
                </el-col>
                <el-col :span="12">
                  <el-form-item label="证伪条件说明">
                    <el-input
                      v-model="draft.strategic_view.falsification_condition"
                      placeholder="如：4H实体站上1665则空头趋势证伪"
                    />
                  </el-form-item>
                </el-col>
              </el-row>
            </div>

            <div class="mp-section">
              <div class="mp-section-head">
                <span class="mp-section-title">2. 4H+ 行动计划卡片（{{ draft.action_plans.length }} 条）</span>
                <el-button size="small" type="primary" plain @click="addEmptyPlan">+ 新增 4H+ 计划</el-button>
              </div>

              <div v-if="!draft.action_plans.length" class="mp-empty-plan">
                当前未设置待触发开仓计划（发布后将保持空仓守望，仅监控战略证伪线与持仓保护）。
              </div>

              <div
                v-for="(p, idx) in draft.action_plans"
                :key="idx"
                class="mp-plan-card"
              >
                <div class="mp-plan-head">
                  <span class="mp-plan-idx">计划 #{{ idx + 1 }}</span>
                  <el-button size="small" text type="danger" @click="removePlan(idx)">移除</el-button>
                </div>

                <el-row :gutter="10">
                  <el-col :span="6">
                    <el-form-item label="交易对">
                      <el-select v-model="p.symbol" filterable allow-create style="width: 100%">
                        <el-option v-for="sym in symbolChoices" :key="sym" :label="sym" :value="sym" />
                      </el-select>
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="方向">
                      <el-radio-group v-model="p.direction" size="small">
                        <el-radio-button value="long">做多</el-radio-button>
                        <el-radio-button value="short">做空</el-radio-button>
                      </el-radio-group>
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="触发方式">
                      <el-select v-model="p.trigger_type" style="width: 100%">
                        <el-option label="结构带右侧确认" value="zone_rejection" />
                        <el-option label="回踩/反抽区间挂单" value="pullback_zone" />
                        <el-option label="实体上破确认" value="breakout_above" />
                        <el-option label="实体下破确认" value="breakdown_below" />
                      </el-select>
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="情景名称">
                      <el-input v-model="p.scenario_name" placeholder="4H主波段狙击" />
                    </el-form-item>
                  </el-col>
                </el-row>

                <el-row :gutter="10">
                  <el-col :span="6">
                    <el-form-item label="入场下沿">
                      <el-input-number v-model="p.entry_zone_low" :min="0" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="入场上沿">
                      <el-input-number v-model="p.entry_zone_high" :min="0" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="硬止损 SL（防扫损外侧）">
                      <el-input-number v-model="p.stop_loss_price" :min="0" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="单笔风险% / 杠杆">
                      <div class="mp-inline-pair">
                        <el-input-number v-model="p.risk_pct_equity" :min="0.2" :max="20" :step="0.5" :controls="false" />
                        <span>%</span>
                        <el-input-number v-model="p.requested_leverage" :min="1" :max="50" :step="1" :controls="false" />
                        <span>x</span>
                      </div>
                    </el-form-item>
                  </el-col>
                </el-row>

                <el-row :gutter="10">
                  <el-col :span="6">
                    <el-form-item label="TP1（减仓移保本）">
                      <el-input-number v-model="p.tp1_price" :min="0" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="TP2（4H+ 主波段目标）">
                      <el-input-number v-model="p.tp2_price" :min="0" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="TP3（可选终极目标）">
                      <el-input-number v-model="p.tp3_price" :min="0" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="TP1 减仓比例">
                      <el-input-number v-model="p.tp1_close_ratio" :min="0.1" :max="0.9" :step="0.1" :controls="false" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                </el-row>

                <el-row :gutter="10">
                  <el-col :span="12">
                    <el-form-item label="大小周期顺逆共振（自动缩放仓位/杠杆/TP1）">
                      <el-select v-model="p.trend_alignment" style="width: 100%">
                        <el-option label="A级 · 顺大势主浪（1.0× 满上限杠杆 · TP1≥35%）" value="with_macro" />
                        <el-option label="B级 · 大区间边界（0.75× 封顶4x · TP1≥50%）" value="range_boundary" />
                        <el-option label="C级 · 逆大势半仓修复（0.5× 封顶3x · TP1≥60%）" value="counter_macro" />
                      </el-select>
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="未成交作废价（踏空自动撤单）">
                      <el-input-number v-model="p.cancel_if_price" :min="0" :controls="false" placeholder="选填，如 1450" style="width: 100%" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="6">
                    <el-form-item label="1D 大周期气候">
                      <el-select v-model="p.macro_1d_trend" style="width: 100%">
                        <el-option label="1D 看空 (Bearish)" value="bearish" />
                        <el-option label="1D 看多 (Bullish)" value="bullish" />
                        <el-option label="1D 震荡 (Range)" value="range" />
                      </el-select>
                    </el-form-item>
                  </el-col>
                </el-row>

                <el-form-item label="4H+ 结构逻辑说明">
                  <el-input v-model="p.thesis" placeholder="写明 4H/1D 结构位、止损依据与预期波段目标" />
                </el-form-item>
              </div>
            </div>

            <!-- 实时 0-Token 预演结果 -->
            <div v-if="dryRunResult" class="mp-preview-box">
              <div class="mp-preview-head">
                <span>以损定仓 & 4H+ 赔率预演（当前账户权益 {{ dryRunResult.accountEquityUsdt }} USDT）</span>
                <el-tag :type="dryRunResult.valid ? 'success' : 'danger'" size="small">
                  {{ dryRunResult.valid ? '校验通过' : '存在错误' }}
                </el-tag>
              </div>
              <div v-for="(err, i) in dryRunResult.errors" :key="'e' + i" class="mp-msg mp-msg--err">
                ✕ {{ err }}
              </div>
              <div v-for="(warn, i) in dryRunResult.warnings" :key="'w' + i" class="mp-msg mp-msg--warn">
                ⚠ {{ warn }}
              </div>
              <div v-for="pp in dryRunResult.plans" :key="pp.index" class="mp-plan-preview-row">
                <div class="mp-plan-preview-top">
                  <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
                    <b>#{{ pp.index }} {{ pp.symbol }} {{ pp.direction === 'long' ? '做多' : '做空' }}</b>
                    <el-tag
                      v-if="pp.sniper_directive"
                      size="small"
                      :type="pp.sniper_directive.grade_code === 'A' ? 'success' : (pp.sniper_directive.grade_code === 'B' ? 'warning' : 'danger')"
                      effect="plain"
                    >
                      {{ pp.sniper_directive.grade_label }}
                    </el-tag>
                  </div>
                  <el-tag
                    size="small"
                    :type="pp.swing_grade === 'high_value_4h' ? 'success' : (pp.swing_grade === 'moderate' ? 'warning' : 'danger')"
                  >
                    {{ pp.swing_grade_label }}
                  </el-tag>
                </div>
                <div v-if="pp.sniper_directive" class="mp-sniper-formula">
                  三维公式：基准 {{ pp.sniper_directive.base_risk_pct }}% × 共振 {{ pp.sniper_directive.trend_multiplier }}× × 阶段 {{ pp.sniper_directive.capital_multiplier }}×
                  = <b>实际风险 {{ pp.sniper_directive.effective_risk_pct }}%</b>（杠杆封顶 {{ pp.sniper_directive.effective_leverage_cap }}x，TP1 减仓 ≥{{ Math.round(pp.sniper_directive.min_tp1_close_ratio * 100) }}%）
                </div>
                <div class="mp-plan-preview-metrics">
                  <span>预计保证金 <b>{{ pp.estimated_margin_usdt }} U</b> ({{ pp.effective_leverage }}x)</span>
                  <span>止损最大亏 <b class="txt-danger">-{{ pp.max_loss_usdt }} U</b></span>
                  <span>TP1/TP2 预计赚 <b class="txt-success">+{{ pp.total_target_profit_usdt }} U</b></span>
                  <span>自然赔率 <b>{{ pp.rr_tp2 ?? '-' }}R</b>（空间 {{ pp.tp2_move_pct }}%）</span>
                </div>
                <div v-for="(pw, wi) in pp.warnings" :key="wi" class="mp-msg mp-msg--warn">
                  ⚠ {{ pw }}
                </div>
              </div>
            </div>
          </el-form>
        </el-tab-pane>

        <!-- Tab 2: 外部顶级模型协同（一键导出盘面 Prompt & JSON 导入） -->
        <el-tab-pane label="外部顶级模型协同（Prompt 导出 & JSON 导入）" name="json">
          <div class="mp-section">
            <div class="mp-section-head">
              <span class="mp-section-title">Step 1：导出 OKX 实时多周期盘面 + 4H+ 波段规划 Prompt</span>
              <div class="mp-btn-group">
                <el-button size="small" type="primary" :loading="exportingPrompt" @click="handleExportPrompt">
                  拉取最新盘面并生成 Prompt
                </el-button>
                <el-button size="small" plain :disabled="!exportedPrompt" @click="copyExportedPrompt">
                  一键复制 Prompt
                </el-button>
              </div>
            </div>
            <p class="mp-hint">
              点击上方按钮后，系统会实时抓取 OKX 1W/1D/4H/1H/15m 盘面指标、衍生品资金费率/OI 与账户防火墙数据，拼成标准 Prompt；直接发给网页版 Claude Opus / Gemini Pro / ChatGPT Pro，把返回的 JSON 粘贴到下方即可。
            </p>
            <el-input
              v-if="exportedPrompt"
              v-model="exportedPrompt"
              type="textarea"
              :rows="7"
              readonly
              class="mp-code-area"
            />
          </div>

          <div class="mp-section">
            <div class="mp-section-head">
              <span class="mp-section-title">Step 2：粘贴外部顶级模型生成的 JSON 作战计划</span>
              <el-button size="small" type="success" plain :loading="dryRunning" @click="handleParseAndPreviewJson">
                解析并回填至可视化编辑器预演
              </el-button>
            </div>
            <el-input
              v-model="rawJsonInput"
              type="textarea"
              :rows="12"
              placeholder='粘贴外部大模型输出的 JSON（支持自带 ```json 代码块）...'
              class="mp-code-area"
            />
          </div>
        </el-tab-pane>
      </el-tabs>

      <!-- 底部锁定控制与提交栏 -->
      <div class="mp-footer">
        <div class="mp-lock-controls">
          <el-switch
            v-model="draft.manual_lock"
            active-text="发布后立即锁定主计划（屏蔽 AI 自动覆盖）"
            inactive-text="发布后不锁定"
          />
          <el-select
            v-if="draft.manual_lock"
            v-model="draft.manual_lock_breach_policy"
            size="small"
            style="width: 220px"
          >
            <el-option label="证伪后撤单暂停并告警（推荐）" value="alert_and_pause" />
            <el-option label="证伪后自动移交主脑重规划" value="auto_handover_planner" />
          </el-select>
        </div>

        <div class="mp-footer-actions">
          <el-button @click="emit('update:modelValue', false)">取消</el-button>
          <el-button plain :loading="dryRunning" @click="handleDryRun">0-Token 盈亏与风控预演</el-button>
          <el-button type="primary" :loading="saving" @click="handlePublish">
            确认发布主计划
          </el-button>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  agentsApi,
  type ManualPlaybookDryRunResult,
  type TradingPlaybook,
} from '@/api/agents'

const props = defineProps<{
  modelValue: boolean
  agentId: string
  symbols: string[]
  currentPlaybook?: TradingPlaybook | null
  livePrices?: Record<string, number>
}>()

const emit = defineEmits<{
  'update:modelValue': [visible: boolean]
  published: [playbook: TradingPlaybook]
}>()

const activeTab = ref<'form' | 'json'>('form')
const exportingPrompt = ref(false)
const dryRunning = ref(false)
const saving = ref(false)
const exportedPrompt = ref('')
const rawJsonInput = ref('')
const dryRunResult = ref<ManualPlaybookDryRunResult | null>(null)

interface EditablePlan {
  plan_id?: string
  symbol: string
  scenario_name: string
  direction: 'long' | 'short'
  trigger_type: 'pullback_zone' | 'zone_rejection' | 'breakout_above' | 'breakdown_below'
  entry_zone_low: number | undefined
  entry_zone_high: number | undefined
  stop_loss_price: number | undefined
  tp1_price: number | undefined
  tp2_price: number | undefined
  tp3_price: number | undefined
  tp1_close_ratio: number
  risk_pct_equity: number
  requested_leverage: number
  trend_alignment: 'with_macro' | 'range_boundary' | 'counter_macro'
  macro_1d_trend: 'bullish' | 'bearish' | 'range'
  cancel_if_price: number | undefined
  thesis: string
}

const draft = reactive({
  author_source: 'manual_form' as 'manual_form' | 'manual_json' | 'manual_edited',
  planner_model_name: 'Manual / External Top Model',
  revision_summary: '',
  manual_lock: true,
  manual_lock_breach_policy: 'alert_and_pause' as 'alert_and_pause' | 'auto_handover_planner',
  strategic_view: {
    bias: 'neutral' as 'bullish' | 'bearish' | 'neutral',
    falsification_price: undefined as number | undefined,
    falsification_condition: '',
    report_md: '',
    key_supports: [] as number[],
    key_resistances: [] as number[],
  },
  tactical_view: {
    regime: 'trend' as 'trend' | 'range' | 'transition',
    summary: '',
    report_md: '',
  },
  action_plans: [] as EditablePlan[],
  wakeup_triggers: [] as Record<string, any>[],
})

const symbolChoices = computed(() => {
  const arr = (props.symbols || []).map((s) => String(s || '').trim().toUpperCase()).filter(Boolean)
  return arr.length ? arr : ['ETHUSDT', 'BTCUSDT']
})

function initFromPlaybook(pb?: TradingPlaybook | null) {
  dryRunResult.value = null
  if (!pb) {
    draft.author_source = 'manual_form'
    draft.planner_model_name = 'Manual / External Top Model'
    draft.revision_summary = ''
    draft.manual_lock = true
    draft.manual_lock_breach_policy = 'alert_and_pause'
    draft.strategic_view.bias = 'neutral'
    draft.strategic_view.falsification_price = undefined
    draft.strategic_view.falsification_condition = ''
    draft.strategic_view.report_md = ''
    draft.strategic_view.key_supports = []
    draft.strategic_view.key_resistances = []
    draft.tactical_view.regime = 'trend'
    draft.tactical_view.summary = ''
    draft.tactical_view.report_md = ''
    draft.action_plans = []
    draft.wakeup_triggers = []
    addEmptyPlan()
    return
  }

  draft.author_source = 'manual_edited'
  draft.planner_model_name = pb.planner_model_name || 'Manual / External Top Model'
  draft.revision_summary = pb.revision_summary || ''
  draft.manual_lock = true
  draft.manual_lock_breach_policy = pb.manual_lock_breach_policy || 'alert_and_pause'
  draft.strategic_view.bias = pb.strategic_view?.bias || 'neutral'
  draft.strategic_view.falsification_price = pb.strategic_view?.falsification_price ?? undefined
  draft.strategic_view.falsification_condition = pb.strategic_view?.falsification_condition || ''
  draft.strategic_view.report_md = pb.strategic_view?.report_md || ''
  draft.strategic_view.key_supports = [...(pb.strategic_view?.key_supports || [])]
  draft.strategic_view.key_resistances = [...(pb.strategic_view?.key_resistances || [])]
  draft.tactical_view.regime = pb.tactical_view?.regime || 'trend'
  draft.tactical_view.summary = pb.tactical_view?.summary || ''
  draft.tactical_view.report_md = pb.tactical_view?.report_md || ''
  draft.wakeup_triggers = []

  const editablePlans = (pb.action_plans || [])
    .filter((p) => p.status === 'watching' || p.status === 'paused')
    .map((p) => ({
      plan_id: p.plan_id,
      symbol: p.symbol,
      scenario_name: p.scenario_name || '',
      direction: p.direction,
      trigger_type: p.trigger_type || 'pullback_zone',
      entry_zone_low: p.entry_zone_low,
      entry_zone_high: p.entry_zone_high,
      stop_loss_price: p.stop_loss_price,
      tp1_price: p.tp1_price ?? undefined,
      tp2_price: p.tp2_price ?? undefined,
      tp3_price: p.tp3_price ?? undefined,
      tp1_close_ratio: p.tp1_close_ratio ?? 0.4,
      risk_pct_equity: p.risk_pct_equity ?? 2.0,
      requested_leverage: p.requested_leverage ?? 3.0,
      trend_alignment: p.trend_alignment || 'with_macro',
      macro_1d_trend: p.macro_1d_trend || (pb.strategic_view?.bias === 'neutral' ? 'range' : pb.strategic_view?.bias || 'range'),
      cancel_if_price: p.cancel_if_price ?? undefined,
      thesis: p.thesis || '',
    }))
  draft.action_plans = editablePlans
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      initFromPlaybook(props.currentPlaybook)
    }
  },
)

function addEmptyPlan() {
  const sym = symbolChoices.value[0] || 'ETHUSDT'
  const px = props.livePrices?.[sym]
  draft.action_plans.push({
    symbol: sym,
    scenario_name: '4H+ 主波段狙击',
    direction: draft.strategic_view.bias === 'bearish' ? 'short' : 'long',
    trigger_type: 'pullback_zone',
    entry_zone_low: px ? Number((px * 0.995).toPrecision(5)) : undefined,
    entry_zone_high: px ? Number((px * 1.005).toPrecision(5)) : undefined,
    stop_loss_price: undefined,
    tp1_price: undefined,
    tp2_price: undefined,
    tp3_price: undefined,
    tp1_close_ratio: 0.4,
    risk_pct_equity: 2.0,
    requested_leverage: 3.0,
    trend_alignment: 'with_macro',
    macro_1d_trend: draft.strategic_view.bias === 'neutral' ? 'range' : draft.strategic_view.bias,
    cancel_if_price: undefined,
    thesis: '',
  })
}

function removePlan(idx: number) {
  draft.action_plans.splice(idx, 1)
}

function buildPayload() {
  return {
    author_source: draft.author_source,
    planner_model_name: draft.planner_model_name || 'Manual / External Top Model',
    revision_summary: draft.revision_summary,
    manual_lock: draft.manual_lock,
    manual_lock_breach_policy: draft.manual_lock_breach_policy,
    preserve_open_positions: true,
    strategic_view: {
      ...draft.strategic_view,
      falsification_price: draft.strategic_view.falsification_price ?? null,
    },
    tactical_view: { ...draft.tactical_view },
    action_plans: draft.action_plans.map((p) => ({
      ...p,
      invalidation_price: p.stop_loss_price,
    })),
    wakeup_triggers: draft.wakeup_triggers,
  }
}

async function handleExportPrompt() {
  exportingPrompt.value = true
  try {
    const res = await agentsApi.exportPlaybookPrompt(props.agentId)
    exportedPrompt.value = res.promptText || ''
    ElMessage.success('已拉取 OKX 最新多周期盘面并生成 4H+ 波段规划 Prompt')
  } catch (e: any) {
    ElMessage.error(e?.message || '导出 Prompt 失败')
  } finally {
    exportingPrompt.value = false
  }
}

async function copyExportedPrompt() {
  if (!exportedPrompt.value) return
  try {
    await navigator.clipboard.writeText(exportedPrompt.value)
    ElMessage.success('已复制到剪贴板，可直接发给 Claude Opus / Gemini / GPT')
  } catch {
    ElMessage.warning('浏览器剪贴板受限，请手动全选文本框复制')
  }
}

async function handleParseAndPreviewJson() {
  if (!rawJsonInput.value.trim()) {
    ElMessage.warning('请先粘贴外部模型生成的 JSON 内容')
    return
  }
  dryRunning.value = true
  try {
    const res = await agentsApi.dryRunManualPlaybook(props.agentId, {
      raw_json: rawJsonInput.value,
      author_source: 'manual_json',
      manual_lock: draft.manual_lock,
      manual_lock_breach_policy: draft.manual_lock_breach_policy,
    })
    dryRunResult.value = res
    const parsed = res.parsedPayload || {}
    draft.author_source = 'manual_json'
    draft.planner_model_name = parsed.planner_model_name || 'External Top Model (JSON)'
    draft.revision_summary = parsed.revision_summary || draft.revision_summary
    if (parsed.strategic_view && typeof parsed.strategic_view === 'object') {
      draft.strategic_view.bias = parsed.strategic_view.bias || 'neutral'
      draft.strategic_view.falsification_price = parsed.strategic_view.falsification_price ?? undefined
      draft.strategic_view.falsification_condition = parsed.strategic_view.falsification_condition || ''
      draft.strategic_view.report_md = parsed.strategic_view.report_md || ''
      draft.strategic_view.key_supports = Array.isArray(parsed.strategic_view.key_supports)
        ? parsed.strategic_view.key_supports
        : []
      draft.strategic_view.key_resistances = Array.isArray(parsed.strategic_view.key_resistances)
        ? parsed.strategic_view.key_resistances
        : []
    }
    if (parsed.tactical_view && typeof parsed.tactical_view === 'object') {
      draft.tactical_view.regime = parsed.tactical_view.regime || 'trend'
      draft.tactical_view.summary = parsed.tactical_view.summary || ''
      draft.tactical_view.report_md = parsed.tactical_view.report_md || ''
    }
    if (Array.isArray(parsed.action_plans)) {
      draft.action_plans = parsed.action_plans.map((rp: any) => ({
        symbol: String(rp.symbol || symbolChoices.value[0] || 'ETHUSDT').toUpperCase(),
        scenario_name: rp.scenario_name || '4H+ 外部模型计划',
        direction: rp.direction === 'short' ? 'short' : 'long',
        trigger_type: rp.trigger_type || 'pullback_zone',
        entry_zone_low: rp.entry_zone_low != null ? Number(rp.entry_zone_low) : undefined,
        entry_zone_high: rp.entry_zone_high != null ? Number(rp.entry_zone_high) : undefined,
        stop_loss_price: rp.stop_loss_price != null ? Number(rp.stop_loss_price) : undefined,
        tp1_price: rp.tp1_price != null ? Number(rp.tp1_price) : undefined,
        tp2_price: rp.tp2_price != null ? Number(rp.tp2_price) : undefined,
        tp3_price: rp.tp3_price != null ? Number(rp.tp3_price) : undefined,
        tp1_close_ratio: Number(rp.tp1_close_ratio ?? 0.4),
        risk_pct_equity: Number(rp.risk_pct_equity ?? 2.0),
        requested_leverage: Number(rp.requested_leverage ?? 3.0),
        trend_alignment: (['with_macro', 'range_boundary', 'counter_macro'].includes(rp.trend_alignment)
          ? rp.trend_alignment
          : 'with_macro') as 'with_macro' | 'range_boundary' | 'counter_macro',
        macro_1d_trend: (['bullish', 'bearish', 'range'].includes(rp.macro_1d_trend)
          ? rp.macro_1d_trend
          : 'range') as 'bullish' | 'bearish' | 'range',
        cancel_if_price: rp.cancel_if_price != null ? Number(rp.cancel_if_price) : undefined,
        thesis: rp.thesis || '',
      }))
    }
    if (Array.isArray(parsed.wakeup_triggers)) {
      draft.wakeup_triggers = parsed.wakeup_triggers
    }
    activeTab.value = 'form'
    ElMessage.success(res.valid ? 'JSON 解析并回填成功，请核对下方盈亏预演后发布' : 'JSON 已解析回填，但存在参数校验错误请修正')
  } catch (e: any) {
    ElMessage.error(e?.message || 'JSON 解析校验失败')
  } finally {
    dryRunning.value = false
  }
}

async function handleDryRun() {
  dryRunning.value = true
  try {
    const res = await agentsApi.dryRunManualPlaybook(props.agentId, buildPayload())
    dryRunResult.value = res
    if (res.valid) {
      ElMessage.success('0-Token 预演通过，可放心发布')
    } else {
      ElMessage.warning('预演发现参数错误，请按提示调整')
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '预演失败')
  } finally {
    dryRunning.value = false
  }
}

async function handlePublish() {
  saving.value = true
  try {
    const pb = await agentsApi.saveManualPlaybook(props.agentId, buildPayload())
    ElMessage.success(`主作战计划 v${pb.version} 已发布${pb.manual_lock ? '并锁定保护' : ''}`)
    emit('published', pb)
    emit('update:modelValue', false)
  } catch (e: any) {
    ElMessage.error(e?.message || '发布主计划失败')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.mp-drawer {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-bottom: 16px;
}
.mp-banner {
  margin-bottom: 4px;
}
.mp-section {
  background: var(--el-fill-color-lighter, #f8fafc);
  border: 1px solid var(--el-border-color-lighter, #e2e8f0);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 12px;
}
.mp-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  gap: 8px;
}
.mp-section-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.mp-btn-group {
  display: flex;
  gap: 8px;
}
.mp-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin: 0 0 10px;
  line-height: 1.5;
}
.mp-sniper-formula {
  font-size: 12px;
  color: var(--el-text-color-regular);
  background: rgba(59, 130, 246, 0.06);
  border-radius: 6px;
  padding: 5px 8px;
  margin: 6px 0;
}
.mp-empty-plan {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  padding: 12px;
  text-align: center;
  border: 1px dashed var(--el-border-color);
  border-radius: 8px;
}
.mp-plan-card {
  background: var(--el-bg-color, #fff);
  border: 1px solid var(--el-border-color-light, #e2e8f0);
  border-radius: 8px;
  padding: 10px 12px 4px;
  margin-bottom: 10px;
}
.mp-plan-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.mp-plan-idx {
  font-size: 12px;
  font-weight: 700;
  color: var(--el-color-primary);
}
.mp-inline-pair {
  display: flex;
  align-items: center;
  gap: 4px;
}
.mp-code-area :deep(textarea) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
}
.mp-preview-box {
  background: #f0f9ff;
  border: 1px solid #bae6fd;
  border-radius: 10px;
  padding: 12px;
  margin-bottom: 12px;
}
.mp-preview-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}
.mp-msg {
  font-size: 12px;
  line-height: 1.5;
  margin-bottom: 4px;
}
.mp-msg--err {
  color: #dc2626;
}
.mp-msg--warn {
  color: #b45309;
}
.mp-plan-preview-row {
  background: #ffffff;
  border: 1px solid #e0f2fe;
  border-radius: 8px;
  padding: 8px 10px;
  margin-top: 8px;
}
.mp-plan-preview-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
  font-size: 13px;
}
.mp-plan-preview-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: #334155;
}
.txt-danger {
  color: #dc2626;
}
.txt-success {
  color: #16a34a;
}
.mp-footer {
  display: flex;
  flex-direction: column;
  gap: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
  padding-top: 12px;
}
.mp-lock-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.mp-footer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
