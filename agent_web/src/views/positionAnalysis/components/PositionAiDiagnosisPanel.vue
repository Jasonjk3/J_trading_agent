<template>
  <section class="ai-diagnosis-card">
    <header class="ai-head">
      <div>
        <div class="ai-title-row">
          <h3>AI 持仓风控官深度诊断</h3>
          <span class="scope-chip">{{ scope === 'portfolio' ? '组合全局诊断' : `单仓穿透 · ${symbol}` }}</span>
        </div>
        <p>结合持仓风控字段、多周期顺逆势共振、衍生品拥挤度与本地消息面，输出可执行 If-Then 操盘剧本</p>
      </div>
      <div class="ai-ops">
        <el-radio-group v-model="mode" size="small">
          <el-radio-button value="deep">深度对抗</el-radio-button>
          <el-radio-button value="standard">标准快速</el-radio-button>
        </el-radio-group>
        <el-button type="primary" size="small" :icon="MagicStick" :loading="running" @click="launchDiagnosis">
          {{ running ? '诊断推演中...' : '发起 AI 诊断' }}
        </el-button>
      </div>
    </header>

    <div class="intent-row">
      <el-input
        v-model="userIntent"
        size="small"
        clearable
        placeholder="可选：补充你的持仓目标或风控底线（例如：不想单笔回撤超 1,500 USDT，想博弈突破前高）"
      />
    </div>

    <div v-if="running" class="progress-box">
      <div class="progress-head">
        <span>{{ progressStep }}</span>
        <strong>{{ progressPercent }}%</strong>
      </div>
      <el-progress :percentage="progressPercent" :stroke-width="6" :show-text="false" color="#2563EB" />
    </div>

    <div v-if="report" class="report-body">
      <div class="verdict-banner" :class="`urg-${report.structured.urgency}`">
        <div class="verdict-main">
          <div class="verdict-top">
            <span class="verdict-badge">{{ report.structured.verdictLabel }}</span>
            <span class="urgency-tag">{{ urgencyLabel(report.structured.urgency) }}</span>
            <span class="conf-tag">置信度 {{ report.structured.confidence }}%</span>
            <span class="model-tag">{{ report.llmModelName }}</span>
          </div>
          <p class="exec-summary">{{ report.structured.executiveSummary }}</p>
        </div>

        <div class="verdict-actions">
          <el-button
            v-if="scope === 'single' && (report.structured.suggestedSlPrice || report.structured.suggestedTpPrices.length)"
            size="small"
            type="warning"
            @click="$emit('apply-ai-tpsl', report)"
          >
            应用 AI 建议 TP/SL
          </el-button>
          <el-button
            v-if="scope === 'single' && report.structured.suggestedReducePct"
            size="small"
            type="danger"
            plain
            @click="$emit('execute-reduce', report)"
          >
            按建议减仓 {{ report.structured.suggestedReducePct }}%
          </el-button>
          <el-button size="small" :icon="CopyDocument" @click="copyMd">复制 MD</el-button>
          <el-button size="small" :icon="Download" @click="exportMd">导出</el-button>
        </div>
      </div>

      <div class="args-grid">
        <div class="arg-col is-support">
          <div class="arg-col-title">支持持有 / 积极依据</div>
          <div v-for="(item, idx) in report.structured.supportingPoints" :key="`s-${idx}`" class="arg-item">
            <strong>{{ item.title }}</strong>
            <p>{{ item.detail }}</p>
          </div>
        </div>
        <div class="arg-col is-risk">
          <div class="arg-col-title">核心风险 / 减仓警示</div>
          <div v-for="(item, idx) in report.structured.riskPoints" :key="`r-${idx}`" class="arg-item">
            <strong>{{ item.title }}</strong>
            <p>{{ item.detail }}</p>
          </div>
        </div>
      </div>

      <div class="playbook-block">
        <div class="block-title">If-Then 条件执行剧本</div>
        <div class="playbook-grid">
          <div v-for="(pb, idx) in report.structured.playbooks" :key="idx" class="pb-card">
            <div class="pb-head">
              <span class="pb-idx">剧本 {{ idx + 1 }}</span>
              <strong>{{ pb.condition }}</strong>
            </div>
            <div v-if="pb.triggerPrice" class="pb-trigger">触发锚点：{{ pb.triggerPrice }}</div>
            <div class="pb-action">动作：{{ pb.action }}（{{ pb.sizeSuggestion }}）</div>
            <div class="pb-why">{{ pb.rationale }}</div>
          </div>
        </div>
      </div>

      <div v-if="report.structured.riskWarnings.length" class="warnings-box">
        <div v-for="(w, idx) in report.structured.riskWarnings" :key="idx" class="warn-line">
          ⚠ {{ w }}
        </div>
      </div>
    </div>

    <div v-else-if="!running" class="ai-empty">
      <span>点击右上角「发起 AI 诊断」，即可基于当前真实持仓与多周期盘面生成结构化风控裁决与执行剧本。</span>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { CopyDocument, Download, MagicStick } from '@element-plus/icons-vue'
import {
  positionAnalysisApi,
  type AnalysisScope,
  type DiagnosisMode,
  type PositionAiDiagnosisReport,
} from '@/api/positionAnalysis'
import type { PositionSide } from '@/api/positions'

const props = defineProps<{
  scope: AnalysisScope
  accountId?: string | null
  positionId?: string | null
  symbol?: string | null
  side?: PositionSide | null
  externalReport?: PositionAiDiagnosisReport | null
}>()

