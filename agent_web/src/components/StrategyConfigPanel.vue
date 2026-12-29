<template>
  <div class="strategy-config-panel">
    <el-form
      ref="formRef"
      :model="form"
      :rules="rules"
      label-position="top"
      class="config-form"
    >
      <!-- 1. 顶部先选决策模式：CIO 计划驱动 vs 规则策略（两套独立配置） -->
      <div class="config-section decision-mode-section">
        <h4 class="section-title">运行模式</h4>
        <p class="section-kicker">选择 Agent 的核心决策方式；两种模式拥有各自独立的配置项。</p>

        <el-form-item prop="decisionMode" class="mode-picker-item">
          <div class="decision-options">
            <button
              type="button"
              class="decision-card"
              :class="{ 'decision-card--active': form.decisionMode === 'trader' }"
              @click="selectDecisionMode('trader')"
            >
              <span class="decision-card__title">AI 首席投资官（CIO 计划驱动）</span>
              <span class="decision-card__desc">
                只需划定本金、盈利目标与安全红线；长短期行情研判、点位计划、分批止盈移保本与平仓复盘完全由 CIO 自主决定
              </span>
            </button>
            <button
              type="button"
              class="decision-card"
              :class="{ 'decision-card--active': form.decisionMode === 'rule' }"
              @click="selectDecisionMode('rule')"
            >
              <span class="decision-card__title">规则策略（确定性量化引擎）</span>
              <span class="decision-card__desc">
                按预设技术指标规则组合执行，确定性强、回测 100% 可复现、零大模型 API 费用
              </span>
            </button>
          </div>
        </el-form-item>
      </div>

      <!-- ==================== 模式 A：AI 首席投资官（CIO 计划驱动，极简 4H+ 波段狙击） ==================== -->
      <template v-if="form.decisionMode === 'trader'">
        <!-- 极简 4H+ 波段狙击模式总开关 -->
        <div class="config-section sniper-mode-banner">
          <div class="sniper-mode-banner__top">
            <div>
              <div class="sniper-mode-banner__title-row">
                <h4 class="section-title" style="margin-bottom: 0">极简 4H+ 波段狙击模式</h4>
                <el-tag size="small" type="success" effect="dark">推荐默认 · 零套娃直挂</el-tag>
              </div>
              <p class="section-kicker" style="margin: 6px 0 0">
                唯一顶级主脑专注 4H/1D 大波段 → 直接挂出交易所 Maker 限价单 + 原生 OCO，省去盘中二次终审与情绪干预；
                仓位由<b>四档交易风格（实际杠杆区间）× 1D顺逆共振 × 资金阶段</b>确定性算仓，并自动匹配最优安全逐仓倍数与防爆仓止损护栏。
              </p>
            </div>
            <el-switch
              v-model="sniperMode"
              active-text="极简狙击"
              inactive-text="专家传统"
              size="large"
            />
          </div>
        </div>

        <!-- 5 大核心物理旋钮（无论极简还是专家模式均置顶可见） -->
        <div class="config-section">
          <div class="section-head-row">
            <h4 class="section-title">核心物理旋钮（只需填好这 5 项即可开跑）</h4>
            <span class="section-badge">5 项硬授权</span>
          </div>
          <p class="section-kicker">
            其余趋势研判、顺逆降仓、分批止盈移保本、连损半仓止血与宏观数据避险全部由引擎确定性接管。
          </p>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="1. 授权交易对" prop="symbols">
                <el-select
                  v-model="form.symbols"
                  multiple
                  filterable
                  allow-create
                  default-first-option
                  placeholder="请至少选择一个交易对（如 ETHUSDT）"
                  style="width: 100%"
                >
                  <el-option-group
                    v-for="group in symbolGroups"
                    :key="group.label"
                    :label="group.label"
                  >
                    <el-option
                      v-for="opt in group.options"
                      :key="opt.value"
                      :label="opt.label"
                      :value="opt.value"
                    />
                  </el-option-group>
                </el-select>
                <div class="field-hint">
                  建议聚焦 1~2 个高流动性主流币（如 ETHUSDT / BTCUSDT）。
                  <el-button
                    v-if="favoriteCanonicalSymbols.length"
                    link
                    type="primary"
                    size="small"
                    @click="importSymbolsFromWatchlist"
                  >
                    从全局自选导入 ({{ favoriteCanonicalSymbols.length }})
                  </el-button>
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="2. 唯一顶级主脑模型（4H+ 主波段规划）" prop="decisionLlmModelId">
                <el-select
                  v-model="form.decisionLlmModelId"
                  placeholder="请选择顶级主计划大模型（如 Opus / Pro / R1）"
                  class="decision-llm-select"
                  clearable
                  filterable
                  :loading="loadingLlmModels"
                  style="width: 100%"
                >
                  <template v-if="llmModels.length === 0 && !loadingLlmModels" #empty>
                    <div class="empty-tip">
                      <span>暂无可用模型</span>
                      <button type="button" class="config-link" @click="emit('navigate', '/model-management')">
                        去配置
                      </button>
                    </div>
                  </template>
                  <el-option
                    v-for="model in llmModels"
                    :key="model.id"
                    :label="`${model.name} (${model.provider})`"
                    :value="model.id"
                  >
                    <div class="model-option">
                      <span class="model-option__name">{{ model.name }}</span>
                      <el-tag size="small" :type="model.status === 'available' ? 'success' : 'info'">
                        {{ model.provider }}
                      </el-tag>
                    </div>
                  </el-option>
                </el-select>
                <div class="field-hint">低频高质调用：仅在结构到期、破位或单笔平仓后唤醒，日均仅需 1~2 次。</div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="3. 初始本金" prop="initialCapital">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="form.initialCapital"
                    :min="10"
                    :max="100000000"
                    :precision="2"
                    :step="100"
                    :controls="true"
                    controls-position="right"
                  />
                  <span class="input-unit">USDT</span>
                </div>
                <div class="field-hint">用于核算盈利进度、以损定仓与利润防火墙基准。</div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="3b. 目标盈利（防火墙锁盈锚）" prop="targetProfit.value">
                <div class="target-profit-row">
                  <el-radio-group v-model="form.targetProfit.type" class="target-profit-type">
                    <el-radio-button value="percentage">本金百分比</el-radio-button>
                    <el-radio-button value="fixed">固定金额</el-radio-button>
                  </el-radio-group>

                  <div class="input-with-unit">
                    <el-input-number
                      v-model="form.targetProfit.value"
                      :min="0"
                      :max="100000000"
                      :precision="2"
                      :step="1"
                      :controls="true"
                      controls-position="right"
                    />
                    <span class="input-unit">{{ form.targetProfit.type === 'percentage' ? '%' : 'USDT' }}</span>
                  </div>
                </div>
                <div class="field-hint">达成 ≥80% 自动收口 0.5× 并禁开逆势 C 级单；达成 ≥100% 自动锁利冷静。</div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="14">
              <el-form-item label="4. 交易风格（决定账户实际杠杆区间）" prop="tradingStyle">
                <el-radio-group v-model="form.tradingStyle" class="compact-radio-group">
                  <el-radio-button value="conservative">保守 ≤1x</el-radio-button>
                  <el-radio-button value="balanced">平衡 0~5x</el-radio-button>
                  <el-radio-button value="aggressive">激进 5~10x</el-radio-button>
                  <el-radio-button value="ultra_aggressive">超激进 ≥20x</el-radio-button>
                </el-radio-group>
                <div class="field-hint">
                  {{ effectiveLeveragePreview }}
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="10">
              <el-form-item label="5. 最大杠杆上限（maxLeverage）" prop="maxLeverage">
                <el-select
                  v-model="form.maxLeverage"
                  placeholder="选择最大杠杆"
                  style="width: 100%"
                  :disabled="form.tradingStyle === 'conservative'"
                >
                  <el-option :value="1" label="1x（无杠杆）" :disabled="form.tradingStyle === 'aggressive' || form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="2" label="2x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="3" label="3x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="5" label="5x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="8" label="8x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="10" label="10x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="15" label="15x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="20" label="20x" />
                  <el-option :value="25" label="25x" />
                  <el-option :value="30" label="30x" />
                  <el-option :value="50" label="50x" />
                </el-select>
                <div class="field-hint">{{ leveragePolicyHint }}</div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="执行权限" style="margin-bottom: 0">
                <el-radio-group v-model="traderExecutionMode" class="compact-radio-group">
                  <el-radio-button value="shadow">影子演练</el-radio-button>
                  <el-radio-button value="live">允许实盘</el-radio-button>
                </el-radio-group>
                <div class="field-hint">影子演练只模拟挂单，不发送真实交易所订单。</div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="紧急熔断开关（Kill Switch）" style="margin-bottom: 0">
                <div class="kill-switch-row">
                  <el-switch
                    v-model="hardRiskKillSwitch"
                    active-text="已熔断（禁止所有下单）"
                    inactive-text="正常允许交易"
                    active-color="#ff4d4d"
                  />
                  <span class="field-hint" style="margin-top: 0">热生效，开启后 RiskKernel 拦截全部新单。</span>
                </div>
              </el-form-item>
            </el-col>
          </el-row>
        </div>

        <!-- 专家底层参数：极简模式下默认折叠收起，传统模式下直接展开 -->
        <el-collapse
          v-model="expertCollapseNames"
          class="expert-collapse"
          :class="{ 'expert-collapse--plain': !sniperMode }"
        >
          <el-collapse-item name="expert">
            <template #title>
              <div class="expert-collapse-title">
                <span>专家底层参数与微调开关</span>
                <el-tag size="small" type="info" effect="plain">
                  {{ sniperMode ? '极简模式已内置最优默认值 · 一般无需展开' : '传统模式全量参数' }}
                </el-tag>
              </div>
            </template>

        <div class="config-section">
          <div class="section-head-row">
            <h4 class="section-title">辅助模型与交易偏好</h4>
            <span class="section-badge">进阶配置</span>
          </div>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="辅助执行小脑模型（仅非极简模式使用）" prop="executorLlmModelId">
                <el-select
                  v-model="form.executorLlmModelId"
                  placeholder="留空则默认复用主计划模型"
                  class="decision-llm-select"
                  clearable
                  filterable
                  :loading="loadingLlmModels"
                  style="width: 100%"
                >
                  <el-option
                    v-for="model in llmModels"
                    :key="model.id"
                    :label="`${model.name} (${model.provider})`"
                    :value="model.id"
                  >
                    <div class="model-option">
                      <span class="model-option__name">{{ model.name }}</span>
                      <el-tag size="small" :type="model.status === 'available' ? 'success' : 'info'">
                        {{ model.provider }}
                      </el-tag>
                    </div>
                  </el-option>
                </el-select>
                <div class="field-hint">
                  极简狙击模式下已移除盘中二次终审与 AI 复盘，无需配置小脑模型。
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="人工锁定主计划证伪处置策略">
                <el-radio-group v-model="manualLockBreachPolicy" size="small" class="compact-radio-group">
                  <el-radio-button value="alert_and_pause">撤单暂停并告警（推荐）</el-radio-button>
                  <el-radio-button value="auto_handover_planner">自动移交主脑接管</el-radio-button>
                </el-radio-group>
                <div class="field-hint">
                  当人工导入/锁定的主计划被击穿战略证伪价时，优先自动撤单暂停等待人工指示，或夜间自动解锁移交主计划模型接管。
                </div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="单笔基准风险（R_base，仅非极简/兼容模式参考）">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="baseRiskPerTradePct"
                    :min="0.5"
                    :max="15"
                    :precision="2"
                    :step="0.5"
                    controls-position="right"
                  />
                  <span class="input-unit">%</span>
                </div>
                <div class="field-hint">
                  极简狙击模式已改用上方「四档交易风格实际杠杆」直接算仓；此参数仅在关闭极简模式时生效。
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="主交易周期" prop="tradingCycle">
                <el-radio-group v-model="form.tradingCycle" class="compact-radio-group">
                  <el-radio-button value="short_term">短线（日内/数日）</el-radio-button>
                  <el-radio-button value="medium_term">中线波段（数日~数周）</el-radio-button>
                  <el-radio-button value="long_term">长线趋势（数周~数月）</el-radio-button>
                </el-radio-group>
                <div class="field-hint">做大波段或滚仓狙击建议选「中线波段」，减少震荡噪音开仓。</div>
              </el-form-item>
            </el-col>
          </el-row>
        </div>

        <div class="config-section">
          <div class="section-head-row">
            <h4 class="section-title">附加风控边界</h4>
            <span class="section-badge section-badge--danger">AI 不可突破</span>
          </div>
          <p class="section-kicker">由底层 RiskKernel 强制执行；默认值已针对小资金 4H+ 波段调优。</p>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="合约保证金模式" prop="marginMode">
                <el-radio-group v-model="form.marginMode" class="compact-radio-group">
                  <el-radio-button value="isolated">逐仓（推荐）</el-radio-button>
                  <el-radio-button value="cross">全仓</el-radio-button>
                </el-radio-group>
                <div class="field-hint">逐仓隔离单币种风险，适合小资金实盘。</div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="允许方向" prop="positionDirection">
                <el-radio-group v-model="form.positionDirection" class="compact-radio-group">
                  <el-radio-button value="both">多空均可</el-radio-button>
                  <el-radio-button value="long_only">仅做多</el-radio-button>
                  <el-radio-button value="short_only">仅做空</el-radio-button>
                </el-radio-group>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="总保证金占用上限" prop="maxPositionRatio">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="form.maxPositionRatio"
                    :min="1"
                    :max="100"
                    :precision="1"
                    :step="5"
                    controls-position="right"
                  />
                  <span class="input-unit">%</span>
                </div>
                <div class="field-hint">所有持仓占用保证金占账户权益上限（默认 60%）。</div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="账户最大回撤熔断">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="hardRiskMaxDrawdownPct"
                    :min="1"
                    :max="50"
                    :precision="1"
                    :step="1"
                    controls-position="right"
                  />
                  <span class="input-unit">%</span>
                </div>
                <div class="field-hint">回撤触达上限自动禁止新开仓（默认 8%）。</div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="单笔最大止损风险硬封顶（可选）">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="hardRiskMaxRiskPerTradePct"
                    :min="0.1"
                    :max="20"
                    :precision="2"
                    :step="0.5"
                    placeholder="留空按三维基准风险"
                    controls-position="right"
                  />
                  <span class="input-unit">%</span>
                </div>
                <div class="field-hint">按止损距离反推仓位硬上限；留空时由三维公式直接控制单笔风险。</div>
              </el-form-item>
            </el-col>
          </el-row>
        </div>

        <!-- 复核节奏与执行纪律（低频高稳 + 确认后 Maker 回抽） -->
        <div class="config-section">
          <div class="section-header">
            <span class="section-title">复核节奏与微观执行</span>
            <el-tag size="small" type="success" effect="plain">长短拆分 · 在仓静守 · Maker 优先</el-tag>
          </div>
          <p class="section-desc">
            本地零 Token 守望触价 → AI 终审 → 默认挂短效 Maker 回抽限价单（附带原子止损/止盈）；在仓期冻结常规重估，交由交易所 OCO 安静执行。
          </p>

          <el-row :gutter="24">
            <el-col :xs="24" :md="14">
              <el-form-item label="短期战术计划更新节奏">
                <div class="tactical-schedule-box">
                  <el-radio-group v-model="tacticalReviewMode" size="small" class="compact-radio-group">
                    <el-radio-button value="fixed_times">每日固定时刻</el-radio-button>
                    <el-radio-button value="interval">按固定间隔</el-radio-button>
                  </el-radio-group>

                  <div v-if="tacticalReviewMode === 'fixed_times'" class="fixed-times-editor">
                    <div class="time-tags-row">
                      <el-tag
                        v-for="slot in tacticalReviewTimes"
                        :key="slot"
                        closable
                        type="primary"
                        effect="light"
                        @close="removeTacticalReviewTime(slot)"
                      >
                        {{ slot }}
                      </el-tag>
                      <span v-if="!tacticalReviewTimes.length" class="field-hint" style="margin-top: 0">
                        请至少添加一个时刻
                      </span>
                    </div>
                    <div class="time-add-row">
                      <el-time-select
                        v-model="newReviewTimeSlot"
                        start="00:00"
                        step="00:05"
                        end="23:55"
                        placeholder="选择时刻"
                        size="small"
                        style="width: 120px"
                      />
                      <el-button size="small" type="primary" plain @click="addTacticalReviewTime">
                        + 添加
                      </el-button>
                      <el-button
                        size="small"
                        text
                        type="info"
                        @click="applyTacticalTimePreset(['08:05', '20:05'])"
                      >
                        08:05/20:05（推荐）
                      </el-button>
                      <el-button
                        size="small"
                        text
                        type="info"
                        @click="applyTacticalTimePreset(['02:05', '08:05', '20:05'])"
                      >
                        02:05/08:05/20:05
                      </el-button>
                    </div>
                    <div class="field-hint">
                      按北京时间（UTC+8）对齐日线/12H 收盘后 5 分钟触发轻量战术重估（推荐每日 2 次：08:05 / 20:05）。
                    </div>
                  </div>

                  <div v-else class="interval-editor">
                    <div class="input-with-unit">
                      <el-input-number
                        v-model="tacticalReviewHours"
                        :min="1"
                        :max="168"
                        :step="4"
                        controls-position="right"
                      />
                      <span class="input-unit">小时</span>
                    </div>
                    <div class="field-hint">
                      从上次更新起顺延 N 小时（建议 8–24 小时）。
                    </div>
                  </div>
                </div>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="10">
              <el-form-item label="长期战略计划更新频率">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="strategicReviewDays"
                    :min="1"
                    :max="60"
                    :step="1"
                    controls-position="right"
                  />
                  <span class="input-unit">天</span>
                </div>
                <div class="field-hint">
                  建议 7–14 天（低频全量重估长期大结构、剧本树与证伪硬开关）。
                </div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="终审通过后下单方式">
                <el-radio-group v-model="postConfirmOrderStyle" class="compact-radio-group">
                  <el-radio-button value="maker_pullback">短效 Maker 回抽限价（推荐）</el-radio-button>
                  <el-radio-button value="market">立即市价吃单</el-radio-button>
                </el-radio-group>
                <div class="field-hint">
                  Maker 回抽单在确认 K 线回撤位挂单，省 60% 手续费且防追高；超时未成交自动撤单。
                </div>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="CIO 规划 LLM 超时上限">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="cioReplanTimeoutSeconds"
                    :min="30"
                    :max="300"
                    :step="30"
                    controls-position="right"
                  />
                  <span class="input-unit">秒</span>
                </div>
                <div class="field-hint">
                  开启深度思考（Thinking）模型撰写战略研报时建议设为 180–240 秒，避免提前超时回退空仓。
                </div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row v-if="postConfirmOrderStyle === 'maker_pullback'" :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="Maker 回抽限价有效期">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="postConfirmLimitExpireMinutes"
                    :min="5"
                    :max="240"
                    :step="15"
                    controls-position="right"
                  />
                  <span class="input-unit">分钟</span>
                </div>
                <div class="field-hint">默认 45 分钟（约 3 根 15m K 线），超时自动撤单不留僵尸单。</div>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="严格只做 Maker（Post-Only）">
                <el-switch
                  v-model="usePostOnlyForPullback"
                  active-text="开启（只付 Maker 费）"
                  inactive-text="普通限价"
                />
                <div class="field-hint">使用 OKX 原生 post_only 挂单，杜绝穿价吃单付 Taker 费。</div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="在仓静守冻结常规战术重估">
                <el-switch
                  v-model="freezeTacticalReplanInPosition"
                  active-text="开启（推荐）"
                  inactive-text="关闭"
                />
                <div class="field-hint">
                  所有标的均已持仓且挂好交易所保护单时，跳过定时战术重估，杜绝在仓高频刷版内耗。
                </div>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="TP1 前持仓哨兵需 1H/4H 收盘确认">
                <el-switch
                  v-model="requireCandleCloseForPositionGuard"
                  active-text="开启（推荐）"
                  inactive-text="关闭"
                />
                <div class="field-hint">
                  禁止盘中单根毛刺恐慌市价割肉，必须经 1H/4H 实体收盘击穿确认，否则一律尊重交易所硬止损。
                </div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="7×24h 突发异常波动紧急唤醒">
                <el-switch
                  v-model="enableVolatilityShockWakeup"
                  active-text="开启（推荐）"
                  inactive-text="关闭"
                />
                <div class="field-hint">
                  0 Token 本地监控突发大涨大跌；空仓时立刻打破每日 2 次定时静默唤醒 CIO，在仓时仅极端黑天鹅（1.5×阈值）才打破静守。
                </div>
              </el-form-item>
            </el-col>
            <el-col v-if="enableVolatilityShockWakeup" :xs="24" :md="12">
              <el-form-item label="异常波动触发阈值（ATR 倍数 / 涨跌幅 / 冷却）">
                <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
                  <div class="input-with-unit" style="flex: 1; min-width: 110px;">
                    <el-input-number
                      v-model="volatilityShockAtrMultiplier"
                      :min="1.5"
                      :max="10"
                      :step="0.2"
                      :precision="1"
                      controls-position="right"
                    />
                    <span class="input-unit">×ATR</span>
                  </div>
                  <div class="input-with-unit" style="flex: 1; min-width: 110px;">
                    <el-input-number
                      v-model="volatilityShockMinMovePct"
                      :min="0.8"
                      :max="25"
                      :step="0.5"
                      :precision="1"
                      controls-position="right"
                    />
                    <span class="input-unit">%</span>
                  </div>
                  <div class="input-with-unit" style="flex: 1; min-width: 115px;">
                    <el-input-number
                      v-model="volatilityShockCooldownMinutes"
                      :min="10"
                      :max="720"
                      :step="15"
                      controls-position="right"
                    />
                    <span class="input-unit">分冷却</span>
                  </div>
                </div>
                <div class="field-hint">默认 2.8×ATR / 3.0% / 60 分钟冷却，兼顾突发响应与防连环刷屏。</div>
              </el-form-item>
            </el-col>
          </el-row>
        </div>

        <!-- 消息面与备注（精简可选） -->
        <div class="config-section">
          <div class="section-head-row">
            <h4 class="section-title">消息面与宏观联动</h4>
            <button
              type="button"
              class="config-link"
              @click="emit('navigate', '/news-intelligence')"
            >
              去「消息面分析」管理采集任务 →
            </button>
          </div>
          <p class="section-kicker">
            交易主链路零外网新闻抓取：直接异步读取「消息面分析」已落库快讯与宏观日历缓存。
          </p>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="消费消息面分析资讯">
                <el-switch
                  v-model="enableWebNewsForPlaybook"
                  active-text="开启（异步读库）"
                  inactive-text="关闭"
                />
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="高危宏观数据公布后自动重估">
                <el-switch
                  v-model="enableMacroCalendarGuard"
                  active-text="开启"
                  inactive-text="关闭"
                />
              </el-form-item>
            </el-col>
          </el-row>

          <el-row v-if="enableWebNewsForPlaybook || form.useNewsAnalysis" :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="指定消息面采集任务（留空自动汇总全部运行中任务）" prop="newsIntelligenceAgentId">
                <el-select
                  v-model="form.newsIntelligenceAgentId"
                  placeholder="自动汇总全部「消息面分析」运行中任务"
                  filterable
                  clearable
                  :loading="loadingNewsAgents"
                  style="width: 100%"
                >
                  <template v-if="newsAgents.length === 0 && !loadingNewsAgents" #empty>
                    <div class="analysis-empty">
                      <span>暂无任务</span>
                      <a class="analysis-empty__link" href="#" @click.prevent="emit('navigate', '/news-intelligence')">去创建</a>
                    </div>
                  </template>
                  <el-option
                    v-for="a in newsAgents"
                    :key="a.id"
                    :label="a.name + (a.remark ? ` — ${a.remark}` : '')"
                    :value="a.id"
                  />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :xs="24" :md="12">
              <el-form-item label="新资讯入库即时唤醒">
                <el-checkbox v-model="form.useNewsAnalysis">
                  有新资讯落库时立即触发一次战术重估
                </el-checkbox>
              </el-form-item>
            </el-col>
          </el-row>

          <el-form-item label="策略备注" prop="remark" style="margin-bottom: 0">
            <el-input
              v-model="form.remark"
              type="textarea"
              :rows="2"
              placeholder="选填，记录该 Agent 的定位或注意事项（实时干预请直接在作战室下达「投委会指令」）"
              maxlength="500"
              show-word-limit
            />
          </el-form-item>
        </div>
          </el-collapse-item>
        </el-collapse>
      </template>

      <!-- ==================== 模式 B：规则策略（确定性量化规则专属配置） ==================== -->
      <template v-else>
        <div class="config-section">
          <h4 class="section-title">基础与仓位配置</h4>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="交易对" prop="symbols">
                <el-select
                  v-model="form.symbols"
                  multiple
                  filterable
                  allow-create
                  default-first-option
                  placeholder="请至少选择一个交易对（如 BTCUSDT）"
                  style="width: 100%"
                >
                  <el-option-group
                    v-for="group in symbolGroups"
                    :key="group.label"
                    :label="group.label"
                  >
                    <el-option
                      v-for="opt in group.options"
                      :key="opt.value"
                      :label="opt.label"
                      :value="opt.value"
                    />
                  </el-option-group>
                </el-select>
                <div v-if="favoriteCanonicalSymbols.length" class="field-hint">
                  <el-button link type="primary" size="small" @click="importSymbolsFromWatchlist">
                    从全局自选一键导入 ({{ favoriteCanonicalSymbols.length }})
                  </el-button>
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="交易风格" prop="tradingStyle">
                <el-radio-group v-model="form.tradingStyle" class="style-radio-group">
                  <el-radio-button value="conservative">
                    <div class="style-option">
                      <span class="style-name">保守</span>
                      <span class="style-desc">≤1x 无附加杠杆</span>
                    </div>
                  </el-radio-button>
                  <el-radio-button value="balanced">
                    <div class="style-option">
                      <span class="style-name">平衡</span>
                      <span class="style-desc">0~5x 实际杠杆</span>
                    </div>
                  </el-radio-button>
                  <el-radio-button value="aggressive">
                    <div class="style-option">
                      <span class="style-name">激进</span>
                      <span class="style-desc">5~10x 实际杠杆</span>
                    </div>
                  </el-radio-button>
                  <el-radio-button value="ultra_aggressive">
                    <div class="style-option">
                      <span class="style-name">超激进</span>
                      <span class="style-desc">≥20x 实际杠杆</span>
                    </div>
                  </el-radio-button>
                </el-radio-group>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="初始本金" prop="initialCapital">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="form.initialCapital"
                    :min="10"
                    :max="100000000"
                    :precision="2"
                    :step="100"
                    controls-position="right"
                  />
                  <span class="input-unit">USDT</span>
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="最大杠杆倍数" prop="maxLeverage">
                <el-select
                  v-model="form.maxLeverage"
                  placeholder="选择最大杠杆"
                  style="width: 100%"
                  :disabled="form.tradingStyle === 'conservative'"
                >
                  <el-option :value="1" label="1x（无杠杆）" :disabled="form.tradingStyle === 'aggressive' || form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="2" label="2x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="3" label="3x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="5" label="5x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="10" label="10x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="15" label="15x" :disabled="form.tradingStyle === 'ultra_aggressive'" />
                  <el-option :value="20" label="20x" />
                  <el-option :value="25" label="25x" />
                  <el-option :value="30" label="30x" />
                  <el-option :value="50" label="50x" />
                </el-select>
                <div class="field-hint">{{ leveragePolicyHint }}</div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="最小单次交易金额" prop="minOrderAmount">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="form.minOrderAmount"
                    :min="1"
                    :max="100000000"
                    :precision="2"
                    :step="10"
                    controls-position="right"
                  />
                  <span class="input-unit">USDT</span>
                </div>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="最大保证金占用" prop="maxPositionRatio">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="form.maxPositionRatio"
                    :min="1"
                    :max="100"
                    :precision="1"
                    :step="5"
                    controls-position="right"
                  />
                  <span class="input-unit">%</span>
                </div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="默认减仓比例" prop="reducePositionRatio">
                <div class="input-with-unit">
                  <el-input-number
                    v-model="form.reducePositionRatio"
                    :min="1"
                    :max="100"
                    :precision="1"
                    :step="5"
                    controls-position="right"
                  />
                  <span class="input-unit">%</span>
                </div>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="12">
              <el-form-item label="合约保证金模式" prop="marginMode">
                <el-radio-group v-model="form.marginMode" class="compact-radio-group">
                  <el-radio-button value="isolated">逐仓（推荐）</el-radio-button>
                  <el-radio-button value="cross">全仓</el-radio-button>
                </el-radio-group>
              </el-form-item>
            </el-col>

            <el-col :xs="24" :md="12">
              <el-form-item label="持仓方向" prop="positionDirection">
                <el-radio-group v-model="form.positionDirection" class="compact-radio-group">
                  <el-radio-button value="both">多空均可</el-radio-button>
                  <el-radio-button value="long_only">仅做多</el-radio-button>
                  <el-radio-button value="short_only">仅做空</el-radio-button>
                </el-radio-group>
              </el-form-item>
            </el-col>
          </el-row>

          <el-row :gutter="24">
            <el-col :xs="24" :md="24">
              <el-form-item label="紧急熔断开关（Kill Switch）" style="margin-bottom: 0">
                <div class="kill-switch-row">
                  <el-switch
                    v-model="hardRiskKillSwitch"
                    active-text="已熔断（禁止所有下单）"
                    inactive-text="正常允许交易"
                    active-color="#ff4d4d"
                  />
                </div>
              </el-form-item>
            </el-col>
          </el-row>
        </div>

        <div class="config-section">
          <h4 class="section-title">市场策略与指标规则</h4>

          <el-form-item label="市场模式" prop="marketMode">
            <el-radio-group v-model="form.marketMode" class="style-radio-group">
              <el-radio-button value="auto">
                <div class="style-option">
                  <span class="style-name">自动识别</span>
                  <span class="style-desc">在趋势与震荡之间切换</span>
                </div>
              </el-radio-button>
              <el-radio-button value="trend_only">
                <div class="style-option">
                  <span class="style-name">仅趋势</span>
                  <span class="style-desc">只做顺势跟随</span>
                </div>
              </el-radio-button>
              <el-radio-button value="range_only">
                <div class="style-option">
                  <span class="style-name">仅震荡</span>
                  <span class="style-desc">只做区间回归</span>
                </div>
              </el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item label="规则预设">
            <el-select
              v-model="rulePreset"
              class="decision-preset-select"
              placeholder="选择预设"
              @change="applyRulePreset"
            >
              <el-option
                v-for="preset in rulePresets"
                :key="preset.id"
                :label="preset.name"
                :value="preset.id"
              >
                <div class="preset-option">
                  <span class="preset-option__name">{{ preset.name }}</span>
                  <span class="preset-option__desc">{{ preset.description }}</span>
                </div>
              </el-option>
            </el-select>
          </el-form-item>

          <el-form-item label="启用规则">
            <el-checkbox-group
              v-model="enabledRules"
              class="rule-checkbox-grid"
              :disabled="rulePreset !== 'custom'"
              @change="syncRuleConfigToForm"
            >
              <el-checkbox
                v-for="rule in ruleCatalog"
                :key="rule.id"
                :value="rule.id"
                class="rule-checkbox-item"
              >
                <span class="rule-checkbox__name">{{ rule.name }}</span>
                <span class="rule-checkbox__desc">{{ rule.description }}</span>
              </el-checkbox>
            </el-checkbox-group>
            <p v-if="rulePreset !== 'custom'" class="field-hint">切换为「自定义」预设后可单独勾选规则。</p>
          </el-form-item>

          <el-form-item label="策略备注" prop="remark" style="margin-bottom: 0">
            <el-input
              v-model="form.remark"
              type="textarea"
              :rows="2"
              placeholder="选填，策略说明或注意事项"
              maxlength="500"
              show-word-limit
            />
          </el-form-item>
        </div>
      </template>
    </el-form>
  </div>
