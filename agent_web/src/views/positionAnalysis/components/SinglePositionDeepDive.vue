<template>
  <div class="single-deep-dive">
    <!-- 1. 单仓核心头栏 + 执行联动 -->
    <section class="pos-hero-card">
      <div class="hero-top">
        <div class="hero-left">
          <div class="title-line">
            <h2 class="sym-title">{{ pos.symbol }}</h2>
            <el-tag :type="pos.side === 'long' ? 'success' : 'danger'" effect="dark" size="small">
              {{ pos.side === 'long' ? '多头 LONG' : '空头 SHORT' }}
            </el-tag>
            <span class="meta-pill">{{ pos.lever }}x · {{ pos.mgnMode === 'cross' ? '全仓' : '逐仓' }}</span>
            <span class="meta-pill">{{ pos.accountRemark }}</span>
            <span class="align-pill" :class="`st-${pos.alignmentStatus}`">
              {{ alignText(pos.alignmentStatus) }} {{ pos.alignmentScore }}/100
            </span>
          </div>
          <div class="risk-tags-row">
            <span v-for="tag in pos.riskTags" :key="tag" class="r-tag" :class="tagTone(tag)">{{ tag }}</span>
            <span class="hold-text">已持仓 {{ pos.holdHours }} 小时 · ADL 等级 {{ pos.adlLevel }}/5</span>
          </div>
        </div>

        <div class="hero-actions">
          <el-button size="small" :type="pos.hasStopLoss ? 'default' : 'warning'" @click="$emit('open-tpsl', pos)">
            {{ pos.hasStopLoss ? '调整 TP/SL' : '一键设止损' }}
          </el-button>
          <el-button size="small" type="primary" plain @click="$emit('trade', pos, 'add')">加仓</el-button>
          <el-button size="small" type="danger" plain @click="$emit('trade', pos, 'close')">平仓 / 减仓</el-button>
          <el-dropdown trigger="click" @command="handleCrossJump">
            <el-button size="small">更多联动 ▾</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="positions">在持仓管理中高亮查看</el-dropdown-item>
                <el-dropdown-item command="deep-research">发起该标的深度研判</el-dropdown-item>
                <el-dropdown-item command="trajectory">查看历史成交轨迹</el-dropdown-item>
                <el-dropdown-item command="assistant">携带仓位问智能助手</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>

      <div class="metrics-strip">
        <div class="m-item">
          <span>未实现盈亏 / ROI</span>
          <strong :class="pos.unrealizedPnl >= 0 ? 'is-profit' : 'is-loss'">
            {{ signedUsd(pos.unrealizedPnl) }} ({{ pos.unrealizedPnlRate >= 0 ? '+' : '' }}{{ pos.unrealizedPnlRate.toFixed(2) }}%)
          </strong>
        </div>
        <div class="m-item">
          <span>开仓均价 / 标记价</span>
          <strong>{{ fmtPx(pos.costPrice) }} → {{ fmtPx(pos.markPrice) }}</strong>
        </div>
        <div class="m-item">
          <span>真实保本价（含费）</span>
          <strong>{{ fmtPx(pos.trueBreakevenPrice) }}</strong>
        </div>
        <div class="m-item">
          <span>强平价 / ATR 缓冲</span>
          <strong :class="(pos.liqBufferAtr ?? 9) < 2 ? 'is-loss' : ''">
            {{ fmtPx(pos.liqPrice) }} · {{ pos.liqBufferAtr != null ? `${pos.liqBufferAtr.toFixed(2)}×ATR` : '—' }}
          </strong>
        </div>
        <div class="m-item">
          <span>名义价值 / 保证金</span>
          <strong>${{ fmtMoney(pos.notional) }} / ${{ fmtMoney(pos.marginUsed) }}</strong>
        </div>
        <div class="m-item">
          <span>累计费用 / 预计日资金费</span>
          <strong :class="pos.estFundingDaily >= 0 ? 'is-profit' : 'is-loss'">
            {{ signedUsd(pos.cumFundingFee + pos.cumTradeFee) }} · {{ signedUsd(pos.estFundingDaily) }}/日
          </strong>
        </div>
      </div>
    </section>

    <!-- 2. 持仓×市场 增强 K 线叠加图 -->
    <PositionOverlayKlineChart
      :position="pos"
      :kline-series="detail.klineSeries"
      :key-levels="detail.keyLevels"
      :trade-markers="detail.tradeMarkers"
      :ai-suggested-sl="aiSuggestedSl"
      :ai-suggested-tps="aiSuggestedTps"
      @open-tpsl="$emit('open-tpsl', pos)"
    />

    <!-- 3. 执行画像 (MFE/MAE) + 开仓逻辑溯源 -->
    <div class="two-col-grid">
      <section class="panel-card">
        <header class="card-head">
          <h3>持仓生命周期与 MFE / MAE 执行画像</h3>
          <span v-if="detail.mfeMae.profitGivebackPct != null" class="sub-badge" :class="detail.mfeMae.profitGivebackPct >= 45 ? 'is-warn' : 'is-neutral'">
            利润回吐 {{ detail.mfeMae.profitGivebackPct }}%
          </span>
        </header>

        <div class="mfe-grid">
          <div class="mfe-box is-mfe">
            <span class="mfe-lbl">MFE（持仓期间最高浮盈）</span>
            <strong class="is-profit">+${{ fmtMoney(detail.mfeMae.mfePnlUsd) }} (+{{ detail.mfeMae.mfePnlPct }}%)</strong>
            <span class="mfe-meta">触及价 {{ fmtPx(detail.mfeMae.mfePrice) }}</span>
          </div>
          <div class="mfe-box is-mae">
            <span class="mfe-lbl">MAE（持仓期间最深浮亏）</span>
            <strong class="is-loss">-${{ fmtMoney(Math.abs(detail.mfeMae.maePnlUsd)) }} ({{ detail.mfeMae.maePnlPct }}%)</strong>
            <span class="mfe-meta">触及价 {{ fmtPx(detail.mfeMae.maePrice) }}</span>
          </div>
        </div>

        <el-alert
          v-if="detail.mfeMae.givebackWarning"
          :title="detail.mfeMae.givebackWarning"
          type="warning"
          :closable="false"
          show-icon
          class="mt-10"
        />
      </section>

      <section class="panel-card">
        <header class="card-head">
          <h3>开仓逻辑溯源 & 有效性核验</h3>
          <el-tag
            size="small"
            :type="detail.origin.thesisStatus === 'intact' ? 'success' : detail.origin.thesisStatus === 'weakening' ? 'warning' : 'danger'"
          >
            {{ thesisStatusLabel(detail.origin.thesisStatus) }}
          </el-tag>
        </header>

        <div class="origin-body">
          <div class="origin-row">
            <span class="o-lbl">来源：</span>
            <span class="o-val">
              {{ detail.origin.source === 'agent' ? `交易 Agent · ${detail.origin.agentName}` : '手动交易' }}
            </span>
          </div>
          <div class="origin-row">
            <span class="o-lbl">开仓理由：</span>
            <span class="o-val">{{ detail.origin.openedReason }}</span>
          </div>
          <div class="origin-row">
            <span class="o-lbl">原定计划：</span>
            <span class="o-val">
              止盈 {{ fmtPx(detail.origin.plannedTpPrice) }} / 止损 {{ fmtPx(detail.origin.plannedSlPrice) }}
            </span>
          </div>
          <div class="origin-check">{{ detail.origin.thesisCheckNote }}</div>
        </div>
      </section>
    </div>

    <!-- 4. 顺势/逆势多周期共振 + 衍生品 & 消息面 -->
    <div class="two-col-grid">
      <section class="panel-card">
        <header class="card-head">
          <h3>4 周期顺逆势共振体检（以当前{{ pos.side === 'long' ? '多单' : '空单' }}视角）</h3>
        </header>

        <div class="tf-list">
          <div v-for="tf in detail.timeframes" :key="tf.timeframe" class="tf-item">
            <div class="tf-top">
              <div class="tf-id">
                <span class="tf-code">{{ tf.timeframe.toUpperCase() }}</span>
                <span class="tf-name">{{ tf.label }}</span>
              </div>
              <span class="align-pill" :class="`st-${tf.alignment}`">
                {{ alignText(tf.alignment) }}
              </span>
            </div>
            <div class="tf-metrics">
              <span>{{ tf.emaAlignment }}</span>
              <span>RSI {{ tf.rsi14.toFixed(1) }}</span>
              <span>ATR {{ tf.atrPct }}%</span>
            </div>
            <div class="tf-impact">{{ tf.impactOnPosition }} · {{ tf.keySignal }}</div>
          </div>
        </div>
      </section>

      <section class="panel-card">
        <header class="card-head">
          <h3>衍生品拥挤度 & 持仓关联消息面</h3>
          <el-tag
            size="small"
            :type="detail.derivatives.crowdingRisk === 'high' ? 'danger' : detail.derivatives.crowdingRisk === 'medium' ? 'warning' : 'success'"
          >
            拥挤度 {{ detail.derivatives.crowdingRisk === 'high' ? '偏高' : detail.derivatives.crowdingRisk === 'medium' ? '中等' : '健康' }}
          </el-tag>
        </header>

        <div class="deriv-grid">
          <div class="d-cell">
            <span>资金费率 (年化)</span>
            <strong>{{ (detail.derivatives.fundingRatePct >= 0 ? '+' : '') + detail.derivatives.fundingRatePct.toFixed(4) }}% ({{ detail.derivatives.fundingAnnualizedPct }}%)</strong>
          </div>
          <div class="d-cell">
            <span>OI 24h 变化</span>
            <strong :class="detail.derivatives.openInterestChange24hPct >= 0 ? 'is-profit' : 'is-loss'">
              {{ detail.derivatives.openInterestChange24hPct >= 0 ? '+' : '' }}{{ detail.derivatives.openInterestChange24hPct }}%
            </strong>
          </div>
          <div class="d-cell">
            <span>全网多空比</span>
            <strong>多 {{ detail.derivatives.longAccountPct }}% / 空 {{ detail.derivatives.shortAccountPct }}%</strong>
          </div>
          <div class="d-cell">
            <span>永续基差</span>
            <strong>{{ (detail.derivatives.basisPct >= 0 ? '+' : '') + detail.derivatives.basisPct }}%</strong>
          </div>
        </div>
        <p class="deriv-summary">{{ detail.derivatives.summary }}</p>

        <div class="news-list">
          <div v-for="n in detail.newsItems" :key="n.id" class="news-item">
            <div class="news-head">
              <span class="news-impact" :class="`imp-${n.impactOnPosition}`">
                {{ n.impactOnPosition === 'favorable' ? '利好持仓' : n.impactOnPosition === 'unfavorable' ? '持仓警惕' : '中性关注' }}
              </span>
              <span class="news-title">{{ n.title }}</span>
            </div>
            <div class="news-note">{{ n.note }}</div>
          </div>
        </div>
      </section>
    </div>

    <!-- 5. 动态盈亏比与止盈止损优化器 -->
    <section class="panel-card">
      <header class="card-head">
        <div>
          <h3>动态盈亏比 & 止盈止损保护优化器（一键下发 OKX 策略单）</h3>
          <p class="card-sub">结合实时 ATR 与量化支撑/阻力结构位测算，点击即可带入参数确认下发</p>
        </div>
      </header>

      <div class="plans-grid">
        <div v-for="plan in detail.protectionPlans" :key="plan.key" class="plan-card" :class="{ 'is-rec': plan.recommended }">
          <div class="plan-top">
            <strong>{{ plan.label }}</strong>
            <span v-if="plan.recommended" class="rec-tag">推荐</span>
          </div>
          <p class="plan-desc">{{ plan.description }}</p>

          <div class="plan-numbers">
            <div>
              <span>建议止损</span>
              <strong class="is-loss">{{ fmtPx(plan.stopLossPrice) }}</strong>
            </div>
            <div>
              <span>目标 TP1 / TP2</span>
              <strong class="is-profit">{{ fmtPx(plan.takeProfit1Price) }} / {{ fmtPx(plan.takeProfit2Price) }}</strong>
            </div>
            <div>
              <span>止损最大风险</span>
              <strong>${{ fmtMoney(plan.maxLossUsd) }} ({{ plan.maxLossPctOfEquity }}% 权益)</strong>
            </div>
            <div>
              <span>动态盈亏比 R:R</span>
              <strong class="is-primary">1 : {{ plan.riskRewardRatio.toFixed(2) }}</strong>
            </div>
          </div>

          <el-button
            size="small"
            :type="plan.recommended ? 'primary' : 'default'"
            :plain="!plan.recommended"
            class="apply-btn"
            @click="$emit('apply-plan', pos, plan)"
          >
            一键应用此 TP/SL 方案
          </el-button>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import type {
  AlignmentStatus,
  AnalyzedPositionItem,
  PositionDetailRes,
  ProtectionPlanOption,
} from '@/api/positionAnalysis'
import PositionOverlayKlineChart from './PositionOverlayKlineChart.vue'

