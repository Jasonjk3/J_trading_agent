<template>
  <div class="ni-page">
    <header class="ni-header">
      <div class="ni-header-left">
        <div class="ni-title-row">
          <h1 class="page-title">消息面分析</h1>
          <span v-if="!listLoading && list.length > 0" class="ni-summary-pill">
            <span class="pill-dot" :class="{ active: runningCount > 0 }" />
            {{ runningCount }} 运行中 / 共 {{ list.length }} 个 Agent
          </span>
        </div>
        <p class="page-desc">
          免 Key 多源实时聚合全球宏观财经日历、加密情绪指数与 7×24 快讯；支持 0 Token 极速采集或 AI 情绪/星级研判。
        </p>
      </div>

      <div class="ni-header-right">
        <div v-if="!listLoading && list.length > 0" class="view-switch" role="tablist" aria-label="视图切换">
          <button
            type="button"
            role="tab"
            class="view-switch-btn"
            :class="{ active: activeView === 'timeline' }"
            :aria-selected="activeView === 'timeline'"
            @click="activeView = 'timeline'"
          >
            <el-icon><Document /></el-icon>
            <span>资讯浏览</span>
          </button>
          <button
            type="button"
            role="tab"
            class="view-switch-btn"
            :class="{ active: activeView === 'manage' }"
            :aria-selected="activeView === 'manage'"
            @click="activeView = 'manage'"
          >
            <el-icon><Setting /></el-icon>
            <span>任务管理</span>
            <span class="view-count">{{ list.length }}</span>
          </button>
        </div>

        <el-button type="primary" :icon="Plus" class="create-btn" @click="router.push('/news-intelligence/create')">
          创建采集 Agent
        </el-button>
      </div>
    </header>

    <!-- 实时市场情报脉搏看板（免 Key 实时驱动：恐慌贪婪指数 + 未来 72h 高危宏观日历 + 数据源状态） -->
    <section class="page-card pulse-dashboard" v-loading="pulseLoading">
      <div class="pulse-head">
        <div class="pulse-title-group">
          <span class="pulse-title">📡 实时市场情报脉搏（免 Key 实时驱动）</span>
          <span v-if="marketPulse?.updatedAt" class="pulse-updated">
            更新于 {{ formatDate(marketPulse.updatedAt) }}
          </span>
        </div>
        <el-button
          size="small"
          text
          :icon="Refresh"
          :loading="pulseLoading"
          @click="loadMarketPulse(true)"
        >
          刷新实时脉搏
        </el-button>
      </div>

      <div class="pulse-grid">
        <!-- 左：恐慌贪婪指数 + 免 Key 多源健康状态 -->
        <div class="pulse-fgi-card">
          <div class="pulse-subhead">加密市场情绪 · Alternative.me FGI</div>
          <div v-if="marketPulse?.fearAndGreed" class="fgi-main">
            <div class="fgi-score-row">
              <span class="fgi-score" :class="fgiToneClass(marketPulse.fearAndGreed.value)">
                {{ marketPulse.fearAndGreed.value }}
              </span>
              <div class="fgi-meta">
                <span class="fgi-label" :class="fgiToneClass(marketPulse.fearAndGreed.value)">
                  {{ marketPulse.fearAndGreed.classificationCn }}
                </span>
                <span class="fgi-delta">
                  较昨日 {{ marketPulse.fearAndGreed.change1d >= 0 ? '+' : '' }}{{ marketPulse.fearAndGreed.change1d }}
                </span>
              </div>
            </div>
            <div class="fgi-bar-track">
              <div
                class="fgi-bar-fill"
                :class="fgiToneClass(marketPulse.fearAndGreed.value)"
                :style="{ width: `${Math.max(4, Math.min(100, marketPulse.fearAndGreed.value))}%` }"
              />
            </div>
            <div v-if="marketPulse.fearAndGreed.history7d?.length" class="fgi-spark">
              <span
                v-for="pt in marketPulse.fearAndGreed.history7d"
                :key="pt.date"
                class="fgi-spark-item"
              >
                <span class="spark-val">{{ pt.value }}</span>
                <span class="spark-date">{{ pt.date }}</span>
              </span>
            </div>
          </div>
          <div v-else class="pulse-empty-mini">暂未获取到恐慌贪婪指数</div>

          <div v-if="marketPulse?.activeSources?.length" class="pulse-sources">
            <span
              v-for="src in marketPulse.activeSources"
              :key="src.name"
              class="source-chip"
              :class="{ 'is-ok': src.status === 'ok' }"
            >
              <span class="source-dot" />
              {{ src.name }}
            </span>
          </div>
        </div>

        <!-- 右：未来 72h 高危宏观财经日历（非农 / CPI / PCE / FOMC） -->
        <div class="pulse-cal-card">
          <div class="pulse-subhead">
            <span>未来 72h 重要宏观财经日历（非农 / CPI / PCE / FOMC）</span>
            <span class="cal-count-note">共 {{ pulseMacroEvents.length }} 项</span>
          </div>
          <div v-if="pulseMacroEvents.length" class="pulse-cal-list">
            <div
              v-for="(ev, idx) in pulseMacroEvents"
              :key="ev.event_id || idx"
              class="pulse-cal-row"
              :class="{ 'is-tier1': ev.is_tier1_crypto_event }"
            >
              <span class="cal-star" :class="{ 'is-high': ev.is_tier1_crypto_event }">
                {{ ev.is_tier1_crypto_event ? '高危 ★★★' : '★★' }}
              </span>
              <span class="cal-countdown" :class="{ 'is-imminent': isPulseImminent(ev) }">
                {{ formatPulseCountdown(ev) }}
              </span>
              <span class="cal-title">{{ ev.title }}</span>
              <span class="cal-time">{{ ev.release_time_bj }}</span>
              <span v-if="ev.actual || ev.forecast || ev.previous" class="cal-nums">
                <strong v-if="ev.actual" class="cal-actual">公布 {{ ev.actual }}</strong>
                <span v-if="ev.forecast">预期 {{ ev.forecast }}</span>
                <span v-if="ev.previous">前值 {{ ev.previous }}</span>
              </span>
            </div>
          </div>
          <div v-else class="pulse-empty-mini">未来 72 小时暂无高危宏观日历事件</div>
        </div>
      </div>
    </section>

    <div v-if="listLoading" class="page-card loading-block" v-loading="true" />

    <template v-else-if="list.length === 0">
      <div class="page-card empty-cta">
        <el-empty description="暂无消息面采集 Agent，创建后即可按周期自动归集金融资讯">
          <el-button type="primary" :icon="Plus" @click="router.push('/news-intelligence/create')">
            创建采集 Agent
          </el-button>
        </el-empty>
      </div>
    </template>

    <template v-else-if="activeView === 'timeline'">
      <section v-if="currentAgent" class="page-card agent-bar">
        <div class="agent-bar-top">
          <div class="agent-bar-identity">
            <template v-if="list.length === 1">
              <div class="single-agent-title">
                <span class="agent-name">{{ currentAgent.name }}</span>
              </div>
            </template>
            <template v-else-if="list.length <= 4">
              <div class="agent-tabs" role="tablist" aria-label="切换采集 Agent">
                <button
                  v-for="a in list"
                  :key="a.id"
                  type="button"
                  role="tab"
                  class="agent-tab-pill"
                  :class="{ active: a.id === selectedId }"
                  :aria-selected="a.id === selectedId"
                  @click="selectAgent(a.id)"
                >
                  <span class="status-dot" :class="a.status === 'running' ? 'is-running' : 'is-stopped'" />
                  <span class="agent-tab-name">{{ a.name }}</span>
                </button>
              </div>
            </template>
            <template v-else>
              <el-select
                v-model="selectedId"
                class="agent-select"
                filterable
                placeholder="选择采集 Agent"
                @change="onAgentChange"
              >
                <el-option
                  v-for="a in list"
                  :key="a.id"
                  :label="a.name"
                  :value="a.id"
                >
                  <div class="agent-option-row">
                    <span class="agent-option-left">
                      <span class="status-dot" :class="a.status === 'running' ? 'is-running' : 'is-stopped'" />
                      <span class="agent-option-name">{{ a.name }}</span>
                    </span>
                    <span class="agent-option-freq">每 {{ formatIntervalMinutes(a.intervalMinutes) }}</span>
                  </div>
                </el-option>
              </el-select>
            </template>

            <span class="status-badge" :class="currentAgent.status === 'running' ? 'is-running' : 'is-stopped'">
              <span class="status-dot" :class="currentAgent.status === 'running' ? 'is-running' : 'is-stopped'" />
              {{ currentAgent.status === 'running' ? '运行中' : '已停止' }}
            </span>
          </div>

          <div class="agent-bar-actions">
            <el-button
              size="small"
              class="action-btn action-btn--collect"
              :icon="Refresh"
              :loading="collectLoadingId === currentAgent.id"
              @click="runCollectNow(currentAgent.id)"
            >
              立即采集
            </el-button>
            <el-button
              size="small"
              class="action-btn"
              :class="currentAgent.status === 'running' ? 'action-btn--stop' : 'action-btn--start'"
              :icon="currentAgent.status === 'running' ? VideoPause : VideoPlay"
              :loading="startStopLoadingId === currentAgent.id"
              @click="toggleStartStop(currentAgent)"
            >
              {{ currentAgent.status === 'running' ? '停止' : '启动' }}
            </el-button>
            <el-button
              size="small"
              class="action-btn"
              :icon="EditPen"
              @click="openEdit(currentAgent)"
            >
              编辑
            </el-button>
            <el-tooltip content="独立页打开" placement="top">
              <el-button
                size="small"
                class="action-btn action-btn--icon"
                :icon="TopRight"
                aria-label="独立页打开"
                @click="router.push(`/news-intelligence/${currentAgent.id}`)"
              />
            </el-tooltip>
            <el-dropdown trigger="click" @command="handleAgentDropdown">
              <el-button size="small" class="action-btn action-btn--icon" :icon="MoreFilled" aria-label="更多操作" />
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="detail">独立页打开</el-dropdown-item>
                  <el-dropdown-item command="manage">管理全部任务</el-dropdown-item>
                  <el-dropdown-item
                    command="delete"
                    divided
                    :disabled="currentAgent.status === 'running'"
                  >
                    {{ currentAgent.status === 'running' ? '删除（请先停止）' : '删除当前任务' }}
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </div>

        <div class="agent-bar-meta">
          <div class="meta-items">
            <div class="meta-item">
              <span class="mode-tag">{{ getCollectionModeLabel(currentAgent.collectionMode) }}</span>
            </div>
            <span class="meta-sep" />
            <div class="meta-item">
              <el-icon class="meta-icon"><Cpu /></el-icon>
              <span class="meta-label">模型</span>
              <span class="meta-value">
                {{ currentAgent.collectionMode === 'api_only' ? '无需模型（0 Token）' : (currentAgent.llmModelName || (currentAgent.llmModelId ? `ID ${currentAgent.llmModelId}` : '规则打标')) }}
              </span>
            </div>
            <span class="meta-sep" />
            <el-tooltip :content="`每隔 ${currentAgent.intervalMinutes} 分钟自动执行一次`" placement="top">
              <div class="meta-item">
                <el-icon class="meta-icon"><Clock /></el-icon>
                <span class="meta-label">频率</span>
                <span class="meta-value">每 {{ formatIntervalMinutes(currentAgent.intervalMinutes) }}</span>
              </div>
            </el-tooltip>
            <span class="meta-sep" />
            <div class="meta-item">
              <span class="meta-label">最近采集</span>
              <span class="meta-value mono">{{ formatDate(currentAgent.lastRunAt) }}</span>
            </div>
            <template v-if="currentAgent.customKeywords">
              <span class="meta-sep" />
              <div class="meta-item">
                <span class="meta-label">关键词</span>
                <span class="meta-value">{{ currentAgent.customKeywords }}</span>
              </div>
            </template>
            <template v-if="currentAgent.symbolCodes">
              <span class="meta-sep" />
              <div class="meta-item">
                <span class="meta-label">标的</span>
                <span class="meta-value mono">{{ currentAgent.symbolCodes }}</span>
              </div>
            </template>
          </div>

          <div v-if="currentAgent.sectors?.length" class="sector-pills">
            <span v-for="code in currentAgent.sectors" :key="code" class="sector-pill">
              {{ getSectorLabel(code) }}
            </span>
          </div>
        </div>
      </section>

      <NewsIntelligenceTimeline
        v-if="selectedId"
        :agent-id="selectedId"
        :reload-nonce="timelineReloadNonce"
      />
    </template>

    <template v-else>
      <section class="page-card manage-panel">
        <div class="manage-toolbar">
          <div class="manage-filters">
            <div class="status-filter-group">
              <button
                v-for="opt in statusFilterOptions"
                :key="opt.value"
                type="button"
                class="filter-pill"
                :class="{ active: filter.status === opt.value }"
                @click="filter.status = opt.value"
              >
                {{ opt.label }}
                <span class="filter-pill-count">{{ opt.count }}</span>
              </button>
            </div>
            <el-input
              v-model="manageKeyword"
              placeholder="搜索任务名称、方向或模型"
              clearable
              :prefix-icon="Search"
              class="manage-search-input"
            />
          </div>
          <el-button size="small" class="action-btn" :icon="Refresh" :loading="loading" @click="fetchList(false)">
            刷新
          </el-button>
        </div>

        <div class="table-wrap">
          <el-table
            v-loading="loading"
            :data="displayList"
            class="data-table"
            table-layout="auto"
            empty-text="没有匹配的采集任务"
          >
            <el-table-column prop="name" label="采集任务" min-width="200">
              <template #default="{ row }">
                <div class="task-name-cell">
                  <button type="button" class="task-name-link" @click="jumpToTimeline(row.id)">
                    {{ row.name }}
                  </button>
                  <span v-if="row.remark" class="task-remark">{{ row.remark }}</span>
                </div>
              </template>
            </el-table-column>

            <el-table-column label="金融方向" min-width="210">
              <template #default="{ row }">
                <div class="table-sectors">
                  <span
                    v-for="code in (row.sectors || []).slice(0, 3)"
                    :key="code"
                    class="sector-pill sector-pill--sm"
                  >
                    {{ getSectorLabel(code) }}
                  </span>
                  <el-tooltip
                    v-if="(row.sectors || []).length > 3"
                    :content="(row.sectors || []).map(getSectorLabel).join('、')"
                    placement="top"
                  >
                    <span class="sector-pill sector-pill--more">+{{ row.sectors.length - 3 }}</span>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>

            <el-table-column prop="llmModelName" label="模型" min-width="130">
              <template #default="{ row }">
                <span class="cell-text">{{ row.llmModelName || `ID ${row.llmModelId}` }}</span>
              </template>
            </el-table-column>

            <el-table-column label="采集频率" min-width="110" align="center">
              <template #default="{ row }">
                <el-tooltip :content="`${row.intervalMinutes} 分钟`" placement="top">
                  <span class="freq-badge">每 {{ formatIntervalMinutes(row.intervalMinutes) }}</span>
                </el-tooltip>
              </template>
            </el-table-column>

            <el-table-column prop="status" label="运行状态" width="110" align="center">
              <template #default="{ row }">
                <el-switch
                  :model-value="row.status === 'running'"
                  :loading="startStopLoadingId === row.id"
                  @change="toggleStartStop(row)"
                />
              </template>
            </el-table-column>

            <el-table-column prop="lastRunAt" label="最近采集" min-width="160" align="right">
              <template #default="{ row }">
                <span class="cell-time mono">{{ formatDate(row.lastRunAt) }}</span>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="240" fixed="right" align="right">
              <template #default="{ row }">
                <div class="row-actions">
                  <el-button type="primary" link size="small" @click="jumpToTimeline(row.id)">查看资讯</el-button>
                  <el-button
                    type="primary"
                    link
                    size="small"
                    :loading="collectLoadingId === row.id"
                    @click="runCollectNow(row.id)"
                  >
                    立即采集
                  </el-button>
                  <el-button type="primary" link size="small" @click="openEdit(row)">编辑</el-button>
                  <el-tooltip
                    :content="row.status === 'running' ? '请先停止任务后再删除' : '删除任务及归集资讯'"
                    placement="top"
                  >
                    <span>
                      <el-button
                        type="danger"
                        link
                        size="small"
                        :disabled="row.status === 'running'"
                        @click="handleDelete(row)"
                      >
                        删除
                      </el-button>
                    </span>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div class="table-footer">共 {{ displayList.length }} 个任务</div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted, computed, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Plus,
  Refresh,
  VideoPlay,
  VideoPause,
  EditPen,
  TopRight,
  MoreFilled,
  Search,
  Clock,
  Cpu,
  Document,
  Setting,
} from '@element-plus/icons-vue'
import {
  newsIntelligenceApi,
  formatIntervalMinutes,
  getCollectionModeLabel,
  getSectorLabel,
  type MarketPulseMacroEvent,
  type MarketPulseRes,
  type NewsIntelligenceAgentListItem,
  type NewsIntelAgentStatus,
} from '@/api/newsIntelligence'
import NewsIntelligenceTimeline from './NewsIntelligenceTimeline.vue'

