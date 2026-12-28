<template>
  <div class="backtest-terminal-page">
    <!-- 1. 极简单行指挥栏（对齐实盘 AgentMonitor） -->
    <header class="command-bar">
      <div class="command-left">
        <el-button class="back-btn" text @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
          返回
        </el-button>

        <div class="title-block">
          <div class="title-line">
            <h1 class="page-title">{{ backtest?.name || '回测详情' }}</h1>
            <span v-if="backtest" class="status-badge" :class="`status-badge--${isOrphanedRunning ? 'failed' : backtest.status}`">
              <span class="status-dot" />
              {{ isOrphanedRunning ? '进程已中断' : getStatusText(backtest.status) }}
            </span>
            <span v-if="isPlaybookEngine" class="engine-badge">
              CIO Playbook
            </span>
          </div>
          <div v-if="backtest" class="meta-breadcrumb">
            <span>{{ backtest.config.symbols.join(' / ') }}</span>
            <span class="meta-sep">·</span>
            <span>{{ formatIntervalText(backtest.config.interval) }}</span>
            <span class="meta-sep">·</span>
            <span>{{ getExchangeText(backtest.config.exchange) }}</span>
            <span class="meta-sep">·</span>
            <span class="mono">{{ backtest.config.startTime }} ~ {{ backtest.config.endTime }}</span>
            <span class="meta-sep">·</span>
            <span class="mono">初始 {{ formatMoney(backtest.config.initialCapital) }} U</span>
          </div>
        </div>
      </div>

      <div class="command-right">
        <!-- 主视图切换：作战交易台 / CIO 作战室（运行中与完成后全程可用） -->
        <div v-if="backtest && (isPlaybookEngine || hasPlaybookReport)" class="segmented-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            class="seg-btn"
            :class="{ 'is-active': workspaceView === 'desk' }"
            @click="workspaceView = 'desk'"
          >
            <span>作战交易台</span>
            <span class="seg-count">{{ activePositionsForDesk.length }}仓 · {{ liveActiveOrders.length }}单</span>
          </button>
          <button
            type="button"
            role="tab"
            class="seg-btn"
            :class="{ 'is-active': workspaceView === 'warroom' }"
            @click="workspaceView = 'warroom'"
          >
            <span>CIO 作战室</span>
            <span class="seg-count">
              {{ headerPlaybookVersion > 0 ? `v${headerPlaybookVersion}` : '初始化' }} · {{ headerPlansCount }}计划
            </span>
          </button>
        </div>

        <el-button
          v-if="canResumeBacktest"
          type="success"
          :loading="resuming"
          @click="handleResume"
        >
          <el-icon><VideoPlay /></el-icon>
          恢复回测
        </el-button>

        <el-button
          v-if="(backtest?.status === 'running' || backtest?.status === 'pending') && !isOrphanedRunning"
          type="danger"
          plain
          @click="handleStop"
        >
          <el-icon><VideoPause /></el-icon>
          {{ backtest.status === 'pending' ? '取消任务' : '停止回测' }}
        </el-button>

        <template v-if="backtest && !isLivePhase">
          <el-button type="primary" plain :loading="rerunning" @click="handleRerun">
            <el-icon><RefreshRight /></el-icon>
            重新回测
          </el-button>
          <el-button v-if="backtest.status === 'completed'" :loading="exporting" @click="handleExport">
            <el-icon><Download /></el-icon>
            导出 CSV
          </el-button>
        </template>
      </div>
    </header>

    <div v-loading="loading" class="detail-body">
      <!-- 后端重启导致的运行中孤儿任务提示条 -->
      <div v-if="backtest && isOrphanedRunning" class="interrupt-alert is-orphaned">
        <el-icon class="interrupt-icon"><CircleClose /></el-icon>
        <div class="interrupt-copy">
          <strong>回测进程已中断（后端已重启）</strong>
          <span>
            {{
              hasCheckpoint
                ? `已保留第 ${checkpointStep ?? runningDetail.currentStep ?? 0} 步断点快照，点击「恢复回测」可原地无缝续跑。`
                : '当前后端进程中已无该任务协程，点击「恢复回测」可重新拉起执行。'
            }}
          </span>
        </div>
        <el-button size="small" type="success" :loading="resuming" @click="handleResume">
          <el-icon><VideoPlay /></el-icon>
          恢复回测
        </el-button>
      </div>

      <!-- 失败/取消提示条（不遮挡历史记录与战报） -->
      <div
        v-if="backtest && (backtest.status === 'failed' || backtest.status === 'cancelled')"
        class="interrupt-alert"
        :class="backtest.status === 'failed' ? 'is-failed' : 'is-cancelled'"
      >
        <el-icon class="interrupt-icon"><CircleClose /></el-icon>
        <div class="interrupt-copy">
          <strong>{{ backtest.status === 'cancelled' ? '回测已取消' : '回测执行失败' }}</strong>
          <span>
            {{ backtest.errorMessage || '任务在完成前中断，下方保留了中断前的执行记录与计划快照。' }}
            <template v-if="hasCheckpoint">
              （已保存第 {{ checkpointStep ?? runningDetail.currentStep ?? 0 }} 步断点，可直接续跑）
            </template>
          </span>
        </div>
        <el-button size="small" type="success" :loading="resuming" @click="handleResume">
          <el-icon><VideoPlay /></el-icon>
          恢复回测
        </el-button>
        <el-button size="small" type="primary" plain :loading="rerunning" @click="handleRerun">
          重新回测
        </el-button>
      </div>

      <template v-if="backtest">
        <!-- 2. 极简 4 格核心 KPI 遥测条（对齐实盘 AgentMonitor） -->
        <section class="telemetry-strip">
          <!-- 格 1：总权益与收益率 -->
          <div class="tele-cell">
            <div class="tele-label">
              <span>{{ isLivePhase ? '当前权益 / 现金' : '最终权益 / 收益' }}</span>
              <span class="tele-pct" :class="displayReturnPct >= 0 ? 'text-profit' : 'text-loss'">
                {{ displayReturnPct >= 0 ? '+' : '' }}{{ displayReturnPct.toFixed(2) }}%
              </span>
            </div>
            <div class="tele-main mono">
              <span class="tele-val">{{ formatMoney(displayEquity) }}</span>
              <span class="tele-slash">/</span>
              <span class="tele-sub-val">{{ formatMoney(displayBalance) }}</span>
              <span class="tele-unit">U</span>
            </div>
            <div class="tele-foot mono">
              初始 {{ formatMoney(backtest.config.initialCapital) }} U
              <span class="tele-dot">·</span>
              浮盈
              <span :class="displayUnrealizedPnl >= 0 ? 'text-profit' : 'text-loss'">
                {{ displayUnrealizedPnl >= 0 ? '+' : '' }}{{ formatMoney(displayUnrealizedPnl) }} U
              </span>
            </div>
          </div>

          <!-- 格 2：目标进度 & 资金姿态（Playbook）或 风险表现（Rule） -->
          <div
            class="tele-cell"
            :class="{ 'is-clickable': isPlaybookEngine || hasPlaybookReport }"
            @click="(isPlaybookEngine || hasPlaybookReport) && (workspaceView = 'warroom')"
          >
            <template v-if="isPlaybookEngine || hasPlaybookReport">
              <div class="tele-label">
                <span>目标进度 · {{ postureLabel(displayCapitalPosture) }}</span>
                <span class="tele-pct">{{ displayGoalProgressPct.toFixed(1) }}%</span>
              </div>
              <div class="tele-progress-wrap">
                <div class="tele-progress-track">
                  <div
                    class="tele-progress-fill"
                    :style="{ width: `${Math.max(2, Math.min(100, displayGoalProgressPct))}%` }"
                  />
                </div>
              </div>
              <div class="tele-foot mono">
                <span :class="displayProfitUsdt >= 0 ? 'text-profit' : 'text-loss'">
                  {{ displayProfitUsdt >= 0 ? '+' : '' }}{{ formatMoney(displayProfitUsdt) }}
                </span>
                / {{ formatMoney(displayTargetProfitUsdt) }} U
                <span class="tele-dot">·</span>
                最大回撤 {{ displayMaxDrawdown.toFixed(2) }}%
              </div>
            </template>
            <template v-else>
              <div class="tele-label">
                <span>风险控制</span>
              </div>
              <div class="tele-main mono">
                <span class="tele-val text-loss">{{ displayMaxDrawdown.toFixed(2) }}%</span>
                <span class="tele-unit">最大回撤</span>
              </div>
              <div class="tele-foot mono">
                夏普 {{ currentStatistics?.sharpeRatio != null ? Number(currentStatistics.sharpeRatio).toFixed(2) : '-' }}
                <span class="tele-dot">·</span>
                盈亏比 {{ currentStatistics?.profitFactor != null ? Number(currentStatistics.profitFactor).toFixed(2) : '-' }}
              </div>
            </template>
          </div>

          <!-- 格 3：CIO 零 Token 守望效率 / 执行模式 -->
          <div class="tele-cell">
            <template v-if="isPlaybookEngine || hasPlaybookReport">
              <div class="tele-label">
                <span>CIO 引擎效率</span>
                <span class="tele-tag">
                  {{ displayExecutionStyle === 'maker_pullback' ? 'Maker回抽' : '市价执行' }}
                </span>
              </div>
              <div class="tele-main mono">
                <span class="tele-val">{{ displayLlmCalls }}</span>
                <span class="tele-unit">LLM</span>
                <span class="tele-slash">/</span>
                <span class="tele-sub-val">{{ displayBarsEvaluated }}</span>
                <span class="tele-unit">根</span>
              </div>
              <div class="tele-foot mono">
                省流 <b class="text-profit">{{ displaySavedRatioPct.toFixed(1) }}%</b>
                <span class="tele-dot">·</span>
                修订 {{ displayRevisions }} 版 · 复盘 {{ displayPostMortemsCount }} 笔
              </div>
            </template>
            <template v-else>
              <div class="tele-label"><span>交易成本与滑点</span></div>
              <div class="tele-main mono">
                <span class="tele-val">{{ formatMoney(displayTotalCosts) }}</span>
                <span class="tele-unit">U</span>
              </div>
              <div class="tele-foot mono">
                Maker {{ backtest.config.makerFee }}% / Taker {{ backtest.config.takerFee }}%
              </div>
            </template>
          </div>

          <!-- 格 4：回测进度（运行中）或 战绩胜率（完成后） -->
          <div class="tele-cell">
            <template v-if="isLivePhase">
              <div class="tele-label">
                <span>回测进度</span>
                <span class="tele-pct mono">{{ progress }}%</span>
              </div>
              <div class="tele-progress-wrap">
                <div class="tele-progress-track">
                  <div class="tele-progress-fill is-live" :style="{ width: `${Math.max(2, Math.min(100, progress))}%` }" />
                </div>
              </div>
              <div class="tele-foot mono">
                <template v-if="runningDetail.totalSteps">
                  步进 {{ runningDetail.currentStep ?? 0 }}/{{ runningDetail.totalSteps }}
                  <span class="tele-dot">·</span>
                </template>
                <span>{{ formatSimShortTime(runningDetail.currentTime) || progressMessage || '排队中' }}</span>
              </div>
            </template>
            <template v-else>
              <div class="tele-label">
                <span>回测战绩</span>
                <span class="tele-pct mono">胜率 {{ (currentStatistics?.winRate ?? 0).toFixed(1) }}%</span>
              </div>
              <div class="tele-main mono">
                <span class="tele-val">{{ currentStatistics?.closedTrades ?? 0 }}</span>
                <span class="tele-unit">已平仓</span>
                <span class="tele-slash">/</span>
                <span class="tele-sub-val">{{ reportTradesTotal }}</span>
                <span class="tele-unit">成交</span>
              </div>
              <div class="tele-foot mono">
                盈 {{ currentStatistics?.winTrades ?? 0 }} / 亏 {{ currentStatistics?.lossTrades ?? 0 }}
                <span class="tele-dot">·</span>
                夏普 {{ currentStatistics?.sharpeRatio != null ? Number(currentStatistics.sharpeRatio).toFixed(2) : '-' }}
              </div>
            </template>
          </div>
        </section>

        <!-- 3A. 视图一：作战交易台（左：专业 K 线 / 收益曲线 ｜ 右：CIO 指挥舱 ｜ 下：持仓/委托/成交/绩效/配置） -->
        <div v-show="workspaceView === 'desk'" class="desk-workspace">
          <div class="cockpit-grid">
            <!-- 左主区：K 线与收益曲线切换 -->
            <div class="cockpit-chart-col surface-card">
              <div class="chart-stage-bar">
                <div class="chart-mode-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    class="cm-btn"
                    :class="{ 'is-active': deskChartTab === 'market' }"
                    @click="deskChartTab = 'market'"
                  >
                    标的 K 线
                  </button>
                  <button
                    type="button"
                    role="tab"
                    class="cm-btn"
                    :class="{ 'is-active': deskChartTab === 'equity' }"
                    @click="deskChartTab = 'equity'"
                  >
                    收益与回撤曲线
                  </button>
                </div>

                <div class="chart-stage-actions">
                  <el-select
                    v-if="deskChartTab === 'market' && (backtest.config.symbols?.length ?? 0) > 1"
                    v-model="selectedKlineSymbol"
                    size="small"
                    class="symbol-select"
                  >
                    <el-option
                      v-for="sym in backtest.config.symbols"
                      :key="sym"
                      :label="positionSymbolLabel(sym)"
                      :value="sym"
                    />
                  </el-select>
                  <el-checkbox
                    v-if="deskChartTab === 'market' && isLivePhase"
                    v-model="showFutureKlines"
                    class="future-toggle"
                    title="仅影响图表展示，不会把未来行情传给交易决策"
                  >
                    显示未来K线
                  </el-checkbox>
                </div>
              </div>

              <div v-show="deskChartTab === 'market'" class="chart-pane-body">
                <BacktestKlineChart
                  v-if="selectedKlineSymbol"
                  ref="klineRef"
                  :backtest-id="backtest.id"
                  :symbol="selectedKlineSymbol"
                  :interval="backtest.config.interval"
                  :start-time="backtest.config.startTime"
                  :end-time="backtest.config.endTime"
                  :trades="klineTrades"
                  :positions="activePositionsForDesk"
                  :active-orders="isLivePhase ? liveActiveOrders : []"
                  :playbook="isLivePhase ? livePlaybook : (completedLatestPlaybook ?? livePlaybook)"
                  :current-time="isLivePhase ? (runningDetail.currentTime || backtest.config.startTime) : undefined"
                  :show-future-klines="isLivePhase ? showFutureKlines : true"
                  :focus-time="klineFocusTime"
                  :focus-decision="klineFocusDecision"
                  :compact="true"
                  @trade-click="handleTradeClick"
                />
              </div>

              <div v-show="deskChartTab === 'equity'" class="chart-pane-body">
                <div v-if="currentEquityCurve.length > 0" class="equity-fill">
                  <EquityCurveChart
                    title="权益与回撤曲线"
                    :equity-curve="currentEquityCurve"
                    :benchmark-curve="currentBenchmarkCurve"
                    :drawdown-curve="currentDrawdownCurve"
                    :initial-capital="backtest.config.initialCapital || 0"
                    :show-benchmark="currentBenchmarkCurve.length > 0"
                    :show-drawdown="currentDrawdownCurve.length > 0"
                  />
                </div>
                <div v-else class="pane-empty">
                  <el-icon class="empty-icon"><TrendCharts /></el-icon>
                  <span>等待权益曲线数据生成...</span>
                </div>
              </div>
            </div>

            <!-- 右战术指挥舱：行动计划 / 决策中心 / 引擎事件流 -->
            <div class="cockpit-side-col">
              <BacktestTacticalDock
                :backtest-id="backtest.id"
                :is-playbook-engine="isPlaybookEngine || hasPlaybookReport"
                :is-live-phase="isLivePhase"
                :selected-symbol="selectedKlineSymbol"
                :live-playbook="livePlaybook"
                :completed-playbook="completedLatestPlaybook"
                :completed-post-mortems="backtest.result?.statistics?.postMortems ?? []"
                :decisions="currentDecisionLog"
                :decision-total="currentDecisionTotal"
                :decision-page="remoteDecisionsPage"
                :decision-page-size="remoteDecisionsPageSize"
                :truncated-hint="liveDecisionTruncatedHint"
                :active-orders="liveActiveOrders"
                @open-warroom="workspaceView = 'warroom'"
                @focus-symbol="onSelectSymbol"
                @focus-decision="handleFocusDecision"
                @decision-page-change="onDecisionsPageChange"
              />
            </div>
          </div>

          <!-- 底部全宽执行与账本区（对齐实盘 AgentMonitor） -->
          <section class="surface-card bottom-ledger-dock">
            <el-tabs v-model="ledgerTab" class="clean-tabs" @tab-change="onLedgerTabChange">
              <el-tab-pane name="positions">
                <template #label>
                  <span class="tab-label-wrap">
                    持仓与委托
                    <span class="tab-badge" :class="{ 'is-accent': activePositionsForDesk.length + liveActiveOrders.length > 0 }">
                      {{ activePositionsForDesk.length }}仓 / {{ liveActiveOrders.length }}单
                    </span>
                  </span>
                </template>
                <LiveTradeManagerPanel
                  :positions="activePositionsForDesk"
                  :orders="isLivePhase ? liveActiveOrders : []"
                  :balance="displayBalance"
                  :equity="displayEquity"
                  :active-symbol="selectedKlineSymbol"
                  :current-time="runningDetail.currentTime || backtest.config.endTime"
                  @select-symbol="onSelectPosition"
                />
              </el-tab-pane>

              <el-tab-pane name="trades">
                <template #label>
                  <span class="tab-label-wrap">
                    成交记录
                    <span class="tab-badge">{{ reportTradesTotal }}</span>
                  </span>
                </template>
                <TradeLogTable
                  :trades="reportTrades"
                  :total="useRemoteTrades ? remoteTradesTotal : undefined"
                  :remote="useRemoteTrades"
                  @page-change="onRemoteTradesPage"
                  @select="handleTradeClick"
                />
              </el-tab-pane>

              <el-tab-pane v-if="currentStatistics" name="metrics">
                <template #label>
                  <span class="tab-label-wrap">完整绩效指标</span>
                </template>
                <div class="ledger-pad">
                  <BacktestSummaryCard
                    :statistics="currentStatistics"
                    :execution-count="reportTradesTotal"
                  />
                  <div
                    v-if="currentStatistics.symbolPrices && Object.keys(currentStatistics.symbolPrices).length"
                    class="symbol-prices-box"
                  >
                    <h4 class="sub-box-title">回测区间标的价格变化</h4>
                    <el-table :data="symbolPriceRows(currentStatistics)" size="small" border>
                      <el-table-column prop="symbol" label="交易对" min-width="110" />
                      <el-table-column label="起始价" min-width="120" align="right">
                        <template #default="{ row }">
                          <span class="mono">{{ formatPrice(row.startPrice) }}</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="结束价" min-width="120" align="right">
                        <template #default="{ row }">
                          <span class="mono">{{ formatPrice(row.endPrice) }}</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="涨跌幅" min-width="110" align="right">
                        <template #default="{ row }">
                          <span class="mono" :class="row.changePercent >= 0 ? 'text-profit' : 'text-loss'">
                            {{ row.changePercent >= 0 ? '+' : '' }}{{ row.changePercent.toFixed(2) }}%
                          </span>
                        </template>
                      </el-table-column>
                    </el-table>
                  </div>
                </div>
              </el-tab-pane>

              <el-tab-pane name="config">
                <template #label>
                  <span class="tab-label-wrap">策略与回测配置</span>
                </template>
                <div class="config-cards-grid">
                  <div class="cfg-card is-clickable" @click="goToAgent(backtest.config.agentId)">
                    <span class="cfg-label">关联 Agent</span>
                    <strong class="cfg-val">{{ backtest.config.agentName || '-' }}</strong>
                    <span class="cfg-hint">点击查看 Agent →</span>
                  </div>
                  <div class="cfg-card">
                    <span class="cfg-label">回测区间与周期</span>
                    <strong class="cfg-val mono">{{ backtest.config.startTime }} ~ {{ backtest.config.endTime }}</strong>
                    <span class="cfg-hint">{{ formatIntervalText(backtest.config.interval) }} · {{ getExchangeText(backtest.config.exchange) }}</span>
                  </div>
                  <div class="cfg-card">
                    <span class="cfg-label">初始资金与费率</span>
                    <strong class="cfg-val mono">{{ formatMoney(backtest.config.initialCapital) }} USDT</strong>
                    <span class="cfg-hint mono">
                      Maker {{ backtest.config.makerFee }}% / Taker {{ backtest.config.takerFee }}% · 滑点 {{ backtest.config.slippage }}%
                    </span>
                  </div>
                  <div class="cfg-card">
                    <span class="cfg-label">引擎与执行参数</span>
                    <strong class="cfg-val">
                      {{ isPlaybookEngine ? 'CIO Playbook 计划驱动' : '传统规则/单步模式' }}
                    </strong>
                    <span class="cfg-hint">
                      {{
                        backtest.config.strategyConfig?.traderConfig?.postConfirmOrderStyle === 'maker_pullback'
                          ? '确认后 Maker 回抽限价 (Post-Only)'
                          : '确认后市价执行'
                      }}
                      · 创建于 {{ formatDateTime(backtest.createdAt) }}
                    </span>
                  </div>
                </div>
              </el-tab-pane>
            </el-tabs>
          </section>
        </div>

        <!-- 3B. 视图二：CIO 作战室（运行中实时战略/战术/计划/事件/复盘；完成后完整版本演进战报） -->
        <div v-show="workspaceView === 'warroom'" class="warroom-workspace">
          <BacktestWarRoomPanel
            :live-playbook="livePlaybook"
            :completed-statistics="backtest.result?.statistics ?? null"
            @focus-symbol-on-desk="handleFocusSymbolFromWarRoom"
          />
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ArrowLeft,
  VideoPause,
  VideoPlay,
  Download,
  RefreshRight,
  CircleClose,
  TrendCharts,
} from '@element-plus/icons-vue'
import BacktestSummaryCard from '@/components/backtest/BacktestSummaryCard.vue'
import EquityCurveChart from '@/components/backtest/EquityCurveChart.vue'
import BacktestKlineChart from '@/components/backtest/BacktestKlineChart.vue'
import TradeLogTable from '@/components/backtest/TradeLogTable.vue'
import LiveTradeManagerPanel from '@/components/backtest/LiveTradeManagerPanel.vue'
import BacktestTacticalDock from '@/components/backtest/BacktestTacticalDock.vue'
import BacktestWarRoomPanel from '@/components/backtest/BacktestWarRoomPanel.vue'
import {
  backtestApi,
  type BacktestTask,
  type BacktestStatus,
  type BacktestRunningProgress,
  type BacktestTradeRecord,
  type BacktestLivePreviewPayload,
  type BacktestStatistics,
  type TimeSeriesPoint,
  type BacktestDecisionRecord,
  type LiveOpenPosition,
  type BacktestActiveOrder,
  type BacktestLivePlaybookPreview,
} from '@/api/backtest'
import type { ExchangeCode, TradingPlaybook } from '@/api/agents'

