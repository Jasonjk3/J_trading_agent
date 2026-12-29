<template>
  <div class="agent-monitor">
    <template v-if="!agent">
      <div class="empty-state">
        <el-empty v-if="!loading" description="请选择一个 Agent 查看监控" />
        <div v-else class="loading-wrap">
          <el-icon class="is-loading"><Loading /></el-icon>
          <span>正在加载交易台…</span>
        </div>
      </div>
    </template>

    <template v-else>
      <!-- 1. 极简顶栏：Agent 切换 + 交易/策略切换 + 核心控制（低频系统参数收敛至详情弹窗） -->
      <header class="command-bar">
        <div class="command-left">
          <slot name="switcher">
            <div class="standalone-title">
              <span class="status-dot" :class="agent.status === 'running' ? 'is-running' : 'is-stopped'" />
              <h2 class="agent-title">{{ agent.name }}</h2>
            </div>
          </slot>

          <span
            v-if="liveStatus?.environment || agent.exchangeEnvironment"
            class="env-badge"
            :class="(liveStatus?.environment || agent.exchangeEnvironment) === 'live' ? 'is-live' : 'is-sandbox'"
          >
            {{ (liveStatus?.environment || agent.exchangeEnvironment) === 'live' ? '实盘' : '模拟' }}
          </span>

          <button
            type="button"
            class="meta-info-trigger"
            @click="agentInfoVisible = true"
          >
            <span>{{ agent.exchangeId ? exchangeLabel(agent.exchange) : '未绑交易所' }}</span>
            <span v-if="liveStatus?.marginMode" class="meta-dot">·</span>
            <span v-if="liveStatus?.marginMode">{{ liveStatus.marginMode === 'cross' ? '全仓' : '逐仓' }}</span>
            <span v-if="linkHealthPill && linkHealthPill.level !== 'ok'" class="meta-dot">·</span>
            <span v-if="linkHealthPill && linkHealthPill.level !== 'ok'" class="meta-health-warn">{{ linkHealthPill.label }}</span>
          </button>

          <button
            v-if="playbookBrief?.manual_lock"
            type="button"
            class="lock-mode-pill"
            :class="{ 'is-breached': Boolean(playbookBrief.manual_lock_breached_at) }"
            @click="workspaceView = 'warroom'"
          >
            {{ playbookBrief.manual_lock_breached_at ? '计划已熔断' : '计划已锁定' }}
          </button>
        </div>

        <div v-if="isCioMode" class="command-center">
          <div class="segmented-tabs" role="tablist">
            <button
              type="button"
              class="seg-btn"
              :class="{ 'is-active': workspaceView === 'desk' }"
              @click="workspaceView = 'desk'"
            >
              <span>交易</span>
              <span class="seg-count">{{ positionsList.length }}仓 · {{ activeOpenOrdersCount }}单</span>
            </button>
            <button
              type="button"
              class="seg-btn"
              :class="{ 'is-active': workspaceView === 'warroom' }"
              @click="workspaceView = 'warroom'"
            >
              <span>策略</span>
              <span v-if="playbookBrief" class="seg-count">{{ playbookBrief.action_plans?.length || 0 }}</span>
              <span v-if="imminentMacroEvent" class="seg-alert-dot" title="近期有重要宏观数据" />
            </button>
          </div>
        </div>

        <div class="command-right">
          <el-tooltip
            v-if="unreadUrgentMissedItems.length || liveStatus?.lastError"
            :content="unreadUrgentMissedItems.length ? `${unreadUrgentMissedItems.length} 条执行提醒` : `告警：${liveStatus?.lastError}`"
            placement="bottom"
          >
            <button
              type="button"
              class="alert-bell-btn"
              :class="{ 'is-critical': missedSummary.criticalCount > 0 }"
              @click="missedDrawerVisible = true"
            >
              <el-icon><Bell /></el-icon>
              <span class="alert-bell-count">{{ unreadUrgentMissedItems.length || '!' }}</span>
            </button>
          </el-tooltip>

          <el-tooltip content="刷新数据" placement="bottom">
            <el-button
              size="default"
              :icon="Refresh"
              :loading="refreshingAll"
              circle
              class="icon-btn"
              @click="loadAllData"
            />
          </el-tooltip>
          <el-button size="default" :icon="Setting" @click="$emit('open-strategy')">
            策略设置
          </el-button>
          <el-button
            size="default"
            :type="agent.status === 'running' ? 'danger' : 'primary'"
            :loading="toggleLoading"
            class="primary-toggle-btn"
            @click="handleToggle"
          >
            {{ agent.status === 'running' ? '停止运行' : '启动运行' }}
          </el-button>
          <el-dropdown trigger="click" @command="handleMoreCommand">
            <el-button size="default" :icon="MoreFilled" circle class="icon-btn" />
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="info">运行参数与状态</el-dropdown-item>
                <el-dropdown-item v-if="isCioMode" command="manual">手工编排 / 导入计划</el-dropdown-item>
                <el-dropdown-item v-if="isCioMode" command="trigger">新增价格提醒</el-dropdown-item>
                <el-dropdown-item v-if="isCioMode && !isSniperMode" command="directive">补充策略说明</el-dropdown-item>
                <el-dropdown-item command="edit" divided>编辑 Agent</el-dropdown-item>
                <el-dropdown-item command="create">新建 Agent</el-dropdown-item>
                <el-dropdown-item
                  v-if="agent.status === 'running'"
                  command="emergency"
                  divided
                  class="dropdown-danger-item"
                >
                  急停并市价全平
                </el-dropdown-item>
                <el-dropdown-item
                  command="delete"
                  :disabled="agent.status === 'running'"
                  divided
                  class="dropdown-danger-item"
                >
                  删除当前 Agent
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <!-- 仅保留最高危硬熔断告警 -->
      <div v-if="liveStatus?.killSwitch" class="alert-stack">
        <el-alert
          title="风控熔断已触发，当前已禁止新开仓。"
          type="error"
          show-icon
          :closable="false"
        />
      </div>

      <!-- 2A. 方案 C：左侧 Fintrack 资产与计划侧栏 + 右侧全宽 K 线与执行账本 -->
      <div v-show="workspaceView === 'desk' || !isCioMode" class="bento-workspace">
        <!-- 左列：资产概览 + 当前计划/执行记录 -->
        <aside class="portfolio-rail">
          <!-- Fintrack 资产概览主卡 -->
          <section class="surface-card hero-balance-card">
            <div class="hbc-head">
              <div class="hbc-title-wrap">
                <span class="hbc-icon">$</span>
                <span class="hbc-title">{{ playbookBrief ? '账户资产' : '累计收益' }}</span>
              </div>
              <span
                v-if="playbookBrief"
                class="hbc-delta-pill"
                :class="playbookBrief.capital_plan.current_profit_usdt >= 0 ? 'is-up' : 'is-down'"
              >
                {{ playbookBrief.capital_plan.current_profit_usdt >= 0 ? '↑' : '↓' }}
                {{ Math.abs(Number(playbookBrief.capital_plan.goal_progress_pct || 0)).toFixed(1) }}%
              </span>
              <span
                v-else-if="agent.todayProfit !== undefined && agent.todayProfit !== null"
                class="hbc-delta-pill"
                :class="Number(agent.todayProfit) >= 0 ? 'is-up' : 'is-down'"
              >
                {{ formatPercent(agent.todayProfit) }}
              </span>
            </div>

            <div class="hbc-figure-block">
              <template v-if="playbookBrief">
                <div class="hbc-main-row">
                  <span class="hbc-hero-num">{{ formatMoney(playbookBrief.capital_plan.current_equity_usdt) }}</span>
                  <span class="hbc-currency">USDT</span>
                </div>
                <div class="hbc-sub-line">
                  <span>可用 {{ formatMoney(playbookBrief.capital_plan.available_balance_usdt) }} U</span>
                  <template v-if="(playbookBrief.capital_plan.firewall_locked_usdt ?? 0) > 0">
                    <span class="hbc-sep">·</span>
                    <span>锁仓 {{ formatMoney(playbookBrief.capital_plan.firewall_locked_usdt ?? 0) }} U</span>
                  </template>
                </div>
              </template>
              <template v-else>
                <div class="hbc-main-row">
                  <span class="hbc-hero-num" :class="pnlClass(agent.totalProfit)">{{ formatMoney(agent.totalProfit) }}</span>
                  <span class="hbc-currency">USDT</span>
                </div>
                <div class="hbc-sub-line">
                  <span>浮盈 <b :class="pnlClass(liveUnrealizedPnl)">{{ formatSignedMoney(liveUnrealizedPnl) }} U</b></span>
                  <span class="hbc-sep">·</span>
                  <span>{{ positionsList.length }} 持仓 / {{ activeOpenOrdersCount }} 挂单</span>
                </div>
              </template>
            </div>

            <!-- Fintrack 极简点阵微图（跟随收益曲线节奏） -->
            <div class="hbc-dot-matrix" aria-hidden="true">
              <div v-for="(col, idx) in heroDotColumns" :key="idx" class="hbc-dot-col">
                <span
                  v-for="lv in col.levels"
                  :key="lv"
                  class="hbc-dot-px"
                  :class="{ 'is-active': col.active, 'is-tip': col.active && lv === col.levels }"
                />
              </div>
            </div>

            <!-- 底部 2 列核心风险/目标摘要 -->
            <div class="hbc-footer-grid">
              <div
                class="hbc-foot-item"
                :class="{ 'is-clickable': isCioMode }"
                @click="isCioMode && (workspaceView = 'warroom')"
              >
                <template v-if="playbookBrief">
                  <span class="hbc-foot-label">盈利目标</span>
                  <div class="hbc-foot-val">
                    <span :class="pnlClass(String(playbookBrief.capital_plan.current_profit_usdt))">
                      {{ formatSignedMoney(playbookBrief.capital_plan.current_profit_usdt) }}
                    </span>
                    <span class="hbc-foot-muted"> / {{ formatMoney(playbookBrief.capital_plan.target_profit_usdt) }}</span>
                  </div>
                  <div class="hbc-mini-track">
                    <div
                      class="hbc-mini-fill"
                      :style="{ width: `${Math.max(3, Math.min(100, Number(playbookBrief.capital_plan.goal_progress_pct || 0)))}%` }"
                    />
                  </div>
                </template>
                <template v-else>
                  <span class="hbc-foot-label">交易标的</span>
                  <div class="hbc-foot-val">{{ agentSymbols.slice(0, 2).join(' · ') }}</div>
                </template>
              </div>

              <div
                class="hbc-foot-item is-right"
                :class="{ 'is-clickable': isCioMode }"
                @click="isCioMode ? (workspaceView = 'warroom') : jumpToDeskTab('history')"
              >
                <template v-if="playbookBrief">
                  <span class="hbc-foot-label">日线趋势 · 风险</span>
                  <div class="hbc-foot-val">
                    <span class="hbc-bias-text" :class="`is-${playbookBrief.strategic_view?.bias || 'neutral'}`">
                      {{ biasLabel(playbookBrief.strategic_view?.bias) }}
                    </span>
                    <span class="hbc-foot-muted"> · {{ playbookBrief.capital_plan.max_single_trade_risk_pct.toFixed(1) }}%</span>
                  </div>
                  <div class="hbc-foot-sub">
                    <template v-if="playbookBrief.strategic_view?.falsification_price">
                      失效 {{ formatDynamicPrice(playbookBrief.strategic_view.falsification_price) }}
                    </template>
                    <template v-else>
                      胜率 {{ positionHistoryLoaded && filteredPosHistoryStats.total > 0 ? `${filteredPosHistoryStats.winRate}%` : `${agent.winRate ?? '-'}%` }}
                    </template>
                  </div>
                </template>
                <template v-else>
                  <span class="hbc-foot-label">历史胜率</span>
                  <div class="hbc-foot-val">
                    {{ positionHistoryLoaded && filteredPosHistoryStats.total > 0 ? `${filteredPosHistoryStats.winRate}%` : `${agent.winRate ?? '-'}%` }}
                  </div>
                  <div class="hbc-foot-sub">
                    {{ positionHistoryLoaded ? `${filteredPosHistoryStats.total} 笔已结` : `${agent.totalTrades ?? 0} 笔` }}
                  </div>
                </template>
              </div>
            </div>
          </section>

          <!-- 高危宏观提醒（仅 6 小时内有重要事件时出现） -->
          <div
            v-if="imminentMacroEvent"
            class="macro-urgent-banner"
            @click="macroDrawerVisible = true"
          >
            <div class="mub-left">
              <span class="mub-tag">宏观提醒</span>
              <span class="mub-title">{{ imminentMacroEvent.title }}</span>
            </div>
            <span class="mub-time">{{ imminentMacroCountdown }}</span>
          </div>

          <!-- Fintrack 账单节奏：当前计划 / 执行记录 -->
          <section class="rail-plan-section">
            <div class="rail-section-head">
              <div class="rail-switch-group">
                <button
                  v-if="isCioMode"
                  type="button"
                  class="rail-switch-btn"
                  :class="{ 'is-active': rightRailTab === 'plans' }"
                  @click="rightRailTab = 'plans'"
                >
                  当前计划
                  <span class="rail-switch-num">{{ playbookBrief?.action_plans?.length || 0 }}</span>
                </button>
                <span v-if="isCioMode" class="rail-switch-sep">|</span>
                <button
                  type="button"
                  class="rail-switch-btn"
                  :class="{ 'is-active': rightRailTab === 'operations' || !isCioMode }"
                  @click="rightRailTab = 'operations'"
                >
                  执行记录
                  <span class="rail-switch-num">{{ operationsList.length }}</span>
                </button>
              </div>

              <el-button
                v-if="isCioMode"
                size="small"
                type="primary"
                :loading="warRoomReplanning"
                class="rail-replan-btn"
                @click="triggerQuickReplan('tactical')"
              >
                重估
              </el-button>
            </div>

            <!-- Tab A: 行动计划列表（直接以独立卡片呈现，无外层重壳嵌套） -->
            <div v-if="isCioMode && rightRailTab === 'plans'" class="rail-scroll-body">
              <div
                v-if="playbookBrief?.manual_lock_breached_at"
                class="rail-breach-alert"
                @click="workspaceView = 'warroom'"
              >
                计划已触发失效熔断：{{ playbookBrief.manual_lock_breach_reason || '点击查看并重新评估' }}
              </div>

              <div v-if="playbookBrief?.action_plans?.length" class="rail-plans-list">
                <ActionPlanCard
                  v-for="plan in playbookBrief.action_plans"
                  :key="plan.plan_id"
                  :plan="plan"
                  :current-price="resolveLivePrice(plan.symbol)"
                  :playbook-as-of="playbookBrief.as_of"
                  :compact="true"
                  :clickable="true"
                  :focused="focusedPlanId === plan.plan_id"
                  :missed-notice="getPlanMissedNotice(plan.plan_id)"
                  @focus="handleFocusPlanOnChart"
                  @action="handleQuickPlanAction"
                />
              </div>
              <div v-else class="surface-card rail-empty">
                <p class="rail-empty-title">{{ playbookBrief ? '当前空仓观望' : '尚未生成委托计划' }}</p>
                <p class="rail-empty-sub">
                  {{ playbookBrief ? '暂无待执行挂单，可等待条件触发或手动重估' : '点击下方按钮生成策略与计划价位' }}
                </p>
                <el-button
                  v-if="!playbookBrief"
                  size="small"
                  type="primary"
                  :loading="warRoomReplanning"
                  @click="triggerQuickReplan('strategic')"
                >
                  生成计划
                </el-button>
              </div>

              <!-- 价格提醒（原唤醒哨兵，精简展示） -->
              <div v-if="railWakeupTriggers.length" class="surface-card rail-sentinels-box">
                <div class="rsb-head">
                  <span class="rsb-title">
                    价格提醒 ({{ activeWakeupTriggers.length }})
                  </span>
                </div>
                <div
                  v-for="wt in railWakeupTriggers"
                  :key="wt.trigger_id"
                  class="rsb-compact-row"
                  :class="[`is-${wt.status}`, { 'is-clickable': Boolean(wt.symbol) }]"
                  :title="wt.label"
                  @click="wt.symbol && focusSymbolOnChart(wt.symbol)"
                >
                  <span class="rsb-badge" :class="`is-${wt.status}`">
                    {{ railSentinelStatusText(wt) }}
                  </span>
                  <span class="rsb-compact-text">
                    <strong v-if="wt.symbol">{{ wt.symbol }}</strong>
                    {{ railSentinelProgressHint(wt)?.text || wt.label }}
                  </span>
                  <button
                    type="button"
                    class="rsb-close-btn"
                    :title="wt.status === 'triggered' ? '移除记录' : '取消提醒'"
                    @click.stop="warRoomRef?.handleCancelTrigger(wt.trigger_id)"
                  >
                    ×
                  </button>
                </div>
              </div>
            </div>

            <!-- Tab B: 实时执行记录 -->
            <div v-else class="surface-card rail-ops-card">
              <div class="ops-period-row">
                <span class="ops-period-label">近期动态</span>
                <el-radio-group v-model="operationsPeriod" size="small" @change="onOperationsPeriodChange">
                  <el-radio-button value="1d">1天</el-radio-button>
                  <el-radio-button value="7d">7天</el-radio-button>
                  <el-radio-button value="30d">30天</el-radio-button>
                </el-radio-group>
              </div>

              <div v-loading="operationsLoading" class="ops-timeline">
                <template v-if="operationsList.length">
                  <div v-for="op in operationsList" :key="op.id" class="op-item">
                    <div class="op-item-top">
                      <div class="op-action-line">
                        <span class="op-type-badge" :class="`is-${op.type}`">
                          {{ operationTypeLabel(op.type) }}
                        </span>
                        <span v-if="op.symbol" class="op-symbol">{{ op.symbol }}</span>
                        <span v-if="op.quantity" class="op-qty">{{ formatCompactNum(op.quantity) }}</span>
                        <span v-if="op.price" class="op-price">@ {{ formatCompactNum(op.price) }}</span>
                      </div>
                      <span class="op-time">{{ formatDate(op.createdAt) }}</span>
                    </div>

                    <p v-if="op.reason?.trim()" class="op-reason">{{ op.reason.trim() }}</p>

                    <div class="op-item-foot">
                      <span v-if="op.result" class="op-result-pill" :class="`is-${op.result}`">
                        {{ op.result === 'success' ? '成功' : op.result === 'partial' ? '部分成交' : '失败' }}
                      </span>
                      <el-collapse v-if="op.chainOfThought?.length" class="op-cot-collapse">
                        <el-collapse-item title="决策详情" name="cot">
                          <div class="cot-list">
                            <div v-for="step in op.chainOfThought" :key="step.step" class="cot-step">
                              <span class="cot-step-num">Step {{ step.step }}</span>
                              <p class="cot-thought">{{ step.thought }}</p>
                              <p v-if="step.conclusion" class="cot-conclusion">{{ step.conclusion }}</p>
                            </div>
                          </div>
                        </el-collapse-item>
                      </el-collapse>
                    </div>
                  </div>
                </template>
                <el-empty v-else description="暂无执行记录" :image-size="44" />
              </div>
            </div>
          </section>
        </aside>

        <!-- 右列：全宽 K 线图 + 底部持仓/委托/历史/资金曲线 -->
        <div class="chart-ledger-col">
          <AgentKlineChart
            ref="klineChartRef"
            v-model="activeChartSymbol"
            :symbols="agentSymbols"
            :playbook="playbookBrief"
            :positions="positionsList"
            :orders="ordersList"
            :focused-plan-id="focusedPlanId"
            inst-type="SWAP"
            :environment="agentMarketEnvironment"
            @price-updated="onChartPriceUpdated"
          />

          <!-- 底部执行账本（持仓 / 历史仓位与委托 / 资金曲线） -->
          <section class="surface-card bottom-execution-dock">
          <el-tabs v-model="dockTab" class="clean-tabs">
            <el-tab-pane name="positions">
              <template #label>
                <span class="tab-label-wrap">
                  当前持仓
                  <span class="tab-badge" :class="{ 'is-accent': positionsList.length > 0 }">
                    {{ positionsList.length }}
                  </span>
                </span>
              </template>
              <div class="table-wrap">
                <el-table
                  v-loading="positionsLoading"
                  :data="positionsList"
                  class="desk-table"
                  header-cell-class-name="desk-table-header"
                  table-layout="auto"
                  empty-text="当前无持仓"
                >
                  <el-table-column prop="symbol" label="交易对" min-width="116">
                    <template #default="{ row }">
                      <div class="symbol-cell is-clickable" @click="focusSymbolOnChart(row.symbol)">
                        <span class="symbol-name">{{ row.symbol }}</span>
                        <span v-if="row.leverage" class="mini-chip mini-chip--lev">{{ row.leverage }}x</span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="side" label="方向" width="66" align="center">
                    <template #default="{ row }">
                      <span class="dir-pill" :class="row.side === 'long' ? 'is-long' : 'is-short'">
                        {{ row.side === 'long' ? '多' : '空' }}
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="quantity" label="数量" min-width="86" align="right">
                    <template #default="{ row }">
                      <span class="num-text">{{ formatCompactNum(row.quantity) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="成本价 / 现价" min-width="126" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span class="num-text">{{ formatCompactNum(row.avgPrice ?? row.costPrice) }}</span>
                        <span v-if="row.markPrice" class="sub-num">现 {{ formatCompactNum(row.markPrice) }}</span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="notional" label="仓位价值" min-width="96" align="right">
                    <template #default="{ row }">
                      <span class="num-text">{{ formatMoney(row.notional) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="止损 / 止盈" min-width="120" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span :class="row.stopLossPrice ? 'tpsl-sl' : 'text-muted'">
                          损 {{ row.stopLossPrice ? formatCompactNum(row.stopLossPrice) : '未设' }}
                        </span>
                        <span v-if="row.takeProfitPrice" class="tpsl-tp">
                          盈 {{ formatCompactNum(row.takeProfitPrice) }}
                        </span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="unrealizedPnl" label="未实现盈亏" min-width="120" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span class="num-text num-bold" :class="pnlClass(row.unrealizedPnl)">
                          {{ formatSignedMoney(row.unrealizedPnl) }}
                        </span>
                        <span
                          v-if="row.unrealizedPnlRatio !== undefined && row.unrealizedPnlRatio !== null && row.unrealizedPnlRatio !== ''"
                          class="sub-num"
                          :class="pnlClass(row.unrealizedPnl)"
                        >
                          {{ formatPercent(Number(row.unrealizedPnlRatio) * 100) }}
                        </span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="128" fixed="right" align="right">
                    <template #default="{ row }">
                      <el-button
                        type="warning"
                        link
                        size="small"
                        :loading="closingPositionKey === `${row.symbol}:${row.side}:0.5`"
                        @click="handleClosePosition(row, 0.5)"
                      >
                        平半仓
                      </el-button>
                      <el-button
                        type="danger"
                        link
                        size="small"
                        :loading="closingPositionKey === `${row.symbol}:${row.side}:1`"
                        @click="handleClosePosition(row, 1)"
                      >
                        全平
                      </el-button>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
            </el-tab-pane>

            <el-tab-pane name="history">
              <template #label>
                <span class="tab-label-wrap">
                  历史仓位与委托
                  <span v-if="positionHistoryLoaded" class="tab-badge">
                    {{ positionHistoryList.length }}
                  </span>
                </span>
              </template>

              <div class="sub-filter-bar">
                <div class="sub-filter-left">
                  <el-radio-group v-model="historySubTab" size="small">
                    <el-radio-button value="positions">历史仓位 {{ positionHistoryList.length }}</el-radio-button>
                    <el-radio-button value="orders">委托流水 {{ ordersList.length }}</el-radio-button>
                  </el-radio-group>

                  <template v-if="historySubTab === 'positions'">
                    <el-radio-group v-model="posHistorySideFilter" size="small">
                      <el-radio-button value="all">全部</el-radio-button>
                      <el-radio-button value="long">多</el-radio-button>
                      <el-radio-button value="short">空</el-radio-button>
                    </el-radio-group>
                    <el-radio-group v-model="posHistoryPnlFilter" size="small">
                      <el-radio-button value="all">全部盈亏</el-radio-button>
                      <el-radio-button value="win">盈利</el-radio-button>
                      <el-radio-button value="loss">亏损</el-radio-button>
                    </el-radio-group>
                    <el-checkbox
                      v-model="posHistoryOnlyAgentSymbols"
                      size="small"
                      @change="fetchPositionHistory"
                    >
                      仅本 Agent 标的
                    </el-checkbox>
                    <el-tooltip
                      :content="
                        posHistoryAgentStartedAt
                          ? `仅展示开启 Agent（${formatDate(posHistoryAgentStartedAt)}）之后时间线的历史仓位`
                          : '仅展示开启 Agent 之后时间线的历史仓位（当前 Agent 尚未开启）'
                      "
                      placement="top"
                    >
                      <el-checkbox
                        v-model="posHistoryOnlyAfterAgentStart"
                        size="small"
                        @change="fetchPositionHistory"
                      >
                        仅开启后
                      </el-checkbox>
                    </el-tooltip>
                  </template>
                  <template v-else>
                    <el-radio-group v-model="orderStatusFilter" size="small">
                      <el-radio-button value="all">全部 {{ orderStatusCounts.all }}</el-radio-button>
                      <el-radio-button value="open">活动 {{ orderStatusCounts.open }}</el-radio-button>
                      <el-radio-button value="filled">已成交 {{ orderStatusCounts.filled }}</el-radio-button>
                      <el-radio-button value="cancelled">已撤销 {{ orderStatusCounts.cancelled }}</el-radio-button>
                    </el-radio-group>
                  </template>
                </div>

                <div v-if="historySubTab === 'positions'" class="sub-filter-right history-stats-line">
                  <span>共 <strong>{{ filteredPosHistoryStats.total }}</strong> 笔</span>
                  <span>胜率 <strong>{{ filteredPosHistoryStats.winRate }}%</strong> ({{ filteredPosHistoryStats.winCount }}/{{ filteredPosHistoryStats.lossCount }})</span>
                  <span>
                    净盈亏
                    <strong :class="pnlClass(String(filteredPosHistoryStats.totalPnl))">
                      {{ formatSignedMoney(filteredPosHistoryStats.totalPnl) }}
                    </strong>
                  </span>
                  <el-button size="small" link type="primary" :loading="positionHistoryLoading" @click="fetchPositionHistory">
                    刷新
                  </el-button>
                </div>
                <div v-else class="sub-filter-right">
                  <span v-if="activeOpenOrdersCount > 0" class="muted-tip">
                    {{ activeOpenOrdersCount }} 笔可撤
                  </span>
                  <el-button
                    v-if="activeOpenOrdersCount > 0"
                    type="danger"
                    size="small"
                    plain
                    :loading="cancellingAllOrders"
                    @click="handleCancelAllOrders"
                  >
                    一键全撤
                  </el-button>
                </div>
              </div>

              <div v-if="historySubTab === 'positions'" class="table-wrap">
                <el-table
                  v-loading="positionHistoryLoading"
                  :data="filteredPositionHistory"
                  class="desk-table"
                  header-cell-class-name="desk-table-header"
                  table-layout="auto"
                  :empty-text="posHistoryEmptyText"
                >
                  <el-table-column prop="symbol" label="交易对" min-width="120">
                    <template #default="{ row }">
                      <div class="symbol-cell">
                        <span class="symbol-name">{{ row.symbol }}</span>
                        <span v-if="row.leverage" class="mini-chip mini-chip--lev">{{ row.leverage }}x</span>
                        <span v-if="row.marginMode" class="mini-chip mini-chip--neutral">
                          {{ row.marginMode === 'isolated' ? '逐仓' : '全仓' }}
                        </span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="side" label="方向" width="66" align="center">
                    <template #default="{ row }">
                      <span class="dir-pill" :class="row.side === 'long' ? 'is-long' : 'is-short'">
                        {{ row.side === 'long' ? '多' : '空' }}
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="quantity" label="数量" min-width="86" align="right">
                    <template #default="{ row }">
                      <span class="num-text">{{ formatCompactNum(row.quantity) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="开仓 / 平仓均价" min-width="122" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span class="num-text">开 {{ formatCompactNum(row.openAvgPrice) }}</span>
                        <span class="sub-num">平 {{ formatCompactNum(row.closeAvgPrice) }}</span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column label="已实现盈亏" min-width="132" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span class="num-text num-bold" :class="pnlClass(String(row.realizedPnl))">
                          {{ formatSignedMoney(row.realizedPnl) }}
                          <template v-if="row.pnlRatio !== null && row.pnlRatio !== undefined && row.pnlRatio !== ''">
                            ({{ formatPercent(Number(row.pnlRatio) * 100) }})
                          </template>
                        </span>
                        <span v-if="row.fee || row.fundingFee" class="sub-num">
                          <template v-if="row.fee">费 {{ formatCompactNum(row.fee) }}</template>
                          <template v-if="row.fee && row.fundingFee"> · </template>
                          <template v-if="row.fundingFee">资 {{ formatCompactNum(row.fundingFee) }}</template>
                        </span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="closeType" label="平仓方式" width="88" align="center">
                    <template #default="{ row }">
                      <el-tag :type="closeTypeTagType(row.closeType)" size="small" effect="plain">
                        {{ closeTypeLabel(row.closeType) }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="平仓时间 / 持仓时长" min-width="138" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span class="sub-num">{{ formatDate(row.closeTime || row.openTime || undefined) }}</span>
                        <span v-if="row.openTime && row.closeTime" class="sub-num muted">
                          持仓 {{ formatHoldDuration(row.openTime, row.closeTime) }}
                        </span>
                      </div>
                    </template>
                  </el-table-column>
                </el-table>
              </div>

              <div v-else class="table-wrap">
                <el-table
                  v-loading="ordersLoading"
                  :data="filteredOrdersList"
                  class="desk-table"
                  header-cell-class-name="desk-table-header"
                  table-layout="auto"
                  empty-text="暂无委托记录"
                >
                  <el-table-column prop="symbol" label="交易对" min-width="126">
                    <template #default="{ row }">
                      <div class="symbol-cell is-clickable" @click="focusSymbolOnChart(row.symbol)">
                        <span class="symbol-name">{{ row.symbol }}</span>
                        <span v-if="row.leverage" class="mini-chip mini-chip--lev">{{ row.leverage }}x</span>
                        <span v-if="row.isAlgoOrder" class="mini-chip mini-chip--algo">保护</span>
                        <span v-else-if="row.reduceOnly" class="mini-chip mini-chip--neutral">减仓</span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="side" label="方向" width="84" align="center">
                    <template #default="{ row }">
                      <span class="dir-pill" :class="row.side === 'buy' ? 'is-long' : 'is-short'">
                        {{ orderDirectionLabel(row) }}
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="type" label="类型" width="88" align="center">
                    <template #default="{ row }">
                      <span class="nowrap-text">{{ orderTypeLabel(row.type || row.orderType) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="委托 / 均价" min-width="116" align="right">
                    <template #default="{ row }">
                      <div class="stack-cell">
                        <span class="num-text">
                          {{ row.price ? formatCompactNum(row.price) : (row.isAlgoOrder ? '条件触发' : (row.type === 'market' ? '市价' : '-')) }}
                        </span>
                        <span
                          v-if="row.avgFilledPrice && formatCompactNum(row.avgFilledPrice) !== formatCompactNum(row.price || '')"
                          class="sub-num"
                        >
                          均 {{ formatCompactNum(row.avgFilledPrice) }}
                        </span>
                      </div>
                    </template>
                  </el-table-column>
                  <el-table-column prop="quantity" label="数量" min-width="92" align="right">
                    <template #default="{ row }">
                      <span class="num-text">{{ row.quantity === '全仓' ? '全仓' : formatCompactNum(row.quantity) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="止盈 / 止损" min-width="116" align="right">
                    <template #default="{ row }">
                      <div v-if="row.takeProfitPrice || row.stopLossPrice" class="stack-cell">
                        <span v-if="row.takeProfitPrice" class="tpsl-tp">盈 {{ formatCompactNum(row.takeProfitPrice) }}</span>
                        <span v-if="row.stopLossPrice" class="tpsl-sl">损 {{ formatCompactNum(row.stopLossPrice) }}</span>
                      </div>
                      <span v-else class="text-muted">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="盈亏 / 费用" min-width="104" align="right">
                    <template #default="{ row }">
                      <div v-if="row.pnl || row.fee" class="stack-cell">
                        <span v-if="row.pnl" class="num-text" :class="pnlClass(String(row.pnl))">
                          {{ formatSignedMoney(row.pnl) }}
                        </span>
                        <span v-else class="text-muted">-</span>
                        <span v-if="row.fee" class="sub-num">费 {{ formatCompactNum(row.fee) }}</span>
                      </div>
                      <span v-else class="text-muted">-</span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="status" label="状态" width="84" align="center">
                    <template #default="{ row }">
                      <span class="status-chip" :class="`is-${orderStatusBucket(row.status)}`">
                        {{ row.isAlgoOrder ? '策略生效' : orderStatusLabel(row.status) }}
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column prop="createdAt" label="时间" min-width="118" align="right">
                    <template #default="{ row }">
                      <span class="sub-num">{{ formatDate(row.createdAt) }}</span>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="66" fixed="right" align="right">
                    <template #default="{ row }">
                      <el-button
                        v-if="isCancellableOrder(row.status) && !row.isAlgoOrder"
                        type="danger"
                        link
                        size="small"
                        :loading="cancellingOrderId === (row.orderId || row.id)"
                        @click="handleCancelOrder(row)"
                      >
                        撤单
                      </el-button>
                      <span v-else class="text-muted">{{ row.isAlgoOrder ? '保护' : '-' }}</span>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
            </el-tab-pane>

            <el-tab-pane name="pnlCurve">
              <template #label>
                <span class="tab-label-wrap">
                  资金曲线
                </span>
              </template>
              <div class="pnl-curve-toolbar">
                <div class="pnl-curve-headline">
                  <span class="muted-tip">开启后累计盈亏：</span>
                  <span v-if="latestCumulative" class="chart-headline" :class="pnlClass(latestCumulative.cumulative)">
                    {{ formatSignedMoney(latestCumulative.cumulative) }} USDT
                    <span class="chart-headline-rate">({{ formatPercent(latestCumulative.cumulativeRate) }})</span>
                  </span>
                  <span v-else class="muted-tip">暂无净值采样</span>
                </div>
                <div class="pnl-curve-controls">
                  <el-radio-group v-model="profitPeriod" size="small" @change="onProfitPeriodChange">
                    <el-radio-button value="all">全部</el-radio-button>
                    <el-radio-button value="1d">昨天</el-radio-button>
                    <el-radio-button value="7d">近 7 天</el-radio-button>
                    <el-radio-button value="30d">近 30 天</el-radio-button>
                  </el-radio-group>
                  <el-date-picker
                    v-model="profitDateRange"
                    type="daterange"
                    size="small"
                    range-separator="至"
                    start-placeholder="开始"
                    end-placeholder="结束"
                    format="MM-DD"
                    value-format="YYYY-MM-DD"
                    :clearable="true"
                    class="compact-date-picker"
                    @change="onProfitDateRangeChange"
                  />
                </div>
              </div>
              <div ref="chartRef" class="pnl-chart-wrap" />
            </el-tab-pane>
          </el-tabs>
          </section>
        </div>
      </div>

      <!-- 轻量弹窗：运行参数与状态（收纳原顶栏低频系统信息） -->
      <el-dialog v-model="agentInfoVisible" :title="`${agent.name} · 运行参数`" width="420px">
        <div class="agent-info-list">
          <div class="ail-row">
            <span class="ail-key">交易所账号</span>
            <span class="ail-val">
              {{ agent.exchangeId ? `${exchangeLabel(agent.exchange)} · ${agent.exchangeAccountName || '未命名账号'}` : '未绑定' }}
            </span>
          </div>
          <div v-if="liveStatus?.marginMode || liveStatus?.executionMode" class="ail-row">
            <span class="ail-key">保证金与执行</span>
            <span class="ail-val">
              {{ liveStatus?.marginMode === 'cross' ? '全仓' : '逐仓' }}
              · {{ liveStatus?.executionMode === 'live' ? '自动执行' : 'Shadow 演练' }}
            </span>
          </div>
          <div v-if="playbookBrief?.planner_model_name" class="ail-row">
            <span class="ail-key">策略模型</span>
            <span class="ail-val">{{ playbookBrief.planner_model_name }} (v{{ playbookBrief.version }})</span>
          </div>
          <div v-if="agent.status === 'running' && runningDuration" class="ail-row">
            <span class="ail-key">持续运行时长</span>
            <span class="ail-val">{{ runningDuration }}</span>
          </div>
          <div v-if="linkHealthPill" class="ail-row">
            <span class="ail-key">交易所链路</span>
            <span class="ail-val">{{ linkHealthPill.label }}</span>
          </div>
          <div v-if="playbookBrief" class="ail-row">
            <span class="ail-key">当前回撤 / 现金留存</span>
            <span class="ail-val">
              {{ playbookBrief.capital_plan.drawdown_pct.toFixed(2) }}% / {{ playbookBrief.capital_plan.cash_reserve_pct.toFixed(0) }}%
            </span>
          </div>
          <div v-if="playbookBrief" class="ail-row">
            <span class="ail-key">可部署保证金</span>
            <span class="ail-val">{{ formatMoney(playbookBrief.capital_plan.deployable_margin_usdt) }} U</span>
          </div>
          <div v-if="playbookBrief?.next_tactical_review_at" class="ail-row">
            <span class="ail-key">下次策略复核</span>
            <span class="ail-val">{{ formatShortClock(playbookBrief.next_tactical_review_at) }}</span>
          </div>
        </div>
      </el-dialog>

      <!-- 轻量侧滑抽屉：宏观财经日历（不占底部账本 Tab） -->
      <el-drawer v-model="macroDrawerVisible" title="未来 72 小时宏观财经日历" size="420px">
        <div v-if="upcomingMacroEvents.length" class="macro-dock-grid">
          <div
            v-for="(ev, idx) in upcomingMacroEvents"
            :key="ev.event_id || idx"
            class="macro-dock-card"
            :class="{ 'is-tier1': ev.is_tier1_crypto_event }"
          >
            <div class="mdc-top">
              <span class="mdc-cd">{{ formatMacroEventCountdown(ev) }}</span>
              <span class="mdc-time">{{ ev.release_time_bj }}</span>
            </div>
            <div class="mdc-title">{{ ev.title }}</div>
            <div v-if="ev.actual || ev.forecast || ev.previous" class="mdc-nums">
              <span v-if="ev.actual" class="mdc-actual">公布 {{ ev.actual }}</span>
              <span v-if="ev.forecast">预期 {{ ev.forecast }}</span>
              <span v-if="ev.previous">前值 {{ ev.previous }}</span>
            </div>
          </div>
        </div>
        <el-empty v-else description="未来 72 小时暂无高危宏观财经节点" :image-size="44" />
      </el-drawer>

      <!-- 轻量侧滑抽屉：执行提醒审计（替代全宽黄色横幅与底部 Tab） -->
      <el-drawer v-model="missedDrawerVisible" title="执行提醒与巡检记录" size="560px">
        <div class="sub-filter-bar missed-dock-toolbar" style="margin-bottom: 12px">
          <div class="sub-filter-left mdt-filters">
            <el-radio-group v-model="missedCategoryFilter" size="small">
              <el-radio-button v-for="f in missedFilterOptions" :key="f.value" :value="f.value">
                {{ f.label }} {{ f.count }}
              </el-radio-button>
            </el-radio-group>
            <el-checkbox v-model="missedOnlyUnread" size="small" class="mdt-unread-check">仅看未读</el-checkbox>
          </div>
          <div class="sub-filter-right mdt-ops">
            <el-button size="small" plain :loading="missedLoading" @click="fetchMissedExecutions">刷新</el-button>
            <el-button
              v-if="missedSummary.unreadTotal > 0"
              size="small"
              type="primary"
              plain
              :loading="ackingMissed"
              @click="handleAckAllMissed"
            >
              全部已读
            </el-button>
          </div>
        </div>
        <div v-loading="missedLoading" class="missed-list">
          <template v-if="filteredMissedItems.length">
            <div
              v-for="item in filteredMissedItems"
              :key="item.id"
              class="missed-row-card"
              :class="[`is-${item.severity}`, { 'is-acked': item.acknowledged }]"
            >
              <div class="mrc-main">
                <div class="mrc-head">
                  <span class="mrc-sev-pill" :class="`is-${item.severity}`">{{ missedSeverityLabel(item) }}</span>
                  <strong v-if="item.symbol" class="mrc-sym">{{ item.symbol }}</strong>
                  <strong class="mrc-title">{{ item.title }}</strong>
                  <span class="mrc-time">{{ formatDate(item.occurred_at) }}</span>
                </div>
                <div class="mrc-reason">
                  <span>{{ item.reason }}</span>
                </div>
              </div>
              <div class="mrc-actions">
                <el-button
                  v-if="item.action_hint"
                  size="small"
                  :type="item.severity === 'critical' ? 'danger' : 'warning'"
                  plain
                  @click="handleMissedAction(item); missedDrawerVisible = false"
                >
                  {{ item.action_hint.label }}
                </el-button>
                <el-button
                  v-if="!item.acknowledged"
                  size="small"
                  text
                  type="info"
                  @click="handleAckOneMissed(item.id)"
                >
                  已读
                </el-button>
              </div>
            </div>
          </template>
          <el-empty v-else description="近 7 天暂无执行缺口或逾期提醒，运行正常" :image-size="44" />
        </div>
      </el-drawer>

      <!-- 3B. 视图二：CIO 深度作战室 -->
      <div
        v-if="isCioMode"
        v-show="workspaceView === 'warroom'"
        class="warroom-view"
      >
        <AgentPlaybookWarRoom
          ref="warRoomRef"
          :agent-id="agent.id"
          :live-prices="livePriceMap"
          :symbols="agentSymbols"
          :sniper-mode="isSniperMode"
          @playbook-loaded="onPlaybookLoaded"
          @focus-plan="handleFocusPlanFromWarRoom"
          @focus-symbol="handleFocusSymbolFromWarRoom"
          @orders-changed="handleOrdersChangedFromWarRoom"
        />
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, watch, onMounted, computed, onUnmounted, nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Loading, Setting, Refresh, MoreFilled, Bell } from '@element-plus/icons-vue'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import { chartTheme } from '@/styles/chartTheme'
import { agentsApi } from '@/api/agents'
import type {
  ActionPlanItem,
  AgentListItem,
  AgentOperationItem,
  LiveAgentStatusRes,
  MacroCalendarEvent,
  MissedExecutionItem,
  MissedExecutionSummary,
  OperationType,
  ExchangeCode,
  PositionHistoryItem,
  TradingPlaybook,
  WakeupTrigger,
} from '@/api/agents'
import type { PositionListItem } from '@/api/positions'
import type { OrderListItem, OrderStatus } from '@/api/orders'
import AgentPlaybookWarRoom from '@/components/AgentPlaybookWarRoom.vue'
import AgentKlineChart from '@/components/AgentKlineChart.vue'
import ActionPlanCard from '@/components/ActionPlanCard.vue'
import { formatDynamicPrice } from '@/utils/indicators'

const props = defineProps<{
  agentId: string | null
}>()

const emit = defineEmits<{
  'open-strategy': []
  'edit-agent': []
  'delete-agent': []
  'create-agent': []
  'refresh': []
}>()

const loading = ref(false)
const agent = ref<AgentListItem | null>(null)
const liveStatus = ref<LiveAgentStatusRes | null>(null)
const playbookBrief = ref<TradingPlaybook | null>(null)
const toggleLoading = ref(false)
const refreshingAll = ref(false)
const emergencyStopping = ref(false)
const warRoomRef = ref<InstanceType<typeof AgentPlaybookWarRoom>>()
const klineChartRef = ref<InstanceType<typeof AgentKlineChart>>()

const workspaceView = ref<'desk' | 'warroom'>('desk')
const rightRailTab = ref<'plans' | 'operations'>('plans')
const dockTab = ref<'positions' | 'history' | 'pnlCurve'>('history')
const historySubTab = ref<'positions' | 'orders'>('positions')
const macroDrawerVisible = ref(false)
const missedDrawerVisible = ref(false)
const agentInfoVisible = ref(false)

const missedLoading = ref(false)
const ackingMissed = ref(false)
const missedItems = ref<MissedExecutionItem[]>([])
const missedSummary = ref<MissedExecutionSummary>({
  total: 0,
  unreadTotal: 0,
  unreadAlertCount: 0,
  criticalCount: 0,
  warningCount: 0,
  infoCount: 0,
  overdueCount: 0,
  blockedCount: 0,
  deferredCount: 0,
})
const missedCategoryFilter = ref<'all' | 'overdue' | 'blocked' | 'deferred'>('all')
const missedOnlyUnread = ref(false)

const activeChartSymbol = ref<string>('')
const focusedPlanId = ref<string | null>(null)
const livePriceMap = ref<Record<string, number>>({})

const chartRef = ref<HTMLElement | null>(null)
let chartInstance: ECharts | null = null

const profitPeriod = ref('all')
const profitDateRange = ref<[string, string] | null>(null)
const profitCurveData = ref<{
  time: string
  cumulative: number
  cumulativeRate: number
  equity: number | null
  unrealizedPnl: number
  unrealizedRate: number
}[]>([])

const positionsLoading = ref(false)
const ordersLoading = ref(false)
const positionHistoryLoading = ref(false)
const positionHistoryLoaded = ref(false)
const positionHistoryList = ref<PositionHistoryItem[]>([])
const posHistorySideFilter = ref<'all' | 'long' | 'short'>('all')
const posHistoryPnlFilter = ref<'all' | 'win' | 'loss'>('all')
const posHistoryOnlyAgentSymbols = ref(true)
const posHistoryOnlyAfterAgentStart = ref(true)
const posHistoryAgentStartedAt = ref<string | null>(null)

const cancellingOrderId = ref<string | null>(null)
const cancellingAllOrders = ref(false)
const closingPositionKey = ref<string | null>(null)

const positionsList = ref<(PositionListItem & {
  avgPrice?: string | number | null
  markPrice?: string | number | null
  unrealizedPnlRatio?: string | number | null
  leverage?: string
  stopLossPrice?: number
  takeProfitPrice?: number
})[]>([])
const ordersList = ref<OrderListItem[]>([])
const orderStatusFilter = ref<'all' | 'open' | 'filled' | 'cancelled'>('open')

const operationsLoading = ref(false)
const operationsList = ref<AgentOperationItem[]>([])
const operationsPeriod = ref('7d')
const operationsDateRange = ref<[string, string] | null>(null)

const isCioMode = computed(() => agent.value?.strategyConfig?.decisionMode !== 'rule')
const isSniperMode = computed(() => Boolean(agent.value?.strategyConfig?.traderConfig?.sniperMode))

function formatShortClock(iso?: string | null): string {
  if (!iso) return '-'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return '-'
  return dt.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}

const agentMarketEnvironment = computed<'live' | 'sandbox'>(() => {
  const env = liveStatus.value?.environment || agent.value?.exchangeEnvironment
  return env === 'sandbox' ? 'sandbox' : 'live'
})

const warRoomReplanning = computed(() => Boolean((warRoomRef.value as any)?.replanning))

const agentSymbols = computed<string[]>(() => {
  const syms = agent.value?.strategyConfig?.symbols || []
  const cleaned = syms.map((s) => canonSym(s)).filter(Boolean)
  if (cleaned.length) return Array.from(new Set(cleaned))
  const fromPlans = (playbookBrief.value?.action_plans || []).map((p) => canonSym(p.symbol)).filter(Boolean)
  if (fromPlans.length) return Array.from(new Set(fromPlans))
  return ['ETHUSDT']
})

function canonSym(raw?: string | null): string {
  return String(raw || '').trim().toUpperCase().replace(/-SWAP$/i, '').replace(/[-_/]/g, '')
}

function resolveLivePrice(sym: string): number | null {
  const key = canonSym(sym)
  const val = livePriceMap.value[key]
  if (typeof val === 'number' && val > 0) return val
  const pos = positionsList.value.find((p) => canonSym(p.symbol) === key)
  const mark = Number(pos?.markPrice || 0)
  return mark > 0 ? mark : null
}

function onChartPriceUpdated(payload: { symbol: string; price: number; change24h: number | null }) {
  const key = canonSym(payload.symbol)
  if (key && payload.price > 0) {
    livePriceMap.value = { ...livePriceMap.value, [key]: payload.price }
  }
}

function focusSymbolOnChart(symbol: string) {
  const c = canonSym(symbol)
  if (!c) return
  activeChartSymbol.value = c
}

function handleFocusPlanOnChart(plan: ActionPlanItem) {
  focusedPlanId.value = focusedPlanId.value === plan.plan_id ? null : plan.plan_id
  focusSymbolOnChart(plan.symbol)
}

function handleFocusPlanFromWarRoom(plan: ActionPlanItem) {
  focusedPlanId.value = plan.plan_id
  focusSymbolOnChart(plan.symbol)
  workspaceView.value = 'desk'
  rightRailTab.value = 'plans'
}

function handleFocusSymbolFromWarRoom(symbol: string) {
  focusSymbolOnChart(symbol)
  workspaceView.value = 'desk'
  rightRailTab.value = 'plans'
}

const activeWakeupTriggers = computed<WakeupTrigger[]>(() =>
  (playbookBrief.value?.wakeup_triggers || []).filter(
    (wt) => wt.status === 'watching' || wt.status === 'armed',
  ),
)

const recentTriggeredWakeups = computed<WakeupTrigger[]>(() => {
  const fired = (playbookBrief.value?.wakeup_triggers || []).filter((wt) => wt.status === 'triggered')
  return [...fired]
    .sort((a, b) => {
      const ta = a.last_triggered_at ? new Date(a.last_triggered_at).getTime() : 0
      const tb = b.last_triggered_at ? new Date(b.last_triggered_at).getTime() : 0
      return tb - ta
    })
    .slice(0, 2)
})

const railWakeupTriggers = computed<WakeupTrigger[]>(() => [
  ...activeWakeupTriggers.value,
  ...recentTriggeredWakeups.value,
])

function railSentinelStatusText(wt: WakeupTrigger): string {
  if (wt.status === 'triggered') return `已唤醒AI(${wt.trigger_count || 1})`
  if (wt.status === 'armed') return '已破位·未唤醒'
  if (wt.kind === 'breakout_retest') return '未唤醒·待破位'
  if (wt.kind === 'candle_close') return `未唤醒·${(wt.timeframe || '1h').toUpperCase()}收线`
  if (wt.kind === 'scheduled_time') return '未唤醒·定时'
  return '未唤醒·触价'
}

function railSentinelProgressHint(
  wt: WakeupTrigger,
): { tone: 'triggered' | 'ready' | 'armed' | 'waiting'; text: string } | null {
  if (wt.status === 'triggered') {
    const t = wt.last_triggered_at
      ? new Date(wt.last_triggered_at).toLocaleString('zh-CN', {
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        })
      : ''
    return {
      tone: 'triggered',
      text: t ? `已于 ${t} 唤醒 AI` : '已唤醒 AI 执行复核',
    }
  }
  const livePx = wt.symbol ? resolveLivePrice(wt.symbol) : null
  if (wt.status === 'armed') {
    return {
      tone: 'armed',
      text: `已破位，待回抽 ${formatDynamicPrice(wt.retest_zone_low)}-${formatDynamicPrice(wt.retest_zone_high)}`,
    }
  }
  if (wt.kind === 'candle_close' && livePx && wt.target_price && wt.target_price > 0) {
    const isAbove = wt.direction !== 'below'
    const satisfied = isAbove ? livePx >= wt.target_price : livePx <= wt.target_price
    if (satisfied) {
      return {
        tone: 'ready',
        text: `现价已达标，等下根 ${(wt.timeframe || '1h').toUpperCase()} 整点收线`,
      }
    }
    const pct = ((wt.target_price - livePx) / livePx) * 100
    return {
      tone: 'waiting',
      text: `距 ${formatDynamicPrice(wt.target_price)} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)`,
    }
  }
  if (wt.kind === 'breakout_retest' && livePx && wt.break_level && wt.break_level > 0) {
    const isBelow = wt.break_direction !== 'above'
    const crossed = isBelow ? livePx <= wt.break_level : livePx >= wt.break_level
    if (crossed) {
      return {
        tone: 'ready',
        text: wt.require_break_close
          ? `现价已破位，等 ${(wt.timeframe || '15m').toUpperCase()} 收盘确认`
          : `现价已触达破位位，待下轮巡检`,
      }
    }
    const pct = ((wt.break_level - livePx) / livePx) * 100
    return {
      tone: 'waiting',
      text: `距破位 ${formatDynamicPrice(wt.break_level)} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)`,
    }
  }
  if (wt.kind === 'price_cross' && livePx && wt.target_price && wt.target_price > 0) {
    const pct = ((wt.target_price - livePx) / livePx) * 100
    return {
      tone: 'waiting',
      text: `距 ${formatDynamicPrice(wt.target_price)} (${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%)`,
    }
  }
  if (wt.kind === 'scheduled_time' && wt.wake_at) {
    const diffMin = Math.round((new Date(wt.wake_at).getTime() - Date.now()) / 60000)
    if (!Number.isNaN(diffMin)) {
      if (diffMin <= 0) return { tone: 'ready', text: '已到唤醒时间，待下轮巡检' }
      const h = Math.floor(diffMin / 60)
      const m = diffMin % 60
      return { tone: 'waiting', text: h > 0 ? `倒计时 ${h}h ${m}m` : `倒计时 ${m}m` }
    }
  }
  return null
}

async function triggerQuickReplan(scope: 'tactical' | 'strategic') {
  if (!warRoomRef.value) return
  await warRoomRef.value.handleReplan(scope)
  await fetchMissedExecutions()
}

async function handleQuickPlanAction(planId: string, action: 'pause' | 'resume' | 'void') {
  if (!warRoomRef.value) return
  await warRoomRef.value.handlePlanAction(planId, action)
  await fetchMissedExecutions()
}

async function handleOrdersChangedFromWarRoom() {
  await Promise.all([fetchOrders(), fetchPositions(), fetchOperations(), fetchMissedExecutions()])
}

const unreadUrgentMissedItems = computed<MissedExecutionItem[]>(() =>
  missedItems.value.filter(
    (it) => !it.acknowledged && (it.severity === 'critical' || it.severity === 'warning'),
  ),
)

const missedFilterOptions = computed(() => [
  { value: 'all' as const, label: '全部', count: missedSummary.value.total },
  { value: 'overdue' as const, label: '逾期漏跑', count: missedSummary.value.overdueCount },
  { value: 'blocked' as const, label: '拦截失败', count: missedSummary.value.blockedCount },
  { value: 'deferred' as const, label: '暂缓过期', count: missedSummary.value.deferredCount },
])

const filteredMissedItems = computed<MissedExecutionItem[]>(() =>
  missedItems.value.filter((it) => {
    if (missedOnlyUnread.value && it.acknowledged) return false
    if (missedCategoryFilter.value !== 'all' && it.category !== missedCategoryFilter.value) return false
    return true
  }),
)

function getPlanMissedNotice(planId: string): { severity: 'critical' | 'warning' | 'info'; reason: string } | null {
  const hit = missedItems.value.find(
    (it) => it.plan_id === planId && !it.acknowledged && (it.severity === 'critical' || it.severity === 'warning'),
  )
  if (!hit) return null
  return { severity: hit.severity, reason: hit.reason }
}

function missedSeverityLabel(item: MissedExecutionItem): string {
  if (item.severity === 'critical') return '执行故障'
  if (item.category === 'overdue') return '逾期未跑'
  if (item.category === 'blocked') return '拦截未挂'
  return '暂缓/放弃'
}

async function fetchMissedExecutions() {
  if (!props.agentId) {
    missedItems.value = []
    return
  }
  missedLoading.value = true
  try {
    const res = await agentsApi.getMissedExecutions(props.agentId, { days: 7, limit: 60 })
    missedItems.value = res?.items ?? []
    if (res?.summary) {
      missedSummary.value = res.summary
    }
  } catch {
    // 静默忽略单次巡检失败
  } finally {
    missedLoading.value = false
  }
}

async function handleAckOneMissed(alertId: string) {
  if (!props.agentId) return
  try {
    await agentsApi.ackMissedExecutions(props.agentId, { alertIds: [alertId] })
    await fetchMissedExecutions()
  } catch (e: any) {
    ElMessage.error(e?.message || '标记已读失败')
  }
}

async function handleAckAllMissed() {
  if (!props.agentId) return
  ackingMissed.value = true
  try {
    await agentsApi.ackMissedExecutions(props.agentId, { ackAll: true })
    ElMessage.success('已将当前未执行提醒全部标为已读')
    await fetchMissedExecutions()
  } catch (e: any) {
    ElMessage.error(e?.message || '操作失败')
  } finally {
    ackingMissed.value = false
  }
}

async function handleMissedAction(item: MissedExecutionItem) {
  const hint = item.action_hint
  if (!hint) return
  if (hint.type === 'start_agent') {
    if (agent.value && agent.value.status !== 'running') {
      await handleToggle()
      await fetchMissedExecutions()
    }
    return
  }
  if (hint.type === 'replan_tactical') {
    await triggerQuickReplan('tactical')
    return
  }
  if (hint.type === 'replan_strategic') {
    await triggerQuickReplan('strategic')
    return
  }
  if (hint.type === 'open_strategy') {
    emit('open-strategy')
    return
  }
  if (hint.type === 'open_warroom') {
    workspaceView.value = 'warroom'
    return
  }
  if (hint.type === 'focus_plan') {
    const targetPlan = (playbookBrief.value?.action_plans || []).find((p) => p.plan_id === (hint.plan_id || item.plan_id))
    if (targetPlan) {
      handleFocusPlanFromWarRoom(targetPlan)
    } else if (item.symbol) {
      focusSymbolOnChart(item.symbol)
    }
  }
}

const liveUnrealizedPnl = computed<number>(() => {
  if (positionsList.value.length > 0) {
    return positionsList.value.reduce((acc, p) => acc + (parseFloat(String(p.unrealizedPnl || '0')) || 0), 0)
  }
  return 0
})

const linkHealthPill = computed<{
  level: 'ok' | 'warn' | 'err'
  label: string
  tooltip: string
} | null>(() => {
  const st = liveStatus.value
  const h = st?.okxHealth
  if (!st && !h) return null

  const errs = Number(st?.consecutiveErrors || 0)
  const netFails = Number(h?.consecutiveFailures || 0)
  const avgMs = h?.avgLatencyMs ?? h?.lastLatencyMs ?? null
  const tickMs = st?.lastTickDurationMs ?? null
  const timeouts = Number(h?.totalTimeouts || 0)

  let level: 'ok' | 'warn' | 'err' = 'ok'
  let label = avgMs != null ? `OKX ${Math.round(avgMs)}ms` : '链路就绪'

  if (st?.state === 'cooldown' || errs >= 3 || netFails >= 3) {
    level = 'err'
    label = st?.state === 'cooldown' ? '冷却中' : `链路异常(${Math.max(errs, netFails)})`
  } else if (errs > 0 || netFails > 0 || (avgMs != null && avgMs > 1500)) {
    level = 'warn'
    label = avgMs != null ? `OKX ${Math.round(avgMs)}ms · 波动` : '链路波动'
  }

  const parts: string[] = []
  if (avgMs != null) parts.push(`OKX 均延迟 ${Math.round(avgMs)}ms`)
  if (tickMs != null) parts.push(`最近轮次耗时 ${(tickMs / 1000).toFixed(1)}s`)
  if (st?.lastSuccessTime) parts.push(`最近正常心跳 ${new Date(st.lastSuccessTime).toLocaleTimeString('zh-CN', { hour12: false })}`)
  parts.push(`累计超时 ${timeouts} 次`)
  if (st?.lastError) parts.push(`最近告警: ${st.lastError}`)
  else if (h?.lastError && netFails > 0) parts.push(`最近网络异常: ${h.lastError}`)

  return { level, label, tooltip: parts.join(' ｜ ') }
})

const upcomingMacroEvents = computed<MacroCalendarEvent[]>(() => {
  const list = playbookBrief.value?.macro_calendar_events || []
  const nowSec = Math.floor(Date.now() / 1000)
  return [...list]
    .filter((ev) => !ev.timestamp || (ev.timestamp >= nowSec - 6 * 3600 && ev.timestamp <= nowSec + 72 * 3600))
    .sort((a, b) => {
      const aTier = a.is_tier1_crypto_event ? 0 : 1
      const bTier = b.is_tier1_crypto_event ? 0 : 1
      if (aTier !== bTier) return aTier - bTier
      return (a.timestamp || 0) - (b.timestamp || 0)
    })
    .slice(0, 8)
})

const imminentMacroEvent = computed<MacroCalendarEvent | null>(() => {
  const list = playbookBrief.value?.macro_calendar_events || []
  const nowMs = Date.now()
  const candidates = list
    .filter((ev) => ev.is_tier1_crypto_event && ev.timestamp)
    .filter((ev) => {
      const diffMin = (ev.timestamp! * 1000 - nowMs) / 60000
      return diffMin > -30 && diffMin <= 720
    })
    .sort((a, b) => (a.timestamp || 0) - (b.timestamp || 0))
  return candidates[0] ?? null
})

const imminentMacroCountdown = computed(() => {
  const ev = imminentMacroEvent.value
  return ev ? formatMacroEventCountdown(ev) : ''
})

function formatMacroEventCountdown(ev: MacroCalendarEvent): string {
  if (!ev.timestamp) return '近期'
  const diffMin = Math.round((ev.timestamp * 1000 - Date.now()) / 60000)
  if (diffMin > 0) {
    const h = Math.floor(diffMin / 60)
    const m = diffMin % 60
    return h > 0 ? `距今 ${h}h ${m}m` : `距今仅 ${m}m`
  }
  return `刚公布 ${Math.abs(diffMin)}m前`
}

function onPlaybookLoaded(pb: TradingPlaybook | null) {
  playbookBrief.value = pb
}

function jumpToDeskTab(tab: 'positions' | 'history' | 'pnlCurve') {
  workspaceView.value = 'desk'
  dockTab.value = tab
}

function handleMoreCommand(cmd: string) {
  if (cmd === 'info') agentInfoVisible.value = true
  else if (cmd === 'manual') warRoomRef.value?.openManualDrawer()
  else if (cmd === 'trigger') warRoomRef.value?.openTriggerDialog(activeChartSymbol.value)
  else if (cmd === 'directive') warRoomRef.value?.openDirectiveDialog()
  else if (cmd === 'edit') emit('edit-agent')
  else if (cmd === 'create') emit('create-agent')
  else if (cmd === 'delete') emit('delete-agent')
  else if (cmd === 'emergency') handleEmergencyStopAndClose()
}

const heroDotColumns = computed(() => {
  const totalCols = 20
  const curve = profitCurveData.value
  if (curve.length >= 4) {
    const vals = curve.slice(-totalCols).map((p) => Number(p.cumulative || 0))
    const minV = Math.min(...vals)
    const maxV = Math.max(...vals)
    const span = maxV - minV
    const padded = Array.from({ length: totalCols }, (_, i) => {
      const idx = i - (totalCols - vals.length)
      if (idx < 0) return { levels: 1, active: false }
      const ratio = span > 1e-6 ? (vals[idx] - minV) / span : 0.4
      const levels = Math.max(1, Math.min(5, Math.round(1 + ratio * 4)))
      return { levels, active: i >= totalCols - 6 }
    })
    return padded
  }
  const fallbackHeights = [2, 3, 2, 1, 2, 3, 2, 4, 2, 3, 2, 5, 4, 3, 4, 2, 3, 2, 4, 3]
  return fallbackHeights.map((levels, i) => ({
    levels,
    active: i >= 10 && i <= 15,
  }))
})

function biasLabel(b?: string): string {
  if (b === 'bullish') return '看多'
  if (b === 'bearish') return '看空'
  return '中性震荡'
}

const posHistoryEmptyText = computed(() => {
  if (posHistoryOnlyAfterAgentStart.value) {
    if (!posHistoryAgentStartedAt.value) {
      return 'Agent 尚未开启，暂无开启后的历史仓位（取消勾选「仅开启后」可查看账户历史）'
    }
    return `暂无开启 Agent（${formatDate(posHistoryAgentStartedAt.value)}）之后的历史已平仓位`
  }
  return '暂无历史已平仓位'
})

const filteredPositionHistory = computed(() =>
  positionHistoryList.value.filter((item) => {
    if (posHistorySideFilter.value !== 'all' && item.side !== posHistorySideFilter.value) return false
    const pnl = parseFloat(String(item.realizedPnl || '0'))
    if (posHistoryPnlFilter.value === 'win' && !(pnl > 0)) return false
    if (posHistoryPnlFilter.value === 'loss' && !(pnl < 0)) return false
    return true
  })
)

const filteredPosHistoryStats = computed(() => {
  const list = filteredPositionHistory.value
  let winCount = 0
  let lossCount = 0
  let totalPnl = 0
  for (const item of list) {
    const pnl = parseFloat(String(item.realizedPnl || '0')) || 0
    totalPnl += pnl
    if (pnl > 0) winCount += 1
    else if (pnl < 0) lossCount += 1
  }
  const total = list.length
  const winRate = total > 0 ? Number(((winCount / total) * 100).toFixed(1)) : 0
  return { total, winCount, lossCount, winRate, totalPnl }
})

function closeTypeLabel(t?: string): string {
  const map: Record<string, string> = {
    closed: '全部平仓',
    partially_closed: '部分平仓',
    liquidated: '强平',
    partial_liquidated: '部分强平',
    adl: 'ADL减仓',
    delivery: '交割',
  }
  return map[String(t || '').toLowerCase()] ?? '已平仓'
}

function closeTypeTagType(t?: string): 'success' | 'warning' | 'danger' | 'info' {
  const k = String(t || '').toLowerCase()
  if (k === 'liquidated' || k === 'partial_liquidated' || k === 'adl') return 'danger'
  if (k === 'partially_closed') return 'warning'
  return 'info'
}

function formatHoldDuration(openIso?: string | null, closeIso?: string | null): string {
  if (!openIso || !closeIso) return '-'
  const ms = Math.max(0, new Date(closeIso).getTime() - new Date(openIso).getTime())
  if (Number.isNaN(ms)) return '-'
  const totalMin = Math.floor(ms / 60000)
  if (totalMin < 1) return '<1分'
  const days = Math.floor(totalMin / 1440)
  const hours = Math.floor((totalMin % 1440) / 60)
  const mins = totalMin % 60
  if (days > 0) return `${days}天${hours}时`
  if (hours > 0) return `${hours}时${mins}分`
  return `${mins}分`
}

function orderStatusBucket(status?: string): 'open' | 'filled' | 'cancelled' | 'other' {
  const s = String(status || '').toLowerCase()
  if (s === 'open' || s === 'live' || s === 'pending' || s === 'partial' || s === 'partially_filled') return 'open'
  if (s === 'filled') return 'filled'
  if (s === 'cancelled' || s === 'canceled') return 'cancelled'
  return 'other'
}

const orderStatusCounts = computed(() => ({
  all: ordersList.value.length,
  open: ordersList.value.filter((o) => orderStatusBucket(o.status) === 'open').length,
  filled: ordersList.value.filter((o) => orderStatusBucket(o.status) === 'filled').length,
  cancelled: ordersList.value.filter((o) => orderStatusBucket(o.status) === 'cancelled').length,
}))

const filteredOrdersList = computed(() => {
  if (orderStatusFilter.value === 'all') return ordersList.value
  return ordersList.value.filter((o) => orderStatusBucket(o.status) === orderStatusFilter.value)
})

const activeOpenOrdersCount = computed(() =>
  ordersList.value.filter((o) => isCancellableOrder(o.status) && !o.isAlgoOrder).length
)

const runningDuration = computed(() => {
  if (!agent.value?.lastRunAt || agent.value.status !== 'running') return ''
  const start = new Date(agent.value.lastRunAt).getTime()
  const diff = Math.max(0, Date.now() - start)
  const days = Math.floor(diff / (1000 * 60 * 60 * 24))
  const hours = Math.floor((diff % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60))
  const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60))
  if (days > 0) return `${days}天${hours}时`
  if (hours > 0) return `${hours}时${minutes}分`
  return `${minutes}分`
})

function exchangeLabel(code?: ExchangeCode): string {
  if (!code) return '-'
  const map: Record<ExchangeCode, string> = { binance: 'Binance', okx: 'OKX', bybit: 'Bybit' }
  return map[code] ?? code
}

function operationTypeLabel(t: OperationType): string {
  const map: Record<OperationType, string> = {
    open_long: '开多',
    open_short: '开空',
    close_long: '平多',
    close_short: '平空',
    adjust: '调仓',
    cancel_order: '撤单',
    other: '系统',
  }
  return map[t] ?? t
}

function orderTypeLabel(t?: string): string {
  const key = String(t || '').toLowerCase()
  if (key === 'market') return '市价'
  if (key === 'limit') return '限价'
  if (key === 'oco') return '止盈止损'
  if (key === 'conditional') return '条件单'
  return key || '-'
}

function orderDirectionLabel(row: OrderListItem): string {
  const act = String(row.action || '').toLowerCase()
  if (act === 'open_long') return '开多'
  if (act === 'open_short') return '开空'
  if (act === 'close_long' || act === 'reduce_long') return '平多'
  if (act === 'close_short' || act === 'reduce_short') return '平空'
  if (row.reduceOnly) return row.side === 'buy' ? '平空' : '平多'
  return row.side === 'buy' ? '买' : '卖'
}

function formatCompactNum(s: string | number | null | undefined): string {
  if (s === null || s === undefined || s === '') return '-'
  const n = parseFloat(String(s))
  if (Number.isNaN(n)) return String(s)
  const fixed = Math.abs(n) >= 100 ? n.toFixed(2) : Math.abs(n) >= 1 ? n.toFixed(4) : n.toFixed(6)
  return fixed.replace(/\.?0+$/, '') || '0'
}

function isCancellableOrder(status?: string): boolean {
  const s = String(status || '').toLowerCase()
  return s === 'open' || s === 'live' || s === 'pending' || s === 'partial' || s === 'partially_filled'
}

function orderStatusLabel(s: OrderStatus | string): string {
  const key = String(s || '').toLowerCase()
  const map: Record<string, string> = {
    open: '挂单中',
    live: '挂单中',
    pending: '待成交',
    partial: '部分成交',
    partially_filled: '部分成交',
    filled: '已成交',
    cancelled: '已撤销',
    canceled: '已撤销',
    failed: '失败',
  }
  return map[key] ?? String(s || '-')
}

function formatDate(iso?: string): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}

function formatNum(s: string | number): string {
  const n = parseFloat(String(s))
  if (Number.isNaN(n)) return String(s)
  if (n >= 1) return n.toFixed(4)
  return n.toFixed(8)
}

function formatMoney(s: string | number | undefined): string {
  if (s === undefined) return '-'
  const n = parseFloat(String(s))
  if (Number.isNaN(n)) return String(s)
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function formatPercent(s: string | number | undefined): string {
  if (s === undefined) return '-'
  const n = parseFloat(String(s))
  if (Number.isNaN(n)) return String(s)
  const sign = n >= 0 ? '+' : ''
  return `${sign}${n.toFixed(2)}%`
}

function pnlClass(pnl: string | number | undefined): string {
  if (pnl === undefined) return ''
  const n = parseFloat(String(pnl))
  if (Number.isNaN(n)) return ''
  if (n > 0) return 'text-profit'
  if (n < 0) return 'text-loss'
  return ''
}

function formatSignedMoney(s: string | number | undefined): string {
  if (s === undefined) return '-'
  const n = parseFloat(String(s))
  if (Number.isNaN(n)) return String(s)
  const sign = n >= 0 ? '+' : ''
  return `${sign}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function formatChartTime(iso: string): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}

const latestCumulative = computed(() => {
  const pts = profitCurveData.value
  if (!pts.length) return null
  const last = pts[pts.length - 1]
  return {
    cumulative: last.cumulative,
    cumulativeRate: last.cumulativeRate,
    equity: last.equity,
  }
})

function renderChart() {
  if (!chartRef.value || !profitCurveData.value.length) return
  if (chartInstance) chartInstance.dispose()
  chartInstance = echarts.init(chartRef.value, chartTheme)
  const times = profitCurveData.value.map((p) => formatChartTime(p.time))
  const pnlValues = profitCurveData.value.map((p) => p.cumulative)
  const lastPnl = pnlValues[pnlValues.length - 1] ?? 0
  const lineColor = lastPnl >= 0 ? '#16A34A' : '#DC2626'
  const areaTop = lastPnl >= 0 ? 'rgba(22, 163, 74, 0.14)' : 'rgba(220, 38, 38, 0.14)'

  chartInstance.setOption({
    grid: { left: 56, right: 18, top: 18, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'rgba(15, 23, 42, 0.94)',
      borderColor: 'rgba(148, 163, 184, 0.2)',
      textStyle: { color: '#F8FAFC', fontSize: 12 },
      formatter(params: any) {
        const items = Array.isArray(params) ? params : [params]
        const idx = items[0]?.dataIndex ?? 0
        const raw = profitCurveData.value[idx]
        if (!raw) return ''
        const cumSign = raw.cumulative > 0 ? '+' : ''
        const rateSign = raw.cumulativeRate > 0 ? '+' : ''
        const uplSign = raw.unrealizedPnl > 0 ? '+' : ''
        const lines = [
          formatChartTime(raw.time),
          `累计盈亏：${cumSign}${raw.cumulative.toFixed(2)} USDT (${rateSign}${raw.cumulativeRate.toFixed(2)}%)`,
        ]
        if (raw.equity !== null && raw.equity > 0) {
          lines.push(`账户总权益：${raw.equity.toFixed(2)} USDT`)
        }
        lines.push(`当时持仓浮盈：${uplSign}${raw.unrealizedPnl.toFixed(2)} USDT`)
        return lines.join('<br/>')
      },
    },
    xAxis: {
      type: 'category',
      data: times,
      axisLabel: { color: '#64748B', fontSize: 11 },
      axisLine: { lineStyle: { color: '#E2E8F0' } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: {
        color: '#64748B',
        fontSize: 11,
        formatter: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(0)}`,
      },
      splitLine: { lineStyle: { color: '#F1F5F9' } },
    },
    series: [
      {
        name: '累计盈亏',
        type: 'line',
        smooth: true,
        data: pnlValues,
        showSymbol: false,
        lineStyle: { width: 2, color: lineColor },
        areaStyle: { color: areaTop },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: '#CBD5E1', type: 'dashed' },
          data: [{ yAxis: 0 }],
        },
      },
    ],
  })
}

async function fetchAgent() {
  if (!props.agentId) {
    agent.value = null
    return
  }
  loading.value = true
  try {
    agent.value = await agentsApi.getById(props.agentId)
  } catch (e: any) {
    ElMessage.error(e?.message ?? '加载失败')
    agent.value = null
  } finally {
    loading.value = false
  }
}

async function fetchProfitCurve() {
  if (!props.agentId) return
  try {
    const params: Record<string, string> = {}
    if (profitDateRange.value && profitDateRange.value[0] && profitDateRange.value[1]) {
      params.startDate = profitDateRange.value[0]
      params.endDate = profitDateRange.value[1]
    } else {
      params.period = profitPeriod.value
    }
    const res = await agentsApi.getProfitCurve(props.agentId, params)
    const fallbackInitCap = Number(agent.value?.strategyConfig?.initialCapital ?? 0)
    profitCurveData.value = (res.points || []).map((p) => {
      const eq = p.equity != null && p.equity !== '' ? parseFloat(p.equity) : null
      const cum =
        p.cumulative != null && p.cumulative !== ''
          ? parseFloat(p.cumulative)
          : eq !== null && fallbackInitCap > 0
            ? eq - fallbackInitCap
            : parseFloat(p.unrealizedPnl ?? '0')
      const baseEq = eq !== null && eq - cum > 0 ? eq - cum : fallbackInitCap
      const cumRate =
        p.cumulativeRate != null && p.cumulativeRate !== ''
          ? parseFloat(p.cumulativeRate)
          : baseEq > 0
            ? (cum / baseEq) * 100
            : 0
      return {
        time: p.time,
        cumulative: Number.isFinite(cum) ? cum : 0,
        cumulativeRate: Number.isFinite(cumRate) ? cumRate : 0,
        equity: eq !== null && Number.isFinite(eq) ? eq : null,
        unrealizedPnl: parseFloat(p.unrealizedPnl ?? '0') || 0,
        unrealizedRate: parseFloat(p.unrealizedPnlRate ?? '0') || 0,
      }
    })
    if (dockTab.value === 'pnlCurve') {
      await nextTick()
      renderChart()
    }
  } catch {
    profitCurveData.value = []
  }
}

function onProfitPeriodChange() {
  profitDateRange.value = null
  fetchProfitCurve()
}

function onProfitDateRangeChange(val: [string, string] | null) {
  if (val && val[0] && val[1]) {
    profitPeriod.value = ''
  }
  fetchProfitCurve()
}

async function fetchPositions() {
  if (!props.agentId) return
  positionsLoading.value = true
  try {
    const res = await agentsApi.getPositions(props.agentId)
    positionsList.value = res.list || []
    if (positionsList.value.length > 0 && dockTab.value === 'history') {
      dockTab.value = 'positions'
    }
  } catch {
    positionsList.value = []
  } finally {
    positionsLoading.value = false
  }
}

async function fetchOrders() {
  if (!props.agentId) return
  ordersLoading.value = true
  try {
    const res = await agentsApi.getOrders(props.agentId, { page: 1, pageSize: 50 })
    ordersList.value = res.list || []
  } catch {
    ordersList.value = []
  } finally {
    ordersLoading.value = false
  }
}

async function fetchPositionHistory() {
  if (!props.agentId) return
  positionHistoryLoading.value = true
  try {
    const res = await agentsApi.getPositionHistory(props.agentId, {
      limit: 50,
      onlyAgentSymbols: posHistoryOnlyAgentSymbols.value,
      onlyAfterAgentStart: posHistoryOnlyAfterAgentStart.value,
    })
    positionHistoryList.value = res.list || []
    posHistoryAgentStartedAt.value = res.agentStartedAt ?? null
    positionHistoryLoaded.value = true
  } catch {
    positionHistoryList.value = []
  } finally {
    positionHistoryLoading.value = false
  }
}

async function fetchOperations() {
  if (!props.agentId) return
  operationsLoading.value = true
  try {
    const params: Record<string, string | number> = { limit: 50 }
    if (operationsDateRange.value && operationsDateRange.value[0] && operationsDateRange.value[1]) {
      params.startDate = operationsDateRange.value[0]
      params.endDate = operationsDateRange.value[1]
    } else if (operationsPeriod.value) {
      params.period = operationsPeriod.value
    }
    const res = await agentsApi.getOperations(props.agentId, params)
    operationsList.value = res.list || []
  } catch {
    operationsList.value = []
  } finally {
    operationsLoading.value = false
  }
}

function onOperationsPeriodChange() {
  operationsDateRange.value = null
  fetchOperations()
}

async function handleToggle() {
  if (!agent.value) return
  toggleLoading.value = true
  try {
    const api = agent.value.status === 'running' ? agentsApi.stop : agentsApi.start
    const res = await api(agent.value.id)
    ElMessage.success(res.message ?? (agent.value.status === 'running' ? '已停止' : '已启动'))
    emit('refresh')
    await Promise.all([fetchAgent(), fetchPositionHistory()])
  } catch (e: any) {
    ElMessage.error(e?.message ?? '操作失败')
  } finally {
    toggleLoading.value = false
  }
}

async function fetchLiveStatus() {
  if (!props.agentId) {
    liveStatus.value = null
    return
  }
  try {
    liveStatus.value = await agentsApi.getLiveStatus(props.agentId)
  } catch {
    liveStatus.value = null
  }
}

async function handleCancelOrder(row: OrderListItem) {
  if (!agent.value) return
  const oid = String(row.orderId || row.id || '')
  if (!oid) return
  try {
    await ElMessageBox.confirm(
      `确认撤销 ${row.symbol} ${row.side === 'buy' ? '买入' : '卖出'}委托（数量 ${formatNum(row.quantity)}${row.price ? `，价格 ${formatNum(row.price)}` : ''}）？`,
      '撤单确认',
      { type: 'warning', confirmButtonText: '确认撤单', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  cancellingOrderId.value = oid
  try {
    await agentsApi.cancelOrder(agent.value.id, {
      symbol: row.symbol,
      orderId: oid,
      instId: row.instId,
    })
    ElMessage.success('撤单成功')
    await Promise.all([fetchOrders(), fetchPositions(), fetchOperations(), warRoomRef.value?.refresh()])
  } catch (e: any) {
    ElMessage.error(e?.message ?? '撤单失败')
  } finally {
    cancellingOrderId.value = null
  }
}

async function handleCancelAllOrders() {
  if (!agent.value) return
  try {
    await ElMessageBox.confirm(
      `确认撤销当前 ${activeOpenOrdersCount.value} 笔全部未成交挂单？`,
      '一键全撤确认',
      { type: 'warning', confirmButtonText: '确认全撤', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  cancellingAllOrders.value = true
  try {
    const res = await agentsApi.cancelAllOrders(agent.value.id)
    ElMessage.success(res?.cancelledIds?.length ? `已撤销 ${res.cancelledIds.length} 笔委托` : '无可撤销委托')
    await Promise.all([fetchOrders(), fetchPositions(), fetchOperations(), warRoomRef.value?.refresh()])
  } catch (e: any) {
    ElMessage.error(e?.message ?? '一键撤单失败')
  } finally {
    cancellingAllOrders.value = false
  }
}

async function handleClosePosition(row: PositionListItem, ratio: number) {
  if (!agent.value) return
  const side = row.side === 'short' ? 'short' : 'long'
  const label = ratio >= 0.999 ? '市价全平' : `市价平仓 ${Math.round(ratio * 100)}%`
  try {
    await ElMessageBox.confirm(
      `确认对 ${row.symbol}（${side === 'long' ? '多仓' : '空仓'}，数量 ${formatNum(row.quantity)}）执行「${label}」？`,
      `${label}确认`,
      { type: 'warning', confirmButtonText: `确认${label}`, cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  const key = `${row.symbol}:${side}:${ratio}`
  closingPositionKey.value = key
  try {
    await agentsApi.closePosition(agent.value.id, {
      symbol: row.symbol,
      side,
      ratio,
    })
    ElMessage.success(`${label}成功`)
    await Promise.all([fetchPositions(), fetchOrders(), fetchOperations(), warRoomRef.value?.refresh()])
  } catch (e: any) {
    ElMessage.error(e?.message ?? `${label}失败`)
  } finally {
    closingPositionKey.value = null
  }
}

async function handleEmergencyStopAndClose() {
  if (!agent.value) return
  try {
    await ElMessageBox.confirm(
      '将立即撤销该 Agent 授权标的全部挂单并按市价平掉全部合约持仓，同时停止 Agent。确认执行？',
      '急停并平仓确认',
      { type: 'warning', confirmButtonText: '确认急停平仓', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  emergencyStopping.value = true
  try {
    const res = await agentsApi.stop(agent.value.id, { closePositions: true })
    ElMessage.success(res.message ?? '已急停并平仓')
    emit('refresh')
    await loadAllData()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '急停平仓失败')
  } finally {
    emergencyStopping.value = false
  }
}

async function loadAllData() {
  refreshingAll.value = true
  positionHistoryLoaded.value = false
  posHistoryAgentStartedAt.value = null
  try {
    await fetchAgent()
    if (agent.value) {
      const tasks: Promise<unknown>[] = [
        fetchLiveStatus(),
        fetchMissedExecutions(),
        fetchProfitCurve(),
        fetchPositions(),
        fetchOrders(),
        fetchPositionHistory(),
        fetchOperations(),
        warRoomRef.value?.refresh() ?? Promise.resolve(),
        klineChartRef.value?.refresh() ?? Promise.resolve(),
      ]
      await Promise.all(tasks)
    }
  } finally {
    refreshingAll.value = false
  }
}

watch(dockTab, async (tab) => {
  if (tab === 'history' && !positionHistoryLoaded.value && props.agentId) {
    fetchPositionHistory()
  }
  if (tab === 'pnlCurve') {
    await nextTick()
    renderChart()
    chartInstance?.resize()
  }
})

watch(workspaceView, async (v) => {
  if (v === 'desk') {
    await nextTick()
    klineChartRef.value?.resize()
    if (dockTab.value === 'pnlCurve') {
      chartInstance?.resize()
    }
  }
})

watch(
  () => props.agentId,
  () => {
    playbookBrief.value = null
    focusedPlanId.value = null
    activeChartSymbol.value = ''
    loadAllData()
  },
  { immediate: true }
)

function handleResize() {
  chartInstance?.resize()
  klineChartRef.value?.resize()
}

onMounted(() => {
  window.addEventListener('resize', handleResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
  chartInstance?.dispose()
})

defineExpose({ refresh: loadAllData })
</script>

<style scoped>
.agent-monitor {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  max-width: 1720px;
  margin: 0 auto;
}

.empty-state {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--color-bg-card);
  border-radius: 14px;
  border: 1px solid var(--color-border);
  min-height: 360px;
}

.loading-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--color-text-muted);
  font-size: 14px;
}

/* 1. 极简顶栏 */
.command-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: nowrap;
  gap: 12px;
  padding: 2px 0;
  background: transparent;
}

.command-left {
  display: flex;
  align-items: center;
  flex: 1 1 0;
  flex-wrap: nowrap;
  gap: 8px;
  min-width: 0;
}

.command-center {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.command-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex: 1 1 0;
  flex-wrap: nowrap;
  gap: 8px;
}

@media (max-width: 1120px) {
  .command-bar {
    flex-wrap: wrap;
  }
  .command-left,
  .command-right {
    flex: auto;
    flex-wrap: wrap;
  }
}

.standalone-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.agent-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.status-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.status-dot.is-running {
  background: #16A34A;
  box-shadow: 0 0 0 3px rgba(22, 163, 74, 0.14);
}

.status-dot.is-stopped {
  background: #A1A1AA;
}

.env-badge {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  white-space: nowrap;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 600;
}

.env-badge.is-sandbox {
  background: #FFFBEB;
  color: #B45309;
  border: 1px solid #FEF3C7;
}

.env-badge.is-live {
  background: #F4F4F5;
  color: #3F3F46;
  border: 1px solid #E4E4E7;
}

.meta-info-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--color-text-muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background var(--transition-fast), color var(--transition-fast);
}

.meta-info-trigger:hover {
  background: #EFEFF2;
  color: var(--color-text-primary);
}

.meta-dot {
  color: #D4D4D8;
}

.meta-health-warn {
  color: #B45309;
  font-weight: 600;
}

.lock-mode-pill {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  white-space: nowrap;
  padding: 2px 8px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 700;
  background: #FFFBEB;
  color: #B45309;
  border: 1px solid #FDE68A;
  cursor: pointer;
}

.lock-mode-pill.is-breached {
  background: #FEF2F2;
  color: #B91C1C;
  border-color: #FCA5A5;
}

.meta-planner {
  color: #4338CA;
  font-weight: 600;
}

.tele-bias-pill {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}

.tele-bias-pill.is-bullish {
  background: #DCFCE7;
  color: #15803D;
}

.tele-bias-pill.is-bearish {
  background: #FEE2E2;
  color: #B91C1C;
}

.tele-bias-pill.is-neutral {
  background: #F1F5F9;
  color: #475569;
}

.tele-falsif {
  font-size: 12.5px;
  font-weight: 600;
  color: #7E22CE;
}

.maker-mini-pill {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.rail-breach-alert {
  padding: 7px 9px;
  border-radius: 7px;
  background: #FEF2F2;
  border: 1px solid #FECACA;
  color: #B91C1C;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
}

.meta-breadcrumb {
  display: inline-flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 5px;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--color-text-muted);
}

.meta-item {
  white-space: nowrap;
  flex-shrink: 0;
}

.meta-account {
  color: var(--color-text-secondary);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 150px;
  flex-shrink: 1;
}

.meta-warn {
  color: #D97706;
  font-weight: 500;
}

.meta-sep {
  color: var(--color-border-strong);
}

.health-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.health-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.health-pill.is-ok {
  background: #F0FDF4;
  color: #16A34A;
}

.health-pill.is-warn {
  background: #FFFBEB;
  color: #D97706;
}

.health-pill.is-err {
  background: #FEF2F2;
  color: #DC2626;
}

.segmented-tabs {
  display: inline-flex;
  align-items: center;
  padding: 3px;
  background: #F1F1F3;
  border-radius: 10px;
  gap: 2px;
}

.seg-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  outline: none;
  background: transparent;
  padding: 5px 12px;
  border-radius: 7px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--color-text-muted);
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.14s ease;
}

.seg-btn:hover {
  color: var(--color-text-primary);
}

.seg-btn.is-active {
  background: #FFFFFF;
  color: var(--color-text-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(9, 9, 11, 0.06);
}

.seg-count {
  font-size: 11px;
  font-weight: 500;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.seg-btn.is-active .seg-count {
  color: var(--color-text-secondary);
}

.seg-alert-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #DC2626;
}

.alert-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

/* 2A. 方案 C：Fintrack 资产侧栏网格结构 */
.bento-workspace {
  display: grid;
  grid-template-columns: 336px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.portfolio-rail {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.chart-ledger-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

/* Fintrack 资产概览主卡 */
.hero-balance-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hbc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hbc-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.hbc-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: #141416;
  color: #FFFFFF;
  font-size: 11px;
  font-weight: 700;
}

.hbc-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--color-text-secondary);
}

.hbc-delta-pill {
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 6px;
  font-variant-numeric: tabular-nums;
}

.hbc-delta-pill.is-up {
  background: #F0FDF4;
  color: #16A34A;
}

.hbc-delta-pill.is-down {
  background: #FEF2F2;
  color: #DC2626;
}

.hbc-figure-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.hbc-main-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.hbc-hero-num {
  font-size: 30px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--color-text-primary);
  letter-spacing: -0.035em;
  font-variant-numeric: tabular-nums;
}

.hbc-currency {
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-muted);
}

.hbc-sub-line {
  font-size: 12px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.hbc-sep {
  color: #D4D4D8;
}

/* Fintrack 极简点阵微图 */
.hbc-dot-matrix {
  display: grid;
  grid-template-columns: repeat(20, 1fr);
  gap: 3px;
  align-items: end;
  height: 24px;
  padding-top: 2px;
}

.hbc-dot-col {
  display: flex;
  flex-direction: column-reverse;
  align-items: center;
  gap: 2.5px;
}

.hbc-dot-px {
  width: 3.5px;
  height: 3.5px;
  border-radius: 999px;
  background: #E4E4E7;
}

.hbc-dot-px.is-active {
  background: #71717A;
}

.hbc-dot-px.is-tip {
  background: #141416;
}

.hbc-footer-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  padding-top: 14px;
  border-top: 1px solid var(--color-border-light);
}

.hbc-foot-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.hbc-foot-item.is-right {
  align-items: flex-end;
  text-align: right;
}

.hbc-foot-item.is-clickable {
  cursor: pointer;
}

.hbc-foot-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.hbc-foot-val {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hbc-foot-muted {
  color: var(--color-text-disabled);
  font-weight: 500;
}

.hbc-foot-sub {
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.hbc-bias-text.is-bullish {
  color: #16A34A;
}

.hbc-bias-text.is-bearish {
  color: #DC2626;
}

.hbc-bias-text.is-neutral {
  color: var(--color-text-secondary);
}

.hbc-mini-track {
  width: 100%;
  height: 3px;
  border-radius: 999px;
  background: #F1F1F3;
  overflow: hidden;
  margin-top: 4px;
}

.hbc-mini-fill {
  height: 100%;
  border-radius: 999px;
  background: #141416;
}

/* 左侧下半部：当前计划 / 执行记录 */
.rail-plan-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rail-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 2px;
}

.rail-switch-group {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.rail-switch-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: none;
  background: transparent;
  padding: 2px 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-disabled);
  cursor: pointer;
  transition: color var(--transition-fast);
}

.rail-switch-btn:hover {
  color: var(--color-text-secondary);
}

.rail-switch-btn.is-active {
  color: var(--color-text-primary);
}

.rail-switch-num {
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.rail-switch-sep {
  color: #E4E4E7;
  font-size: 12px;
}

.rail-replan-btn {
  min-height: 28px !important;
  height: 28px !important;
  padding: 0 11px !important;
  font-size: 12px !important;
  border-radius: 8px !important;
}

.rail-ops-card {
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 540px;
  overflow-y: auto;
}

.rail-empty-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.rail-empty-sub {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-muted);
  text-align: center;
  line-height: 1.5;
}

/* 运行参数弹窗 */
.agent-info-list {
  display: flex;
  flex-direction: column;
}

.ail-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--color-border-light);
  font-size: 13px;
}

.ail-row:last-child {
  border-bottom: none;
}

.ail-key {
  color: var(--color-text-muted);
}

.ail-val {
  font-weight: 500;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.alert-bell-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 32px;
  padding: 0 10px;
  border-radius: 999px;
  border: 1px solid #FDE68A;
  background: #FFFBEB;
  color: #B45309;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.14s ease;
}

.alert-bell-btn:hover {
  background: #FEF3C7;
}

.alert-bell-btn.is-critical {
  border-color: #FECACA;
  background: #FEF2F2;
  color: #DC2626;
}

.tele-tag {
  font-size: 10.5px;
  font-weight: 600;
  color: #475569;
  background: #F1F5F9;
  padding: 1px 6px;
  border-radius: 4px;
}

.rsb-compact-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  border-radius: 7px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  font-size: 11.5px;
  transition: border-color 0.14s ease;
}

.rsb-compact-row.is-clickable {
  cursor: pointer;
}

.rsb-compact-row.is-clickable:hover {
  border-color: #93C5FD;
}

.rsb-compact-text {
  flex: 1;
  min-width: 0;
  color: #334155;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rsb-compact-text strong {
  color: #0F172A;
  margin-right: 4px;
}

.tele-cell {
  padding: 10px 14px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  border-right: 1px solid var(--color-border-light);
  min-width: 0;
}

.tele-cell:last-child {
  border-right: none;
}

.tele-cell.is-clickable {
  cursor: pointer;
  transition: background 0.14s ease;
}

.tele-cell.is-clickable:hover {
  background: #F8FAFC;
}

.tele-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.tele-pct {
  color: var(--color-primary);
  font-variant-numeric: tabular-nums;
}

.tele-main {
  display: flex;
  align-items: baseline;
  gap: 4px;
  font-variant-numeric: tabular-nums;
  min-height: 24px;
}

.tele-val {
  font-size: 17px;
  font-weight: 800;
  color: var(--color-text-primary);
  letter-spacing: -0.02em;
}

.tele-sub-val {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--color-primary);
}

.tele-slash {
  color: var(--color-border-strong);
  font-size: 13px;
}

.tele-unit {
  font-size: 11px;
  color: var(--color-text-muted);
  font-weight: 600;
}

.tele-foot {
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tele-dot {
  margin: 0 3px;
}

.tele-progress-wrap {
  display: flex;
  align-items: center;
  min-height: 24px;
}

.tele-progress-track {
  width: 100%;
  height: 7px;
  border-radius: 999px;
  background: #F1F5F9;
  overflow: hidden;
}

.tele-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: #2563EB;
  transition: width 0.25s ease;
}

.engine-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
}

