<template>
  <div class="common-layout">
    <el-container class="layout-root">
      <el-aside :width="layoutStore.fold ? '64px' : '220px'" class="layout-aside">
        <Aside></Aside>
      </el-aside>
      <el-container class="layout-body">
        <el-header class="main-header">
          <div class="header-left">
            <el-icon class="fold-icon" @click="layoutStore.toggleFold">
              <Fold v-if="!layoutStore.fold" />
              <Expand v-else />
            </el-icon>
            <span class="header-title">{{ pageTitle }}</span>
          </div>
          <div class="header-right">
            <el-tag v-if="debugSettings.skipDrawingBinding" type="warning" effect="light" round>
              微调调试已开启
            </el-tag>

            <!-- 全局 CAN 连接状态胶囊（替换旧串口连接测试） -->
            <button
              type="button"
              class="can-status-pill"
              :class="`is-${canStatusStore.meta.tone}`"
              :title="canStatusStore.meta.summary"
              @click="canStatusStore.openDetail"
            >
              <span class="can-status-dot" :class="{ pulsing: canStatusStore.isFailed }"></span>
              <span class="can-status-text">{{ canStatusStore.meta.label }}</span>
            </button>

            <el-divider direction="vertical" class="header-divider" />

            <el-dropdown trigger="click" @command="handleUserCommand">
              <div class="user-chip">
                <el-avatar :size="30" :src="userStore.avatar || ''" class="header-avatar">
                  <el-icon><User /></el-icon>
                </el-avatar>
                <span class="header-nickname">{{ userStore.nickname || userStore.account }}</span>
                <el-icon class="chip-arrow"><ArrowDown /></el-icon>
              </div>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="profile">
                    <el-icon><Setting /></el-icon>个人中心
                  </el-dropdown-item>
                  <el-dropdown-item divided command="logout">
                    <el-icon><SwitchButton /></el-icon>退出登录
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </el-header>

        <el-main class="layout-main">
          <router-view v-slot="{ Component }">
            <transition name="fade-slide" mode="out-in">
              <component :is="Component" />
            </transition>
          </router-view>
        </el-main>
      </el-container>
    </el-container>

    <!-- 全局 CAN 连接失败弹窗（仅在进入故障态时弹一次，5s 重发不刷屏，恢复自动关） -->
    <el-dialog
      v-model="canStatusStore.popupVisible"
      width="480px"
      align-center
      class="can-fault-modal"
      :close-on-click-modal="false"
    >
      <template #header>
        <div class="can-modal-header is-danger">
          <span class="can-modal-badge">
            <el-icon :size="18"><WarningFilled /></el-icon>
          </span>
          <div>
            <div class="can-modal-title">CAN 总线连接失败</div>
            <div class="can-modal-sub">总线级通信异常 · 所有轴的实时反馈与控制均可能中断</div>
          </div>
        </div>
      </template>

      <div class="can-fault-body">
        <div class="can-fault-main-msg">
          {{ canStatusStore.meta.summary }}
        </div>
        <div class="can-fault-meta-grid">
          <div class="meta-cell">
            <span class="meta-label">CAN 通道</span>
            <span class="meta-value">{{ canStatusStore.snapshot?.channel ?? '—' }}</span>
          </div>
          <div class="meta-cell">
            <span class="meta-label">最近上报时间</span>
            <span class="meta-value">{{ canStatusStore.updatedTimeText }}</span>
          </div>
          <div v-if="canStatusStore.snapshot?.detail" class="meta-cell meta-cell-full">
            <span class="meta-label">底层明细</span>
            <span class="meta-value mono">{{ canStatusStore.snapshot.detail }}</span>
          </div>
        </div>
        <div class="can-fault-tips">
          请检查工控机 USB-CAN 线缆连接或更换 USB 端口重试；恢复正常后系统将自动关闭本提示并切回绿色状态。
        </div>
      </div>

      <template #footer>
        <div class="can-modal-footer">
          <el-button :loading="canStatusStore.loading" @click="canStatusStore.fetchSnapshot">
            立即刷新状态
          </el-button>
          <el-button type="danger" @click="canStatusStore.dismissPopup">
            知道了（顶栏保留红灯提示）
          </el-button>
        </div>
      </template>
    </el-dialog>

    <!-- 点击顶栏 CAN 胶囊展开的状态详情弹窗 -->
    <el-dialog
      v-model="canStatusStore.detailVisible"
      title="CAN 总线与 ROS 连接状态"
      width="480px"
      align-center
    >
      <div class="can-detail-box">
        <div class="can-detail-hero" :class="`is-${canStatusStore.meta.tone}`">
          <span class="can-status-dot" :class="{ pulsing: canStatusStore.isFailed }"></span>
          <div class="can-detail-hero-text">
            <strong>{{ canStatusStore.meta.label }}</strong>
            <p>{{ canStatusStore.meta.summary }}</p>
          </div>
        </div>

        <el-descriptions :column="2" border size="small" class="can-detail-desc">
          <el-descriptions-item label="运行模式">
            {{ canStatusStore.snapshot?.mode === 'mock' ? '模拟模式' : '真实设备' }}
          </el-descriptions-item>
          <el-descriptions-item label="rosbridge 通道">
            {{ canStatusStore.snapshot?.ros_connected ? '已连通' : '未连通' }}
          </el-descriptions-item>
          <el-descriptions-item label="CAN 通道">
            {{ canStatusStore.snapshot?.channel ?? '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="更新时间">
            {{ canStatusStore.updatedTimeText }}
          </el-descriptions-item>
          <el-descriptions-item label="判定依据" :span="2">
            {{ canStatusStore.meta.sourceNote }}
          </el-descriptions-item>
          <el-descriptions-item v-if="canStatusStore.snapshot?.detail" label="底层明细" :span="2">
            <span class="mono">{{ canStatusStore.snapshot.detail }}</span>
          </el-descriptions-item>
        </el-descriptions>

        <el-alert
          v-if="canStatusStore.lastError"
          type="warning"
          :title="canStatusStore.lastError"
          :closable="false"
          show-icon
          style="margin-top: 12px"
        />
      </div>

      <template #footer>
        <el-button :loading="canStatusStore.loading" @click="canStatusStore.fetchSnapshot">
          刷新状态
        </el-button>
        <el-button type="primary" @click="canStatusStore.detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script lang="ts" setup>
import { computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import {
  Fold,
  Expand,
  User,
  ArrowDown,
  Setting,
  SwitchButton,
  WarningFilled,
} from '@element-plus/icons-vue'
import Aside from '../Main/AsidePage.vue'
import { useLayoutSettingStore } from '@/stores/layoutSetting'
import { useUserStore } from '@/stores/user'
import { useDebugSettingsStore } from '@/stores/debugSettings'
import { useCanStatusStore } from '@/stores/canStatus'
import { useFineTuningSessionStore } from '@/stores/fineTuningSession'
import { ElMessageBox } from 'element-plus'

const router = useRouter()
const route = useRoute()
const layoutStore = useLayoutSettingStore()
const userStore = useUserStore()
const debugSettings = useDebugSettingsStore()
const canStatusStore = useCanStatusStore()
const fineTuningSessionStore = useFineTuningSessionStore()

const routeTitles: Record<string, string> = {
  '/Dashboard': '首页仪表盘',
  '/HardWorkPage': '设备信息管理',
  '/ModuleManagement': '机械臂联调与微调',
  '/FineTuningPage': '机械臂联调与微调',
  '/DrawingManage': '图纸管理',
  '/WorkflowManage': '工作流管理',
  '/TaskManagement': '任务管理',
  '/UserManagement': '用户管理',
  '/Profile': '个人中心',
  '/RosTestPage': 'ROS 联调测试',
}

const pageTitle = computed(() => routeTitles[route.path] || '')

const handleConnectionSettingsChanged = () => {
  void canStatusStore.fetchSnapshot()
}

onMounted(() => {
  void canStatusStore.start()
  window.addEventListener('ros-connection-changed', handleConnectionSettingsChanged)
})

onBeforeUnmount(() => {
  window.removeEventListener('ros-connection-changed', handleConnectionSettingsChanged)
  canStatusStore.stop()
})

const handleUserCommand = (command: string | number | object) => {
  if (command === 'profile') {
    router.push('/Profile')
  } else if (command === 'logout') {
    handleLogout()
  }
}

const handleLogout = async () => {
  try {
    await ElMessageBox.confirm('确定要退出登录吗？', '提示', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }

  canStatusStore.stop()
  fineTuningSessionStore.clearTabWorkflow()
  userStore.clearUser()
  router.replace('/login')
}
</script>

<style>
.common-layout {
  height: 100%;
  width: 100%;
}

.common-layout .layout-root {
  height: 100%;
}

.common-layout .layout-aside {
  transition: width 0.3s ease;
  overflow: hidden;
}

.common-layout .layout-body {
  height: 100%;
  background: var(--mes-bg);
}

.common-layout .el-header {
  padding: 0;
  height: 60px;
}

.main-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: rgba(255, 255, 255, 0.88);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--mes-border);
  padding: 0 20px;
  position: sticky;
  top: 0;
  z-index: 10;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 14px;
}

.fold-icon {
  font-size: 20px;
  cursor: pointer;
  color: var(--mes-text-sub);
  transition: color 0.2s, transform 0.2s;
  padding: 6px;
  border-radius: 8px;
}

.fold-icon:hover {
  color: var(--mes-primary);
  background: var(--el-color-primary-light-9);
}

.header-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--mes-text-title);
  letter-spacing: 0.2px;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--mes-text-main);
  font-size: 14px;
}

