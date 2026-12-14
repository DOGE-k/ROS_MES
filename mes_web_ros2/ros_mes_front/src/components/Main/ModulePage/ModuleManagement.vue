<template>
  <div class="workbench-page mes-page">
    <!-- 顶部标题 + 三步式工作台进度条 -->
    <div class="mes-page-header workbench-header">
      <div>
        <h2 class="mes-page-title">机械臂联调与姿态微调</h2>
        <p class="mes-page-sub">
          {{
            skipDrawingMode
              ? '调试模式：跨模块逐台上电绑定机械臂后直接进入微调（跳过图纸绑定）'
              : '先跨模块逐台上电绑定机械臂，再统一下发目标图纸，到位后自由切换各模块机械臂微调'
          }}
        </p>
      </div>

      <div class="workbench-stepper">
        <button
          type="button"
          class="wb-step"
          :class="{ 'is-active': activeStep === 1, 'is-done': activeStep > 1 && totalBoundArms > 0 }"
          :disabled="bindingBusy || drawingBusy || sessionVerifyBusy"
          @click="goStep1"
        >
          <span class="wb-step-num">01</span>
          <span class="wb-step-label">逐台绑定</span>
          <span v-if="totalBoundArms" class="wb-step-count">{{ totalBoundArms }}</span>
        </button>
        <span class="wb-step-line"></span>
        <button
          type="button"
          class="wb-step"
          :class="{
            'is-active': activeStep === 2,
            'is-done': drawingDispatched && activeStep !== 2,
            'is-muted': skipDrawingMode,
          }"
          :disabled="skipDrawingMode || totalBoundArms === 0 || bindingBusy || sessionVerifyBusy || Boolean(sessionVerifyError)"
          @click="goStep2"
        >
          <span class="wb-step-num">02</span>
          <span class="wb-step-label">下发图纸</span>
        </button>
        <span class="wb-step-line"></span>
        <button
          type="button"
          class="wb-step"
          :disabled="totalBoundArms === 0 || !activeSessionId || bindingBusy || drawingBusy || sessionVerifyBusy || Boolean(sessionVerifyError) || (!skipDrawingMode && !drawingDispatched)"
          @click="enterFineTuningStep"
        >
          <span class="wb-step-num">03</span>
          <span class="wb-step-label">姿态微调</span>
        </button>
      </div>
    </div>

    <!-- 会话核对网络/服务异常提示（保留当前现场，核对通过前暂禁下发与进入微调） -->
    <el-alert
      v-if="sessionVerifyError"
      type="error"
      :closable="false"
      show-icon
      class="session-verify-alert"
      :title="sessionVerifyError"
      description="已保留当前页面进度，不会自动重发图纸或运动指令；核对通过前暂禁再次下发图纸与进入微调。"
    >
      <div class="session-verify-actions">
        <el-button type="primary" size="small" :loading="sessionVerifyBusy" @click="retrySessionVerification">
          重试核对
        </el-button>
      </div>
    </el-alert>

    <!-- 已有可续接会话提示条（仅开启「微调会话保持」时显示） -->
    <el-card v-if="sessionStore.enabled && heldSession && !sessionAdopted" shadow="never" class="session-banner">
      <div class="session-banner-body">
        <div class="session-banner-text">
          <span class="step-kicker">SESSION HELD</span>
          <strong>
            检测到进行中的联调会话 · 已绑 {{ heldTotalArms }} 台机械臂（{{ heldBindingsSummary }}）
          </strong>
          <span class="session-banner-meta">
            {{ heldRemainingText }} · 可继续追加绑定更多机械臂，或直接跳回微调页（不重新握手）
          </span>
        </div>
        <div class="session-banner-actions">
          <el-button type="primary" plain :disabled="bindingBusy || sessionVerifyBusy" :loading="sessionBusy" @click="adoptHeldSession(1)">
            载入并补充绑定
          </el-button>
          <el-button type="primary" :disabled="bindingBusy || sessionVerifyBusy" :loading="sessionBusy" @click="handleResumeSessionDirect">
            直接进入微调
          </el-button>
          <el-button :disabled="sessionBusy || bindingBusy || sessionVerifyBusy" @click="handleCloseSession">结束会话</el-button>
        </div>
      </div>
    </el-card>

    <!-- ==================== STEP 1：跨模块逐台绑定机械臂 ==================== -->
    <div v-if="activeStep === 1" class="step1-grid">
      <!-- 左栏：8x8 模块坐标矩阵 -->
      <el-card shadow="never" class="panel-card matrix-card">
        <template #header>
          <div class="panel-header">
            <div>
              <span class="step-kicker">MODULE MAP</span>
              <h3>选择模块坐标</h3>
            </div>
            <el-tag size="small" effect="plain">已登记 {{ deviceList.length }} 个模块</el-tag>
          </div>
        </template>

        <div class="coord-inputs">
          <div class="coord-field">
            <span>X</span>
            <el-input-number v-model="inputX" :min="1" :max="8" size="small" controls-position="right" @change="syncCoordFromInputs" />
          </div>
          <div class="coord-field">
            <span>Y</span>
            <el-input-number v-model="inputY" :min="1" :max="8" size="small" controls-position="right" @change="syncCoordFromInputs" />
          </div>
          <div class="coord-summary">
            <span class="coord-id">{{ currentModuleId !== null ? `模块 ${currentModuleId}` : '未匹配模块' }}</span>
            <el-tag v-if="currentModuleSeg !== null" size="small" type="primary" effect="light">
              SEG {{ currentModuleSeg }}
            </el-tag>
            <el-tag v-else size="small" type="info" effect="plain">
              {{ currentCellAmbiguous ? '登记冲突' : '未配 SEG' }}
            </el-tag>
          </div>
        </div>

        <div class="matrix-board">
          <div v-for="(row, yIndex) in matrix" :key="yIndex" class="matrix-row">
            <button
              v-for="cell in row"
              :key="`${cell.x}-${cell.y}`"
              type="button"
              class="matrix-cell"
              :class="{
                selected: selectedStandaloneModuleId === null && selectedCell.x === cell.x && selectedCell.y === cell.y,
                registered: isCellRegistered(cell.x, cell.y),
                hasBound: boundCountForCell(cell.x, cell.y) > 0,
              }"
              :title="cellTooltip(cell.x, cell.y)"
              @click="handleCellClick(cell)"
            >
              <span class="cell-coord">{{ cell.x }},{{ cell.y }}</span>
              <span v-if="boundCountForCell(cell.x, cell.y) > 0" class="cell-bound-dot">
                {{ boundCountForCell(cell.x, cell.y) }}
              </span>
              <span v-else-if="segForCell(cell.x, cell.y) !== null && isCellRegistered(cell.x, cell.y)" class="cell-seg-tag">
                S{{ segForCell(cell.x, cell.y) }}
              </span>
            </button>
          </div>
        </div>

        <div class="matrix-legend">
          <span><i class="legend-dot is-selected"></i>当前选中</span>
          <span><i class="legend-dot is-bound"></i>已绑机械臂</span>
          <span><i class="legend-dot is-registered"></i>已登记模块</span>
        </div>

        <div v-if="ungriddedDevices.length" class="standalone-modules-box">
          <div class="standalone-modules-header">
            <span>无网格坐标 / 矩阵外模块</span>
            <el-tag size="small" type="info" effect="plain">{{ ungriddedDevices.length }} 个</el-tag>
          </div>
          <div class="standalone-modules-list">
            <button
              v-for="mod in ungriddedDevices"
              :key="mod.seg"
              type="button"
              class="standalone-module-chip"
              :class="{
                selected: selectedStandaloneModuleId === mod.seg,
                hasBound: boundCountForModule(mod.seg) > 0,
              }"
              :disabled="bindingBusy || sessionVerifyBusy"
              :title="mod.desc || `${mod.label} · SEG ${mod.seg}`"
              @click="selectStandaloneModule(mod.seg)"
            >
              <span class="standalone-chip-title">{{ mod.label }}</span>
              <span class="standalone-chip-seg">SEG {{ mod.seg }}</span>
              <span class="standalone-chip-coord">{{ mod.coords ? `(${mod.coords.x},${mod.coords.y})` : '无网格坐标' }}</span>
              <span v-if="boundCountForModule(mod.seg) > 0" class="standalone-chip-bound">{{ boundCountForModule(mod.seg) }}</span>
            </button>
          </div>
        </div>
      </el-card>

      <!-- 中栏：当前模块的 5 台机械臂逐个上电绑定 -->
      <el-card shadow="never" class="panel-card bind-card">
        <template #header>
          <div class="panel-header">
            <div>
              <span class="step-kicker">STEP 01 · ONE-BY-ONE BINDING</span>
              <h3>
                {{ currentModuleId !== null ? `模块 ${currentModuleId}` : '未匹配模块' }} {{ currentCoordText }}
                <span v-if="currentModuleSeg !== null" class="title-seg">SEG {{ currentModuleSeg }}</span>
              </h3>
            </div>
            <el-tag :type="currentModuleId !== null ? 'success' : 'warning'" effect="light">
              {{ currentModuleId !== null ? '模块已登记' : currentCellAmbiguous ? '坐标登记冲突' : '模块未登记' }}
            </el-tag>
          </div>
        </template>

        <div v-if="!currentDeviceRegistered" class="empty-guide">
          <el-empty description="该坐标模块尚未在设备信息管理中登记" :image-size="68">
            <el-button type="primary" plain size="small" @click="router.push('/HardWorkPage')">
              前往设备信息管理新增
            </el-button>
          </el-empty>
        </div>

        <div v-else-if="currentModuleSeg === null" class="empty-guide">
          <el-alert
            type="warning"
            :closable="false"
            show-icon
            :title="currentCellAmbiguous ? `坐标 (${selectedCell.x},${selectedCell.y}) 存在多个登记模块` : '该模块未配置合法的 ROS2 SEG 编号'"
            :description="currentCellAmbiguous ? '请先在设备信息管理中清理同坐标的重复模块登记后再绑定。' : 'ROS2 下模块编号直接作为 CAN SEG（允许范围 0~14），请在设备信息管理中核对模块编号。'"
          />
        </div>

        <div v-else class="bind-body">
          <div class="power-on-callout">
            <div class="callout-badge">上电顺序</div>
            <div class="callout-text">
              <strong>逐台上电绑定：</strong>先选中下方 1 台未绑定机械臂，<strong>仅给该机械臂上电</strong>，点击「绑定此机械臂」分配 ID；握手成功后再给下一台上电。
            </div>
          </div>

          <div v-loading="unitsLoading" class="arm-cards-grid">
            <button
              v-for="unit in currentModuleUnits"
              :key="unit.id"
              type="button"
              class="arm-slot-card"
              :class="{
                'is-bound': isUnitBound(currentModuleId, unit.Unit_ID),
                'is-selected': selectedUnitId === Number(unit.Unit_ID),
                'is-binding': bindingUnitId === Number(unit.Unit_ID) && bindingBusy,
              }"
              :disabled="bindingBusy || sessionVerifyBusy"
              @click="selectArmForBind(Number(unit.Unit_ID))"
            >
              <div class="arm-slot-top">
                <span class="arm-slot-title">机械臂 {{ formatArmLabel(unit.Unit_ID) }}</span>
                <el-tag
                  size="small"
                  :type="
                    bindingUnitId === Number(unit.Unit_ID) && bindingBusy
                      ? 'warning'
                      : isUnitBound(currentModuleId, unit.Unit_ID)
                        ? 'success'
                        : 'info'
                  "
                  effect="light"
                >
                  {{
                    bindingUnitId === Number(unit.Unit_ID) && bindingBusy
                      ? `握手中 ${bindingElapsed}s`
                      : isUnitBound(currentModuleId, unit.Unit_ID)
                        ? '已绑定'
                        : '未绑定'
                  }}
                </el-tag>
              </div>
              <div class="arm-slot-meta">
                <span>业务编号 {{ unit.Unit_ID }}</span>
                <span>·</span>
                <span>轴 {{ formatArmAxes(unit.Unit_ID) }}</span>
              </div>
              <div v-if="unit.Unit_descript || unit.UnitDescript" class="arm-slot-desc">{{ unit.Unit_descript || unit.UnitDescript }}</div>
            </button>
          </div>

          <div v-if="!unitsLoading && !currentModuleUnits.length" class="empty-guide">
            <el-empty description="该模块下暂未配置机械臂" :image-size="60">
              <el-button type="primary" plain size="small" @click="router.push('/HardWorkPage')">
                去添加机械臂
              </el-button>
            </el-empty>
          </div>

          <!-- 单个目标机械臂执行绑定操作条 -->
          <div v-if="currentModuleUnits.length" class="bind-action-box">
            <div class="bind-target-info">
              <template v-if="selectedUnitObj">
                <span>当前目标：</span>
                <strong>
                  模块 {{ currentModuleId }} {{ currentCoordText }} · SEG {{ currentModuleSeg }} · 机械臂 {{ formatArmLabel(selectedUnitObj.Unit_ID) }}
                </strong>
                <span v-if="isUnitBound(currentModuleId, selectedUnitObj.Unit_ID)" class="rebind-hint">
                  （已绑定，如该臂曾断电可点右侧重新绑定）
                </span>
              </template>
              <span v-else>请点击上方卡片选择 1 台要绑定的机械臂</span>
            </div>
            <el-button
              type="primary"
              size="large"
              :loading="bindingBusy"
              :disabled="!selectedUnitObj || bindingBusy || sessionBusy || sessionVerifyBusy || Boolean(sessionVerifyError)"
              @click="handleBindSingleArm"
            >
              {{
                bindingBusy
                  ? `等待上电宣告与确认 (${bindingElapsed}s)...`
                  : selectedUnitObj && isUnitBound(currentModuleId, selectedUnitObj.Unit_ID)
                    ? '重新绑定此机械臂'
                    : '绑定此机械臂（分配 ID）'
              }}
            </el-button>
          </div>

          <el-alert
            v-if="lastBindError"
            type="error"
            :title="lastBindError"
            show-icon
            closable
            @close="lastBindError = ''"
          />
        </div>
      </el-card>

      <!-- 右栏：本次作业跨模块已绑定清单 -->
      <el-card shadow="never" class="panel-card summary-card">
        <template #header>
          <div class="panel-header">
            <div>
              <span class="step-kicker">BOUND ROSTER</span>
              <h3>本次已绑定清单</h3>
            </div>
            <el-tag type="success" effect="dark" round>{{ totalBoundArms }} 台</el-tag>
          </div>
        </template>

        <div v-if="!sessionBindings.length" class="roster-empty">
          <el-empty description="尚未绑定机械臂" :image-size="64" />
          <p class="roster-empty-hint">
            支持跨多个模块逐台绑定，所有已绑定机械臂将汇总在此处。
          </p>
        </div>

        <div v-else class="roster-list">
          <div
            v-for="binding in sessionBindings"
            :key="binding.module_id"
            class="roster-module-card"
            :class="{ active: currentModuleId !== null && Number(binding.module_id) === currentModuleId }"
            @click="focusBoundModule(binding)"
          >
            <div class="roster-module-top">
              <strong>
                模块 {{ binding.module_id }}
                <span v-if="binding.x !== null && binding.y !== null && (binding.x > 0 || binding.y > 0)">({{ binding.x }},{{ binding.y }})</span>
              </strong>
              <span class="roster-seg">SEG {{ binding.seg }}</span>
            </div>
            <div class="roster-arm-tags">
              <el-tag
                v-for="uid in binding.unit_ids"
                :key="uid"
                size="small"
                type="success"
                effect="light"
              >
                臂 {{ formatArmLabel(uid) }}
              </el-tag>
            </div>
          </div>
        </div>

        <div class="roster-footer">
          <div class="roster-stats">
            已涉及 <strong>{{ sessionBindings.length }}</strong> 个模块 · 共 <strong>{{ totalBoundArms }}</strong> 台机械臂
          </div>
          <el-button
            type="primary"
            size="large"
            class="next-step-btn"
            :disabled="totalBoundArms === 0 || bindingBusy || sessionVerifyBusy || Boolean(sessionVerifyError)"
            @click="skipDrawingMode ? enterFineTuningStep() : goStep2()"
          >
            {{ skipDrawingMode ? '绑定完成，直接进入微调 →' : '绑定完成，下一步：下发图纸 →' }}
          </el-button>
          <el-button
            v-if="activeSessionId"
            plain
            size="small"
            class="reset-session-btn"
            :disabled="bindingBusy || sessionVerifyBusy"
            @click="handleCloseSession"
          >
            重置本次会话记录
          </el-button>
        </div>
      </el-card>
    </div>

    <!-- ==================== STEP 2：绑定并统一下发图纸 ==================== -->
    <div v-else-if="activeStep === 2" class="step2-layout">
      <el-card shadow="never" class="panel-card">
        <template #header>
          <div class="panel-header">
            <div>
              <span class="step-kicker">STEP 02 · TARGET DRAWING DISPATCH</span>
              <h3>选择并统一下发目标图纸</h3>
            </div>
            <el-button plain size="small" :disabled="drawingBusy || sessionVerifyBusy" @click="goStep1">
              ← 返回补充绑定机械臂
            </el-button>
          </div>
        </template>

        <div class="step2-roster-strip">
          <span class="strip-label">本次参与运动的已绑机械臂：</span>
          <div class="strip-chips">
            <span v-for="binding in sessionBindings" :key="binding.module_id" class="strip-module-pill">
              <strong>模块 {{ binding.module_id }} (SEG {{ binding.seg }})</strong>：
              {{ binding.unit_ids.map((uid) => `臂${formatArmLabel(uid)}`).join('、') }}
            </span>
          </div>
        </div>

        <div class="drawing-dispatch-bar">
          <el-select
            v-model="selectedDrawingKey"
            placeholder="请选择要下发的目标图纸"
            size="large"
            class="drawing-select"
            :disabled="drawingBusy || drawingDispatchStatus === 'dispatching' || sessionVerifyBusy || Boolean(sessionVerifyError)"
          >
            <el-option
              v-for="item in drawingOptions"
              :key="drawingOptionKey(item)"
              :label="item.drawingName"
              :value="drawingOptionKey(item)"
            />
          </el-select>
          <el-button
            type="primary"
            size="large"
            :loading="drawingBusy || drawingDispatchStatus === 'dispatching'"
            :disabled="!selectedDrawingKey || drawingBusy || drawingDispatchStatus === 'dispatching' || sessionVerifyBusy || Boolean(sessionVerifyError)"
            @click="handleDispatchDrawing"
          >
            {{
              drawingDispatchStatus === 'dispatching'
                ? '图纸下发中（待确认）...'
                : drawingDispatched
                  ? '重新下发图纸'
                  : '确认下发图纸'
            }}
          </el-button>
          <el-button
            type="success"
            size="large"
            :disabled="!drawingDispatched || drawingBusy || sessionVerifyBusy || Boolean(sessionVerifyError)"
            @click="enterFineTuningStep"
          >
            图纸已下发，进入跨模块微调 →
          </el-button>
        </div>

        <el-alert
          v-if="drawingDispatchStatus === 'dispatching'"
          type="warning"
          :closable="false"
          show-icon
          title="目标图纸下发进行中，结果待确认"
          description="请等待本次下发完成，当前已阻止重复下发图纸与进入微调。"
          style="margin-top: 12px"
        />
        <el-alert
          v-else-if="drawingDispatchStatus === 'failed' && drawingDispatchError"
          type="error"
          :closable="false"
          show-icon
          :title="`目标图纸下发失败：${drawingDispatchError}`"
          style="margin-top: 12px"
        />

        <el-alert
          v-if="!drawingOptions.length"
          type="warning"
          :closable="false"
          show-icon
          title="当前没有可用图纸"
          description="请先前往「图纸管理」导入 JSON 图纸数据，或在个人中心调试设置中切换模拟模式。"
          style="margin-top: 12px"
        />
      </el-card>

      <!-- 点云三视图预览 -->
      <el-card v-if="pointCloudViews.length" shadow="never" class="panel-card">
        <template #header>
          <div class="panel-header">
            <div>
              <span class="step-kicker">POINT CLOUD PREVIEW</span>
              <h3>点云三视图</h3>
            </div>
            <el-tag v-if="drawingSimulated" type="warning" effect="light">模拟三视图</el-tag>
          </div>
        </template>
        <div class="pointcloud-grid">
          <div v-for="view in pointCloudViews" :key="view.name" class="pointcloud-view">
            <div class="pointcloud-title">{{ view.label }}</div>
            <img :src="view.url" :alt="view.label" class="pointcloud-image" />
          </div>
        </div>
      </el-card>

      <!-- 跨模块全部已绑机械臂实时反馈总表 -->
      <el-card v-if="drawingDispatched" shadow="never" class="panel-card">
        <template #header>
          <div class="panel-header">
            <div>
              <span class="step-kicker">LIVE MOTION MONITOR</span>
              <h3>全部已绑机械臂实时位置反馈</h3>
            </div>
            <el-tag :type="step2WsConnected ? 'success' : 'info'" effect="light">
              {{ step2WsConnected ? '实时反馈监听中' : '等待反馈流连接' }}
            </el-tag>
          </div>
        </template>
        <el-table :data="step2ArmRows" border stripe size="small">
          <el-table-column label="模块 / SEG" width="180">
            <template #default="{ row }">
              <strong>模块 {{ row.module_id }}</strong>
              <span class="seg-mini">SEG {{ row.seg }}</span>
            </template>
          </el-table-column>
          <el-table-column label="机械臂" width="110">
            <template #default="{ row }">机械臂 {{ row.arm }}</template>
          </el-table-column>
          <el-table-column label="旋转 (°)" align="right">
            <template #default="{ row }">{{ formatLivePos(row.positions[0], '°') }}</template>
          </el-table-column>
          <el-table-column label="摆动 (°)" align="right">
            <template #default="{ row }">{{ formatLivePos(row.positions[1], '°') }}</template>
          </el-table-column>
          <el-table-column label="伸缩 (mm)" align="right">
            <template #default="{ row }">{{ formatLivePos(row.positions[2], 'mm') }}</template>
          </el-table-column>
          <el-table-column label="基准锁定" width="160" align="center">
            <template #default="{ row }">
              <el-tag :type="row.baselineTagType" size="small" effect="light">{{ row.baselineLabel }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="130" align="center">
            <template #default="{ row }">
              <el-button link type="primary" size="small" :disabled="drawingBusy || Boolean(sessionVerifyError)" @click="enterFineTuningForArm(row.module_id, row.unit_id)">
                微调此臂 →
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </div>
  </div>
</template>

<script setup lang="ts">
import { gridCoords } from "@/api/deviceEncoding";
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { useRouter, useRoute } from "vue-router";
import {
  getDeviceListApi,
  getUnitsByDeviceApi,
  createModule,
  getFineTuningDrawingOptions,
  sendCoordination,
} from "@/api/rosApi";
import { getConnectionSettings, type ConnectionSettings } from "@/api/connectionSettings";
import { armIndexFromUnitId, controlUnits, parseSeg } from "@/api/deviceEncoding";
import { legacyTuningTotals, resetDrawingTuningTotals, tuningTotalsKey } from "@/api/tuningTotals";
import {
  createDrawingBaseline,
  observeDrawingPosition,
  observeDrawingRunning,
  confirmDrawingBaseline,
  tickDrawingBaseline,
  restoreDrawingBaseline,
  DRAWING_BASELINE_STABLE_MS,
  type DrawingBaselineState,
} from "@/api/drawingBaseline";
import {
  closeControlSession,
  getControlSession,
  resumeControlSession,
  SESSION_REASON_LABELS,
  type ControlSession,
  type ControlSessionBinding,
} from "@/api/session";
import { useDebugSettingsStore } from "@/stores/debugSettings";
import {
  useFineTuningSessionStore,
  type TabDrawingDispatchStatus,
  type TabFineTuningRouteQuery,
  type TabWorkflowState,
} from "@/stores/fineTuningSession";

const router = useRouter();
const route = useRoute();
const debugSettings = useDebugSettingsStore();
const sessionStore = useFineTuningSessionStore();

const activeStep = ref<1 | 2>(1);
const connectionRevision = ref<number | null>(null);
const drawingMode = ref<'real' | 'mock' | 'skip'>('real');
const skipDrawingMode = computed(() => debugSettings.skipDrawingBinding || drawingMode.value === 'skip');

// ---------- 8x8 模块矩阵 ----------
const matrixSize = 8;
const matrix: Array<Array<{ x: number; y: number }>> = [];
for (let y = 1; y <= matrixSize; y++) {
  const row: Array<{ x: number; y: number }> = [];
  for (let x = 1; x <= matrixSize; x++) row.push({ x, y });
  matrix.push(row);
}

const inputX = ref(1);
const inputY = ref(1);
const selectedCell = ref({ x: 1, y: 1 });
const selectedStandaloneModuleId = ref<number | null>(null);
const deviceList = ref<any[]>([]);

// 坐标编码仅用于查登记地址，不能直接作为 SEG 下发；冲突或未登记时不猜目标。
const matrixCoordsForDevice = (item: any) => {
  const coords = gridCoords(item?.ModuleAddress ?? item?.DeviceAddress);
  return coords && coords.x >= 1 && coords.x <= matrixSize && coords.y >= 1 && coords.y <= matrixSize ? coords : null;
};
const cellMatches = (x: number, y: number) =>
  deviceList.value.filter((item: any) => {
    if (item?.del_flag || item?.Del_flag) return false;
    const coords = matrixCoordsForDevice(item);
    return coords !== null && coords.x === x && coords.y === y;
  });
const moduleSegForCell = (x: number, y: number): number | null => {
  const matches = cellMatches(x, y);
  if (matches.length !== 1) return null;
  return parseSeg(matches[0].Module_ID ?? matches[0].Module_id ?? matches[0].Device_ID);
};

// 无网格坐标（如建库种子 Module_address='0'）或坐标超出 8x8 矩阵（9~15）的已登记模块入口。
const ungriddedDevices = computed(() =>
  deviceList.value
    .filter((item: any) => !item?.del_flag && !item?.Del_flag && !matrixCoordsForDevice(item))
    .map((item: any) => {
      const seg = parseSeg(item?.Module_ID ?? item?.Module_id ?? item?.Device_ID);
      const coords = gridCoords(item?.ModuleAddress ?? item?.DeviceAddress);
      return {
        raw: item,
        seg,
        coords,
        label: seg !== null ? `模块 ${seg}` : '未配 SEG',
        desc: String(item?.Moduledescript ?? item?.Devicedescript ?? '').trim(),
      };
    })
    .filter((entry): entry is { raw: any; seg: number; coords: { x: number; y: number } | null; label: string; desc: string } => entry.seg !== null),
);
const selectedStandaloneDevice = computed(() =>
  selectedStandaloneModuleId.value === null
    ? null
    : (ungriddedDevices.value.find((item) => item.seg === selectedStandaloneModuleId.value) ?? null),
);

const currentCellMatches = computed(() => cellMatches(selectedCell.value.x, selectedCell.value.y));
const currentDeviceRegistered = computed(() =>
  selectedStandaloneDevice.value !== null || currentCellMatches.value.length > 0,
);
const currentCellAmbiguous = computed(() =>
  selectedStandaloneDevice.value === null && currentCellMatches.value.length > 1,
);
const currentModuleId = computed<number | null>(() =>
  selectedStandaloneDevice.value !== null
    ? selectedStandaloneDevice.value.seg
    : moduleSegForCell(selectedCell.value.x, selectedCell.value.y),
);
const currentModuleSeg = computed<number | null>(() => currentModuleId.value);
const currentCoordText = computed(() => {
  if (selectedStandaloneDevice.value) {
    const coords = selectedStandaloneDevice.value.coords;
    return coords ? `(${coords.x},${coords.y})` : '(无网格坐标)';
  }
  return `(${selectedCell.value.x},${selectedCell.value.y})`;
});

const isCellRegistered = (x: number, y: number) => cellMatches(x, y).length > 0;
const segForCell = (x: number, y: number): number | null => moduleSegForCell(x, y);

// ---------- 当前作业会话与跨模块已绑清单 ----------
const heldSession = ref<ControlSession | null>(null);
const sessionAdopted = ref(false);
const sessionBusy = ref(false);
const activeSessionId = ref<string | null>(null);
const sessionBindings = ref<ControlSessionBinding[]>([]);

const totalBoundArms = computed(() =>
  sessionBindings.value.reduce((sum, item) => sum + item.unit_ids.length, 0),
);

const armNumber = (unitId: number): number => armIndexFromUnitId(Number(unitId));
const formatArmLabel = (unitId: number): string => {
  const idx = armNumber(unitId);
  return idx > 0 ? String(idx) : String(unitId);
};
const formatArmAxes = (unitId: number): string => {
  const idx = armNumber(unitId);
  return idx > 0 ? `${(idx - 1) * 3 + 1}~${idx * 3}` : '—';
};

const boundCountForModule = (seg: number | null) => {
  if (seg === null) return 0;
  const found = sessionBindings.value.find((b) => Number(b.module_id) === seg);
  return found ? found.unit_ids.length : 0;
};

const boundCountForCell = (x: number, y: number) => boundCountForModule(moduleSegForCell(x, y));

const cellTooltip = (x: number, y: number) => {
  const seg = segForCell(x, y);
  const reg = isCellRegistered(x, y) ? '已登记' : '未登记';
  const bound = boundCountForCell(x, y);
  return `坐标 (${x},${y}) · ${seg !== null ? `模块 ${seg} · SEG ${seg}` : reg}${bound ? ` · 已绑 ${bound} 臂` : ''}`;
};

const isUnitBound = (modId: number | null, unitId: number) => {
  if (modId === null) return false;
  const found = sessionBindings.value.find((b) => Number(b.module_id) === modId);
  return Boolean(found?.unit_ids.some((id) => Number(id) === Number(unitId)));
};

const heldTotalArms = computed(() => {
  const s = heldSession.value;
  if (!s) return 0;
  if (s.bindings?.length) return s.bindings.reduce((sum, b) => sum + b.unit_ids.length, 0);
  return s.unit_ids?.length || 0;
});

const heldBindingsSummary = computed(() => {
  const s = heldSession.value;
  if (!s) return '—';
  const list = s.bindings?.length ? s.bindings : [{ module_id: s.module_id, seg: s.seg, unit_ids: s.unit_ids }];
  return list
    .map((b) => `模块${b.module_id}(SEG ${b.seg}): 臂${b.unit_ids.map(formatArmLabel).join('/')}`)
    .join(' · ');
});

const heldRemainingText = computed(() => {
  const expiresAt = heldSession.value?.expires_at;
  if (!expiresAt) return '不限时';
  const left = new Date(expiresAt).getTime() - Date.now();
  if (!Number.isFinite(left) || left <= 0) return '即将失效';
  const minutes = Math.ceil(left / 60000);
  return minutes >= 60 ? `剩余约 ${Math.round(minutes / 60)} 小时` : `剩余约 ${minutes} 分钟`;
});

// ---------- 生命周期、同标签页恢复校验与并发防串话状态 ----------
const sessionVerifyError = ref('');
const sessionVerifyBusy = ref(false);
const sessionVerifyTargetId = ref<string | null>(null);
const sessionVerifyPendingStep = ref<1 | 2 | 3 | null>(null);
let isComponentUnmounted = false;
let leavingToFineTuning = false;
let mountedAuthEpoch = sessionStore.authEpoch;
let sessionOpSeq = 0;
let initLoadSeq = 0;

const isAlive = (epoch = mountedAuthEpoch) =>
  !isComponentUnmounted && sessionStore.authEpoch === epoch;

// ---------- 当前模块下机械臂列表与逐台绑定 ----------
const currentModuleUnits = ref<any[]>([]);
const unitsLoading = ref(false);
const selectedUnitId = ref<number | null>(null);
const bindingBusy = ref(false);
const bindingUnitId = ref<number | null>(null);
const bindingElapsed = ref(0);
const lastBindError = ref('');
let bindingTimer: ReturnType<typeof setInterval> | null = null;

const selectedUnitObj = computed(() =>
  currentModuleUnits.value.find((u: any) => Number(u.Unit_ID) === Number(selectedUnitId.value)) || null,
);

const unwrapList = (response: any): any[] => {
  if (Array.isArray(response)) return response;
  return Array.isArray(response?.data) ? response.data : [];
};

const loadUnitsForCurrentModule = async () => {
  const loadEpoch = mountedAuthEpoch;
  selectedUnitId.value = null;
  lastBindError.value = '';
  const targetSeg = currentModuleId.value;
  if (targetSeg === null) {
    currentModuleUnits.value = [];
    return;
  }
  unitsLoading.value = true;
  try {
    const res = await getUnitsByDeviceApi(targetSeg);
    if (!isAlive(loadEpoch) || currentModuleId.value !== targetSeg) return;
    const list = controlUnits(unwrapList(res), targetSeg)
      .filter((u: any) => Number.isInteger(u.id) && u.id > 0);
    currentModuleUnits.value = list;
    // 默认选中第一台尚未绑定的机械臂，方便连续上电绑定
    const firstUnbound = list.find((u: any) => !isUnitBound(targetSeg, Number(u.Unit_ID)));
    const preferred = firstUnbound || list[0];
    selectedUnitId.value = preferred ? Number(preferred.Unit_ID) : null;
  } catch {
    if (!isAlive(loadEpoch)) return;
    currentModuleUnits.value = [];
  } finally {
    if (!isComponentUnmounted) {
      unitsLoading.value = false;
    }
  }
};

const handleCellClick = (cell: { x: number; y: number }) => {
  if (bindingBusy.value) return;
  selectedStandaloneModuleId.value = null;
  selectedCell.value = { x: cell.x, y: cell.y };
  inputX.value = cell.x;
  inputY.value = cell.y;
};

const selectStandaloneModule = (seg: number) => {
  if (bindingBusy.value) return;
  selectedStandaloneModuleId.value = seg;
  lastBindError.value = '';
};

const syncCoordFromInputs = () => {
  if (inputX.value >= 1 && inputX.value <= 8 && inputY.value >= 1 && inputY.value <= 8) {
    selectedStandaloneModuleId.value = null;
    selectedCell.value = { x: Number(inputX.value), y: Number(inputY.value) };
  }
};

const focusBoundModule = (binding: ControlSessionBinding) => {
  if (bindingBusy.value) return;
  if (binding.x && binding.y && binding.x >= 1 && binding.x <= matrixSize && binding.y >= 1 && binding.y <= matrixSize) {
    selectedStandaloneModuleId.value = null;
    selectedCell.value = { x: binding.x, y: binding.y };
    inputX.value = binding.x;
    inputY.value = binding.y;
    return;
  }
  const seg = parseSeg(binding.module_id);
  if (seg === null) return;
  const gridded = deviceList.value.find((item: any) =>
    !item?.del_flag && !item?.Del_flag &&
    parseSeg(item?.Module_ID ?? item?.Module_id ?? item?.Device_ID) === seg &&
    matrixCoordsForDevice(item) !== null,
  );
  if (gridded) {
    const coords = matrixCoordsForDevice(gridded)!;
    selectedStandaloneModuleId.value = null;
    selectedCell.value = { x: coords.x, y: coords.y };
    inputX.value = coords.x;
    inputY.value = coords.y;
  } else if (ungriddedDevices.value.some((item) => item.seg === seg)) {
    selectedStandaloneModuleId.value = seg;
  }
};

const selectArmForBind = (unitId: number) => {
  selectedUnitId.value = unitId;
  lastBindError.value = '';
};

const clearBindingTimer = () => {
  if (bindingTimer !== null) {
    clearInterval(bindingTimer);
    bindingTimer = null;
  }
};

const handleBindSingleArm = async () => {
  const targetModuleId = currentModuleId.value;
  const targetSeg = currentModuleSeg.value;
  if (
    !isAlive()
    || sessionBusy.value
    || !selectedUnitObj.value
    || targetModuleId === null
    || targetSeg === null
    || bindingBusy.value
    || sessionVerifyBusy.value
    || Boolean(sessionVerifyError.value)
  ) {
    return;
  }
  const opEpoch = mountedAuthEpoch;
  const opSeq = ++sessionOpSeq;
  const targetUnitId = Number(selectedUnitObj.value.Unit_ID);
  bindingBusy.value = true;
  bindingUnitId.value = targetUnitId;
  bindingElapsed.value = 0;
  lastBindError.value = '';
  bindingTimer = setInterval(() => {
    if (!isAlive(opEpoch) || sessionOpSeq !== opSeq) {
      clearBindingTimer();
      return;
    }
    bindingElapsed.value += 1;
  }, 1000);

  try {
    const priorSessionIds = Array.from(
      new Set(
        [
          activeSessionId.value,
          heldSession.value?.id ?? null,
          sessionStore.tabWorkflow?.sessionId ?? null,
        ].filter((id): id is string => Boolean(id)),
      ),
    );
    const standalone = selectedStandaloneDevice.value;
    const bindX = standalone ? (standalone.coords?.x ?? 0) : selectedCell.value.x;
    const bindY = standalone ? (standalone.coords?.y ?? 0) : selectedCell.value.y;
    const payload: Record<string, any> = {
      x: bindX,
      y: bindY,
      module_id: targetModuleId,
      device_id: targetModuleId,
      unit_ids: [targetUnitId],
      ...(connectionRevision.value !== null ? { connection_revision: connectionRevision.value } : {}),
      ...(activeSessionId.value ? { session_id: activeSessionId.value } : {}),
    };
    const res = await createModule(payload);
    if (!isAlive(opEpoch) || sessionOpSeq !== opSeq) return;
    const data = res?.data || {};
    if (!data.session_id) {
      const errMsg = data.session_error
        ? `物理握手完成但会话登记失败（${data.session_error}），请重试绑定`
        : '会话登记失败，未能生成有效绑定会话，请重试绑定';
      lastBindError.value = errMsg;
      ElMessage.error(errMsg);
      return;
    }
    const newSessionId = String(data.session_id);
    const supersededIds = priorSessionIds.filter((id) => id !== newSessionId);
    if (supersededIds.length > 0) {
      supersededIds.forEach((oldId) => {
        sessionStore.clearSnapshot(oldId);
        sessionStore.clearTabWorkflow(oldId);
      });
      resetStep2LocalState();
      if (sessionStore.enabled) {
        ElMessage.info('已建立新绑定会话（原会话已被新握手取代），微调累计已开始新周期');
      }
    }
    activeSessionId.value = newSessionId;
    sessionAdopted.value = true;
    sessionVerifyError.value = '';
    sessionVerifyTargetId.value = null;
    sessionVerifyPendingStep.value = null;
    if (typeof data.connection_revision === 'number' && Number.isFinite(data.connection_revision)) {
      connectionRevision.value = data.connection_revision;
    }
    if (data.session?.bindings?.length) {
      sessionBindings.value = data.session.bindings;
      heldSession.value = data.session;
    } else {
      const existing = sessionBindings.value.find((b) => Number(b.module_id) === targetModuleId);
      if (existing) {
        if (!existing.unit_ids.includes(targetUnitId)) existing.unit_ids.push(targetUnitId);
      } else {
        sessionBindings.value.push({
          module_id: targetModuleId,
          device_id: targetModuleId,
          x: standalone ? (standalone.coords?.x ?? null) : selectedCell.value.x,
          y: standalone ? (standalone.coords?.y ?? null) : selectedCell.value.y,
          seg: Number(data.seg ?? targetSeg),
          unit_ids: [targetUnitId],
        });
      }
    }
    // 保持开启时，首次握手即留下本标签的快照键供 02 刷新核对。null 表示尚无微调历史。
    if (sessionStore.enabled && !sessionStore.loadSnapshot(newSessionId)) {
      sessionStore.saveSnapshot(newSessionId, null, opEpoch);
    }
    syncTabWorkflow(1);
    syncWorkbenchRouteQuery();
    ElMessage.success(`模块 ${targetModuleId} · 机械臂 ${formatArmLabel(targetUnitId)} 绑定成功（SEG ${data.seg ?? targetSeg}）`);
    // 自动高亮本模块下一台未绑定的机械臂，丝滑衔接逐台上电
    const nextUnbound = currentModuleUnits.value.find(
      (u: any) => !isUnitBound(targetModuleId, Number(u.Unit_ID)),
    );
    if (nextUnbound) {
      selectedUnitId.value = Number(nextUnbound.Unit_ID);
    }
  } catch (err: any) {
    if (!isAlive(opEpoch) || sessionOpSeq !== opSeq) return;
    const detail = err?.response?.data?.detail;
    const msg = typeof detail === 'string'
      ? detail
      : detail?.reason || detail?.message || '机械臂绑定握手超时或失败，请确认仅该臂上电后重试';
    lastBindError.value = msg;
    ElMessage.error(msg);
  } finally {
    clearBindingTimer();
    if (sessionOpSeq === opSeq || isComponentUnmounted) {
      bindingBusy.value = false;
      bindingUnitId.value = null;
    }
  }
};

// ---------- Step 2：作业级下发图纸 + 跨模块全臂实时监控 ----------
const drawingOptions = ref<Array<{ drawingId: number | null; drawingName: string; drawingSource: 'database' | 'builtin_mock' }>>([]);
const selectedDrawingKey = ref('');
const drawingBusy = ref(false);
const drawingDispatchStatus = ref<TabDrawingDispatchStatus>('idle');
const drawingDispatchError = ref('');
const activeDispatchGeneration = ref<string | null>(null);
const drawingDispatched = computed(() => drawingDispatchStatus.value === 'dispatched');
const drawingSimulated = ref(false);
const pointCloudViews = ref<Array<{ name: string; label: string; url: string }>>([]);
const step2WsConnected = ref(false);
const livePositions = reactive<Record<string, [number | null, number | null, number | null]>>({});
const step2Baselines = reactive<Record<string, DrawingBaselineState>>({});
const step2Clock = ref(performance.now());
let step2Socket: WebSocket | null = null;
let step2TickTimer: ReturnType<typeof setInterval> | undefined;

const normalizeSessionBindings = (session: ControlSession): ControlSessionBinding[] =>
  session.bindings?.length
    ? session.bindings.map((b) => ({
        ...b,
        unit_ids: [...(b.unit_ids ?? b.arm_ids ?? [])],
      }))
    : [{
        module_id: session.module_id,
        device_id: session.device_id,
        x: session.x,
        y: session.y,
        seg: session.seg,
        unit_ids: [...session.unit_ids],
      }];

const serializeStep2Baselines = (): Record<string, unknown> => {
  const out: Record<string, unknown> = {};
  for (const [key, baseline] of Object.entries(step2Baselines)) {
    out[key] = JSON.parse(JSON.stringify(baseline));
  }
  return out;
};

const resetStep2LocalState = () => {
  drawingBusy.value = false;
  drawingDispatchStatus.value = 'idle';
  drawingDispatchError.value = '';
  activeDispatchGeneration.value = null;
  drawingSimulated.value = false;
  pointCloudViews.value = [];
  for (const key of Object.keys(step2Baselines)) delete step2Baselines[key];
};

const clearLocalSessionToStep1 = () => {
  activeSessionId.value = null;
  sessionBindings.value = [];
  heldSession.value = null;
  sessionAdopted.value = false;
  resetStep2LocalState();
  activeStep.value = 1;
};

const syncWorkbenchRouteQuery = () => {
  if (!isAlive() || typeof router.replace !== 'function') return;
  // 「会话保持」关闭时不向 URL 写入 step/session，避免 F5 冷刷新凭 URL 自动恢复会话。
  if (!activeSessionId.value || !sessionStore.enabled) {
    if (route.query.session || route.query.step) {
      void router.replace({ path: '/ModuleManagement', query: {} });
    }
    return;
  }
  const nextStep = String(activeStep.value);
  const nextSession = activeSessionId.value;
  if (route.query.step === nextStep && route.query.session === nextSession) return;
  void router.replace({
    path: '/ModuleManagement',
    query: { step: nextStep, session: nextSession },
  });
};

const parseDrawingKeyMeta = (key: string): { drawingSource: 'database' | 'builtin_mock'; drawingId: number | null } => {
  if (!key) return { drawingSource: 'database', drawingId: null };
  const [sourceRaw, idRaw] = key.split(':');
  const drawingSource: 'database' | 'builtin_mock' = sourceRaw === 'builtin_mock' ? 'builtin_mock' : 'database';
  if (drawingSource === 'builtin_mock') return { drawingSource, drawingId: null };
  const parsed = Number(idRaw);
  return { drawingSource, drawingId: Number.isInteger(parsed) && parsed > 0 ? parsed : null };
};

const syncTabWorkflow = (overrideStep?: 1 | 2 | 3, fineTuningQuery?: TabFineTuningRouteQuery | null) => {
  if (!activeSessionId.value || sessionStore.authEpoch !== mountedAuthEpoch) return;
  const existing = sessionStore.tabWorkflow?.sessionId === activeSessionId.value
    ? sessionStore.tabWorkflow
    : null;
  const chosen = selectedDrawingObj.value;
  const parsedMeta = parseDrawingKeyMeta(selectedDrawingKey.value);
  const drawingSource = chosen?.drawingSource
    ?? (selectedDrawingKey.value ? parsedMeta.drawingSource : (existing?.step2.drawingSource ?? 'database'));
  const drawingId = chosen
    ? (chosen.drawingSource === 'builtin_mock' ? null : chosen.drawingId)
    : (selectedDrawingKey.value ? parsedMeta.drawingId : (existing?.step2.drawingId ?? null));
  sessionStore.upsertTabWorkflow({
    sessionId: activeSessionId.value,
    connectionRevision: connectionRevision.value,
    bindings: sessionBindings.value,
    step: overrideStep ?? activeStep.value,
    selectedCell: selectedStandaloneModuleId.value !== null ? null : { ...selectedCell.value },
    selectedModuleId: selectedStandaloneModuleId.value,
    ...(fineTuningQuery !== undefined ? { fineTuningQuery } : {}),
    step2: {
      selectedDrawingKey: selectedDrawingKey.value,
      drawingId,
      drawingSource,
      drawingSimulated: drawingSimulated.value,
      dispatchStatus: drawingDispatchStatus.value,
      dispatchError: drawingDispatchError.value,
      dispatchGeneration: activeDispatchGeneration.value,
      pointCloudViews: pointCloudViews.value.map((v) => ({ ...v })),
      step2Baselines: serializeStep2Baselines(),
    },
  }, mountedAuthEpoch);
};

const restoreStep2FromTabWorkflow = (wf: TabWorkflowState) => {
  selectedDrawingKey.value = wf.step2.selectedDrawingKey || '';
  drawingDispatchStatus.value = wf.step2.dispatchStatus;
  drawingBusy.value = wf.step2.dispatchStatus === 'dispatching';
  drawingDispatchError.value = wf.step2.dispatchError || '';
  activeDispatchGeneration.value = wf.step2.dispatchGeneration ?? null;
  drawingSimulated.value = Boolean(wf.step2.drawingSimulated);
  pointCloudViews.value = (wf.step2.pointCloudViews || []).map((v) => ({ ...v }));
  for (const key of Object.keys(step2Baselines)) delete step2Baselines[key];
  for (const [key, raw] of Object.entries(wf.step2.step2Baselines || {})) {
    // restoreDrawingBaseline 会对未锁定的基准自动清空 samples 与 stableSince，
    // 确保离页无反馈间隔绝不计入 10 秒静止锁定时长；已锁定的基准则保留固定值。
    const restored = restoreDrawingBaseline(raw);
    if (restored) {
      step2Baselines[key] = restored;
    }
  }
};

const buildRestoredFineTuningQuery = (
  wf: TabWorkflowState | null,
  session: ControlSession,
): TabFineTuningRouteQuery => {
  const bindings = normalizeSessionBindings(session);
  const saved = wf?.fineTuningQuery;
  const matchedBinding = saved?.module_id !== undefined && saved?.module_id !== null
    ? bindings.find((b) => Number(b.module_id) === Number(saved.module_id))
    : null;
  const primary = matchedBinding || bindings[0];
  const savedUnitId = saved?.unit_id !== undefined && saved?.unit_id !== null ? Number(saved.unit_id) : null;
  const validUnitId = savedUnitId !== null && primary?.unit_ids.some((id) => Number(id) === savedUnitId)
    ? savedUnitId
    : primary?.unit_ids[0];
  const query: TabFineTuningRouteQuery = {
    module_id: primary ? primary.module_id : session.module_id,
    device_id: primary ? (primary.device_id ?? primary.module_id) : (session.device_id ?? session.module_id),
    ...(primary?.x !== null && primary?.x !== undefined ? { x: primary.x } : (session.x !== null ? { x: session.x } : {})),
    ...(primary?.y !== null && primary?.y !== undefined ? { y: primary.y } : (session.y !== null ? { y: session.y } : {})),
    ...(validUnitId !== undefined ? { unit_id: validUnitId } : {}),
    session: session.id,
    from_workbench: '1',
  };
  if (saved?.drawing_source) query.drawing_source = saved.drawing_source;
  if (saved?.drawing_id !== undefined) query.drawing_id = saved.drawing_id;
  if (saved?.drawing_simulated) query.drawing_simulated = saved.drawing_simulated;
  if (saved?.views_ready) query.views_ready = saved.views_ready;
  return query;
};

const drawingOptionKey = (item: { drawingId: number | null; drawingSource?: string }) =>
  `${item.drawingSource || 'database'}:${item.drawingId ?? 'builtin'}`;

const selectedDrawingObj = computed(() =>
  drawingOptions.value.find((item) => drawingOptionKey(item) === selectedDrawingKey.value) || null,
);

const baselineStatusInfo = (baseline: DrawingBaselineState | undefined) => {
  void step2Clock.value;
  if (!baseline) return { label: '待下发', tagType: 'info' as const };
  if (baseline.status === 'locked') return { label: '基准已锁定', tagType: 'success' as const };
  if (baseline.status === 'failed') return { label: '下发异常', tagType: 'danger' as const };
  if (!baseline.motionObserved) return { label: '等待运动反馈', tagType: 'warning' as const };
  if (baseline.stableSince === null) return { label: '运动观测中', tagType: 'warning' as const };
  const remaining = Math.max(0, Math.ceil((DRAWING_BASELINE_STABLE_MS - (step2Clock.value - baseline.stableSince)) / 1000));
  return { label: `静止锁定中 ${remaining}s`, tagType: 'primary' as const };
};

const step2ArmRows = computed(() => {
  const rows: Array<{
    module_id: number;
    seg: number;
    unit_id: number;
    arm: number;
    positions: [number | null, number | null, number | null];
    baselineLabel: string;
    baselineTagType: 'info' | 'success' | 'warning' | 'danger' | 'primary';
  }> = [];
  for (const b of sessionBindings.value) {
    for (const uid of b.unit_ids) {
      const key = `${b.seg}:${armNumber(uid)}`;
      const bKey = `${b.module_id}:${uid}`;
      const info = baselineStatusInfo(step2Baselines[bKey]);
      rows.push({
        module_id: b.module_id,
        seg: b.seg,
        unit_id: uid,
        arm: armNumber(uid),
        positions: livePositions[key] || [null, null, null],
        baselineLabel: info.label,
        baselineTagType: info.tagType,
      });
    }
  }
  return rows;
});

const formatLivePos = (val: number | null, unit: string) =>
  typeof val === 'number' && Number.isFinite(val) ? `${val.toFixed(2)}${unit}` : '—';

const closeStep2Socket = () => {
  step2WsConnected.value = false;
  if (step2TickTimer !== undefined) {
    clearInterval(step2TickTimer);
    step2TickTimer = undefined;
  }
  if (step2Socket) {
    const old = step2Socket;
    step2Socket = null;
    old.close();
  }
};

const openStep2Socket = () => {
  if (!isAlive() || activeStep.value !== 2) return;
  if (step2Socket && step2Socket.readyState <= WebSocket.OPEN) return;
  closeStep2Socket();
  if (typeof WebSocket === 'undefined') return;
  const socketEpoch = mountedAuthEpoch;
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${protocol}//${window.location.host}/api/control/feedback/ws`);
  step2Socket = ws;
  step2TickTimer = setInterval(() => {
    if (!isAlive(socketEpoch) || step2Socket !== ws || activeStep.value !== 2) {
      closeStep2Socket();
      return;
    }
    const now = performance.now();
    step2Clock.value = now;
    Object.values(step2Baselines).forEach((b) => tickDrawingBaseline(b, now));
  }, 500);
  ws.onopen = () => {
    if (!isAlive(socketEpoch) || step2Socket !== ws) {
      ws.close();
      return;
    }
    step2WsConnected.value = true;
  };
  ws.onclose = () => { if (step2Socket === ws) step2WsConnected.value = false; };
  ws.onmessage = (event) => {
    if (!isAlive(socketEpoch) || step2Socket !== ws) {
      ws.close();
      return;
    }
    try {
      const fb = JSON.parse(event.data);
      if (!fb || fb.module_id_space !== 'seg') return;
      const did = Number(fb.device_id);
      if (!Number.isInteger(did) || did < 1 || did > 15) return;
      const axisIdx = (did - 1) % 3;
      const arm = Math.floor((did - 1) / 3) + 1;
      const seg = Number(fb.module_id);
      const now = performance.now();
      const expectedTypes = ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'];
      if (fb.data_type === expectedTypes[axisIdx] || fb.data_type === 'axis_encoder') {
        const pos = Number(fb.position);
        if (fb.position_valid !== false && Number.isFinite(pos)) {
          const key = `${seg}:${arm}`;
          if (!livePositions[key]) livePositions[key] = [null, null, null];
          livePositions[key][axisIdx] = pos;
          for (const b of sessionBindings.value) {
            if (Number(b.seg) !== seg) continue;
            for (const uid of b.unit_ids) {
              if (armNumber(uid) !== arm) continue;
              const baseline = step2Baselines[`${b.module_id}:${uid}`];
              if (baseline) observeDrawingPosition(baseline, axisIdx, pos, now);
            }
          }
        }
      } else if (fb.data_type === 'axis_status') {
        const bits = Number(fb.status_bits);
        const running = fb.axis_state === 1 || (Number.isInteger(bits) && (bits & 2) !== 0);
        if (running) {
          for (const b of sessionBindings.value) {
            if (Number(b.seg) !== seg) continue;
            for (const uid of b.unit_ids) {
              if (armNumber(uid) !== arm) continue;
              const baseline = step2Baselines[`${b.module_id}:${uid}`];
              if (baseline) observeDrawingRunning(baseline, now);
            }
          }
        }
      }
    } catch { /* ignore */ }
  };
};

const loadDrawingOptions = async () => {
  const loadEpoch = mountedAuthEpoch;
  try {
    const res = await getFineTuningDrawingOptions();
    if (!isAlive(loadEpoch)) return;
    const list = Array.isArray(res?.data) ? res.data : [];
    drawingOptions.value = list;
    if (!selectedDrawingKey.value && list.length) {
      selectedDrawingKey.value = drawingOptionKey(list[0]);
    }
  } catch {
    if (!isAlive(loadEpoch)) return;
    drawingOptions.value = [];
  }
};

const goStep1 = () => {
  if (bindingBusy.value || drawingBusy.value || sessionVerifyBusy.value) return;
  activeStep.value = 1;
  syncTabWorkflow(1);
  syncWorkbenchRouteQuery();
};

const goStep2 = async () => {
  if (sessionVerifyBusy.value) return;
  if (sessionVerifyError.value) {
    ElMessage.warning('当前会话核对尚未通过，请先点击重试核对');
    return;
  }
  if (skipDrawingMode.value) {
    ElMessage.warning('当前处于跳过图纸模式，无需执行步骤 02，请直接进入姿态微调');
    return;
  }
  if (totalBoundArms.value === 0) {
    ElMessage.warning('请先绑定至少 1 台机械臂');
    return;
  }
  activeStep.value = 2;
  syncTabWorkflow(2);
  syncWorkbenchRouteQuery();
  openStep2Socket();
  await loadDrawingOptions();
};

const handleDispatchDrawing = async () => {
  if (sessionVerifyBusy.value) return;
  if (sessionVerifyError.value) {
    ElMessage.warning('当前会话核对尚未通过，请先重试核对后再下发图纸');
    return;
  }
  if (!selectedDrawingObj.value || drawingBusy.value || drawingDispatchStatus.value === 'dispatching') return;
  if (!activeSessionId.value) {
    ElMessage.warning('当前缺少有效绑定会话，请先在步骤 1 完成机械臂绑定');
    return;
  }
  const dispatchEpoch = mountedAuthEpoch;
  drawingBusy.value = true;
  drawingDispatchStatus.value = 'dispatching';
  drawingDispatchError.value = '';
  const item = selectedDrawingObj.value;
  const gen = `wb-${globalThis.crypto?.randomUUID?.() || `${Date.now()}_${Math.random().toString(36).slice(2)}`}`;
  activeDispatchGeneration.value = gen;
  const dispatchSessionId = activeSessionId.value;
  openStep2Socket();
  // 在调用后端前即创建基准观测状态，完整捕获图纸下发引发的运动脉冲
  for (const key of Object.keys(step2Baselines)) delete step2Baselines[key];
  for (const b of sessionBindings.value) {
    for (const uid of b.unit_ids) {
      const posKey = `${b.seg}:${armNumber(uid)}`;
      const seeds = livePositions[posKey] || [null, null, null];
      step2Baselines[`${b.module_id}:${uid}`] = createDrawingBaseline({
        generation: gen,
        unitId: Number(uid),
        seg: Number(b.seg),
        connectionRevision: connectionRevision.value,
        drawingId: item.drawingSource === 'builtin_mock' ? null : item.drawingId,
        drawingSource: item.drawingSource || 'database',
      }, seeds);
    }
  }
  if (dispatchSessionId) {
    syncTabWorkflow(2);
  }
  try {
    const payload: Record<string, any> = {
      session_id: dispatchSessionId,
      drawing_id: item.drawingSource === 'builtin_mock' ? null : item.drawingId,
      drawing_source: item.drawingSource || 'database',
      ...(connectionRevision.value !== null ? { connection_revision: connectionRevision.value } : {}),
    };
    const res: any = await sendCoordination(payload);
    if (sessionStore.authEpoch !== dispatchEpoch) return;
    const views = res?.views || {};
    const stamp = Date.now();
    const labels: Record<string, string> = { top: '俯视图', front: '正视图', side: '侧视图' };
    const builtViews = ['top', 'front', 'side']
      .filter((k) => Boolean(views[k]))
      .map((k) => ({
        name: k,
        label: labels[k],
        url: `${views[k]}${views[k].includes('?') ? '&' : '?'}t=${stamp}`,
      }));

    if (isAlive(dispatchEpoch) && activeDispatchGeneration.value === gen && activeSessionId.value === dispatchSessionId) {
      drawingDispatchStatus.value = 'dispatched';
      drawingDispatchError.value = '';
      drawingSimulated.value = Boolean(res?.simulated);
      const now = performance.now();
      Object.values(step2Baselines).forEach((baseline) => confirmDrawingBaseline(baseline, now));
      pointCloudViews.value = builtViews;
      if (dispatchSessionId) {
        sessionStore.finishTabStep2Dispatch(dispatchSessionId, gen, {
          ok: true,
          simulated: Boolean(res?.simulated),
          views: builtViews,
          baselines: serializeStep2Baselines(),
        }, dispatchEpoch);
      }
      ElMessage.success(res?.simulated ? '目标图纸模拟下发成功，已开始模拟运动与基准锁定' : '目标图纸已下发，已绑机械臂开始运动');
    } else if (dispatchSessionId) {
      // 原页面已卸载（用户在下发进行中同标签页离页）：直接把真实结果回写到同标签页内存状态
      sessionStore.finishTabStep2Dispatch(dispatchSessionId, gen, {
        ok: true,
        simulated: Boolean(res?.simulated),
        views: builtViews,
      }, dispatchEpoch);
    }
  } catch (err: any) {
    if (sessionStore.authEpoch !== dispatchEpoch) return;
    const detail = err?.response?.data?.detail;
    const errMsg = typeof detail === 'string'
      ? detail
      : detail?.reason || detail?.message || err?.message || '目标图纸下发失败';
    if (isAlive(dispatchEpoch) && activeDispatchGeneration.value === gen && activeSessionId.value === dispatchSessionId) {
      drawingDispatchStatus.value = 'failed';
      drawingDispatchError.value = errMsg;
      Object.values(step2Baselines).forEach((baseline) => {
        baseline.status = 'failed';
        baseline.values = null;
        baseline.stableSince = null;
      });
      if (dispatchSessionId) {
        sessionStore.finishTabStep2Dispatch(dispatchSessionId, gen, {
          ok: false,
          error: errMsg,
          baselines: serializeStep2Baselines(),
        }, dispatchEpoch);
      }
    } else if (dispatchSessionId) {
      sessionStore.finishTabStep2Dispatch(dispatchSessionId, gen, {
        ok: false,
        error: errMsg,
      }, dispatchEpoch);
    }
    /* 拦截器已提示 */
  } finally {
    if (isAlive(dispatchEpoch) && activeDispatchGeneration.value === gen) {
      drawingBusy.value = false;
    }
  }
};

// ---------- 进入 Step 3（跨模块姿态微调） ----------
const enterFineTuningForArm = (targetModuleId?: number, targetUnitId?: number) => {
  if (sessionVerifyBusy.value) return;
  if (sessionVerifyError.value) {
    ElMessage.warning('当前会话核对尚未通过，请先点击重试核对');
    return;
  }
  if (drawingBusy.value || drawingDispatchStatus.value === 'dispatching') {
    ElMessage.warning('目标图纸下发进行中，请等待完成后再进入微调');
    return;
  }
  closeStep2Socket();
  if (!activeSessionId.value || !sessionBindings.value.length) {
    ElMessage.warning('请先完成机械臂绑定后再进入微调');
    return;
  }
  const primary = (targetModuleId !== undefined && targetModuleId !== null
    ? sessionBindings.value.find((b) => Number(b.module_id) === Number(targetModuleId))
    : null) || sessionBindings.value[0];
  if (!primary) return;

  let handoffSnapshot: Record<string, unknown> | null = null;
  // 将步骤 2 已观测/锁定的基准状态与图纸上下文同步写入会话快照，避免进入步骤 3 后丢失运动记录
  if (activeSessionId.value && drawingDispatched.value && selectedDrawingObj.value) {
    const existing = (sessionStore.enabled
      ? sessionStore.loadSnapshot<any>(activeSessionId.value)
      : sessionStore.loadTabFineTuningSnapshot<any>(activeSessionId.value))
      ?? sessionStore.loadTabFineTuningSnapshot<any>(activeSessionId.value)
      ?? sessionStore.loadSnapshot<any>(activeSessionId.value)
      ?? {};
    const primaryBaselines: Record<string, DrawingBaselineState> = {};
    const allModuleBaselines: Record<string, Record<string, DrawingBaselineState>> = {};
    const totals = { ...existing.tuningTotals };
    const singleModule = sessionBindings.value.length === 1;
    for (const b of sessionBindings.value) {
      const mKey = String(b.module_id);
      allModuleBaselines[mKey] = {};
      for (const uid of b.unit_ids) {
        const baseline = step2Baselines[`${b.module_id}:${uid}`];
        if (!baseline) continue;
        const key = tuningTotalsKey(Number(b.module_id), Number(b.seg), Number(uid));
        const legacy = legacyTuningTotals(existing, b, uid, singleModule);
        const priorBaseline = existing.crossModuleDrawingBaselines?.[mKey]?.[uid] ??
          (legacy || singleModule ? existing.drawingBaselines?.[uid] : undefined);
        const sameGeneration = priorBaseline?.generation === baseline.generation && priorBaseline.seg === baseline.seg &&
          priorBaseline.unitId === baseline.unitId && priorBaseline.connectionRevision === baseline.connectionRevision;
        const copy = JSON.parse(JSON.stringify(sameGeneration && priorBaseline.status === 'locked' ? priorBaseline : baseline));
        allModuleBaselines[mKey][String(uid)] = copy;
        if (Number(b.module_id) === Number(primary.module_id)) {
          primaryBaselines[String(uid)] = copy;
        }
        if (!baseline.confirmed || baseline.status === 'failed' || baseline.seg !== Number(b.seg) ||
            baseline.unitId !== Number(uid) || baseline.connectionRevision !== connectionRevision.value) continue;
        const prior = totals[key] ?? legacy;
        // 同周期的旧账本可能缺失或已有未知历史，保留其原始状态。
        if (sameGeneration) {
          if (prior) totals[key] = prior;
          continue;
        }
        const oldBatches = Object.values(existing.armProfiles ?? {}).flatMap((profile: any) => {
          const batch = profile?.batch;
          return Number(profile?.unitId) === Number(uid) && batch?.id && batch.seg === baseline.seg &&
            (batch.module_id == null ? singleModule : Number(batch.module_id) === Number(b.module_id)) ? [batch.id] : [];
        });
        totals[key] = resetDrawingTuningTotals(baseline.generation, prior, oldBatches);
      }
    }
    handoffSnapshot = {
      ...existing,
      drawingBaselines: Object.keys(primaryBaselines).length ? primaryBaselines : existing.drawingBaselines,
      crossModuleDrawingBaselines: allModuleBaselines,
      tuningTotals: totals,
      drawingSimulated: drawingSimulated.value,
      sharedDrawingId: selectedDrawingObj.value.drawingSource === 'builtin_mock' ? 0 : Number(selectedDrawingObj.value.drawingId || 0),
      sharedDrawingSource: selectedDrawingObj.value.drawingSource || 'database',
      sharedDrawingViews: pointCloudViews.value.map((v) => ({ ...v })),
    };
    sessionStore.saveSnapshot(activeSessionId.value, handoffSnapshot, mountedAuthEpoch);
  }

  const query: TabFineTuningRouteQuery = {
    module_id: primary.module_id,
    device_id: primary.device_id ?? primary.module_id,
    ...(primary.x !== null ? { x: primary.x } : {}),
    ...(primary.y !== null ? { y: primary.y } : {}),
    session: activeSessionId.value,
    ...(targetUnitId !== undefined && targetUnitId !== null ? { unit_id: targetUnitId } : {}),
    from_workbench: '1',
  };
  if (drawingDispatched.value && selectedDrawingObj.value) {
    query.drawing_source = selectedDrawingObj.value.drawingSource || 'database';
    if (selectedDrawingObj.value.drawingId !== null) query.drawing_id = selectedDrawingObj.value.drawingId;
    if (drawingSimulated.value) query.drawing_simulated = '1';
    if (pointCloudViews.value.length) query.views_ready = '1';
  }
  syncTabWorkflow(3, query);
  if (handoffSnapshot) {
    sessionStore.saveTabFineTuningSnapshot(activeSessionId.value, handoffSnapshot, mountedAuthEpoch);
  }
  leavingToFineTuning = true;
  router.push({ name: 'FineTuningPage', query });
};

const enterFineTuningStep = () => enterFineTuningForArm();

// ---------- 已有会话续接、同标签页返回校验与关闭 ----------
const applyFocusFromRestore = (
  wf: TabWorkflowState | null,
  normalizedBindings: ControlSessionBinding[],
): { x: number; y: number } | null => {
  const wfCell = wf?.selectedCell;
  if (wfCell && wfCell.x >= 1 && wfCell.x <= matrixSize && wfCell.y >= 1 && wfCell.y <= matrixSize) {
    selectedStandaloneModuleId.value = null;
    selectedCell.value = { ...wfCell };
    inputX.value = wfCell.x;
    inputY.value = wfCell.y;
    return { ...wfCell };
  }
  if (wf?.selectedModuleId !== undefined && wf?.selectedModuleId !== null &&
      ungriddedDevices.value.some((item) => item.seg === wf.selectedModuleId)) {
    selectedStandaloneModuleId.value = wf.selectedModuleId;
    return null;
  }
  const firstBinding = normalizedBindings[0];
  if (firstBinding?.x && firstBinding?.y &&
      firstBinding.x >= 1 && firstBinding.x <= matrixSize && firstBinding.y >= 1 && firstBinding.y <= matrixSize) {
    selectedStandaloneModuleId.value = null;
    selectedCell.value = { x: firstBinding.x, y: firstBinding.y };
    inputX.value = firstBinding.x;
    inputY.value = firstBinding.y;
    return { x: firstBinding.x, y: firstBinding.y };
  }
  const firstSeg = parseSeg(firstBinding?.module_id);
  if (firstSeg !== null && ungriddedDevices.value.some((item) => item.seg === firstSeg)) {
    selectedStandaloneModuleId.value = firstSeg;
    return null;
  }
  return null;
};

const verifyAndRestoreSession = async (targetSessionId: string, desiredStep: 1 | 2 | 3) => {
  const verifyEpoch = mountedAuthEpoch;
  const verifySeq = ++sessionOpSeq;
  const isVerifyCurrent = () => isAlive(verifyEpoch) && sessionOpSeq === verifySeq;
  sessionVerifyBusy.value = true;
  sessionVerifyTargetId.value = targetSessionId;
  sessionVerifyPendingStep.value = desiredStep;
  try {
    const res = await resumeControlSession(targetSessionId, sessionStore.ttlSeconds);
    if (!isVerifyCurrent()) return false;
    if (!res?.data?.valid || !res.data.session) {
      const reason = res?.data?.reason ?? null;
      const reasonText = SESSION_REASON_LABELS[reason || ''] || '已失效';
      sessionVerifyError.value = '';
      sessionVerifyTargetId.value = null;
      sessionVerifyPendingStep.value = null;
      sessionStore.clearTabWorkflow(targetSessionId);
      sessionStore.clearSnapshot(targetSessionId);
      clearLocalSessionToStep1();
      syncWorkbenchRouteQuery();
      ElMessage.warning(`上次会话不可续接（${reasonText}），已返回步骤 01，请重新逐台绑定机械臂`);
      return false;
    }

    sessionVerifyError.value = '';
    sessionVerifyTargetId.value = null;
    sessionVerifyPendingStep.value = null;

    const s = res.data.session;
    const normalizedBindings = normalizeSessionBindings(s);
    activeSessionId.value = s.id;
    sessionBindings.value = normalizedBindings;
    heldSession.value = s;
    sessionAdopted.value = true;
    if (typeof s.connection_revision === 'number' && Number.isFinite(s.connection_revision)) {
      connectionRevision.value = s.connection_revision;
    }

    const matchedWf = sessionStore.tabWorkflow?.sessionId === s.id ? sessionStore.tabWorkflow : null;
    if (matchedWf) {
      restoreStep2FromTabWorkflow(matchedWf);
    }

    const focusCell = applyFocusFromRestore(matchedWf, normalizedBindings);

    if (desiredStep === 3) {
      const query = buildRestoredFineTuningQuery(matchedWf, s);
      sessionStore.upsertTabWorkflow({
        sessionId: s.id,
        connectionRevision: connectionRevision.value,
        bindings: normalizedBindings,
        step: 3,
        selectedCell: focusCell,
        selectedModuleId: selectedStandaloneModuleId.value,
        fineTuningQuery: query,
      }, verifyEpoch);
      if (!isVerifyCurrent()) return false;
      leavingToFineTuning = true;
      if (typeof router.replace === 'function') {
        await router.replace({ name: 'FineTuningPage', query });
      } else {
        await router.push({ name: 'FineTuningPage', query });
      }
      return true;
    }

    if (desiredStep === 2) {
      if (skipDrawingMode.value) {
        activeStep.value = 1;
        syncTabWorkflow(1);
        syncWorkbenchRouteQuery();
        await loadUnitsForCurrentModule();
        if (!isVerifyCurrent()) return false;
        ElMessage.warning('当前处于跳过图纸模式，步骤 02 不适用；已保留当前绑定会话，可直接进入姿态微调');
        return true;
      }
      activeStep.value = 2;
      syncTabWorkflow(2);
      syncWorkbenchRouteQuery();
      openStep2Socket();
      await loadDrawingOptions();
      if (!isVerifyCurrent()) return false;
      return true;
    }

    activeStep.value = 1;
    syncTabWorkflow(1);
    syncWorkbenchRouteQuery();
    await loadUnitsForCurrentModule();
    if (!isVerifyCurrent()) return false;
    return true;
  } catch (err: any) {
    if (!isVerifyCurrent()) return false;
    const detail = err?.response?.data?.detail || err?.response?.data?.message || err?.message;
    sessionVerifyError.value = typeof detail === 'string' && detail
      ? `会话核对失败（${detail}），请检查网络或后端服务后重试核对`
      : '会话核对失败，请检查网络或后端服务后重试核对';
    ElMessage.error(sessionVerifyError.value);

    const matchedWf = sessionStore.tabWorkflow?.sessionId === targetSessionId ? sessionStore.tabWorkflow : null;
    if (matchedWf) {
      activeSessionId.value = matchedWf.sessionId;
      sessionBindings.value = matchedWf.bindings.map((b) => ({ ...b, unit_ids: [...b.unit_ids] }));
      sessionAdopted.value = true;
      restoreStep2FromTabWorkflow(matchedWf);
      applyFocusFromRestore(matchedWf, sessionBindings.value);
      if (desiredStep === 2 && !skipDrawingMode.value) {
        activeStep.value = 2;
        await loadDrawingOptions();
        if (!isVerifyCurrent()) return false;
      } else {
        activeStep.value = 1;
        await loadUnitsForCurrentModule();
        if (!isVerifyCurrent()) return false;
      }
    }
    return false;
  } finally {
    if (sessionOpSeq === verifySeq || isComponentUnmounted) {
      sessionVerifyBusy.value = false;
    }
  }
};

const retrySessionVerification = async () => {
  if (sessionVerifyBusy.value) return;
  const targetId = sessionVerifyTargetId.value || activeSessionId.value || sessionStore.tabWorkflow?.sessionId;
  if (!targetId) {
    sessionVerifyError.value = '';
    return;
  }
  const desired = sessionVerifyPendingStep.value ?? sessionStore.tabWorkflow?.step ?? activeStep.value;
  await verifyAndRestoreSession(targetId, desired);
};

const adoptHeldSession = async (targetStep: 1 | 2) => {
  if (!heldSession.value || sessionBusy.value || bindingBusy.value || sessionVerifyBusy.value) return;
  sessionBusy.value = true;
  try {
    await verifyAndRestoreSession(heldSession.value.id, targetStep);
  } finally {
    if (!isComponentUnmounted) sessionBusy.value = false;
  }
};

const handleResumeSessionDirect = async () => {
  const s = heldSession.value;
  if (!s || !sessionStore.enabled || sessionBusy.value || bindingBusy.value || sessionVerifyBusy.value) return;
  const opEpoch = mountedAuthEpoch;
  const opSeq = ++sessionOpSeq;
  sessionBusy.value = true;
  try {
    const res = await resumeControlSession(s.id, sessionStore.ttlSeconds);
    if (!isAlive(opEpoch) || sessionOpSeq !== opSeq) return;
    if (!res?.data?.valid || !res.data.session) {
      const reasonText = SESSION_REASON_LABELS[res?.data?.reason || ''] || '已失效';
      ElMessage.warning(`上次会话不可续接（${reasonText}），请重新逐台绑定机械臂`);
      sessionStore.clearTabWorkflow(s.id);
      sessionStore.clearSnapshot(s.id);
      heldSession.value = null;
      return;
    }
    const validSession = res.data.session;
    const query: TabFineTuningRouteQuery = {
      module_id: validSession.module_id,
      ...(validSession.device_id !== null ? { device_id: validSession.device_id } : {}),
      ...(validSession.x !== null ? { x: validSession.x } : {}),
      ...(validSession.y !== null ? { y: validSession.y } : {}),
      session: validSession.id,
      from_workbench: '1',
    };
    sessionStore.upsertTabWorkflow({
      sessionId: validSession.id,
      connectionRevision: validSession.connection_revision ?? connectionRevision.value,
      bindings: normalizeSessionBindings(validSession),
      step: 3,
      fineTuningQuery: query,
    }, opEpoch);
    leavingToFineTuning = true;
    router.push({ name: 'FineTuningPage', query });
  } catch {
    if (!isAlive(opEpoch) || sessionOpSeq !== opSeq) return;
    ElMessage.error('校验上次会话失败，请重新逐台绑定机械臂');
    heldSession.value = null;
  } finally {
    if (sessionOpSeq === opSeq || isComponentUnmounted) {
      sessionBusy.value = false;
    }
  }
};

const handleCloseSession = async () => {
  const targetId = activeSessionId.value || heldSession.value?.id;
  if (!targetId) return;
  const opEpoch = mountedAuthEpoch;
  try {
    await ElMessageBox.confirm(
      '结束会话仅清除 MES 绑定记录，不会给下位机发解绑或运动指令。',
      '结束本次联调会话',
      { type: 'warning', confirmButtonText: '结束会话', cancelButtonText: '取消' },
    );
  } catch {
    return;
  }
  if (!isAlive(opEpoch)) return;
  const opSeq = ++sessionOpSeq;
  sessionBusy.value = true;
  try {
    await closeControlSession(targetId);
    if (!isAlive(opEpoch) || sessionOpSeq !== opSeq) return;
    sessionStore.clearSnapshot(targetId);
    sessionStore.clearTabWorkflow(targetId);
    sessionVerifyError.value = '';
    sessionVerifyTargetId.value = null;
    sessionVerifyPendingStep.value = null;
    clearLocalSessionToStep1();
    syncWorkbenchRouteQuery();
    ElMessage.success('已清除本次会话记录');
  } finally {
    if (sessionOpSeq === opSeq || isComponentUnmounted) {
      sessionBusy.value = false;
    }
  }
};

watch(currentModuleId, () => {
  if (!isAlive()) return;
  void loadUnitsForCurrentModule();
});

watch(activeStep, (step) => {
  if (step !== 2) closeStep2Socket();
});

watch(() => sessionStore.enabled, () => {
  syncWorkbenchRouteQuery();
});

watch(selectedDrawingKey, () => {
  if (isAlive() && activeSessionId.value && !sessionVerifyError.value && !sessionVerifyBusy.value && drawingDispatchStatus.value !== 'dispatching') {
    syncTabWorkflow();
  }
});

// 监听同标签页在离页期间完成的图纸下发请求，避免重新挂载后的实例停留在 dispatching
watch(
  () => sessionStore.tabWorkflow?.step2.dispatchStatus,
  (nextStatus, prevStatus) => {
    if (!isAlive()) return;
    const wf = sessionStore.tabWorkflow;
    if (!wf || !activeSessionId.value || wf.sessionId !== activeSessionId.value) return;
    if (prevStatus !== 'dispatching') return;
    if (nextStatus === 'dispatched' && drawingDispatchStatus.value === 'dispatching') {
      drawingDispatchStatus.value = 'dispatched';
      drawingBusy.value = false;
      drawingDispatchError.value = '';
      drawingSimulated.value = Boolean(wf.step2.drawingSimulated);
      pointCloudViews.value = wf.step2.pointCloudViews.map((v) => ({ ...v }));
      const now = performance.now();
      for (const [key, raw] of Object.entries(wf.step2.step2Baselines || {})) {
        if (step2Baselines[key]) {
          confirmDrawingBaseline(step2Baselines[key], now);
        } else {
          const restored = restoreDrawingBaseline(raw);
          if (restored) step2Baselines[key] = restored;
        }
      }
      ElMessage.success(
        drawingSimulated.value
          ? '目标图纸模拟下发成功，已开始模拟运动与基准锁定'
          : '目标图纸已下发，已绑机械臂开始运动',
      );
    } else if (nextStatus === 'failed' && drawingDispatchStatus.value === 'dispatching') {
      drawingDispatchStatus.value = 'failed';
      drawingBusy.value = false;
      drawingDispatchError.value = wf.step2.dispatchError || '目标图纸下发失败';
      Object.values(step2Baselines).forEach((baseline) => {
        baseline.status = 'failed';
        baseline.values = null;
        baseline.stableSince = null;
      });
    }
  },
);

const handleConnectionChanged = (event?: Event) => {
  if (!isAlive()) return;
  const detail = (event as CustomEvent<ConnectionSettings> | undefined)?.detail;
  if (detail) {
    const incomingRev = typeof detail.revision === 'number' && Number.isFinite(detail.revision)
      ? detail.revision
      : null;
    const currentRev = connectionRevision.value;
    if (incomingRev !== null && currentRev !== null && incomingRev === currentRev) {
      // 同 revision 重复事件：绝不误清空当前活跃工作流与步骤现场
      return;
    }
    connectionRevision.value = incomingRev;
    drawingMode.value = (detail.drawing_mode as any) || 'real';
  } else {
    const opEpoch = mountedAuthEpoch;
    void getConnectionSettings()
      .then((res) => {
        if (!isAlive(opEpoch)) return;
        connectionRevision.value = res?.data?.revision ?? null;
        drawingMode.value = (res?.data?.drawing_mode as any) || 'real';
      })
      .catch(() => {});
  }
  sessionOpSeq += 1;
  sessionBusy.value = false;
  clearBindingTimer();
  bindingBusy.value = false;
  bindingUnitId.value = null;
  const hadActive = Boolean(activeSessionId.value || sessionStore.tabWorkflow);
  closeStep2Socket();
  sessionStore.clearSnapshot();
  sessionStore.clearTabWorkflow();
  sessionVerifyError.value = '';
  sessionVerifyBusy.value = false;
  sessionVerifyTargetId.value = null;
  sessionVerifyPendingStep.value = null;
  clearLocalSessionToStep1();
  syncWorkbenchRouteQuery();
  if (hadActive) {
    ElMessage.warning('连接设置已变更，已清空当前联调会话并返回步骤 01，请重新逐台绑定机械臂');
  }
};

const loadInitialData = async () => {
  const loadEpoch = mountedAuthEpoch;
  const loadSeq = ++initLoadSeq;
  const qSession = typeof route.query.session === 'string' ? route.query.session.trim() : '';
  const qStepRaw = typeof route.query.step === 'string' ? route.query.step.trim() : '';
  const hasExplicitSession = qSession.length > 0;
  const hasExplicitStep = qStepRaw === '1' || qStepRaw === '2';
  const tabWf = sessionStore.tabWorkflow;
  const matchesTabWorkflow = Boolean(
    tabWf?.sessionId && (!hasExplicitSession || tabWf.sessionId === qSession),
  );
  // 「会话保持」关闭时，仅允许同标签页内存 tabWorkflow 触发恢复；冷刷新即使残留 URL query 也回到干净步骤 01。
  const canRestoreFromUrl = sessionStore.enabled && hasExplicitSession;
  const shouldVerifyAndRestore = matchesTabWorkflow || canRestoreFromUrl;
  const shouldQueryHeldSession = !shouldVerifyAndRestore && sessionStore.enabled;
  let handedOffToVerify = false;

  if (shouldVerifyAndRestore) {
    sessionVerifyBusy.value = true;
  }

  try {
    const [devRes, connRes, sessRes] = await Promise.all([
      getDeviceListApi().catch(() => []),
      getConnectionSettings().catch(() => ({ data: { revision: 0, drawing_mode: 'real' } })),
      shouldQueryHeldSession
        ? getControlSession(sessionStore.ttlSeconds).catch(() => ({ data: { session: null } }))
        : Promise.resolve({ data: { session: null } }),
    ]);
    if (!isAlive(loadEpoch) || initLoadSeq !== loadSeq) return;
    deviceList.value = unwrapList(devRes).filter((d: any) => !d?.del_flag && !d?.Del_flag);
    connectionRevision.value = connRes?.data?.revision ?? null;
    drawingMode.value = (connRes?.data?.drawing_mode as any) || 'real';
    heldSession.value = shouldQueryHeldSession ? (sessRes?.data?.session ?? null) : null;

    // 默认聚焦到第一个已登记且位于 8x8 矩阵内的模块；若全为无网格坐标/矩阵外模块则自动选中首个可用模块
    const firstGridded = deviceList.value.find((item: any) => matrixCoordsForDevice(item) !== null);
    if (firstGridded) {
      const coords = matrixCoordsForDevice(firstGridded)!;
      selectedStandaloneModuleId.value = null;
      selectedCell.value = { x: coords.x, y: coords.y };
      inputX.value = coords.x;
      inputY.value = coords.y;
    } else if (ungriddedDevices.value.length > 0) {
      selectedStandaloneModuleId.value = ungriddedDevices.value[0].seg;
    }

    await loadUnitsForCurrentModule();
    if (!isAlive(loadEpoch) || initLoadSeq !== loadSeq) return;

    // 同标签页内存活跃进度，或开启「会话保持」时的显式 ?session=...：
    // 统一先调用 POST /control/session/{id}/resume 校验后再恢复对应步骤。
    if (shouldVerifyAndRestore) {
      const targetSessionId = canRestoreFromUrl ? qSession : tabWf!.sessionId;
      const desiredStep: 1 | 2 | 3 = hasExplicitStep
        ? (qStepRaw === '2' ? 2 : 1)
        : (tabWf && tabWf.sessionId === targetSessionId ? tabWf.step : 1);
      handedOffToVerify = true;
      await verifyAndRestoreSession(targetSessionId, desiredStep);
    } else {
      syncWorkbenchRouteQuery();
    }
  } catch {
    if (!isAlive(loadEpoch) || initLoadSeq !== loadSeq) return;
    ElMessage.error('初始化联调工作台数据失败');
  } finally {
    if (shouldVerifyAndRestore && !handedOffToVerify && (initLoadSeq === loadSeq || isComponentUnmounted)) {
      sessionVerifyBusy.value = false;
    }
  }
};

onMounted(() => {
  isComponentUnmounted = false;
  leavingToFineTuning = false;
  mountedAuthEpoch = sessionStore.authEpoch;
  window.addEventListener?.('ros-connection-changed', handleConnectionChanged);
  void loadInitialData();
});

onBeforeUnmount(() => {
  const canSyncBeforeUnmount =
    sessionStore.authEpoch === mountedAuthEpoch
    && !leavingToFineTuning
    && Boolean(activeSessionId.value)
    && !sessionVerifyError.value
    && !sessionVerifyBusy.value
    && sessionStore.tabWorkflow?.sessionId === activeSessionId.value;
  isComponentUnmounted = true;
  sessionOpSeq += 1;
  initLoadSeq += 1;
  if (canSyncBeforeUnmount) {
    // 离页前把最新步骤 2 基准状态同步到同标签页内存（不覆盖已设为 3 的目标步骤；已退出/401 时严禁回写）
    syncTabWorkflow(activeStep.value);
  }
  window.removeEventListener?.('ros-connection-changed', handleConnectionChanged);
  clearBindingTimer();
  closeStep2Socket();
});
</script>

<style scoped>
.workbench-header {
  flex-wrap: wrap;
}

.workbench-stepper {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 999px;
  background: #ffffff;
  border: 1px solid var(--mes-border);
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.04);
}