.engine-pill.is-running {
  color: #15803D;
}

.engine-pill.is-stopped {
  color: #64748B;
}

.tele-skip-note {
  color: #15803D;
  font-weight: 500;
}

/* 3A. 作战交易台主屏（左 K 线 + 右战术舱） */
.terminal-workspace {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.cockpit-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 392px;
  gap: 12px;
  align-items: stretch;
}

.cockpit-chart-col {
  min-width: 0;
}

.cockpit-side-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.macro-urgent-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 10px;
  background: #FEF2F2;
  border: 1px solid #FECACA;
  cursor: pointer;
  transition: background 0.14s ease;
}

.macro-urgent-banner:hover {
  background: #FEE2E2;
}

.mub-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.mub-tag {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #DC2626;
  color: #FFFFFF;
}

.mub-title {
  font-size: 12px;
  font-weight: 600;
  color: #991B1B;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mub-time {
  flex-shrink: 0;
  font-size: 11.5px;
  font-weight: 700;
  color: #DC2626;
  font-variant-numeric: tabular-nums;
}

.surface-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: 14px;
  box-shadow: var(--shadow-card);
}

.tactical-dock {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  max-height: 790px;
}

.tactical-cio-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--color-border-light);
  background: #FAFBFD;
}

.tcb-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.tcb-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.version-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 5px;
  background: #EFF6FF;
  color: #1D4ED8;
}

