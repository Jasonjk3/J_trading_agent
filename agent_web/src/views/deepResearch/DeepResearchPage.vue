<template>
  <div class="deep-research-page">
    <!-- 顶部发起研判控制面板 -->
    <section class="launcher-card">
      <div class="launcher-head">
        <div>
          <div class="title-row">
            <h2 class="page-title">深度研判</h2>
            <span v-if="isMockMode" class="mock-pill">Mock 演示预览</span>
          </div>
          <p class="page-desc">
            多周期 K 线共振 · 衍生品资金情绪 · 消息面联动 · 多空情景推演
          </p>
        </div>

        <div class="head-right-ops">
          <el-button :icon="Clock" @click="historyDrawerVisible = true">
            历史研报 ({{ historyList.length }})
          </el-button>
        </div>
      </div>

      <div class="launcher-form-row">
        <el-select
          v-model="form.symbol"
          filterable
          allow-create
          default-first-option
          placeholder="选择或输入交易对"
          style="width: 200px"
        >
          <el-option v-for="sym in quickSymbols" :key="sym" :label="sym" :value="sym" />
        </el-select>

        <el-radio-group v-model="form.mode">
          <el-radio-button label="deep">深度多空对抗</el-radio-button>
          <el-radio-button label="standard">标准综合</el-radio-button>
        </el-radio-group>

        <el-select
          v-model="form.llmModelId"
          placeholder="选择分析模型"
          clearable
          filterable
          style="width: 210px"
        >
          <el-option
            v-for="m in llmModels"
            :key="m.id"
            :label="m.is_default ? `${m.name || m.model_id}（默认）` : (m.name || m.model_id)"
            :value="m.id"
          >
            <div class="opt-row">
              <span>{{ m.name || m.model_id }}</span>
              <span class="opt-sub">{{ m.is_default ? '默认' : m.provider }}</span>
            </div>
          </el-option>
        </el-select>

        <el-button link type="primary" @click="showAdvanced = !showAdvanced">
          {{ showAdvanced ? '收起高级选项' : '+ 消息面 / 补充事件' }}
        </el-button>

        <el-button
          type="primary"
          :icon="MagicStick"
          :loading="running"
          class="launch-btn"
          @click="handleLaunchResearch"
        >
          {{ running ? '推演中...' : '发起深度研判' }}
        </el-button>
      </div>

      <!-- 展开区：关联本地消息面任务 + 手动补充突发事件 -->
      <div v-if="showAdvanced" class="advanced-panel">
        <div class="adv-field">
          <label class="adv-label">关联本地「消息面分析」任务（留空默认自动匹配全部）</label>
          <el-select
            v-model="form.newsAgentIds"
            multiple
            collapse-tags
            collapse-tags-tooltip
            clearable
            placeholder="自动聚合全部消息面采集任务"
            style="width: 100%"
          >
            <el-option v-for="ag in newsAgents" :key="ag.id" :label="ag.name" :value="ag.id">
              <div class="opt-row">
                <span>{{ ag.name }}</span>
                <span class="opt-sub">{{ ag.status === 'running' ? '采集中' : '已停止' }}</span>
              </div>
            </el-option>
          </el-select>
        </div>

        <div class="adv-field">
          <label class="adv-label">手动补充突发新闻 / 关注点（可选）</label>
          <el-input
            v-model="form.customContext"
            type="textarea"
            :rows="2"
            maxlength="1000"
            placeholder="例如：今晚 20:30 公布美国 CPI 数据；或粘贴刚看到的突发快讯..."
          />
        </div>
      </div>

      <!-- 实时多阶段推理进度条 -->
      <div v-if="running" class="pipeline-progress-box">
        <div class="progress-head">
          <span class="progress-step-text">{{ progressStep }}</span>
          <span class="progress-pct">{{ progressPercent }}%</span>
        </div>
        <el-progress :percentage="progressPercent" :stroke-width="7" :show-text="false" color="#2563EB" />
      </div>
    </section>

    <!-- 近期研报快捷切换条 -->
    <div v-if="historyList.length" class="recent-strip">
      <span class="recent-label">近期研报：</span>
      <button
        v-for="item in historyList.slice(0, 6)"
        :key="item.id"
        type="button"
        class="recent-pill"
        :class="{ 'is-active': activeReport?.id === item.id }"
        @click="selectReport(item.id)"
      >
        <span class="rp-sym">{{ item.symbol }}</span>
        <span v-if="item.status === 'failed'" class="rp-bias is-bear">生成失败</span>
        <span v-else-if="item.status === 'running' || item.status === 'pending'" class="rp-bias is-neutral">推演中</span>
        <span v-else class="rp-bias" :class="biasClass(item.overallBias)">{{ biasLabel(item.overallBias) }}</span>
        <span class="rp-time">{{ formatShortDate(item.createdAt) }}</span>
      </button>
    </div>

    <!-- ==================== 研报主体展示区 ==================== -->
    <template v-if="activeReport">
      <!-- 1. 精简核心总览卡（数字优先、一句结论） -->
      <section class="hero-card">
        <div class="hero-top">
          <div class="hero-identity">
            <div class="hero-title-line">
              <h3 class="hero-symbol">{{ activeReport.symbol }}</h3>
              <span class="meta-chip">{{ activeReport.instType }}</span>
              <span class="meta-chip is-mode">
                {{ activeReport.mode === 'deep' ? '多空对抗' : '标准综合' }}
              </span>
              <span class="hero-time">{{ activeReport.llmModelName }} · {{ formatDateTime(activeReport.createdAt) }}</span>
            </div>

            <div class="hero-price-row">
              <span class="price-main">{{ formatPrice(activeReport.priceAtAnalysis) }}</span>
              <span class="price-chg" :class="activeReport.change24hPct >= 0 ? 'is-bull' : 'is-bear'">
                24h {{ activeReport.change24hPct >= 0 ? '+' : '' }}{{ activeReport.change24hPct.toFixed(2) }}%
              </span>
              <span
                v-if="priceDriftPct !== null"
                class="drift-badge"
                :class="priceDriftPct >= 0 ? 'is-bull' : 'is-bear'"
              >
                现价复验 {{ formatPrice(activeReport.currentPrice) }}
                ({{ priceDriftPct >= 0 ? '+' : '' }}{{ priceDriftPct.toFixed(2) }}%)
              </span>
            </div>
          </div>

          <div class="hero-verdict">
            <div class="verdict-pill" :class="biasClass(activeReport.overallBias)">
              <span class="v-label">综合评级</span>
              <strong class="v-val">{{ biasLabel(activeReport.overallBias) }}</strong>
            </div>

            <div class="confidence-box">
              <div class="conf-row">
                <span class="c-label">置信度</span>
                <strong class="c-val">{{ activeReport.confidence }}%</strong>
              </div>
              <el-progress
                :percentage="activeReport.confidence"
                :stroke-width="6"
                :show-text="false"
                :color="biasColor(activeReport.overallBias)"
              />
            </div>

            <div class="hero-ops">
              <el-button size="small" :icon="CopyDocument" @click="handleCopyMarkdown">复制</el-button>
              <el-button size="small" :icon="Download" @click="handleExportMarkdown">导出 MD</el-button>
            </div>
          </div>
        </div>

        <!-- 关键数字 KPI 条（替代大段文字） -->
        <div class="key-strip">
          <div class="key-cell">
            <span class="kc-label">短期 · 中期 · 宏观</span>
            <div class="kc-horizons">
              <span
                v-for="h in activeReport.structured.horizons"
                :key="h.horizon"
                class="mini-h-tag"
                :class="biasClass(h.bias)"
              >
                {{ h.horizon === 'short' ? '短' : h.horizon === 'medium' ? '中' : '宏' }}·{{ shortBiasLabel(h.bias) }}
              </span>
            </div>
          </div>
          <div class="key-cell">
            <span class="kc-label">强阻力位</span>
            <strong class="kc-val is-bear">{{ formatPrice(activeReport.structured.keyLevels.strongResistance[0] || 0) }}</strong>
          </div>
          <div class="key-cell">
            <span class="kc-label">多空分水岭</span>
            <strong class="kc-val is-pivot">{{ formatPrice(activeReport.structured.keyLevels.pivotPrice) }}</strong>
          </div>
          <div class="key-cell">
            <span class="kc-label">强支撑位</span>
            <strong class="kc-val is-bull">{{ formatPrice(activeReport.structured.keyLevels.strongSupport[0] || 0) }}</strong>
          </div>
          <div class="key-cell">
            <span class="kc-label">结构失效位</span>
            <strong class="kc-val is-warn">
              {{ activeReport.structured.keyLevels.invalidationPrice ? formatPrice(activeReport.structured.keyLevels.invalidationPrice) : '-' }}
            </strong>
          </div>
        </div>

        <p class="executive-summary">{{ activeReport.structured.executiveSummary }}</p>
      </section>

      <!-- 2. 多周期 K 线关键位叠加图（左）+ 共振与资金情绪（右） -->
      <div class="visual-split">
        <ResearchKlineOverlayChart
          v-model:active-timeframe="activeTimeframe"
          :symbol="activeReport.symbol"
          :kline-series="activeReport.klineSeries"
          :key-levels="activeReport.structured.keyLevels"
        />
        <MultiTimeframeMatrix
          :timeframes="activeReport.timeframes"
          :active-timeframe="activeTimeframe"
          :derivatives="activeReport.derivatives"
          @select-timeframe="(tf) => (activeTimeframe = tf)"
        />
      </div>

      <!-- 3. 下半区：清爽聚焦 Tab（告别长文字瀑布流） -->
      <section class="analysis-tabs-card">
        <div class="tabs-header-bar">
          <el-tabs v-model="activeDetailTab" class="detail-tabs">
            <el-tab-pane label="情景推演 & 多空天平" name="scenarios" />
            <el-tab-pane :label="`消息面与宏观 (${activeReport.newsItems.length})`" name="news" />
            <el-tab-pane label="完整研报 & 执行清单" name="report" />
          </el-tabs>

          <div v-if="activeDetailTab === 'scenarios'" class="tab-right-ctl">
            <el-button link size="small" @click="toggleAllDetails">
              {{ allExpanded ? '收起全部说明' : '展开全部说明' }}
            </el-button>
          </div>
        </div>

        <!-- ==================== Tab A：情景推演 & 多空天平 ==================== -->
        <div v-if="activeDetailTab === 'scenarios'" class="tab-pane-body">
          <!-- 视觉锚点 1：三情景概率堆叠条 + 极简数字情景卡 -->
          <div class="block-section">
            <div class="block-head">
              <div class="bh-left">
                <h4>走势情景概率分布</h4>
                <el-radio-group v-model="activeHorizon" size="small">
                  <el-radio-button label="short">短期 24~72h</el-radio-button>
                  <el-radio-button label="medium">中期 1~2周</el-radio-button>
                  <el-radio-button label="macro">宏观 1~3月</el-radio-button>
                </el-radio-group>
              </div>
              <span v-if="currentHorizonDetail" class="horizon-one-line">
                <span class="dot-badge" :class="biasClass(currentHorizonDetail.bias)" />
                {{ currentHorizonDetail.headline }}
              </span>
            </div>

            <!-- 概率堆叠彩条 -->
            <div class="prob-stacked-bar">
              <div
                v-for="sc in activeReport.structured.scenarios"
                :key="`bar-${sc.key}`"
                class="prob-seg"
                :class="`is-${sc.key}`"
                :style="{ width: `${sc.probability}%` }"
              >
                <span>{{ scenarioShortName(sc.key) }} {{ sc.probability }}%</span>
              </div>
            </div>

            <!-- 三张精简数字卡片（文字默认折叠） -->
            <div class="scenario-grid">
              <article
                v-for="sc in activeReport.structured.scenarios"
                :key="sc.key"
                class="scenario-card"
                :class="[`is-${sc.key}`, { 'is-expanded': expandedScenarios.has(sc.key) }]"
                @click="toggleScenario(sc.key)"
              >
                <div class="sc-top">
                  <span class="sc-tag" :class="`is-${sc.key}`">{{ scenarioShortName(sc.key) }}</span>
                  <strong class="sc-prob">{{ sc.probability }}%</strong>
                </div>

                <div class="sc-target-hero">
                  <span class="sc-target-label">目标区间</span>
                  <strong class="sc-target-num">{{ sc.targetRange }}</strong>
                </div>

                <div class="sc-kv-compact">
                  <div class="kv-line">
                    <span class="kv-k">触发</span>
                    <span class="kv-v">{{ sc.triggerCondition }}</span>
                  </div>
                  <div class="kv-line">
                    <span class="kv-k">失效</span>
                    <span class="kv-v is-inv">{{ sc.invalidation }}</span>
                  </div>
                </div>

                <p v-if="expandedScenarios.has(sc.key)" class="sc-path-detail">
                  {{ sc.pathDescription }}
                </p>
                <div class="sc-expand-hint">
                  {{ expandedScenarios.has(sc.key) ? '收起路径推演' : '展开路径推演' }}
                </div>
              </article>
            </div>
          </div>

          <!-- 视觉锚点 2：多空力量天平 + 精简折叠要点 -->
          <div class="block-section">
            <div class="block-head">
              <div class="bh-left">
                <h4>多空论点对抗</h4>
                <span class="scale-summary">
                  <em class="is-bull">多头权重 {{ bullSharePct }}%</em>
                  <span class="sep">vs</span>
                  <em class="is-bear">空头权重 {{ 100 - bullSharePct }}%</em>
                </span>
              </div>
              <span class="click-tip">点击任意要点展开详细证据</span>
            </div>

            <!-- 多空权重天平条 -->
            <div class="balance-bar">
              <div class="bal-bull" :style="{ width: `${bullSharePct}%` }" />
              <div class="bal-bear" :style="{ width: `${100 - bullSharePct}%` }" />
            </div>

            <div class="debate-two-col">
              <!-- 看多列表 -->
              <div class="debate-col">
                <div class="col-label is-bull">
                  看多核心依据 ({{ activeReport.structured.bullArguments.length }})
                </div>
                <div
                  v-for="(arg, idx) in activeReport.structured.bullArguments"
                  :key="`bull-${idx}`"
                  class="compact-arg"
                  :class="{ 'is-open': expandedArgs.has(`bull-${idx}`) }"
                  @click="toggleArg(`bull-${idx}`)"
                >
                  <div class="ca-row">
                    <span class="ca-dot is-bull" />
                    <span class="ca-title">{{ arg.title }}</span>
                    <span class="dim-pill">{{ dimensionLabel(arg.dimension) }}</span>
                    <span class="ca-arrow">{{ expandedArgs.has(`bull-${idx}`) ? '−' : '+' }}</span>
                  </div>
                  <p v-if="expandedArgs.has(`bull-${idx}`)" class="ca-detail">
                    {{ arg.detail }}
                  </p>
                </div>
              </div>

              <!-- 看空列表 -->
              <div class="debate-col">
                <div class="col-label is-bear">
                  看空核心风险 ({{ activeReport.structured.bearArguments.length }})
                </div>
                <div
                  v-for="(arg, idx) in activeReport.structured.bearArguments"
                  :key="`bear-${idx}`"
                  class="compact-arg"
                  :class="{ 'is-open': expandedArgs.has(`bear-${idx}`) }"
                  @click="toggleArg(`bear-${idx}`)"
                >
                  <div class="ca-row">
                    <span class="ca-dot is-bear" />
                    <span class="ca-title">{{ arg.title }}</span>
                    <span class="dim-pill">{{ dimensionLabel(arg.dimension) }}</span>
                    <span class="ca-arrow">{{ expandedArgs.has(`bear-${idx}`) ? '−' : '+' }}</span>
                  </div>
                  <p v-if="expandedArgs.has(`bear-${idx}`)" class="ca-detail">
                    {{ arg.detail }}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- ==================== Tab B：消息面与宏观溯源 ==================== -->
        <div v-else-if="activeDetailTab === 'news'" class="tab-pane-body">
          <div v-if="activeReport.newsItems.length" class="news-compact-list">
            <article
              v-for="news in activeReport.newsItems"
              :key="news.id"
              class="news-row"
              :class="{
                'is-user-note': news.category === 'user_note',
                'is-open': expandedNews.has(news.id),
              }"
              @click="toggleNews(news.id)"
            >
              <div class="nr-main">
                <span class="impact-pill" :class="`is-${news.impact}`">
                  {{ news.impact === 'bullish' ? '利好' : news.impact === 'bearish' ? '利空' : '中性' }}
                </span>
                <span class="cat-pill">{{ newsCategoryLabel(news.category) }}</span>
                <strong class="nr-title">{{ news.title }}</strong>
                <span class="nr-meta">{{ news.sourceName }} · {{ formatDateTime(news.publishedAt) }}</span>
                <span class="ca-arrow">{{ expandedNews.has(news.id) ? '−' : '+' }}</span>
              </div>
              <div v-if="expandedNews.has(news.id)" class="nr-expand">
                <p class="nr-summary">{{ news.summary }}</p>
                <p class="nr-impact"><strong>研判解读：</strong>{{ news.impactNote }}</p>
              </div>
            </article>
          </div>
          <el-empty v-else description="本次研判未匹配到相关消息面资讯" :image-size="60" />
        </div>

        <!-- ==================== Tab C：完整研报 & 执行清单 ==================== -->
        <div v-else class="tab-pane-body">
          <div class="report-split">
            <div class="report-md-box">
              <AssistantMarkdown :content="activeReport.reportMd" />
            </div>

            <div class="checklist-side">
              <div class="side-mini-card">
                <h5>关键执行检查清单</h5>
                <ul class="check-list">
                  <li v-for="(item, idx) in activeReport.structured.actionableChecklist" :key="idx">
                    {{ item }}
                  </li>
                </ul>
              </div>

              <div class="side-mini-card is-risk">
                <h5 class="is-risk-title">核心风险警示</h5>
                <ul class="risk-list">
                  <li v-for="(warn, idx) in activeReport.structured.riskWarnings" :key="idx">
                    {{ warn }}
                  </li>
                </ul>
              </div>
            </div>
          </div>
        </div>
      </section>
    </template>

    <section v-else-if="!running" class="empty-research-card">
      <el-empty
        description="暂无深度研判报告，请在上方选择交易对与模型后点击「发起深度研判」"
        :image-size="76"
      />
    </section>

    <!-- 历史研报抽屉 -->
    <el-drawer v-model="historyDrawerVisible" title="历史深度研报" size="460px">
      <div class="history-drawer-body">
        <el-input
          v-model="historyKeyword"
          placeholder="按交易对搜索历史研报"
          clearable
          style="margin-bottom: 12px"
        />
        <div v-if="filteredHistory.length" class="history-list">
          <div
            v-for="item in filteredHistory"
            :key="item.id"
            class="history-row"
            :class="{ 'is-active': activeReport?.id === item.id }"
            @click="selectReport(item.id, true)"
          >
            <div class="hr-top">
              <div class="hr-left">
                <strong class="hr-sym">{{ item.symbol }}</strong>
                <span v-if="item.status === 'failed'" class="bias-pill is-bear">
                  生成失败
                </span>
                <span v-else-if="item.status === 'running' || item.status === 'pending'" class="bias-pill is-neutral">
                  推演中...
                </span>
                <span v-else class="bias-pill" :class="biasClass(item.overallBias)">
                  {{ biasLabel(item.overallBias) }} · {{ item.confidence }}%
                </span>
              </div>
              <el-button link type="danger" size="small" @click.stop="handleDeleteReport(item.id)">
                删除
              </el-button>
            </div>
            <p class="hr-summary">
              {{ item.status === 'failed' ? (item.errorMessage || '该条研报执行失败，可删除后重新发起') : item.executiveSummary }}
            </p>
            <div class="hr-meta">
              <span v-if="item.priceAtAnalysis > 0">基准价 {{ formatPrice(item.priceAtAnalysis) }}</span>
              <span>{{ item.llmModelName }}</span>
              <span>{{ formatDateTime(item.createdAt) }}</span>
            </div>
          </div>
        </div>
        <el-empty v-else description="暂无匹配的历史研报" />
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Clock, CopyDocument, Download, MagicStick } from '@element-plus/icons-vue'
import AssistantMarkdown from '@/components/AssistantMarkdown.vue'
import ResearchKlineOverlayChart from './components/ResearchKlineOverlayChart.vue'
import MultiTimeframeMatrix from './components/MultiTimeframeMatrix.vue'
import {
  USE_DEEP_RESEARCH_MOCK,
  deepResearchApi,
  type DeepResearchListItem,
  type DeepResearchReport,
  type ResearchBias,
  type ResearchMode,
  type ResearchTimeframe,
} from '@/api/deepResearch'
import { mockRunDeepResearchPipeline } from '@/mocks/deepResearchMock'
import { modelManagementApi, type ModelItem } from '@/api/modelManagement'
import { newsIntelligenceApi, type NewsIntelligenceAgentListItem } from '@/api/newsIntelligence'
import { marketApi } from '@/api/market'
import { US_STOCK_SWAP_INST_IDS } from '@/constants/symbols'

