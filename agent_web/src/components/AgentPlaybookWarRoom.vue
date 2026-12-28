<template>
  <div class="cio-war-room" v-loading="loading">
    <!-- 1. 极简作战室顶栏（去掉与上方重复的 4 格 KPI，情报与修订历史收进抽屉） -->
    <div class="wr-card wr-hero-bar">
      <div class="wr-hero-top">
        <div class="wr-title-group">
          <h3 class="wr-title">{{ sniperMode ? 'V8 极简狙击作战室' : 'CIO 作战计划室' }}</h3>
          <span v-if="sniperMode" class="wr-pill wr-pill--sniper">4H+ 狙击 · Maker直挂</span>
          <button
            v-if="playbook"
            type="button"
            class="wr-pill wr-pill--primary wr-pill--btn"
            title="查看计划表修订历史"
            @click="historyDrawerVisible = true"
          >
            v{{ playbook.version }} · 历史 ({{ history.length }})
          </button>
          <span
            v-if="playbook"
            class="wr-pill"
            :class="`wr-pill--${postureTagType(playbook.capital_plan.capital_posture)}`"
          >
            {{ postureLabel(playbook.capital_plan.capital_posture) }}
          </span>
          <span v-if="!sniperMode && playbook?.last_update_scope" class="wr-subtle-tag">
            {{ playbook.last_update_scope === 'tactical' ? '战术更新' : '全量战略更新' }}
          </span>
          <span
            v-if="playbook?.manual_lock"
            class="wr-pill wr-pill--warning"
            title="主计划已锁定：屏蔽常规自动重规划，仅运行执行核验与证伪熔断"
          >
            {{ playbook.manual_lock_breached_at ? '⚠ 证伪已熔断' : '🔒 主计划已锁定' }}
          </span>
          <span v-if="playbook?.planner_model_name" class="wr-subtle-tag">
            主脑: {{ playbook.planner_model_name }}
          </span>
          <span v-if="playbook?.as_of" class="wr-meta-time">
            更新于 {{ formatTime(playbook.as_of) }}
          </span>
        </div>

        <div class="wr-actions">
          <el-button
            size="small"
            type="success"
            plain
            @click="manualDrawerVisible = true"
          >
            编排 / 导入主计划
          </el-button>
          <el-button
            v-if="playbook"
            size="small"
            :type="playbook.manual_lock ? 'warning' : 'info'"
            plain
            :loading="lockToggling"
            @click="handleToggleManualLock"
          >
            {{ playbook.manual_lock ? '解除锁定' : '锁定主计划' }}
          </el-button>
          <el-button
            v-if="playbook"
            size="small"
            plain
            @click="intelDrawerVisible = true"
          >
            情报 ({{ macroCalendarList.length }}日历 · {{ playbook.news_references?.length || 0 }}资讯)
          </el-button>
          <template v-if="sniperMode">
            <el-button size="small" :loading="replanning" type="primary" @click="handleReplan('tactical')">
              立即重估计划
            </el-button>
          </template>
          <template v-else>
            <el-button size="small" :loading="replanning" type="primary" @click="handleReplan('tactical')">
              战术重估
            </el-button>
            <el-button size="small" :loading="replanning" type="warning" plain @click="handleReplan('strategic')">
              战略重估
            </el-button>
          </template>
          <el-button size="small" plain @click="openTriggerDialog()">
            + 哨兵
          </el-button>
          <el-button size="small" plain @click="openDirectiveDialog">
            下指令
          </el-button>
        </div>
      </div>

      <div v-if="playbook?.manual_lock_breached_at" class="wr-capital-strip">
        <div class="lockout-banner">
          <span>
            <b>主计划证伪熔断告警</b>（{{ formatTime(playbook.manual_lock_breached_at) }}）：
            {{ playbook.manual_lock_breach_reason || '价格已击穿战略证伪线' }}。系统已自动撤单暂停，请重新编排/导入主计划或点击「战略重估」。
          </span>
        </div>
      </div>

      <div v-if="playbook && (activeGoalCooldownText || mergedCapitalBrief)" class="wr-capital-strip">
        <div v-if="activeGoalCooldownText" class="lockout-banner">
          <span>达标强制冷静锁定期生效中，锁定至 <b>{{ activeGoalCooldownText }}</b>（期间拦截一切新开仓）</span>
        </div>

        <div v-if="mergedCapitalBrief" class="capital-brief-bar">
          <span class="capital-brief-tag">资金与波段纪律</span>
          <span class="capital-brief-text" :class="{ 'is-single-line': !capitalNoteExpanded }">
            {{ mergedCapitalBrief }}
          </span>
          <button
            v-if="mergedCapitalBrief.length > 70"
            type="button"
            class="expand-link expand-link--inline"
            @click="capitalNoteExpanded = !capitalNoteExpanded"
          >
            {{ capitalNoteExpanded ? '收起' : '展开' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="!playbook && !loading" class="wr-card empty-card">
      <el-empty
        description="尚未制定 CIO 作战计划表，点击右上角「战略重估」或启动 Agent 即可生成"
        :image-size="56"
      />
    </div>

    <!-- 2. 100% 全宽主作战区 -->
    <div v-if="playbook" class="wr-layout-grid">
      <div class="wr-main-col">
        <!-- V8 极简狙击专属：1D 大周期气候与核心结构锚点条（替代冗长双 Markdown 研报） -->
        <section v-if="sniperMode" class="wr-card sniper-anchor-strip">
          <div class="sas-row">
            <div class="sas-item">
              <span class="sas-label">1D 大周期气候</span>
              <div class="sas-val-row">
                <el-tag :type="biasType(playbook.strategic_view.bias)" size="small" effect="dark">
                  {{ biasLabel(playbook.strategic_view.bias) }}
                </el-tag>
                <el-tag size="small" type="info" effect="plain">
                  {{ regimeLabel(playbook.tactical_view.regime) }}
                </el-tag>
              </div>
            </div>
            <div class="sas-item">
              <span class="sas-label">战略证伪硬开关</span>
              <div class="sas-val-row">
                <strong v-if="playbook.strategic_view.falsification_price" class="sas-falsif">
                  {{ formatDynamicPrice(playbook.strategic_view.falsification_price) }}
                </strong>
                <span v-else class="meta-text">未设定</span>
                <el-tooltip
                  v-if="playbook.strategic_view.falsification_condition"
                  :content="playbook.strategic_view.falsification_condition"
                  placement="top"
                >
                  <span class="sas-hint-tag">条件</span>
                </el-tooltip>
              </div>
            </div>
            <div class="sas-item">
              <span class="sas-label">关键支撑 (1D/4H)</span>
              <div class="sas-levels">
                <span v-for="(s, idx) in (playbook.strategic_view.key_supports || []).slice(0, 3)" :key="idx" class="sas-lv is-sup">
                  {{ formatDynamicPrice(s) }}
                </span>
                <span v-if="!(playbook.strategic_view.key_supports || []).length" class="meta-text">-</span>
              </div>
            </div>
            <div class="sas-item">
              <span class="sas-label">关键阻力 (1D/4H)</span>
              <div class="sas-levels">
                <span v-for="(r, idx) in (playbook.strategic_view.key_resistances || []).slice(0, 3)" :key="idx" class="sas-lv is-res">
                  {{ formatDynamicPrice(r) }}
                </span>
                <span v-if="!(playbook.strategic_view.key_resistances || []).length" class="meta-text">-</span>
              </div>
            </div>
            <div class="sas-item sas-item--wide">
              <span class="sas-label">三维算仓与定调</span>
              <div class="sas-pos-bias">
                {{ playbook.strategic_view.positioning_bias || playbook.tactical_view.summary || '顺 1D 大势找 4H 结构波段，0 盘中情绪干预' }}
              </div>
            </div>
          </div>
        </section>

        <!-- 2.1 行动计划置顶展示 -->
        <section class="wr-card plans-section">
          <div class="section-head">
            <div class="section-head-left">
              <h4 class="section-title">{{ sniperMode ? '4H+ 狙击行动计划卡' : '当前行动计划' }}</h4>
              <span class="count-pill">{{ playbook.action_plans.length }} 条</span>
              <span v-if="sniperMode" class="sniper-rule-chip">
                TP1 1.0~1.35R 解锁保本 · 震荡支持上下双挂 OCO
              </span>
            </div>
            <div
              v-if="playbook.next_tactical_review_at"
              class="next-review-chip"
              :class="{ 'is-overdue': tacticalOverdueMinutes > 0 }"
            >
              <template v-if="tacticalOverdueMinutes > 0">
                <span>原定 {{ formatTime(playbook.next_tactical_review_at) }} 复核已逾期 {{ formatOverdueDuration(tacticalOverdueMinutes) }}</span>
                <button
                  type="button"
                  class="overdue-fix-link"
                  :disabled="replanning"
                  @click="handleReplan('tactical')"
                >
                  立即补跑
                </button>
              </template>
              <template v-else>
                下次战术复核 {{ formatTime(playbook.next_tactical_review_at) }}
              </template>
            </div>
          </div>

          <div v-if="playbook.action_plans.length" class="plans-list-grid">
            <ActionPlanCard
              v-for="plan in playbook.action_plans"
              :key="plan.plan_id"
              :plan="plan"
              :current-price="resolveLivePrice(plan.symbol)"
              :playbook-as-of="playbook.as_of"
              :clickable="true"
              @action="handlePlanAction"
              @focus="$emit('focus-plan', $event)"
            />
          </div>
          <el-empty
            v-else
            :description="
              activeWakeupTriggers.length
                ? `当前空仓观望，已布设 ${activeWakeupTriggers.length} 条零 Token 唤醒哨兵盯盘待命`
                : '当前空仓观望，暂无待触发行动计划（等待高赔率机会或下一次战术复核）'
            "
            :image-size="44"
          />
        </section>

        <!-- 2.2 V8 极简狙击模式：精炼单卡 4H 逻辑要点（<=200字）；传统模式保留双 Markdown 长文研报 -->
        <section v-if="sniperMode" class="wr-card sniper-brief-card">
          <div class="horizon-head">
            <div class="horizon-head-left">
              <span class="horizon-dot horizon-dot--tactical" />
              <span class="horizon-title">本版 4H+ 狙击逻辑要点</span>
              <span v-if="playbook.trigger_reason" class="horizon-span-pill">{{ playbook.trigger_reason }}</span>
            </div>
            <div class="horizon-head-right">
              <span class="horizon-head-meta">
                更新 {{ formatTime(playbook.tactical_view.updated_at || playbook.as_of) }}
              </span>
            </div>
          </div>
          <div v-if="playbook.revision_summary" class="sniper-rev-callout">
            <b>修订摘要：</b>{{ playbook.revision_summary }}
          </div>
          <div class="playbook-markdown sniper-brief-md" v-html="tacticalMarkdownHtml" />
          <div v-if="playbook.tactical_view.key_catalysts?.length" class="sniper-catalysts">
            <span class="sas-label">催化与关注：</span>
            <span v-for="(c, idx) in playbook.tactical_view.key_catalysts" :key="idx" class="catalyst-chip">{{ c }}</span>
          </div>
        </section>

        <!-- 传统模式：短期战术计划 & 长期战略计划双 Markdown 研报 -->
        <section v-else class="horizon-stack">
          <!-- 短期战术计划 -->
          <div class="wr-card md-plan-card">
            <div class="horizon-head">
              <div class="horizon-head-left">
                <span class="horizon-dot horizon-dot--tactical" />
                <span class="horizon-title">短期战术计划</span>
                <span class="horizon-span-pill">{{ playbook.tactical_view.horizon }}</span>
                <el-tag size="small" type="info" effect="plain">
                  {{ regimeLabel(playbook.tactical_view.regime) }}
                </el-tag>
              </div>
              <div class="horizon-head-right">
                <span class="horizon-head-meta">
                  更新 {{ formatTime(playbook.tactical_view.updated_at || playbook.as_of) }}
                  <template v-if="playbook.next_tactical_review_at">
                    · 下次复核 {{ formatTime(playbook.next_tactical_review_at) }}
                  </template>
                </span>
                <button
                  type="button"
                  class="expand-link"
                  @click="tacticalExpanded = !tacticalExpanded"
                >
                  {{ tacticalExpanded ? '收起' : '展开全文' }}
                </button>
              </div>
            </div>

            <div
              class="playbook-markdown"
              :class="{ 'is-collapsed': !tacticalExpanded }"
              v-html="tacticalMarkdownHtml"
            />
          </div>

          <!-- 长期战略计划 -->
          <div class="wr-card md-plan-card">
            <div class="horizon-head">
              <div class="horizon-head-left">
                <span class="horizon-dot horizon-dot--strategic" />
                <span class="horizon-title">长期战略计划</span>
                <span class="horizon-span-pill">{{ playbook.strategic_view.horizon }}</span>
                <el-tag :type="biasType(playbook.strategic_view.bias)" size="small" effect="dark">
                  {{ biasLabel(playbook.strategic_view.bias) }}
                </el-tag>
                <span
                  v-if="playbook.strategic_view.falsification_price"
                  class="meta-pill meta-pill--danger"
                  :title="playbook.strategic_view.falsification_condition || '触及即强制升级全量战略重审'"
                >
                  证伪线 {{ playbook.strategic_view.falsification_price }}
                </span>
                <span
                  v-if="playbook.strategic_view.exhaustion_zone_low && playbook.strategic_view.exhaustion_zone_high"
                  class="meta-pill meta-pill--warn"
                  title="深水末端降杠杆区：顺势追尾仓杠杆自动限制 <= 3x"
                >
                  降杠杆区 {{ playbook.strategic_view.exhaustion_zone_low }}-{{ playbook.strategic_view.exhaustion_zone_high }}
                </span>
              </div>
              <div class="horizon-head-right">
                <span class="horizon-head-meta">
                  更新 {{ formatTime(playbook.strategic_view.updated_at) }}
                  <template v-if="playbook.next_strategic_review_at">
                    · 下次复核 {{ formatTime(playbook.next_strategic_review_at) }}
                  </template>
                </span>
                <button
                  type="button"
                  class="expand-link"
                  @click="strategicExpanded = !strategicExpanded"
                >
                  {{ strategicExpanded ? '收起' : '展开全文' }}
                </button>
              </div>
            </div>

            <div
              class="playbook-markdown"
              :class="{ 'is-collapsed': !strategicExpanded }"
              v-html="strategicMarkdownHtml"
            />
          </div>
        </section>

        <!-- 2.3 极简 3 Tab 治理区：唤醒哨兵 / 交易复盘 / 人工纪律与指令（修订历史收进顶部版本号抽屉） -->
        <section class="wr-card tabs-panel-card">
          <el-tabs v-model="activeTab" class="war-room-tabs">
            <el-tab-pane
              :label="`唤醒哨兵 (${activeWakeupTriggers.length}${triggeredWakeupCount > 0 ? ` · ${triggeredWakeupCount}已唤醒` : ''})`"
              name="sentinels"
            >
              <div class="sub-toolbar">
                <div class="section-head-left">
                  <span class="count-pill">
                    {{ activeWakeupTriggers.length }} 守望中
                  </span>
                  <span v-if="triggeredWakeupCount > 0" class="count-pill is-triggered">
                    {{ triggeredWakeupCount }} 已唤醒
                  </span>
                  <span class="meta-text">1 分钟级零 Token 守望：关键价警报线 / 定时闹钟</span>
                </div>
                <el-button size="small" type="primary" plain @click="openTriggerDialog()">
                  + 新增哨兵
                </el-button>
              </div>

              <div v-if="visibleWakeupTriggers.length" class="sentinels-grid">
                <div
                  v-for="wt in visibleWakeupTriggers"
                  :key="wt.trigger_id"
                  class="sentinel-card sentinel-card--lean"
                  :class="[`is-${wt.status}`, `is-purpose-${wt.purpose}`, { 'is-clickable': Boolean(wt.symbol) }]"
                  @click="wt.symbol && $emit('focus-symbol', wt.symbol)"
                >
                  <div class="st-top">
                    <div class="st-badges">
                      <span class="st-status-pill" :class="`is-${wt.status}`">
                        {{ triggerStatusLabel(wt) }}
                      </span>
                      <span class="st-purpose-pill" :class="`is-${wt.purpose}`">
                        {{ triggerPurposeLabel(wt.purpose) }}
                      </span>
                      <strong v-if="wt.symbol" class="st-symbol">{{ wt.symbol }}</strong>
                      <span class="st-source-tag">{{ wt.source === 'human' ? '人工' : 'AI' }}</span>
                    </div>
                    <el-button
                      size="small"
                      text
                      :type="wt.status === 'watching' || wt.status === 'armed' ? 'danger' : 'info'"
                      class="st-cancel-btn"
                      @click.stop="handleCancelTrigger(wt.trigger_id)"
                    >
                      {{ wt.status === 'watching' || wt.status === 'armed' ? '取消' : '移除' }}
                    </el-button>
                  </div>

                  <div class="st-label">{{ wt.label }}</div>

                  <div class="st-lean-meta">
                    <span class="st-lean-cond">
                      <template v-if="wt.kind === 'scheduled_time'">
                        定时 <b>{{ formatTime(wt.wake_at) }}</b>
                        <template v-if="wt.status === 'watching' && wt.wake_at">
                          · {{ formatTriggerCountdown(wt.wake_at) }}
                        </template>
                      </template>
                      <template v-else>
                        {{ (wt.direction || wt.break_direction) === 'above' ? '上破' : '跌破' }}
                        <b>{{ formatDynamicPrice(wt.target_price || wt.break_level) }}</b>
                        <template v-if="sentinelLiveProgress(wt)"> · {{ sentinelLiveProgress(wt)!.text }}</template>
                      </template>
                    </span>
                    <span v-if="wt.expires_at && (wt.status === 'watching' || wt.status === 'armed')" class="meta-text">
                      至 {{ formatTime(wt.expires_at) }}
                    </span>
                  </div>
                </div>
              </div>
              <div v-else class="sentinel-empty-hint">
                暂无活跃唤醒哨兵，点击右上角可添加关键价警报线或定时闹钟。
              </div>
            </el-tab-pane>

            <el-tab-pane
              :label="sniperMode ? `确定性战绩 (${deterministicOutcomes.length})` : `交易复盘 (${postMortems.length})`"
              name="postmortems"
            >
              <template v-if="sniperMode">
                <div class="sub-toolbar">
                  <span class="meta-text">
                    V8 极简模式启用 <b>0-LLM 确定性战绩记账</b>（自动统计连损并触发 0.5× 止血系数，零情绪化反思开销）。
                  </span>
                  <div v-if="deterministicOutcomes.length" class="outcome-kpi-inline">
                    <span>共 {{ deterministicOutcomes.length }} 笔</span>
                    <span :class="deterministicTotalPnl >= 0 ? 'text-profit' : 'text-loss'">
                      净盈亏 {{ deterministicTotalPnl >= 0 ? '+' : '' }}{{ deterministicTotalPnl.toFixed(2) }} U
                    </span>
                  </div>
                </div>
                <div v-if="deterministicOutcomes.length" class="list-stack">
                  <div v-for="(rec, idx) in deterministicOutcomes" :key="rec.plan_id || idx" class="item-card">
                    <div class="item-head">
                      <div class="item-head-left">
                        <strong>{{ rec.symbol || 'ETHUSDT' }}</strong>
                        <span class="dir-mini-pill" :class="rec.direction === 'long' ? 'is-long' : 'is-short'">
                          {{ rec.direction === 'long' ? '多' : '空' }}
                        </span>
                        <span v-if="rec.trend_alignment" class="wr-subtle-tag">
                          {{ alignmentShortLabel(rec.trend_alignment) }}
                        </span>
                        <span
                          class="num-badge"
                          :class="Number(rec.realized_pnl || 0) >= 0 ? 'text-profit' : 'text-loss'"
                        >
                          {{ Number(rec.realized_pnl || 0) >= 0 ? '+' : '' }}{{ Number(rec.realized_pnl || 0).toFixed(2) }} U
                        </span>
                        <span v-if="rec.entry_price && rec.exit_price" class="meta-text">
                          {{ formatDynamicPrice(rec.entry_price) }} → {{ formatDynamicPrice(rec.exit_price) }}
                        </span>
                      </div>
                      <span class="meta-text">{{ rec.closed_at ? formatTime(rec.closed_at) : '-' }}</span>
                    </div>
                  </div>
                </div>
                <el-empty v-else description="尚无已平仓的确定性战绩记录，平仓后将自动写入" :image-size="44" />
              </template>
              <template v-else>
                <div class="sub-toolbar">
                  <span class="meta-text">金额与收益率自动对账 OKX 真实平仓成交（仅出复盘报告，AI 不自动改写纪律）。</span>
                  <el-button
                    v-if="postMortems.length"
                    size="small"
                    type="primary"
                    plain
                    :loading="reconciling"
                    @click="handleReconcilePostMortems"
                  >
                    按交易所校准
                  </el-button>
                </div>
                <div v-if="postMortems.length" class="list-stack">
                  <div v-for="pm in postMortems" :key="pm.review_id" class="item-card">
                    <div class="item-head">
                      <div class="item-head-left">
                        <strong>{{ pm.symbol }}</strong>
                        <span class="dir-mini-pill" :class="pm.side === 'long' ? 'is-long' : 'is-short'">
                          {{ pm.side === 'long' ? '多' : '空' }}
                        </span>
                        <span class="num-badge" :class="pm.realized_pnl >= 0 ? 'text-profit' : 'text-loss'">
                          {{ pm.realized_pnl >= 0 ? '+' : '' }}{{ pm.realized_pnl.toFixed(2) }} USDT
                          ({{ pm.return_pct >= 0 ? '+' : '' }}{{ pm.return_pct.toFixed(2) }}%)
                        </span>
                        <span class="meta-text">纪律 {{ pm.discipline_score }}/5 · 持仓 {{ pm.holding_hours }}h</span>
                      </div>
                      <span class="meta-text">{{ formatTime(pm.created_at) }}</span>
                    </div>
                    <p class="item-body">{{ pm.summary }}</p>
                    <div v-if="pm.improvement_action" class="pm-improve">改进：{{ pm.improvement_action }}</div>
                  </div>
                </div>
                <el-empty v-else description="尚无平仓复盘记录，每笔持仓结束后将自动生成计划对比复盘" :image-size="48" />
              </template>
            </el-tab-pane>

            <el-tab-pane :label="`纪律与指令 (${directives.length + lessons.length})`" name="governance">
              <div class="gov-split-block">
                <div class="sub-toolbar">
                  <span class="meta-text"><b>投委会指令 ({{ directives.length }})</b> · 最高优先级硬约束</span>
                  <el-button size="small" type="primary" plain @click="openDirectiveDialog">+ 下达指令</el-button>
                </div>
                <div v-if="directives.length" class="list-stack" style="margin-bottom: 16px">
                  <div v-for="dir in directives" :key="dir.directive_id" class="item-card directive-row">
                    <div class="item-head-left">
                      <el-tag size="small" :type="dir.scope === 'global' ? 'primary' : 'warning'" effect="plain">
                        {{ dir.scope === 'global' ? '全局指令' : dir.symbol }}
                      </el-tag>
                      <span class="directive-text">{{ dir.content }}</span>
                      <span class="meta-text">{{ formatTime(dir.created_at) }}</span>
                    </div>
                    <el-button size="small" text type="danger" @click="handleDeleteDirective(dir.directive_id)">撤销</el-button>
                  </div>
                </div>
                <div v-else class="gov-empty-inline">暂无投委会指令</div>

                <div class="sub-toolbar">
                  <span class="meta-text"><b>人工交易纪律 ({{ lessons.length }})</b> · 仅人工维护，AI 不会自动改写</span>
                  <el-button size="small" plain @click="lessonDialogVisible = true">+ 新增纪律</el-button>
                </div>
                <div v-if="lessons.length" class="list-stack">
                  <div v-for="ls in lessons" :key="ls.lesson_id" class="item-card">
                    <div class="item-head">
                      <div class="item-head-left">
                        <el-tag v-if="ls.pinned" type="warning" size="small" effect="dark">置顶</el-tag>
                        <el-tag size="small" type="info" effect="plain">{{ ls.category }}</el-tag>
                        <strong>{{ ls.title }}</strong>
                      </div>
                      <div class="item-ops">
                        <el-switch
                          :model-value="ls.enabled"
                          size="small"
                          @change="(v: unknown) => handleToggleLesson(ls, 'enabled', Boolean(v))"
                        />
                        <el-button size="small" text @click="handleToggleLesson(ls, 'pinned', !ls.pinned)">
                          {{ ls.pinned ? '取消置顶' : '置顶' }}
                        </el-button>
                        <el-button size="small" text type="danger" @click="handleDeleteLesson(ls.lesson_id)">删除</el-button>
                      </div>
                    </div>
                    <p class="item-body">{{ ls.rule_text }}</p>
                  </div>
                </div>
                <div v-else class="gov-empty-inline">暂无人工纪律规则</div>
              </div>
            </el-tab-pane>
          </el-tabs>
        </section>
      </div>
    </div>

    <!-- 侧滑抽屉：本版参考情报（宏观财经日历 + 消息面分析引用） -->
    <el-drawer v-model="intelDrawerVisible" title="本版参考情报（宏观日历与消息面）" size="460px">
      <div v-if="playbook" class="intel-drawer-stack">
        <div class="intel-drawer-sec">
          <div class="intel-head">
            <span class="intel-title">宏观财经日历</span>
            <span class="meta-text">{{ macroCalendarList.length }} 项重要节点</span>
          </div>
          <div v-if="macroCalendarList.length" class="macro-list">
            <div
              v-for="(ev, idx) in macroCalendarList"
              :key="ev.event_id || idx"
              class="macro-row"
              :class="{ 'is-tier1': ev.is_tier1_crypto_event, 'is-imminent': isMacroImminent(ev) }"
            >
              <div class="macro-row-top">
                <span class="macro-countdown" :class="{ 'is-imminent': isMacroImminent(ev) }">
                  {{ formatMacroCountdown(ev) }}
                </span>
                <span class="macro-bj">{{ ev.release_time_bj }}</span>
              </div>
              <div class="macro-row-title">
                <span v-if="ev.is_tier1_crypto_event" class="tier1-dot" title="高危加密影响事件" />
                <span>{{ ev.title }}</span>
              </div>
              <div v-if="ev.actual || ev.forecast || ev.previous" class="macro-row-nums">
                <span v-if="ev.actual" class="macro-actual">公布 <b>{{ ev.actual }}</b></span>
                <span v-if="ev.forecast">预期 <b>{{ ev.forecast }}</b></span>
                <span v-if="ev.previous">前值 <b>{{ ev.previous }}</b></span>
              </div>
            </div>
          </div>
          <div v-else class="intel-empty">未来 72 小时暂无高危宏观节点</div>
        </div>

        <div class="intel-drawer-sec">
          <div class="intel-head">
            <span class="intel-title">消息面参考资讯</span>
            <span class="meta-text">{{ playbook.news_references?.length || 0 }} 条</span>
          </div>
          <div v-if="playbook.web_news_sources?.length" class="news-source-bar">
            来源：{{ playbook.web_news_sources.join(' · ') }}
            <template v-if="playbook.web_news_fetched_at">
              · {{ formatTime(playbook.web_news_fetched_at) }}
            </template>
          </div>
          <div v-if="playbook.news_references?.length" class="news-list">
            <div v-for="(item, idx) in playbook.news_references" :key="idx" class="news-row">
              <div class="news-row-meta">
                <span class="news-source-pill">{{ item.source || '消息面分析' }}</span>
                <span v-if="item.published_at" class="news-time">{{ item.published_at }}</span>
              </div>
              <a
                v-if="item.url"
                :href="item.url"
                target="_blank"
                rel="noopener noreferrer"
                class="news-link"
              >
                {{ item.title }}
              </a>
              <span v-else class="news-text">{{ item.title }}</span>
            </div>
          </div>
          <div v-else class="intel-empty">本版未引用外部快讯（请在「消息面分析」开启采集任务）</div>
        </div>
      </div>
    </el-drawer>

    <!-- 侧滑抽屉：计划表修订历史 -->
    <el-drawer v-model="historyDrawerVisible" :title="`计划表修订历史 (${history.length})`" size="520px">
      <div v-if="history.length" class="list-stack">
        <div v-for="item in history" :key="item.playbook_id" class="item-card">
          <div class="item-head">
            <div class="item-head-left">
              <span class="wr-pill wr-pill--primary">v{{ item.version }}</span>
              <span class="wr-pill" :class="`wr-pill--${postureTagType(item.capital_plan.capital_posture)}`">
                {{ postureLabel(item.capital_plan.capital_posture) }}
              </span>
              <span class="meta-text">{{ item.trigger_reason }}</span>
            </div>
            <span class="meta-text">{{ formatTime(item.as_of) }}</span>
          </div>
          <p class="item-body">{{ item.revision_summary }}</p>
        </div>
      </div>
      <el-empty v-else description="暂无历史修订记录" :image-size="48" />
    </el-drawer>

    <!-- 下达投委会指令弹窗 -->
    <el-dialog v-model="directiveDialogVisible" title="下达投委会指令" width="560px">
      <el-form label-position="top">
        <el-form-item label="作用范围">
          <el-radio-group v-model="directiveForm.scope">
            <el-radio-button value="global">全局约束</el-radio-button>
            <el-radio-button value="symbol">指定标的</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="directiveForm.scope === 'symbol'" label="交易对">
          <el-input v-model="directiveForm.symbol" placeholder="如 ETHUSDT" />
        </el-form-item>
        <el-form-item label="指令内容（强制注入 CIO 规划与入场终审）">
          <el-input
            v-model="directiveForm.content"
            type="textarea"
            :rows="6"
            :maxlength="10000"
            show-word-limit
            placeholder="例如：本周重要宏观数据前控制仓位，仅允许逢低回踩做多，禁止追高"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="directiveDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleCreateDirective">下达指令</el-button>
      </template>
    </el-dialog>

    <!-- 新增人工交易纪律弹窗 -->
    <el-dialog v-model="lessonDialogVisible" title="新增交易纪律" width="480px">
      <el-form label-position="top">
        <el-form-item label="规则标题">
          <el-input v-model="lessonForm.title" placeholder="例如：禁止在资金费率极端正值时追多" />
        </el-form-item>
        <el-form-item label="分类">
          <el-select v-model="lessonForm.category" style="width: 100%">
            <el-option value="risk" label="风险控制 (risk)" />
            <el-option value="capital" label="资金规划 (capital)" />
            <el-option value="entry" label="入场时机 (entry)" />
            <el-option value="exit" label="止盈止损 (exit)" />
            <el-option value="regime" label="行情环境 (regime)" />
            <el-option value="sizing" label="仓位管理 (sizing)" />
          </el-select>
        </el-form-item>
        <el-form-item label="具体细则">
          <el-input
            v-model="lessonForm.rule_text"
            type="textarea"
            :rows="3"
            placeholder="描述触发条件与必须遵守的操作纪律"
          />
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="lessonForm.pinned">置顶保护（AI 自动复盘不得覆盖或淘汰）</el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="lessonDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleCreateLesson">保存纪律</el-button>
      </template>
    </el-dialog>

    <!-- 新增零 Token 条件唤醒哨兵弹窗（极简两类：关键价位线 / 定时闹钟） -->
    <el-dialog v-model="triggerDialogVisible" title="新增零 Token 条件唤醒哨兵" width="520px">
      <el-form label-position="top">
        <div class="trig-form-row">
          <el-form-item label="哨兵类型" class="trig-col">
            <el-select v-model="triggerForm.kind" style="width: 100%">
              <el-option value="price_cross" label="关键价警报线：现价突破/跌破立即唤醒" />
              <el-option value="scheduled_time" label="定时闹钟：倒计时到点唤醒 AI" />
            </el-select>
          </el-form-item>

          <el-form-item label="唤醒用途" class="trig-col">
            <el-select v-model="triggerForm.purpose" style="width: 100%">
              <el-option value="replan" label="战术重估（唤醒 CIO 评估是否跟单/改计划）" />
              <el-option value="position_guard" label="持仓主动防守（破位失败提前减仓/离场）" />
              <el-option value="entry_check" label="入场机会复核" />
            </el-select>
          </el-form-item>
        </div>

        <div v-if="triggerForm.kind !== 'scheduled_time'" class="trig-form-row">
          <el-form-item label="监控交易对" class="trig-col">
            <el-select
              v-if="symbolOptions.length"
              v-model="triggerForm.symbol"
              filterable
              allow-create
              default-first-option
              style="width: 100%"
            >
              <el-option v-for="s in symbolOptions" :key="s" :value="s" :label="s" />
            </el-select>
            <el-input v-else v-model="triggerForm.symbol" placeholder="如 ETHUSDT" />
          </el-form-item>

          <el-form-item label="当前参考市价" class="trig-col">
            <div class="trig-live-px">
              {{ triggerFormLivePrice ? formatDynamicPrice(triggerFormLivePrice) : '等待行情加载' }}
            </div>
          </el-form-item>
        </div>

        <!-- 类型 1：关键价警报线 -->
        <template v-if="triggerForm.kind === 'price_cross'">
          <div class="trig-form-row">
            <el-form-item label="触发方向" class="trig-col">
              <el-radio-group v-model="triggerForm.direction">
                <el-radio-button value="above">现价向上突破</el-radio-button>
                <el-radio-button value="below">现价向下跌破</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="触发价位 (target_price)" class="trig-col">
              <el-input-number
                v-model="triggerForm.target_price"
                :min="0"
                :controls="false"
                style="width: 100%"
              />
            </el-form-item>
          </div>
        </template>

        <!-- 类型 4：定时唤醒 -->
        <template v-else-if="triggerForm.kind === 'scheduled_time'">
          <div class="trig-form-row">
            <el-form-item label="倒计时分钟数（距今多少分钟后唤醒 CIO）" class="trig-col">
              <el-input-number v-model="triggerForm.wake_after_minutes" :min="2" :max="4320" style="width: 100%" />
            </el-form-item>
            <el-form-item label="快捷预设" class="trig-col">
              <div class="trig-quick-mins">
                <el-button size="small" plain @click="triggerForm.wake_after_minutes = 15">15m</el-button>
                <el-button size="small" plain @click="triggerForm.wake_after_minutes = 30">30m</el-button>
                <el-button size="small" plain @click="triggerForm.wake_after_minutes = 60">1h</el-button>
                <el-button size="small" plain @click="triggerForm.wake_after_minutes = 240">4h</el-button>
              </div>
            </el-form-item>
          </div>
        </template>

        <div class="trig-form-row">
          <el-form-item label="有效期（小时）" class="trig-col">
            <el-input-number v-model="triggerForm.expires_hours" :min="1" :max="168" style="width: 100%" />
          </el-form-item>
          <el-form-item label="唤醒备注 / 决策提示（注入 AI 上下文）" class="trig-col">
            <el-input
              v-model="triggerForm.note"
              placeholder="如：观察反抽1400是否缩量受阻，受阻则跟进空单"
            />
          </el-form-item>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="triggerDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleCreateTrigger">布设哨兵</el-button>
      </template>
    </el-dialog>

    <ManualPlaybookDrawer
      v-model="manualDrawerVisible"
      :agent-id="agentId"
      :symbols="symbolOptions"
      :current-playbook="playbook"
      :live-prices="livePrices"
      @published="handleManualPlaybookPublished"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { agentsApi } from '@/api/agents'
import type {
  ActionPlanItem,
  CapitalPosture,
  CommitteeDirective,
  CreateWakeupTriggerPayload,
  MacroCalendarEvent,
  TradePostMortem,
  TraderLesson,
  TradingPlaybook,
  WakeupTrigger,
  WakeupTriggerKind,
  WakeupTriggerPurpose,
} from '@/api/agents'
import ActionPlanCard from '@/components/ActionPlanCard.vue'
import ManualPlaybookDrawer from '@/components/ManualPlaybookDrawer.vue'
import { formatDynamicPrice } from '@/utils/indicators'
import { renderAssistantMarkdown } from '@/utils/assistantMarkdown'

const props = withDefaults(
  defineProps<{
    agentId: string
    livePrices?: Record<string, number>
    symbols?: string[]
    sniperMode?: boolean
  }>(),
  {
    livePrices: () => ({}),
    symbols: () => [],
    sniperMode: false,
  },
)

const emit = defineEmits<{
  'playbook-loaded': [playbook: TradingPlaybook | null]
  'focus-plan': [plan: ActionPlanItem]
  'focus-symbol': [symbol: string]
  'orders-changed': []
}>()

const loading = ref(false)
const replanning = ref(false)
const reconciling = ref(false)
const submitting = ref(false)
const activeTab = ref<'sentinels' | 'postmortems' | 'governance'>('sentinels')
const strategicExpanded = ref(true)
const tacticalExpanded = ref(true)
const capitalNoteExpanded = ref(false)

const activeGoalCooldownText = computed(() => {
  const raw = playbook.value?.goal_cooldown_until
  if (!raw) return ''
  const dt = new Date(raw)
  if (Number.isNaN(dt.getTime()) || dt.getTime() <= Date.now()) return ''
  return formatTime(raw)
})

const deterministicOutcomes = computed(() => {
  const list = playbook.value?.recent_trade_outcomes || []
  return [...list].reverse()
})

const deterministicTotalPnl = computed(() =>
  deterministicOutcomes.value.reduce((acc, r) => acc + Number(r.realized_pnl || 0), 0),
)

function alignmentShortLabel(align?: string): string {
  if (align === 'with_macro') return 'A级·顺大势'
  if (align === 'range_boundary') return 'B级·区间边界'
  if (align === 'counter_macro') return 'C级·逆大势半仓'
  return align || ''
}

function openManualDrawer() {
  manualDrawerVisible.value = true
}

const mergedCapitalBrief = computed(() => {
  const cp = playbook.value?.capital_plan
  if (!cp) return ''
  const r = (cp.goal_roadmap_note || '').trim()
  const s = (cp.goal_strategy_note || '').trim()
  if (!r) return s
  if (!s) return r
  // 去重：避免 roadmap 与 strategy 写同一段话重复占屏
  if (s.includes(r.slice(0, 24)) || r.includes(s.slice(0, 24))) {
    return r.length >= s.length ? r : s
  }
  return `${r} ｜ ${s}`
})

const strategicMarkdownHtml = computed(() => {
  const sv = playbook.value?.strategic_view
  if (!sv) return ''
  if (sv.report_md && sv.report_md.trim()) {
    return renderAssistantMarkdown(sv.report_md.trim())
  }
  // 兼容旧版无 report_md 的历史计划表：自动拼装一份清爽标准的 Markdown 渲染
  const lines: string[] = []
  if (sv.structure_archetype) {
    lines.push(`> **路径形态**：${sv.structure_archetype}`)
  }
  const lvParts: string[] = []
  if (sv.target_range) lvParts.push(`**目标区间**：${sv.target_range}`)
  if (sv.key_supports?.length) lvParts.push(`**核心支撑**：${sv.key_supports.join(' / ')}`)
  if (sv.key_resistances?.length) lvParts.push(`**核心阻力**：${sv.key_resistances.join(' / ')}`)
  if (sv.falsification_price) {
    lvParts.push(`**硬证伪线**：\`${sv.falsification_price}\`${sv.falsification_condition ? `（${sv.falsification_condition}）` : ''}`)
  }
  if (lvParts.length) lines.push(lvParts.map((x) => `- ${x}`).join('\n'))
  if (sv.macro_narrative) {
    lines.push(`### 战略综述\n${sv.macro_narrative}`)
  }
  const d = sv.fundamental_drivers
  if (d && typeof d === 'object') {
    const labelMap: Record<string, string> = {
      macro_liquidity: '宏观流动性',
      onchain_supply_demand: '链上供需',
      institutional_flows: '机构资金流',
      protocol_narrative: '协议与叙事',
    }
    const items = Object.entries(labelMap)
      .filter(([k]) => Boolean(d[k]))
      .map(([k, lbl]) => `- **${lbl}**：${d[k]}`)
    if (items.length) lines.push(`### 四大底层驱动\n${items.join('\n')}`)
  }
  if (sv.phases?.length) {
    const rows = sv.phases.map(
      (ph) => `| ${ph.phase_name} | ${ph.time_window || '-'} | ${ph.price_zone || '-'} | ${ph.tactical_posture || '-'} |`,
    )
    lines.push(`### 分阶段推演\n| 阶段 | 时间窗 | 关键区间 | 战术姿态 |\n| :--- | :--- | :--- | :--- |\n${rows.join('\n')}`)
  }
  if (sv.scenarios?.length) {
    const scLines = sv.scenarios.map(
      (sc) => `- **${sc.name}（${sc.probability_pct}%）**${sc.key_zone ? ` · \`${sc.key_zone}\`` : ''}：${sc.action_response || sc.path_summary || ''}`,
    )
    lines.push(`### 概率剧本与应对\n${scLines.join('\n')}`)
  }
  if (sv.reversal_triggers?.length) {
    lines.push(
      `### 反转共振发令枪（需满足 ≥${sv.reversal_min_confluence || 2} 条）\n` +
        sv.reversal_triggers.map((t, idx) => `${idx + 1}. ${t}`).join('\n'),
    )
  }
  if (!lines.length) lines.push('暂无长期战略计划内容')
  return renderAssistantMarkdown(lines.join('\n\n'))
})

const tacticalMarkdownHtml = computed(() => {
  const tv = playbook.value?.tactical_view
  if (!tv) return ''
  if (tv.report_md && tv.report_md.trim()) {
    return renderAssistantMarkdown(tv.report_md.trim())
  }
  const lines: string[] = []
  if (tv.key_catalysts?.length) {
    lines.push(`### 核心催化\n${tv.key_catalysts.map((c) => `- ${c}`).join('\n')}`)
  }
  if (tv.summary) {
    lines.push(`### 短期结构与操作重心\n${tv.summary}`)
  }
  if (playbook.value?.revision_summary) {
    lines.push(`### 本版修订\n${playbook.value.revision_summary}`)
  }
  if (!lines.length) lines.push('暂无短期战术计划内容')
  return renderAssistantMarkdown(lines.join('\n\n'))
})

const playbook = ref<TradingPlaybook | null>(null)
const history = ref<TradingPlaybook[]>([])
const postMortems = ref<TradePostMortem[]>([])
const lessons = ref<TraderLesson[]>([])
const directives = ref<CommitteeDirective[]>([])

const directiveDialogVisible = ref(false)
const triggerDialogVisible = ref(false)
const intelDrawerVisible = ref(false)
const historyDrawerVisible = ref(false)
const manualDrawerVisible = ref(false)
const lockToggling = ref(false)

async function handleToggleManualLock() {
  if (!playbook.value) return
  lockToggling.value = true
  try {
    const nextLock = !playbook.value.manual_lock
    const updated = await agentsApi.updatePlaybookLock(props.agentId, {
      manual_lock: nextLock,
      resume_paused_plans: nextLock && Boolean(playbook.value.manual_lock_breached_at),
    })
    playbook.value = updated
    emit('playbook-loaded', updated)
    ElMessage.success(nextLock ? '已锁定主计划表（屏蔽常规 AI 重规划）' : '已解除主计划锁定')
  } catch (e: any) {
    ElMessage.error(e?.message || '切换锁定状态失败')
  } finally {
    lockToggling.value = false
  }
}

function handleManualPlaybookPublished(updated: TradingPlaybook) {
  playbook.value = updated
  history.value = [updated, ...history.value.filter((h) => h.playbook_id !== updated.playbook_id)]
  emit('playbook-loaded', updated)
  emit('orders-changed')
}

const symbolOptions = computed<string[]>(() => {
  const set = new Set<string>()
  for (const s of props.symbols || []) {
    const clean = String(s || '').trim().toUpperCase()
    if (clean) set.add(clean)
  }
  for (const p of playbook.value?.action_plans || []) {
    if (p.symbol) set.add(p.symbol)
  }
  for (const wt of playbook.value?.wakeup_triggers || []) {
    if (wt.symbol) set.add(wt.symbol)
  }
  return Array.from(set)
})

const activeWakeupTriggers = computed<WakeupTrigger[]>(() =>
  (playbook.value?.wakeup_triggers || []).filter(
    (wt) => wt.status === 'watching' || wt.status === 'armed',
  ),
)

const triggeredWakeupTriggers = computed<WakeupTrigger[]>(() => {
  const fired = (playbook.value?.wakeup_triggers || []).filter((wt) => wt.status === 'triggered')
  return [...fired]
    .sort((a, b) => {
      const ta = a.last_triggered_at ? new Date(a.last_triggered_at).getTime() : 0
      const tb = b.last_triggered_at ? new Date(b.last_triggered_at).getTime() : 0
      return tb - ta
    })
    .slice(0, 5)
})

const triggeredWakeupCount = computed(() => triggeredWakeupTriggers.value.length)

const visibleWakeupTriggers = computed<WakeupTrigger[]>(() => {
  return [...activeWakeupTriggers.value, ...triggeredWakeupTriggers.value]
})

const triggerForm = ref<{
  kind: WakeupTriggerKind
  purpose: WakeupTriggerPurpose
  symbol: string
  direction: 'above' | 'below'
  target_price: number | undefined
  timeframe: '15m' | '1h' | '4h' | '1d'
  consecutive_bars: number
  break_direction: 'above' | 'below'
  break_level: number | undefined
  retest_zone_low: number | undefined
  retest_zone_high: number | undefined
  require_break_close: boolean
  invalidation_price: number | undefined
  wake_after_minutes: number
  expires_hours: number
  note: string
}>({
  kind: 'price_cross',
  purpose: 'replan',
  symbol: '',
  direction: 'above',
  target_price: undefined,
  timeframe: '1h',
  consecutive_bars: 1,
  break_direction: 'below',
  break_level: undefined,
  retest_zone_low: undefined,
  retest_zone_high: undefined,
  require_break_close: false,
  invalidation_price: undefined,
  wake_after_minutes: 30,
  expires_hours: 24,
  note: '',
})

const triggerFormLivePrice = computed(() => resolveLivePrice(triggerForm.value.symbol))

function openTriggerDialog(defaultSymbol?: string) {
  const sym = (defaultSymbol || symbolOptions.value[0] || 'ETHUSDT').trim().toUpperCase()
  triggerForm.value.symbol = sym
  const px = resolveLivePrice(sym)
  if (px && px > 0 && !triggerForm.value.break_level && !triggerForm.value.target_price) {
    const rounded = Number(px.toPrecision(5))
    triggerForm.value.break_level = rounded
    triggerForm.value.target_price = rounded
  }
  triggerDialogVisible.value = true
}

function triggerStatusLabel(wt: WakeupTrigger): string {
  if (wt.status === 'armed') return '已破位·待回抽（未唤醒AI）'
  if (wt.status === 'triggered') return `已唤醒 AI (${wt.trigger_count || 1}次)`
  if (wt.status === 'expired') return '已过期'
  if (wt.status === 'cancelled') return '已取消'
  if (wt.kind === 'breakout_retest') return '未唤醒 · 待破位'
  if (wt.kind === 'candle_close') return `未唤醒 · ${(wt.timeframe || '1h').toUpperCase()}收线`
  if (wt.kind === 'scheduled_time') return '未唤醒 · 定时闹钟'
  return '未唤醒 · 关键位'
}

function sentinelLiveProgress(
  wt: WakeupTrigger,
): { tone: 'triggered' | 'ready' | 'armed' | 'waiting' | 'overdue'; text: string } | null {
  if (wt.status === 'triggered') {
    const tStr = wt.last_triggered_at ? formatTime(wt.last_triggered_at) : ''
    const reason = wt.triggered_reason ? `：${wt.triggered_reason}` : ''
    return {
      tone: 'triggered',
      text: `${tStr ? `已于 ${tStr} ` : '已'}唤醒 AI${reason}`,
    }
  }
  const livePx = wt.symbol ? resolveLivePrice(wt.symbol) : null
  if (wt.status === 'armed') {
    const ext = wt.extreme_after_break ? `（极值 ${formatDynamicPrice(wt.extreme_after_break)}）` : ''
    const zone = `${formatDynamicPrice(wt.retest_zone_low)}-${formatDynamicPrice(wt.retest_zone_high)}`
    return {
      tone: 'armed',
      text: `已破位${ext}，尚未唤醒 AI · 正等待回抽进入 ${zone}`,
    }
  }
  if (wt.status !== 'watching') return null

  if (wt.kind === 'breakout_retest' && livePx && wt.break_level && wt.break_level > 0) {
    const pct = ((wt.break_level - livePx) / livePx) * 100
    const isBelow = wt.break_direction !== 'above'
    const crossed = isBelow ? livePx <= wt.break_level : livePx >= wt.break_level
    if (crossed) {
      return {
        tone: 'ready',
        text: wt.require_break_close
          ? `现价已${isBelow ? '跌破' : '上破'} ${formatDynamicPrice(wt.break_level)}，等待 ${(wt.timeframe || '15m').toUpperCase()} 整点收盘确认（尚未唤醒 AI）`
          : `现价已触达破位线 ${formatDynamicPrice(wt.break_level)}，待下轮 30s 巡检确认（尚未唤醒 AI）`,
      }
    }
    return {
      tone: 'waiting',
      text: `尚未唤醒 AI · 距${isBelow ? '跌破' : '上破'} ${formatDynamicPrice(wt.break_level)} 还差 ${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`,
    }
  }

  if (wt.kind === 'candle_close' && livePx && wt.target_price && wt.target_price > 0) {
    const isAbove = wt.direction !== 'below'
    const satisfied = isAbove ? livePx >= wt.target_price : livePx <= wt.target_price
    const tf = (wt.timeframe || '1h').toUpperCase()
    if (satisfied) {
      return {
        tone: 'ready',
        text: `现价已${isAbove ? '站上' : '跌破'}目标位，等待下根 ${tf} 整点收线确认（尚未唤醒 AI）`,
      }
    }
    const pct = ((wt.target_price - livePx) / livePx) * 100
    return {
      tone: 'waiting',
      text: `尚未唤醒 AI · 距${isAbove ? '站上' : '跌破'} ${formatDynamicPrice(wt.target_price)} 还差 ${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`,
    }
  }

  if (wt.kind === 'price_cross' && livePx && wt.target_price && wt.target_price > 0) {
    const isAbove = wt.direction !== 'below'
    const pct = ((wt.target_price - livePx) / livePx) * 100
    return {
      tone: 'waiting',
      text: `尚未唤醒 AI · 距${isAbove ? '上破' : '跌破'} ${formatDynamicPrice(wt.target_price)} 还差 ${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`,
    }
  }

  if (wt.kind === 'scheduled_time' && wt.wake_at) {
    const overdue = isTriggerOverdue(wt.wake_at)
    return {
      tone: overdue ? 'overdue' : 'waiting',
      text: `尚未唤醒 AI · ${formatTriggerCountdown(wt.wake_at)}`,
    }
  }

  return null
}

function triggerPurposeLabel(purpose: WakeupTriggerPurpose): string {
  if (purpose === 'position_guard') return '持仓防守'
  if (purpose === 'entry_check') return '入场复核'
  return '战术唤醒'
}

const tacticalOverdueMinutes = computed(() => {
  const iso = playbook.value?.next_tactical_review_at
  if (!iso) return 0
  const diffMin = Math.floor((Date.now() - new Date(iso).getTime()) / 60000)
  return Number.isFinite(diffMin) && diffMin >= 3 ? diffMin : 0
})

function formatOverdueDuration(mins: number): string {
  if (mins < 60) return `${mins}m`
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return m > 0 ? `${h}h${m}m` : `${h}h`
}

function isTriggerOverdue(iso?: string | null): boolean {
  if (!iso) return false
  const diffMin = Math.floor((Date.now() - new Date(iso).getTime()) / 60000)
  return Number.isFinite(diffMin) && diffMin >= 2
}

function formatTriggerCountdown(iso?: string | null): string {
  if (!iso) return ''
  const diffMin = Math.round((new Date(iso).getTime() - Date.now()) / 60000)
  if (Number.isNaN(diffMin)) return ''
  if (diffMin <= -2) {
    return `已逾期 ${formatOverdueDuration(Math.abs(diffMin))} 未唤醒`
  }
  if (diffMin <= 0) return '即将唤醒'
  const h = Math.floor(diffMin / 60)
  const m = diffMin % 60
  return h > 0 ? `倒计时 ${h}h ${m}m` : `倒计时 ${m}m`
}

function resolveLivePrice(sym: string): number | null {
  const key = String(sym || '').replace(/-SWAP$/i, '').replace(/[-_/]/g, '').toUpperCase()
  const val = props.livePrices?.[key] ?? props.livePrices?.[sym]
  return typeof val === 'number' && val > 0 ? val : null
}

function openDirectiveDialog() {
  directiveDialogVisible.value = true
}

const macroCalendarList = computed<MacroCalendarEvent[]>(() => {
  const list = playbook.value?.macro_calendar_events || []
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

function isMacroImminent(ev: MacroCalendarEvent): boolean {
  if (!ev.timestamp) return false
  const diffMin = (ev.timestamp * 1000 - Date.now()) / 60000
  return diffMin > -30 && diffMin <= 360
}

function formatMacroCountdown(ev: MacroCalendarEvent): string {
  if (!ev.timestamp) return '近期'
  const diffMin = Math.round((ev.timestamp * 1000 - Date.now()) / 60000)
  if (diffMin > 0) {
    const h = Math.floor(diffMin / 60)
    const m = diffMin % 60
    return h > 0 ? `距今 ${h}h ${m}m` : `距今仅 ${m}m`
  }
  const ago = Math.abs(diffMin)
  const h = Math.floor(ago / 60)
  const m = ago % 60
  return h > 0 ? `已公布 ${h}h ${m}m前` : `刚公布 ${m}m前`
}

const directiveForm = ref<{ scope: 'global' | 'symbol'; symbol: string; content: string }>({
  scope: 'global',
  symbol: '',
  content: '',
})

const lessonDialogVisible = ref(false)
const lessonForm = ref({
  title: '',
  category: 'risk',
  rule_text: '',
  pinned: true,
})

function postureLabel(p: CapitalPosture): string {
  const map: Record<CapitalPosture, string> = {
    normal_accumulation: '正常累积期',
    defensive_drawdown: '回撤防御期',
    profit_protection: '利润保护期 (≥80%)',
    goal_achieved: '已达标守盈 (≥100%)',
  }
  return map[p] ?? p
}

function postureTagType(p: CapitalPosture): 'success' | 'warning' | 'danger' | 'info' {
  if (p === 'goal_achieved') return 'success'
  if (p === 'profit_protection') return 'warning'
  if (p === 'defensive_drawdown') return 'danger'
  return 'info'
}

function biasLabel(b: string): string {
  if (b === 'bullish') return '看多'
  if (b === 'bearish') return '看空'
  return '中性震荡'
}

function biasType(b: string): 'success' | 'danger' | 'info' {
  if (b === 'bullish') return 'success'
  if (b === 'bearish') return 'danger'
  return 'info'
}

function regimeLabel(r: string): string {
  if (r === 'trend') return '趋势行情'
  if (r === 'transition') return '结构切换'
  return '区间震荡'
}

function formatTime(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}

async function refresh() {
  if (!props.agentId) return
  loading.value = true
  try {
    const [pb, hist, pms, ls, dirs] = await Promise.all([
      agentsApi.getPlaybook(props.agentId).catch(() => null),
      agentsApi.getPlaybookHistory(props.agentId, 20).catch(() => ({ list: [], total: 0 })),
      agentsApi.getPostMortems(props.agentId, 30).catch(() => ({ list: [], total: 0 })),
      agentsApi.getLessons(props.agentId).catch(() => ({ list: [], total: 0 })),
      agentsApi.getDirectives(props.agentId).catch(() => ({ list: [], total: 0 })),
    ])
    playbook.value = pb
    emit('playbook-loaded', pb)
    history.value = hist?.list ?? []
    postMortems.value = pms?.list ?? []
    lessons.value = ls?.list ?? []
    directives.value = dirs?.list ?? []
  } finally {
    loading.value = false
  }
}

async function handleReplan(scope: 'tactical' | 'strategic') {
  replanning.value = true
  try {
    playbook.value = await agentsApi.replanPlaybook(props.agentId, {
      scope,
      reason: scope === 'strategic' ? '投委会触发长期战略重估' : '投委会触发短期战术重估',
    })
    ElMessage.success(scope === 'strategic' ? '长期战略计划表已重估更新' : '短期战术计划表已重估更新')
    await refresh()
    emit('orders-changed')
  } catch (e: any) {
    ElMessage.error(e?.message || '计划重估失败')
  } finally {
    replanning.value = false
  }
}

async function handleReconcilePostMortems() {
  reconciling.value = true
  try {
    const res = await agentsApi.reconcilePostMortems(props.agentId)
    ElMessage.success(`已按交易所历史仓位校准 ${res?.updated ?? 0} 条复盘记录`)
    await refresh()
  } catch (e: any) {
    ElMessage.error(e?.message || '校准复盘失败')
  } finally {
    reconciling.value = false
  }
}

async function handlePlanAction(planId: string, action: 'pause' | 'resume' | 'void') {
  try {
    playbook.value = await agentsApi.actOnPlan(props.agentId, planId, { action })
    emit('playbook-loaded', playbook.value)
    emit('orders-changed')
    ElMessage.success('行动计划状态已更新')
  } catch (e: any) {
    ElMessage.error(e?.message || '操作失败')
  }
}

async function handleCreateDirective() {
  if (!directiveForm.value.content.trim()) {
    ElMessage.warning('请输入指令内容')
    return
  }
  submitting.value = true
  try {
    await agentsApi.createDirective(props.agentId, {
      content: directiveForm.value.content.trim(),
      scope: directiveForm.value.scope,
      symbol: directiveForm.value.scope === 'symbol' ? directiveForm.value.symbol.trim() : undefined,
    })
    ElMessage.success('投委会指令已下达，将在下次重估与入场终审中强制生效')
    directiveDialogVisible.value = false
    directiveForm.value = { scope: 'global', symbol: '', content: '' }
    await refresh()
  } catch (e: any) {
    ElMessage.error(e?.message || '下达指令失败')
  } finally {
    submitting.value = false
  }
}

async function handleDeleteDirective(directiveId: string) {
  try {
    await agentsApi.deleteDirective(props.agentId, directiveId)
    ElMessage.success('指令已撤销')
    await refresh()
  } catch (e: any) {
    ElMessage.error(e?.message || '撤销失败')
  }
}

async function handleCreateLesson() {
  if (!lessonForm.value.title.trim() || !lessonForm.value.rule_text.trim()) {
    ElMessage.warning('请填写规则标题与细则')
    return
  }
  submitting.value = true
  try {
    await agentsApi.createLesson(props.agentId, {
      title: lessonForm.value.title.trim(),
      rule_text: lessonForm.value.rule_text.trim(),
      category: lessonForm.value.category,
      pinned: lessonForm.value.pinned,
    })
    ElMessage.success('交易纪律已添加')
    lessonDialogVisible.value = false
    lessonForm.value = { title: '', category: 'risk', rule_text: '', pinned: true }
    await refresh()
  } catch (e: any) {
    ElMessage.error(e?.message || '添加失败')
  } finally {
    submitting.value = false
  }
}

async function handleToggleLesson(ls: TraderLesson, field: 'pinned' | 'enabled', value: boolean) {
  try {
    await agentsApi.updateLesson(props.agentId, ls.lesson_id, { [field]: value })
    await refresh()
  } catch (e: any) {
    ElMessage.error(e?.message || '更新失败')
  }
}

async function handleDeleteLesson(lessonId: string) {
  try {
    await agentsApi.deleteLesson(props.agentId, lessonId)
    ElMessage.success('经验纪律已删除')
    await refresh()
  } catch (e: any) {
    ElMessage.error(e?.message || '删除失败')
  }
}

async function handleCreateTrigger() {
  const f = triggerForm.value
  const payload: CreateWakeupTriggerPayload = {
    kind: f.kind,
    purpose: f.purpose,
    expires_hours: f.expires_hours,
    note: f.note.trim() || undefined,
  }
  if (f.kind !== 'scheduled_time') {
    if (!f.symbol.trim()) {
      ElMessage.warning('请选择或输入监控交易对')
      return
    }
    payload.symbol = f.symbol.trim().toUpperCase()
  }
  if (f.kind === 'price_cross') {
    if (!f.target_price || f.target_price <= 0) {
      ElMessage.warning('请填写有效的触发价位')
      return
    }
    payload.direction = f.direction
    payload.target_price = f.target_price
  } else if (f.kind === 'scheduled_time') {
    payload.wake_after_minutes = Math.max(1, Number(f.wake_after_minutes || 30))
  }

  submitting.value = true
  try {
    playbook.value = await agentsApi.createWakeupTrigger(props.agentId, payload)
    emit('playbook-loaded', playbook.value)
    triggerDialogVisible.value = false
    activeTab.value = 'sentinels'
    ElMessage.success('零 Token 唤醒哨兵已布设生效')
  } catch (e: any) {
    ElMessage.error(e?.message || '布设唤醒哨兵失败')
  } finally {
    submitting.value = false
  }
}

async function handleCancelTrigger(triggerId: string) {
  try {
    playbook.value = await agentsApi.cancelWakeupTrigger(props.agentId, triggerId)
    emit('playbook-loaded', playbook.value)
    ElMessage.success('唤醒哨兵已更新')
  } catch (e: any) {
    ElMessage.error(e?.message || '取消唤醒哨兵失败')
  }
}

watch(() => props.agentId, refresh)
onMounted(refresh)

defineExpose({
  refresh,
  handleReplan,
  handlePlanAction,
  openDirectiveDialog,
  openTriggerDialog,
  openManualDrawer,
  handleCancelTrigger,
  replanning,
})
</script>

<style scoped>
.cio-war-room {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.wr-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: 12px;
  box-shadow: var(--shadow-card);
  padding: 14px 16px;
}

.wr-pill--sniper {
  background: #EEF2FF;
  color: #4338CA;
  border: 1px solid #C7D2FE;
}

.sniper-anchor-strip {
  padding: 12px 16px;
  background: linear-gradient(135deg, #F8FAFF 0%, #FFFFFF 100%);
  border-color: #DBEAFE;
}

.sas-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(130px, 1fr)) minmax(220px, 1.6fr);
  gap: 12px;
  align-items: center;
}

.sas-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.sas-label {
  font-size: 11px;
  font-weight: 600;
  color: #64748B;
}

.sas-val-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sas-falsif {
  font-size: 14px;
  font-weight: 700;
  color: #7E22CE;
  font-variant-numeric: tabular-nums;
}

.sas-hint-tag {
  font-size: 10.5px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #F3E8FF;
  color: #7E22CE;
  cursor: help;
}

.sas-levels {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.sas-lv {
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  padding: 1px 6px;
  border-radius: 4px;
}

.sas-lv.is-sup {
  background: #ECFDF5;
  color: #047857;
}

.sas-lv.is-res {
  background: #FEF2F2;
  color: #B91C1C;
}

.sas-pos-bias {
  font-size: 12.5px;
  color: #334155;
  line-height: 1.45;
}

.sniper-rule-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.sniper-brief-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sniper-rev-callout {
  padding: 8px 10px;
  border-radius: 8px;
  background: #F8FAFC;
  border-left: 3px solid #4F46E5;
  font-size: 12.5px;
  color: #1E293B;
  line-height: 1.5;
}

.sniper-brief-md {
  max-height: none;
}

.sniper-catalysts {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--color-border-light);
}

.catalyst-chip {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 6px;
  background: #FFFBEB;
  color: #92400E;
  border: 1px solid #FDE68A;
}

.outcome-kpi-inline {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  font-weight: 600;
}

@media (max-width: 1100px) {
  .sas-row {
    grid-template-columns: repeat(2, minmax(140px, 1fr));
  }
}

.wr-hero-bar {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.wr-hero-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.wr-capital-strip {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--color-border-light);
}

.cap-ledger-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(150px, 1fr)) minmax(280px, 1.75fr);
  gap: 8px;
}

.cap-cell {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 3px;
  padding: 8px 11px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  min-width: 0;
}

.cap-cell-label {
  font-size: 11px;
  color: var(--color-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cap-cell-val {
  display: flex;
  align-items: baseline;
  gap: 4px;
  font-size: 13.5px;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.cap-slash {
  color: var(--color-text-muted);
  font-size: 12px;
}

.cap-unit {
  font-size: 11px;
  color: var(--color-text-muted);
}

.cap-sub {
  font-size: 11.5px;
  color: var(--color-text-secondary);
  margin-left: 2px;
}

.cap-cell--goal {
  background: linear-gradient(180deg, #F8FAFF 0%, #F8FAFC 100%);
  border-color: #E2E8F0;
}

.cap-goal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.cap-goal-bar-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.cap-goal-nums {
  font-size: 12px;
  color: var(--color-text-secondary);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.cap-goal-nums b {
  color: var(--color-text-primary);
}

.cap-cell--goal .cap-goal-progress {
  flex: 1;
  width: auto;
  min-width: 90px;
}

.lockout-banner {
  padding: 6px 10px;
  border-radius: 8px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  color: #B45309;
  font-size: 12px;
}

.capital-brief-bar {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  font-size: 12px;
  line-height: 1.5;
  color: var(--color-text-secondary);
}

.capital-brief-tag {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 4px;
  background: #EEF2FF;
  color: #4338CA;
}

.capital-brief-text {
  flex: 1;
  min-width: 0;
}

.capital-brief-text.is-single-line {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.expand-link--inline {
  flex-shrink: 0;
  margin-left: 4px;
}

.md-plan-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.horizon-head-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.meta-pill {
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 5px;
  white-space: nowrap;
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}

.meta-pill--danger {
  background: #FEF2F2;
  border: 1px solid #FECACA;
  color: #DC2626;
}

.meta-pill--warn {
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  color: #B45309;
}

.playbook-markdown {
  font-size: 13px;
  line-height: 1.7;
  color: var(--color-text-secondary);
  padding-top: 8px;
  border-top: 1px solid var(--color-border-light);
  word-break: break-word;
}

.playbook-markdown.is-collapsed {
  max-height: 180px;
  overflow: hidden;
  position: relative;
  -webkit-mask-image: linear-gradient(180deg, #000 68%, transparent 100%);
  mask-image: linear-gradient(180deg, #000 68%, transparent 100%);
}

.playbook-markdown :deep(h1),
.playbook-markdown :deep(h2),
.playbook-markdown :deep(h3),
.playbook-markdown :deep(h4) {
  margin: 14px 0 6px;
  font-weight: 700;
  color: var(--color-text-primary);
  line-height: 1.4;
}

.playbook-markdown :deep(h1:first-child),
.playbook-markdown :deep(h2:first-child),
.playbook-markdown :deep(h3:first-child),
.playbook-markdown :deep(h4:first-child) {
  margin-top: 0;
}

.playbook-markdown :deep(h3) {
  font-size: 13.5px;
}

.playbook-markdown :deep(h4) {
  font-size: 13px;
}

.playbook-markdown :deep(p) {
  margin: 0 0 8px;
}

.playbook-markdown :deep(p:last-child),
.playbook-markdown :deep(ul:last-child),
.playbook-markdown :deep(ol:last-child) {
  margin-bottom: 0;
}

.playbook-markdown :deep(ul),
.playbook-markdown :deep(ol) {
  margin: 0 0 8px;
  padding-left: 18px;
}

.playbook-markdown :deep(li) {
  margin: 3px 0;
}

.playbook-markdown :deep(strong) {
  color: var(--color-text-primary);
  font-weight: 700;
}

.playbook-markdown :deep(code) {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #F1F5F9;
  color: #1E293B;
}

.playbook-markdown :deep(blockquote) {
  margin: 0 0 10px;
  padding: 7px 12px;
  border-left: 3px solid #3B82F6;
  background: #F8FAFC;
  border-radius: 0 6px 6px 0;
  color: var(--color-text-primary);
}

.playbook-markdown :deep(blockquote p) {
  margin: 0;
}

.playbook-markdown :deep(.markdown-table-scroll) {
  overflow-x: auto;
  margin: 8px 0 10px;
}

.playbook-markdown :deep(table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
}

.playbook-markdown :deep(th),
.playbook-markdown :deep(td) {
  padding: 7px 10px;
  border: 1px solid var(--color-border-light);
  text-align: left;
  vertical-align: top;
}

.playbook-markdown :deep(th) {
  background: #F8FAFC;
  color: var(--color-text-primary);
  font-weight: 700;
  white-space: nowrap;
}

.playbook-markdown :deep(tr:nth-child(even) td) {
  background: #FCFDFE;
}

@media (max-width: 1180px) {
  .cap-ledger-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.wr-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.wr-title {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.wr-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 600;
}

.wr-pill--primary {
  background: #EFF6FF;
  color: #1D4ED8;
}

.wr-pill--info {
  background: #F1F5F9;
  color: #475569;
}

.wr-pill--success {
  background: #F0FDF4;
  color: #15803D;
}

.wr-pill--warning {
  background: #FFFBEB;
  color: #B45309;
}

.wr-pill--danger {
  background: #FEF2F2;
  color: #B91C1C;
}

.wr-subtle-tag {
  font-size: 11.5px;
  color: var(--color-text-muted);
}

.vision-btn {
  border: 1px solid #BFDBFE;
  background: #EFF6FF;
  color: #1D4ED8;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 6px;
  cursor: pointer;
}

.vision-btn:hover {
  background: #DBEAFE;
}

.wr-meta-time {
  font-size: 11.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.wr-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.wr-capital-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 18px;
  padding-top: 10px;
  border-top: 1px solid var(--color-border-light);
}

.goal-roadmap-bar {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.gr-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.gr-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.gr-stage-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 5px;
  background: #EEF2FF;
  color: #4338CA;
}

.gr-metric {
  font-variant-numeric: tabular-nums;
}

.gr-milestones {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.gr-ms-chip {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.gr-ms-chip.is-reached {
  background: #DCFCE7;
  border-color: #86EFAC;
  color: #15803D;
}

.gr-note {
  font-size: 12px;
  line-height: 1.45;
  color: var(--color-text-secondary);
}

.cap-inline-metrics {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 16px;
  font-size: 12px;
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
}

.cap-chip b {
  color: var(--color-text-primary);
  font-weight: 700;
}

.text-primary {
  color: var(--color-primary) !important;
}

.cap-goal-inline {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 260px;
}

.cap-goal-label {
  font-size: 11.5px;
  color: var(--color-text-muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.cap-goal-label b {
  color: var(--color-text-primary);
}

.cap-goal-progress {
  width: 110px;
}

.goal-note-bar {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  font-size: 12px;
  line-height: 1.5;
  color: var(--color-text-secondary);
}

.goal-note-tag {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #EFF6FF;
  color: #1D4ED8;
}

.wr-layout-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.wr-pill--btn {
  border: none;
  cursor: pointer;
  transition: opacity 0.14s ease;
}

.wr-pill--btn:hover {
  opacity: 0.85;
}

.sentinel-card--lean {
  padding: 10px 12px;
  gap: 6px;
}

.st-lean-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11.5px;
  color: #475569;
  padding: 5px 8px;
  border-radius: 6px;
  background: #F8FAFC;
}

.st-lean-cond b {
  color: #0F172A;
}

.gov-empty-inline {
  font-size: 12px;
  color: #94A3B8;
  padding: 8px 2px 14px;
}

.intel-drawer-stack {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.intel-drawer-sec {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.wr-main-col {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.section-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.section-title {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.count-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: #EFF6FF;
  color: #1D4ED8;
}

.section-hint {
  font-size: 11.5px;
  color: var(--color-text-muted);
}

.next-review-chip {
  font-size: 11.5px;
  color: var(--color-text-muted);
  background: #F8FAFC;
  border: 1px solid var(--color-border-light);
  padding: 2px 9px;
  border-radius: 6px;
  font-variant-numeric: tabular-nums;
}

.plans-list-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
  gap: 12px;
}

/* 长短期研判 */
.horizon-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.horizon-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.horizon-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.horizon-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.horizon-head-meta {
  font-size: 11.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.horizon-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.horizon-dot--strategic {
  background: #2563EB;
}

.horizon-dot--tactical {
  background: #0D9488;
}

.horizon-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
  white-space: nowrap;
  flex-shrink: 0;
}

.horizon-span-pill {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-secondary);
  background: #F1F5F9;
  padding: 1px 7px;
  border-radius: 5px;
  white-space: nowrap;
  flex-shrink: 0;
}

.levels-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.level-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 7px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  line-height: 1.4;
}

.level-item--target {
  background: #F8FAFC;
  border: 1px solid var(--color-border);
  color: var(--color-text-primary);
}

.level-item--sup {
  background: #F0FDF4;
  border: 1px solid #BBF7D0;
  color: #15803D;
}

.level-item--res {
  background: #FEF2F2;
  border: 1px solid #FECACA;
  color: #B91C1C;
}

.lv-label {
  font-size: 11px;
  opacity: 0.85;
  white-space: nowrap;
  flex-shrink: 0;
}

.lv-val {
  font-weight: 700;
}

.catalyst-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.catalyst-pill {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11.5px;
  line-height: 1.45;
  padding: 6px 10px;
  border-radius: 7px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  color: #92400E;
}

.cat-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #D97706;
  flex-shrink: 0;
  margin-top: 6px;
}

.tactical-body-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.tactical-col {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #FAFBFD;
  border: 1px solid var(--color-border-light);
}

.tactical-col--rev {
  background: #F8FAFC;
}

.tactical-sub-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--color-text-muted);
}

.horizon-prose {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--color-text-secondary);
}

.horizon-prose.is-clamped {
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.horizon-prose.is-clamped-2 {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.expand-link {
  align-self: flex-start;
  border: none;
  outline: none;
  box-shadow: none;
  background: transparent;
  padding: 2px 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-primary);
  cursor: pointer;
}

.expand-link:hover {
  text-decoration: underline;
}

.expand-link:focus {
  outline: none;
}

.expand-link:focus-visible {
  outline: 2px solid rgba(37, 99, 235, 0.35);
  border-radius: 4px;
}

@media (max-width: 1180px) {
  .catalyst-grid,
  .tactical-body-grid,
  .drivers-grid {
    grid-template-columns: 1fr;
  }
}

/* 治理 Tabs */
.tabs-panel-card {
  padding-top: 6px;
}

.sub-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  gap: 8px;
}

.meta-text {
  font-size: 12px;
  color: var(--color-text-muted);
}

.list-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.item-card {
  border: 1px solid var(--color-border-light);
  border-radius: 9px;
  padding: 11px 13px;
  background: #FAFBFD;
}

.item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.item-head-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}

.item-ops {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.item-body {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.pm-improve {
  margin-top: 6px;
  font-size: 12px;
  color: #1D4ED8;
  background: #EFF6FF;
  padding: 5px 8px;
  border-radius: 6px;
}

.directive-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.directive-text {
  font-size: 13px;
  color: var(--color-text-primary);
  font-weight: 500;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.5;
}

.dir-mini-pill {
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
}

.dir-mini-pill.is-long {
  background: #F0FDF4;
  color: #15803D;
}

.dir-mini-pill.is-short {
  background: #FEF2F2;
  color: #B91C1C;
}

.num-badge {
  font-weight: 700;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
}

.text-profit {
  color: #16A34A;
}

.text-loss {
  color: #DC2626;
}

/* 右侧情报轨道 */
.wr-intel-col {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.intel-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.intel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.intel-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.macro-list,
.news-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 440px;
  overflow-y: auto;
  padding-right: 2px;
}

.macro-row {
  border: 1px solid var(--color-border-light);
  border-radius: 8px;
  padding: 8px 10px;
  background: #FAFBFD;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.macro-row.is-tier1 {
  border-left: 3px solid #F59E0B;
  background: #FFFDF7;
}

.macro-row.is-imminent {
  border-left-color: #DC2626;
  background: #FEF7F7;
}

.macro-row-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11px;
}

.macro-countdown {
  font-weight: 700;
  color: #D97706;
  font-variant-numeric: tabular-nums;
}

.macro-countdown.is-imminent {
  color: #DC2626;
}

.macro-bj {
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.macro-row-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.tier1-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #DC2626;
  flex-shrink: 0;
}

.macro-row-nums {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.macro-row-nums b {
  color: var(--color-text-secondary);
}

.macro-actual {
  color: #1D4ED8;
}

.news-source-bar {
  font-size: 11px;
  color: var(--color-text-muted);
}

.news-row {
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--color-border-light);
  background: #FAFBFD;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.news-row-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 10.5px;
  color: var(--color-text-muted);
}

.news-source-pill {
  font-weight: 600;
  color: #1D4ED8;
  background: #EFF6FF;
  padding: 1px 6px;
  border-radius: 4px;
}

.news-link {
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--color-text-primary);
  text-decoration: none;
  font-weight: 500;
}

.news-link:hover {
  color: var(--color-primary);
  text-decoration: underline;
}

.news-text {
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--color-text-primary);
}

.intel-empty {
  padding: 20px 10px;
  text-align: center;
  font-size: 12px;
  color: var(--color-text-muted);
}

.vision-dialog-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.vision-dialog-item {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vision-dialog-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}

.vision-dialog-img {
  width: 100%;
  border-radius: 8px;
  border: 1px solid var(--color-border);
}

/* 零 Token 条件唤醒哨兵 */
.sentinels-section {
  padding: 14px 16px;
}

.count-pill.is-armed {
  background: #FEF3C7;
  color: #B45309;
}

.count-pill.is-triggered {
  background: #DCFCE7;
  color: #15803D;
}

.wr-pill--sentinel {
  background: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.sentinels-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(310px, 1fr));
  gap: 10px;
  margin-top: 10px;
}

.sentinel-card {
  border: 1px solid var(--color-border);
  border-left: 3px solid #4F46E5;
  border-radius: 10px;
  padding: 10px 12px;
  background: #FAFBFD;
  display: flex;
  flex-direction: column;
  gap: 6px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.sentinel-card.is-clickable {
  cursor: pointer;
}

.sentinel-card.is-clickable:hover {
  border-color: #A5B4FC;
  box-shadow: 0 2px 8px rgba(79, 70, 229, 0.08);
}

.sentinel-card.is-armed {
  border-left-color: #D97706;
  background: #FFFDF7;
}

.sentinel-card.is-purpose-position_guard {
  border-left-color: #9333EA;
}

.sentinel-card.is-triggered {
  border-left-color: #16A34A;
  background: #F0FDF4;
  border-color: #BBF7D0;
}

.st-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.st-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.st-status-pill {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
  background: #EEF2FF;
  color: #4338CA;
}

.st-status-pill.is-armed {
  background: #D97706;
  color: #FFFFFF;
}

.st-status-pill.is-triggered {
  background: #16A34A;
  color: #FFFFFF;
}

.st-purpose-pill {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F1F5F9;
  color: #475569;
}

.st-purpose-pill.is-position_guard {
  background: #FAF5FF;
  color: #7E22CE;
}

.st-symbol {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.st-source-tag {
  font-size: 10px;
  color: var(--color-text-muted);
}

.st-cancel-btn {
  padding: 2px 5px !important;
  height: auto !important;
  font-size: 11px !important;
}

.st-label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--color-text-primary);
  line-height: 1.4;
}

.st-cond-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11.5px;
  color: var(--color-text-secondary);
  background: #FFFFFF;
  border: 1px solid var(--color-border-light);
  border-radius: 6px;
  padding: 5px 8px;
  font-variant-numeric: tabular-nums;
}

.st-sub-em {
  font-style: normal;
  font-size: 10.5px;
  color: var(--color-text-muted);
  margin-left: 3px;
}

.st-armed-ext {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 600;
  color: #B45309;
}

.st-countdown {
  margin-left: auto;
  font-weight: 700;
  color: #4338CA;
}

.st-countdown.is-overdue {
  color: #D97706;
}

.next-review-chip.is-overdue {
  background: #FFFBEB;
  border-color: #FDE68A;
  color: #B45309;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.overdue-fix-link {
  border: none;
  background: #D97706;
  color: #FFFFFF;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 4px;
  cursor: pointer;
}

.overdue-fix-link:hover {
  background: #B45309;
}

.st-progress-line {
  font-size: 11px;
  line-height: 1.45;
  font-weight: 600;
  padding: 4px 8px;
  border-radius: 6px;
  font-variant-numeric: tabular-nums;
}

.st-progress-line.is-triggered {
  background: #DCFCE7;
  color: #15803D;
  border: 1px solid #86EFAC;
}

.st-progress-line.is-ready {
  background: #EFF6FF;
  color: #1D4ED8;
  border: 1px solid #BFDBFE;
}

.st-progress-line.is-armed {
  background: #FFFBEB;
  color: #B45309;
  border: 1px solid #FDE68A;
}

.st-progress-line.is-overdue {
  background: #FEF2F2;
  color: #B91C1C;
  border: 1px solid #FECACA;
}

.st-progress-line.is-waiting {
  background: #F8FAFC;
  color: #475569;
  border: 1px solid #E2E8F0;
  font-weight: 500;
}

.st-note,
.st-reason {
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--color-text-muted);
}

.st-reason {
  color: #0369A1;
}

.st-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 10.5px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.sentinel-empty-hint {
  margin-top: 8px;
  padding: 12px;
  border-radius: 8px;
  background: #F8FAFC;
  border: 1px dashed var(--color-border);
  font-size: 12px;
  color: var(--color-text-muted);
}

.trig-form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.trig-col {
  margin-bottom: 12px;
}

.trig-live-px {
  height: 32px;
  display: flex;
  align-items: center;
  padding: 0 10px;
  border-radius: 6px;
  background: #F8FAFC;
  border: 1px solid var(--color-border);
  font-size: 13px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.trig-quick-mins {
  display: flex;
  gap: 6px;
}

@media (max-width: 1220px) {
  .wr-layout-grid {
    grid-template-columns: 1fr;
  }
  .horizon-grid {
    grid-template-columns: 1fr;
  }
}
</style>