const props = withDefaults(
  defineProps<{
    detail: PositionDetailRes
    aiSuggestedSl?: number | null
    aiSuggestedTps?: number[]
  }>(),
  {
    aiSuggestedSl: null,
    aiSuggestedTps: () => [],
  }
)

const emit = defineEmits<{
  trade: [pos: AnalyzedPositionItem, action: 'add' | 'close']
  'open-tpsl': [pos: AnalyzedPositionItem]
  'apply-plan': [pos: AnalyzedPositionItem, plan: ProtectionPlanOption]
  'go-positions': [pos: AnalyzedPositionItem]
}>()

const router = useRouter()
const pos = computed(() => props.detail.position)

function fmtMoney(val: number): string {
  return Math.abs(val).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function signedUsd(val: number): string {
  return `${val > 0 ? '+' : val < 0 ? '-' : ''}$${fmtMoney(val)}`
}

function fmtPx(val?: number | null): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
}

function alignText(status: AlignmentStatus): string {
  if (status === 'aligned') return '顺势'
  if (status === 'counter') return '逆势'
  return '震荡中性'
}

function thesisStatusLabel(status: 'intact' | 'weakening' | 'invalidated'): string {
  if (status === 'intact') return '开仓逻辑完好'
  if (status === 'weakening') return '逻辑正在走弱'
  return '逻辑已失效'
}