const route = useRoute()
const isMockMode = USE_DEEP_RESEARCH_MOCK
const MODEL_STORAGE_KEY = 'deep_research_llm_model_id'

const baseQuickSymbols = [
  'BTC-USDT-SWAP',
  'ETH-USDT-SWAP',
  'SOL-USDT-SWAP',
  'BNB-USDT-SWAP',
  'DOGE-USDT-SWAP',
  'BTC-USDT',
  'ETH-USDT',
  // 美股 USDT 永续
  ...US_STOCK_SWAP_INST_IDS,
]
const favoriteSymbols = ref<string[]>([])
const quickSymbols = computed(() => Array.from(new Set([...favoriteSymbols.value, ...baseQuickSymbols])))

const showAdvanced = ref(false)
const running = ref(false)
const progressStep = ref('')
const progressPercent = ref(0)
let disposed = false

const historyDrawerVisible = ref(false)
const historyKeyword = ref('')
const historyList = ref<DeepResearchListItem[]>([])
const activeReport = ref<DeepResearchReport | null>(null)
const activeTimeframe = ref<ResearchTimeframe>('4h')
const activeHorizon = ref<'short' | 'medium' | 'macro'>('short')
const activeDetailTab = ref<'scenarios' | 'news' | 'report'>('scenarios')