const router = useRouter()
const route = useRoute()

const loading = ref(false)
const listLoading = ref(true)
const pulseLoading = ref(false)
const marketPulse = ref<MarketPulseRes | null>(null)
const list = ref<NewsIntelligenceAgentListItem[]>([])
const selectedId = ref('')
const activeView = ref<'timeline' | 'manage'>('timeline')
const filter = reactive<{ status: 'all' | NewsIntelAgentStatus }>({ status: 'all' })
const manageKeyword = ref('')
const startStopLoadingId = ref<string | null>(null)
const collectLoadingId = ref<string | null>(null)
const timelineReloadNonce = ref(0)

const runningCount = computed(() => list.value.filter((a) => a.status === 'running').length)
const stoppedCount = computed(() => list.value.length - runningCount.value)

const statusFilterOptions = computed(() => [
  { label: '全部', value: 'all' as const, count: list.value.length },
  { label: '运行中', value: 'running' as const, count: runningCount.value },
  { label: '已停止', value: 'stopped' as const, count: stoppedCount.value },
])

const displayList = computed(() => {
  let l = list.value
  if (filter.status !== 'all') {
    l = l.filter((a) => a.status === filter.status)
  }
  const kw = manageKeyword.value.trim().toLowerCase()
  if (kw) {
    l = l.filter((a) => {
      const sectorsText = (a.sectors || []).map(getSectorLabel).join(' ')
      const haystack = `${a.name} ${a.remark || ''} ${a.llmModelName || ''} ${sectorsText}`.toLowerCase()
      return haystack.includes(kw)
    })
  }
  return l
})