/* 顶栏 CAN 状态胶囊 */
.can-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 13px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.2s ease;
  font-family: inherit;
}

.can-status-pill.is-success {
  background: #ecfdf5;
  border-color: #bbf7d0;
  color: #15803d;
}
.can-status-pill.is-success:hover {
  background: #dcfce7;
}

.can-status-pill.is-danger {
  background: #fef2f2;
  border-color: #fecaca;
  color: #b91c1c;
  box-shadow: 0 0 0 3px rgba(220, 38, 38, 0.1);
}
.can-status-pill.is-danger:hover {
  background: #fee2e2;
}

.can-status-pill.is-info {
  background: #f8fafc;
  border-color: #cbd5e1;
  color: #475569;
}
.can-status-pill.is-info:hover {
  background: #f1f5f9;
}

.can-status-pill.is-primary {
  background: #eff6ff;
  border-color: #bfdbfe;
  color: #1d4ed8;
}
.can-status-pill.is-primary:hover {
  background: #dbeafe;
}

.can-status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: currentColor;
}

.can-status-dot.pulsing {
  animation: canPulse 1.4s ease-in-out infinite;
}

@keyframes canPulse {
  0%, 100% {
    box-shadow: 0 0 0 0 rgba(220, 38, 38, 0.55);
  }
  50% {
    box-shadow: 0 0 0 6px rgba(220, 38, 38, 0);
  }
}