// 渐进披露展开集合（默认收起长文本，按需点击展开）
const expandedArgs = ref<Set<string>>(new Set())
const expandedScenarios = ref<Set<string>>(new Set())
const expandedNews = ref<Set<string>>(new Set())

const llmModels = ref<ModelItem[]>([])
const newsAgents = ref<NewsIntelligenceAgentListItem[]>([])

const form = reactive({
  symbol: typeof route.query.symbol === 'string' && route.query.symbol.trim() ? route.query.symbol.trim() : 'BTC-USDT-SWAP',
  mode: 'deep' as ResearchMode,
  llmModelId: null as number | null,
  newsAgentIds: [] as string[],
  customContext: '',
})

const filteredHistory = computed(() => {
  const kw = historyKeyword.value.trim().toUpperCase()
  if (!kw) return historyList.value
  return historyList.value.filter((i) => i.symbol.toUpperCase().includes(kw))
})

const currentHorizonDetail = computed(() => {
  const horizons = activeReport.value?.structured.horizons || []
  return horizons.find((h) => h.horizon === activeHorizon.value) || horizons[0] || null
})

const priceDriftPct = computed<number | null>(() => {
  if (!activeReport.value) return null
  const base = activeReport.value.priceAtAnalysis
  const cur = activeReport.value.currentPrice
  if (!base || base <= 0 || base === cur) return null
  return ((cur - base) / base) * 100
})

