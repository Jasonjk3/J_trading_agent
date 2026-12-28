<template>
  <div class="timeline-card">
    <div class="timeline-toolbar">
      <div class="toolbar-left">
        <h2 class="section-title">资讯时间轴</h2>
        <span v-if="!loading" class="total-badge">共 {{ total }} 条</span>
      </div>

      <div class="toolbar-right">
        <div class="range-pills" role="group" aria-label="情绪筛选">
          <button
            v-for="opt in SENTIMENT_OPTIONS"
            :key="opt.value"
            type="button"
            class="range-pill"
            :class="{ active: sentimentFilter === opt.value }"
            @click="onSentimentChange(opt.value)"
          >
            {{ opt.label }}
          </button>
          <button
            type="button"
            class="range-pill"
            :class="{ active: onlyHighImportance }"
            @click="toggleHighImportance"
          >
            仅高危 ★★★
          </button>
        </div>

        <div class="range-pills" role="group" aria-label="时间范围">
          <button
            v-for="opt in RANGE_OPTIONS"
            :key="opt.value"
            type="button"
            class="range-pill"
            :class="{ active: range === opt.value }"
            @click="onRangeChange(opt.value)"
          >
            {{ opt.label }}
          </button>
        </div>

        <div class="sort-switch" role="group" aria-label="排序方式">
          <button
            type="button"
            class="sort-btn"
            :class="{ active: order === 'desc' }"
            @click="onOrderChange('desc')"
          >
            最新优先
          </button>
          <button
            type="button"
            class="sort-btn"
            :class="{ active: order === 'asc' }"
            @click="onOrderChange('asc')"
          >
            时间正序
          </button>
        </div>

        <div class="search-group">
          <el-input
            v-model="keyword"
            placeholder="搜索标题或摘要"
            clearable
            :prefix-icon="Search"
            class="search-input"
            @clear="resetPageAndFetch"
            @keyup.enter="resetPageAndFetch"
          />
          <el-button type="primary" size="small" class="query-btn" @click="resetPageAndFetch">
            查询
          </el-button>
          <el-button
            v-if="items.length > 0 || batchMode"
            size="small"
            class="batch-toggle-btn"
            :class="{ active: batchMode }"
            @click="toggleBatchMode"
          >
            {{ batchMode ? '退出批量' : '批量删除' }}
          </el-button>
          <el-tooltip content="刷新时间轴" placement="top">
            <el-button
              size="small"
              class="refresh-icon-btn"
              :icon="Refresh"
              :loading="loading"
              aria-label="刷新时间轴"
              @click="fetchItems"
            />
          </el-tooltip>
        </div>
      </div>
    </div>

    <div v-if="batchMode" class="batch-bar">
      <div class="batch-bar-left">
        <el-checkbox
          :model-value="allCurrentSelected"
          :indeterminate="someCurrentSelected && !allCurrentSelected"
          @change="toggleSelectAllCurrent"
        >
          全选本页
        </el-checkbox>
        <span class="batch-count">
          已选 <strong>{{ selectedIds.size }}</strong> 条
        </span>
      </div>
      <div class="batch-bar-actions">
        <el-button
          v-if="selectedIds.size > 0"
          size="small"
          class="batch-clear-btn"
          @click="selectedIds = new Set()"
        >
          清空选择
        </el-button>
        <el-popconfirm
          :title="`确定删除已选的 ${selectedIds.size} 条资讯吗？删除后无法恢复。`"
          confirm-button-text="确定删除"
          cancel-button-text="取消"
          confirm-button-type="danger"
          width="240"
          @confirm="handleBatchDelete"
        >
          <template #reference>
            <el-button
              type="danger"
              size="small"
              class="batch-delete-btn"
              :icon="Delete"
              :disabled="selectedIds.size === 0"
              :loading="batchDeleting"
            >
              删除已选 ({{ selectedIds.size }})
            </el-button>
          </template>
        </el-popconfirm>
      </div>
    </div>

    <div v-loading="loading" class="timeline-body">
      <template v-if="grouped.length">
        <div v-for="group in grouped" :key="group.dayKey" class="day-group">
          <div class="day-header">
            <span class="day-label">{{ group.dayLabel }}</span>
            <span class="day-count">{{ group.items.length }} 条</span>
          </div>

          <div class="day-items">
            <article
              v-for="item in group.items"
              :key="item.id"
              class="timeline-item"
              :class="{ 'is-batch': batchMode, 'is-selected': batchMode && selectedIds.has(item.id) }"
            >
              <div v-if="batchMode" class="check-col">
                <el-checkbox
                  :model-value="selectedIds.has(item.id)"
                  @change="toggleItemSelected(item.id, Boolean($event))"
                />
              </div>

              <el-tooltip :content="buildTimeTooltip(item)" placement="top">
                <div class="time-col">
                  <span class="time-main mono">{{ formatClock(item.sortTime) }}</span>
                  <span v-if="showSecondaryIngest(item)" class="time-sub mono">
                    入库 {{ formatClock(item.ingestedAt) }}
                  </span>
                </div>
              </el-tooltip>

              <div class="rail-col" aria-hidden="true">
                <span class="rail-dot" />
                <span class="rail-line" />
              </div>

              <div class="content-col">
                <div class="item-head">
                  <div class="item-title-wrap">
                    <div class="item-signal-tags">
                      <span
                        v-if="item.eventType === 'macro_calendar'"
                        class="signal-tag signal-tag--calendar"
                      >
                        宏观日历
                      </span>
                      <span
                        v-if="(item.importance || 1) >= 3"
                        class="signal-tag signal-tag--high"
                      >
                        高危 ★★★
                      </span>
                      <span
                        v-else-if="(item.importance || 1) === 2"
                        class="signal-tag signal-tag--med"
                      >
                        重要 ★★
                      </span>
                      <span
                        v-if="item.sentiment === 'bullish'"
                        class="signal-tag signal-tag--bull"
                      >
                        利多
                      </span>
                      <span
                        v-else-if="item.sentiment === 'bearish'"
                        class="signal-tag signal-tag--bear"
                      >
                        利空
                      </span>
                      <span
                        v-for="sym in (item.relatedSymbols || []).slice(0, 4)"
                        :key="sym"
                        class="signal-tag signal-tag--sym"
                      >
                        {{ sym }}
                      </span>
                    </div>
                    <a
                      v-if="item.sourceUrl"
                      :href="item.sourceUrl"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="item-title item-title--link"
                    >
                      <span>{{ item.title }}</span>
                      <el-icon class="title-ext-icon"><TopRight /></el-icon>
                    </a>
                    <div v-else class="item-title">{{ item.title }}</div>
                  </div>

                  <div v-if="!batchMode" class="item-actions">
                    <el-popconfirm
                      title="确定删除这条资讯吗？"
                      confirm-button-text="删除"
                      cancel-button-text="取消"
                      confirm-button-type="danger"
                      width="190"
                      @confirm="handleDeleteItem(item)"
                    >
                      <template #reference>
                        <button
                          type="button"
                          class="item-delete-btn"
                          :class="{ 'is-loading': deletingItemId === item.id }"
                          :disabled="deletingItemId === item.id"
                          title="删除此条资讯"
                          aria-label="删除此条资讯"
                        >
                          <el-icon><Delete /></el-icon>
                          <span>删除</span>
                        </button>
                      </template>
                    </el-popconfirm>
                  </div>
                </div>

                <div v-if="item.summary" class="item-summary-wrap">
                  <p
                    class="item-summary"
                    :class="{ 'is-clamped': isLongSummary(item.summary) && !expandedIds.has(item.id) }"
                  >
                    {{ item.summary }}
                  </p>
                  <button
                    v-if="isLongSummary(item.summary)"
                    type="button"
                    class="expand-btn"
                    @click="toggleExpand(item.id)"
                  >
                    {{ expandedIds.has(item.id) ? '收起' : '展开全文' }}
                  </button>
                </div>

                <div class="item-footer">
                  <a
                    v-if="item.sourceUrl && item.sourceName"
                    :href="item.sourceUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="source-pill source-pill--link"
                  >
                    <span>{{ item.sourceName }}</span>
                    <el-icon class="source-icon"><TopRight /></el-icon>
                  </a>
                  <span v-else-if="item.sourceName" class="source-pill">
                    {{ item.sourceName }}
                  </span>
                  <a
                    v-else-if="item.sourceUrl"
                    :href="item.sourceUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="source-pill source-pill--link"
                  >
                    <span>查看原文</span>
                    <el-icon class="source-icon"><TopRight /></el-icon>
                  </a>

                  <span v-if="item.eventTime" class="meta-time-tag mono">
                    发布于 {{ formatFullTime(item.eventTime) }}
                  </span>
                  <span v-else class="meta-time-tag mono">
                    归集于 {{ formatFullTime(item.ingestedAt) }}
                  </span>
                </div>
              </div>
            </article>
          </div>
        </div>
      </template>

      <div v-else class="empty-wrap">
        <el-empty
          :description="
            keyword.trim() || range !== 'all' || sentimentFilter !== 'all' || onlyHighImportance
              ? '当前筛选条件下暂无匹配资讯'
              : '暂无资讯，可点击上方「立即采集」或等待定时调度'
          "
        >
          <el-button v-if="keyword.trim() || range !== 'all' || sentimentFilter !== 'all' || onlyHighImportance" size="small" @click="clearFilters">
            清空筛选
          </el-button>
        </el-empty>
      </div>
    </div>

    <div v-if="total > pageSize" class="pager-wrap">
      <el-pagination
        v-model:current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="total, prev, pager, next"
        background
        @current-change="onPageChange"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Search, Refresh, TopRight, Delete } from '@element-plus/icons-vue'