.bias-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 5px;
}

.bias-pill.is-bullish {
  background: #F0FDF4;
  color: #15803D;
}

.bias-pill.is-bearish {
  background: #FEF2F2;
  color: #B91C1C;
}

.bias-pill.is-neutral {
  background: #F1F5F9;
  color: #475569;
}

.tcb-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.compact-act-btn {
  padding: 4px 8px !important;
  height: 26px !important;
  font-size: 11.5px !important;
}

.rail-tab-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--color-border-light);
  background: #FFFFFF;
}

.rail-tab-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: none;
  background: transparent;
  padding: 4px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  cursor: pointer;
}

.rail-tab-btn:hover {
  background: #F1F5F9;
  color: var(--color-text-primary);
}

.rail-tab-btn.is-active {
  background: #EFF6FF;
  color: #1D4ED8;
}

.rail-tab-count {
  font-size: 10.5px;
  font-weight: 700;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.06);
  font-variant-numeric: tabular-nums;
}

.rail-warroom-link {
  margin-left: auto;
  border: none;
  background: transparent;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--color-primary);
  cursor: pointer;
}

.rail-warroom-link:hover {
  text-decoration: underline;
}

.rail-scroll-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.tactical-oneliner {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 7px 9px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--color-text-secondary);
}

.to-tag {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #E2E8F0;
  color: #334155;
}