</template>

<script setup lang="ts">
/*
import { ref, reactive, watch } from 'vue'
import type { FormInstance, FormRules } from 'element-plus'
import type { StrategyConfig, TradingStyle } from '@/api/agents'

const props = defineProps<{
  modelValue?: StrategyConfig | null
}>()

const emit = defineEmits<{
  'update:modelValue': [value: StrategyConfig]
}>()

const formRef = ref<FormInstance>()

const commonSymbols = [
  'BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'SOLUSDT', 'XRPUSDT',
  'ADAUSDT', 'DOGEUSDT', 'AVAXUSDT', 'DOTUSDT', 'LINKUSDT',
  'MATICUSDT', 'LTCUSDT', 'ATOMUSDT', 'UNIUSDT', 'APTUSDT'
]

const defaultConfig: StrategyConfig = {
  tradingStyle: 'balanced',
  symbols: ['BTCUSDT', 'ETHUSDT'],
  minOrderAmount: 10,
  priceDeviationUpper: 1,
  priceDeviationLower: 1,
  maxDailyTrades: 50,
  maxPositionRatio: 30,
  leverage: 1,
  trailingStopEnabled: false,
  trailingStopRatio: 1,
}

const form = reactive<StrategyConfig>({ ...defaultConfig })

// 仅交易对必填，其余使用默认值以降低门槛
const rules: FormRules = {
  symbols: [{ required: true, type: 'array', min: 1, message: '请至少选择一个交易对', trigger: 'change' }],
}

watch(
  () => props.modelValue,
  (val) => {
    if (val) {
      Object.assign(form, val)
    } else {
      Object.assign(form, defaultConfig)
    }
  },
  { immediate: true }
)

watch(
  form,
  (newForm) => {
    emit('update:modelValue', { ...newForm })
  },
  { deep: true }
)

async function validate(): Promise<boolean> {
  if (!formRef.value) return false
  return new Promise((resolve) => {
    formRef.value!.validate((valid) => {
      resolve(!!valid)
    })
  })
}

function getConfig(): StrategyConfig {
  return { ...form }
}

function resetConfig() {
  Object.assign(form, defaultConfig)
}

defineExpose({ validate, getConfig, resetConfig })
*/