import { newsIntelligenceApi } from '@/api/newsIntelligence'
import type { NewsTimelineItem } from '@/api/newsIntelligence'

type TimeRange = 'all' | '24h' | '7d'
type SentimentFilter = 'all' | 'bullish' | 'bearish' | 'neutral'

const RANGE_OPTIONS: Array<{ label: string; value: TimeRange }> = [
  { label: '全部', value: 'all' },
  { label: '近 24 小时', value: '24h' },
  { label: '近 7 天', value: '7d' },
]

const SENTIMENT_OPTIONS: Array<{ label: string; value: SentimentFilter }> = [
  { label: '全部情绪', value: 'all' },
  { label: '利多', value: 'bullish' },
  { label: '利空', value: 'bearish' },
  { label: '中性', value: 'neutral' },
]

const props = withDefaults(
  defineProps<{ agentId: string; reloadNonce?: number }>(),
  { reloadNonce: 0 }
)

const loading = ref(false)
const items = ref<NewsTimelineItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const order = ref<'asc' | 'desc'>('desc')
const range = ref<TimeRange>('all')
const sentimentFilter = ref<SentimentFilter>('all')
const onlyHighImportance = ref(false)
const keyword = ref('')
const expandedIds = ref<Set<string>>(new Set())

const deletingItemId = ref<string | null>(null)
const batchMode = ref(false)
const batchDeleting = ref(false)
const selectedIds = ref<Set<string>>(new Set())