function tagTone(tag: string): string {
  if (tag.includes('未设止损') || tag.includes('强平') || tag.includes('逆') || tag.includes('高杠杆')) return 'is-danger'
  if (tag.includes('保本') || tag.includes('顺势') || tag.includes('正资金费') || tag.includes('完好')) return 'is-good'
  return 'is-warn'
}

function handleCrossJump(cmd: string) {
  if (cmd === 'positions') {
    emit('go-positions', pos.value)
  } else if (cmd === 'deep-research') {
    void router.push({ path: '/deep-research', query: { symbol: pos.value.symbol } })
  } else if (cmd === 'trajectory') {
    void router.push({ path: '/trade-trajectory', query: { accountId: pos.value.accountId, symbol: pos.value.symbol } })
  } else if (cmd === 'assistant') {
    void router.push({ path: '/assistant', query: { symbol: pos.value.symbol } })
  }
}
</script>

<style scoped>
.single-deep-dive {
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-variant-numeric: tabular-nums;
}

.pos-hero-card,
.panel-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 14px 16px;
}

.hero-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 12px;
}

.title-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.sym-title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: #0f172a;
}

.meta-pill {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #475569;
  font-weight: 600;
}

.align-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}
.align-pill.st-aligned { background: #f0fdf4; color: #15803d; }
.align-pill.st-neutral { background: #f1f5f9; color: #475569; }
.align-pill.st-counter { background: #fef2f2; color: #dc2626; }

.risk-tags-row {
  margin-top: 6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.r-tag {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 500;
}
.r-tag.is-danger { background: #fef2f2; color: #dc2626; }
.r-tag.is-good { background: #f0fdf4; color: #15803d; }
.r-tag.is-warn { background: #fffbeb; color: #b45309; }

.hold-text {
  font-size: 11px;
  color: #64748b;
  margin-left: 4px;
}

.hero-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.metrics-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  padding-top: 10px;
  border-top: 1px solid #edf1f7;
}

.m-item {
  background: #f8fafc;
  border-radius: 8px;
  padding: 8px 10px;
}
.m-item span {
  display: block;
  font-size: 11px;
  color: #64748b;
}
.m-item strong {
  display: block;
  margin-top: 3px;
  font-size: 13px;
  color: #0f172a;
}

.two-col-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.card-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}

.card-sub {
  margin: 3px 0 0;
  font-size: 11px;
  color: #64748b;
}

.sub-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}
.sub-badge.is-warn { background: #fffbeb; color: #b45309; }
.sub-badge.is-neutral { background: #f1f5f9; color: #475569; }

.mfe-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.mfe-box {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #eef2f6;
}
.mfe-box.is-mfe { background: #f0fdf4; border-color: #dcfce7; }
.mfe-box.is-mae { background: #fef2f2; border-color: #fee2e2; }

.mfe-lbl {
  display: block;
  font-size: 11px;
  color: #475569;
}
.mfe-box strong {
  display: block;
  margin-top: 4px;
  font-size: 15px;
}
.mfe-meta {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  color: #64748b;
}

.mt-10 { margin-top: 10px; }

.origin-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}
.origin-row {
  display: flex;
  gap: 4px;
  line-height: 1.45;
}
.o-lbl { color: #64748b; flex-shrink: 0; }
.o-val { color: #1e293b; }
.origin-check {
  margin-top: 4px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #334155;
  line-height: 1.45;
}

.tf-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.tf-item {
  padding: 9px 10px;
  border: 1px solid #eef2f6;
  border-radius: 8px;
  background: #fbfdff;
}
.tf-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}
.tf-id {
  display: flex;
  align-items: center;
  gap: 6px;
}
.tf-code {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #0f172a;
  color: #ffffff;
}
.tf-name {
  font-size: 12px;
  font-weight: 600;
  color: #1e293b;
}
.tf-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
  color: #475569;
  margin-bottom: 3px;
}
.tf-impact {
  font-size: 11px;
  color: #64748b;
}

.deriv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.d-cell {
  background: #f8fafc;
  border-radius: 8px;
  padding: 8px 10px;
}
.d-cell span {
  display: block;
  font-size: 11px;
  color: #64748b;
}
.d-cell strong {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: #0f172a;
}

.deriv-summary {
  margin: 8px 0 10px;
  font-size: 12px;
  line-height: 1.45;
  color: #334155;
}

.news-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.news-item {
  padding: 7px 9px;
  border: 1px solid #eef2f6;
  border-radius: 8px;
}
.news-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 2px;
}
.news-impact {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 5px;
  border-radius: 3px;
  flex-shrink: 0;
}
.news-impact.imp-favorable { background: #f0fdf4; color: #15803d; }
.news-impact.imp-unfavorable { background: #fef2f2; color: #dc2626; }
.news-impact.imp-neutral { background: #f1f5f9; color: #475569; }
.news-title {
  font-size: 12px;
  font-weight: 600;
  color: #1e293b;
}
.news-note {
  font-size: 11px;
  color: #64748b;
}

.plans-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
}
.plan-card {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 8px;
  background: #ffffff;
}
.plan-card.is-rec {
  border-color: #93c5fd;
  background: #f8fbff;
}
.plan-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 13px;
  color: #0f172a;
}
.rec-tag {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #2563eb;
  color: #ffffff;
}
.plan-desc {
  margin: 0;
  font-size: 11px;
  color: #64748b;
  line-height: 1.4;
}
.plan-numbers {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  font-size: 11px;
}
.plan-numbers span {
  display: block;
  color: #64748b;
}
.plan-numbers strong {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: #0f172a;
}
.apply-btn {
  width: 100%;
  margin-top: 2px;
}

.is-profit { color: #16a34a !important; }
.is-loss { color: #dc2626 !important; }
.is-primary { color: #2563eb !important; }

@media (max-width: 1100px) {
  .two-col-grid {
    grid-template-columns: 1fr;
  }
  .metrics-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