import { computed, ref, reactive, watch, onMounted, nextTick } from 'vue'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import type { StrategyConfig, TradingStyle } from '@/api/agents'
import {
  RULE_CATALOG,
  RULE_PRESETS,
  DEFAULT_ENABLED_RULES,
  resolveEnabledRules,
} from '@/constants/ruleDecision'
import { STRATEGY_SYMBOL_GROUPS } from '@/constants/symbols'
import { marketApi, type FavoriteSymbolItem } from '@/api/market'
import {
  newsIntelligenceApi,
  type NewsIntelligenceAgentListItem,
} from '@/api/newsIntelligence'
import { modelManagementApi, type ModelItem } from '@/api/modelManagement'

const props = defineProps<{
  modelValue?: StrategyConfig | null
}>()

const emit = defineEmits<{
  'update:modelValue': [value: StrategyConfig]
  'navigate': [path: string]
}>()

const formRef = ref<FormInstance>()
const newsAgents = ref<NewsIntelligenceAgentListItem[]>([])
const loadingNewsAgents = ref(false)
const loadingLlmModels = ref(false)
const llmModels = ref<ModelItem[]>([])

// 授权交易对：全局自选优先 + 加密货币 + 美股 USDT 永续（如 AAPLUSDT -> AAPL-USDT-SWAP）
const watchlistFavorites = ref<FavoriteSymbolItem[]>([])
const favoriteCanonicalSymbols = computed(() =>
  Array.from(
    new Set(
      watchlistFavorites.value
        .map((item) => (item.canonicalSymbol || item.symbol.replace(/-SWAP$/i, '').replace(/[-/]/g, '')).toUpperCase())
        .filter(Boolean),
    ),
  ),
)
const symbolGroups = computed(() => {
  const groups = [...STRATEGY_SYMBOL_GROUPS]
  if (watchlistFavorites.value.length > 0) {
    const seen = new Set<string>()
    const favOptions: Array<{ value: string; label: string }> = []
    for (const item of watchlistFavorites.value) {
      const canonical = (item.canonicalSymbol || item.symbol.replace(/-SWAP$/i, '').replace(/[-/]/g, '')).toUpperCase()
      if (!canonical || seen.has(canonical)) continue
      seen.add(canonical)
      favOptions.push({
        value: canonical,
        label: item.name && item.name !== canonical ? `${canonical} · ${item.name}（自选）` : `${canonical}（自选）`,
      })
    }
    if (favOptions.length > 0) {
      groups.unshift({ label: '我的全局自选', options: favOptions })
    }
  }
  return groups
})