/** 按多空论据权重计算多空天平百分比 */
const bullSharePct = computed(() => {
  if (!activeReport.value) return 50
  const score = (items: Array<{ weight: string }>) =>
    items.reduce((sum, i) => sum + (i.weight === 'high' ? 2 : 1), 0)
  const b = score(activeReport.value.structured.bullArguments)
  const s = score(activeReport.value.structured.bearArguments)
  if (b + s === 0) return 50
  return Math.round((b / (b + s)) * 100)
})

const allExpanded = computed(() => {
  if (!activeReport.value) return false
  const totalArgs =
    activeReport.value.structured.bullArguments.length +
    activeReport.value.structured.bearArguments.length
  return (
    expandedArgs.value.size >= totalArgs &&
    expandedScenarios.value.size >= activeReport.value.structured.scenarios.length
  )
})

function toggleAllDetails() {
  if (!activeReport.value) return
  if (allExpanded.value) {
    expandedArgs.value = new Set()
    expandedScenarios.value = new Set()
  } else {
    const nextArgs = new Set<string>()
    activeReport.value.structured.bullArguments.forEach((_, idx) => nextArgs.add(`bull-${idx}`))
    activeReport.value.structured.bearArguments.forEach((_, idx) => nextArgs.add(`bear-${idx}`))
    expandedArgs.value = nextArgs
    expandedScenarios.value = new Set(activeReport.value.structured.scenarios.map((s) => s.key))
  }
}

