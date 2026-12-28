<template>
  <div class="agent-workspace">
    <div class="workspace-main">
      <template v-if="agents.length === 0 && !loadingAgents">
        <div class="empty-workspace">
          <div class="empty-content">
            <div class="empty-icon">🤖</div>
            <h2 class="empty-title">您还没有创建任何 CIO 交易 Agent</h2>
            <p class="empty-desc">
              以首席投资官（CIO）方式制定长短期作战计划表、规划资金与盈利目标<br>
              零 Token 高频守望点位、自动分批止盈移保本，并在平仓后自动复盘沉淀纪律
            </p>
            <el-button type="primary" size="large" @click="openCreateDialog">
              + 创建第一个 Agent
            </el-button>
            <p class="empty-tip">
              💡 建议先配置交易所 API →
              <router-link to="/exchange-accounts" class="tip-link">去配置</router-link>
            </p>
          </div>
        </div>
      </template>

      <template v-else>
        <AgentMonitor
          ref="monitorRef"
          :agent-id="activeAgentId"
          @open-strategy="openStrategyDialog"
          @edit-agent="activeAgent && openEditDialog(activeAgent)"
          @delete-agent="activeAgent && handleDeleteActive(activeAgent)"
          @create-agent="openCreateDialog"
          @refresh="fetchAgents"
        >
          <template #switcher>
            <div class="inline-agent-switcher">
              <el-select
                :model-value="activeAgentId || ''"
                filterable
                placeholder="切换 Agent..."
                :loading="loadingAgents"
                class="agent-switcher-select"
                popper-class="agent-switcher-popper"
                @change="handleSelectById"
              >
                <template #prefix>
                  <span
                    v-if="activeAgent"
                    class="select-status-dot"
                    :class="activeAgent.status === 'running' ? 'is-running' : 'is-stopped'"
                  />
                </template>
                <template #header>
                  <div class="switcher-dropdown-header">
                    <el-radio-group v-model="statusFilter" size="small">
                      <el-radio-button value="">全部 {{ agents.length }}</el-radio-button>
                      <el-radio-button value="running">运行中 {{ runningCount }}</el-radio-button>
                      <el-radio-button value="stopped">已停止 {{ stoppedCount }}</el-radio-button>
                    </el-radio-group>
                  </div>
                </template>
                <el-option
                  v-for="item in filteredAgents"
                  :key="item.id"
                  :label="item.name"
                  :value="item.id"
                >
                  <div class="agent-option-row" :class="{ 'is-pinned-row': item.isPinned }">
                    <div class="agent-option-main">
                      <span
                        class="select-status-dot"
                        :class="item.status === 'running' ? 'is-running' : 'is-stopped'"
                      />
                      <span class="agent-option-name">{{ item.name }}</span>
                      <span v-if="item.isPinned" class="pinned-mini-pill">默认</span>
                      <span
                        class="env-mini-pill"
                        :class="item.exchangeIsSandbox ? 'is-sandbox' : 'is-live'"
                      >
                        {{ item.exchangeIsSandbox ? '模拟' : '实盘' }}
                      </span>
                    </div>
                    <div class="agent-option-sub">
                      <span v-if="item.strategyConfig?.symbols?.length" class="option-symbols">
                        {{ item.strategyConfig.symbols.slice(0, 2).join('/') }}
                      </span>
                      <el-tooltip
                        :content="item.isPinned ? '已置顶（默认进入），点击取消' : '置顶并设为默认进入'"
                        placement="top"
                        :show-after="250"
                      >
                        <button
                          type="button"
                          class="pin-agent-btn"
                          :class="{ 'is-pinned': item.isPinned }"
                          :disabled="Boolean(pinningAgentId)"
                          @mousedown.stop.prevent
                          @click.stop.prevent="handleTogglePin(item)"
                        >
                          <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true">
                            <path d="M16 12V4h1V2H7v2h1v8l-2 2v2h5.2v6h1.6v-6H18v-2l-2-2z" />
                          </svg>
                        </button>
                      </el-tooltip>
                    </div>
                  </div>
                </el-option>
                <template #footer>
                  <el-button
                    type="primary"
                    link
                    size="small"
                    :icon="Plus"
                    class="switcher-create-btn"
                    @click="openCreateDialog"
                  >
                    新建交易 Agent
                  </el-button>
                </template>
              </el-select>
            </div>
          </template>
        </AgentMonitor>
      </template>
    </div>

    <AgentFormDialog
      v-model="formDialogVisible"
      :edit-id="editAgentId"
      @success="handleFormSuccess"
    />

    <StrategyDialog
      v-model="strategyDialogVisible"
      :agent-id="activeAgentId"
      @success="handleStrategySuccess"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { agentsApi } from '@/api/agents'