async function loadWatchlistFavorites() {
  try {
    const res = await marketApi.getFavorites()
    watchlistFavorites.value = res.list || []
  } catch {
    watchlistFavorites.value = []
  }
}

function importSymbolsFromWatchlist() {
  if (!favoriteCanonicalSymbols.value.length) return
  const merged = Array.from(new Set([...(form.symbols || []), ...favoriteCanonicalSymbols.value]))
  form.symbols = merged
}

const stylePresets: Record<TradingStyle, { rangeLong: number; rangeShort: number; tolerance: number; takeProfitMode: NonNullable<StrategyConfig['rangeTakeProfitMode']> }> = {
  conservative: { rangeLong: 32, rangeShort: 68, tolerance: 0.003, takeProfitMode: 'mid_band' },
  balanced: { rangeLong: 35, rangeShort: 65, tolerance: 0.005, takeProfitMode: 'mid_band' },
  aggressive: { rangeLong: 38, rangeShort: 62, tolerance: 0.008, takeProfitMode: 'opposite_band' },
  ultra_aggressive: { rangeLong: 40, rangeShort: 60, tolerance: 0.01, takeProfitMode: 'opposite_band' },
}

function applyStylePreset(style: TradingStyle) {
  const preset = stylePresets[style]
  if (!preset) return
  if (!form.tradingCycle) {
    form.tradingCycle = 'medium_term'
  }
  form.rangeRsiLongThreshold = preset.rangeLong
  form.rangeRsiShortThreshold = preset.rangeShort
  form.rangeEntryBandTolerance = preset.tolerance
  form.rangeTakeProfitMode = preset.takeProfitMode
}