const router = useRouter()
const route = useRoute()

const loading = ref(false)
const exporting = ref(false)
const rerunning = ref(false)
const resuming = ref(false)
const backtest = ref<BacktestTask | null>(null)
const workerAlive = ref<boolean | undefined>(undefined)
const hasCheckpoint = ref(false)
const checkpointStep = ref<number | null>(null)
const progress = ref(0)
const progressMessage = ref('')
const runningDetail = ref<BacktestRunningProgress>({})
const livePreviewPayload = ref<BacktestLivePreviewPayload | null>(null)

const workspaceView = ref<'desk' | 'warroom'>('desk')
const deskChartTab = ref<'market' | 'equity'>('market')
const ledgerTab = ref<'positions' | 'trades' | 'metrics' | 'config'>('positions')
const selectedKlineSymbol = ref('')
const showFutureKlines = ref(false)
const klineFocusTime = ref<string | null>(null)
const klineFocusDecision = ref<BacktestDecisionRecord | null>(null)
const klineRef = ref<{ zoomToCurrentTime: () => void; resize?: () => void } | null>(null)

/** 服务端分页数据 */
const remoteTrades = ref<BacktestTradeRecord[]>([])
const remoteTradesTotal = ref(0)
const remoteDecisions = ref<BacktestDecisionRecord[]>([])
const remoteDecisionsTotal = ref(0)
const remoteEquityCurve = ref<TimeSeriesPoint[]>([])
const remoteDrawdownCurve = ref<TimeSeriesPoint[]>([])
const remoteBenchmarkCurve = ref<TimeSeriesPoint[]>([])
const remoteTradesLoaded = ref(false)
const remoteDecisionsLoaded = ref(false)
const remoteTradesPage = ref(1)
const remoteTradesPageSize = ref(20)
const remoteDecisionsPage = ref(1)
const remoteDecisionsPageSize = ref(10)
let remoteDecisionsRequestSeq = 0