const currentAgent = computed(() => list.value.find((a) => a.id === selectedId.value) ?? null)

const pulseMacroEvents = computed<MarketPulseMacroEvent[]>(() => {
  const rows = marketPulse.value?.macroCalendar || []
  return [...rows]
    .sort((a, b) => {
      const aTier = a.is_tier1_crypto_event ? 0 : 1
      const bTier = b.is_tier1_crypto_event ? 0 : 1
      if (aTier !== bTier) return aTier - bTier
      return (a.timestamp || 0) - (b.timestamp || 0)
    })
    .slice(0, 6)
})

function fgiToneClass(val: number): string {
  if (val <= 25) return 'is-extreme-fear'
  if (val <= 45) return 'is-fear'
  if (val <= 55) return 'is-neutral'
  if (val <= 75) return 'is-greed'
  return 'is-extreme-greed'
}

function isPulseImminent(ev: MarketPulseMacroEvent): boolean {
  if (!ev.timestamp) return false
  const diffMin = (ev.timestamp * 1000 - Date.now()) / 60000
  return diffMin > -30 && diffMin <= 360
}

function formatPulseCountdown(ev: MarketPulseMacroEvent): string {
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

async function loadMarketPulse(forceRefresh = false) {
  pulseLoading.value = true
  try {
    marketPulse.value = await newsIntelligenceApi.getMarketPulse(forceRefresh)
  } catch {
    // 静默降级，不影响主列表浏览
  } finally {
    pulseLoading.value = false
  }
}

function formatDate(iso?: string): string {
  if (!iso) return '尚未采集'
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    const pad = (n: number) => String(n).padStart(2, '0')
    return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
  } catch {
    return iso
  }
}

