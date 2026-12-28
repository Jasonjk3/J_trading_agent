<template>
  <section class="health-header-card">
    <div class="health-ring-col">
      <div class="ring-wrap">
        <svg viewBox="0 0 100 100" class="score-svg">
          <circle cx="50" cy="50" r="42" class="ring-bg" />
          <circle
            cx="50"
            cy="50"
            r="42"
            class="ring-fg"
            :style="{ stroke: gradeColor, strokeDashoffset: ringDashOffset }"
          />
        </svg>
        <div class="ring-center">
          <strong class="score-num" :style="{ color: gradeColor }">{{ health.total }}</strong>
          <span class="score-grade" :style="{ color: gradeColor }">{{ health.grade }} 级</span>
        </div>
      </div>

      <div class="health-meta">
        <div class="health-title-row">
          <span class="health-label">组合健康评分</span>
          <span class="status-pill" :class="`grade-${health.grade.toLowerCase()}`">{{ health.label }}</span>
        </div>
        <p class="health-summary">{{ health.summary }}</p>
        <el-popover placement="bottom-start" :width="440" trigger="click">
          <template #reference>
            <el-button link type="primary" size="small" class="detail-trigger">
              查看 5 维评分拆解与扣分明细
            </el-button>
          </template>
          <div class="dim-popover">
            <div class="dim-pop-title">组合健康度 5 维拆解（满分 100）</div>
            <div v-for="dim in health.dimensions" :key="dim.key" class="dim-item">
              <div class="dim-head">
                <span class="dim-name">{{ dim.label }}</span>
                <span class="dim-score" :class="`st-${dim.status}`">{{ dim.score }} / {{ dim.maxScore }}</span>
              </div>
              <el-progress
                :percentage="Math.round((dim.score / dim.maxScore) * 100)"
                :stroke-width="5"
                :show-text="false"
                :color="dimColor(dim.status)"
              />
              <div class="dim-detail">{{ dim.detail }}</div>
              <div class="dim-sug">建议：{{ dim.suggestion }}</div>
            </div>
          </div>
        </el-popover>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-cell">
        <div class="kpi-top">
          <span class="kpi-label">有效杠杆 / 净敞口</span>
          <span class="kpi-badge" :class="kpis.effectiveLeverage > 3 ? 'is-warn' : 'is-neutral'">
            {{ kpis.effectiveLeverage.toFixed(2) }}x
          </span>
        </div>
        <div class="kpi-main" :class="kpis.netExposureUsd >= 0 ? 'is-profit' : 'is-loss'">
          {{ kpis.netExposureUsd >= 0 ? '+' : '' }}${{ fmtMoney(kpis.netExposureUsd) }}
        </div>
        <div class="kpi-sub">
          多 ${{ fmtCompact(kpis.longExposureUsd) }} · 空 ${{ fmtCompact(kpis.shortExposureUsd) }} · 等效BTC {{ kpis.btcEquivalentExposureUsd >= 0 ? '+' : '' }}${{ fmtCompact(kpis.btcEquivalentExposureUsd) }}
        </div>
      </div>

      <div class="kpi-cell">
        <div class="kpi-top">
          <span class="kpi-label">账户权益 / 保证金占用</span>
          <span class="kpi-badge" :class="kpis.marginUsagePct > 45 ? 'is-warn' : 'is-good'">
            占用 {{ kpis.marginUsagePct.toFixed(1) }}%
          </span>
        </div>
        <div class="kpi-main">${{ fmtMoney(kpis.totalEquityUsd) }}</div>
        <div class="kpi-sub">
          未实现盈亏
          <strong :class="kpis.totalUnrealizedPnl >= 0 ? 'is-profit' : 'is-loss'">
            {{ kpis.totalUnrealizedPnl >= 0 ? '+' : '' }}${{ fmtMoney(kpis.totalUnrealizedPnl) }}
            ({{ kpis.totalUnrealizedPnlPct >= 0 ? '+' : '' }}{{ kpis.totalUnrealizedPnlPct.toFixed(2) }}%)
          </strong>
        </div>
      </div>

      <div class="kpi-cell">
        <div class="kpi-top">
          <span class="kpi-label">裸仓审计 / 止损总风险</span>
          <span class="kpi-badge" :class="kpis.unprotectedCount > 0 ? 'is-danger' : 'is-good'">
            {{ kpis.unprotectedCount > 0 ? `${kpis.unprotectedCount} 仓无止损` : '全仓有保护' }}
          </span>
        </div>
        <div class="kpi-main" :class="kpis.unprotectedCount > 0 ? 'is-loss' : ''">
          ${{ fmtMoney(kpis.riskAtStopUsd) }}
          <small class="kpi-unit">({{ kpis.riskAtStopPct.toFixed(1) }}% 权益)</small>
        </div>
        <div class="kpi-sub">
          最近强平缓冲：
          <strong :class="(kpis.minLiqBufferAtr ?? 9) < 2 ? 'is-loss' : 'is-good'">
            {{ kpis.minLiqBufferAtr != null ? `${kpis.minLiqBufferAtr.toFixed(2)}× 日ATR` : '无强平风险' }}
          </strong>
          <span v-if="kpis.minLiqDistancePct != null">（距 {{ kpis.minLiqDistancePct.toFixed(1) }}%）</span>
        </div>
      </div>

      <div class="kpi-cell">
        <div class="kpi-top">
          <span class="kpi-label">预计日资金费 / 顺势度</span>
          <span class="kpi-badge" :class="kpis.weightedAlignmentScore >= 65 ? 'is-good' : kpis.weightedAlignmentScore >= 50 ? 'is-warn' : 'is-danger'">
            顺势 {{ kpis.weightedAlignmentScore }}/100
          </span>
        </div>
        <div class="kpi-main" :class="kpis.estFundingDailyTotal >= 0 ? 'is-profit' : 'is-loss'">
          {{ kpis.estFundingDailyTotal >= 0 ? '+' : '' }}${{ fmtMoney(kpis.estFundingDailyTotal) }}
          <small class="kpi-unit">/ 日</small>
        </div>
        <div class="kpi-sub">
          下期(8h)预计 {{ kpis.estFunding8hTotal >= 0 ? '+' : '' }}${{ fmtMoney(kpis.estFunding8hTotal) }} · HHI 集中度 {{ (kpis.hhiConcentration * 100).toFixed(0) }}%
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { PortfolioHealthScore, PortfolioSummaryKpis } from '@/api/positionAnalysis'