const isLivePhase = computed(
  () => backtest.value?.status === 'pending' || backtest.value?.status === 'running',
)
const isOrphanedRunning = computed(
  () => isLivePhase.value && workerAlive.value === false,
)
const canResumeBacktest = computed(
  () => Boolean(backtest.value && backtest.value.status !== 'completed' && (!isLivePhase.value || isOrphanedRunning.value)),
)
const isInterruptedPhase = computed(
  () => backtest.value?.status === 'failed' || backtest.value?.status === 'cancelled',
)

const useRemoteTrades = computed(() => {
  if (isLivePhase.value) return true
  const embedded = backtest.value?.result?.trades?.length ?? 0
  const hinted = backtest.value?.result?.statistics?.totalTrades ?? 0
  return embedded === 0 && (hinted > 0 || remoteTradesTotal.value > 0)
})

const reportTrades = computed((): BacktestTradeRecord[] => {
  if (useRemoteTrades.value && remoteTradesLoaded.value) return remoteTrades.value
  if (isLivePhase.value) return livePreviewPayload.value?.trades ?? remoteTrades.value
  return backtest.value?.result?.trades ?? remoteTrades.value
})

const reportTradesTotal = computed(() => {
  if (remoteTradesLoaded.value) return remoteTradesTotal.value
  if (isLivePhase.value) return livePreviewPayload.value?.trades?.length ?? 0
  return backtest.value?.result?.trades?.length ?? backtest.value?.result?.statistics?.totalTrades ?? 0
})

