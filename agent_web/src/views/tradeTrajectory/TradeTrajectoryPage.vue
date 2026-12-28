<template>
  <div class="trajectory-page">
    <!-- 顶部标题、实盘账户切换与同步栏 -->
    <div class="page-top-card">
      <div class="header-main">
        <div>
          <h2 class="page-title">交易轨迹</h2>
          <p class="page-desc">
            串联实盘账户交易回合、逐笔成交时间轴、K 线买卖点回放、AI 决策上下文与日/周/月复盘。
          </p>
        </div>

        <div class="header-actions">
          <el-select
            v-model="filter.accountId"
            placeholder="全部实盘账户"
            clearable
            style="width: 240px"
            @change="onAccountChange"
          >
            <el-option
              v-for="acc in accounts"
              :key="acc.id"
              :label="formatAccountOptionLabel(acc)"
              :value="acc.id"
            >
              <div class="account-opt">
                <span class="account-opt-name">{{ acc.remark }}</span>
                <span class="account-opt-meta">
                  {{ acc.exchange.toUpperCase() }} · {{ acc.tradeCount }} 笔
                </span>
              </div>
            </el-option>
          </el-select>

          <el-button
            type="primary"
            :icon="Refresh"
            :loading="syncing"
            :disabled="!hasSyncableAccount"
            @click="handleSync"
          >
            {{ syncing ? '同步中...' : '同步实盘成交' }}
          </el-button>
        </div>
      </div>

      <div class="top-bottom-row">
        <div v-if="syncStatusHint" class="sync-strip">
          <span class="sync-dot" :class="{ 'is-ready': hasSyncableAccount }" />
          <span>{{ syncStatusHint }}</span>
        </div>

        <el-tabs v-model="activeMainTab" class="main-tabs">
          <el-tab-pane label="轨迹时间轴" name="timeline" />
          <el-tab-pane label="周期复盘（日/周/月）" name="periodic" />
          <el-tab-pane label="复盘归因统计" name="attribution" />
        </el-tabs>
      </div>
    </div>

    <!-- ==================== Tab 1：轨迹时间轴 ==================== -->
    <template v-if="activeMainTab === 'timeline'">
      <!-- KPI 概览条（随 回合视角 / 逐笔视角 动态切换） -->
      <div v-if="viewMode === 'episodes'" class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">交易回合数</div>
          <div class="kpi-value">{{ episodeSummary.totalEpisodes }}</div>
          <div class="kpi-sub">
            已平仓 {{ episodeSummary.closedEpisodes }} · 持仓中 {{ episodeSummary.openEpisodes }}
          </div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">回合净盈亏</div>
          <div class="kpi-value" :class="pnlClass(episodeSummary.totalRealizedPnl)">
            {{ formatSignedMoney(episodeSummary.totalRealizedPnl) }}
          </div>
          <div class="kpi-sub">
            盈 {{ episodeSummary.winCount }} / 亏 {{ episodeSummary.lossCount }}
          </div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">回合胜率</div>
          <div class="kpi-value">{{ episodeSummary.winRate.toFixed(1) }}%</div>
          <div class="kpi-sub">
            盈亏比 {{ episodeSummary.profitFactor === null ? '∞' : episodeSummary.profitFactor.toFixed(2) }}
          </div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">平均持仓时长</div>
          <div class="kpi-value">{{ formatHoldDuration(episodeSummary.avgHoldSeconds, true) }}</div>
          <div class="kpi-sub">合计手续费 {{ formatNumber(episodeSummary.totalFee) }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">回合复盘完成率</div>
          <div class="kpi-value">
            {{ episodeSummary.reviewedEpisodes }} / {{ episodeSummary.totalEpisodes }}
          </div>
          <div class="kpi-progress-wrap">
            <el-progress
              :percentage="episodeSummary.reviewCompletionRate"
              :stroke-width="6"
              :show-text="false"
              color="#2563EB"
            />
            <span class="kpi-sub">{{ episodeSummary.reviewCompletionRate.toFixed(1) }}%</span>
          </div>
        </div>
      </div>

      <div v-else class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">成交笔数</div>
          <div class="kpi-value">{{ summary.totalTrades }}</div>
          <div class="kpi-sub">平仓/有盈亏 {{ summary.closedTrades }} 笔</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">已实现净盈亏</div>
          <div class="kpi-value" :class="pnlClass(summary.totalRealizedPnl)">
            {{ formatSignedMoney(summary.totalRealizedPnl) }}
          </div>
          <div class="kpi-sub">盈 {{ summary.winCount }} / 亏 {{ summary.lossCount }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">平仓胜率</div>
          <div class="kpi-value">{{ summary.winRate.toFixed(1) }}%</div>
          <div class="kpi-sub">
            盈亏比 {{ summary.profitFactor === null ? '∞' : summary.profitFactor.toFixed(2) }}
          </div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">累计手续费</div>
          <div class="kpi-value">{{ formatNumber(summary.totalFee) }}</div>
          <div class="kpi-sub">当前筛选范围内合计</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">复盘完成率</div>
          <div class="kpi-value">{{ summary.reviewedCount }} / {{ summary.totalTrades }}</div>
          <div class="kpi-progress-wrap">
            <el-progress
              :percentage="summary.reviewCompletionRate"
              :stroke-width="6"
              :show-text="false"
              color="#2563EB"
            />
            <span class="kpi-sub">{{ summary.reviewCompletionRate.toFixed(1) }}%</span>
          </div>
        </div>
      </div>

      <!-- 筛选与时间轴主卡片 -->
      <div class="timeline-surface">
        <div class="filter-bar">
          <div class="filter-inputs">
            <el-radio-group v-model="viewMode" size="small" @change="onViewModeChange">
              <el-radio-button label="episodes">交易回合</el-radio-button>
              <el-radio-button label="trades">逐笔流水</el-radio-button>
            </el-radio-group>

            <el-date-picker
              v-model="filter.dateRange"
              type="datetimerange"
              range-separator="至"
              start-placeholder="开始时间"
              end-placeholder="结束时间"
              value-format="YYYY-MM-DDTHH:mm:ss"
              :shortcuts="dateShortcuts"
              style="width: 310px"
              @change="onFilterChange"
            />

            <el-select
              v-model="filter.symbol"
              placeholder="交易对"
              clearable
              filterable
              allow-create
              default-first-option
              style="width: 165px"
              @change="onFilterChange"
            >
              <el-option v-for="sym in availableSymbols" :key="sym" :label="sym" :value="sym" />
            </el-select>

            <template v-if="viewMode === 'episodes'">
              <el-select
                v-model="filter.direction"
                placeholder="方向"
                clearable
                style="width: 100px"
                @change="onFilterChange"
              >
                <el-option label="做多" value="long" />
                <el-option label="做空" value="short" />
              </el-select>
              <el-select
                v-model="filter.episodeStatus"
                placeholder="回合状态"
                clearable
                style="width: 110px"
                @change="onFilterChange"
              >
                <el-option label="已平仓" value="closed" />
                <el-option label="持仓中" value="open" />
              </el-select>
            </template>
            <el-select
              v-else
              v-model="filter.action"
              placeholder="交易动作"
              clearable
              style="width: 114px"
              @change="onFilterChange"
            >
              <el-option label="开多" value="open_long" />
              <el-option label="平多" value="close_long" />
              <el-option label="开空" value="open_short" />
              <el-option label="平空" value="close_short" />
              <el-option label="买入" value="buy" />
              <el-option label="卖出" value="sell" />
            </el-select>

            <el-select
              v-model="filter.source"
              placeholder="触发来源"
              clearable
              style="width: 112px"
              @change="onFilterChange"
            >
              <el-option label="手工交易" value="manual" />
              <el-option label="AI Agent" value="agent" />
            </el-select>

            <el-select
              v-model="filter.pnlFilter"
              placeholder="盈亏"
              clearable
              style="width: 108px"
              @change="onFilterChange"
            >
              <el-option label="盈利" value="profit" />
              <el-option label="亏损" value="loss" />
              <el-option label="零盈亏" value="flat" />
            </el-select>

            <el-select
              v-model="filter.reviewStatus"
              placeholder="复盘状态"
              clearable
              style="width: 108px"
              @change="onFilterChange"
            >
              <el-option label="待复盘" value="unreviewed" />
              <el-option label="已复盘" value="reviewed" />
            </el-select>

            <el-select
              v-model="filter.tag"
              placeholder="复盘标签"
              clearable
              filterable
              style="width: 138px"
              @change="onFilterChange"
            >
              <el-option v-for="t in allTagOptions" :key="t" :label="t" :value="t" />
            </el-select>
          </div>

          <div class="filter-right">
            <el-radio-group v-model="filter.order" size="small" @change="onFilterChange">
              <el-radio-button label="desc">最新优先</el-radio-button>
              <el-radio-button label="asc">时间正序</el-radio-button>
            </el-radio-group>
            <el-button size="small" @click="resetFilters">重置</el-button>
          </div>
        </div>

        <!-- ==================== 视图 A：交易回合时间轴 ==================== -->
        <div v-if="viewMode === 'episodes'" v-loading="loading" class="timeline-body">
          <template v-if="episodeDayGroups.length">
            <section v-for="group in episodeDayGroups" :key="group.dayKey" class="day-section">
              <div class="day-header">
                <div class="day-header-left">
                  <span class="day-title">{{ group.dayLabel }}</span>
                  <span class="day-count">{{ group.items.length }} 个交易回合</span>
                </div>
                <div class="day-header-right">
                  <span class="day-pnl-label">当日回合盈亏</span>
                  <span class="day-pnl-value" :class="pnlClass(group.dayPnl)">
                    {{ formatSignedMoney(group.dayPnl) }}
                  </span>
                </div>
              </div>

              <div class="timeline-list">
                <article v-for="ep in group.items" :key="ep.episodeId" class="timeline-row">
                  <div class="axis-col">
                    <span class="axis-time">{{ formatClock(ep.closedAt || ep.openedAt) }}</span>
                    <div class="axis-track">
                      <span class="axis-node" :class="episodeNodeTone(ep)" />
                      <span class="axis-line" />
                    </div>
                  </div>

                  <div class="trade-card" :class="{ 'is-reviewed': ep.allReviewed }">
                    <div class="card-head">
                      <div class="card-head-left">
                        <span class="symbol-text">{{ ep.symbol }}</span>
                        <span class="action-badge" :class="ep.direction === 'long' ? 'is-long' : 'is-short'">
                          {{ ep.direction === 'long' ? '做多回合' : '做空回合' }}
                        </span>
                        <span class="chip" :class="{ 'chip-open': ep.status === 'open' }">
                          {{ ep.status === 'closed' ? '已平仓' : '持仓中' }}
                        </span>
                        <span class="chip" :class="{ 'chip-agent': ep.source !== 'manual' }">
                          {{
                            ep.source === 'manual'
                              ? '手工'
                              : ep.source === 'mixed'
                                ? '手工 + AI'
                                : `AI · ${ep.agentNames[0] || 'Agent'}`
                          }}
                        </span>
                        <span class="account-tag">{{ ep.accountRemark }}</span>
                      </div>

                      <div class="card-head-right">
                        <span class="status-pill" :class="ep.allReviewed ? 'is-done' : 'is-pending'">
                          复盘 {{ ep.reviewedCount }} / {{ ep.tradeCount }}
                        </span>
                      </div>
                    </div>

                    <div class="card-metrics ep-metrics">
                      <div class="metric-item">
                        <span class="m-label">入场均价</span>
                        <span class="m-val">{{ ep.entryAvgPrice ? formatNumber(ep.entryAvgPrice) : '-' }}</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">出场均价</span>
                        <span class="m-val">{{ ep.exitAvgPrice ? formatNumber(ep.exitAvgPrice) : '-' }}</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">最大持仓 / 笔数</span>
                        <span class="m-val">{{ formatNumber(ep.maxPositionQty) }} · {{ ep.tradeCount }} 笔</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">持仓时长</span>
                        <span class="m-val">{{ formatHoldDuration(ep.holdSeconds) }}</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">收益率</span>
                        <span class="m-val" :class="ep.returnRate !== null ? pnlClass(String(ep.returnRate)) : ''">
                          {{
                            ep.returnRate !== null
                              ? `${ep.returnRate > 0 ? '+' : ''}${ep.returnRate.toFixed(2)}%`
                              : '-'
                          }}
                        </span>
                      </div>
                      <div class="metric-item metric-pnl">
                        <span class="m-label">回合盈亏</span>
                        <span class="m-val m-pnl-num" :class="pnlClass(ep.realizedPnl)">
                          {{ formatSignedMoney(ep.realizedPnl) }}
                        </span>
                      </div>
                    </div>

                    <!-- 回合汇总标签 -->
                    <div v-if="ep.positiveTags.length || ep.negativeTags.length" class="review-preview">
                      <div class="review-tags-row">
                        <span v-for="t in ep.positiveTags" :key="`ep-p-${t}`" class="r-tag is-positive">+ {{ t }}</span>
                        <span v-for="t in ep.negativeTags" :key="`ep-n-${t}`" class="r-tag is-negative">! {{ t }}</span>
                      </div>
                    </div>

                    <!-- 展开子成交清单 -->
                    <div v-if="expandedEpisodeIds.has(ep.episodeId)" class="ep-legs-panel">
                      <div v-for="leg in ep.trades" :key="leg.id" class="ep-leg-item">
                        <div class="ep-leg-left">
                          <span class="leg-clock">{{ formatDateTime(leg.executedAt) }}</span>
                          <span class="action-badge small-badge" :class="actionBadgeClass(leg.action)">
                            {{ actionLabel(leg.action) }}
                          </span>
                          <span>价 {{ formatNumber(leg.price) }}</span>
                          <span>量 {{ formatNumber(leg.quantity) }}</span>
                          <span class="leg-pnl" :class="pnlClass(leg.realizedPnl)">
                            {{ formatSignedMoney(leg.realizedPnl) }}
                          </span>
                        </div>
                        <div class="ep-leg-right">
                          <span v-if="leg.reviewed" class="status-pill is-done">已复盘</span>
                          <el-button size="small" link type="primary" @click="openReviewDrawer(leg, true)">
                            {{ leg.reviewed ? '编辑复盘' : '写复盘' }}
                          </el-button>
                        </div>
                      </div>
                    </div>

                    <div class="card-foot">
                      <div class="foot-meta">
                        <span>开仓 {{ formatDateTime(ep.openedAt) }}</span>
                        <span v-if="ep.closedAt">平仓 {{ formatDateTime(ep.closedAt) }}</span>
                        <span>手续费 {{ formatNumber(ep.feeTotal) }} {{ ep.feeCcy || '' }}</span>
                      </div>
                      <div class="foot-actions">
                        <el-button size="small" @click="toggleEpisodeExpand(ep.episodeId)">
                          {{ expandedEpisodeIds.has(ep.episodeId) ? '收起明细' : `展开子成交 (${ep.tradeCount})` }}
                        </el-button>
                        <el-button
                          size="small"
                          type="primary"
                          plain
                          :icon="TrendCharts"
                          @click="openEpisodeReplay(ep)"
                        >
                          K 线回放
                        </el-button>
                        <el-button
                          size="small"
                          type="primary"
                          :icon="EditPen"
                          @click="openReviewDrawer(ep.trades[ep.trades.length - 1], true)"
                        >
                          去复盘
                        </el-button>
                      </div>
                    </div>
                  </div>
                </article>
              </div>
            </section>
          </template>
          <div v-else class="empty-state">
            <template v-if="accounts.length === 0">
              <el-empty description="尚未绑定实盘交易所账户">
                <el-button type="primary" @click="goExchangeAccounts">前往绑定实盘账户</el-button>
              </el-empty>
            </template>
            <template v-else-if="hasActiveFilter">
              <el-empty description="当前筛选条件下暂无匹配交易回合">
                <el-button @click="resetFilters">重置筛选条件</el-button>
              </el-empty>
            </template>
            <template v-else>
              <el-empty description="本地暂无实盘交易轨迹，点击下方按钮从交易所同步历史成交">
                <el-button
                  type="primary"
                  :icon="Refresh"
                  :loading="syncing"
                  :disabled="!hasSyncableAccount"
                  @click="handleSync"
                >
                  立即同步实盘成交
                </el-button>
              </el-empty>
            </template>
          </div>
        </div>

        <!-- ==================== 视图 B：逐笔流水时间轴 ==================== -->
        <div v-else v-loading="loading" class="timeline-body">
          <template v-if="dayGroups.length">
            <section v-for="group in dayGroups" :key="group.dayKey" class="day-section">
              <div class="day-header">
                <div class="day-header-left">
                  <span class="day-title">{{ group.dayLabel }}</span>
                  <span class="day-count">{{ group.items.length }} 笔成交</span>
                </div>
                <div class="day-header-right">
                  <span class="day-pnl-label">当日已实现盈亏</span>
                  <span class="day-pnl-value" :class="pnlClass(group.dayPnl)">
                    {{ formatSignedMoney(group.dayPnl) }}
                  </span>
                </div>
              </div>

              <div class="timeline-list">
                <article v-for="item in group.items" :key="item.id" class="timeline-row">
                  <div class="axis-col">
                    <span class="axis-time">{{ formatClock(item.executedAt) }}</span>
                    <div class="axis-track">
                      <span class="axis-node" :class="nodeToneClass(item)" />
                      <span class="axis-line" />
                    </div>
                  </div>

                  <div class="trade-card" :class="{ 'is-reviewed': item.reviewed }">
                    <div class="card-head">
                      <div class="card-head-left">
                        <span class="symbol-text">{{ item.symbol }}</span>
                        <span class="action-badge" :class="actionBadgeClass(item.action)">
                          {{ actionLabel(item.action) }}
                        </span>
                        <span v-if="item.instType" class="chip">{{ item.instType }}</span>
                        <span class="chip" :class="{ 'chip-agent': item.source === 'agent' }">
                          {{ item.source === 'agent' ? `AI · ${item.agentContext?.agentName || 'Agent'}` : '手工' }}
                        </span>
                        <span class="account-tag">{{ item.accountRemark }}</span>
                      </div>

                      <div class="card-head-right">
                        <template v-if="item.reviewed && item.review">
                          <span v-if="item.review.rating" class="review-stars">
                            {{ '★'.repeat(item.review.rating) }}{{ '☆'.repeat(5 - item.review.rating) }}
                          </span>
                          <span
                            v-if="item.review.emotion"
                            class="emotion-chip"
                            :class="emotionToneClass(item.review.emotion)"
                          >
                            {{ emotionLabel(item.review.emotion) }}
                          </span>
                          <span class="status-pill is-done">已复盘</span>
                        </template>
                        <span v-else class="status-pill is-pending">待复盘</span>
                      </div>
                    </div>

                    <div class="card-metrics">
                      <div class="metric-item">
                        <span class="m-label">成交价</span>
                        <span class="m-val">{{ formatNumber(item.price) }}</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">数量</span>
                        <span class="m-val">{{ formatNumber(item.quantity) }}</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">成交额</span>
                        <span class="m-val">{{ formatNumber(item.amount) }}</span>
                      </div>
                      <div class="metric-item">
                        <span class="m-label">手续费</span>
                        <span class="m-val">{{ formatNumber(item.fee) }} {{ item.feeCcy || '' }}</span>
                      </div>
                      <div class="metric-item metric-pnl">
                        <span class="m-label">已实现盈亏</span>
                        <span class="m-val m-pnl-num" :class="pnlClass(item.realizedPnl)">
                          {{ formatSignedMoney(item.realizedPnl) }}
                        </span>
                      </div>
                    </div>

                    <div v-if="item.agentContext" class="agent-strip">
                      <div class="agent-strip-head" @click="toggleAgentExpand(item.id)">
                        <span class="agent-strip-title">
                          AI 决策依据 · {{ item.agentContext.agentName }}
                        </span>
                        <span class="agent-strip-toggle">
                          {{ expandedAgentIds.has(item.id) ? '收起' : '展开' }}
                        </span>
                      </div>
                      <p
                        v-if="item.agentContext.reason"
                        class="agent-strip-text"
                        :class="{ 'is-clamped': !expandedAgentIds.has(item.id) }"
                      >
                        {{ item.agentContext.reason }}
                      </p>
                      <div v-if="expandedAgentIds.has(item.id)" class="agent-strip-extra">
                        <p v-if="item.agentContext.marketThesis" class="agent-extra-line">
                          <strong>市场观点：</strong>{{ item.agentContext.marketThesis }}
                        </p>
                      </div>
                    </div>

                    <div v-if="item.reviewed && item.review" class="review-preview">
                      <div class="review-tags-row">
                        <span
                          v-for="tag in item.review.positiveTags"
                          :key="`p-${tag}`"
                          class="r-tag is-positive"
                        >
                          + {{ tag }}
                        </span>
                        <span
                          v-for="tag in item.review.negativeTags"
                          :key="`n-${tag}`"
                          class="r-tag is-negative"
                        >
                          ! {{ tag }}
                        </span>
                      </div>
                      <p v-if="item.review.improvementAction" class="review-action-line">
                        <strong>改进纪律：</strong>{{ item.review.improvementAction }}
                      </p>
                      <p v-else-if="item.review.entryReason" class="review-action-line">
                        <strong>入场逻辑：</strong>{{ item.review.entryReason }}
                      </p>
                    </div>

                    <div class="card-foot">
                      <div class="foot-meta">
                        <span v-if="item.orderId">订单 {{ item.orderId }}</span>
                        <span v-if="item.execType">
                          {{ item.execType === 'M' ? 'Maker 挂单' : item.execType === 'T' ? 'Taker 吃单' : item.execType }}
                        </span>
                      </div>
                      <div class="foot-actions">
                        <el-button
                          size="small"
                          :icon="TrendCharts"
                          @click="openReviewDrawer(item, true)"
                        >
                          K 线回放
                        </el-button>
                        <el-button
                          size="small"
                          :type="item.reviewed ? 'default' : 'primary'"
                          plain
                          :icon="EditPen"
                          @click="openReviewDrawer(item, false)"
                        >
                          {{ item.reviewed ? '查看 / 编辑复盘' : '写复盘' }}
                        </el-button>
                      </div>
                    </div>
                  </div>
                </article>
              </div>
            </section>
          </template>
          <div v-else class="empty-state">
            <template v-if="accounts.length === 0">
              <el-empty description="尚未绑定实盘交易所账户">
                <el-button type="primary" @click="goExchangeAccounts">前往绑定实盘账户</el-button>
              </el-empty>
            </template>
            <template v-else-if="hasActiveFilter">
              <el-empty description="当前筛选条件下暂无匹配交易轨迹">
                <el-button @click="resetFilters">重置筛选条件</el-button>
              </el-empty>
            </template>
            <template v-else>
              <el-empty description="本地暂无实盘交易轨迹，点击下方按钮从交易所同步历史成交">
                <el-button
                  type="primary"
                  :icon="Refresh"
                  :loading="syncing"
                  :disabled="!hasSyncableAccount"
                  @click="handleSync"
                >
                  立即同步实盘成交
                </el-button>
              </el-empty>
            </template>
          </div>
        </div>

        <!-- 分页 -->
        <div v-if="currentTotal > 0" class="pager-bar">
          <el-pagination
            v-model:current-page="pagination.page"
            v-model:page-size="pagination.pageSize"
            :page-sizes="[20, 50, 100]"
            :total="currentTotal"
            layout="total, sizes, prev, pager, next"
            background
            @size-change="fetchActiveList"
            @current-change="fetchActiveList"
          />
        </div>
      </div>
    </template>

    <!-- ==================== Tab 2：周期复盘（日/周/月） ==================== -->
    <PeriodicReviewPanel
      v-else-if="activeMainTab === 'periodic'"
      ref="periodicPanelRef"
      :account-id="filter.accountId"
      :presets="reviewPresets"
      :models="aiModels"
      v-model:selected-model-id="selectedAiModelId"
      @open-trade-review="(t) => openReviewDrawer(t, true)"
    />

    <!-- ==================== Tab 3：复盘归因与习惯统计 ==================== -->
    <AttributionDashboard
      v-else
      ref="attributionPanelRef"
      :account-id="filter.accountId"
    />

    <!-- 单笔交易复盘抽屉（内置 K 线买卖点回放） -->
    <TradeReviewDrawer
      v-model="drawerVisible"
      :trade="selectedTrade"
      :presets="reviewPresets"
      :models="aiModels"
      v-model:selected-model-id="selectedAiModelId"
      :default-open-kline="drawerOpenKline"
      @saved="onReviewSaved"
      @deleted="onReviewDeleted"
    />

    <!-- 交易回合 K 线全景回放抽屉 -->
    <EpisodeReplayDrawer
      v-model="episodeDrawerVisible"
      :episode="selectedEpisode"
      @review-trade="onReviewFromEpisode"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { EditPen, Refresh, TrendCharts } from '@element-plus/icons-vue'
import TradeReviewDrawer from './components/TradeReviewDrawer.vue'
import EpisodeReplayDrawer from './components/EpisodeReplayDrawer.vue'
import PeriodicReviewPanel from './components/PeriodicReviewPanel.vue'
import AttributionDashboard from './components/AttributionDashboard.vue'
import { modelManagementApi, type ModelItem } from '@/api/modelManagement'
import {
  tradeTrajectoryApi,
  type EpisodesSummary,
  type ReviewPresetsRes,
  type TradeEpisodeItem,
  type TradeReviewItem,
  type TradeTrajectoryItem,
  type TrajectoryAccountOption,
  type TrajectorySummary,
} from '@/api/tradeTrajectory'

const router = useRouter()

const activeMainTab = ref<'timeline' | 'periodic' | 'attribution'>('timeline')
const viewMode = ref<'episodes' | 'trades'>('episodes')

const loading = ref(false)
const syncing = ref(false)
const accounts = ref<TrajectoryAccountOption[]>([])
const timelineItems = ref<TradeTrajectoryItem[]>([])
const episodeItems = ref<TradeEpisodeItem[]>([])
const total = ref(0)
const episodeTotal = ref(0)
const availableSymbols = ref<string[]>([])
const lastSyncedAt = ref<string | null>(null)
const reviewPresets = ref<ReviewPresetsRes | null>(null)
const aiModels = ref<ModelItem[]>([])
const AI_MODEL_STORAGE_KEY = 'trade_trajectory_ai_model_id'
const selectedAiModelId = ref<number | null>(null)

const drawerVisible = ref(false)
const drawerOpenKline = ref(true)
const selectedTrade = ref<TradeTrajectoryItem | null>(null)

const episodeDrawerVisible = ref(false)
const selectedEpisode = ref<TradeEpisodeItem | null>(null)

const expandedAgentIds = ref<Set<string>>(new Set())
const expandedEpisodeIds = ref<Set<string>>(new Set())
const periodicPanelRef = ref<InstanceType<typeof PeriodicReviewPanel> | null>(null)
const attributionPanelRef = ref<InstanceType<typeof AttributionDashboard> | null>(null)

const summary = ref<TrajectorySummary>({
  totalTrades: 0,
  closedTrades: 0,
  winCount: 0,
  lossCount: 0,
  winRate: 0,
  profitFactor: 0,
  totalRealizedPnl: '0',
  totalFee: '0',
  reviewedCount: 0,
  reviewCompletionRate: 0,
})

const episodeSummary = ref<EpisodesSummary>({
  totalEpisodes: 0,
  closedEpisodes: 0,
  openEpisodes: 0,
  winCount: 0,
  lossCount: 0,
  winRate: 0,
  profitFactor: 0,
  totalRealizedPnl: '0',
  totalFee: '0',
  avgHoldSeconds: 0,
  reviewedEpisodes: 0,
  reviewCompletionRate: 0,
})

const filter = reactive({
  accountId: '',
  dateRange: null as [string, string] | null,
  symbol: '',
  action: '',
  direction: '' as '' | 'long' | 'short',
  episodeStatus: '' as '' | 'open' | 'closed',
  source: '',
  pnlFilter: '' as '' | 'profit' | 'loss' | 'flat',
  reviewStatus: '' as '' | 'reviewed' | 'unreviewed',
  tag: '',
  order: 'desc' as 'desc' | 'asc',
})

const pagination = reactive({
  page: 1,
  pageSize: 20,
})

const dateShortcuts = [
  {
    text: '近 7 天',
    value: () => {
      const end = new Date()
      const start = new Date()
      start.setDate(start.getDate() - 7)
      return [start, end]
    },
  },
  {
    text: '近 30 天',
    value: () => {
      const end = new Date()
      const start = new Date()
      start.setDate(start.getDate() - 30)
      return [start, end]
    },
  },
  {
    text: '近 90 天',
    value: () => {
      const end = new Date()
      const start = new Date()
      start.setDate(start.getDate() - 90)
      return [start, end]
    },
  },
]

const currentTotal = computed(() => (viewMode.value === 'episodes' ? episodeTotal.value : total.value))

const hasSyncableAccount = computed(() => {
  if (filter.accountId) {
    const acc = accounts.value.find((a) => a.id === filter.accountId)
    return !!acc?.readyForSync
  }
  return accounts.value.some((a) => a.readyForSync)
})

const syncStatusHint = computed(() => {
  if (accounts.value.length === 0) {
    return '暂未检测到已绑定的实盘交易所账户，请先在「系统管理 -> 交易所配置」中完成绑定与验证。'
  }
  const activeAcc = filter.accountId
    ? accounts.value.find((a) => a.id === filter.accountId)
    : null
  const syncedTime = activeAcc?.lastSyncedAt || lastSyncedAt.value
  const readyCount = accounts.value.filter((a) => a.readyForSync).length
  const prefix = activeAcc
    ? `当前账户：${activeAcc.remark}（${activeAcc.exchange.toUpperCase()} · ${activeAcc.readyForSync ? '可同步' : '未验证/已停用'}）`
    : `已绑定 ${accounts.value.length} 个实盘账户（${readyCount} 个可同步）`
  return syncedTime
    ? `${prefix} · 最近同步时间：${formatDateTime(syncedTime)}`
    : `${prefix} · 尚未执行实盘成交同步`
})

const hasActiveFilter = computed(() => {
  return !!(
    filter.accountId ||
    filter.dateRange ||
    filter.symbol ||
    filter.action ||
    filter.direction ||
    filter.episodeStatus ||
    filter.source ||
    filter.pnlFilter ||
    filter.reviewStatus ||
    filter.tag
  )
})

const allTagOptions = computed(() => {
  const p = reviewPresets.value
  if (!p) return []
  return Array.from(
    new Set([
      ...p.positiveTags,
      ...p.customPositiveTags,
      ...p.negativeTags,
      ...p.customNegativeTags,
    ])
  )
})

interface DayGroup<T> {
  dayKey: string
  dayLabel: string
  dayPnl: string
  items: T[]
}

const dayGroups = computed<DayGroup<TradeTrajectoryItem>[]>(() => {
  const map = new Map<string, TradeTrajectoryItem[]>()
  for (const item of timelineItems.value) {
    const key = extractLocalDayKey(item.executedAt)
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(item)
  }
  const keys = [...map.keys()].sort((a, b) =>
    filter.order === 'desc' ? b.localeCompare(a) : a.localeCompare(b)
  )
  return keys.map((key) => {
    const items = map.get(key)!
    const dayPnlNum = items.reduce((acc, cur) => acc + (Number(cur.realizedPnl) || 0), 0)
    return {
      dayKey: key,
      dayLabel: formatDayLabel(key),
      dayPnl: String(Number(dayPnlNum.toFixed(6))),
      items,
    }
  })
})

const episodeDayGroups = computed<DayGroup<TradeEpisodeItem>[]>(() => {
  const map = new Map<string, TradeEpisodeItem[]>()
  for (const ep of episodeItems.value) {
    const anchor = ep.closedAt || ep.openedAt
    const key = extractLocalDayKey(anchor)
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(ep)
  }
  const keys = [...map.keys()].sort((a, b) =>
    filter.order === 'desc' ? b.localeCompare(a) : a.localeCompare(b)
  )
  return keys.map((key) => {
    const items = map.get(key)!
    const dayPnlNum = items.reduce((acc, cur) => acc + (Number(cur.realizedPnl) || 0), 0)
    return {
      dayKey: key,
      dayLabel: formatDayLabel(key),
      dayPnl: String(Number(dayPnlNum.toFixed(6))),
      items,
    }
  })
})

async function fetchAccounts() {
  try {
    const res = await tradeTrajectoryApi.getAccounts()
    accounts.value = res.list || []
  } catch {
    accounts.value = []
  }
}

async function fetchPresets() {
  try {
    reviewPresets.value = await tradeTrajectoryApi.getReviewPresets()
  } catch {
    reviewPresets.value = null
  }
}

async function fetchAiModels() {
  try {
    const res = await modelManagementApi.getModels({ is_active: true })
    const list = (res.items || []).filter((m) => m.is_active)
    aiModels.value = list
    const cachedRaw = localStorage.getItem(AI_MODEL_STORAGE_KEY)
    const cachedId = cachedRaw ? Number(cachedRaw) : null
    if (cachedId && list.some((m) => m.id === cachedId)) {
      selectedAiModelId.value = cachedId
    } else {
      const def = list.find((m) => m.is_default) || list[0]
      selectedAiModelId.value = def ? def.id : null
    }
  } catch {
    aiModels.value = []
  }
}

watch(selectedAiModelId, (val) => {
  if (val) {
    localStorage.setItem(AI_MODEL_STORAGE_KEY, String(val))
  } else {
    localStorage.removeItem(AI_MODEL_STORAGE_KEY)
  }
})

async function fetchTimeline() {
  loading.value = true
  try {
    const res = await tradeTrajectoryApi.getTimeline({
      accountId: filter.accountId || undefined,
      symbol: filter.symbol || undefined,
      action: filter.action || undefined,
      source: filter.source || undefined,
      pnlFilter: filter.pnlFilter || undefined,
      reviewStatus: filter.reviewStatus || undefined,
      tag: filter.tag || undefined,
      startTime: filter.dateRange?.[0] || undefined,
      endTime: filter.dateRange?.[1] || undefined,
      order: filter.order,
      page: pagination.page,
      pageSize: pagination.pageSize,
    })
    timelineItems.value = res.list || []
    total.value = res.total ?? 0
    summary.value = res.summary
    availableSymbols.value = res.meta?.symbols || []
    lastSyncedAt.value = res.meta?.lastSyncedAt || null
  } catch {
    timelineItems.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

async function fetchEpisodes() {
  loading.value = true
  try {
    const res = await tradeTrajectoryApi.getEpisodes({
      accountId: filter.accountId || undefined,
      symbol: filter.symbol || undefined,
      direction: filter.direction || undefined,
      status: filter.episodeStatus || undefined,
      source: filter.source || undefined,
      pnlFilter: filter.pnlFilter || undefined,
      reviewStatus: filter.reviewStatus || undefined,
      tag: filter.tag || undefined,
      startTime: filter.dateRange?.[0] || undefined,
      endTime: filter.dateRange?.[1] || undefined,
      order: filter.order,
      page: pagination.page,
      pageSize: pagination.pageSize,
    })
    episodeItems.value = res.list || []
    episodeTotal.value = res.total ?? 0
    episodeSummary.value = res.summary
    availableSymbols.value = res.meta?.symbols || []
    lastSyncedAt.value = res.meta?.lastSyncedAt || null
  } catch {
    episodeItems.value = []
    episodeTotal.value = 0
  } finally {
    loading.value = false
  }
}

function fetchActiveList() {
  return viewMode.value === 'episodes' ? fetchEpisodes() : fetchTimeline()
}

async function handleSync() {
  syncing.value = true
  try {
    const res = await tradeTrajectoryApi.sync({
      accountId: filter.accountId || undefined,
      includeArchive: true,
    })
    const summaryMsg = `同步完成：新增 ${res.insertedCount} 笔，更新 ${res.updatedCount} 笔`
    if (res.warnings && res.warnings.length > 0) {
      ElMessage.warning(`${summaryMsg}（部分产品类型拉取有提示）`)
    } else {
      ElMessage.success(summaryMsg)
    }
    await Promise.all([
      fetchAccounts(),
      fetchActiveList(),
      periodicPanelRef.value?.refresh?.(),
      attributionPanelRef.value?.refresh?.(),
    ])
  } finally {
    syncing.value = false
  }
}

function onAccountChange() {
  pagination.page = 1
  fetchActiveList()
}

function onViewModeChange() {
  pagination.page = 1
  fetchActiveList()
}

function onFilterChange() {
  pagination.page = 1
  fetchActiveList()
}

function resetFilters() {
  filter.accountId = ''
  filter.dateRange = null
  filter.symbol = ''
  filter.action = ''
  filter.direction = ''
  filter.episodeStatus = ''
  filter.source = ''
  filter.pnlFilter = ''
  filter.reviewStatus = ''
  filter.tag = ''
  filter.order = 'desc'
  pagination.page = 1
  fetchActiveList()
}

function openReviewDrawer(item: TradeTrajectoryItem, openKline = true) {
  selectedTrade.value = item
  drawerOpenKline.value = openKline
  drawerVisible.value = true
}

function openEpisodeReplay(ep: TradeEpisodeItem) {
  selectedEpisode.value = ep
  episodeDrawerVisible.value = true
}

function onReviewFromEpisode(trade: TradeTrajectoryItem) {
  episodeDrawerVisible.value = false
  openReviewDrawer(trade, true)
}

async function onReviewSaved(_tradeId: string, _review: TradeReviewItem) {
  await Promise.all([
    fetchActiveList(),
    fetchAccounts(),
    fetchPresets(),
    periodicPanelRef.value?.refresh?.(),
    attributionPanelRef.value?.refresh?.(),
  ])
}

async function onReviewDeleted(_tradeId: string) {
  await Promise.all([
    fetchActiveList(),
    fetchAccounts(),
    fetchPresets(),
    periodicPanelRef.value?.refresh?.(),
    attributionPanelRef.value?.refresh?.(),
  ])
}

function toggleAgentExpand(id: string) {
  const next = new Set(expandedAgentIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedAgentIds.value = next
}

function toggleEpisodeExpand(epId: string) {
  const next = new Set(expandedEpisodeIds.value)
  if (next.has(epId)) next.delete(epId)
  else next.add(epId)
  expandedEpisodeIds.value = next
}

function goExchangeAccounts() {
  router.push('/exchange-accounts')
}

function formatAccountOptionLabel(acc: TrajectoryAccountOption): string {
  return `${acc.remark} (${acc.exchange.toUpperCase()})`
}

function extractLocalDayKey(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function formatDayLabel(dayKey: string): string {
  const now = new Date()
  const todayKey = extractLocalDayKey(now.toISOString())
  const yesterday = new Date(now)
  yesterday.setDate(yesterday.getDate() - 1)
  const yesterdayKey = extractLocalDayKey(yesterday.toISOString())
  if (dayKey === todayKey) return `今天 · ${dayKey}`
  if (dayKey === yesterdayKey) return `昨天 · ${dayKey}`
  const d = new Date(`${dayKey}T12:00:00`)
  if (Number.isNaN(d.getTime())) return dayKey
  return d.toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'short',
  })
}

function formatClock(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleTimeString('zh-CN', {
    hour12: false,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

function formatDateTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    hour12: false,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatHoldDuration(seconds: number | null | undefined, isAvg = false): string {
  if (seconds === null || seconds === undefined) return isAvg ? '-' : '持仓中'
  if (seconds === 0) return isAvg ? '-' : '< 1 分钟'
  if (seconds < 60) return `${seconds} 秒`
  const mins = Math.floor(seconds / 60)
  if (mins < 60) return `${mins} 分`
  const hours = Math.floor(mins / 60)
  const remMins = mins % 60
  if (hours < 24) return remMins > 0 ? `${hours}h ${remMins}m` : `${hours} 小时`
  const days = Math.floor(hours / 24)
  const remHours = hours % 24
  return remHours > 0 ? `${days}天 ${remHours}h` : `${days} 天`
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

function nodeToneClass(item: TradeTrajectoryItem): string {
  const pnl = Number(item.realizedPnl)
  if (Number.isFinite(pnl) && pnl > 0) return 'is-profit'
  if (Number.isFinite(pnl) && pnl < 0) return 'is-loss'
  return 'is-neutral'
}

function episodeNodeTone(ep: TradeEpisodeItem): string {
  if (ep.status === 'open') return 'is-neutral'
  const pnl = Number(ep.realizedPnl)
  if (Number.isFinite(pnl) && pnl > 0) return 'is-profit'
  if (Number.isFinite(pnl) && pnl < 0) return 'is-loss'
  return 'is-neutral'
}

function pnlClass(val: string): string {
  const num = Number(val)
  if (!Number.isFinite(num) || num === 0) return 'is-flat'
  return num > 0 ? 'is-profit' : 'is-loss'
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

function emotionLabel(value: string): string {
  const hit = reviewPresets.value?.emotions.find((e) => e.value === value)
  return hit ? hit.label : value
}

function emotionToneClass(value: string): string {
  const hit = reviewPresets.value?.emotions.find((e) => e.value === value)
  return hit?.tone === 'positive' ? 'is-positive' : 'is-negative'
}

onMounted(async () => {
  await Promise.all([fetchAccounts(), fetchPresets(), fetchAiModels(), fetchActiveList()])
})
</script>

<style scoped>
.trajectory-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-top-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 20px 24px 0;
  box-shadow: var(--shadow-card);
}

.header-main {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 16px;
}

.page-title {
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
  margin-bottom: 4px;
}

.page-desc {
  font-size: 13px;
  color: var(--color-text-muted);
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.account-opt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.account-opt-name {
  font-weight: 600;
  color: var(--color-text-primary);
}

.account-opt-meta {
  font-size: 12px;
  color: var(--color-text-muted);
}

.top-bottom-row {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--color-border-light);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.sync-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--color-text-muted);
  padding-bottom: 10px;
}

.main-tabs :deep(.el-tabs__header) {
  margin: 0;
}

.main-tabs :deep(.el-tabs__nav-wrap::after) {
  display: none;
}

.sync-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--color-text-disabled);
}

.sync-dot.is-ready {
  background: var(--color-profit);
}

/* KPI Grid */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}

.kpi-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 16px 18px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kpi-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.kpi-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.kpi-value.is-profit { color: var(--color-profit); }
.kpi-value.is-loss { color: var(--color-loss); }
.kpi-value.is-flat { color: var(--color-text-primary); }

.kpi-sub {
  font-size: 12px;
  color: var(--color-text-muted);
}

.kpi-progress-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kpi-progress-wrap :deep(.el-progress) {
  flex: 1;
}

/* Timeline Surface */
.timeline-surface {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 20px 24px;
  box-shadow: var(--shadow-card);
}

.filter-bar {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--color-border-light);
}

.filter-inputs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.filter-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.timeline-body {
  min-height: 280px;
  padding-top: 18px;
}

.day-section {
  margin-bottom: 24px;
}

.day-section:last-child {
  margin-bottom: 0;
}

.day-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
  margin-bottom: 14px;
}

.day-header-left,
.day-header-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.day-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.day-count,
.day-pnl-label {
  font-size: 12px;
  color: var(--color-text-muted);
}

.day-pnl-value {
  font-size: 14px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.day-pnl-value.is-profit { color: var(--color-profit); }
.day-pnl-value.is-loss { color: var(--color-loss); }
.day-pnl-value.is-flat { color: var(--color-text-muted); }

.timeline-list {
  display: flex;
  flex-direction: column;
}

.timeline-row {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  gap: 14px;
}

.axis-col {
  display: flex;
  align-items: stretch;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 14px;
}

.axis-time {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.axis-track {
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 14px;
}

.axis-node {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
  margin-top: 4px;
}

.axis-node.is-profit {
  background: var(--color-profit);
  box-shadow: 0 0 0 3px var(--color-profit-bg);
}

.axis-node.is-loss {
  background: var(--color-loss);
  box-shadow: 0 0 0 3px var(--color-loss-bg);
}

.axis-node.is-neutral {
  background: var(--color-primary);
  box-shadow: 0 0 0 3px var(--color-info-bg);
}

.axis-line {
  width: 2px;
  flex: 1;
  background: var(--color-border);
  margin-top: 6px;
}

.timeline-row:last-child .axis-line {
  background: transparent;
}

.trade-card {
  margin-bottom: 14px;
  padding: 16px 18px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}

.trade-card:hover {
  border-color: var(--color-border-strong);
  box-shadow: var(--shadow-md);
}

.trade-card.is-reviewed {
  border-left: 3px solid var(--color-primary);
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.card-head-left,
.card-head-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.symbol-text {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.action-badge {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}

.small-badge {
  font-size: 11px;
  padding: 1px 6px;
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

.chip {
  font-size: 11px;
  font-weight: 500;
  color: var(--color-text-secondary);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-xs);
  padding: 2px 7px;
}

.chip-open,
.chip-agent {
  color: var(--color-primary);
  background: var(--color-info-bg);
  border-color: var(--color-info-border);
}

.account-tag {
  font-size: 12px;
  color: var(--color-text-muted);
}

.review-stars {
  font-size: 12px;
  color: var(--color-warning);
  letter-spacing: 1px;
}

.emotion-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.emotion-chip.is-positive {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.emotion-chip.is-negative {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.status-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.status-pill.is-done {
  color: var(--color-primary);
  background: var(--color-info-bg);
}

.status-pill.is-pending {
  color: var(--color-text-muted);
  background: var(--color-bg-hover);
}

.card-metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
}

.card-metrics.ep-metrics {
  grid-template-columns: repeat(6, minmax(0, 1fr));
}

.metric-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.metric-pnl {
  text-align: right;
}

.m-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.m-val {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.m-val.is-profit { color: var(--color-profit); }
.m-val.is-loss { color: var(--color-loss); }

.m-pnl-num {
  font-size: 14px;
  font-weight: 700;
}

.m-pnl-num.is-profit { color: var(--color-profit); }
.m-pnl-num.is-loss { color: var(--color-loss); }
.m-pnl-num.is-flat { color: var(--color-text-muted); }

/* Episode nested legs */
.ep-legs-panel {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: #FAFBFD;
  border: 1px solid var(--color-border-light);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ep-leg-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.ep-leg-left,
.ep-leg-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.leg-clock {
  color: var(--color-text-muted);
}

.leg-pnl {
  font-weight: 700;
}

.leg-pnl.is-profit { color: var(--color-profit); }
.leg-pnl.is-loss { color: var(--color-loss); }
.leg-pnl.is-flat { color: var(--color-text-muted); }

.agent-strip {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: #F8FAFF;
  border: 1px solid var(--color-info-border);
}

.agent-strip-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  cursor: pointer;
  margin-bottom: 4px;
}

.agent-strip-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-primary-dark);
}

.agent-strip-toggle {
  font-size: 12px;
  color: var(--color-primary);
}

.agent-strip-text {
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.agent-strip-text.is-clamped {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.agent-strip-extra {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--color-info-border);
}

.agent-extra-line {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.6;
}

.review-preview {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--color-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.review-tags-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.r-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.r-tag.is-positive {
  color: var(--color-profit);
  background: var(--color-profit-bg);
}

.r-tag.is-negative {
  color: var(--color-loss);
  background: var(--color-loss-bg);
}

.review-action-line {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.5;
}

.card-foot {
  margin-top: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.foot-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--color-text-muted);
}

.foot-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.empty-state {
  padding: 36px 0;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
  padding-top: 18px;
  border-top: 1px solid var(--color-border-light);
}

@media (max-width: 1200px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .card-metrics,
  .card-metrics.ep-metrics {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 768px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .timeline-row {
    grid-template-columns: 1fr;
  }
  .axis-col {
    justify-content: flex-start;
    padding-top: 0;
  }
  .axis-track {
    display: none;
  }
}
</style>