import type { AgentListItem, AgentStatus } from '@/api/agents'
import AgentMonitor from './components/AgentMonitor.vue'
import AgentFormDialog from './components/AgentFormDialog.vue'
import StrategyDialog from './components/StrategyDialog.vue'

const route = useRoute()
const router = useRouter()

const loadingAgents = ref(false)
const agents = ref<AgentListItem[]>([])
const activeAgentId = ref<string | null>(null)
const statusFilter = ref<AgentStatus | ''>('')
const monitorRef = ref<InstanceType<typeof AgentMonitor>>()

const formDialogVisible = ref(false)
const editAgentId = ref<string | null>(null)
const strategyDialogVisible = ref(false)
const pinningAgentId = ref<string | null>(null)

const runningCount = computed(() => agents.value.filter((a) => a.status === 'running').length)
const stoppedCount = computed(() => agents.value.filter((a) => a.status !== 'running').length)

const activeAgent = computed(() =>
  agents.value.find((a) => a.id === activeAgentId.value) ?? null
)

function sortAgents(list: AgentListItem[]): AgentListItem[] {
  return [...list].sort((a, b) => {
    const aPinned = a.isPinned ? 1 : 0
    const bPinned = b.isPinned ? 1 : 0
    if (aPinned !== bPinned) return bPinned - aPinned
    if (a.status === 'running' && b.status !== 'running') return -1
    if (b.status === 'running' && a.status !== 'running') return 1
    const aTime = a.lastRunAt ? new Date(a.lastRunAt).getTime() : 0
    const bTime = b.lastRunAt ? new Date(b.lastRunAt).getTime() : 0
    return bTime - aTime
  })
}

const filteredAgents = computed(() => {
  let list = [...agents.value]
  if (statusFilter.value) {
    list = list.filter((a) => a.status === statusFilter.value)
  }
  return sortAgents(list)
})

async function fetchAgents() {
  loadingAgents.value = true
  try {
    const res = await agentsApi.getList()
    agents.value = res.list || []
  } catch (e: any) {
    ElMessage.error(e?.message ?? '加载列表失败')
    agents.value = []
  } finally {
    loadingAgents.value = false
  }
}

function getDefaultAgentId(): string | null {
  if (agents.value.length === 0) return null
  const sorted = sortAgents(agents.value)
  return sorted[0]?.id ?? null
}

async function handleTogglePin(agent: AgentListItem) {
  if (pinningAgentId.value) return
  const nextPinned = !agent.isPinned
  pinningAgentId.value = agent.id
  try {
    await agentsApi.setPinned(agent.id, nextPinned)
    agents.value = agents.value.map((a) => ({
      ...a,
      isPinned: nextPinned ? a.id === agent.id : a.id === agent.id ? false : Boolean(a.isPinned),
    }))
    ElMessage.success(
      nextPinned ? `已将「${agent.name}」置顶并设为默认进入` : `已取消「${agent.name}」的置顶`
    )
  } catch (e: any) {
    ElMessage.error(e?.message ?? '更新置顶状态失败')
  } finally {
    pinningAgentId.value = null
  }
}

function handleSelectById(id: string) {
  if (!id || id === activeAgentId.value) return
  activeAgentId.value = id
  router.replace({ path: `/agents/${id}` })
}

function openCreateDialog() {
  editAgentId.value = null
  formDialogVisible.value = true
}

function openEditDialog(agent: AgentListItem) {
  editAgentId.value = agent.id
  formDialogVisible.value = true
}

async function handleDeleteActive(agent: AgentListItem) {
  if (agent.status === 'running') {
    ElMessage.warning('请先停止 Agent 再删除')
    return
  }
  try {
    await ElMessageBox.confirm(`确定删除 Agent「${agent.name}」吗？`, '删除确认', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await agentsApi.delete(agent.id)
    ElMessage.success('已删除')
    await handleAgentDeleted(agent.id)
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.message ?? '删除失败')
    }
  }
}

function openStrategyDialog() {
  strategyDialogVisible.value = true
}

async function handleFormSuccess() {
  await fetchAgents()
  if (!activeAgentId.value && agents.value.length > 0) {
    const defaultId = getDefaultAgentId()
    if (defaultId) {
      activeAgentId.value = defaultId
      router.replace({ path: `/agents/${defaultId}` })
    }
  }
  monitorRef.value?.refresh()
}