.wb-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 13px;
  border-radius: 999px;
  border: none;
  background: transparent;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--mes-text-sub);
  cursor: pointer;
  transition: all 0.2s ease;
  font-family: inherit;
}

.wb-step:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.wb-step.is-active {
  color: #ffffff;
  background: linear-gradient(135deg, var(--mes-primary-light), var(--mes-primary-dark));
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.28);
}

.wb-step.is-done {
  color: #15803d;
  background: #ecfdf5;
}

.wb-step-num {
  font-size: 11px;
  font-weight: 700;
  opacity: 0.85;
}

.wb-step-count {
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 18px;
  text-align: center;
  background: rgba(255, 255, 255, 0.22);
}

.wb-step.is-done .wb-step-count {
  background: #16a34a;
  color: #ffffff;
}

.wb-step-line {
  width: 18px;
  height: 2px;
  border-radius: 2px;
  background: var(--mes-border);
}

.session-verify-alert {
  margin-bottom: 16px;
}

.session-verify-actions {
  margin-top: 8px;
}

.session-banner {
  margin-bottom: 16px;
  border-left: 4px solid var(--mes-primary);
}

.session-banner-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.session-banner-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.session-banner-meta {
  font-size: 12.5px;
  color: var(--mes-text-sub);
}

.session-banner-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.step-kicker {
  display: inline-block;
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.9px;
  color: var(--mes-primary);
  margin-bottom: 2px;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.panel-header h3 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  color: var(--mes-text-title);
}