.rail-sentinels-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
}

.rsb-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.rsb-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
}

.rsb-add-link {
  border: none;
  background: transparent;
  font-size: 11px;
  font-weight: 600;
  color: var(--color-primary);
  cursor: pointer;
  padding: 0;
}

.rsb-add-link:hover {
  text-decoration: underline;
}

.rsb-item {
  padding: 6px 8px;
  border-radius: 7px;
  background: #FFFFFF;
  border: 1px solid var(--color-border-light);
  border-left: 3px solid #4F46E5;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.rsb-item.is-armed {
  border-left-color: #D97706;
  background: #FFFDF7;
}

.rsb-item.is-triggered {
  border-left-color: #16A34A;
  background: #F0FDF4;
  border-color: #BBF7D0;
}

.rsb-item.is-purpose-position_guard {
  border-left-color: #9333EA;
}

.rsb-item.is-clickable {
  cursor: pointer;
}

.rsb-item.is-clickable:hover {
  border-color: #A5B4FC;
}

.rsb-item-top {
  display: flex;
  align-items: center;
  gap: 5px;
}

.rsb-badge {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: #EEF2FF;
  color: #4338CA;
}

.rsb-badge.is-armed {
  background: #D97706;
  color: #FFFFFF;
}

.rsb-badge.is-triggered {
  background: #16A34A;
  color: #FFFFFF;
}