function applyQueryAgent() {
  if (!list.value.length) {
    selectedId.value = ''
    return
  }
  const q = route.query.agent as string | undefined
  if (q && list.value.some((a) => a.id === q)) {
    selectedId.value = q
    return
  }
  selectedId.value = list.value[0].id
  if (String(route.query.agent ?? '') !== selectedId.value) {
    router.replace({ path: route.path, query: { ...route.query, agent: selectedId.value } })
  }
}

function onAgentChange(id: string) {
  router.replace({ path: route.path, query: { ...route.query, agent: id } })
}

function selectAgent(id: string) {
  if (selectedId.value === id) return
  selectedId.value = id
  onAgentChange(id)
}

function jumpToTimeline(id: string) {
  selectedId.value = id
  onAgentChange(id)
  activeView.value = 'timeline'
}

async function fetchList(isInitial = false) {
  if (isInitial) listLoading.value = true
  else loading.value = true
  try {
    const res = await newsIntelligenceApi.getList()
    list.value = res.list || []
    applyQueryAgent()
  } catch {
    list.value = []
  } finally {
    if (isInitial) listLoading.value = false
    else loading.value = false
  }
}

function openEdit(row: NewsIntelligenceAgentListItem) {
  router.push(`/news-intelligence/${row.id}/edit`)
}