interface DayGroup {
  dayKey: string
  dayLabel: string
  items: NewsTimelineItem[]
}

const allCurrentSelected = computed(
  () => items.value.length > 0 && items.value.every((it) => selectedIds.value.has(it.id))
)
const someCurrentSelected = computed(
  () => items.value.some((it) => selectedIds.value.has(it.id))
)

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

function toLocalDateKey(d: Date): string {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}

function toLocalNaiveIso(d: Date): string {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
}

const grouped = computed((): DayGroup[] => {
  const list = sortForDisplay(items.value)
  const map = new Map<string, NewsTimelineItem[]>()
  for (const it of list) {
    const d = new Date(it.sortTime)
    const key = Number.isNaN(d.getTime()) ? 'unknown' : toLocalDateKey(d)
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(it)
  }
  const keys = [...map.keys()].sort((a, b) => (order.value === 'desc' ? b.localeCompare(a) : a.localeCompare(b)))
  return keys.map((k) => ({
    dayKey: k,
    dayLabel: formatDayLabel(k),
    items: map.get(k)!,
  }))
})

function sortForDisplay(list: NewsTimelineItem[]): NewsTimelineItem[] {
  const copy = [...list]
  copy.sort((a, b) => {
    const ta = new Date(a.sortTime).getTime()
    const tb = new Date(b.sortTime).getTime()
    return order.value === 'desc' ? tb - ta : ta - tb
  })
  return copy
}