.rsb-guard-tag {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 5px;
  border-radius: 4px;
  background: #FAF5FF;
  color: #7E22CE;
}

.rsb-sym {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.rsb-close-btn {
  margin-left: auto;
  border: none;
  background: transparent;
  color: var(--color-text-muted);
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
}

.rsb-close-btn:hover {
  color: #DC2626;
}

.rsb-label {
  font-size: 11.5px;
  color: var(--color-text-secondary);
  line-height: 1.35;
}

.rsb-hint {
  font-size: 10.5px;
  line-height: 1.3;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.rsb-hint.is-triggered {
  color: #15803D;
  font-weight: 600;
}

.rsb-hint.is-ready {
  color: #1D4ED8;
  font-weight: 600;
}

.rsb-hint.is-armed {
  color: #B45309;
  font-weight: 600;
}

.to-text {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.rail-plans-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rail-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 26px 16px;
  gap: 8px;
}

/* 操作记录 */
.ops-period-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.ops-period-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.ops-timeline {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.op-item {
  border: 1px solid var(--color-border-light);
  border-radius: 8px;
  padding: 9px 11px;
  background: #FAFBFD;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.op-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.op-action-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.op-type-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F1F5F9;
  color: #334155;
}

.op-type-badge.is-open_long,
.op-type-badge.is-close_short {
  background: #F0FDF4;
  color: #15803D;
}

.op-type-badge.is-open_short,
.op-type-badge.is-close_long {
  background: #FEF2F2;
  color: #B91C1C;
}

.op-type-badge.is-cancel_order {
  background: #FFFBEB;
  color: #B45309;
}

.op-symbol {
  font-weight: 700;
  color: var(--color-text-primary);
}

.op-qty,
.op-price {
  color: var(--color-text-secondary);
}

.op-time {
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.op-reason {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--color-text-secondary);
}

.op-item-foot {
  display: flex;
  align-items: center;
  gap: 8px;
}

.op-result-pill {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
}

.op-result-pill.is-success {
  background: #F0FDF4;
  color: #15803D;
}

.op-result-pill.is-partial {
  background: #FFFBEB;
  color: #B45309;
}

.op-result-pill.is-failed {
  background: #FEF2F2;
  color: #B91C1C;
}

.op-cot-collapse {
  flex: 1;
  border: none;
}

.op-cot-collapse :deep(.el-collapse-item__header) {
  height: 24px;
  font-size: 11px;
  color: var(--color-primary);
  border: none;
  background: transparent;
}

.op-cot-collapse :deep(.el-collapse-item__wrap) {
  border: none;
  background: transparent;
}

.cot-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 4px;
}

.cot-step {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--color-text-secondary);
}

.cot-step-num {
  font-weight: 700;
  color: var(--color-primary);
}

.cot-thought,
.cot-conclusion {
  margin: 2px 0 0;
}

/* 底部全宽执行面板 */
.bottom-execution-dock {
  padding: 6px 16px 14px;
}

.clean-tabs :deep(.el-tabs__header) {
  margin-bottom: 10px;
}

.tab-label-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}