const emit = defineEmits<{
  'report-ready': [report: PositionAiDiagnosisReport]
  'apply-ai-tpsl': [report: PositionAiDiagnosisReport]
  'execute-reduce': [report: PositionAiDiagnosisReport]
}>()

const mode = ref<DiagnosisMode>('deep')
const userIntent = ref('')
const running = ref(false)
const progressStep = ref('')
const progressPercent = ref(0)
const report = ref<PositionAiDiagnosisReport | null>(props.externalReport ?? null)

watch(
  () => props.externalReport,
  (val) => {
    report.value = val ?? null
  }
)

watch(
  () => [props.scope, props.positionId],
  () => {
    if (
      report.value &&
      (report.value.scope !== props.scope ||
        (props.scope === 'single' && report.value.positionId !== props.positionId))
    ) {
      report.value = null
    }
  }
)

function urgencyLabel(urg: string): string {
  return ({ immediate: '紧急处理', high: '高优先级', medium: '常规关注', low: '低风险' }[urg] || urg)
}

async function launchDiagnosis() {
  running.value = true
  progressPercent.value = 10
  progressStep.value = '准备持仓上下文...'
  try {
    const res = await positionAnalysisApi.createAiDiagnosis(
      {
        scope: props.scope,
        accountId: props.accountId,
        positionId: props.positionId,
        symbol: props.symbol,
        side: props.side,
        mode: mode.value,
        userIntent: userIntent.value.trim() || null,
      },
      (step, percent) => {
        progressStep.value = step
        progressPercent.value = percent
      }
    )
    report.value = res
    emit('report-ready', res)
    ElMessage.success('AI 持仓诊断报告已生成')
  } catch (e: any) {
    ElMessage.error(e?.message || 'AI 诊断失败，请重试')
  } finally {
    running.value = false
  }
}

async function copyMd() {
  if (!report.value?.reportMd) return
  try {
    await navigator.clipboard.writeText(report.value.reportMd)
    ElMessage.success('诊断报告 Markdown 已复制')
  } catch {
    ElMessage.warning('浏览器不支持自动复制，请使用导出功能')
  }
}

function exportMd() {
  if (!report.value?.reportMd) return
  const blob = new Blob([report.value.reportMd], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `position-diagnosis-${report.value.symbol || 'portfolio'}-${Date.now()}.md`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.ai-diagnosis-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 16px;
}

.ai-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 10px;
}

.ai-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ai-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}

.scope-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: #faf5ff;
  color: #7e22ce;
}

.ai-head p {
  margin: 3px 0 0;
  font-size: 11px;
  color: #64748b;
}

.ai-ops {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.intent-row {
  margin-bottom: 12px;
}

.progress-box {
  padding: 10px 12px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
  margin-bottom: 12px;
}
.progress-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: #1d4ed8;
  margin-bottom: 6px;
}

.report-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.verdict-banner {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
}
.verdict-banner.urg-immediate { background: #fef2f2; border-color: #fecaca; }
.verdict-banner.urg-high { background: #fffbeb; border-color: #fde68a; }

.verdict-main {
  flex: 1;
  min-width: 260px;
}

.verdict-top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.verdict-badge {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
}

.urgency-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 4px;
  background: #dc2626;
  color: #ffffff;
}
.verdict-banner.urg-medium .urgency-tag,
.verdict-banner.urg-low .urgency-tag {
  background: #2563eb;
}

.conf-tag,
.model-tag {
  font-size: 11px;
  color: #64748b;
}

.exec-summary {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: #1e293b;
}

.verdict-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.args-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.arg-col {
  border-radius: 10px;
  padding: 12px;
  border: 1px solid #eef2f6;
}
.arg-col.is-support { background: #f0fdf4; border-color: #dcfce7; }
.arg-col.is-risk { background: #fef2f2; border-color: #fee2e2; }

.arg-col-title {
  font-size: 12px;
  font-weight: 700;
  margin-bottom: 8px;
  color: #0f172a;
}

.arg-item + .arg-item {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed rgba(15, 23, 42, 0.1);
}
.arg-item strong {
  display: block;
  font-size: 12px;
  color: #0f172a;
}
.arg-item p {
  margin: 3px 0 0;
  font-size: 11px;
  line-height: 1.45;
  color: #475569;
}

.block-title {
  font-size: 12px;
  font-weight: 700;
  color: #0f172a;
  margin-bottom: 8px;
}

.playbook-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
}
.pb-card {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  background: #fbfdff;
  font-size: 12px;
}
.pb-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}
.pb-idx {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #eff6ff;
  color: #2563eb;
}
.pb-trigger {
  font-size: 11px;
  color: #2563eb;
  font-weight: 600;
  margin-bottom: 3px;
}
.pb-action {
  color: #0f172a;
  font-weight: 600;
  margin-bottom: 3px;
}
.pb-why {
  font-size: 11px;
  color: #64748b;
  line-height: 1.4;
}

.warnings-box {
  padding: 8px 12px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.warn-line {
  font-size: 11px;
  color: #92400e;
}

.ai-empty {
  padding: 16px;
  text-align: center;
  font-size: 12px;
  color: #64748b;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
  border-radius: 10px;
}

@media (max-width: 960px) {
  .args-grid {
    grid-template-columns: 1fr;
  }
}
</style>