const props = defineProps<{
  health: PortfolioHealthScore
  kpis: PortfolioSummaryKpis
}>()

const CIRCUMFERENCE = 2 * Math.PI * 42

const ringDashOffset = computed(() => {
  const pct = Math.max(0, Math.min(100, props.health.total)) / 100
  return CIRCUMFERENCE * (1 - pct)
})

const gradeColor = computed(() => {
  if (props.health.grade === 'A') return '#16A34A'
  if (props.health.grade === 'B') return '#2563EB'
  if (props.health.grade === 'C') return '#D97706'
  return '#DC2626'
})

function dimColor(status: 'good' | 'warn' | 'danger'): string {
  if (status === 'good') return '#16A34A'
  if (status === 'warn') return '#D97706'
  return '#DC2626'
}

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function fmtCompact(val: number): string {
  const abs = Math.abs(val)
  if (abs >= 1000) return `${(abs / 1000).toFixed(1)}k`
  return abs.toFixed(0)
}
</script>

<style scoped>
.health-header-card {
  display: grid;
  grid-template-columns: minmax(300px, 1.05fr) minmax(0, 2.25fr);
  gap: 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 16px 18px;
  font-variant-numeric: tabular-nums;
}

.health-ring-col {
  display: flex;
  align-items: center;
  gap: 14px;
  padding-right: 16px;
  border-right: 1px solid #edf1f7;
}

.ring-wrap {
  position: relative;
  width: 78px;
  height: 78px;
  flex-shrink: 0;
}

.score-svg {
  width: 78px;
  height: 78px;
  transform: rotate(-90deg);
}

.ring-bg {
  fill: none;
  stroke: #eef2f6;
  stroke-width: 8;
}

.ring-fg {
  fill: none;
  stroke-width: 8;
  stroke-linecap: round;
  stroke-dasharray: 263.89;
  transition: stroke-dashoffset 0.45s ease;
}

.ring-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  line-height: 1.1;
}

.score-num {
  font-size: 22px;
  font-weight: 700;
}

.score-grade {
  font-size: 11px;
  font-weight: 600;
  margin-top: 2px;
}

.health-meta {
  min-width: 0;
}

.health-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.health-label {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
}

.status-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
}
.status-pill.grade-a { background: #f0fdf4; color: #15803d; }
.status-pill.grade-b { background: #eff6ff; color: #1d4ed8; }
.status-pill.grade-c { background: #fffbeb; color: #b45309; }
.status-pill.grade-d { background: #fef2f2; color: #b91c1c; }

.health-summary {
  margin: 0 0 4px;
  font-size: 12px;
  line-height: 1.45;
  color: #475569;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.detail-trigger {
  padding: 0;
  height: auto;
  font-size: 12px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.kpi-cell {
  background: #f8fafc;
  border: 1px solid #eef2f6;
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 6px;
}

.kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.kpi-label {
  font-size: 11px;
  color: #64748b;
  white-space: nowrap;
}

.kpi-badge {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  white-space: nowrap;
}
.kpi-badge.is-good { background: #f0fdf4; color: #15803d; }
.kpi-badge.is-warn { background: #fffbeb; color: #b45309; }
.kpi-badge.is-danger { background: #fef2f2; color: #dc2626; }
.kpi-badge.is-neutral { background: #eff6ff; color: #2563eb; }

.kpi-main {
  font-size: 18px;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.3px;
}

.kpi-unit {
  font-size: 11px;
  font-weight: 500;
  color: #64748b;
}

.kpi-sub {
  font-size: 11px;
  color: #64748b;
  line-height: 1.35;
}

.is-profit { color: #16a34a !important; }
.is-loss { color: #dc2626 !important; }
.is-good { color: #16a34a; }

.dim-popover {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dim-pop-title {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
  padding-bottom: 6px;
  border-bottom: 1px solid #eef2f6;
}

.dim-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dim-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
}

.dim-name { font-weight: 600; color: #1e293b; }
.dim-score { font-weight: 700; }
.dim-score.st-good { color: #16a34a; }
.dim-score.st-warn { color: #d97706; }
.dim-score.st-danger { color: #dc2626; }
.dim-detail { font-size: 11px; color: #475569; }
.dim-sug { font-size: 11px; color: #2563eb; }

@media (max-width: 1280px) {
  .health-header-card {
    grid-template-columns: 1fr;
  }
  .health-ring-col {
    border-right: 0;
    border-bottom: 1px solid #edf1f7;
    padding-right: 0;
    padding-bottom: 12px;
  }
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