.title-seg {
  display: inline-block;
  margin-left: 8px;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 12px;
  background: #eff6ff;
  color: var(--mes-primary);
  border: 1px solid #bfdbfe;
}

/* Step 1 三栏布局 */
.step1-grid {
  display: grid;
  grid-template-columns: minmax(300px, 340px) minmax(0, 1fr) minmax(260px, 300px);
  gap: 16px;
  align-items: start;
}

.coord-inputs {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid var(--mes-border-light);
}

.coord-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--mes-text-sub);
}

.coord-field .el-input-number {
  width: 72px;
}

.coord-summary {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.coord-id {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--mes-text-title);
}

.matrix-board {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.matrix-row {
  display: grid;
  grid-template-columns: repeat(8, minmax(0, 1fr));
  gap: 5px;
}

.matrix-cell {
  position: relative;
  height: 36px;
  border-radius: 7px;
  border: 1px solid var(--mes-border-light);
  background: #f8fafc;
  color: var(--mes-text-faint);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.16s ease;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 0;
  font-family: inherit;
}

.matrix-cell:hover {
  border-color: var(--mes-primary-light);
  color: var(--mes-primary);
}

.matrix-cell.registered {
  background: #eff6ff;
  border-color: #bfdbfe;
  color: var(--mes-primary-dark);
}

.matrix-cell.hasBound {
  background: #ecfdf5;
  border-color: #86efac;
  color: #15803d;
}

.matrix-cell.selected {
  background: linear-gradient(135deg, var(--mes-primary-light), var(--mes-primary-dark));
  border-color: var(--mes-primary-dark);
  color: #ffffff;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.35);
}

.cell-seg-tag {
  font-size: 9px;
  line-height: 1;
  opacity: 0.78;
}

.cell-bound-dot {
  position: absolute;
  top: -4px;
  right: -4px;
  min-width: 15px;
  height: 15px;
  padding: 0 3px;
  border-radius: 999px;
  background: #16a34a;
  color: #ffffff;
  font-size: 10px;
  line-height: 15px;
  text-align: center;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
}

.matrix-legend {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 12px;
  font-size: 11.5px;
  color: var(--mes-text-sub);
}

.matrix-legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.legend-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 3px;
}
.legend-dot.is-selected { background: var(--mes-primary); }
.legend-dot.is-bound { background: #16a34a; }
.legend-dot.is-registered { background: #bfdbfe; }

.standalone-modules-box {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed var(--mes-border);
}

.standalone-modules-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--mes-text-sub);
}