function handleAgentDropdown(cmd: string) {
  if (!currentAgent.value) return
  if (cmd === 'detail') {
    router.push(`/news-intelligence/${currentAgent.value.id}`)
  } else if (cmd === 'manage') {
    activeView.value = 'manage'
  } else if (cmd === 'delete') {
    handleDelete(currentAgent.value)
  }
}

async function runCollectNow(agentId: string) {
  collectLoadingId.value = agentId
  try {
    const res = await newsIntelligenceApi.collectNow(agentId)
    ElMessage.success(
      res.message ?? (res.inserted > 0 ? `已写入 ${res.inserted} 条资讯` : '本轮未新增资讯')
    )
    await fetchList()
    if (selectedId.value === agentId) timelineReloadNonce.value += 1
  } catch (e: any) {
    ElMessage.error(e?.message ?? '采集失败')
  } finally {
    collectLoadingId.value = null
  }
}

async function toggleStartStop(row: NewsIntelligenceAgentListItem) {
  startStopLoadingId.value = row.id
  try {
    if (row.status === 'running') {
      await newsIntelligenceApi.stop(row.id)
      ElMessage.success('已停止采集')
    } else {
      await newsIntelligenceApi.start(row.id)
      ElMessage.success('已启动采集')
    }
    await fetchList()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '操作失败')
  } finally {
    startStopLoadingId.value = null
  }
}