function formatDayLabel(dayKey: string): string {
  if (dayKey === 'unknown') return '未知日期'
  const now = new Date()
  const today = toLocalDateKey(now)
  const y = new Date(now)
  y.setDate(y.getDate() - 1)
  const yesterday = toLocalDateKey(y)
  if (dayKey === today) return '今天'
  if (dayKey === yesterday) return '昨天'
  const d = new Date(`${dayKey}T12:00:00`)
  return d.toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'short' })
}

function formatClock(iso: string): string {
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`
  } catch {
    return iso
  }
}

function formatFullTime(iso: string): string {
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso
    return `${pad2(d.getMonth() + 1)}/${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
  } catch {
    return iso
  }
}

function showSecondaryIngest(item: NewsTimelineItem): boolean {
  if (!item.eventTime || !item.ingestedAt) return false
  const tEvent = new Date(item.eventTime).getTime()
  const tIngest = new Date(item.ingestedAt).getTime()
  if (Number.isNaN(tEvent) || Number.isNaN(tIngest)) return false
  return Math.abs(tIngest - tEvent) >= 60 * 1000
}

function buildTimeTooltip(item: NewsTimelineItem): string {
  const parts: string[] = []
  if (item.eventTime) parts.push(`发布时间：${formatFullTime(item.eventTime)}`)
  if (item.ingestedAt) parts.push(`归集时间：${formatFullTime(item.ingestedAt)}`)
  return parts.join(' ｜ ') || formatFullTime(item.sortTime)
}

function isLongSummary(summary?: string): boolean {
  return !!summary && summary.length > 180
}

function toggleExpand(id: string) {
  const next = new Set(expandedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedIds.value = next
}

function toggleBatchMode() {
  batchMode.value = !batchMode.value
  selectedIds.value = new Set()
}

function toggleItemSelected(id: string, checked: boolean) {
  const next = new Set(selectedIds.value)
  if (checked) next.add(id)
  else next.delete(id)
  selectedIds.value = next
}

function toggleSelectAllCurrent(checked: unknown) {
  const next = new Set(selectedIds.value)
  if (checked) {
    for (const it of items.value) next.add(it.id)
  } else {
    for (const it of items.value) next.delete(it.id)
  }
  selectedIds.value = next
}

async function handleDeleteItem(item: NewsTimelineItem) {
  if (!props.agentId) return
  deletingItemId.value = item.id
  try {
    await newsIntelligenceApi.deleteTimelineItem(props.agentId, item.id)
    ElMessage.success('已删除该条资讯')
    if (items.value.length === 1 && page.value > 1) {
      page.value -= 1
    }
    await fetchItems()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '删除失败')
  } finally {
    deletingItemId.value = null
  }
}

async function handleBatchDelete() {
  if (!props.agentId || selectedIds.value.size === 0) return
  const ids = [...selectedIds.value]
  batchDeleting.value = true
  try {
    const res = await newsIntelligenceApi.batchDeleteTimelineItems(props.agentId, ids)
    const deletedCount = res?.deleted ?? ids.length
    ElMessage.success(`已删除 ${deletedCount} 条资讯`)
    selectedIds.value = new Set()
    const remainingOnPage = items.value.filter((it) => !ids.includes(it.id)).length
    if (remainingOnPage === 0 && page.value > 1) {
      page.value -= 1
    }
    await fetchItems()
    if (items.value.length === 0) {
      batchMode.value = false
    }
  } catch (e: any) {
    ElMessage.error(e?.message ?? '批量删除失败')
  } finally {
    batchDeleting.value = false
  }
}

function computeFromParam(): string | undefined {
  if (range.value === 'all') return undefined
  const now = new Date()
  if (range.value === '24h') {
    return toLocalNaiveIso(new Date(now.getTime() - 24 * 60 * 60 * 1000))
  }
  return toLocalNaiveIso(new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000))
}