.standalone-modules-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.standalone-module-chip {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid #bfdbfe;
  background: #eff6ff;
  color: var(--mes-primary-dark);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.16s ease;
  font-family: inherit;
}

.standalone-module-chip:hover:not(:disabled) {
  border-color: var(--mes-primary);
}

.standalone-module-chip.hasBound {
  background: #ecfdf5;
  border-color: #86efac;
  color: #15803d;
}

.standalone-module-chip.selected {
  background: linear-gradient(135deg, var(--mes-primary-light), var(--mes-primary-dark));
  border-color: var(--mes-primary-dark);
  color: #ffffff;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.28);
}

.standalone-chip-seg,
.standalone-chip-coord {
  font-size: 11px;
  opacity: 0.85;
}

.standalone-chip-bound {
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 999px;
  background: #16a34a;
  color: #ffffff;
  font-size: 10px;
  line-height: 16px;
  text-align: center;
}

/* 中栏逐台绑定 */
.bind-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.power-on-callout {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #92400e;
  font-size: 13px;
  line-height: 1.5;
}

.callout-badge {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 6px;
  background: #f59e0b;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
}

.arm-cards-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(175px, 1fr));
  gap: 12px;
}

.arm-slot-card {
  text-align: left;
  padding: 14px;
  border-radius: 12px;
  border: 1.5px solid var(--mes-border);
  background: #ffffff;
  cursor: pointer;
  transition: all 0.18s ease;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-family: inherit;
}