function handleDelete(row: NewsIntelligenceAgentListItem) {
  if (row.status === 'running') {
    ElMessage.warning('请先停止采集任务后再删除')
    return
  }
  ElMessageBox.confirm(`确定删除「${row.name}」及其已采集的资讯吗？`, '删除确认', {
    type: 'warning',
    confirmButtonText: '删除',
    cancelButtonText: '取消',
  })
    .then(async () => {
      await newsIntelligenceApi.delete(row.id)
      ElMessage.success('已删除')
      const was = selectedId.value === row.id
      await fetchList()
      if (was) {
        selectedId.value = list.value[0]?.id ?? ''
        if (selectedId.value) {
          router.replace({ path: route.path, query: { ...route.query, agent: selectedId.value } })
        } else {
          router.replace({ path: route.path, query: {} })
        }
      }
    })
    .catch(() => {})
}

watch(
  () => route.query.agent,
  () => {
    if (!list.value.length) return
    applyQueryAgent()
  }
)

onMounted(() => {
  fetchList(true)
  loadMarketPulse(false)
})
</script>

<style scoped>
.ni-page {
  width: 100%;
  max-width: 1280px;
  margin: 0 auto;
  padding: 20px 24px 36px;
}

.ni-header {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px 24px;
  margin-bottom: 18px;
}

.pulse-dashboard {
  padding: 16px 18px;
  margin-bottom: 16px;
}

.pulse-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.pulse-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.pulse-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.pulse-updated {
  font-size: 12px;
  color: var(--color-text-muted);
}

.pulse-grid {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) minmax(360px, 1.8fr);
  gap: 14px;
}

@media (max-width: 900px) {
  .pulse-grid {
    grid-template-columns: 1fr;
  }
}

.pulse-fgi-card,
.pulse-cal-card {
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--color-bg-elevated, rgba(128, 128, 128, 0.05));
  border: 1px solid var(--color-border-light, var(--color-border));
}

.pulse-subhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  margin-bottom: 10px;
}

.cal-count-note {
  font-weight: 400;
  color: var(--color-text-muted);
}

.fgi-score-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 8px;
}