.tab-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 0 6px;
  border-radius: 999px;
  background: #F1F5F9;
  color: #64748B;
  font-variant-numeric: tabular-nums;
}

.tab-badge.is-accent {
  background: #EFF6FF;
  color: #1D4ED8;
}

.tab-badge.is-warn {
  background: #FEF2F2;
  color: #DC2626;
}

.sub-filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin-bottom: 10px;
}

.sub-filter-left,
.sub-filter-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
}

.history-stats-line {
  font-size: 12px;
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
}

.muted-tip {
  font-size: 12px;
  color: var(--color-text-muted);
}

.table-wrap {
  width: 100%;
  overflow-x: auto;
}

.symbol-cell {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.symbol-cell.is-clickable {
  cursor: pointer;
}

.symbol-cell.is-clickable:hover .symbol-name {
  color: var(--color-primary);
  text-decoration: underline;
}

.symbol-name {
  font-weight: 700;
  color: var(--color-text-primary);
}

.mini-chip {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
}

.mini-chip--lev {
  background: #EFF6FF;
  color: #1D4ED8;
}

.mini-chip--algo {
  background: #F0FDF4;
  color: #15803D;
}

.mini-chip--rest {
  background: #F5F3FF;
  color: #6D28D9;
}

.mini-chip--neutral {
  background: #F1F5F9;
  color: #475569;
}

.dir-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 1px 7px;
  border-radius: 4px;
  font-size: 11.5px;
  font-weight: 700;
  white-space: nowrap;
}