const ruleCatalog = RULE_CATALOG
const rulePresets = RULE_PRESETS
const rulePreset = ref('balanced_auto')
const enabledRules = ref<string[]>([...DEFAULT_ENABLED_RULES])

function syncRuleConfigToForm() {
  const nextRuleConfig = {
    preset: rulePreset.value,
    enabledRules: [...enabledRules.value],
    composition: 'priority_stack' as const,
  }
  if (JSON.stringify(form.ruleConfig ?? {}) !== JSON.stringify(nextRuleConfig)) {
    form.ruleConfig = nextRuleConfig
  }
}

function normalizeStrategyConfig(raw: StrategyConfig): StrategyConfig {
  const config = { ...raw } as StrategyConfig
  if (config.tradingStyle === 'conservative') {
    config.maxLeverage = 1
  } else if (config.tradingStyle === 'aggressive' && Number(config.maxLeverage || 1) < 2) {
    config.maxLeverage = 10
  } else if (config.tradingStyle === 'ultra_aggressive' && Number(config.maxLeverage || 1) < 20) {
    config.maxLeverage = 25
  }
  if (config.maxPositionRatio == null) {
    const styleDefaults: Record<TradingStyle, number> = {
      conservative: 20,
      balanced: 60,
      aggressive: 90,
      ultra_aggressive: 95,
    }
    config.maxPositionRatio = styleDefaults[config.tradingStyle || 'balanced']
  }
  if (config.reducePositionRatio == null) config.reducePositionRatio = 50
  // 清理已废弃字段；保留用户显式配置的单笔最大止损风险上限 maxRiskPerTradePct
  delete config.maxOrderAmount
  if (config.hardRiskPolicy && typeof config.hardRiskPolicy === 'object') {
    const cleanedPolicy = { ...config.hardRiskPolicy }
    if (
      cleanedPolicy.maxRiskPerTradePct == null ||
      Number(cleanedPolicy.maxRiskPerTradePct) <= 0
    ) {
      delete cleanedPolicy.maxRiskPerTradePct
    }
    delete cleanedPolicy.maxPortfolioRiskPct
    delete cleanedPolicy.maxOrderNotionalUSDT
    delete cleanedPolicy.maxOrderMarginUSDT
    config.hardRiskPolicy = cleanedPolicy
  }
  if (config.decisionMode === 'rule') {
    delete config.decisionLlmModelId
    delete config.executorLlmModelId
    delete config.decisionLlmTemperature
  } else if (config.decisionLlmTemperature == null) {
    config.decisionLlmTemperature = 0.3
  }
  const wantsNewsAgent = Boolean(
    config.useNewsAnalysis || (config.decisionMode === 'trader' && config.traderConfig?.enableWebNewsForPlaybook !== false)
  )
  if (!wantsNewsAgent) {
    delete config.newsIntelligenceAgentId
    delete config.newsContextMaxItems
  }
  if (!config.useTechnicalAnalysis) {
    delete config.technicalAnalysisTimeframe
    delete config.technicalAnalysisContextTimeframes
  } else if (!config.technicalAnalysisContextTimeframes || config.technicalAnalysisContextTimeframes.length === 0) {
    delete config.technicalAnalysisContextTimeframes
  } else {
    const effectiveTf = config.technicalAnalysisTimeframe || '15m'
    config.technicalAnalysisContextTimeframes = config.technicalAnalysisContextTimeframes.filter(
      (tf) => tf !== effectiveTf
    )
    if (config.technicalAnalysisContextTimeframes.length === 0) {
      delete config.technicalAnalysisContextTimeframes
    }
  }
  return config
}

function configsEqual(
  a: StrategyConfig | null | undefined,
  b: StrategyConfig | null | undefined
): boolean {
  const left = a ? normalizeStrategyConfig(a) : null
  const right = b ? normalizeStrategyConfig(b) : null
  return JSON.stringify(left) === JSON.stringify(right)
}

function applyRulePreset(presetId: string) {
  const preset = RULE_PRESETS.find((p) => p.id === presetId)
  if (!preset) return
  enabledRules.value = [...preset.enabledRules]
  syncRuleConfigToForm()
}

function hydrateRuleStateFromConfig(cfg: StrategyConfig) {
  const rc = cfg.ruleConfig
  rulePreset.value = rc?.preset || 'balanced_auto'
  enabledRules.value = resolveEnabledRules(rc)
  if (!cfg.decisionMode) form.decisionMode = 'trader'
}

const defaultConfig: StrategyConfig = {
  tradingStyle: 'balanced',
  symbols: ['BTCUSDT', 'ETHUSDT'],
  initialCapital: 1000,
  targetProfit: { type: 'percentage', value: 10 },
  tradingCycle: 'medium_term',
  minOrderAmount: 10,
  maxPositionRatio: 60,
  reducePositionRatio: 50,
  maxLeverage: 5,
  marginMode: 'isolated',
  positionDirection: 'both',
  hardRiskPolicy: {
    maxDrawdownPct: 8,
    requireProtectiveStop: true,
    killSwitch: false,
  },
  marketMode: 'auto',
  rangeRsiLongThreshold: 35,
  rangeRsiShortThreshold: 65,
  rangeEntryBandTolerance: 0.005,
  rangeTakeProfitMode: 'mid_band',
  remark: undefined,
  useNewsAnalysis: false,
  newsIntelligenceAgentId: undefined,
  newsContextMaxItems: 15,
  useTechnicalAnalysis: false,
  technicalAnalysisTimeframe: undefined,
  technicalAnalysisContextTimeframes: undefined,
  decisionMode: 'trader',
  traderConfig: {
    executionMode: 'shadow',
    maxToolCallsPerTurn: 6,
    maxOrderRevisionsPerTurn: 2,
    turnTimeoutSeconds: 60,
    cioReplanTimeoutSeconds: 210,
    defaultReviewIntervalMinutes: 15,
    enableWakeupGate: true,
    wakeupMinAtrRatio: 0.4,
    wakeupMinPriceChangePct: 0.5,
    wakeupHeartbeatMinutes: 120,
    defaultOhlcvLimit: 30,
    usePlaybook: true,
    tacticalReviewMode: 'fixed_times',
    tacticalReviewHours: 12,
    tacticalReviewTimes: ['08:05', '20:05'],
    tacticalReviewTimezoneOffsetHours: 8,
    strategicReviewDays: 7,
    enableWebNewsForPlaybook: true,
    enableMacroCalendarGuard: true,
    macroPreEventReviewMinutes: 30,
    macroPostEventReplanMinutes: 15,
    entryExecutionStyle: 'watcher_confirm',
    postConfirmOrderStyle: 'maker_pullback',
    postConfirmPullbackRatio: 0.4,
    postConfirmLimitExpireMinutes: 45,
    usePostOnlyForPullback: true,
    freezeTacticalReplanInPosition: true,
    requireCandleCloseForPositionGuard: true,
    enableChartVision: false,
    autoLearnLessons: false,
    preFillAlertDistancePct: 0.6,
    preFillReviewCooldownMinutes: 20,
    watcherPollSeconds: 60,
    defaultTp1CloseRatio: 0.5,
    moveSlToBreakevenOnTp1: true,
    maxLessons: 20,
    sniperMode: true,
    baseRiskPerTradePct: 2.0,
  },
  decisionLlmModelId: undefined,
  decisionLlmTemperature: 0.3,
  ruleConfig: {
    preset: 'balanced_auto',
    enabledRules: [...DEFAULT_ENABLED_RULES],
    composition: 'priority_stack',
  },
}

const form = reactive<StrategyConfig>({ ...defaultConfig })

const leveragePolicyHint = computed(() => {
  const maxLev = Number(form.maxLeverage || 1)
  if (form.tradingStyle === 'ultra_aggressive') {
    return `超激进实际杠杆 20x ~ ${Math.max(20, maxLev)}x（严格 ≤ maxLeverage），并自动校核止损严禁超出预估强平线。`
  }
  if (form.tradingStyle === 'aggressive') {
    return `激进实际杠杆 ${Math.min(5, maxLev)}x ~ ${Math.min(10, maxLev)}x；建议 maxLeverage 设为 10x~20x 留足强平缓冲。`
  }
  if (form.tradingStyle === 'conservative') {
    return '保守风格固定 1x（0 附加实际杠杆 / 现货等价），名义仓位不超过本金。'
  }
  return `平衡实际杠杆 0 ~ ${Math.min(5, maxLev)}x；引擎自动匹配安全逐仓倍数以最大化强平距离。`
})