.fgi-score {
  font-size: 30px;
  font-weight: 700;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.fgi-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.fgi-label {
  font-size: 13px;
  font-weight: 600;
}

.fgi-delta {
  font-size: 11px;
  color: var(--color-text-muted);
}

.fgi-score.is-extreme-fear,
.fgi-label.is-extreme-fear { color: #f56c6c; }
.fgi-score.is-fear,
.fgi-label.is-fear { color: #e6a23c; }
.fgi-score.is-neutral,
.fgi-label.is-neutral { color: #909399; }
.fgi-score.is-greed,
.fgi-label.is-greed { color: #67c23a; }
.fgi-score.is-extreme-greed,
.fgi-label.is-extreme-greed { color: #16a34a; }

.fgi-bar-track {
  height: 6px;
  border-radius: 999px;
  background: rgba(144, 147, 153, 0.18);
  overflow: hidden;
  margin-bottom: 10px;
}

.fgi-bar-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.3s ease;
}

.fgi-bar-fill.is-extreme-fear { background: #f56c6c; }
.fgi-bar-fill.is-fear { background: #e6a23c; }
.fgi-bar-fill.is-neutral { background: #909399; }
.fgi-bar-fill.is-greed { background: #67c23a; }
.fgi-bar-fill.is-extreme-greed { background: #16a34a; }

.fgi-spark {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 4px;
  margin-bottom: 10px;
}

.fgi-spark-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 3px 2px;
  border-radius: 6px;
  background: rgba(128, 128, 128, 0.06);
}

.spark-val {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.spark-date {
  font-size: 10px;
  color: var(--color-text-muted);
}

.pulse-sources {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.source-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  color: var(--color-text-muted);
  background: rgba(128, 128, 128, 0.08);
}

.source-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #909399;
}

.source-chip.is-ok .source-dot {
  background: #67c23a;
}

.pulse-cal-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.pulse-cal-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  font-size: 12px;
  line-height: 1.4;
}

.cal-star {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(230, 162, 60, 0.16);
  color: #e6a23c;
}

.cal-star.is-high {
  background: rgba(245, 108, 108, 0.16);
  color: #f56c6c;
}

.cal-countdown {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(144, 147, 153, 0.14);
  color: var(--color-text-secondary);
}

.cal-countdown.is-imminent {
  background: rgba(245, 108, 108, 0.16);
  color: #f56c6c;
}

.pulse-cal-row.is-tier1 .cal-title {
  font-weight: 600;
  color: var(--color-text-primary);
}

.cal-time {
  font-size: 11px;
  color: var(--color-text-muted);
}

.cal-nums {
  display: inline-flex;
  gap: 6px;
  font-size: 11px;
  color: var(--color-text-secondary);
}

.cal-actual {
  color: #f56c6c;
}

.pulse-empty-mini {
  font-size: 12px;
  color: var(--color-text-muted);
  padding: 8px 0;
}

.mode-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: rgba(64, 158, 255, 0.12);
  color: var(--color-primary);
}

.ni-header-left {
  flex: 1;
  min-width: 260px;
}

.ni-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.page-title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--color-text-primary);
  line-height: 1.25;
}

.ni-summary-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--radius-full);
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-secondary);
}

.pill-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--color-text-disabled);
}

.pill-dot.active {
  background: var(--color-profit);
  box-shadow: 0 0 0 3px rgba(22, 163, 74, 0.16);
}

.page-desc {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--color-text-muted);
}

.ni-header-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.view-switch {
  display: inline-flex;
  align-items: center;
  padding: 3px;
  background: #eaf0f7;
  border-radius: var(--radius-md);
  gap: 2px;
}

.view-switch-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.view-switch-btn:hover {
  color: var(--color-text-primary);
}

.view-switch-btn.active {
  background: var(--color-bg-card);
  color: var(--color-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.view-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--radius-full);
  background: var(--color-bg-hover);
  color: var(--color-text-muted);
  font-size: 11px;
  font-weight: 600;
}

.view-switch-btn.active .view-count {
  background: var(--color-primary-ghost);
  color: var(--color-primary);
}

.create-btn {
  height: 36px;
}

.page-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
}

.loading-block {
  min-height: 160px;
}

.empty-cta {
  padding: 48px 24px;
  text-align: center;
}

/* Unified Active Agent Bar */
.agent-bar {
  margin-bottom: 16px;
  overflow: hidden;
}

.agent-bar-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 16px;
  padding: 16px 20px;
}

.agent-bar-identity {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 12px;
  min-width: 0;
  flex: 1;
}

.single-agent-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.agent-name {
  font-size: 16px;
  font-weight: 700;
  color: var(--color-text-primary);
  letter-spacing: -0.01em;
}

.agent-tabs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.agent-tab-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  color: var(--color-text-secondary);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
  max-width: 220px;
}

.agent-tab-pill:hover {
  border-color: var(--color-border-active);
  color: var(--color-text-primary);
  background: var(--color-bg-card);
}

.agent-tab-pill.active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
  color: var(--color-primary);
  font-weight: 600;
}

.agent-tab-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-select {
  width: 260px;
  max-width: 100%;
}

.agent-option-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
}

