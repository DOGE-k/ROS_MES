<template>
  <div class="dashboard-container mes-page">
    <!-- 紧凑现代欢迎与运行态横幅 -->
    <div class="welcome-banner">
      <div class="welcome-left">
        <div class="welcome-badges">
          <span class="hero-status-chip">
            <span class="hero-dot is-ok"></span>
            {{ deviceStatusCard?.value || '正常运行' }}
          </span>
          <span
            class="hero-status-chip is-clickable"
            :class="`tone-${canStatusStore.meta.tone}`"
            @click="canStatusStore.openDetail"
          >
            <span class="hero-dot" :class="`dot-${canStatusStore.meta.tone}`"></span>
            {{ canStatusStore.meta.label }}
          </span>
        </div>
        <h1 class="welcome-title">
          {{ greeting }}，{{ userStore.nickname || userStore.account || '操作员' }}
        </h1>
        <p class="welcome-sub">{{ todayText }} · 自适应工装产线监控与调度中心</p>
      </div>
      <div class="welcome-actions">
        <el-button type="primary" class="hero-cta-primary" round @click="router.push('/ModuleManagement')">
          进入联调微调工作台 →
        </el-button>
        <el-button class="hero-cta-ghost" round @click="fetchDashboardData">
          刷新概览
        </el-button>
      </div>
    </div>

    <!-- 对称 3×2 核心指标卡片（去掉 4+3 右下缺口与无意义 +0% 趋势） -->
    <div class="stats-grid">
      <div
        v-for="card in numericCards"
        :key="card.key"
        class="stat-card"
        :style="{ '--card-accent': card.color }"
      >
        <div class="card-icon-wrapper">
          <el-icon :size="22"><component :is="card.icon" /></el-icon>
        </div>
        <div class="card-body">
          <div class="card-label">{{ card.label || card.fallbackLabel }}</div>
          <div class="card-value" :class="{ loading }">
            <template v-if="loading">
              <span class="skeleton">&nbsp;</span>
            </template>
            <template v-else>
              {{ card.value }}<span v-if="card.unit" class="card-unit">{{ card.unit }}</span>
            </template>
          </div>
        </div>
        <div class="card-trend" v-if="!loading && card.trend !== undefined && card.trend !== 0">
          <span class="trend-chip" :class="card.trend > 0 ? 'trend-up' : 'trend-down'">
            <el-icon :size="12">
              <Top v-if="card.trend > 0" />
              <Bottom v-else />
            </el-icon>
            {{ Math.abs(card.trend) }}%
          </span>
        </div>
      </div>
    </div>

    <!-- 下方双栏：ECharts 系统运行指标图 + 常用快捷入口 -->
    <div class="dashboard-lower">
      <el-card shadow="never" class="chart-card">
        <template #header>
          <div class="section-header">
            <div>
              <span class="section-kicker">TELEMETRY OVERVIEW</span>
              <h3>运行指标可视化</h3>
            </div>
            <el-tag size="small" effect="plain">实时统计</el-tag>
          </div>
        </template>
        <div ref="chartRef" class="overview-chart"></div>
      </el-card>

      <el-card shadow="never" class="quick-card">
        <template #header>
          <div class="section-header">
            <div>
              <span class="section-kicker">QUICK ACTIONS</span>
              <h3>快捷调度入口</h3>
            </div>
          </div>
        </template>
        <div class="quick-grid">
          <button
            v-for="item in quickEntries"
            :key="item.path"
            type="button"
            class="quick-tile"
            @click="router.push(item.path)"
          >
            <span class="quick-icon" :style="{ '--quick-bg': item.bg, '--quick-color': item.color }">
              <el-icon :size="20"><component :is="item.icon" /></el-icon>
            </span>
            <span class="quick-text">
              <strong>{{ item.title }}</strong>
              <small>{{ item.desc }}</small>
            </span>
          </button>
        </div>
      </el-card>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import * as echarts from 'echarts'
import {
  Monitor,
  List,
  WarningFilled,
  User,
  Timer,
  Connection,
  Link,
  Top,
  Bottom,
  PictureFilled,
  Management,
  Operation,
  Cpu,
} from '@element-plus/icons-vue'
import { getDashboardStats } from '@/api/rosApi'
import { useMock, mockSuccess } from '@/api/mock'
import { useUserStore } from '@/stores/user'
import { useCanStatusStore } from '@/stores/canStatus'
import type { DashboardStats, DashboardStatItem } from '@/api/types'

const router = useRouter()
const loading = ref(true)
const userStore = useUserStore()
const canStatusStore = useCanStatusStore()
const chartRef = ref<HTMLElement | null>(null)
let chartInstance: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const greeting = computed(() => {
  const hour = new Date().getHours()
  if (hour < 6) return '夜深了'
  if (hour < 12) return '早上好'
  if (hour < 14) return '中午好'
  if (hour < 18) return '下午好'
  return '晚上好'
})

const todayText = computed(() => {
  const now = new Date()
  const weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
  return `${now.getFullYear()} 年 ${now.getMonth() + 1} 月 ${now.getDate()} 日 ${weekdays[now.getDay()]}`
})

