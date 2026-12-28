<template>
  <section class="stress-card">
    <header class="stress-head">
      <div>
        <h3>极端行情压力测试 & 强平级联推演</h3>
        <p>基于各持仓相对 BTC 的 Beta 敏感度与当前止损/强平价，实时推演大盘剧烈波动时的权益冲击</p>
      </div>
      <div class="stress-toggles">
        <el-switch
          v-model="respectStopLoss"
          inline-prompt
          active-text="按止损截断"
          inactive-text="忽略止损"
          @change="runSimulation"
        />
      </div>
    </header>

    <div class="controls-bar">
      <div class="presets">
        <el-button
          v-for="preset in presets"
          :key="preset.label"
          size="small"
          :type="btcShockPct === preset.shock ? 'primary' : 'default'"
          :plain="btcShockPct !== preset.shock"
          @click="applyPreset(preset.shock)"
        >
          {{ preset.label }}
        </el-button>
      </div>

      <div class="slider-box">
        <span class="slider-label">
          假设 BTC 波动：
          <strong :class="btcShockPct >= 0 ? 'is-profit' : 'is-loss'">
            {{ btcShockPct > 0 ? '+' : '' }}{{ btcShockPct }}%
          </strong>
        </span>
        <el-slider
          v-model="btcShockPct"
          :min="-30"
          :max="30"
          :step="1"
          :marks="{ '-20': '-20%', '-10': '-10%', '0': '0%', '10': '+10%', '20': '+20%' }"
          @input="runSimulation"
        />
      </div>
    </div>

    <div v-if="result" class="sim-summary-strip">
      <div class="sim-kpi">
        <span>预计净盈亏变动</span>
        <strong :class="result.projectedPnlDelta >= 0 ? 'is-profit' : 'is-loss'">
          {{ result.projectedPnlDelta >= 0 ? '+' : '-' }}${{ fmtMoney(result.projectedPnlDelta) }}
        </strong>
      </div>
      <div class="sim-kpi">
        <span>模拟后账户权益</span>
        <strong>
          ${{ fmtMoney(result.projectedEquityUsd) }}
          <small :class="result.projectedEquityChangePct >= 0 ? 'is-profit' : 'is-loss'">
            ({{ result.projectedEquityChangePct >= 0 ? '+' : '' }}{{ result.projectedEquityChangePct.toFixed(1) }}%)
          </small>
        </strong>
      </div>
      <div class="sim-kpi">
        <span>模拟保证金占用</span>
        <strong :class="result.projectedMarginUsagePct > 70 ? 'is-loss' : result.projectedMarginUsagePct > 45 ? 'is-warn' : ''">
          {{ result.projectedMarginUsagePct.toFixed(1) }}%
        </strong>
      </div>
      <div class="sim-kpi">
        <span>触发强平 / 触发止损</span>
        <strong>
          <span :class="result.liquidationCount > 0 ? 'is-loss' : 'is-profit'">{{ result.liquidationCount }} 仓强平</span>
          <span class="sep"> / </span>
          <span>{{ result.stopLossCount }} 仓止损</span>
        </strong>
      </div>
    </div>

    <el-alert
      v-if="result && result.liquidationCount > 0"
      :title="`高危预警：在 BTC ${btcShockPct > 0 ? '+' : ''}${btcShockPct}% 冲击下，将有 ${result.liquidationCount} 笔持仓触发强平，请优先为裸仓设置止损或降低杠杆！`"
      type="error"
      :closable="false"
      show-icon
      class="liq-alert"
    />

    <el-table v-if="result" :data="result.impacts" size="small" class="impact-table">
      <el-table-column label="持仓标的" min-width="150">
        <template #default="{ row }">
          <strong>{{ row.symbol }}</strong>
          <div class="sub-line">
            <span :class="row.side === 'long' ? 'is-profit' : 'is-loss'">{{ row.side === 'long' ? '多' : '空' }} {{ row.lever }}x</span>
            · β={{ row.betaToBtc.toFixed(2) }}
          </div>
        </template>
      </el-table-column>

      <el-table-column label="预计联动涨跌 / 模拟价" min-width="155" align="right">
        <template #default="{ row }">
          <span :class="row.projectedMovePct >= 0 ? 'is-profit' : 'is-loss'">
            {{ row.projectedMovePct > 0 ? '+' : '' }}{{ row.projectedMovePct.toFixed(1) }}%
          </span>
          <div class="sub-line">→ {{ fmtPx(row.projectedPrice) }}</div>
        </template>
      </el-table-column>

      <el-table-column label="本次冲击盈亏变动" min-width="140" align="right">
        <template #default="{ row }">
          <strong :class="row.projectedPnlDelta >= 0 ? 'is-profit' : 'is-loss'">
            {{ row.projectedPnlDelta >= 0 ? '+' : '-' }}${{ fmtMoney(row.projectedPnlDelta) }}
          </strong>
        </template>
      </el-table-column>

      <el-table-column label="触发状态" min-width="115" align="center">
        <template #default="{ row }">
          <el-tag v-if="row.triggeredStatus === 'liquidation'" type="danger" size="small" effect="dark">触发强平</el-tag>
          <el-tag v-else-if="row.triggeredStatus === 'stop_loss'" type="warning" size="small" effect="light">止损截断</el-tag>
          <el-tag v-else-if="row.triggeredStatus === 'take_profit'" type="success" size="small" effect="light">止盈落袋</el-tag>
          <el-tag v-else type="info" size="small" effect="plain">安全持有</el-tag>
        </template>
      </el-table-column>

      <el-table-column label="推演说明" min-width="210">
        <template #default="{ row }">
          <span class="note-text">{{ row.note }}</span>
        </template>
      </el-table-column>

      <el-table-column label="快捷处理" width="95" align="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="$emit('inspect-position', row.positionId)">
            去处理
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { positionAnalysisApi, type StressTestRes } from '@/api/positionAnalysis'