const currentStatistics = computed((): BacktestStatistics | null => {
  if (isLivePhase.value) {
    const s = livePreviewPayload.value?.statistics
    if (!s) return null
    return { ...defaultLiveStatistics(backtest.value?.config.initialCapital ?? 0), ...s }
  }
  const finished = backtest.value?.result?.statistics
  if (finished) return finished
  if (isInterruptedPhase.value && livePreviewPayload.value?.statistics) {
    return {
      ...defaultLiveStatistics(backtest.value?.config.initialCapital ?? 0),
      ...livePreviewPayload.value.statistics,
    }
  }
  return null
})

const currentEquityCurve = computed((): TimeSeriesPoint[] => {
  if (isLivePhase.value) return livePreviewPayload.value?.equityCurve ?? []
  if (remoteEquityCurve.value.length) return remoteEquityCurve.value
  return backtest.value?.result?.equityCurve ?? livePreviewPayload.value?.equityCurve ?? []
})

const currentBenchmarkCurve = computed((): TimeSeriesPoint[] => {
  if (isLivePhase.value) return livePreviewPayload.value?.benchmarkCurve ?? []
  if (remoteBenchmarkCurve.value.length) return remoteBenchmarkCurve.value
  return backtest.value?.result?.benchmarkCurve ?? livePreviewPayload.value?.benchmarkCurve ?? []
})

const currentDrawdownCurve = computed((): TimeSeriesPoint[] => {
  if (isLivePhase.value) return livePreviewPayload.value?.drawdownCurve ?? []
  if (remoteDrawdownCurve.value.length) return remoteDrawdownCurve.value
  return backtest.value?.result?.drawdownCurve ?? livePreviewPayload.value?.drawdownCurve ?? []
})

const currentDecisionLog = computed((): BacktestDecisionRecord[] => {
  if (remoteDecisionsLoaded.value) return remoteDecisions.value
  if (isLivePhase.value) return livePreviewPayload.value?.decisionLog ?? []
  return backtest.value?.result?.decisionLog ?? livePreviewPayload.value?.decisionLog ?? []
})

const currentDecisionTotal = computed(() => {
  if (remoteDecisionsLoaded.value) return remoteDecisionsTotal.value
  return livePreviewPayload.value?.decisionLogTotal ?? currentDecisionLog.value.length
})

const liveDecisionTruncatedHint = computed(() => {
  if (remoteDecisionsLoaded.value) return ''
  const lp = livePreviewPayload.value
  if (!lp?.decisionLogTruncated || !lp.decisionLogTotal) return ''
  return `运行中仅同步最近 ${lp.decisionLog?.length ?? 0} 条，共 ${lp.decisionLogTotal} 条`
})

const klineTrades = computed((): BacktestTradeRecord[] => {
  const sym = selectedKlineSymbol.value
  if (!sym) return []
  const norm = sym.replace(/[-_/]/g, '').toUpperCase()
  const pool = isLivePhase.value
    ? (livePreviewPayload.value?.trades?.length ? livePreviewPayload.value.trades : remoteTrades.value)
    : reportTrades.value
  return pool.filter((t) => t.symbol.replace(/[-_/]/g, '').toUpperCase() === norm)
})

const isPlaybookEngine = computed(() => {
  if (livePreviewPayload.value?.playbook?.enabled) return true
  if (backtest.value?.result?.statistics?.playbookSummary?.enabled) return true
  const cfg = backtest.value?.config?.strategyConfig
  return Boolean(cfg?.decisionMode === 'trader' && cfg?.traderConfig?.usePlaybook !== false)
})

const livePlaybook = computed((): BacktestLivePlaybookPreview | null => {
  const fromPayload = livePreviewPayload.value?.playbook
  if (fromPayload && fromPayload.enabled) return fromPayload
  if (!isPlaybookEngine.value || !isLivePhase.value) return null
  const tCfg = backtest.value?.config?.strategyConfig?.traderConfig
  return {
    enabled: true,
    barsEvaluated: 0,
    llmCallsMade: 0,
    savedRatioPct: 0,
    playbookRevisions: 0,
    version: 0,
    postConfirmOrderStyle: tCfg?.postConfirmOrderStyle ?? 'maker_pullback',
    tacticalSummary: '正在等待 CIO 引擎启动并生成首版作战计划表...',
    actionPlans: [],
    recentPostMortems: [],
    recentEvents: [],
  }
})

const completedLatestPlaybook = computed((): TradingPlaybook | null => {
  const hist = backtest.value?.result?.statistics?.playbookHistory
  if (Array.isArray(hist) && hist.length > 0) {
    return hist[hist.length - 1] ?? null
  }
  return null
})

const hasPlaybookReport = computed(() => {
  const stats = backtest.value?.result?.statistics
  if (!stats) return false
  return Boolean(
    stats.playbookSummary?.enabled ||
      (stats.playbookHistory && stats.playbookHistory.length > 0) ||
      (stats.postMortems && stats.postMortems.length > 0),
  )
})

const liveOpenPositions = computed((): LiveOpenPosition[] => {
  const fromRoot = livePreviewPayload.value?.openPositions
  if (Array.isArray(fromRoot)) return fromRoot
  const fromStats = livePreviewPayload.value?.statistics?.openPositions
  if (!Array.isArray(fromStats)) return []
  return fromStats.map((p) => ({
    symbol: p.symbol,
    side: p.side,
    quantity: p.quantity,
    entryPrice: p.entryPrice,
    leverage: p.leverage,
    marginUsed: p.marginUsed,
    currentPrice: (p as LiveOpenPosition).currentPrice ?? p.endPrice,
    endPrice: p.endPrice,
    unrealizedPnl: p.unrealizedPnl,
    unrealizedPnlPercent: (p as LiveOpenPosition).unrealizedPnlPercent,
    roiPercent: (p as LiveOpenPosition).roiPercent,
    entryTime: (p as LiveOpenPosition).entryTime,
    notional: (p as LiveOpenPosition).notional,
    tradePlan: (p as LiveOpenPosition).tradePlan,
  }))
})