.nowrap-text {
  white-space: nowrap;
}

.dir-pill.is-long {
  background: #F0FDF4;
  color: #15803D;
}

.dir-pill.is-short {
  background: #FEF2F2;
  color: #B91C1C;
}

.stack-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  font-variant-numeric: tabular-nums;
}

.num-text {
  font-size: 12.5px;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.num-bold {
  font-weight: 700;
}

.sub-num {
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.tpsl-tp {
  font-size: 11.5px;
  color: #16A34A;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.tpsl-sl {
  font-size: 11.5px;
  color: #DC2626;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.status-chip {
  display: inline-flex;
  padding: 2px 7px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
}

.status-chip.is-open {
  background: #EFF6FF;
  color: #1D4ED8;
}

.status-chip.is-filled {
  background: #F0FDF4;
  color: #15803D;
}

.status-chip.is-cancelled {
  background: #F1F5F9;
  color: #64748B;
}

/* 浮盈曲线 Tab */
.pnl-curve-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 10px;
}

.pnl-curve-headline {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.chart-headline {
  font-size: 15px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.chart-headline-rate {
  font-size: 12px;
  font-weight: 600;
  margin-left: 3px;
}

.pnl-curve-controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.compact-date-picker {
  width: 196px !important;
}

.pnl-chart-wrap {
  width: 100%;
  height: 240px;
}

/* 宏观日历内联网格 */
.macro-dock-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
}

.macro-dock-card {
  border: 1px solid var(--color-border-light);
  border-radius: 8px;
  padding: 9px 11px;
  background: #FAFBFD;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.macro-dock-card.is-tier1 {
  border-left: 3px solid #F59E0B;
  background: #FFFDF7;
}

.mdc-top {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
}

.mdc-cd {
  font-weight: 700;
  color: #D97706;
  font-variant-numeric: tabular-nums;
}

.mdc-time {
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.mdc-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.mdc-nums {
  display: flex;
  gap: 10px;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.mdc-actual {
  color: #1D4ED8;
  font-weight: 600;
}

.text-profit {
  color: #16A34A;
}

.text-loss {
  color: #DC2626;
}

.text-warn {
  color: #D97706;
}

.text-muted {
  color: var(--color-text-muted);
}

.dropdown-danger-item {
  color: #DC2626 !important;
}

/* 第一层：顶部执行缺口告警横幅 */
.missed-top-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: 9px 14px;
  border-radius: 10px;
  background: #FFFBEB;
  border: 1px solid #FCD34D;
  border-left: 4px solid #D97706;
}

.missed-top-banner.is-critical {
  background: #FEF2F2;
  border-color: #FCA5A5;
  border-left-color: #DC2626;
}

.mtb-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.mtb-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 5px;
  background: #D97706;
  color: #FFFFFF;
}

.mtb-badge.is-critical {
  background: #DC2626;
}

.mtb-summary {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-size: 12.5px;
  color: #78350F;
  min-width: 0;
}

.missed-top-banner.is-critical .mtb-summary {
  color: #7F1D1D;
}

.mtb-reason {
  font-size: 12px;
  opacity: 0.9;
}

.mtb-more {
  font-size: 11.5px;
  font-weight: 600;
}

.mtb-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

/* 第二层：底部 Dock 未执行提醒审计面板 */
.tab-badge.is-danger {
  background: #FEE2E2;
  color: #DC2626;
}

.missed-dock-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin-bottom: 10px;
}

.mdt-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.mdt-unread-check {
  margin-left: 2px;
}

.mdt-ops {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.missed-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 120px;
}

.missed-row-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 9px;
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  border-left: 3px solid #D97706;
}