const effectiveLeveragePreview = computed(() => {
  const maxLev = Math.max(1, Number(form.maxLeverage || 5))
  const ddCap = Number(hardRiskMaxDrawdownPct.value || 8)
  if (form.tradingStyle === 'conservative') {
    return `0 附加实际杠杆（现货等价）：A级 1.0x · B级 0.75x · C级 0.50x（单笔止损封顶 ≤3% · 回撤熔断 ${ddCap}%）`
  }
  if (form.tradingStyle === 'balanced') {
    const bMax = Math.min(5, maxLev)
    const a = bMax
    const b = Number((bMax * 0.75).toFixed(2))
    const c = Number(Math.max(0.5, bMax * 0.5).toFixed(2))
    return `实际杠杆 0~${bMax}x：A级 ${a}x · B级 ${b}x · C级 ${c}x（单笔止损封顶 ≤6% · 回撤熔断 ${ddCap}%）`
  }
  if (form.tradingStyle === 'aggressive') {
    const bMin = Math.min(5, maxLev)
    const bMax = Math.min(10, maxLev)
    const mid = Number(((bMin + bMax) / 2).toFixed(2))
    return `实际杠杆 ${bMin}~${bMax}x：A级 ${bMax}x · B级 ${mid}x · C级 ${bMin}x（单笔止损封顶 ≤10% · 回撤熔断 ${ddCap}%）`
  }
  const uMin = Math.min(20, maxLev)
  const uMax = Math.max(uMin, maxLev)
  const uMid = Number(((uMin + uMax) / 2).toFixed(2))
  return `极高风险 · 实际杠杆 ${uMin}~${uMax}x：A级 ${uMax}x · B级 ${uMid}x · C级 ${uMin}x（强制防爆仓止损收紧 · 回撤熔断 ${ddCap}%）`
})

function applyLeveragePolicy(style: TradingStyle) {
  const curDd = Number(hardRiskMaxDrawdownPct.value || 8)
  if (style === 'conservative') {
    form.maxLeverage = 1
    if (curDd > 15 || curDd === 8) hardRiskMaxDrawdownPct.value = 10
  } else if (style === 'balanced') {
    if (Number(form.maxLeverage || 1) < 5) form.maxLeverage = 10
    if (curDd < 15) hardRiskMaxDrawdownPct.value = 20
  } else if (style === 'aggressive') {
    if (Number(form.maxLeverage || 1) < 10) form.maxLeverage = 15
    if (Number(form.maxPositionRatio || 0) < 90) form.maxPositionRatio = 90
    if (curDd < 25) hardRiskMaxDrawdownPct.value = 35
  } else if (style === 'ultra_aggressive') {
    if (Number(form.maxLeverage || 1) < 20) form.maxLeverage = 25
    if (Number(form.maxPositionRatio || 0) < 95) form.maxPositionRatio = 95
    if (curDd < 40) hardRiskMaxDrawdownPct.value = 50
  }
}

function selectDecisionMode(mode: 'trader' | 'rule') {
  form.decisionMode = mode
  if (mode === 'trader') {
    if (!form.tradingStyle) {
      form.tradingStyle = 'balanced'
    }
    updateTraderConfigField('usePlaybook', true)
  } else {
    form.decisionLlmModelId = undefined
  }
}

const traderExecutionMode = computed<'shadow' | 'live'>({
  get: () => form.traderConfig?.executionMode ?? 'shadow',
  set: (value) => {
    form.traderConfig = {
      ...(form.traderConfig || { executionMode: 'shadow' }),
      executionMode: value,
    }
  },
})

const manualLockBreachPolicy = computed<'alert_and_pause' | 'auto_handover_planner'>({
  get: () => (form.traderConfig?.manualLockBreachPolicy === 'auto_handover_planner' ? 'auto_handover_planner' : 'alert_and_pause'),
  set: (value) => {
    updateTraderConfigField('manualLockBreachPolicy', value)
  },
})

const expertCollapseNames = ref<string[]>([])

const sniperMode = computed<boolean>({
  get: () => form.traderConfig?.sniperMode ?? true,
  set: (value) => {
    updateTraderConfigField('sniperMode', value)
    if (!value && !expertCollapseNames.value.includes('expert')) {
      expertCollapseNames.value = ['expert']
    }
  },
})

const baseRiskPerTradePct = computed<number>({
  get: () => Number(form.traderConfig?.baseRiskPerTradePct ?? 2.0),
  set: (value) =>
    updateTraderConfigField('baseRiskPerTradePct', Math.min(15, Math.max(0.25, Number(value || 2.0)))),
})

function updateTraderConfigField<K extends keyof NonNullable<StrategyConfig['traderConfig']>>(
  key: K,
  value: NonNullable<StrategyConfig['traderConfig']>[K]
) {
  form.traderConfig = {
    ...(form.traderConfig || { executionMode: 'shadow' }),
    [key]: value,
  }
}

const newReviewTimeSlot = ref('08:05')

const tacticalReviewMode = computed<'interval' | 'fixed_times'>({
  get: () => (form.traderConfig?.tacticalReviewMode === 'fixed_times' ? 'fixed_times' : 'interval'),
  set: (value) => {
    updateTraderConfigField('tacticalReviewMode', value)
    if (value === 'fixed_times') {
      if (!form.traderConfig?.tacticalReviewTimes?.length) {
        updateTraderConfigField('tacticalReviewTimes', ['08:05', '20:05'])
      }
      if (form.traderConfig?.tacticalReviewTimezoneOffsetHours == null) {
        updateTraderConfigField('tacticalReviewTimezoneOffsetHours', 8)
      }
    }
  },
})

const tacticalReviewTimes = computed<string[]>(() => {
  const raw = form.traderConfig?.tacticalReviewTimes
  if (Array.isArray(raw) && raw.length) {
    return [...raw].sort()
  }
  return ['08:05', '20:05']
})

function addTacticalReviewTime() {
  const slot = (newReviewTimeSlot.value || '').trim()
  if (!/^\d{2}:\d{2}$/.test(slot)) return
  const next = Array.from(new Set([...tacticalReviewTimes.value, slot])).sort()
  updateTraderConfigField('tacticalReviewTimes', next.slice(0, 12))
}

function removeTacticalReviewTime(slot: string) {
  const next = tacticalReviewTimes.value.filter((t) => t !== slot)
  if (!next.length) {
    ElMessage.warning('至少保留一个每日复核时刻')
    return
  }
  updateTraderConfigField('tacticalReviewTimes', next)
}

function applyTacticalTimePreset(slots: string[]) {
  updateTraderConfigField('tacticalReviewTimes', [...slots].sort())
}

const tacticalReviewHours = computed<number>({
  get: () => Number(form.traderConfig?.tacticalReviewHours ?? 12),
  set: (value) => updateTraderConfigField('tacticalReviewHours', Number(value || 12)),
})

const strategicReviewDays = computed<number>({
  get: () => Number(form.traderConfig?.strategicReviewDays ?? 7),
  set: (value) => updateTraderConfigField('strategicReviewDays', Number(value || 7)),
})

const cioReplanTimeoutSeconds = computed<number>({
  get: () => Number(form.traderConfig?.cioReplanTimeoutSeconds ?? 210),
  set: (value) => updateTraderConfigField('cioReplanTimeoutSeconds', Math.min(300, Math.max(30, Number(value || 210)))),
})

const postConfirmOrderStyle = computed<'market' | 'maker_pullback'>({
  get: () => (form.traderConfig?.postConfirmOrderStyle === 'market' ? 'market' : 'maker_pullback'),
  set: (value) => updateTraderConfigField('postConfirmOrderStyle', value),
})

const postConfirmLimitExpireMinutes = computed<number>({
  get: () => Number(form.traderConfig?.postConfirmLimitExpireMinutes ?? 45),
  set: (value) => updateTraderConfigField('postConfirmLimitExpireMinutes', Math.min(240, Math.max(5, Number(value || 45)))),
})

const usePostOnlyForPullback = computed<boolean>({
  get: () => form.traderConfig?.usePostOnlyForPullback ?? true,
  set: (value) => updateTraderConfigField('usePostOnlyForPullback', value),
})

const freezeTacticalReplanInPosition = computed<boolean>({
  get: () => form.traderConfig?.freezeTacticalReplanInPosition ?? true,
  set: (value) => updateTraderConfigField('freezeTacticalReplanInPosition', value),
})

const requireCandleCloseForPositionGuard = computed<boolean>({
  get: () => form.traderConfig?.requireCandleCloseForPositionGuard ?? true,
  set: (value) => updateTraderConfigField('requireCandleCloseForPositionGuard', value),
})

const enableVolatilityShockWakeup = computed<boolean>({
  get: () => form.traderConfig?.enableVolatilityShockWakeup ?? true,
  set: (value) => updateTraderConfigField('enableVolatilityShockWakeup', value),
})

const volatilityShockAtrMultiplier = computed<number>({
  get: () => Number(form.traderConfig?.volatilityShockAtrMultiplier ?? 2.8),
  set: (value) => updateTraderConfigField('volatilityShockAtrMultiplier', Math.min(10, Math.max(1.5, Number(value || 2.8)))),
})

const volatilityShockMinMovePct = computed<number>({
  get: () => Number(form.traderConfig?.volatilityShockMinMovePct ?? 3.0),
  set: (value) => updateTraderConfigField('volatilityShockMinMovePct', Math.min(25, Math.max(0.8, Number(value || 3.0)))),
})

const volatilityShockCooldownMinutes = computed<number>({
  get: () => Number(form.traderConfig?.volatilityShockCooldownMinutes ?? 60),
  set: (value) => updateTraderConfigField('volatilityShockCooldownMinutes', Math.min(720, Math.max(10, Number(value || 60)))),
})

const enableWebNewsForPlaybook = computed<boolean>({
  get: () => form.traderConfig?.enableWebNewsForPlaybook ?? true,
  set: (value) => updateTraderConfigField('enableWebNewsForPlaybook', value),
})

const enableMacroCalendarGuard = computed<boolean>({
  get: () => form.traderConfig?.enableMacroCalendarGuard ?? true,
  set: (value) => updateTraderConfigField('enableMacroCalendarGuard', value),
})

function updateHardRiskField<K extends keyof NonNullable<StrategyConfig['hardRiskPolicy']>>(
  key: K,
  value: NonNullable<StrategyConfig['hardRiskPolicy']>[K]
) {
  form.hardRiskPolicy = {
    ...(form.hardRiskPolicy || {}),
    [key]: value,
  }
}