const completedOpenPositions = computed((): LiveOpenPosition[] => {
  const rows = backtest.value?.result?.statistics?.openPositions
  if (!Array.isArray(rows)) return []
  return rows.map((p) => ({
    symbol: p.symbol,
    side: p.side,
    quantity: p.quantity,
    entryPrice: p.entryPrice,
    currentPrice: p.endPrice,
    endPrice: p.endPrice,
    unrealizedPnl: p.unrealizedPnl,
    leverage: p.leverage,
    marginUsed: p.marginUsed,
  }))
})

const activePositionsForDesk = computed((): LiveOpenPosition[] =>
  isLivePhase.value ? liveOpenPositions.value : completedOpenPositions.value,
)

const liveActiveOrders = computed((): BacktestActiveOrder[] => {
  const rows = livePreviewPayload.value?.activeOrders
  return Array.isArray(rows) ? rows : []
})

// ==================== 遥测条统一衍生指标 ====================

const displayBalance = computed(() => {
  if (isLivePhase.value) {
    const lp = livePreviewPayload.value
    if (lp?.balance != null) return lp.balance
    return lp?.statistics?.balanceAtEnd ?? backtest.value?.config.initialCapital ?? 0
  }
  return currentStatistics.value?.balanceAtEnd ?? currentStatistics.value?.finalCapital ?? backtest.value?.config.initialCapital ?? 0
})

const displayEquity = computed(() => {
  if (isLivePhase.value) {
    const lp = livePreviewPayload.value
    if (lp?.equity != null) return lp.equity
    return lp?.statistics?.finalCapital ?? displayBalance.value
  }
  return currentStatistics.value?.finalCapital ?? displayBalance.value
})

const displayReturnPct = computed(() => {
  const ic = backtest.value?.config.initialCapital ?? 0
  if (currentStatistics.value?.totalReturn != null) return currentStatistics.value.totalReturn
  if (!ic) return 0
  return ((displayEquity.value - ic) / ic) * 100
})

const displayUnrealizedPnl = computed(() => {
  if (currentStatistics.value?.unrealizedPnlTotal != null) {
    return currentStatistics.value.unrealizedPnlTotal
  }
  return activePositionsForDesk.value.reduce((acc, p) => acc + (Number(p.unrealizedPnl) || 0), 0)
})

const displayMaxDrawdown = computed(() => {
  if (currentStatistics.value?.maxDrawdown != null) return currentStatistics.value.maxDrawdown
  return livePlaybook.value?.drawdownPct ?? 0
})

const displayProfitUsdt = computed(() => {
  if (livePlaybook.value?.currentProfitUsdt != null) return livePlaybook.value.currentProfitUsdt
  if (completedLatestPlaybook.value?.capital_plan?.current_profit_usdt != null) {
    return completedLatestPlaybook.value.capital_plan.current_profit_usdt
  }
  const ic = backtest.value?.config.initialCapital ?? 0
  return displayEquity.value - ic
})

const displayTargetProfitUsdt = computed(() => {
  if (livePlaybook.value?.targetProfitUsdt != null && livePlaybook.value.targetProfitUsdt > 0) {
    return livePlaybook.value.targetProfitUsdt
  }
  if (completedLatestPlaybook.value?.capital_plan?.target_profit_usdt) {
    return completedLatestPlaybook.value.capital_plan.target_profit_usdt
  }
  const ic = backtest.value?.config.initialCapital ?? 0
  const tp = backtest.value?.config.strategyConfig?.targetProfit
  if (tp?.value) {
    return tp.type === 'fixed' ? Number(tp.value) : (ic * Number(tp.value)) / 100
  }
  return ic * 0.2
})

const displayGoalProgressPct = computed(() => {
  if (livePlaybook.value?.goalProgressPct != null) return livePlaybook.value.goalProgressPct
  const finalPct = backtest.value?.result?.statistics?.playbookSummary?.finalGoalProgressPct
  if (finalPct != null) return finalPct
  const target = displayTargetProfitUsdt.value
  if (target <= 0) return 0
  return Math.max(0, (displayProfitUsdt.value / target) * 100)
})

const displayCapitalPosture = computed(() => {
  return (
    livePlaybook.value?.capitalPosture ||
    backtest.value?.result?.statistics?.playbookSummary?.finalCapitalPosture ||
    completedLatestPlaybook.value?.capital_plan?.capital_posture ||
    'normal_accumulation'
  )
})

const displayBarsEvaluated = computed(() => {
  if (livePlaybook.value && livePlaybook.value.barsEvaluated > 0) return livePlaybook.value.barsEvaluated
  return backtest.value?.result?.statistics?.playbookSummary?.barsEvaluated ?? 0
})

const displayLlmCalls = computed(() => {
  if (livePlaybook.value && livePlaybook.value.llmCallsMade > 0) return livePlaybook.value.llmCallsMade
  return backtest.value?.result?.statistics?.playbookSummary?.llmCallsMade ?? 0
})

const displaySavedRatioPct = computed(() => {
  if (livePlaybook.value && livePlaybook.value.barsEvaluated > 0) return livePlaybook.value.savedRatioPct
  const bars = displayBarsEvaluated.value
  const calls = displayLlmCalls.value
  if (bars <= 0) return 0
  return Math.max(0, ((bars - calls) / bars) * 100)
})

const displayRevisions = computed(() => {
  if (livePlaybook.value && livePlaybook.value.playbookRevisions > 0) return livePlaybook.value.playbookRevisions
  return backtest.value?.result?.statistics?.playbookSummary?.playbookRevisions ?? 0
})

const displayPostMortemsCount = computed(() => {
  if (livePlaybook.value?.postMortemsCount) return livePlaybook.value.postMortemsCount
  return (
    backtest.value?.result?.statistics?.playbookSummary?.postMortemsCount ??
    backtest.value?.result?.statistics?.postMortems?.length ??
    0
  )
})

const displayExecutionStyle = computed(() => {
  return (
    livePlaybook.value?.postConfirmOrderStyle ||
    backtest.value?.config.strategyConfig?.traderConfig?.postConfirmOrderStyle ||
    'maker_pullback'
  )
})

const displayTotalCosts = computed(() => {
  const s = currentStatistics.value as (BacktestStatistics & { totalTradingCosts?: number }) | null
  return Number(s?.totalTradingCosts ?? 0)
})

const headerPlaybookVersion = computed(() => {
  if (livePlaybook.value && livePlaybook.value.version > 0) return livePlaybook.value.version
  if (completedLatestPlaybook.value) return completedLatestPlaybook.value.version
  return backtest.value?.result?.statistics?.playbookSummary?.finalVersion ?? 0
})

const headerPlansCount = computed(() => {
  if (livePlaybook.value?.actionPlans?.length) return livePlaybook.value.actionPlans.length
  return completedLatestPlaybook.value?.action_plans?.length ?? 0
})

watch(
  () => backtest.value?.config.symbols,
  (syms) => {
    if (syms?.length && !syms.includes(selectedKlineSymbol.value)) {
      selectedKlineSymbol.value = syms[0]
    }
  },
  { immediate: true },
)

watch(deskChartTab, (tab) => {
  if (tab === 'market') {
    void nextTick(() => klineRef.value?.resize?.())
  }
})

// ==================== 数据拉取与轮询 ====================

function defaultLiveStatistics(initialCapital: number): BacktestStatistics {
  return {
    totalReturn: 0, annualizedReturn: 0, maxDrawdown: 0,
    sharpeRatio: 0, sortinoRatio: 0, winRate: 0,
    profitFactor: 0, totalTrades: 0, closedTrades: 0,
    winTrades: 0, lossTrades: 0, avgProfit: 0, avgLoss: 0,
    avgHoldingTime: '-', maxConsecutiveWins: 0,
    maxConsecutiveLosses: 0, finalCapital: initialCapital,
  }
}

function hasLivePreviewPayload(lp: BacktestLivePreviewPayload | null | undefined): boolean {
  if (!lp) return false
  return (
    Array.isArray(lp.equityCurve) ||
    Array.isArray(lp.decisionLog) ||
    Array.isArray(lp.trades) ||
    Array.isArray(lp.openPositions) ||
    Array.isArray(lp.activeOrders) ||
    Boolean(lp.playbook)
  )
}