interface StatCard {
  key: string
  label: string
  fallbackLabel: string
  value: string | number
  unit?: string
  icon: any
  color: string
  trend?: number
}

const cardMeta: { key: string; fallbackLabel: string; icon: any; color: string }[] = [
  { key: 'deviceStatus', fallbackLabel: '设备状态', icon: Monitor, color: '#2563eb' },
  { key: 'taskCount', fallbackLabel: '今日微调次数', icon: List, color: '#16a34a' },
  { key: 'faultCount', fallbackLabel: '故障告警', icon: WarningFilled, color: '#dc2626' },
  { key: 'onlineUsers', fallbackLabel: '在线用户', icon: User, color: '#d97706' },
  { key: 'responseTime', fallbackLabel: '响应时间', icon: Timer, color: '#7c3aed' },
  { key: 'concurrency', fallbackLabel: '系统并发', icon: Connection, color: '#0891b2' },
  { key: 'deviceConnections', fallbackLabel: '设备连接数', icon: Link, color: '#0d9488' },
]

const statCards = reactive<StatCard[]>(
  cardMeta.map((m) => ({
    key: m.key,
    label: '',
    fallbackLabel: m.fallbackLabel,
    value: '---',
    unit: '',
    icon: m.icon,
    color: m.color,
    trend: 0,
  }))
)

const deviceStatusCard = computed(() => statCards.find((c) => c.key === 'deviceStatus'))
const numericCards = computed(() => statCards.filter((c) => c.key !== 'deviceStatus'))

const quickEntries = [
  {
    path: '/ModuleManagement',
    title: '机械臂联调与微调',
    desc: '跨模块逐台绑定、下发图纸与三轴微调',
    icon: Operation,
    bg: '#eff6ff',
    color: '#2563eb',
  },
  {
    path: '/HardWorkPage',
    title: '设备信息管理',
    desc: '维护型号、模块、机械臂与传感器树',
    icon: Cpu,
    bg: '#ecfdf5',
    color: '#16a34a',
  },
  {
    path: '/DrawingManage',
    title: '图纸管理',
    desc: '导入与管理 JSON 目标点云图纸',
    icon: PictureFilled,
    bg: '#fffbeb',
    color: '#d97706',
  },
  {
    path: '/TaskManagement',
    title: '任务调度管理',
    desc: '创建、启停与追踪生产作业任务',
    icon: Management,
    bg: '#f5f3ff',
    color: '#7c3aed',
  },
]

const renderChart = () => {
  if (!chartRef.value) return
  if (!chartInstance) {
    chartInstance = echarts.init(chartRef.value)
  }
  const items = numericCards.value
  const labels = items.map((c) => c.label || c.fallbackLabel)
  const values = items.map((c) => {
    const n = Number(c.value)
    return Number.isFinite(n) ? n : 0
  })
  const colors = items.map((c) => c.color)

  chartInstance.setOption({
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
    },
    grid: { left: 16, right: 20, top: 20, bottom: 10, containLabel: true },
    xAxis: {
      type: 'category',
      data: labels,
      axisLine: { lineStyle: { color: '#e2e8f0' } },
      axisTick: { show: false },
      axisLabel: { color: '#475569', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: '#f1f5f9', type: 'dashed' } },
      axisLabel: { color: '#64748b', fontSize: 12 },
    },
    series: [
      {
        type: 'bar',
        barWidth: 30,
        data: values.map((v, i) => ({
          value: v,
          itemStyle: {
            color: colors[i],
            borderRadius: [8, 8, 2, 2],
          },
        })),
        label: {
          show: true,
          position: 'top',
          color: '#334155',
          fontSize: 12,
          fontWeight: 600,
        },
      },
    ],
  })
}

const mockDashboardStats = (): Promise<{ code: number; message: string; data: DashboardStats }> => {
  return mockSuccess({
    deviceStatus: { label: '设备状态', value: '正常运行', unit: '', trend: 0 },
    taskCount: { label: '今日微调次数', value: 128, unit: '', trend: 12 },
    faultCount: { label: '故障数', value: 3, unit: '', trend: -25 },
    onlineUsers: { label: '在线用户', value: 12, unit: '', trend: 8 },
    responseTime: { label: '响应时间', value: 23, unit: 'ms', trend: -5 },
    concurrency: { label: '并发', value: 156, unit: '', trend: 15 },
    deviceConnections: { label: '设备连接数', value: 45, unit: '', trend: 6 },
  })
}

const fetchDashboardData = async () => {
  loading.value = true
  try {
    const res: any = useMock ? await mockDashboardStats() : await getDashboardStats()
    const data: DashboardStats = res.code === 200 ? res.data : res
    statCards.forEach((card) => {
      const item: DashboardStatItem | undefined = (data as any)[card.key]
      if (item) {
        card.label = item.label
        card.value = item.value
        card.unit = item.unit
        card.trend = item.trend
      }
    })
  } catch (error: any) {
    ElMessage.error(error?.message || '获取仪表盘数据失败')
  } finally {
    loading.value = false
    await nextTick()
    renderChart()
  }
}