async function fetchItems() {
  if (!props.agentId) return
  loading.value = true
  try {
    const res = await newsIntelligenceApi.getTimelineItems(props.agentId, {
      order: order.value,
      page: page.value,
      pageSize,
      keyword: keyword.value.trim() || undefined,
      from: computeFromParam(),
      sentiment: sentimentFilter.value === 'all' ? undefined : sentimentFilter.value,
      minImportance: onlyHighImportance.value ? 3 : undefined,
    })
    items.value = res.list || []
    total.value = res.total ?? 0
  } catch {
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function onSentimentChange(val: SentimentFilter) {
  if (sentimentFilter.value === val) return
  sentimentFilter.value = val
  resetPageAndFetch()
}

function toggleHighImportance() {
  onlyHighImportance.value = !onlyHighImportance.value
  resetPageAndFetch()
}

function onPageChange() {
  selectedIds.value = new Set()
  fetchItems()
}

function resetPageAndFetch() {
  page.value = 1
  selectedIds.value = new Set()
  fetchItems()
}

function onOrderChange(nextOrder: 'asc' | 'desc') {
  if (order.value === nextOrder) return
  order.value = nextOrder
  resetPageAndFetch()
}

function onRangeChange(nextRange: TimeRange) {
  if (range.value === nextRange) return
  range.value = nextRange
  resetPageAndFetch()
}

function clearFilters() {
  keyword.value = ''
  range.value = 'all'
  sentimentFilter.value = 'all'
  onlyHighImportance.value = false
  resetPageAndFetch()
}

watch(
  () => props.agentId,
  (id) => {
    if (!id) {
      items.value = []
      total.value = 0
      return
    }
    page.value = 1
    keyword.value = ''
    range.value = 'all'
    sentimentFilter.value = 'all'
    onlyHighImportance.value = false
    order.value = 'desc'
    batchMode.value = false
    selectedIds.value = new Set()
    expandedIds.value = new Set()
    fetchItems()
  },
  { immediate: true }
)

/** 父组件在「立即采集」成功后递增，用于同 Agent 下刷新列表 */
watch(
  () => props.reloadNonce,
  (n, prev) => {
    if (!props.agentId || prev === undefined || n === prev) return
    fetchItems()
  }
)
</script>

<style scoped>
.timeline-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  padding: 20px 24px 26px;
  box-shadow: var(--shadow-card);
}

.timeline-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 16px;
  margin-bottom: 18px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--color-border-light);
}

.toolbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
}

.section-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.total-badge {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--radius-full);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.range-pills {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 2px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  gap: 2px;
}

.range-pill {
  height: 26px;
  padding: 0 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.range-pill:hover {
  color: var(--color-text-primary);
}

.range-pill.active {
  background: #ffffff;
  color: var(--color-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.sort-switch {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 2px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  gap: 2px;
}

.sort-btn {
  height: 26px;
  padding: 0 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.sort-btn:hover {
  color: var(--color-text-primary);
}

.sort-btn.active {
  background: var(--color-primary);
  color: #ffffff;
  font-weight: 600;
}

.search-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.search-input {
  width: 200px;
}

.search-input :deep(.el-input__wrapper) {
  height: 32px;
}

.query-btn,
.batch-toggle-btn {
  height: 32px;
  min-height: 32px !important;
  padding: 0 12px !important;
  font-size: 12.5px !important;
}

.batch-toggle-btn.active {
  color: var(--color-primary) !important;
  background: var(--color-primary-ghost) !important;
  border-color: #bfdbfe !important;
}

.refresh-icon-btn {
  width: 32px;
  height: 32px;
  min-height: 32px !important;
  padding: 0 !important;
}

.batch-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  margin-bottom: 16px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--color-primary-ghost);
  border: 1px solid #dbeafe;
}

.batch-bar-left {
  display: flex;
  align-items: center;
  gap: 14px;
}

.batch-count {
  font-size: 12.5px;
  color: var(--color-text-secondary);
}

.batch-count strong {
  color: var(--color-primary);
  font-weight: 700;
}

.batch-bar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.batch-clear-btn,
.batch-delete-btn {
  height: 30px;
  min-height: 30px !important;
  padding: 0 12px !important;
  font-size: 12.5px !important;
}

.timeline-body {
  min-height: 220px;
}

.day-group {
  margin-bottom: 24px;
}

.day-group:last-child {
  margin-bottom: 0;
}

.day-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  padding: 6px 12px;
  border-radius: var(--radius-md);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-light);
}

.day-label {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-primary);
}

.day-count {
  font-size: 12px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
}

.day-items {
  display: flex;
  flex-direction: column;
}

.timeline-item {
  display: grid;
  grid-template-columns: 74px 20px minmax(0, 1fr);
  gap: 0 12px;
  padding: 14px 12px;
  border-radius: var(--radius-md);
  transition: background var(--transition-fast);
}

.timeline-item.is-batch {
  grid-template-columns: 24px 74px 20px minmax(0, 1fr);
}