.agent-option-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.agent-option-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-option-freq {
  font-size: 12px;
  color: var(--color-text-muted);
  flex-shrink: 0;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--radius-full);
  font-size: 12px;
  font-weight: 600;
  flex-shrink: 0;
}

.status-badge.is-running {
  background: var(--color-profit-bg);
  color: var(--color-profit);
  border: 1px solid var(--color-profit-border);
}

.status-badge.is-stopped {
  background: #f1f5f9;
  color: var(--color-text-muted);
  border: 1px solid var(--color-border);
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.status-dot.is-running {
  background: var(--color-profit);
}

.status-dot.is-stopped {
  background: var(--color-text-disabled);
}

.agent-bar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

.action-btn {
  min-height: 32px !important;
  height: 32px;
  padding: 0 12px !important;
  font-size: 13px !important;
  font-weight: 500 !important;
}

.action-btn--collect {
  color: var(--color-primary) !important;
  background: var(--color-primary-ghost) !important;
  border-color: #bfdbfe !important;
}

.action-btn--collect:hover {
  background: #dbeafe !important;
  border-color: #93c5fd !important;
  color: var(--color-primary-dark) !important;
}

.action-btn--start {
  color: var(--color-profit) !important;
  background: var(--color-profit-bg) !important;
  border-color: var(--color-profit-border) !important;
}

.action-btn--start:hover {
  background: #dcfce7 !important;
  border-color: #86efac !important;
}

.action-btn--stop:hover {
  color: var(--color-warning) !important;
  background: var(--color-warning-bg) !important;
  border-color: var(--color-warning-border) !important;
}

.action-btn--icon {
  width: 32px;
  padding: 0 !important;
}

.agent-bar-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding: 11px 20px;
  background: var(--color-bg-secondary);
  border-top: 1px solid var(--color-border-light);
}

.meta-items {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
}

.meta-icon {
  font-size: 13.5px;
  color: var(--color-text-muted);
}

.meta-label {
  color: var(--color-text-muted);
}

.meta-value {
  color: var(--color-text-primary);
  font-weight: 500;
}

.meta-sep {
  width: 1px;
  height: 12px;
  background: var(--color-border);
}

.sector-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.sector-pill {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--radius-xs);
  background: #ffffff;
  border: 1px solid var(--color-border);
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-secondary);
}

.sector-pill--sm {
  height: 22px;
  background: var(--color-bg-secondary);
}

.sector-pill--more {
  background: var(--color-primary-ghost);
  border-color: #dbeafe;
  color: var(--color-primary);
}

/* Task Management Panel */
.manage-panel {
  padding: 20px 22px;
}

.manage-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
}

.manage-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.status-filter-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.filter-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  background: var(--color-bg-card);
  color: var(--color-text-secondary);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.filter-pill:hover {
  border-color: var(--color-border-active);
  color: var(--color-primary);
}

.filter-pill.active {
  border-color: var(--color-primary);
  background: var(--color-primary-ghost);
  color: var(--color-primary);
  font-weight: 600;
}

.filter-pill-count {
  font-size: 11.5px;
  opacity: 0.8;
}

.manage-search-input {
  width: 240px;
}

.table-wrap {
  overflow-x: auto;
}

.task-name-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.task-name-link {
  padding: 0;
  border: none;
  background: transparent;
  color: var(--color-primary);
  font-size: 13.5px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.task-name-link:hover {
  text-decoration: underline;
}

.task-remark {
  font-size: 12px;
  color: var(--color-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 240px;
}

.table-sectors {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.cell-text {
  font-size: 13px;
  color: var(--color-text-primary);
}

.freq-badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 8px;
  border-radius: var(--radius-xs);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-secondary);
}

.cell-time {
  font-size: 12.5px;
  color: var(--color-text-secondary);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.row-actions :deep(.el-button--primary.is-link) {
  color: var(--color-primary) !important;
}

.row-actions :deep(.el-button--danger.is-link:not(.is-disabled)) {
  color: var(--color-loss) !important;
}

.table-footer {
  margin-top: 14px;
  font-size: 12.5px;
  color: var(--color-text-muted);
}

@media (max-width: 768px) {
  .ni-page {
    padding: 16px 14px 28px;
  }

  .agent-bar-top,
  .agent-bar-meta {
    padding-left: 16px;
    padding-right: 16px;
  }

  .agent-select,
  .manage-search-input {
    width: 100%;
  }
}
</style>
