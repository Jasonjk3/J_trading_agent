<template>
  <div v-loading="loadingAgent" class="ni-detail">
    <header class="detail-top">
      <el-button class="back-btn" text @click="router.push({ path: '/news-intelligence', query: { agent: id } })">
        <el-icon><ArrowLeft /></el-icon>
        返回消息面分析
      </el-button>
    </header>

    <section v-if="agent" class="detail-card">
      <div class="detail-card-top">
        <div class="title-block">
          <div class="title-row">
            <h1 class="page-title">{{ agent.name }}</h1>
            <span class="status-badge" :class="agent.status === 'running' ? 'is-running' : 'is-stopped'">
              <span class="status-dot" :class="agent.status === 'running' ? 'is-running' : 'is-stopped'" />
              {{ agent.status === 'running' ? '运行中' : '已停止' }}
            </span>
          </div>
          <p v-if="agent.remark" class="agent-remark">{{ agent.remark }}</p>
        </div>

        <div class="header-actions">
          <el-button
            size="small"
            class="action-btn action-btn--collect"
            :icon="Refresh"
            :loading="collectLoading"
            @click="runCollectNow"
          >
            立即采集
          </el-button>
          <el-button
            size="small"
            class="action-btn"
            :class="agent.status === 'running' ? 'action-btn--stop' : 'action-btn--start'"
            :icon="agent.status === 'running' ? VideoPause : VideoPlay"
            :loading="toggleLoading"
            @click="toggleRun"
          >
            {{ agent.status === 'running' ? '停止采集' : '启动采集' }}
          </el-button>
          <el-button
            size="small"
            type="primary"
            class="action-btn"
            :icon="EditPen"
            @click="router.push(`/news-intelligence/${id}/edit`)"
          >
            编辑配置
          </el-button>
        </div>
      </div>

      <div class="detail-card-meta">
        <div class="meta-items">
          <div class="meta-item">
            <span class="meta-label">模式</span>
            <span class="meta-value">{{ getCollectionModeLabel(agent.collectionMode) }}</span>
          </div>
          <span class="meta-sep" />
          <div class="meta-item">
            <el-icon class="meta-icon"><Cpu /></el-icon>
            <span class="meta-label">模型</span>
            <span class="meta-value">
              {{ agent.collectionMode === 'api_only' ? '无需模型（0 Token）' : (agent.llmModelName || (agent.llmModelId ? `ID ${agent.llmModelId}` : '规则打标')) }}
            </span>
          </div>
          <span class="meta-sep" />
          <el-tooltip :content="`每隔 ${agent.intervalMinutes} 分钟自动采集`" placement="top">
            <div class="meta-item">
              <el-icon class="meta-icon"><Clock /></el-icon>
              <span class="meta-label">采集频率</span>
              <span class="meta-value">每 {{ formatIntervalMinutes(agent.intervalMinutes) }}</span>
            </div>
          </el-tooltip>
          <span class="meta-sep" />
          <div class="meta-item">
            <span class="meta-label">最近采集</span>
            <span class="meta-value mono">{{ formatDate(agent.lastRunAt) }}</span>
          </div>
          <template v-if="agent.customKeywords">
            <span class="meta-sep" />
            <div class="meta-item">
              <span class="meta-label">关键词</span>
              <span class="meta-value">{{ agent.customKeywords }}</span>
            </div>
          </template>
          <template v-if="agent.symbolCodes">
            <span class="meta-sep" />
            <div class="meta-item">
              <span class="meta-label">标的</span>
              <span class="meta-value mono">{{ agent.symbolCodes }}</span>
            </div>
          </template>
        </div>

        <div v-if="agent.sectors?.length" class="sector-pills">
          <span v-for="code in agent.sectors" :key="code" class="sector-pill">
            {{ getSectorLabel(code) }}
          </span>
        </div>
      </div>
    </section>

    <NewsIntelligenceTimeline v-if="id" :agent-id="id" :reload-nonce="timelineReloadNonce" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft, Refresh, VideoPause, VideoPlay, EditPen, Cpu, Clock } from '@element-plus/icons-vue'
import {
  newsIntelligenceApi,
  formatIntervalMinutes,
  getCollectionModeLabel,
  getSectorLabel,
  type NewsIntelligenceAgentListItem,
} from '@/api/newsIntelligence'
import NewsIntelligenceTimeline from './NewsIntelligenceTimeline.vue'

const route = useRoute()
const router = useRouter()

const id = computed(() => route.params.id as string)

const agent = ref<NewsIntelligenceAgentListItem | null>(null)
const loadingAgent = ref(false)
const toggleLoading = ref(false)
const collectLoading = ref(false)
const timelineReloadNonce = ref(0)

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

async function loadAgent() {
  loadingAgent.value = true
  try {
    agent.value = await newsIntelligenceApi.getById(id.value)
  } catch (e: any) {
    ElMessage.error(e?.message ?? '加载失败')
    router.replace('/news-intelligence')
  } finally {
    loadingAgent.value = false
  }
}

async function runCollectNow() {
  if (!id.value) return
  collectLoading.value = true
  try {
    const res = await newsIntelligenceApi.collectNow(id.value)
    ElMessage.success(
      res.message ?? (res.inserted > 0 ? `已写入 ${res.inserted} 条资讯` : '本轮未新增资讯')
    )
    await loadAgent()
    timelineReloadNonce.value += 1
  } catch (e: any) {
    ElMessage.error(e?.message ?? '采集失败')
  } finally {
    collectLoading.value = false
  }
}

async function toggleRun() {
  if (!agent.value) return
  toggleLoading.value = true
  try {
    if (agent.value.status === 'running') {
      await newsIntelligenceApi.stop(agent.value.id)
      ElMessage.success('已停止采集')
    } else {
      await newsIntelligenceApi.start(agent.value.id)
      ElMessage.success('已启动采集')
    }
    await loadAgent()
  } catch (e: any) {
    ElMessage.error(e?.message ?? '操作失败')
  } finally {
    toggleLoading.value = false
  }
}

onMounted(() => {
  loadAgent()
})

watch(
  () => route.params.id,
  (newId, oldId) => {
    if (newId && newId !== oldId) {
      loadAgent()
    }
  }
)
</script>

<style scoped>
.ni-detail {
  max-width: 1280px;
  margin: 0 auto;
  padding: 20px 24px 36px;
}

.detail-top {
  margin-bottom: 12px;
}

.back-btn {
  padding-left: 0;
  color: var(--color-text-secondary);
  font-size: 13.5px;
}

.back-btn:hover {
  color: var(--color-primary);
}

.detail-card {
  background: var(--color-bg-card);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
  margin-bottom: 16px;
  overflow: hidden;
}

.detail-card-top {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px 20px;
  padding: 20px 24px;
}

.title-block {
  flex: 1;
  min-width: 240px;
}

.title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.page-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: var(--color-text-primary);
}

.agent-remark {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--color-text-muted);
  line-height: 1.5;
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
}

.status-dot.is-running {
  background: var(--color-profit);
}

.status-dot.is-stopped {
  background: var(--color-text-disabled);
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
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

.action-btn--stop:hover {
  color: var(--color-warning) !important;
  background: var(--color-warning-bg) !important;
  border-color: var(--color-warning-border) !important;
}

.detail-card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding: 12px 24px;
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
</style>