function hydrateLiveFromRunningProgress(rp: BacktestRunningProgress | null | undefined) {
  if (!rp) {
    runningDetail.value = {}
    return
  }
  runningDetail.value = {
    currentTime: rp.currentTime,
    message: rp.message,
    currentStep: rp.currentStep,
    totalSteps: rp.totalSteps,
    intervalSeconds: rp.intervalSeconds,
  }
  const lp = rp?.livePreview
  if (hasLivePreviewPayload(lp as BacktestLivePreviewPayload | undefined)) {
    livePreviewPayload.value = lp as BacktestLivePreviewPayload
  }
}

const PROGRESS_POLL_INTERVAL_MS = 4_000
let pollTimer: ReturnType<typeof setTimeout> | null = null
let pollingActive = false
let pollingGeneration = 0
let detailRequestEpoch = 0

function currentRouteId(): string {
  const value = route.params.id
  return Array.isArray(value) ? (value[0] ?? '') : (value ?? '')
}

function isCurrentBacktest(id: string): boolean {
  return currentRouteId() === id
}

function resetBacktestViewState() {
  stopPolling()
  detailRequestEpoch += 1
  backtest.value = null
  workerAlive.value = undefined
  hasCheckpoint.value = false
  checkpointStep.value = null
  progress.value = 0
  progressMessage.value = ''
  runningDetail.value = {}
  livePreviewPayload.value = null
  workspaceView.value = 'desk'
  deskChartTab.value = 'market'
  ledgerTab.value = 'positions'
  selectedKlineSymbol.value = ''
  showFutureKlines.value = false
  klineFocusTime.value = null
  klineFocusDecision.value = null
  remoteTrades.value = []
  remoteTradesTotal.value = 0
  remoteTradesPage.value = 1
  remoteTradesPageSize.value = 20
  remoteDecisions.value = []
  remoteDecisionsTotal.value = 0
  remoteDecisionsPage.value = 1
  remoteDecisionsPageSize.value = 10
  remoteDecisionsRequestSeq += 1
  remoteEquityCurve.value = []
  remoteDrawdownCurve.value = []
  remoteBenchmarkCurve.value = []
  remoteTradesLoaded.value = false
  remoteDecisionsLoaded.value = false
}

async function fetchBacktest(targetId = currentRouteId()) {
  const id = targetId
  if (!id) return
  const requestEpoch = ++detailRequestEpoch
  loading.value = true
  try {
    const data = await backtestApi.getById(id)
    if (requestEpoch !== detailRequestEpoch || !isCurrentBacktest(id)) return
    backtest.value = data
    workerAlive.value = data.workerAlive
    hasCheckpoint.value = Boolean(data.hasCheckpoint)
    checkpointStep.value = data.checkpointStep ?? null
    remoteTrades.value = []
    remoteTradesTotal.value = 0
    remoteTradesPage.value = 1
    remoteDecisions.value = []
    remoteDecisionsTotal.value = 0
    remoteDecisionsPage.value = 1
    remoteDecisionsRequestSeq += 1
    remoteEquityCurve.value = []
    remoteDrawdownCurve.value = []
    remoteBenchmarkCurve.value = []
    remoteTradesLoaded.value = false
    remoteDecisionsLoaded.value = false
    klineFocusTime.value = null
    klineFocusDecision.value = null

    if (backtest.value.status === 'pending' || backtest.value.status === 'running') {
      progress.value = backtest.value.progress ?? 0
      if (backtest.value.status === 'running') {
        hydrateLiveFromRunningProgress(backtest.value.runningProgress ?? undefined)
        progressMessage.value = backtest.value.runningProgress?.message || `正在回测... ${progress.value}%`
      } else {
        runningDetail.value = {}
        livePreviewPayload.value = null
        progressMessage.value = '等待执行...'
      }
      startPolling()
    } else if (backtest.value.status === 'failed' || backtest.value.status === 'cancelled') {
      stopPolling()
      progress.value = backtest.value.progress ?? 0
      progressMessage.value =
        backtest.value.errorMessage || (backtest.value.status === 'cancelled' ? '回测已取消' : '回测失败')
      hydrateLiveFromRunningProgress(backtest.value.runningProgress ?? undefined)
      await Promise.all([
        fetchRemoteEquityCurve(id),
        fetchRemoteTrades(1, 20, id, true),
        fetchRemoteDecisions(1, 10, id, true),
      ])
    } else {
      stopPolling()
      runningDetail.value = {}
      livePreviewPayload.value = null
      ledgerTab.value = 'trades'
      await Promise.all([
        fetchRemoteEquityCurve(id),
        fetchRemoteTrades(1, 20, id, true),
        fetchRemoteDecisions(1, 10, id, true),
      ])
    }
  } catch {
    if (requestEpoch === detailRequestEpoch && isCurrentBacktest(id)) {
      ElMessage.error('获取回测详情失败')
    }
  } finally {
    if (requestEpoch === detailRequestEpoch && isCurrentBacktest(id)) {
      loading.value = false
    }
  }
}

async function refreshBacktestSilent() {
  const id = currentRouteId()
  if (!id) return
  try {
    const data = await backtestApi.getById(id)
    if (!isCurrentBacktest(id)) return
    backtest.value = data
    workerAlive.value = data.workerAlive
    hasCheckpoint.value = Boolean(data.hasCheckpoint)
    checkpointStep.value = data.checkpointStep ?? null
    if (
      (data.status === 'running' || data.status === 'failed' || data.status === 'cancelled') &&
      data.runningProgress
    ) {
      hydrateLiveFromRunningProgress(data.runningProgress)
    }
  } catch {
    /* ignore */
  }
}

async function pollProgressOnce() {
  const id = currentRouteId()
  if (!id) return
  try {
    const progressRes = await backtestApi.getProgress(id)
    if (!isCurrentBacktest(id)) return
    if (
      progressRes.status === 'completed' ||
      progressRes.status === 'failed' ||
      progressRes.status === 'cancelled'
    ) {
      stopPolling()
      await fetchBacktest(id)
      return
    }
    progress.value = progressRes.progress
    progressMessage.value = progressRes.message || ''
    if (progressRes.workerAlive !== undefined) {
      workerAlive.value = progressRes.workerAlive
    }
    if (progressRes.hasCheckpoint !== undefined) {
      hasCheckpoint.value = Boolean(progressRes.hasCheckpoint)
    }
    if (progressRes.checkpointStep !== undefined) {
      checkpointStep.value = progressRes.checkpointStep ?? null
    }
    if (progressRes.status === 'running') {
      runningDetail.value = {
        currentTime: progressRes.currentTime,
        message: progressRes.message,
        currentStep: progressRes.currentStep,
        totalSteps: progressRes.totalSteps,
        intervalSeconds: progressRes.intervalSeconds,
      }
      if (progressRes.livePreview && hasLivePreviewPayload(progressRes.livePreview as BacktestLivePreviewPayload)) {
        livePreviewPayload.value = progressRes.livePreview as BacktestLivePreviewPayload
      }
      await Promise.all([
        fetchRemoteDecisions(remoteDecisionsPage.value, remoteDecisionsPageSize.value, id, true),
        fetchRemoteTrades(remoteTradesPage.value, remoteTradesPageSize.value, id, true),
      ])
    } else {
      runningDetail.value = {}
      livePreviewPayload.value = null
    }
    if (progressRes.status !== backtest.value?.status) {
      await refreshBacktestSilent()
    }
  } catch (error) {
    console.error('Failed to fetch progress:', error)
  }
}

async function runProgressPolling(generation: number) {
  if (!pollingActive || generation !== pollingGeneration) return
  await pollProgressOnce()
  if (!pollingActive || generation !== pollingGeneration) return
  pollTimer = setTimeout(() => {
    pollTimer = null
    void runProgressPolling(generation)
  }, PROGRESS_POLL_INTERVAL_MS)
}

function startPolling() {
  if (pollingActive) return
  pollingActive = true
  const generation = ++pollingGeneration
  void runProgressPolling(generation)
}