async function handleAgentDeleted(agentId: string) {
  await fetchAgents()
  if (activeAgentId.value !== agentId && agents.value.some((agent) => agent.id === activeAgentId.value)) {
    return
  }
  const defaultId = getDefaultAgentId()
  activeAgentId.value = defaultId
  if (defaultId) {
    router.replace({ path: `/agents/${defaultId}` })
  } else {
    router.replace({ path: '/agents' })
  }
}

async function handleStrategySuccess() {
  monitorRef.value?.refresh()
}

function syncRouteToActive() {
  const idFromRoute = route.params.id as string | undefined
  if (idFromRoute) {
    activeAgentId.value = idFromRoute
  } else if (agents.value.length > 0) {
    const defaultId = getDefaultAgentId()
    if (defaultId) {
      activeAgentId.value = defaultId
      router.replace({ path: `/agents/${defaultId}` })
    }
  }
}

watch(
  () => route.params.id,
  (id) => {
    if (id) {
      activeAgentId.value = id as string
    } else if (agents.value.length > 0) {
      const defaultId = getDefaultAgentId()
      if (defaultId) {
        activeAgentId.value = defaultId
        router.replace({ path: `/agents/${defaultId}` })
      }
    }
  }
)

onMounted(async () => {
  await fetchAgents()
  await nextTick()
  syncRouteToActive()
})
</script>

<style scoped>
.agent-workspace {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 70px);
  background: var(--color-bg-base);
  overflow: hidden;
}

.workspace-main {
  flex: 1;
  min-width: 0;
  padding: 16px 20px 24px;
  overflow: auto;
}

.inline-agent-switcher {
  display: flex;
  align-items: center;
}

.agent-switcher-select {
  width: 220px;
}

.agent-switcher-select :deep(.el-select__wrapper) {
  font-weight: 600;
  font-size: 14px;
  border-radius: 8px;
  box-shadow: 0 0 0 1px var(--color-border-strong) inset;
}

.switcher-dropdown-header {
  display: flex;
  justify-content: center;
  padding: 2px 0;
}

.switcher-create-btn {
  width: 100%;
  justify-content: center;
  font-weight: 600;
}

.select-status-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.select-status-dot.is-running {
  background: var(--color-profit, #16a34a);
  box-shadow: 0 0 0 3px rgba(22, 163, 74, 0.18);
}

.select-status-dot.is-stopped {
  background: #94a3b8;
}

.agent-option-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
}

.agent-option-main {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.agent-option-name {
  font-weight: 600;
  color: var(--color-text-primary);
}

.env-mini-pill {
  font-size: 10px;
  line-height: 1.3;
  padding: 1px 5px;
  border-radius: 4px;
  font-weight: 600;
}

.env-mini-pill.is-sandbox {
  background: var(--color-warning-bg, #fffbeb);
  color: var(--color-warning, #d97706);
}

.env-mini-pill.is-live {
  background: var(--color-loss-bg, #fef2f2);
  color: var(--color-loss, #dc2626);
}

.pinned-mini-pill {
  font-size: 10px;
  line-height: 1.3;
  padding: 1px 5px;
  border-radius: 4px;
  font-weight: 600;
  background: rgba(37, 99, 235, 0.12);
  color: #2563eb;
  flex-shrink: 0;
}

.agent-option-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--color-text-muted);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.pin-agent-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: none;
  border-radius: 5px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  opacity: 0.45;
  transform: rotate(35deg);
  transition: all 0.15s ease;
}

.agent-option-row:hover .pin-agent-btn {
  opacity: 0.9;
}

.pin-agent-btn:hover {
  background: rgba(37, 99, 235, 0.1);
  color: #2563eb;
  opacity: 1;
  transform: rotate(0deg);
}

.pin-agent-btn.is-pinned {
  opacity: 1;
  color: #2563eb;
  background: rgba(37, 99, 235, 0.12);
  transform: rotate(0deg);
}

.pin-agent-btn.is-pinned:hover {
  background: rgba(37, 99, 235, 0.2);
}

.pin-agent-btn:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.empty-workspace {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--color-bg-card);
  border-radius: var(--radius-lg);
  border: 1px solid var(--color-border);
}

.empty-content {
  text-align: center;
  max-width: 420px;
  padding: 40px;
}

.empty-icon {
  font-size: 56px;
  margin-bottom: 20px;
}

.empty-title {
  margin: 0 0 12px;
  font-size: 20px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.empty-desc {
  margin: 0 0 24px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.empty-tip {
  margin: 20px 0 0;
  font-size: 13px;
  color: var(--color-text-muted);
}

.tip-link {
  color: var(--color-primary);
  text-decoration: none;
}

.tip-link:hover {
  text-decoration: underline;
}
</style>