function toggleArg(key: string) {
  const next = new Set(expandedArgs.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedArgs.value = next
}

function toggleScenario(key: string) {
  const next = new Set(expandedScenarios.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedScenarios.value = next
}

function toggleNews(id: string) {
  const next = new Set(expandedNews.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedNews.value = next
}

function resetExpandStates() {
  expandedArgs.value = new Set()
  expandedScenarios.value = new Set()
  expandedNews.value = new Set()
}

async function loadHistoryAndDefault() {
  try {
    const res = await deepResearchApi.list()
    historyList.value = res.list || []
    if (historyList.value.length && !activeReport.value) {
      const firstCompleted = historyList.value.find((item) => item.status === 'completed')
      if (firstCompleted) {
        await selectReport(firstCompleted.id)
      }
    }
  } catch {
    historyList.value = []
  }
}

async function selectReport(id: string, closeDrawer = false) {
  try {
    const detail = await deepResearchApi.getDetail(id)
    if (detail.status === 'failed') {
      ElMessage.warning(detail.errorMessage || '该条深度研报执行失败，无完整报告可展示')
      return
    }
    if (detail.status === 'pending' || detail.status === 'running') {
      ElMessage.info(detail.progressStep || '该条深度研报仍在推演中，请稍候')
      return
    }
    activeReport.value = detail
    activeTimeframe.value = '4h'
    activeHorizon.value = 'short'
    resetExpandStates()
    if (closeDrawer) {
      historyDrawerVisible.value = false
    }
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载研报详情失败')
  }
}

async function loadModels() {
  try {
    const res = await modelManagementApi.getModels({ is_active: true })
    const list = (res.items || []).filter((m) => m.is_active)
    llmModels.value = list
    const cached = Number(localStorage.getItem(MODEL_STORAGE_KEY) || 0)
    if (cached && list.some((m) => m.id === cached)) {
      form.llmModelId = cached
    } else {
      const def = list.find((m) => m.is_default) || list[0]
      form.llmModelId = def ? def.id : null
    }
  } catch {
    llmModels.value = []
  }
}

async function loadNewsAgents() {
  try {
    const res = await newsIntelligenceApi.getList()
    newsAgents.value = res.list || []
  } catch {
    newsAgents.value = []
  }
}

watch(
  () => form.llmModelId,
  (val) => {
    if (val) localStorage.setItem(MODEL_STORAGE_KEY, String(val))
    else localStorage.removeItem(MODEL_STORAGE_KEY)
  }
)

async function handleLaunchResearch() {
  const sym = form.symbol.trim().toUpperCase()
  if (!sym) {
    ElMessage.warning('请选择或输入要研判的交易对')
    return
  }

  const chosenModel = llmModels.value.find((m) => m.id === form.llmModelId)
  const modelName = chosenModel ? chosenModel.name || chosenModel.model_id : '默认模型'

  running.value = true
  progressPercent.value = 8
  progressStep.value = '正在初始化多维深度研判流水线...'

  try {
    let report: DeepResearchReport
    if (USE_DEEP_RESEARCH_MOCK) {
      report = await mockRunDeepResearchPipeline(
        {
          symbol: sym,
          mode: form.mode,
          llmModelId: form.llmModelId,
          llmModelName: `${modelName}（Mock 演示）`,
          newsAgentIds: form.newsAgentIds,
          customContext: form.customContext.trim() || null,
        },
        (step, pct) => {
          progressStep.value = step
          progressPercent.value = pct
        }
      )
    } else {
      report = await deepResearchApi.create({
        symbol: sym,
        mode: form.mode,
        llmModelId: form.llmModelId,
        llmModelName: modelName,
        newsAgentIds: form.newsAgentIds,
        customContext: form.customContext.trim() || null,
        asyncRun: true,
      })

      // 异步后台推演：轮询真实阶段进度直至完成或失败
      const maxPollCount = 150
      let pollCount = 0
      while (!disposed && (report.status === 'pending' || report.status === 'running')) {
        progressStep.value = report.progressStep || '深度研判多智能体推演中...'
        progressPercent.value = Math.max(progressPercent.value, report.progressPercent || 12)
        if (pollCount >= maxPollCount) {
          throw new Error('深度研判耗时较长，请稍后在「历史研报」中查看结果')
        }
        await new Promise((resolve) => setTimeout(resolve, 1200))
        if (disposed) return
        pollCount += 1
        report = await deepResearchApi.getDetail(report.id, { refreshPrice: false })
      }
      if (disposed) return
      if (report.status === 'failed') {
        await loadHistoryAndDefault()
        ElMessage.error(report.errorMessage || '深度研判执行失败，请检查模型配置或网络后重试')
        return
      }
      progressStep.value = '深度研判已完成'
      progressPercent.value = 100
    }

    activeReport.value = report
    activeTimeframe.value = '4h'
    activeHorizon.value = 'short'
    activeDetailTab.value = 'scenarios'
    resetExpandStates()
    await loadHistoryAndDefault()
    ElMessage.success(`${report.symbol} 深度研报已生成`)
  } catch (err) {
    // request.ts 拦截器已对后端业务/HTTP 错误弹窗；仅对前端本地抛出的超时或异常提示
    if (!disposed && err instanceof Error && err.message.includes('耗时较长')) {
      ElMessage.warning(err.message)
    }
  } finally {
    running.value = false
  }
}

async function handleDeleteReport(id: string) {
  await deepResearchApi.remove(id)
  ElMessage.success('已删除历史研报')
  if (activeReport.value?.id === id) {
    activeReport.value = null
  }
  await loadHistoryAndDefault()
}

async function handleCopyMarkdown() {
  if (!activeReport.value) return
  try {
    await navigator.clipboard.writeText(activeReport.value.reportMd)
    ElMessage.success('研报 Markdown 已复制到剪贴板')
  } catch {
    ElMessage.warning('复制失败，请手动选中复制')
  }
}

function handleExportMarkdown() {
  if (!activeReport.value) return
  const blob = new Blob([activeReport.value.reportMd], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${activeReport.value.symbol}_deep_research_${activeReport.value.createdAt.slice(0, 10)}.md`
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

function biasLabel(bias: ResearchBias): string {
  const map: Record<ResearchBias, string> = {
    strong_bullish: '强烈看多',
    bullish: '偏多',
    neutral: '震荡观望',
    bearish: '偏空',
    strong_bearish: '强烈看空',
  }
  return map[bias]
}

function shortBiasLabel(bias: ResearchBias): string {
  const map: Record<ResearchBias, string> = {
    strong_bullish: '强多',
    bullish: '偏多',
    neutral: '震荡',
    bearish: '偏空',
    strong_bearish: '强空',
  }
  return map[bias]
}

function biasClass(bias: ResearchBias): string {
  if (bias === 'strong_bullish' || bias === 'bullish') return 'is-bull'
  if (bias === 'strong_bearish' || bias === 'bearish') return 'is-bear'
  return 'is-neutral'
}

function biasColor(bias: ResearchBias): string {
  if (bias === 'strong_bullish' || bias === 'bullish') return '#16A34A'
  if (bias === 'strong_bearish' || bias === 'bearish') return '#DC2626'
  return '#2563EB'
}

function scenarioShortName(key: 'base' | 'bull' | 'bear'): string {
  if (key === 'base') return '基准情景'
  if (key === 'bull') return '乐观突破'
  return '风险失效'
}

function dimensionLabel(dim: string): string {
  const map: Record<string, string> = {
    technical: '技术面',
    derivatives: '资金面',
    macro: '宏观',
    news: '消息面',
  }
  return map[dim] || dim
}

function newsCategoryLabel(cat: string): string {
  const map: Record<string, string> = {
    user_note: '手动补充',
    macro: '宏观',
    symbol: '标的',
    sentiment: '舆情',
  }
  return map[cat] || cat
}

function formatPrice(val: number): string {
  return val.toLocaleString('en-US', { maximumFractionDigits: val >= 100 ? 2 : 4 })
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

function formatShortDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(5, 10)
  return d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
}

async function loadFavoriteQuickSymbols() {
  try {
    const res = await marketApi.getFavorites()
    if (!disposed) {
      favoriteSymbols.value = (res.list || []).map((item) => item.symbol)
    }
  } catch {
    // 忽略自选加载失败，不影响研判主流程
  }
}

watch(
  () => route.query.symbol,
  (val) => {
    if (typeof val === 'string' && val.trim()) {
      form.symbol = val.trim()
    }
  },
)

onMounted(() => {
  Promise.all([loadHistoryAndDefault(), loadModels(), loadNewsAgents(), loadFavoriteQuickSymbols()])
})

onUnmounted(() => {
  disposed = true
})
</script>

<style scoped>
.deep-research-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.empty-research-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 36px 20px;
  box-shadow: var(--shadow-card);
}

.launcher-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 18px 22px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.launcher-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 2px;
}

.page-title {
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.mock-pill {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-warning);
  background: var(--color-warning-bg);
  border: 1px solid var(--color-warning-border);
  padding: 2px 9px;
  border-radius: var(--radius-full);
}

.page-desc {
  font-size: 12px;
  color: var(--color-text-muted);
}

.launcher-form-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.launch-btn {
  margin-left: auto;
}

.opt-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.opt-sub {
  font-size: 11px;
  color: var(--color-text-muted);
}

.advanced-panel {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);
  gap: 14px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
}

.adv-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.adv-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
}

.pipeline-progress-box {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: #F8FAFF;
  border: 1px solid var(--color-info-border);
}

.progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 6px;
}

.progress-step-text {
  font-weight: 600;
  color: var(--color-primary-dark);
}

.progress-pct {
  font-weight: 700;
  color: var(--color-primary);
  font-variant-numeric: tabular-nums;
}

/* Recent strip */
.recent-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.recent-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-muted);
}

.recent-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 11px;
  border-radius: var(--radius-full);
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  cursor: pointer;
  font-size: 12px;
  transition: all var(--transition-fast);
}

.recent-pill:hover {
  border-color: var(--color-border-strong);
}

.recent-pill.is-active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
}

.rp-sym { font-weight: 700; color: var(--color-text-primary); }
.rp-bias { font-size: 11px; font-weight: 600; }
.rp-bias.is-bull { color: var(--color-profit); }
.rp-bias.is-bear { color: var(--color-loss); }
.rp-bias.is-neutral { color: var(--color-text-muted); }
.rp-time { font-size: 11px; color: var(--color-text-muted); }

/* Hero Card */
.hero-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 18px 22px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.hero-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 14px;
}

.hero-title-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.hero-symbol {
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.meta-chip {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-secondary);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  padding: 1px 7px;
  border-radius: var(--radius-xs);
}

.meta-chip.is-mode {
  color: var(--color-primary);
  background: var(--color-info-bg);
  border-color: var(--color-info-border);
}

.hero-time {
  font-size: 12px;
  color: var(--color-text-muted);
}

.hero-price-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 10px;
}

.price-main {
  font-size: 24px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.price-chg {
  font-size: 13px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.price-chg.is-bull { color: var(--color-profit); }
.price-chg.is-bear { color: var(--color-loss); }

.drift-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-full);
  font-variant-numeric: tabular-nums;
}

.drift-badge.is-bull { color: var(--color-profit); background: var(--color-profit-bg); }
.drift-badge.is-bear { color: var(--color-loss); background: var(--color-loss-bg); }

.hero-verdict {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
}

.verdict-pill {
  padding: 6px 14px;
  border-radius: var(--radius-md);
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.verdict-pill.is-bull {
  color: var(--color-profit);
  background: var(--color-profit-bg);
  border: 1px solid var(--color-profit-border);
}

.verdict-pill.is-bear {
  color: var(--color-loss);
  background: var(--color-loss-bg);
  border: 1px solid var(--color-loss-border);
}

.verdict-pill.is-neutral {
  color: var(--color-primary);
  background: var(--color-info-bg);
  border: 1px solid var(--color-info-border);
}

.v-label { font-size: 11px; opacity: 0.85; }
.v-val { font-size: 15px; font-weight: 700; }

.confidence-box {
  width: 110px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.conf-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.c-label { font-size: 11px; color: var(--color-text-muted); }
.c-val { font-size: 14px; font-weight: 700; color: var(--color-text-primary); font-variant-numeric: tabular-nums; }

.hero-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* Key numeric strip */
.key-strip {
  display: grid;
  grid-template-columns: 1.35fr repeat(4, minmax(0, 1fr));
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
}

.key-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kc-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.kc-val {
  font-size: 16px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.kc-val.is-bull { color: var(--color-profit); }
.kc-val.is-bear { color: var(--color-loss); }
.kc-val.is-pivot { color: var(--color-primary-dark); }
.kc-val.is-warn { color: var(--color-warning); }

.kc-horizons {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.mini-h-tag {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: var(--radius-xs);
}

.mini-h-tag.is-bull { color: var(--color-profit); background: var(--color-profit-bg); }
.mini-h-tag.is-bear { color: var(--color-loss); background: var(--color-loss-bg); }
.mini-h-tag.is-neutral { color: var(--color-text-secondary); background: var(--color-bg-hover); }

.executive-summary {
  font-size: 13px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

/* Visual Split */
.visual-split {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

/* Lower Focused Tabs Card */
.analysis-tabs-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
  overflow: hidden;
}

.tabs-header-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 22px;
  border-bottom: 1px solid var(--color-border-light);
  background: var(--color-bg-secondary);
}

.detail-tabs :deep(.el-tabs__header) {
  margin: 0;
}

.detail-tabs :deep(.el-tabs__nav-wrap::after) {
  display: none;
}

.tab-pane-body {
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}

.block-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.bh-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.block-head h4 {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.horizon-one-line {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
}

.dot-badge {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.dot-badge.is-bull { background: var(--color-profit); }
.dot-badge.is-bear { background: var(--color-loss); }
.dot-badge.is-neutral { background: var(--color-primary); }

/* Stacked probability bar */
.prob-stacked-bar {
  display: flex;
  height: 26px;
  border-radius: var(--radius-md);
  overflow: hidden;
  gap: 2px;
}

.prob-seg {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
  color: #FFFFFF;
  white-space: nowrap;
  overflow: hidden;
  padding: 0 6px;
  font-variant-numeric: tabular-nums;
}

.prob-seg.is-base { background: #2563EB; }
.prob-seg.is-bull { background: #16A34A; }
.prob-seg.is-bear { background: #DC2626; }

/* Minimal numeric scenario cards */
.scenario-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.scenario-card {
  padding: 14px 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: #FFFFFF;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}

.scenario-card:hover {
  border-color: var(--color-border-strong);
  box-shadow: var(--shadow-sm);
}

.sc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sc-tag {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}

.sc-tag.is-base { color: var(--color-primary-dark); background: var(--color-info-bg); }
.sc-tag.is-bull { color: var(--color-profit); background: var(--color-profit-bg); }
.sc-tag.is-bear { color: var(--color-loss); background: var(--color-loss-bg); }

.sc-prob {
  font-size: 18px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.sc-target-hero {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--color-bg-secondary);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sc-target-label {
  font-size: 11px;
  color: var(--color-text-muted);
}

.sc-target-num {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-text-primary);
  font-variant-numeric: tabular-nums;
}

.sc-kv-compact {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
}

.kv-line {
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr);
  gap: 6px;
  align-items: baseline;
}

.kv-k {
  font-size: 11px;
  color: var(--color-text-muted);
}

.kv-v {
  color: var(--color-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.scenario-card.is-expanded .kv-v {
  white-space: normal;
}

.kv-v.is-inv {
  color: var(--color-loss);
  font-weight: 600;
}

.sc-path-detail {
  padding-top: 8px;
  border-top: 1px dashed var(--color-border);
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.sc-expand-hint {
  font-size: 11px;
  color: var(--color-primary);
  font-weight: 600;
}

/* Bull vs Bear balance & compact accordions */
.scale-summary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
}

.scale-summary em { font-style: normal; }
.scale-summary .is-bull { color: var(--color-profit); }
.scale-summary .is-bear { color: var(--color-loss); }
.scale-summary .sep { color: var(--color-text-disabled); font-weight: 400; }

.click-tip {
  font-size: 11px;
  color: var(--color-text-muted);
}

.balance-bar {
  display: flex;
  height: 8px;
  border-radius: var(--radius-full);
  overflow: hidden;
  gap: 2px;
}

.bal-bull { background: var(--color-profit); }
.bal-bear { background: var(--color-loss); }

.debate-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.debate-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.col-label {
  font-size: 12px;
  font-weight: 700;
}

.col-label.is-bull { color: var(--color-profit); }
.col-label.is-bear { color: var(--color-loss); }

.compact-arg {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-light);
  background: var(--color-bg-secondary);
  cursor: pointer;
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.compact-arg:hover,
.compact-arg.is-open {
  border-color: var(--color-border-strong);
  background: #FFFFFF;
}

.ca-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ca-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.ca-dot.is-bull { background: var(--color-profit); }
.ca-dot.is-bear { background: var(--color-loss); }

.ca-title {
  flex: 1;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.dim-pill {
  font-size: 10px;
  font-weight: 600;
  color: var(--color-text-muted);
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  flex-shrink: 0;
}

.ca-arrow {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-text-muted);
  width: 14px;
  text-align: center;
}

.ca-detail {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--color-border);
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

/* News compact list */
.news-compact-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.news-row {
  padding: 11px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-light);
  background: var(--color-bg-secondary);
  cursor: pointer;
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.news-row:hover,
.news-row.is-open {
  border-color: var(--color-border-strong);
  background: #FFFFFF;
}

.news-row.is-user-note {
  background: #F8FAFF;
  border-color: var(--color-info-border);
}

.nr-main {
  display: flex;
  align-items: center;
  gap: 8px;
}

.nr-title {
  flex: 1;
  font-size: 13px;
  color: var(--color-text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.news-row.is-open .nr-title {
  white-space: normal;
}

.nr-meta {
  font-size: 11px;
  color: var(--color-text-muted);
  white-space: nowrap;
}

.nr-expand {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--color-border);
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.impact-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: var(--radius-xs);
  flex-shrink: 0;
}

.impact-pill.is-bullish { color: var(--color-profit); background: var(--color-profit-bg); }
.impact-pill.is-bearish { color: var(--color-loss); background: var(--color-loss-bg); }
.impact-pill.is-neutral { color: var(--color-text-secondary); background: var(--color-bg-hover); }

.cat-pill {
  font-size: 10px;
  font-weight: 600;
  color: var(--color-text-secondary);
  background: #FFFFFF;
  border: 1px solid var(--color-border);
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  flex-shrink: 0;
}

/* Report Tab */
.report-split {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.checklist-side {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.side-mini-card {
  padding: 14px 16px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
}

.side-mini-card.is-risk {
  background: #FFFDFB;
  border-color: var(--color-warning-border);
}

.side-mini-card h5 {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-text-primary);
  margin-bottom: 8px;
}

.is-risk-title { color: var(--color-warning) !important; }

.check-list,
.risk-list {
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

/* History Drawer */
.history-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.history-row {
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: var(--color-bg-secondary);
  cursor: pointer;
  transition: all var(--transition-fast);
}

.history-row:hover,
.history-row.is-active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
}

.hr-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.hr-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.hr-sym { font-size: 14px; color: var(--color-text-primary); }

.bias-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: var(--radius-full);
}

.bias-pill.is-bull { color: var(--color-profit); background: var(--color-profit-bg); }
.bias-pill.is-bear { color: var(--color-loss); background: var(--color-loss-bg); }
.bias-pill.is-neutral { color: var(--color-text-secondary); background: var(--color-bg-hover); }

.hr-summary {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  margin-bottom: 6px;
}

.hr-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
  color: var(--color-text-muted);
}

@media (max-width: 1200px) {
  .visual-split,
  .report-split,
  .debate-two-col,
  .scenario-grid,
  .advanced-panel {
    grid-template-columns: 1fr;
  }
  .key-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