.missed-row-card.is-critical {
  border-left-color: #DC2626;
  background: #FFFDFD;
}

.missed-row-card.is-info {
  border-left-color: #64748B;
}

.missed-row-card.is-acked {
  opacity: 0.65;
  background: #FAFBFD;
}

.mrc-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.mrc-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.mrc-sev-pill {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #FEF3C7;
  color: #B45309;
}

.mrc-sev-pill.is-critical {
  background: #FEE2E2;
  color: #B91C1C;
}

.mrc-sev-pill.is-info {
  background: #F1F5F9;
  color: #475569;
}

.mrc-src-tag {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  color: var(--color-text-muted);
}

.mrc-sym {
  font-size: 12px;
  color: #1D4ED8;
}

.mrc-title {
  font-size: 13px;
  color: var(--color-text-primary);
}

.mrc-time {
  margin-left: auto;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.mrc-expected,
.mrc-reason {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  line-height: 1.45;
  color: var(--color-text-secondary);
}

.mrc-reason {
  padding: 4px 8px;
  border-radius: 6px;
  background: #F8FAFC;
  color: var(--color-text-primary);
}

.mrc-field-label {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.mrc-actions {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.mrc-acked-tag {
  font-size: 11px;
  color: var(--color-text-muted);
  padding: 0 6px;
}

@media (max-width: 1180px) {
  .bento-workspace {
    grid-template-columns: 1fr;
  }
}
</style>
