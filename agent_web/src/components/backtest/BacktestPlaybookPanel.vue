<template>
  <div class="bt-playbook-panel">
    <!-- 1. CIO 回测效率与省流汇总 -->
    <div v-if="summary" class="summary-strip">
      <div class="stat-box">
        <div class="stat-label">评估 K 线 / LLM 调用</div>
        <div class="stat-value">
          {{ summary.barsEvaluated ?? 0 }} 根 /
          <span class="accent">{{ summary.llmCallsMade ?? 0 }} 次</span>
        </div>
        <div class="stat-sub">零 Token 守望省流 {{ savedRatioText }}</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">作战计划修订版本</div>
        <div class="stat-value">v{{ summary.finalVersion ?? playbooks.length }}</div>
        <div class="stat-sub">共 {{ summary.playbookRevisions ?? playbooks.length }} 版演进</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">自动复盘 / 经验沉淀</div>
        <div class="stat-value">
          {{ summary.postMortemsCount ?? postMortems.length }} 笔 /
          {{ summary.lessonsCount ?? lessons.length }} 条
        </div>
        <div class="stat-sub">平仓对比复盘与纪律提炼</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">最终资金姿态</div>
        <div class="stat-value">
          <el-tag :type="postureTagType(summary.finalCapitalPosture)" size="small">
            {{ postureLabel(summary.finalCapitalPosture) }}
          </el-tag>
        </div>
        <div v-if="summary.finalGoalProgressPct != null" class="stat-sub">
          盈利目标进度 {{ Number(summary.finalGoalProgressPct).toFixed(1) }}%
        </div>
      </div>
    </div>

    <el-tabs v-model="subTab" class="pb-sub-tabs">
      <!-- 计划表版本演进 -->
      <el-tab-pane :label="`作战计划演进 (${playbooks.length})`" name="history">
        <div v-if="playbooks.length" class="stack-list">
          <div v-for="pb in playbooks" :key="pb.playbook_id" class="pb-card">
            <div class="pb-head">
              <div class="pb-head-left">
                <el-tag type="primary" size="small" effect="dark">v{{ pb.version }}</el-tag>
                <el-tag
                  v-if="pb.strategic_view?.bias"
                  :type="pb.strategic_view.bias === 'bullish' ? 'success' : pb.strategic_view.bias === 'bearish' ? 'danger' : 'info'"
                  size="small"
                  effect="light"
                >
                  战略 {{ pb.strategic_view.bias === 'bullish' ? '看多' : pb.strategic_view.bias === 'bearish' ? '看空' : '中性' }}
                </el-tag>
                <el-tag :type="postureTagType(pb.capital_plan.capital_posture)" size="small">
                  {{ postureLabel(pb.capital_plan.capital_posture) }}
                </el-tag>
                <span class="meta">现金留存 {{ pb.capital_plan.cash_reserve_pct.toFixed(0) }}% · 单笔风险 ≤ {{ pb.capital_plan.max_single_trade_risk_pct.toFixed(2) }}%</span>
              </div>
              <span class="meta">{{ formatTime(pb.as_of) }}</span>
            </div>
            <div class="pb-reason">触发原因：{{ pb.trigger_reason }}</div>
            <div class="pb-summary">{{ pb.revision_summary }}</div>
            <div v-if="pb.tactical_view?.summary" class="pb-reason">战术研判：{{ pb.tactical_view.summary }}</div>
            <div v-if="pb.action_plans.length" class="mini-plans">
              <div v-for="plan in pb.action_plans" :key="plan.plan_id" class="mini-plan-row">
                <strong>{{ plan.symbol }}</strong>
                <el-tag :type="plan.direction === 'long' ? 'success' : 'danger'" size="small">
                  {{ plan.direction === 'long' ? '做多' : '做空' }}
                </el-tag>
                <el-tag size="small" type="info">{{ planStatusLabel(plan.status) }}</el-tag>
                <span v-if="plan.resting_order_price && plan.status === 'order_resting'">
                  Maker挂单 {{ plan.resting_order_price }}
                </span>
                <span v-else>入场 {{ plan.entry_zone_low }}-{{ plan.entry_zone_high }}</span>
                <span>SL {{ plan.current_stop_loss || plan.stop_loss_price }}</span>
                <span v-if="plan.tp1_price">TP1 {{ plan.tp1_price }}</span>
                <span v-if="plan.tp2_price">TP2 {{ plan.tp2_price }}</span>
                <span v-if="plan.tp3_price">TP3 {{ plan.tp3_price }}</span>
                <el-tag v-if="plan.scale_in_steps && plan.scale_in_steps.length" size="small" type="warning">
                  滚仓 {{ plan.scale_in_count || 0 }}/{{ plan.scale_in_steps.length }}
                </el-tag>
                <el-tag v-if="plan.breakeven_moved" size="small" type="success">已移保本</el-tag>
              </div>
            </div>
            <div v-else class="meta" style="margin-top: 6px">本版空仓观望，暂无挂单情景。</div>
          </div>
        </div>
        <el-empty v-else description="本次回测未生成作战计划表记录" :image-size="48" />
      </el-tab-pane>

      <!-- 平仓对比复盘 -->
      <el-tab-pane :label="`交易复盘 (${postMortems.length})`" name="postmortems">
        <div v-if="postMortems.length" class="stack-list">
          <div v-for="pm in postMortems" :key="pm.review_id" class="pb-card">
            <div class="pb-head">
              <div class="pb-head-left">
                <strong>{{ pm.symbol }}</strong>
                <el-tag :type="pm.side === 'long' ? 'success' : 'danger'" size="small">
                  {{ pm.side === 'long' ? '多' : '空' }}
                </el-tag>
                <el-tag :type="pm.outcome === 'win' ? 'success' : pm.outcome === 'loss' ? 'danger' : 'info'" size="small">
                  {{ pm.realized_pnl >= 0 ? '+' : '' }}{{ pm.realized_pnl.toFixed(2) }} USDT ({{ pm.return_pct >= 0 ? '+' : '' }}{{ pm.return_pct.toFixed(2) }}%)
                </el-tag>
                <span class="meta">纪律分 {{ pm.discipline_score }}/5 · 持仓 {{ pm.holding_hours }}h</span>
              </div>
              <span class="meta">{{ formatTime(pm.created_at) }}</span>
            </div>
            <div class="pb-summary">{{ pm.summary }}</div>
            <div v-if="pm.improvement_action" class="improve-line">改进动作：{{ pm.improvement_action }}</div>
          </div>
        </div>
        <el-empty v-else description="本次回测尚无平仓复盘记录" :image-size="48" />
      </el-tab-pane>

      <!-- 提炼经验纪律 -->
      <el-tab-pane :label="`提炼纪律 (${lessons.length})`" name="lessons">
        <div v-if="lessons.length" class="stack-list">
          <div v-for="ls in lessons" :key="ls.lesson_id" class="pb-card">
            <div class="pb-head">
              <div class="pb-head-left">
                <el-tag size="small" type="info">{{ ls.category }}</el-tag>
                <strong>{{ ls.title }}</strong>
                <span class="meta">置信度 {{ Math.round(ls.confidence * 100) }}% · 印证 {{ ls.evidence_count }} 次</span>
              </div>
            </div>
            <div class="pb-summary">{{ ls.rule_text }}</div>
          </div>
        </div>
        <el-empty v-else description="本次回测未新增经验纪律" :image-size="48" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { BacktestStatistics } from '@/api/backtest'