function stopPolling() {
  pollingActive = false
  pollingGeneration += 1
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function fetchRemoteTrades(page = 1, pageSize = 20, targetId = currentRouteId(), silent = false) {
  const id = targetId
  if (!id) return
  try {
    const res = await backtestApi.getTrades(id, {
      skip: (page - 1) * pageSize,
      limit: pageSize,
      order: isLivePhase.value ? 'desc' : 'asc',
    })
    if (!isCurrentBacktest(id)) return
    remoteTrades.value = res.list ?? []
    remoteTradesTotal.value = res.total ?? 0
    remoteTradesLoaded.value = true
    remoteTradesPage.value = page
    remoteTradesPageSize.value = pageSize
  } catch {
    if (!silent && isCurrentBacktest(id)) ElMessage.error('加载成交记录失败')
  }
}

async function fetchRemoteEquityCurve(targetId = currentRouteId()) {
  const id = targetId
  if (!id) return
  try {
    const res = await backtestApi.getEquityCurve(id)
    if (!isCurrentBacktest(id)) return
    remoteEquityCurve.value = res.equityCurve ?? []
    remoteDrawdownCurve.value = res.drawdownCurve ?? []
    remoteBenchmarkCurve.value = res.benchmarkCurve ?? []
  } catch {
    if (isCurrentBacktest(id)) ElMessage.error('加载权益曲线失败')
  }
}

async function fetchRemoteDecisions(page = 1, pageSize = 10, targetId = currentRouteId(), silent = false) {
  const id = targetId
  if (!id) return
  const requestSeq = ++remoteDecisionsRequestSeq
  try {
    const res = await backtestApi.getDecisions(id, {
      skip: (page - 1) * pageSize,
      limit: pageSize,
    })
    const rows = [...(res.list ?? [])].sort(
      (left, right) => new Date(right.timestamp).getTime() - new Date(left.timestamp).getTime(),
    )
    if (!isCurrentBacktest(id) || requestSeq !== remoteDecisionsRequestSeq) return
    const total = res.total ?? 0
    const lastPage = Math.max(1, Math.ceil(total / pageSize))
    if (page > lastPage) {
      remoteDecisionsPage.value = lastPage
      remoteDecisionsPageSize.value = pageSize
      await fetchRemoteDecisions(lastPage, pageSize, id, silent)
      return
    }
    remoteDecisions.value = rows
    remoteDecisionsTotal.value = total
    remoteDecisionsPage.value = page
    remoteDecisionsPageSize.value = pageSize
    remoteDecisionsLoaded.value = true
  } catch {
    if (!silent && isCurrentBacktest(id)) ElMessage.error('加载决策记录失败')
  }
}

// ==================== 交互与操作 ====================

function goBack() { router.push('/backtest') }
function goToAgent(agentId?: string) { if (agentId) router.push(`/agents/${agentId}`) }

function onSelectSymbol(symbol: string) {
  if (!symbol) return
  selectedKlineSymbol.value = symbol
  deskChartTab.value = 'market'
}

function handleFocusSymbolFromWarRoom(symbol: string) {
  workspaceView.value = 'desk'
  onSelectSymbol(symbol)
}

function onSelectPosition(symbol: string) {
  onSelectSymbol(symbol)
  klineFocusDecision.value = null
  const pos = activePositionsForDesk.value.find((p) => p.symbol === symbol)
  klineFocusTime.value = pos?.entryTime ?? runningDetail.value.currentTime ?? null
}

function handleFocusDecision(decision: BacktestDecisionRecord) {
  if (decision.symbol) onSelectSymbol(decision.symbol)
  else deskChartTab.value = 'market'
  klineFocusDecision.value = decision
  klineFocusTime.value = decision.timestamp || null
}

function handleTradeClick(trade: BacktestTradeRecord) {
  if (trade.symbol) onSelectSymbol(trade.symbol)
  else deskChartTab.value = 'market'
  klineFocusDecision.value = null
  klineFocusTime.value = trade.timestamp || null
}

function onRemoteTradesPage(payload: { page: number; pageSize: number }) {
  remoteTradesPage.value = payload.page
  remoteTradesPageSize.value = payload.pageSize
  void fetchRemoteTrades(payload.page, payload.pageSize)
}

function onDecisionsPageChange(payload: { page: number; pageSize: number }) {
  remoteDecisionsPage.value = payload.page
  remoteDecisionsPageSize.value = payload.pageSize
  void fetchRemoteDecisions(payload.page, payload.pageSize)
}

function onLedgerTabChange(name: string | number) {
  if (name === 'trades' && !remoteTradesLoaded.value) {
    void fetchRemoteTrades(1, 20)
  }
}

async function handleStop() {
  const isPending = backtest.value?.status === 'pending'
  try {
    await ElMessageBox.confirm(
      isPending ? '确定要取消尚未开始的回测任务吗？' : '确定要停止当前回测吗？',
      isPending ? '取消任务' : '停止回测',
      { type: 'warning' },
    )
    await backtestApi.stop(route.params.id as string)
    ElMessage.success('已停止回测')
    stopPolling()
    void fetchBacktest()
  } catch (error) {
    if (error !== 'cancel') ElMessage.error('停止失败')
  }
}

async function handleExport() {
  const id = route.params.id as string
  if (!id) return
  exporting.value = true
  try {
    const blob = await backtestApi.exportReport(id, 'csv')
    if (!(blob instanceof Blob)) {
      ElMessage.error('导出失败')
      return
    }
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    const safeName = (backtest.value?.name || 'backtest').replace(/[\\/:*?"<>|]/g, '_')
    link.download = `${safeName}_${id.slice(0, 8)}.csv`
    link.click()
    URL.revokeObjectURL(url)
    ElMessage.success('导出成功')
  } catch {
    ElMessage.error('导出失败')
  } finally {
    exporting.value = false
  }
}

async function handleResume() {
  const id = currentRouteId()
  if (!id) return
  try {
    const confirmText = hasCheckpoint.value
      ? `将从第 ${checkpointStep.value ?? runningDetail.value.currentStep ?? 0} 步断点原地继续执行该回测任务，保留已有成交与 CIO 计划历史，是否继续？`
      : '未检测到断点快照，将原地重置并从起点恢复执行该回测任务，是否继续？'
    await ElMessageBox.confirm(confirmText, '恢复回测', {
      type: 'info',
      confirmButtonText: '立即恢复',
      cancelButtonText: '取消',
    })
    resuming.value = true
    const res = await backtestApi.resume(id)
    ElMessage.success(
      res.resumedFromCheckpoint
        ? `已从断点（第 ${res.resumedStep ?? 0} 步）恢复回测`
        : '已重新拉起回测任务',
    )
    workerAlive.value = true
    await fetchBacktest(id)
  } catch (error) {
    if (error !== 'cancel') ElMessage.error('恢复回测失败')
  } finally {
    resuming.value = false
  }
}

async function handleRerun() {
  const id = currentRouteId()
  if (!id) return
  try {
    await ElMessageBox.confirm('将基于当前配置创建新的回测任务，是否继续？', '重新回测', { type: 'info' })
    rerunning.value = true
    const res = await backtestApi.rerun(id)
    if (!res.id || res.id === id) throw new Error('重测接口未返回新的任务 ID')
    await router.push(`/backtest/${res.id}`)
    ElMessage.success('重测任务已创建')
  } catch (error) {
    if (error !== 'cancel') ElMessage.error('重测失败')
  } finally {
    rerunning.value = false
  }
}

// ==================== 格式化辅助 ====================

function positionSymbolLabel(sym: string) {
  const hasPos = activePositionsForDesk.value.some((p) => p.symbol === sym)
  return hasPos ? `${sym} · 持仓` : sym
}

function postureLabel(p?: string | null): string {
  return (
    {
      normal_accumulation: '正常累积',
      defensive_drawdown: '回撤防御',
      profit_protection: '利润保护',
      goal_achieved: '达标守盈',
    } as Record<string, string>
  )[p || ''] ?? '正常累积'
}

function symbolPriceRows(statistics: { symbolPrices?: Record<string, { startPrice: number; endPrice: number }> }) {
  const sp = statistics.symbolPrices
  if (!sp) return []
  return Object.entries(sp).map(([symbol, p]) => ({
    symbol,
    startPrice: p.startPrice,
    endPrice: p.endPrice,
    changePercent: p.startPrice ? ((p.endPrice - p.startPrice) / p.startPrice) * 100 : 0,
  }))
}

function formatIntervalText(interval?: string) {
  const map: Record<string, string> = {
    '1m': '1分钟', '5m': '5分钟', '15m': '15分钟',
    '1h': '1小时', '4h': '4小时', '1d': '日线',
  }
  return interval ? (map[interval] ?? interval) : '-'
}

function getStatusText(status: BacktestStatus) {
  const map: Record<BacktestStatus, string> = {
    pending: '等待中', running: '运行中', completed: '已完成', failed: '失败', cancelled: '已取消',
  }
  return map[status]
}

function getExchangeText(exchange?: ExchangeCode) {
  const map: Record<ExchangeCode, string> = { binance: 'Binance', okx: 'OKX', bybit: 'Bybit' }
  return exchange ? map[exchange] : '-'
}

function formatMoney(value: number) {
  return (Number(value) || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function formatPrice(value: number) {
  return (Number(value) || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 6 })
}

function formatSimShortTime(iso?: string | null) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16)
  return d.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

function formatDateTime(isoStr?: string) {
  if (!isoStr) return '-'
  return new Date(isoStr).toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

watch(
  () => currentRouteId(),
  (id, previousId) => {
    if (!id || id === previousId) return
    resetBacktestViewState()
    void fetchBacktest(id)
  },
  { immediate: true },
)

onUnmounted(() => { stopPolling() })
</script>

<style scoped>
.backtest-terminal-page {
  box-sizing: border-box;
  width: 100%;
  min-height: 100%;
  padding: 14px 20px 24px;
  background: var(--color-bg-base, #F8FAFC);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 1. 单行指挥栏 */
.command-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: 10px 14px;
  background: var(--color-bg-card, #FFFFFF);
  border: 1px solid var(--color-border, #E2E8F0);
  border-radius: 12px;
}

.command-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.back-btn {
  padding: 6px 8px;
  color: var(--color-text-muted, #64748B);
  flex-shrink: 0;
}

.title-block {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.title-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.page-title {
  margin: 0;
  font-size: 17px;
  font-weight: 800;
  color: #0F172A;
  letter-spacing: -0.015em;
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
}

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.status-badge--pending { background: #EFF6FF; color: #2563EB; }
.status-badge--running { background: #FFFBEB; color: #D97706; }
.status-badge--running .status-dot { animation: pulse 1.4s ease-in-out infinite; }
.status-badge--completed { background: #F0FDF4; color: #16A34A; }
.status-badge--failed { background: #FEF2F2; color: #DC2626; }
.status-badge--cancelled { background: #F1F5F9; color: #64748B; }

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

.engine-badge {
  padding: 2px 8px;
  border-radius: 6px;
  background: #EFF6FF;
  border: 1px solid #BFDBFE;
  color: #1D4ED8;
  font-size: 11px;
  font-weight: 700;
}

.meta-breadcrumb {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 11.5px;
  color: #64748B;
}

.meta-sep {
  opacity: 0.5;
}

.command-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  flex-shrink: 0;
}

/* 主视图切换器（对齐实盘 AgentMonitor） */
.segmented-tabs {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px;
  border-radius: 9px;
  background: #F1F5F9;
  border: 1px solid #E2E8F0;
}

.seg-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #475569;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.14s ease;
}

.seg-btn:hover {
  color: #0F172A;
}

.seg-btn.is-active {
  background: #FFFFFF;
  color: #1D4ED8;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.seg-count {
  font-size: 10.5px;
  color: #64748B;
  font-variant-numeric: tabular-nums;
}

.seg-btn.is-active .seg-count {
  color: #2563EB;
}

.detail-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

/* 中断提示条 */
.interrupt-alert {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid #FECACA;
  background: #FEF2F2;
  color: #991B1B;
}

.interrupt-alert.is-cancelled {
  border-color: #E2E8F0;
  background: #F8FAFC;
  color: #475569;
}

.interrupt-alert.is-orphaned {
  border-color: #FDE68A;
  background: #FFFBEB;
  color: #92400E;
}

.interrupt-icon {
  font-size: 18px;
  flex-shrink: 0;
}

.interrupt-copy {
  flex: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 12.5px;
}

/* 2. 4 格核心遥测条 */
.telemetry-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.tele-cell {
  background: var(--color-bg-card, #FFFFFF);
  border: 1px solid var(--color-border, #E2E8F0);
  border-radius: 11px;
  padding: 11px 14px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: border-color 0.14s ease;
}

.tele-cell.is-clickable {
  cursor: pointer;
}

.tele-cell.is-clickable:hover {
  border-color: #93C5FD;
}

.tele-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: #64748B;
}

.tele-pct {
  font-weight: 700;
  font-size: 12px;
}

.tele-tag {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #ECFDF5;
  color: #047857;
}

.tele-main {
  display: flex;
  align-items: baseline;
  gap: 4px;
  line-height: 1.2;
}

.tele-val {
  font-size: 20px;
  font-weight: 800;
  color: #0F172A;
  letter-spacing: -0.02em;
}

.tele-slash {
  color: #CBD5E1;
  font-weight: 400;
}

.tele-sub-val {
  font-size: 14px;
  font-weight: 700;
  color: #475569;
}

.tele-unit {
  font-size: 11px;
  color: #64748B;
  font-weight: 600;
}

.tele-progress-wrap {
  padding: 5px 0 3px;
}

.tele-progress-track {
  height: 7px;
  border-radius: 999px;
  background: #F1F5F9;
  overflow: hidden;
}

.tele-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #2563EB, #10B981);
  transition: width 0.3s ease;
}

.tele-progress-fill.is-live {
  background: linear-gradient(90deg, #F59E0B, #2563EB);
}

.tele-foot {
  font-size: 11.5px;
  color: #64748B;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tele-dot {
  margin: 0 4px;
  opacity: 0.5;
}

/* 3. 作战交易台布局 */
.desk-workspace {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.cockpit-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 372px;
  gap: 12px;
  height: clamp(560px, calc(100vh - 280px), 680px);
  min-height: 560px;
  align-items: stretch;
}

.surface-card {
  background: var(--color-bg-card, #FFFFFF);
  border: 1px solid var(--color-border, #E2E8F0);
  border-radius: 12px;
  overflow: hidden;
}

.cockpit-chart-col {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 10px 12px 12px;
  gap: 8px;
}

.cockpit-side-col {
  min-width: 0;
  min-height: 0;
  height: 100%;
}

.chart-stage-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
}

.chart-mode-tabs {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px;
  border-radius: 8px;
  background: #F1F5F9;
  border: 1px solid #E2E8F0;
}

.cm-btn {
  border: none;
  background: transparent;
  padding: 4px 11px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  color: #64748B;
  cursor: pointer;
  transition: all 0.14s ease;
}

.cm-btn.is-active {
  background: #FFFFFF;
  color: #0F172A;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.chart-stage-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.symbol-select {
  width: 140px;
}

.future-toggle {
  margin-right: 0;
}

.chart-pane-body {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.equity-fill {
  flex: 1;
  min-height: 0;
}

.equity-fill :deep(.chart-container) {
  height: 100% !important;
  min-height: 440px;
}

.pane-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: #94A3B8;
  font-size: 13px;
}

.empty-icon {
  font-size: 36px;
}

/* 底部账本区 */
.bottom-ledger-dock {
  padding: 6px 14px 14px;
}

.tab-label-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}

.tab-badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: #F1F5F9;
  color: #64748B;
  font-variant-numeric: tabular-nums;
}

.tab-badge.is-accent {
  background: #EFF6FF;
  color: #1D4ED8;
}

.ledger-pad {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-top: 6px;
}

.symbol-prices-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sub-box-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  color: #334155;
}

.config-cards-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  padding-top: 6px;
}

.cfg-card {
  padding: 12px 14px;
  border-radius: 9px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.cfg-card.is-clickable {
  cursor: pointer;
}

.cfg-card.is-clickable:hover {
  border-color: #93C5FD;
  background: #EFF6FF;
}

.cfg-label {
  font-size: 11px;
  color: #64748B;
}

.cfg-val {
  font-size: 13.5px;
  color: #0F172A;
}

.cfg-hint {
  font-size: 11.5px;
  color: #64748B;
}

.text-profit { color: #16A34A; }
.text-loss { color: #DC2626; }

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1180px) {
  .telemetry-strip,
  .config-cards-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .cockpit-grid {
    grid-template-columns: 1fr;
    height: auto;
  }
  .cockpit-chart-col {
    height: 540px;
  }
  .cockpit-side-col {
    height: 460px;
  }
}
</style>
