<template>
  <el-container class="main-layout">
    <div class="aside-placeholder" :style="{ width: placeholderWidth }" />
    <el-aside
      :width="asideWidth"
      class="aside"
      :class="{
        'aside--collapsed': collapsed,
        'aside--floating': isFloating,
      }"
      @mouseenter="handleMouseEnter"
      @mouseleave="handleMouseLeave"
    >
      <div class="logo">
        <div class="logo-mark">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
            <path d="M12 2L2 7l10 5 10-5-10-5z" fill="#2563EB" />
            <path d="M2 17l10 5 10-5" stroke="#2563EB" stroke-width="2" fill="none" />
            <path d="M2 12l10 5 10-5" stroke="#2563EB" stroke-width="2" fill="none" />
          </svg>
        </div>
        <span class="logo-text">QuantTrader</span>
      </div>
      <el-menu
        ref="menuRef"
        :default-active="activeMenu"
        :default-openeds="initialOpeneds"
        :collapse="false"
        :collapse-transition="false"
        :unique-opened="false"
        router
        class="aside-menu"
        @open="handleSubMenuOpen"
        @close="handleSubMenuClose"
      >
        <el-menu-item index="/market">
          <el-icon><Histogram /></el-icon>
          <template #title><span class="menu-label">大盘走势</span></template>
        </el-menu-item>

        <el-menu-item index="/assistant">
          <el-icon><ChatDotRound /></el-icon>
          <template #title><span class="menu-label">智能助手</span></template>
        </el-menu-item>

        <!-- 工作台 -->
        <el-menu-item index="/dashboard">
          <el-icon><DataLine /></el-icon>
          <template #title><span class="menu-label">工作台</span></template>
        </el-menu-item>

        <!-- 交易中心 -->
        <el-sub-menu index="trade">
          <template #title>
            <el-icon><Briefcase /></el-icon>
            <span class="menu-label">交易中心</span>
          </template>
          <el-menu-item index="/agents">
            <el-icon><Cpu /></el-icon>
            <template #title><span class="menu-label">Agent 交易</span></template>
          </el-menu-item>
          <el-menu-item index="/backtest">
            <el-icon><Timer /></el-icon>
            <template #title><span class="menu-label">模拟回测</span></template>
          </el-menu-item>
          <el-menu-item index="/paper-trading">
            <el-icon><Wallet /></el-icon>
            <template #title><span class="menu-label">模拟盘</span></template>
          </el-menu-item>
          <el-menu-item index="/trading-accounts">
            <el-icon><CreditCard /></el-icon>
            <template #title><span class="menu-label">交易账号管理</span></template>
          </el-menu-item>
          <el-menu-item index="/trade-trajectory">
            <el-icon><Guide /></el-icon>
            <template #title><span class="menu-label">交易轨迹</span></template>
          </el-menu-item>
        </el-sub-menu>

        <!-- 数据分析 -->
        <el-sub-menu index="analysis">
          <template #title>
            <el-icon><DataAnalysis /></el-icon>
            <span class="menu-label">数据分析</span>
          </template>
          <el-menu-item index="/opportunity-analysis">
            <el-icon><Opportunity /></el-icon>
            <template #title><span class="menu-label">机会分析</span></template>
          </el-menu-item>
          <el-menu-item index="/analytics">
            <el-icon><PieChart /></el-icon>
            <template #title><span class="menu-label">收益分析</span></template>
          </el-menu-item>
          <el-menu-item index="/position-analysis">
            <el-icon><DataBoard /></el-icon>
            <template #title><span class="menu-label">持仓分析</span></template>
          </el-menu-item>
          <el-menu-item index="/deep-research">
            <el-icon><Compass /></el-icon>
            <template #title><span class="menu-label">深度研判</span></template>
          </el-menu-item>
          <el-menu-item index="/technical-analysis">
            <el-icon><TrendCharts /></el-icon>
            <template #title><span class="menu-label">技术指标分析</span></template>
          </el-menu-item>
          <el-menu-item index="/news-intelligence">
            <el-icon><Reading /></el-icon>
            <template #title><span class="menu-label">消息面分析</span></template>
          </el-menu-item>
        </el-sub-menu>

        <!-- 工具 -->
        <el-sub-menu index="tools">
          <template #title>
            <el-icon><ToolsIcon /></el-icon>
            <span class="menu-label">工具</span>
          </template>
          <el-menu-item index="/data-monitor">
            <el-icon><Aim /></el-icon>
            <template #title><span class="menu-label">数据监控</span></template>
          </el-menu-item>
        </el-sub-menu>

        <!-- 系统管理 -->
        <el-sub-menu index="system">
          <template #title>
            <el-icon><Setting /></el-icon>
            <span class="menu-label">系统管理</span>
          </template>
          <el-menu-item index="/users">
            <el-icon><User /></el-icon>
            <template #title><span class="menu-label">用户管理</span></template>
          </el-menu-item>
          <el-menu-item index="/exchange-accounts">
            <el-icon><Connection /></el-icon>
            <template #title><span class="menu-label">交易所配置</span></template>
          </el-menu-item>
          <el-menu-item index="/llm-monitor">
            <el-icon><Odometer /></el-icon>
            <template #title><span class="menu-label">LLM 监控</span></template>
          </el-menu-item>
          <el-menu-item index="/model-management">
            <el-icon><Cpu /></el-icon>
            <template #title><span class="menu-label">模型管理</span></template>
          </el-menu-item>
          <el-menu-item index="/message-push">
            <el-icon><Bell /></el-icon>
            <template #title><span class="menu-label">消息推送</span></template>
          </el-menu-item>
        </el-sub-menu>
      </el-menu>
      <div class="aside-footer">
        <div
          class="collapse-trigger"
          :class="{ 'is-pinned': pinned }"
          :title="pinned ? '取消固定（恢复悬浮展开）' : '固定展开侧边栏'"
          @click="togglePin"
        >
          <el-icon class="trigger-icon">
            <Fold v-if="pinned" />
            <Expand v-else />
          </el-icon>
          <span class="menu-label trigger-label">{{ pinned ? '取消固定' : '固定展开' }}</span>
        </div>
      </div>
    </el-aside>
    <el-container direction="vertical">
      <el-header class="header">
        <div class="header-left">
          <el-breadcrumb separator="/" class="breadcrumb">
            <el-breadcrumb-item :to="{ path: '/' }">首页</el-breadcrumb-item>
            <el-breadcrumb-item v-if="currentTitle">{{ currentTitle }}</el-breadcrumb-item>
          </el-breadcrumb>
        </div>
        <div class="header-right">
          <span class="username">{{ userStore.user?.username }}</span>
          <el-dropdown trigger="click" @command="handleCommand">
            <span class="avatar-wrap">
              <el-icon class="avatar-icon"><UserFilled /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile">个人中心</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>
      <el-main class="main">
        <router-view v-slot="{ Component }">
          <transition name="page-fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { MenuInstance } from 'element-plus'