.arm-slot-card:hover:not(:disabled) {
  border-color: var(--mes-primary-light);
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.08);
}

.arm-slot-card.is-bound {
  background: #f0fdf4;
  border-color: #86efac;
}

.arm-slot-card.is-selected {
  border-color: var(--mes-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14);
}

.arm-slot-card.is-binding {
  border-color: #f59e0b;
  background: #fffbeb;
}

.arm-slot-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.arm-slot-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--mes-text-title);
}

.arm-slot-meta {
  display: flex;
  gap: 5px;
  font-size: 12px;
  color: var(--mes-text-sub);
}

.arm-slot-desc {
  font-size: 11.5px;
  color: var(--mes-text-faint);
}

.bind-action-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding: 14px 16px;
  border-radius: 12px;
  background: #f8fafc;
  border: 1px solid var(--mes-border);
}

.bind-target-info {
  font-size: 13px;
  color: var(--mes-text-main);
}

.rebind-hint {
  color: var(--mes-text-sub);
  font-size: 12px;
}

/* 右栏已绑定清单 */
.roster-empty {
  text-align: center;
  padding: 10px 0;
}

.roster-empty-hint {
  margin: 0;
  font-size: 12.5px;
  color: var(--mes-text-sub);
  line-height: 1.5;
}