.timeline-item:hover {
  background: #f8fafc;
}

.timeline-item.is-selected {
  background: #eff6ff;
}

.timeline-item:hover .rail-dot,
.timeline-item.is-selected .rail-dot {
  background: var(--color-primary);
  box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.14);
}

.check-col {
  display: flex;
  align-items: flex-start;
  padding-top: 2px;
}

.time-col {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  padding-top: 2px;
  gap: 3px;
  cursor: default;
}

.time-main {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-text-primary);
  line-height: 1.35;
}

.time-sub {
  font-size: 11px;
  color: var(--color-text-muted);
  white-space: nowrap;
}

.rail-col {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding-top: 6px;
}

.rail-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #cbd5e1;
  flex-shrink: 0;
  transition: background var(--transition-fast), box-shadow var(--transition-fast);
}

.rail-line {
  width: 1.5px;
  flex: 1;
  margin-top: 6px;
  background: var(--color-border-light);
}

.timeline-item:last-child .rail-line {
  background: transparent;
}

.content-col {
  min-width: 0;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--color-border-light);
}

.timeline-item:last-child .content-col {
  padding-bottom: 2px;
  border-bottom: none;
}

.item-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}

.item-title-wrap {
  min-width: 0;
  flex: 1;
}

.item-signal-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin-bottom: 5px;
}

.signal-tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
}

.signal-tag--calendar {
  background: rgba(144, 147, 153, 0.14);
  color: var(--color-text-primary);
}

.signal-tag--high {
  background: rgba(245, 108, 108, 0.16);
  color: #f56c6c;
}

.signal-tag--med {
  background: rgba(230, 162, 60, 0.16);
  color: #e6a23c;
}

.signal-tag--bull {
  background: rgba(103, 194, 58, 0.16);
  color: #67c23a;
}

.signal-tag--bear {
  background: rgba(245, 108, 108, 0.16);
  color: #f56c6c;
}

.signal-tag--sym {
  background: rgba(64, 158, 255, 0.12);
  color: var(--color-primary);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.item-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-text-primary);
  line-height: 1.45;
}

.item-title--link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  text-decoration: none;
  transition: color var(--transition-fast);
}

.item-title--link:hover {
  color: var(--color-primary);
}

.title-ext-icon {
  font-size: 14px;
  opacity: 0.45;
  flex-shrink: 0;
  transition: opacity var(--transition-fast), transform var(--transition-fast);
}

.item-title--link:hover .title-ext-icon {
  opacity: 1;
  transform: translate(1px, -1px);
}

.item-actions {
  flex-shrink: 0;
  opacity: 0;
  transition: opacity var(--transition-fast);
}

.timeline-item:hover .item-actions,
.timeline-item:focus-within .item-actions {
  opacity: 1;
}

.item-delete-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--color-text-muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all var(--transition-fast);
}

.item-delete-btn:hover {
  color: var(--color-loss);
  background: var(--color-loss-bg);
  border-color: var(--color-loss-border);
}

.item-delete-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.item-summary-wrap {
  margin-bottom: 10px;
}

.item-summary {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--color-text-secondary);
}

.item-summary.is-clamped {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.expand-btn {
  margin-top: 4px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--color-primary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.expand-btn:hover {
  text-decoration: underline;
}

.item-footer {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.source-pill {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--radius-xs);
  background: #f1f5f9;
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
}

.source-pill--link {
  background: var(--color-primary-ghost);
  color: var(--color-primary);
  transition: background var(--transition-fast);
}

.source-pill--link:hover {
  background: #dbeafe;
}

.source-icon {
  font-size: 12px;
}

.meta-time-tag {
  font-size: 11.5px;
  color: var(--color-text-muted);
}

.empty-wrap {
  padding: 28px 0;
}

.pager-wrap {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--color-border-light);
  display: flex;
  justify-content: center;
}

@media (max-width: 768px) {
  .timeline-card {
    padding: 16px;
  }

  .search-group,
  .search-input {
    width: 100%;
  }

  .timeline-item {
    grid-template-columns: 56px 16px minmax(0, 1fr);
    gap: 0 8px;
    padding: 12px 6px;
  }

  .timeline-item.is-batch {
    grid-template-columns: 22px 56px 16px minmax(0, 1fr);
  }

  .item-actions {
    opacity: 1;
  }
}
</style>