import type { CapitalPosture } from '@/api/agents'

const props = defineProps<{
  statistics: BacktestStatistics
}>()

const subTab = ref<'history' | 'postmortems' | 'lessons'>('history')

const summary = computed(() => props.statistics.playbookSummary)
const playbooks = computed(() => props.statistics.playbookHistory ?? [])
const postMortems = computed(() => props.statistics.postMortems ?? [])
const lessons = computed(() => props.statistics.lessonsLearned ?? [])

const savedRatioText = computed(() => {
  const bars = Number(summary.value?.barsEvaluated ?? 0)
  const calls = Number(summary.value?.llmCallsMade ?? 0)
  if (bars <= 0) return '—'
  const pct = Math.max(0, ((bars - calls) / bars) * 100)
  return `${pct.toFixed(1)}%`
})

function postureLabel(p?: CapitalPosture | null): string {
  const map: Record<string, string> = {
    normal_accumulation: '正常累积期',
    defensive_drawdown: '回撤防御期',
    profit_protection: '利润保护期 (≥80%)',
    goal_achieved: '已达标守盈 (≥100%)',
  }
  return p ? (map[p] ?? p) : '-'
}

function postureTagType(p?: CapitalPosture | null): 'success' | 'warning' | 'danger' | 'info' {
  if (p === 'goal_achieved') return 'success'
  if (p === 'profit_protection') return 'warning'
  if (p === 'defensive_drawdown') return 'danger'
  return 'info'
}

function planStatusLabel(s: string): string {
  const map: Record<string, string> = {
    watching: '守望',
    order_resting: 'Maker挂单中',
    paused: '暂停',
    confirming: '终审中',
    in_position: '持仓中',
    tp1_hit: 'TP1已保本',
    completed: '已完成',
    invalidated: '已失效',
    expired: '已过期',
    voided: '已撤销',
  }
  return map[s] ?? s
}

function formatTime(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}
</script>

<style scoped>
.bt-playbook-panel {
  padding: 8px 0;
}
.summary-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.stat-box {
  padding: 12px 14px;
  background: var(--color-bg-elevated);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.stat-label {
  font-size: 12px;
  color: var(--color-text-muted);
  margin-bottom: 4px;
}
.stat-value {
  font-size: 16px;
  font-weight: 600;
  color: var(--color-text-primary);
}
.stat-sub {
  font-size: 12px;
  color: var(--color-text-muted);
  margin-top: 4px;
}
.accent {
  color: var(--color-primary);
}
.stack-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.pb-card {
  padding: 12px 14px;
  background: var(--color-bg-elevated);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.pb-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.pb-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.meta {
  font-size: 12px;
  color: var(--color-text-muted);
}
.pb-reason {
  font-size: 12px;
  color: var(--color-text-muted);
  margin-top: 6px;
}
.pb-summary {
  font-size: 13px;
  color: var(--color-text-secondary);
  margin-top: 6px;
  line-height: 1.5;
}
.mini-plans {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--color-border);
}
.mini-plan-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--color-text-secondary);
}
.improve-line {
  font-size: 12px;
  color: var(--color-primary);
  margin-top: 6px;
}
</style>