onMounted(() => {
  void fetchDashboardData()
  if (chartRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      chartInstance?.resize()
    })
    resizeObserver.observe(chartRef.value)
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<style scoped>
/* ===== 欢迎与状态横幅 ===== */
.welcome-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
  border-radius: var(--mes-radius-lg);
  padding: 22px 28px;
  margin-bottom: 18px;
  color: #fff;
  background:
    radial-gradient(ellipse 65% 120% at 88% 15%, rgba(96, 165, 250, 0.35), transparent),
    linear-gradient(125deg, #0f2557 0%, #1d4ed8 58%, #2563eb 100%);
  box-shadow: 0 10px 26px rgba(29, 78, 216, 0.22);
}

.welcome-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.hero-status-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.14);
  border: 1px solid rgba(255, 255, 255, 0.22);
  color: #ffffff;
}

.hero-status-chip.is-clickable {
  cursor: pointer;
  transition: background 0.18s;
}
.hero-status-chip.is-clickable:hover {
  background: rgba(255, 255, 255, 0.24);
}

.hero-status-chip.tone-danger {
  background: rgba(220, 38, 38, 0.85);
  border-color: rgba(254, 202, 202, 0.7);
}

.hero-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #4ade80;
}
.hero-dot.dot-danger { background: #fecaca; }
.hero-dot.dot-info { background: #cbd5e1; }
.hero-dot.dot-primary { background: #93c5fd; }

.welcome-title {
  margin: 0;
  font-size: 21px;
  font-weight: 700;
  letter-spacing: 0.3px;
}

.welcome-sub {
  margin: 6px 0 0;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.78);
}

.welcome-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.hero-cta-primary {
  background: #ffffff !important;
  color: #1d4ed8 !important;
  border-color: transparent !important;
  font-weight: 600;
  box-shadow: 0 4px 12px rgba(15, 23, 42, 0.16) !important;
}

.hero-cta-ghost {
  background: rgba(255, 255, 255, 0.14) !important;
  color: #ffffff !important;
  border-color: rgba(255, 255, 255, 0.3) !important;
}

/* ===== 对称 3×2 统计卡片 ===== */
.stats-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  margin-bottom: 18px;
}

.stat-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: 16px;
  background: #fff;
  border-radius: var(--mes-radius-lg);
  border: 1px solid var(--mes-border-light);
  padding: 18px 20px;
  box-shadow: var(--mes-shadow-card);
  transition: box-shadow 0.22s, transform 0.22s;
  overflow: hidden;
}

.stat-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  bottom: 0;
  width: 3.5px;
  background: var(--card-accent);
  opacity: 0.9;
}

.stat-card:hover {
  box-shadow: var(--mes-shadow-hover);
  transform: translateY(-2px);
}

.card-icon-wrapper {
  width: 46px;
  height: 46px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: color-mix(in srgb, var(--card-accent) 11%, transparent);
  color: var(--card-accent);
}

.card-body {
  flex: 1;
  min-width: 0;
}

.card-label {
  font-size: 12.5px;
  color: var(--mes-text-sub);
  margin-bottom: 4px;
}

.card-value {
  font-size: 24px;
  font-weight: 700;
  color: var(--mes-text-title);
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.card-unit {
  font-size: 13px;
  font-weight: 500;
  color: var(--mes-text-sub);
  margin-left: 3px;
}

.skeleton {
  display: inline-block;
  width: 72px;
  height: 24px;
  border-radius: 6px;
  background: linear-gradient(90deg, #f1f5f9 25%, #e2e8f0 50%, #f1f5f9 75%);
  background-size: 200% 100%;
  animation: shimmer 1.2s infinite;
}

@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

.trend-chip {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
}

.trend-chip.trend-up {
  background: #ecfdf5;
  color: #15803d;
}

.trend-chip.trend-down {
  background: #fef2f2;
  color: #dc2626;
}

/* ===== 下方图表 + 快捷入口 ===== */
.dashboard-lower {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 16px;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.section-kicker {
  display: block;
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.9px;
  color: var(--mes-primary);
  margin-bottom: 2px;
}

.section-header h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: var(--mes-text-title);
}

.overview-chart {
  width: 100%;
  height: 260px;
}

.quick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.quick-tile {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  text-align: left;
  padding: 16px;
  border-radius: 12px;
  border: 1px solid var(--mes-border-light);
  background: #f8fafc;
  cursor: pointer;
  transition: all 0.2s ease;
  font-family: inherit;
}

.quick-tile:hover {
  background: #ffffff;
  border-color: #93c5fd;
  box-shadow: 0 6px 18px rgba(37, 99, 235, 0.08);
  transform: translateY(-2px);
}

.quick-icon {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: var(--quick-bg);
  color: var(--quick-color);
}

.quick-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.quick-text strong {
  font-size: 14px;
  color: var(--mes-text-title);
}

.quick-text small {
  font-size: 12px;
  color: var(--mes-text-sub);
  line-height: 1.45;
}

@media (max-width: 1100px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .dashboard-lower {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .stats-grid,
  .quick-grid {
    grid-template-columns: 1fr;
  }
}
</style>