.can-modal-header {
  display: flex;
  align-items: center;
  gap: 12px;
}

.can-modal-badge {
  width: 38px;
  height: 38px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: #fee2e2;
  color: #dc2626;
  flex-shrink: 0;
}

.can-modal-title {
  font-size: 16px;
  font-weight: 700;
  color: #991b1b;
}

.can-modal-sub {
  font-size: 12.5px;
  color: #64748b;
  margin-top: 2px;
}

.can-fault-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.can-fault-main-msg {
  padding: 14px 16px;
  border-radius: 10px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.55;
}

.can-fault-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.can-fault-meta-grid .meta-cell {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.can-fault-meta-grid .meta-cell-full {
  grid-column: 1 / -1;
}

.can-fault-meta-grid .meta-label {
  font-size: 12px;
  color: #64748b;
}

.can-fault-meta-grid .meta-value {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  word-break: break-all;
}

.can-fault-tips {
  font-size: 12.5px;
  color: #64748b;
  line-height: 1.5;
}

.can-modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.can-detail-hero {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 10px;
  margin-bottom: 14px;
  border: 1px solid transparent;
}

.can-detail-hero .can-status-dot {
  margin-top: 5px;
}

.can-detail-hero.is-success {
  background: #ecfdf5;
  border-color: #bbf7d0;
  color: #15803d;
}
.can-detail-hero.is-danger {
  background: #fef2f2;
  border-color: #fecaca;
  color: #b91c1c;
}
.can-detail-hero.is-info {
  background: #f8fafc;
  border-color: #cbd5e1;
  color: #475569;
}
.can-detail-hero.is-primary {
  background: #eff6ff;
  border-color: #bfdbfe;
  color: #1d4ed8;
}

.can-detail-hero-text strong {
  display: block;
  font-size: 15px;
  margin-bottom: 3px;
}

.can-detail-hero-text p {
  margin: 0;
  font-size: 13px;
  color: #334155;
  line-height: 1.45;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.header-divider {
  height: 18px;
}

.user-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 10px 4px 4px;
  border-radius: 999px;
  cursor: pointer;
  transition: background 0.2s;
  outline: none;
}

.user-chip:hover {
  background: var(--mes-bg);
}

.header-avatar {
  flex-shrink: 0;
  border: 2px solid #fff;
  box-shadow: 0 0 0 1px var(--mes-border);
}

.header-nickname {
  font-weight: 600;
  color: var(--mes-text-title);
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chip-arrow {
  font-size: 12px;
  color: var(--mes-text-faint);
}

.layout-main {
  padding: 0;
  overflow: auto;
}
</style>