const props = defineProps<{
  accountId?: string | null
  refreshKey?: number
}>()

defineEmits<{
  'inspect-position': [positionId: string]
}>()

const btcShockPct = ref(-10)
const respectStopLoss = ref(true)
const result = ref<StressTestRes | null>(null)

const presets = [
  { label: '回撤 -5%', shock: -5 },
  { label: '急跌 -10%', shock: -10 },
  { label: '黑天鹅 -20%', shock: -20 },
  { label: '拉升 +10%', shock: 10 },
  { label: '逼空 +20%', shock: 20 },
]

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtPx(val: number): string {
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
}

function applyPreset(shock: number) {
  btcShockPct.value = shock
  void runSimulation()
}

async function runSimulation() {
  result.value = await positionAnalysisApi.runStressTest({
    accountId: props.accountId,
    btcShockPct: btcShockPct.value,
    respectStopLoss: respectStopLoss.value,
  })
}

watch(() => [props.accountId, props.refreshKey], () => {
  void runSimulation()
})

onMounted(() => {
  void runSimulation()
})
</script>

<style scoped>
.stress-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 16px;
  font-variant-numeric: tabular-nums;
}

.stress-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.stress-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}

.stress-head p {
  margin: 3px 0 0;
  font-size: 11px;
  color: #64748b;
}

.controls-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 16px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid #eef2f6;
  border-radius: 10px;
  margin-bottom: 14px;
}

.presets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.slider-box {
  flex: 1;
  min-width: 240px;
  max-width: 420px;
  padding-bottom: 10px;
}

.slider-label {
  display: block;
  font-size: 12px;
  color: #475569;
  margin-bottom: 2px;
}

.sim-summary-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}

.sim-kpi {
  border: 1px solid #eef2f6;
  border-radius: 8px;
  padding: 10px 12px;
  background: #fbfdff;
}

.sim-kpi span {
  display: block;
  font-size: 11px;
  color: #64748b;
}

.sim-kpi strong {
  display: block;
  margin-top: 4px;
  font-size: 16px;
  color: #0f172a;
}

.sim-kpi small {
  font-size: 11px;
  font-weight: 600;
}

.sep {
  display: inline !important;
  color: #94a3b8;
}

.liq-alert {
  margin-bottom: 12px;
}

.sub-line {
  font-size: 11px;
  color: #64748b;
}

.note-text {
  font-size: 12px;
  color: #475569;
}

.is-profit { color: #16a34a !important; }
.is-loss { color: #dc2626 !important; }
.is-warn { color: #d97706 !important; }

@media (max-width: 960px) {
  .sim-summary-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