.roster-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 360px;
  overflow: auto;
}

.roster-module-card {
  padding: 12px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid var(--mes-border);
  cursor: pointer;
  transition: all 0.18s ease;
}

.roster-module-card:hover,
.roster-module-card.active {
  border-color: var(--mes-primary-light);
  background: #eff6ff;
}

.roster-module-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 13px;
  color: var(--mes-text-title);
}

.roster-seg {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 5px;
  background: #dbeafe;
  color: var(--mes-primary-dark);
}

.roster-arm-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.roster-footer {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--mes-border-light);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.roster-stats {
  font-size: 12.5px;
  color: var(--mes-text-sub);
}

.next-step-btn,
.reset-session-btn {
  width: 100%;
  margin-left: 0 !important;
}

/* Step 2 图纸下发 */
.step2-layout {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.step2-roster-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid var(--mes-border-light);
  margin-bottom: 16px;
}

.strip-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--mes-text-sub);
}

.strip-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.strip-module-pill {
  padding: 4px 10px;
  border-radius: 8px;
  background: #ffffff;
  border: 1px solid var(--mes-border);
  font-size: 12.5px;
  color: var(--mes-text-main);
}

.drawing-dispatch-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.drawing-select {
  min-width: 300px;
  flex: 1;
}

.pointcloud-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.pointcloud-view {
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--mes-border);
  background: #f8fafc;
}

.pointcloud-title {
  padding: 8px 12px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--mes-text-title);
  border-bottom: 1px solid var(--mes-border-light);
}

.pointcloud-image {
  display: block;
  width: 100%;
  height: auto;
}

.seg-mini {
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  background: #eff6ff;
  color: var(--mes-primary);
}

@media (max-width: 1200px) {
  .step1-grid {
    grid-template-columns: 1fr;
  }

  .pointcloud-grid {
    grid-template-columns: 1fr;
  }
}
</style>