const hardRiskKillSwitch = computed<boolean>({
  get: () => Boolean(form.hardRiskPolicy?.killSwitch),
  set: (value) => updateHardRiskField('killSwitch', value),
})

const hardRiskMaxDrawdownPct = computed<number>({
  get: () => Number(form.hardRiskPolicy?.maxDrawdownPct ?? 8),
  set: (value) => updateHardRiskField('maxDrawdownPct', Number(value || 8)),
})

const hardRiskMaxRiskPerTradePct = computed<number | undefined>({
  get: () => {
    const raw = form.hardRiskPolicy?.maxRiskPerTradePct
    const n = raw == null ? NaN : Number(raw)
    return Number.isFinite(n) && n > 0 ? n : undefined
  },
  set: (value) => {
    const n = value == null ? NaN : Number(value)
    updateHardRiskField('maxRiskPerTradePct', Number.isFinite(n) && n > 0 ? n : undefined)
  },
})

/** 从 props 回填表单时跳过向父组件 emit，避免 v-model 与 form 深度 watch 死循环 */
let syncingFromProps = false

const rules: FormRules = {
  symbols: [{ required: true, type: 'array', min: 1, message: '请至少选择一个交易对', trigger: 'change' }],
  initialCapital: [
    { required: true, message: '请输入初始本金', trigger: 'blur' },
    { type: 'number', min: 10, message: '初始本金最小为 10 USDT', trigger: 'blur' }
  ],
  'targetProfit.value': [
    { required: true, message: '请输入目标利润数值', trigger: 'blur' },
    { type: 'number', min: 0, message: '目标利润不能小于 0', trigger: 'blur' }
  ],
  minOrderAmount: [
    { required: true, message: '请输入最小单次交易金额', trigger: 'blur' },
    { type: 'number', min: 1, message: '最小交易金额最小为 1 USDT', trigger: 'blur' }
  ],
  maxPositionRatio: [
    { required: true, message: '请输入最大保证金占用', trigger: 'blur' },
    { type: 'number', min: 1, max: 100, message: '最大保证金占用必须在 1% 到 100% 之间', trigger: 'blur' }
  ],
  reducePositionRatio: [
    { required: true, message: '请输入默认减仓比例', trigger: 'blur' },
    { type: 'number', min: 1, max: 100, message: '减仓比例必须在 1% 到 100% 之间', trigger: 'blur' }
  ],
  newsIntelligenceAgentId: [
    {
      validator: (_rule, value: string | undefined, callback) => {
        if (form.useNewsAnalysis && !value) {
          callback(new Error('请选择消息面采集任务'))
          return
        }
        callback()
      },
      trigger: 'change'
    }
  ],
  decisionLlmModelId: [
    {
      validator: (_rule, value: number | undefined, callback) => {
        if (form.decisionMode !== 'trader') {
          callback()
          return
        }
        if (!value) {
          callback(new Error('请选择决策 LLM'))
          return
        }
        callback()
      },
      trigger: 'change'
    }
  ]
}

watch(
  () => props.modelValue,
  async (val) => {
    syncingFromProps = true
    try {
      if (val) {
        Object.assign(
          form,
          normalizeStrategyConfig({
            ...defaultConfig,
            ...val,
            traderConfig: {
              ...defaultConfig.traderConfig!,
              ...(val.traderConfig || {}),
            },
            // 旧配置没有该字段时交给 normalizeStrategyConfig 按原交易风格补 20/30/50，
            // 避免 aggressive/conservative 被前端默认 30% 覆盖。
            maxPositionRatio: val.maxPositionRatio,
          })
        )
        hydrateRuleStateFromConfig(form)
      } else {
        Object.assign(form, normalizeStrategyConfig({ ...defaultConfig }))
        rulePreset.value = 'balanced_auto'
        enabledRules.value = [...DEFAULT_ENABLED_RULES]
      }
      applyStylePreset(form.tradingStyle)
      syncRuleConfigToForm()
      Object.assign(form, normalizeStrategyConfig({ ...form } as StrategyConfig))
    } finally {
      await nextTick()
      syncingFromProps = false
    }
  },
  { immediate: true }
)

watch(
  () => form.tradingStyle,
  (style) => {
    if (syncingFromProps) return
    applyStylePreset(style)
    applyLeveragePolicy(style)
  }
)

watch(
  () => form.decisionMode,
  (mode) => {
    if (syncingFromProps) return
    if (mode === 'rule') {
      form.decisionLlmModelId = undefined
      form.executorLlmModelId = undefined
    }
    syncRuleConfigToForm()
  }
)

watch(
  () => form.marketMode,
  (mode) => {
    if (form.decisionMode !== 'rule') return
    if (mode === 'trend_only' && rulePreset.value === 'balanced_auto') {
      rulePreset.value = 'trend_rider'
      applyRulePreset('trend_rider')
    } else if (mode === 'range_only' && rulePreset.value === 'balanced_auto') {
      rulePreset.value = 'range_scalper'
      applyRulePreset('range_scalper')
    }
  }
)

watch(
  form,
  () => {
    if (syncingFromProps) return
    syncRuleConfigToForm()
    const next = getConfig()
    if (configsEqual(next, props.modelValue)) return
    emit('update:modelValue', next)
  },
  { deep: true }
)

watch(
  () => form.useNewsAnalysis,
  (on) => {
    if (syncingFromProps) return
    if (!on && !enableWebNewsForPlaybook.value) {
      form.newsIntelligenceAgentId = undefined
    }
  }
)

watch(
  () => form.useTechnicalAnalysis,
  (on) => {
    if (syncingFromProps) return
    if (!on) {
      form.technicalAnalysisTimeframe = undefined
      form.technicalAnalysisContextTimeframes = undefined
    }
  }
)

watch(
  () => form.technicalAnalysisTimeframe,
  (executionTf) => {
    const effectiveTf = executionTf || '15m'
    if (!form.technicalAnalysisContextTimeframes?.length) return
    form.technicalAnalysisContextTimeframes = form.technicalAnalysisContextTimeframes.filter(
      (tf) => tf !== effectiveTf
    )
  }
)

async function loadNewsAgents() {
  loadingNewsAgents.value = true
  try {
    const res = await newsIntelligenceApi.getList()
    newsAgents.value = res.list || []
  } catch {
    newsAgents.value = []
  } finally {
    loadingNewsAgents.value = false
  }
}

async function loadLlmModels() {
  loadingLlmModels.value = true
  try {
    const res = await modelManagementApi.getModels({ is_active: true })
    llmModels.value = res.items || []
  } catch {
    llmModels.value = []
  } finally {
    loadingLlmModels.value = false
  }
}

onMounted(() => {
  loadNewsAgents()
  loadLlmModels()
  loadWatchlistFavorites()
})

async function validate(): Promise<boolean> {
  if (!formRef.value) return false
  return new Promise((resolve) => {
    formRef.value!.validate((valid) => resolve(!!valid))
  })
}

function getConfig(): StrategyConfig {
  return normalizeStrategyConfig({ ...form } as StrategyConfig)
}

function resetConfig() {
  Object.assign(form, defaultConfig)
}

defineExpose({ validate, getConfig, resetConfig })
</script>

<style scoped>
.strategy-config-panel {
  padding: 0;
}

.config-form {
  max-width: 100%;
}

.config-section {
  margin-bottom: 28px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--color-border);
}

.config-section:last-child {
  border-bottom: none;
  margin-bottom: 0;
  padding-bottom: 0;
}

.section-title {
  margin: 0 0 20px;
  font-size: 15px;
  font-weight: 600;
  color: var(--color-text-primary);
  display: flex;
  align-items: center;
  gap: 8px;
}

.section-title::before {
  content: '';
  display: inline-block;
  width: 3px;
  height: 16px;
  background: var(--color-primary);
  border-radius: 2px;
}

.style-radio-group {
  display: flex;
  gap: 12px;
  width: 100%;
}

.style-radio-group :deep(.el-radio-button) {
  flex: 1;
}

.style-radio-group :deep(.el-radio-button__inner) {
  width: 100%;
  padding: 12px 16px;
  height: auto;
  border-radius: var(--radius-md) !important;
  border: 1px solid var(--color-border);
  background: var(--color-bg-elevated);
}

.style-radio-group :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) {
  background: rgba(var(--color-primary-rgb), 0.08) !important;
  border-color: var(--color-primary) !important;
  color: var(--color-primary) !important;
  box-shadow: none !important;
}

.style-radio-group :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) .style-name {
  color: var(--color-primary);
  font-weight: 700;
}

.style-radio-group :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) .style-desc {
  color: var(--color-text-secondary);
}

.style-option {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.style-name {
  font-size: 14px;
  font-weight: 600;
}

.style-desc {
  font-size: 12px;
  color: var(--color-text-muted);
  font-weight: 400;
}

/* 输入框带单位样式 */
.input-with-unit {
  display: flex;
  align-items: center;
  gap: 8px;
}

.input-with-unit .el-input-number {
  flex: 1;
}

.input-with-unit.compact .el-input-number {
  width: 120px;
  flex: none;
}

.input-unit {
  flex-shrink: 0;
  font-size: 13px;
  color: var(--color-text-muted);
  min-width: 40px;
}

/* 滑块行样式 */
.slider-row {
  display: flex;
  align-items: center;
  gap: 16px;
}

.config-slider {
  flex: 1;
}

.slider-value {
  flex-shrink: 0;
  min-width: 50px;
  text-align: right;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-primary);
}