import {
  DataLine,
  ChatDotRound,
  User,
  Connection,
  TrendCharts,
  Cpu,
  CreditCard,
  PieChart,
  Histogram,
  Expand,
  Fold,
  UserFilled,
  Briefcase,
  DataAnalysis,
  DataBoard,
  Setting,
  Timer,
  Odometer,
  Reading,
  Wallet,
  Bell,
  Aim,
  Compass,
  Guide,
  Opportunity,
  Tools as ToolsIcon,
} from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'

const SIDEBAR_COLLAPSED_WIDTH = '68px'
const SIDEBAR_EXPANDED_WIDTH = '230px'
const SIDEBAR_PINNED_STORAGE_KEY = 'quanttrader_sidebar_pinned'
const ALL_SUBMENUS = ['trade', 'analysis', 'tools', 'system'] as const
const HOVER_OPEN_DELAY_MS = 50
const HOVER_CLOSE_DELAY_MS = 160

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const menuRef = ref<MenuInstance>()
const pinned = ref(readPinnedState())
const hovered = ref(false)

let enterTimer: ReturnType<typeof setTimeout> | null = null
let leaveTimer: ReturnType<typeof setTimeout> | null = null
let isSyncingSubMenus = false

function readPinnedState(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_PINNED_STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

function writePinnedState(value: boolean) {
  try {
    window.localStorage.setItem(SIDEBAR_PINNED_STORAGE_KEY, String(value))
  } catch {
    // ignore storage errors
  }
}

const isExpanded = computed(() => pinned.value || hovered.value)
const collapsed = computed(() => !isExpanded.value)
const isFloating = computed(() => !pinned.value && hovered.value)
const asideWidth = computed(() => (isExpanded.value ? SIDEBAR_EXPANDED_WIDTH : SIDEBAR_COLLAPSED_WIDTH))
const placeholderWidth = computed(() => (pinned.value ? SIDEBAR_EXPANDED_WIDTH : SIDEBAR_COLLAPSED_WIDTH))

const activeMenu = computed(() => {
  const p = route.path
  if (p.startsWith('/technical-analysis')) return '/technical-analysis'
  return p
})
const currentTitle = computed(() => (route.meta.title as string) ?? '')

const defaultOpeneds = computed<string[]>(() => {
  const path = route.path
  if (['/agents', '/backtest', '/paper-trading', '/trading-accounts', '/positions', '/orders', '/trade-trajectory'].some(p => path.startsWith(p))) {
    return ['trade']
  }
  if (['/opportunity-analysis', '/analytics', '/position-analysis', '/deep-research', '/technical-analysis', '/news-intelligence'].some(p => path.startsWith(p))) {
    return ['analysis']
  }
  if (path.startsWith('/data-monitor')) return ['tools']
  if (['/users', '/exchange-accounts', '/llm-monitor', '/model-management', '/message-push'].includes(path)) {
    return ['system']
  }
  return []
})

const openedSubMenus = ref<string[]>([...defaultOpeneds.value])
const initialOpeneds = pinned.value ? [...defaultOpeneds.value] : []

function clearHoverTimers() {
  if (enterTimer) {
    clearTimeout(enterTimer)
    enterTimer = null
  }
  if (leaveTimer) {
    clearTimeout(leaveTimer)
    leaveTimer = null
  }
}

function handleMouseEnter() {
  if (leaveTimer) {
    clearTimeout(leaveTimer)
    leaveTimer = null
  }
  if (pinned.value || hovered.value) return
  if (enterTimer) return
  enterTimer = setTimeout(() => {
    enterTimer = null
    hovered.value = true
  }, HOVER_OPEN_DELAY_MS)
}

function handleMouseLeave() {
  if (enterTimer) {
    clearTimeout(enterTimer)
    enterTimer = null
  }
  if (pinned.value) return
  if (leaveTimer) clearTimeout(leaveTimer)
  leaveTimer = setTimeout(() => {
    leaveTimer = null
    hovered.value = false
  }, HOVER_CLOSE_DELAY_MS)
}

function togglePin() {
  clearHoverTimers()
  if (pinned.value) {
    pinned.value = false
    hovered.value = false
  } else {
    pinned.value = true
    hovered.value = false
  }
  writePinnedState(pinned.value)
}

function syncSubMenus(expanded: boolean) {
  const menu = menuRef.value
  if (!menu) return
  isSyncingSubMenus = true
  try {
    if (expanded) {
      for (const index of openedSubMenus.value) {
        menu.open(index)
      }
    } else {
      for (const index of ALL_SUBMENUS) {
        menu.close(index)
      }
    }
  } finally {
    isSyncingSubMenus = false
  }
}

function handleSubMenuOpen(index: string) {
  if (isSyncingSubMenus) return
  if (!isExpanded.value) {
    menuRef.value?.close(index)
    return
  }
  if (!openedSubMenus.value.includes(index)) {
    openedSubMenus.value = [...openedSubMenus.value, index]
  }
}

function handleSubMenuClose(index: string) {
  if (isSyncingSubMenus) return
  openedSubMenus.value = openedSubMenus.value.filter(item => item !== index)
}

watch(defaultOpeneds, (nextOpeneds) => {
  let changed = false
  const merged = [...openedSubMenus.value]
  for (const index of nextOpeneds) {
    if (!merged.includes(index)) {
      merged.push(index)
      changed = true
    }
  }
  if (changed) {
    openedSubMenus.value = merged
  }
  if (isExpanded.value) {
    syncSubMenus(true)
  }
})

watch(isExpanded, (expanded) => {
  syncSubMenus(expanded)
})

onMounted(() => {
  syncSubMenus(isExpanded.value)
  nextTick(() => {
    if (!isExpanded.value) {
      syncSubMenus(false)
    }
  })
})

onBeforeUnmount(() => {
  clearHoverTimers()
})

function handleCommand(cmd: string) {
  if (cmd === 'logout') {
    userStore.logout()
    router.push('/login')
  } else if (cmd === 'profile') {
    router.push('/profile')
  }
}
</script>

<style scoped>
.main-layout {
  position: relative;
  height: 100vh;
  width: 100%;
  max-width: 100vw;
  overflow: hidden;
  background: var(--color-bg-base);
}

/* ---- 侧边栏占位（防止悬浮展开时挤压右侧内容） ---- */
.aside-placeholder {
  flex-shrink: 0;
  height: 100%;
  transition: width 0.24s cubic-bezier(0.2, 0, 0, 1);
}

/* ---- 侧边栏 ---- */
.aside {
  position: absolute;
  top: 0;
  left: 0;
  bottom: 0;
  z-index: 500;
  background: #FFFFFF;
  border-right: 1px solid var(--color-border);
  transition:
    width 0.24s cubic-bezier(0.2, 0, 0, 1),
    box-shadow 0.24s ease,
    border-color 0.24s ease;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  will-change: width;
}

.aside--floating {
  box-shadow: 8px 0 28px rgba(15, 23, 42, 0.1), 1px 0 0 rgba(15, 23, 42, 0.04);
  border-right-color: var(--color-border);
}

.logo {
  height: 64px;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 18px;
  border-bottom: 1px solid var(--color-border);
  flex-shrink: 0;
  overflow: hidden;
}
.logo-mark {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
}
.logo-text {
  font-weight: 700;
  font-size: 16px;
  color: var(--color-text-primary);
  white-space: nowrap;
  letter-spacing: -0.02em;
  opacity: 1;
  transform: translateX(0);
  transition: opacity 0.18s ease, transform 0.22s cubic-bezier(0.2, 0, 0, 1);
}
.aside--collapsed .logo-text {
  opacity: 0;
  transform: translateX(-6px);
  pointer-events: none;
}

.aside-menu {
  flex: 1;
  width: 100%;
  border-right: none;
  background: transparent !important;
  padding: 12px 8px;
  overflow-y: auto;
  overflow-x: hidden;
  --el-menu-base-level-padding: 16px;
}

.aside--collapsed .aside-menu {
  scrollbar-width: none;
}
.aside--collapsed .aside-menu::-webkit-scrollbar {
  display: none;
}

.aside-menu :deep(.el-menu-item) {
  height: 44px;
  line-height: 44px;
  margin-bottom: 2px;
  padding-left: 16px !important;
  padding-right: 16px !important;
  border-radius: var(--radius-md);
  color: var(--color-text-muted);
  transition: background var(--transition-fast), color var(--transition-fast);
  font-size: var(--font-size-nav, 14px);
  overflow: hidden;
}

.aside-menu :deep(.el-menu-item:hover) {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.aside-menu :deep(.el-menu-item.is-active) {
  background: var(--color-primary-ghost) !important;
  color: var(--color-primary) !important;
  font-weight: 600;
  position: relative;
}
.aside-menu :deep(.el-menu-item.is-active::before),
.aside--collapsed .aside-menu :deep(.el-sub-menu.is-active > .el-sub-menu__title::before) {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 2px;
  border-radius: 0 2px 2px 0;
  background: var(--color-primary);
}

.aside-menu :deep(.el-menu-item .el-icon),
.aside-menu :deep(.el-sub-menu__title .el-icon:not(.el-sub-menu__icon-arrow)) {
  width: 20px;
  margin-right: 10px;
  flex-shrink: 0;
  font-size: 18px;
}

.menu-label {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  opacity: 1;
  transition: opacity 0.16s ease;
}

.aside--collapsed .menu-label {
  opacity: 0;
  pointer-events: none;
}

/* 子菜单样式 */
.aside-menu :deep(.el-sub-menu) {
  margin-bottom: 2px;
}

.aside-menu :deep(.el-sub-menu__title) {
  height: 44px;
  line-height: 44px;
  padding-left: 16px !important;
  padding-right: 32px !important;
  border-radius: var(--radius-md);
  color: var(--color-text-muted);
  transition: background var(--transition-fast), color var(--transition-fast);
  font-size: var(--font-size-nav, 14px);
  overflow: hidden;
  position: relative;
}

.aside-menu :deep(.el-sub-menu__title:hover) {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.aside-menu :deep(.el-sub-menu__title .el-sub-menu__icon-arrow) {
  right: 14px;
  opacity: 1;
  transition: transform 0.24s ease, opacity 0.14s ease;
}

.aside--collapsed .aside-menu :deep(.el-sub-menu__title .el-sub-menu__icon-arrow) {
  opacity: 0;
  pointer-events: none;
}

.aside-menu :deep(.el-sub-menu.is-opened > .el-sub-menu__title) {
  color: var(--color-text-primary);
}

.aside-menu :deep(.el-sub-menu.is-active > .el-sub-menu__title) {
  color: var(--color-primary);
  font-weight: 600;
}

.aside--collapsed .aside-menu :deep(.el-sub-menu.is-active > .el-sub-menu__title) {
  background: var(--color-primary-ghost);
  color: var(--color-primary);
}

.aside-menu :deep(.el-sub-menu .el-menu) {
  background: transparent !important;
  opacity: 1;
  transition: opacity 0.14s ease;
}

.aside--collapsed .aside-menu :deep(.el-sub-menu .el-menu) {
  opacity: 0;
  pointer-events: none;
}

.aside-menu :deep(.el-sub-menu .el-menu-item) {
  height: 40px;
  line-height: 40px;
  padding-left: 46px !important;
  padding-right: 12px !important;
  font-size: 13px;
}

.aside-menu :deep(.el-sub-menu .el-menu-item .el-icon) {
  width: 18px;
  margin-right: 8px;
  font-size: 16px;
}

.aside-footer {
  padding: 12px 8px;
  border-top: 1px solid var(--color-border);
  flex-shrink: 0;
}
.collapse-trigger {
  display: flex;
  align-items: center;
  height: 38px;
  padding: 0 16px;
  gap: 10px;
  border-radius: var(--radius-md);
  cursor: pointer;
  color: var(--color-text-muted);
  transition: background var(--transition-fast), color var(--transition-fast);
  overflow: hidden;
  user-select: none;
}
.collapse-trigger:hover {
  background: var(--color-bg-hover);
  color: var(--color-primary);
}
.collapse-trigger.is-pinned {
  color: var(--color-primary);
}
.trigger-icon {
  width: 20px;
  flex-shrink: 0;
  font-size: 18px;
}
.trigger-label {
  font-size: 13px;
  font-weight: 500;
}

/* ---- 顶栏 ---- */
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  height: 64px;
  background: #FFFFFF;
  border-bottom: 1px solid var(--color-border);
}

.header-left {
  display: flex;
  align-items: center;
  gap: 16px;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 16px;
}

.username {
  font-size: var(--font-size-body);
  color: var(--color-text-secondary);
  font-weight: 500;
}

.avatar-wrap {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: var(--color-primary);
  cursor: pointer;
  transition: box-shadow var(--transition-fast);
}
.avatar-wrap:hover {
  box-shadow: var(--shadow-glow);
}
.avatar-icon {
  font-size: 18px;
  color: #fff;
}

/* ---- 内容区 ---- */
.main {
  background: var(--color-bg-base);
  padding: 0;
  overflow: auto;
  min-width: 0;
}

.main-layout :deep(.el-container) {
  min-width: 0;
}

/* ---- 过渡动画 ---- */
.page-fade-enter-active,
.page-fade-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}
.page-fade-enter-from {
  opacity: 0;
  transform: translateY(8px);
}
.page-fade-leave-to {
  opacity: 0;
}
</style>