/* 追踪止损行样式 */
.trailing-stop-row {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.trailing-label {
  font-size: 13px;
  color: var(--color-text-secondary);
}

/* 表单项样式 */
.config-form :deep(.el-form-item) {
  margin-bottom: 20px;
}

.config-form :deep(.el-form-item__label) {
  color: var(--color-text-secondary);
  font-weight: 500;
  padding-bottom: 8px;
}

.config-form :deep(.el-input-number) {
  width: 100%;
}

.config-form :deep(.el-input-number .el-input__inner) {
  text-align: left;
}

.config-form :deep(.el-input-number--small) {
  width: 100%;
}

.config-form :deep(.el-slider__runway) {
  background: var(--color-bg-elevated);
}

.field-hint {
  font-size: 12px;
  color: var(--color-text-muted);
  margin-top: 6px;
  line-height: 1.4;
}

.sniper-mode-banner {
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.08), rgba(59, 130, 246, 0.06));
  border: 1px solid rgba(16, 185, 129, 0.28);
  border-radius: 12px;
  padding: 16px 18px !important;
  margin-bottom: 20px !important;
}

.sniper-mode-banner__top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.sniper-mode-banner__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.expert-collapse {
  border: 1px solid var(--color-border);
  border-radius: 10px;
  overflow: hidden;
  margin-bottom: 12px;
}

.expert-collapse :deep(.el-collapse-item__header) {
  padding: 0 16px;
  background: var(--color-bg-elevated);
  font-weight: 600;
}

.expert-collapse :deep(.el-collapse-item__content) {
  padding: 16px;
}

.expert-collapse-title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.fixed-mode-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px 16px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(var(--color-primary-rgb), 0.22);
  background: rgba(var(--color-primary-rgb), 0.06);
}

.fixed-mode-card__title {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.fixed-mode-card__desc {
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

/* —— 决策分析来源：双栏卡片 —— */
.analysis-section {
  padding-top: 4px;
}

.analysis-section__head {
  margin-bottom: 18px;
}

.analysis-section__title {
  margin-bottom: 6px;
}

.analysis-section__kicker {
  margin: 0;
  max-width: 920px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--color-text-muted);
  font-weight: 400;
}

.analysis-panels-row {
  align-items: stretch;
}

.analysis-panels-row :deep(.el-col) {
  display: flex;
}

.analysis-panel {
  flex: 1;
  display: flex;
  flex-direction: column;
  width: 100%;
  min-height: 100%;
  padding: 16px 18px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: var(--color-bg-elevated);
  box-sizing: border-box;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    background 0.2s ease;
}

.analysis-panel--on {
  border-color: rgba(var(--color-primary-rgb), 0.35);
  box-shadow: 0 0 0 1px rgba(var(--color-primary-rgb), 0.1);
  background: rgba(var(--color-primary-rgb), 0.05);
}

.analysis-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 0;
}

.analysis-panel__checkbox {
  font-weight: 600;
  font-size: 14px;
  color: var(--color-text-primary);
}

.analysis-panel__checkbox :deep(.el-checkbox__label) {
  font-weight: 600;
}

.analysis-panel__tag {
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.02em;
  color: var(--color-text-muted);
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--color-primary-ghost);
  border: 1px solid var(--color-border);
}

.analysis-panel__body {
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--color-border);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.analysis-field {
  margin-bottom: 14px !important;
}

.analysis-field:last-child {
  margin-bottom: 0 !important;
}

.analysis-field :deep(.el-form-item__label) {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  padding-bottom: 6px;
  line-height: 1.3;
}

.analysis-panel__control {
  width: 100%;
}

.analysis-num-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.analysis-input-num {
  flex-shrink: 0;
}

/* 覆盖表单内「数字输入 100% 宽」规则，本条数控件保持固定宽度 */
.analysis-num-row :deep(.el-input-number) {
  width: 132px !important;
  max-width: 132px;
}

.analysis-num-suffix {
  font-size: 13px;
  color: var(--color-text-muted);
  user-select: none;
}

.analysis-hint {
  margin: 8px 0 0;
  padding: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--color-text-muted);
  max-width: 100%;
}

.analysis-panel__placeholder {
  margin: 10px 0 0;
  padding: 10px 0 2px;
  font-size: 12px;
  line-height: 1.45;
  color: var(--color-text-muted);
  text-align: center;
  opacity: 0.85;
}

.analysis-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 14px 12px;
  font-size: 13px;
  color: var(--color-text-secondary);
}

.analysis-empty__link {
  color: var(--color-primary);
  text-decoration: none;
  font-size: 12px;
}

.analysis-empty__link:hover {
  text-decoration: underline;
}

/* ========== 决策模式 ========== */
.decision-llm-select {
  width: 100%;
}

.model-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
}

.model-option__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.empty-tip {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 8px 12px;
  font-size: 13px;
  color: var(--color-text-muted);
}

.config-link {
  border: none;
  background: none;
  padding: 0;
  color: var(--color-primary);
  font-size: 13px;
  cursor: pointer;
}

.config-link:hover {
  text-decoration: underline;
}

.decision-mode-section .section-kicker {
  margin: 0 0 16px;
  font-size: 12px;
  color: var(--color-text-muted);
  line-height: 1.5;
}

.decision-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  width: 100%;
}

.decision-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 14px 16px;
  text-align: left;
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  cursor: pointer;
  transition: all var(--transition-fast);
}

.decision-card:hover {
  border-color: var(--color-primary);
}

.decision-card--active {
  background: var(--color-primary-ghost);
  border-color: var(--color-primary);
  box-shadow: inset 0 0 0 1px var(--color-primary);
}

.decision-card__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.decision-card__desc {
  font-size: 12px;
  line-height: 1.45;
  color: var(--color-text-muted);
}

.decision-preset-select {
  width: 100%;
  max-width: 360px;
}

.preset-option {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 2px 0;
}

.preset-option__name {
  font-size: 13px;
  font-weight: 600;
}

.preset-option__desc {
  font-size: 12px;
  color: var(--color-text-muted);
}

.rule-checkbox-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 16px;
  width: 100%;
}

.rule-checkbox-item {
  display: flex;
  align-items: flex-start;
  height: auto;
  margin-right: 0;
  white-space: normal;
}

.rule-checkbox-item :deep(.el-checkbox__label) {
  display: flex;
  flex-direction: column;
  gap: 2px;
  line-height: 1.4;
  white-space: normal;
}

.rule-checkbox__name {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.rule-checkbox__desc {
  font-size: 12px;
  color: var(--color-text-muted);
}

@media (max-width: 768px) {
  .decision-options,
  .rule-checkbox-grid {
    grid-template-columns: 1fr;
  }
}

.empty-tip {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 12px;
  gap: 8px;
  font-size: 13px;
  color: var(--color-text-secondary);
}

.config-link {
  color: var(--color-primary);
  text-decoration: none;
  font-size: 12px;
}

.config-link:hover {
  text-decoration: underline;
}

.target-profit-row {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.target-profit-type {
  width: 100%;
  display: flex;
  gap: 8px;
}

.target-profit-type :deep(.el-radio-button) {
  flex: 1;
}

.advanced-collapse {
  margin-bottom: 20px;
  border: none;
}

.advanced-collapse :deep(.el-collapse-item__header) {
  border: none;
  height: auto;
  padding: 12px 0;
  color: var(--color-text-secondary);
  font-size: 14px;
}

.advanced-collapse :deep(.el-collapse-item__wrap) {
  border: none;
}

.advanced-collapse :deep(.el-collapse-item__content) {
  padding: 0 0 16px;
}

.collapse-title {
  font-weight: 600;
  color: var(--color-text-primary);
  margin-right: 8px;
}

.collapse-desc {
  font-size: 12px;
  color: var(--color-text-muted);
  font-weight: 400;
}

.section-head-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 4px;
}

.section-head-row .section-title {
  margin-bottom: 0;
}

.section-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(56, 189, 248, 0.14);
  color: var(--color-primary);
}

.section-badge--danger {
  background: rgba(239, 68, 68, 0.14);
  color: #f87171;
}

.mode-picker-item {
  margin-bottom: 0;
}

.advanced-section {
  padding-top: 8px;
  padding-bottom: 8px;
}

.cio-advanced-collapse {
  border: none;
  background: transparent;
}

.cio-advanced-collapse :deep(.el-collapse-item__header) {
  background: transparent;
  border-bottom: none;
  color: var(--color-text-secondary);
  font-size: 13px;
  font-weight: 500;
}

.cio-advanced-collapse :deep(.el-collapse-item__wrap) {
  background: transparent;
  border-bottom: none;
}

.cio-advanced-collapse :deep(.el-collapse-item__content) {
  padding-top: 12px;
  padding-bottom: 4px;
}

.advanced-title {
  color: var(--color-text-secondary);
}

.compact-radio-group {
  display: inline-flex;
  flex-wrap: nowrap;
}

.compact-radio-group :deep(.el-radio-button__inner) {
  white-space: nowrap;
}

.kill-switch-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.tactical-schedule-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
}

.fixed-times-editor,
.interval-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.time-tags-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.time-add-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

/* 行布局间距 */
.config-form :deep(.el-row) {
  margin-bottom: 0;
}

.config-form :deep(.el-col) {
  margin-bottom: 0;
}

@media (max-width: 991px) {
  .analysis-panels-row :deep(.el-col:not(:last-child)) {
    margin-bottom: 16px;
  }
}

@media (max-width: 992px) {
  .config-form :deep(.el-row) {
    row-gap: 4px;
  }

  .style-radio-group {
    flex-direction: column;
    gap: 10px;
  }

  .style-radio-group :deep(.el-radio-button) {
    flex: none;
    width: 100%;
  }

  .style-radio-group :deep(.el-radio-button__inner) {
    justify-content: center;
  }
}
</style>
