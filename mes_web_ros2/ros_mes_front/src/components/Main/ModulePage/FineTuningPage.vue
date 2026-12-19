<template>
  <div class="fine-tuning-container mes-page">
    <!-- 顶部三步工作台进度与返回按钮 -->
    <div class="mes-page-header workbench-header">
      <div class="header-left">
        <el-button @click="goBack" :disabled="busy" class="back-button" :icon="ArrowLeft" round>返回绑定</el-button>
        <div>
          <h2 class="mes-page-title">机械臂联调与姿态微调</h2>
          <p class="mes-page-sub">{{ isDebugMode ? '调试模式：无需绑定图纸，已绑定机械臂可直接微调并保存配置' : '支持跨模块切换已绑机械臂，实时调整三轴姿态并监控传感器反馈' }}</p>
        </div>
      </div>
      <div class="workbench-stepper">
        <button type="button" class="wb-step is-done" :disabled="busy" @click="goToWorkbenchStep(1)">
          <span class="wb-step-num">01</span>
          <span class="wb-step-label">逐台绑定</span>
        </button>
        <span class="wb-step-line"></span>
        <button type="button" class="wb-step" :class="isDebugMode ? 'is-muted' : 'is-done'" :disabled="busy || isDebugMode" @click="goToWorkbenchStep(2)">
          <span class="wb-step-num">02</span>
          <span class="wb-step-label">下发图纸</span>
        </button>
        <span class="wb-step-line"></span>
        <div class="wb-step is-active">
          <span class="wb-step-num">03</span>
          <span class="wb-step-label">姿态微调</span>
        </div>
      </div>
    </div>
    <div class="arm-list">
      <el-alert
        v-if="sessionVerifyError"
        type="error"
        :closable="false"
        show-icon
        class="session-verify-alert"
        :title="sessionVerifyError"
        description="已保留当前页面进度，不会自动重发图纸或运动指令；核对通过前暂禁微调与重下图纸。"
      >
        <div class="session-verify-actions">
          <el-button type="primary" size="small" :loading="sessionVerifyBusy" @click="retrySessionVerification">
            重试核对
          </el-button>
        </div>
      </el-alert>
      <div class="runtime-toolbar">
        <div class="runtime-context">
          <span class="context-kicker">运行状态</span>
          <strong>模块 {{ moduleId ?? '—' }}<span v-if="confirmedSeg !== null" class="seg-chip">SEG {{ confirmedSeg }}</span></strong>
          <el-tag v-if="resumedFromSession" type="success" effect="light">已续接会话 · 未重新握手</el-tag>
          <el-tag v-if="isDebugMode" type="warning" effect="light">调试模式 · 未绑定图纸</el-tag>
          <el-tag v-if="finetuningPreflightEnabled" type="info" effect="light">下发前检查已开启</el-tag>
          <el-tag :type="feedbackSimulated ? 'warning' : feedbackConnected ? 'success' : 'info'" effect="light">{{ noRosDebug || feedbackSimulated ? '后端模拟 · 未连接真实设备' : feedbackConnected ? '反馈通道已连接' : '反馈通道未连接' }}</el-tag>
          <span class="context-divider"></span>
          <span>当前机械臂</span>
          <span class="active-arm-chip">机械臂 {{ armNumber(initConfig.unitId) }}</span>
        </div>
        <div class="runtime-actions">
          <el-select v-model="selectedArmRowId" class="arm-switcher" :disabled="busy || !isReady" placeholder="切换机械臂" @change="handleArmSwitch">
            <el-option v-for="item in armIdList" :key="item.id" :label="`机械臂 ${armNumber(item.Unit_ID)}`" :value="item.id" />
          </el-select>
          <el-button type="primary" plain :disabled="busy || isDebugMode || !activeProfile?.configured || Boolean(sessionVerifyError)" @click="openDrawingDialog">
            {{ activeProfile?.drawingId || activeProfile?.drawingSource === 'builtin_mock' ? "重新下发图纸" : "下发图纸" }}
          </el-button>
          <el-button type="primary" plain :disabled="busy || isDebugMode || !pointCloudViews.length" @click="togglePointCloudViews">
            {{ showPointCloudViews ? "隐藏点云图" : "查看点云图" }}
          </el-button>
          <el-button v-if="activeSession" :disabled="busy" @click="endSession">结束会话</el-button>
        </div>
      </div>

      <!-- 跨模块已绑定机械臂快速切换条 -->
      <div v-if="sessionBindings.length > 1 || (sessionBindings.length === 1 && sessionBindings[0].unit_ids.length > 1)" class="cross-module-bar">
        <div class="cross-module-title">已绑机械臂切换</div>
        <div class="cross-module-groups">
          <div v-for="binding in sessionBindings" :key="binding.module_id" class="cross-module-group">
            <span class="cm-module-tag">
              模块 {{ binding.module_id }}<template v-if="binding.x !== null && binding.y !== null"> ({{ binding.x }},{{ binding.y }})</template> · SEG {{ binding.seg }}
            </span>
            <button
              v-for="uid in binding.unit_ids"
              :key="`${binding.module_id}-${uid}`"
              type="button"
              class="cm-arm-pill"
              :class="{ active: moduleId !== null && Number(binding.module_id) === moduleId && Number(uid) === Number(initConfig.unitId) }"
              :disabled="busy"
              @click="switchToBoundArm(binding, uid)"
            >
              臂 {{ armNumber(uid) }}
            </button>
          </div>
        </div>
      </div>

      <el-alert
        v-if="!finetuningPreflightEnabled"
        title="微调下发前检查已关闭"
        description="当前轴按相对增量发送，批次随后等待运行、到位和空闲反馈。缺少回传时，超时后进入待核实。缺少动作起点时，相对实测量显示为 —。"
        type="warning"
        :closable="false"
      />

      <el-alert
        v-if="hasLocalStop"
        class="local-stop-alert"
        type="error"
        :closable="false"
        :title="`局部停生效中：${localStopText}。只锁定该目标，其他模块照常可用。`"
      >
        <p>清除记录仅恢复 MES 下发能力，不发送解除或运动指令；恢复运动需重新下发，设备侧锁存按现场规程处理。</p>
        <el-button size="small" :disabled="stopBusy" @click="clearLocalStops">清除局部停记录</el-button>
      </el-alert>

      <el-card v-if="showPointCloudViews && pointCloudViews.length" shadow="hover" class="pointcloud-card">
        <template #header>
          <div class="card-header">
            <span class="header-text">点云三视图</span>
          </div>
        </template>
        <div class="pointcloud-grid">
          <div v-for="view in pointCloudViews" :key="view.name" class="pointcloud-view">
            <div class="pointcloud-title">{{ view.label }}</div>
            <img :src="view.url" :alt="view.label" class="pointcloud-image" />
          </div>
        </div>
      </el-card>

      <el-card shadow="never" class="main-control-card">
        <template #header>
          <div class="card-header">
            <div class="control-heading">
              <span class="header-text">姿态控制参数 · 机械臂 {{ armNumber(armList.id) }}</span>
              <span class="control-caption">{{ isDebugMode ? '不使用图纸' : activeProfile?.drawingSource === 'builtin_mock' ? '内置模拟图纸' : `图纸 ${activeProfile?.drawingId || '未下发'}` }}</span>
              <el-tag v-if="!isDebugMode && drawingSimulated" type="warning">图纸/三视图模拟</el-tag>
            </div>
            <div class="save-actions">
              <el-tag v-if="calibrateMode" type="warning" effect="plain">保存时同步 ROS 校零并备注</el-tag>
              <el-button
                :type="calibrateMode ? 'warning' : 'info'"
                :plain="!calibrateMode"
                :disabled="busy || !isReady"
                @click="calibrateMode = !calibrateMode"
                >校准</el-button
              >
              <el-button type="success" :disabled="busy || !isReady || pressureSaveBlocked" @click="handleSaveConfig"
                >保存当前配置</el-button
              >
            </div>
          </div>
        </template>
        <el-alert v-if="isReady && pressureSaveBlocked" :title="pressureNotice" :closable="false"
          :type="pressureRegistration === 'loading' ? 'info' : 'warning'" show-icon>
          <el-button v-if="pressureRegistration !== 'loading'" type="primary" link :disabled="busy" @click="retryPressureRegistration">
            重新查询登记
          </el-button>
        </el-alert>
        <el-alert
          v-if="!isDebugMode"
          :title="drawingBaselineLabel"
          :type="activeDrawingBaseline?.status === 'locked' ? 'success' : 'info'"
          :closable="false"
        />
        <div class="axes-precision-grid">
          <div class="control-grid">
            <div class="control-item axis-card">
              <div class="label-box">
                <div class="axis-card-top">
                  <span class="axis-badge">J1</span>
                  <span class="label-title">{{ armList.device[0].label }}(°)</span>
                  <span class="axis-feedback-chip">{{ axisFeedbackLabel(0) }}</span>
                </div>
                <div class="axis-live-readout">
                  <span class="live-label">{{ axisCurrentLabel }}: {{ displayAxisCurrent(0) }}° · {{ axisFeedbackLabel(0) }}</span>
                </div>
                <div class="input-box">
                  <el-input-number
                    v-model="armList.device[0].adjust"
                    :step="0.01"
                    :precision="2"
                    :min="-360"
                    :max="360"
                    placeholder="本次旋转增量"
                    :disabled="busy || !isReady"
                    class="axis-input-full"
                  />
                </div>
                <div class="axis-metrics-box">
                  <span v-if="axisInitialVisible" class="real-time-tag">初始值: {{ displayAxisInitial(0) }}</span>
                  <div class="axis-target-summary">
                    <span class="real-time-tag is-target">应到: {{ displayAxisTarget(0) }}</span>
                    <span class="real-time-tag" :title="axisTotalTitle">微调总量: {{ displayAxisTotal(0) }}</span>
                    <span class="real-time-tag" :title="'ROS 实测位置减固定基准 · ' + fieldStatusLabel(adjustmentKeys[0])">实际微调总量: {{ displayAxisActualTotal(0) }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div class="control-grid">
            <div class="control-item axis-card">
              <div class="label-box">
                <div class="axis-card-top">
                  <span class="axis-badge">J2</span>
                  <span class="label-title">{{ armList.device[1].label }}(°)</span>
                  <span class="axis-feedback-chip">{{ axisFeedbackLabel(1) }}</span>
                </div>
                <div class="axis-live-readout">
                  <span class="live-label">{{ axisCurrentLabel }}: {{ displayAxisCurrent(1) }}° · {{ axisFeedbackLabel(1) }}</span>
                </div>
                <div class="input-box">
                  <el-input-number
                    v-model="armList.device[1].adjust"
                    :step="0.01"
                    :precision="2"
                    :min="-360"
                    :max="360"
                    placeholder="本次摆动增量"
                    :disabled="busy || !isReady"
                    class="axis-input-full"
                  />
                </div>
                <div class="axis-metrics-box">
                  <span v-if="axisInitialVisible" class="real-time-tag">初始值: {{ displayAxisInitial(1) }}</span>
                  <div class="axis-target-summary">
                    <span class="real-time-tag is-target">应到: {{ displayAxisTarget(1) }}</span>
                    <span class="real-time-tag" :title="axisTotalTitle">微调总量: {{ displayAxisTotal(1) }}</span>
                    <span class="real-time-tag" :title="'ROS 实测位置减固定基准 · ' + fieldStatusLabel(adjustmentKeys[1])">实际微调总量: {{ displayAxisActualTotal(1) }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div class="control-grid">
            <div class="control-item axis-card">
              <div class="label-box">
                <div class="axis-card-top">
                  <span class="axis-badge">J3</span>
                  <span class="label-title">{{ armList.device[2].label }}(mm)</span>
                  <span class="axis-feedback-chip">{{ axisFeedbackLabel(2) }}</span>
                </div>
                <div class="axis-live-readout">
                  <span class="live-label">{{ axisCurrentLabel }}: {{ displayAxisCurrent(2) }}mm · {{ axisFeedbackLabel(2) }}</span>
                </div>
                <div class="input-box">
                  <el-input-number
                    v-model="armList.device[2].adjust"
                    :min="-360"
                    :max="360"
                    placeholder="本次伸缩增量"
                    :disabled="busy || !isReady"
                    class="axis-input-full"
                  />
                </div>
                <div class="axis-metrics-box">
                  <span v-if="axisInitialVisible" class="real-time-tag">初始值: {{ displayAxisInitial(2) }}</span>
                  <div class="axis-target-summary">
                    <span class="real-time-tag is-target">应到: {{ displayAxisTarget(2) }}</span>
                    <span class="real-time-tag" :title="axisTotalTitle">微调总量: {{ displayAxisTotal(2) }}</span>
                    <span class="real-time-tag" :title="'ROS 实测位置减固定基准 · ' + fieldStatusLabel(adjustmentKeys[2])">实际微调总量: {{ displayAxisActualTotal(2) }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="local-stop-row">
          <span class="local-stop-title">单轴停</span>
          <el-button
            v-for="item in axisStopOptions"
            :key="item.index"
            size="small"
            :disabled="stopBusy"
            @click="stopAxis(item.index)"
            >停{{ item.label }}</el-button
          >
          <span class="local-stop-hint">只停当前机械臂对应轴，其他轴与模块照常；不替代全局急停</span>
        </div>

        <div class="batch-controls">
          <el-button type="primary" :disabled="busy || !isReady || !axisBaselineLocked || !hasPendingAdjustments || hasLocalStop" @click="confirmAdjustments">确认下发三轴调整</el-button>
          <span v-if="!isDebugMode">输入为相对增量，例如 +10° 表示从当前位置再转 10°。图纸下发后需等三轴连续静止 10 秒锁定基准，锁定时「当前位置」与「应到」才有数，未锁定前按钮不可用。下发后「应到」固定为这一批的目标值，不随机械臂实际位置变化。</span>
          <span v-else>输入为本次相对增量，无图纸调试显示该次动作的实际移动量。人工归位后点亮「校准」再保存可同步复位 ROS 三轴基准并记录校零备注。</span>
          <el-button v-if="!busy && !isReady" @click="openConfiguration">返回重新绑定机械臂</el-button>
        </div>
        <div v-if="batchState" class="batch-progress">
          <el-alert
            :title="batchState.message"
            :type="batchState.status === 'completed' ? (hasStepWarnings ? 'warning' : 'success') : 'warning'"
            :closable="false"
          />
          <div v-for="{ step, progress } in batchSteps" :key="step.parameter_name" class="step-line-block">
            <div class="step-line">
              <span class="step-axis">{{ axisLabels[step.parameter_name] }}</span>
              <span class="step-chain">{{ stepChain(step) }}</span>
              <span v-if="step.warning" class="step-warning" :title="step.warning">⚠</span>
              <span v-if="step.status !== 'completed' && progress?.phase !== 'uncertain'" class="step-state">{{ stepLabels[step.status] || step.status }}</span>
              <template v-if="canMarkOutcome(step)">
                <span class="step-outcome" :class="{ unmoved: step.outcome === 'no_motion' }">{{ outcomeLabelOf(step) }}</span>
                <el-button size="small" :disabled="outcomeBusy" @click="markOutcome(step, step.outcome !== 'no_motion')">
                  {{ step.outcome === 'no_motion' ? '撤销' : '标记未动' }}
                </el-button>
              </template>
            </div>
            <div v-if="progress" class="step-live-progress">
              <div class="step-progress-meta">
                <span class="phase-pill" :class="`is-${progress.phase}`">
                  {{ progress.phaseLabel }}
                </span>
                <span class="progress-text">{{ progress.summary }}</span>
                <span v-if="progress.elapsedText" class="progress-elapsed">
                  {{ progress.elapsedText }}
                </span>
              </div>
              <el-progress
                v-if="progress.percent !== null"
                :percentage="progress.percent"
                :stroke-width="6"
              />
            </div>
          </div>
          <el-collapse v-if="batchDetailLines.length" class="step-details">
            <el-collapse-item title="固件自报误差与判定依据" name="detail">
              <p v-for="line in batchDetailLines" :key="line">{{ line }}</p>
            </el-collapse-item>
          </el-collapse>
          <div class="batch-action-row">
            <el-button @click="pollBatch(false)">刷新执行状态</el-button>
            <el-button v-if="batchState.id && ['queued', 'checking', 'executing'].includes(batchState.status)" type="warning" @click="interruptBatch">提前中止等待（转人工核实）</el-button>
            <el-button v-if="batchState.id && batchState.status === 'uncertain'" type="warning" @click="acknowledgeBatch">{{ batchState.simulated ? '已核实模拟记录，关闭批次' : '已现场核实，关闭待确认批次' }}</el-button>
          </div>
          <p class="batch-hint-note">“提前中止等待”仅停止后续轴下发并转入人工核实，不停止正在运动的轴；需紧急停机请使用侧栏急停。</p>
        </div>

        <div class="telemetry-row">
          <div class="imu-panel">
            <div class="sensor-title">陀螺仪姿态与末端坐标反馈</div>
            <div class="imu-grid">
              <div class="imu-item">
                <span class="imu-label">摆动角</span>
                <span class="imu-value">{{ displayFeedback('swing_angle', imuFeedback.swingAngle) }}°</span>
                <small>{{ fieldStatusLabel('swing_angle') }}</small>
              </div>
              <div class="imu-item">
                <span class="imu-label">旋转角</span>
                <span class="imu-value">{{ displayFeedback('rotation_angle', imuFeedback.rotationAngle) }}°</span>
                <small>{{ fieldStatusLabel('rotation_angle') }}</small>
              </div>
              <div class="imu-item">
                <span class="imu-label">X</span>
                <span class="imu-value">{{ displayFeedback('x', imuFeedback.x) }} cm</span>
                <small>{{ fieldStatusLabel('x') }}</small>
              </div>
              <div class="imu-item">
                <span class="imu-label">Y</span>
                <span class="imu-value">{{ displayFeedback('y', imuFeedback.y) }} cm</span>
                <small>{{ fieldStatusLabel('y') }}</small>
              </div>
              <div class="imu-item">
                <span class="imu-label">Z</span>
                <span class="imu-value">{{ displayFeedback('z', imuFeedback.z) }} cm</span>
                <small>{{ fieldStatusLabel('z') }}</small>
              </div>
            </div>
          </div>

          <div class="sensor-panel">
            <div class="sensor-title">压力传感器反馈</div>
            <div v-if="pressureMode === 'off'" class="sensor-value-box">
              <span class="value-text">未接入</span>
              <small>压力留空，无法判断吸附状态</small>
            </div>
            <div v-else-if="pressureMode === 'mock'" class="sensor-value-box pressure-example">
              <span class="pressure-readout">{{ MOCK_PRESSURE_N.toFixed(2) }} N</span>
              <small>模拟数据 · 不用于判断吸附状态</small>
            </div>
            <div v-else-if="loading" class="sensor-value-box">
              <span class="pressure-readout">{{ displayFeedback('pressure', armList.device[3].current) }} N</span>
              <small>{{ fieldStatusLabel('pressure') }}</small>
            </div>
            <div class="sensor-value-box" v-else>
              <span class="value-text">{{ pressureSaveBlocked ? '暂无压力数据' : '等待真实压力反馈' }}</span>
              <small>{{ pressureSaveBlocked ? '请核对传感器登记' : '未收到数据时保存为空' }}</small>
            </div>
          </div>
        </div>
      </el-card>
      <el-card v-if="ackEvents.length" class="ack-card" shadow="never">
        <template #header>回执事件 · 不表示运动完成</template>
        <el-alert :title="ackEvents[0].text" :type="ackEvents[0].type" :closable="false" show-icon />
        <el-collapse>
          <el-collapse-item v-for="event in ackEvents" :key="event.id" :title="event.text" :name="event.id">
            <pre class="ack-raw">{{ event.raw }}</pre>
          </el-collapse-item>
        </el-collapse>
      </el-card>
      <el-card v-if="deviceEvents.length" class="ack-card" shadow="never">
        <template #header>到位 / 停止事件 · 来自设备，不改变批次判定</template>
        <el-alert :title="deviceEvents[0].text" :type="deviceEvents[0].type" :closable="false" show-icon />
        <el-collapse>
          <el-collapse-item v-for="event in deviceEvents" :key="event.id" :title="event.text" :name="event.id">
            <pre class="ack-raw">{{ event.raw }}</pre>
          </el-collapse-item>
        </el-collapse>
      </el-card>
      <el-card v-if="deviceFaults.length" class="ack-card" shadow="never">
        <template #header>设备告警事件 · 来自设备，不改变批次判定</template>
        <el-alert :title="deviceFaults[0].text" :type="deviceFaults[0].type" :closable="false" show-icon />
        <el-collapse>
          <el-collapse-item v-for="event in deviceFaults" :key="event.id" :title="event.text" :name="event.id">
            <pre class="ack-raw">{{ event.raw }}</pre>
          </el-collapse-item>
        </el-collapse>
      </el-card>
    </div>

    <el-dialog
      class="initial-config-dialog"
      v-model="initDialogVisible"
      title="重新下发图纸"
      width="450px"
      :close-on-click-modal="false"
      :close-on-press-escape="false"
      :show-close="false"
    >
      <div class="dialog-intro">
        <div class="dialog-intro-icon">⌁</div>
        <div>
          <strong>重新下发作业图纸</strong>
          <p>图纸下发对本次会话全部已绑定机械臂同步生效，下发后将重新观察运动并锁定固定基准。</p>
        </div>
      </div>
      <el-form label-position="top" class="config-form">
        <el-form-item label="生效范围（本次会话已绑全部机械臂）">
          <div class="redraw-scope-box">
            <div v-for="binding in sessionBindings" :key="binding.module_id" class="redraw-scope-row">
              <strong>
                模块 {{ binding.module_id }}<template v-if="binding.x !== null && binding.y !== null"> ({{ binding.x }},{{ binding.y }})</template> · SEG {{ binding.seg }}
              </strong>
              <span>{{ binding.unit_ids.map((uid) => `机械臂 ${armNumber(uid)}`).join('、') }}</span>
            </div>
          </div>
        </el-form-item>
        <el-form-item v-if="!isDebugMode" label="目标图纸" required>
          <el-select v-model="draftInitConfig.drawingId" :disabled="busy" placeholder="请选择目标图纸" style="width: 100%">
            <el-option v-for="item in drawingList" :key="`${item.drawingSource || 'database'}:${item.drawingId}`" :label="item.drawingName" :value="Number(item.drawingId || 0)" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="busy" @click="handleDialogCancel">取消</el-button>
        <el-button type="primary" :loading="busy" :disabled="busy" @click="confirmInitConfig">确认并下发</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { ArrowLeft } from "@element-plus/icons-vue";
import {
  getFineTuningDrawingOptions,
  getUnitsByDeviceApi,
  getSensorsByUnitApi,
  createModule,
  sendCoordination,
  submitFineTuningBatch, getFineTuningBatch, getFineTuningBatchByRequest,
  getActiveFineTuningBatch, interruptFineTuningBatch, acknowledgeFineTuningBatch,
  markFineTuningAxisOutcome,
  type FineTuningBatch,
  saveFineTuningConfig,
} from "@/api/rosApi";
import { noRosDebug } from "@/api/noRosDebug";
import { getConnectionSettings, type ConnectionSettings, type PressureMode } from '@/api/connectionSettings';
import { emptyFeedbackMarks, feedbackTimeouts, feedbackStatus, finiteFeedbackNumber, FEEDBACK_FIELDS, FEEDBACK_STATUS_LABELS, type FeedbackField } from '@/api/feedbackState';
import {
  createDrawingBaseline, observeDrawingPosition, observeDrawingRunning, confirmDrawingBaseline,
  tickDrawingBaseline, interruptDrawingBaseline, restoreDrawingBaseline, type DrawingBaselineState,
  DRAWING_BASELINE_STABLE_MS, DRAWING_BASELINE_MAX_SAMPLE_GAP_MS,
} from '@/api/drawingBaseline';
import { legacyTuningTotals, newTuningTotals, resetDrawingTuningTotals, tuningTotalsKey, type AxisTuningTotals } from '@/api/tuningTotals';
import {
  armIndexFromUnitId,
  controlUnits,
  parseSeg,
  axisDeviceId,
  armLevelDeviceId,
  pressureFeedbackDeviceId,
  registeredPressureId,
  type AxisParameterName,
} from "@/api/deviceEncoding";
import {
  closeControlSession,
  resumeControlSession,
  getControlSession,
  SESSION_REASON_LABELS,
  type ControlSession,
  type ControlSessionBinding,
} from "@/api/session";
import { useFineTuningSessionStore, type TabFineTuningRouteQuery } from "@/stores/fineTuningSession";
import {
  requestLocalStop,
  getLocalStopHolds,
  clearLocalStopHolds,
  type LocalStopHold,
} from "@/api/localStop";

const router = useRouter();
// 每次建立会话前读取服务配置；模式变更后必须重新确认机械臂。
const isDebugMode = ref(false);
const pressureMode = ref<PressureMode>('real');
const MOCK_PRESSURE_N = 0.5;
const configuredPressureMode = (config: ConnectionSettings): PressureMode =>
  config.pressure_mode ?? (noRosDebug || config.ros_mode === 'mock' ? 'mock' : 'real');
const finetuningPreflightEnabled = ref(true);
const drawingContextRevision = ref<number | null>(null);

// 数据准备完成后再打开配置弹窗，避免接口加载期间短暂显示空表单。
const initDialogVisible = ref(false);
const initConfig = reactive({
  deviceId: 0,
  unitId: 0,
  unitRowId: 0,
  sensorId: 0,
  drawingId: 0,
  drawingSource: 'database' as 'database' | 'builtin_mock',
});
const draftInitConfig = reactive({
  unitRowIds: [] as number[],
  unitRowId: 0,
  unitId: 0,
  drawingId: 0,
});
const dialogMode = ref<"initial" | "redraw">("initial");
const sharedDrawingId = ref(0);
const sharedDrawingSource = ref<'database' | 'builtin_mock'>('database');
const sharedDrawingViews = ref<Array<{ name: string; label: string; url: string }>>([]);

const loading = ref(false);
const busy = ref(false);
// 校准标记：点亮后本次「保存当前配置」会发布 ROS 校零命令并写入校零备注
const calibrateMode = ref(false);
const batchState = ref<FineTuningBatch | null>(null);
const feedbackSimulated = ref(false);
const drawingSimulated = ref(false);
const confirmedConnectionRevision = ref<number | null>(null);
let configurationGeneration = 0;
let batchTimer: ReturnType<typeof setInterval> | undefined;
let stopHoldTimer: ReturnType<typeof setInterval> | undefined;
let batchPolling = false;
let appliedSimulationId = '';
// 每个批次只提示一次“到位误差超容差”，避免每秒轮询重复弹窗
const warnedDeviationBatches = new Set<string>();
const axisLabels: Record<string, string> = { rotation: '旋转', swing: '摆动', telescopic: '伸缩' };
const stepLabels: Record<string, string> = { pending: '未下发', sent_unconfirmed: '已发送，等待运行和到位', completed: '已观测到完成', uncertain: '已发送，结果待核实' };
let feedbackSocket: WebSocket | null = null;
const armIdList = ref<any[]>([]);
const drawingList = ref<any[]>([]);
const pointCloudViews = ref<Array<{ name: string; label: string; url: string }>>([]);
const showPointCloudViews = ref(false);
const route = useRoute();
const moduleId = ref<number | null>(null);
const moduleDisplay = ref("");
// 续接所需：会话记录 + 模块坐标（刷新后 query 可能丢失，坐标以会话为准）
const moduleX = ref<number | null>(null);
const moduleY = ref<number | null>(null);
const sessionStore = useFineTuningSessionStore();
let isComponentUnmounted = false;
let mountedAuthEpoch = sessionStore.authEpoch;
const isPageAlive = (epoch = mountedAuthEpoch) =>
  !isComponentUnmounted && sessionStore.authEpoch === epoch;
const activeSession = ref<ControlSession | null>(null);
const resumedFromSession = ref(false);
const sessionVerifyError = ref('');
const sessionVerifyBusy = ref(false);
let verifyExpectedModuleId: number | null = null;
let verifyExplicitSessionId: string | undefined = undefined;
let lastResumeVerifyError = false;
let explicitWorkbenchReturn = false;
const selectedArmRowId = ref(0);
const confirmedUnitIds = ref<number[]>([]);
const confirmedSeg = ref<number | null>(null);
const feedbackMarks = reactive(emptyFeedbackMarks());
const drawingBaselines = reactive<Record<string, DrawingBaselineState>>({});
const crossModuleDrawingBaselines = reactive<Record<string, Record<string, DrawingBaselineState>>>({});
// 只供展示的本机会话累计，不参与应到计算或运动下发。
const tuningTotals = reactive<Record<string, AxisTuningTotals>>({});
interface DebugOriginEvidence {
  preview: number | null;
  sample: { position: number; receivedAt: number } | null;
  submission: { requestId: string; position: number | null } | null;
  started: boolean;
}
const debugOrigins = reactive(new WeakMap<AxisTuningTotals, DebugOriginEvidence[]>());
const debugOriginEvidence = (totals: AxisTuningTotals, index: number) => {
  if (!debugOrigins.has(totals)) {
    debugOrigins.set(totals, [0, 1, 2].map(() => ({ preview: null, sample: null, submission: null, started: false })));
  }
  return debugOrigins.get(totals)![index];
};
const feedbackClock = ref(performance.now());
const feedbackConnected = ref(false);
const timeouts = feedbackTimeouts(import.meta.env);
const BATCH_POSITION_MAX_AGE_MS = 3000;
// 批次依次下发各轴。采样只供本页当前已发送步骤显示。
const batchPositionFeedback = ref<{
  batchId: string; requestId: string; deviceId: number;
  position: number; sourceAt: number | null; receivedAt: number | null;
} | null>(null);
const invalidateBatchPosition = () => {
  if (batchPositionFeedback.value) batchPositionFeedback.value.receivedAt = null;
};
let feedbackTimer: ReturnType<typeof setInterval> | undefined;
const ackEvents = ref<Array<{ id: number; text: string; type: 'info' | 'warning'; raw: string }>>([]);
let ackSequence = 0;
// 设备到位/停止事件：来自 ArriveNotification / StopNotification，仅作展示与实测值补全，不参与批次判定
const deviceEvents = ref<Array<{ id: number; text: string; type: 'info' | 'warning'; raw: string }>>([]);
let deviceSequence = 0;
// 设备告警事件：axis_fault / limit_event / vacuum_loss_event，来自设备，仅展示，不参与批次判定
const deviceFaults = ref<Array<{ id: number; text: string; type: 'warning' | 'error'; raw: string }>>([]);
let deviceFaultSequence = 0;
// CAN 总线故障横幅：state=ok 时自动消失，不是可关闭的提示
const canFault = ref<{ text: string; detail: string; raw: string } | null>(null);
// 故障事件去重：设备会持续重发同一事件，不去重会瞬间刷满列表
const faultDedup = new Map<string, number>();
const FAULT_DEDUP_MS = { axis: 2000, limit: 2000, vacuum: 5000, can: 5000 };
const shouldRecordFault = (key: string, windowMs: number) => {
  const now = Date.now();
  if (now - (faultDedup.get(key) ?? 0) < windowMs) return false;
  faultDedup.set(key, now);
  return true;
};
const fieldStatus = (field: FeedbackField) => {
  if (field === 'pressure') {
    if (pressureMode.value === 'off') return 'off';
    if (pressureMode.value === 'mock') return 'simulated';
    return feedbackStatus(feedbackMarks.pressure, feedbackClock.value, timeouts.pressure, feedbackConnected.value, false);
  }
  return feedbackStatus(feedbackMarks[field], feedbackClock.value,
    adjustmentKeys.includes(field as AxisParameterName) ? timeouts.axis : timeouts.imu,
    feedbackConnected.value, noRosDebug || feedbackSimulated.value);
};
const fieldStatusLabel = (field: FeedbackField) => FEEDBACK_STATUS_LABELS[fieldStatus(field)];
const markReceived = (field: FeedbackField) => {
  feedbackClock.value = performance.now();
  feedbackMarks[field] = { receivedAt: feedbackClock.value, historical: false };
};
const displayFeedback = (field: FeedbackField, value: number) => feedbackMarks[field].receivedAt === null ? '—' : value.toFixed(2);
const armProfiles = reactive<Record<string, any>>({});
const activeProfile = computed(() =>
  initConfig.unitRowId ? armProfiles[String(initConfig.unitRowId)] || null : null
);
const isReady = computed(() =>
  !initDialogVisible.value &&
  !sessionVerifyError.value &&
  Boolean(activeProfile.value?.configured) &&
  confirmedUnitIds.value.includes(Number(initConfig.unitId)) &&
  (isDebugMode.value || Number(activeProfile.value?.drawingId) > 0 || activeProfile.value?.drawingSource === 'builtin_mock')
);
const armList = reactive({
  id: 0,
  // deviceId 由 applyAxisEncoding 按 V2.1 三轴编码动态填充（1~15 轴级 / 21~25 臂级），禁止硬编码
  // 下位机与 ROS 不回传初始值：三轴基准初始值统一按 0 记录，不从反馈里取
  device: [
    {
      deviceId: 0, initial: 0.0, adjust: 0.0, current: 0.0, initialLocked: true,
      requestedDelta: null as number | null,
      referencePosition: null as number | null, referenceReady: false, label: "底座旋转相对增量",
    },
    {
      deviceId: 0, initial: 0.0, adjust: 0.0, current: 0.0, initialLocked: true,
      requestedDelta: null as number | null,
      referencePosition: null as number | null, referenceReady: false, label: "摆动相对增量",
    },
    {
      deviceId: 0, initial: 0.0, adjust: 0.0, current: 0.0, initialLocked: true,
      requestedDelta: null as number | null,
      referencePosition: null as number | null, referenceReady: false, label: "伸缩杆相对增量",
    },
    { deviceId: 0, initial: 0.0, current: 0.0 },
  ],
});
const relativeAxisValue = (index: number): number | null => {
  const axis = armList.device[index];
  const reference = axisReferencePosition(index);
  const current = finiteFeedbackNumber(axis.current);
  if (reference === null || current === null || (isDebugMode.value && !axis.referenceReady) || feedbackMarks[adjustmentKeys[index]].receivedAt === null) return null;
  return current - reference;
};
const formatRelativeAxisValue = (value: number) => (Math.abs(value) < 0.005 ? 0 : value).toFixed(2);
const displayAxisFeedback = (index: number) => {
  const value = relativeAxisValue(index);
  return value === null ? '—' : formatRelativeAxisValue(value);
};
const axisFeedbackLabel = (index: number) => {
  if (!isDebugMode.value) return activeDrawingBaseline.value?.status === 'locked'
    ? fieldStatusLabel(adjustmentKeys[index]) : '等待图纸基准锁定';
  const axis = armList.device[index];
  if (finiteFeedbackNumber(axis.referencePosition) === null) {
    const step = batchState.value?.steps.find(item => item.parameter_name === adjustmentKeys[index]);
    const requested = step ? step.status !== 'pending' : finiteFeedbackNumber(axis.requestedDelta) !== null;
    return requested ? '缺少起点反馈' : '等待本次下发';
  }
  return axis.referenceReady ? fieldStatusLabel(adjustmentKeys[index]) : '等待本次反馈';
};
const imuFeedback = reactive({
  swingAngle: 0,
  rotationAngle: 0,
  x: 0,
  y: 0,
  z: 0,
});

const formatUnitOption = (item: any) => {
  const desc = item.UnitDescript ? ` - ${item.UnitDescript}` : "";
  return `机械臂 ${item.Unit_ID}${desc}`;
};

const armNumber = (unitId: number) => armIndexFromUnitId(Number(unitId)) || '—';

// /unit/by_device 按 Module_id（CAN SEG）查询；续接会话中的 device_id 可能是行主键 Module_row_id。
const loadModuleUnits = async (seg: number) => {
  const response: any = await getUnitsByDeviceApi(seg);
  const rows = Array.isArray(response) ? response : response?.data;
  return controlUnits(Array.isArray(rows) ? rows : [], seg)
    .filter((unit: any) => Number.isInteger(unit.id) && unit.id > 0);
};

const adjustmentKeys: AxisParameterName[] = ["rotation", "swing", "telescopic"];
const activeDrawingBaseline = computed(() => drawingBaselines[String(initConfig.unitId)] ?? null);
const axisReferencePosition = (index: number): number | null => isDebugMode.value
  ? finiteFeedbackNumber(armList.device[index].referencePosition)
  : finiteFeedbackNumber(activeDrawingBaseline.value?.values?.[index]);
const displayDrawingReference = (index: number) => {
  const value = axisReferencePosition(index);
  return value === null ? '—' : value.toFixed(2);
};
const drawingBaselineLabel = computed(() => {
  const baseline = activeDrawingBaseline.value;
  if (!baseline) return '等待图纸下发后采集固定基准';
  if (baseline.status === 'locked') return '图纸固定基准已锁定，微调以实际位置为起点';
  if (baseline.status === 'failed') return '图纸下发结果待核实，固定基准尚未锁定';
  if (!baseline.confirmed) return '图纸下发中，正在观察机械臂运动';
  if (!baseline.motionObserved) return '等待图纸运动反馈';
  if (baseline.stableSince === null) return '等待连续有效的三轴位置反馈';
  const remaining = Math.max(0, Math.ceil((DRAWING_BASELINE_STABLE_MS - (feedbackClock.value - baseline.stableSince)) / 1000));
  return `正在等待机械臂静止满 10 秒，还需 ${remaining} 秒`;
});
const hasPendingAdjustments = computed(() => armList.device.slice(0, 3).some(item => Number(item.adjust) !== 0));
// 图纸模式下基准没锁定就算不出「应到」，此时下发等于盲发：起点看不到、应到也看不到。
// 调试模式起点固定 0.00，不依赖图纸基准；关闭下发前检查时页面本就不显示应到并已有警示，
// 此时也不该再拿本地观测去拦下发（后端仍会自行取起点）。两种情况都照常可发。
const axisBaselineLocked = computed(() => isDebugMode.value || !finetuningPreflightEnabled.value ||
  activeDrawingBaseline.value?.status === 'locked');

// ===== 微调值展示：初始值 → 微调量 → 应到 → 到位实测 → 偏差，每个数只出现一次 =====
const axisUnitOf = (index: number) => (index === 2 ? 'mm' : '°');
const stepUnit = (parameterName: string) => (parameterName === 'telescopic' ? 'mm' : '°');
const stepNumber = (value: number | null | undefined) => (typeof value === 'number' && Number.isFinite(value) ? value : null);
const formatStepValue = (value: number | null, unit: string) => (value === null ? '—' : value.toFixed(2) + unit);
const formatStepSigned = (value: number | null, unit: string) => (value === null ? '—' : (value >= 0 ? '+' : '') + value.toFixed(2) + unit);
// 图纸模式下真正可用的位置：ROS 返回的实际值。基准未锁定时不下结论。
const drawingAxisActual = (index: number): number | null => {
  if (activeDrawingBaseline.value?.status !== 'locked') return null;
  return finiteFeedbackNumber(armList.device[index].current);
};
// 初始值：调试模式从 0 开始（相对增量）；图纸模式以 ROS 返回的实际值为起点。
// 微调是“从当前位置再转 N”，起点只能是实际位置——拿图纸固定基准当起点，下发后微调归零会让应到跳回基准值。
const displayAxisInitial = (index: number) => {
  if (isDebugMode.value) return '0.00';
  const actual = drawingAxisActual(index);
  return actual === null ? '—' : actual.toFixed(2);
};
// 调试模式「初始值」是虚拟起点 0.00，「当前实测」是本次实际转动量，两个数不同，都显示；
// 图纸模式起点就是当前位置，两者同源同值，只保留一行「当前位置」，避免同一个数出现两次。
const axisInitialVisible = computed(() => isDebugMode.value);
const axisCurrentLabel = computed(() => (isDebugMode.value ? '当前实测' : '当前位置'));
// 当前实测：调试模式显示相对本次起点的实测变化量，图纸模式显示绝对实际位置，与“初始值”“应到”同一坐标
const displayAxisCurrent = (index: number) => {
  if (isDebugMode.value) return displayAxisFeedback(index);
  const actual = drawingAxisActual(index);
  return actual === null ? '—' : actual.toFixed(2);
};
const activeTuningTotals = () => {
  if (moduleId.value === null) return null;
  const totals = tuningTotals[tuningTotalsKey(moduleId.value, confirmedSeg.value, initConfig.unitId)];
  const baseline = activeDrawingBaseline.value;
  const generation = isDebugMode.value ? 'debug' : baseline?.confirmed && baseline.status !== 'failed' ? baseline.generation : null;
  return totals?.generation === generation ? totals : null;
};
const axisTotalTitle = computed(() => {
  const totals = activeTuningTotals();
  if (totals && totals.schemaVersion !== 2) {
    return isDebugMode.value ? '历史累计待核实，开始新会话后重新统计' : '历史累计待核实，重新下发图纸后重新统计';
  }
  return '同一基准以来，已完成且未标记未动的指令增量（含正负方向）';
});
const displayAxisTotal = (index: number) => {
  const totals = activeTuningTotals();
  if (totals?.schemaVersion !== 2) return '—';
  const value = Object.entries(totals.sent).reduce((sum, [key, delta]) =>
    key.endsWith(':' + adjustmentKeys[index]) ? sum + delta : sum, 0);
  return formatStepSigned(Math.abs(value) < 0.005 ? 0 : value, axisUnitOf(index));
};
const displayAxisActualTotal = (index: number) => {
  const totals = activeTuningTotals();
  const evidence = totals && debugOrigins.get(totals)?.[index];
  const debugOrigin = totals && (totals.origins[index] ?? (!evidence?.started ? evidence?.preview : null));
  const origin = isDebugMode.value ? debugOrigin
    : activeDrawingBaseline.value?.status === 'locked' ? activeDrawingBaseline.value.values?.[index] : null;
  const current = finiteFeedbackNumber(armList.device[index].current);
  if (origin == null || current === null || feedbackMarks[adjustmentKeys[index]].receivedAt === null) return '—';
  const value = current - origin;
  return formatStepSigned(Math.abs(value) < 0.005 ? 0 : value, axisUnitOf(index));
};
// 同批次同轴的结果覆盖原账，重复轮询或人工判定不会重复累计。
const recordTuningTotals = (batch: FineTuningBatch) => {
  const totals = activeTuningTotals();
  if (totals?.schemaVersion !== 2 || batch.seg !== confirmedSeg.value || !batch.id || totals.excludedBatchIds?.includes(batch.id)) return;
  for (const step of batch.steps) {
    const index = adjustmentKeys.indexOf(step.parameter_name as AxisParameterName);
    if (index < 0) continue;
    if (isDebugMode.value && step.status !== 'pending' && totals.origins[index] === null) {
      const evidence = debugOriginEvidence(totals, index);
      if (!evidence.started) {
        evidence.started = true;
        const submitted = evidence.submission;
        totals.origins[index] = stepNumber(step.start_position) ?? (submitted?.requestId === batch.request_id ? submitted.position : null);
      }
    }
    const key = batch.id + ':' + step.parameter_name;
    const delta = stepNumber(step.position);
    if (step.status === 'completed' && step.outcome !== 'no_motion' && delta !== null) {
      totals.sent[key] = delta;
    } else {
      delete totals.sent[key];
    }
  }
};
// 本轴在当前批次里已登记的步骤（pending 表示还没轮到，不算已下发）
const axisBatchStep = (index: number) => (batchState.value?.steps || [])
  .find(step => step.parameter_name === adjustmentKeys[index] && step.status !== 'pending') || null;
// 批次里冻结的应到：优先用后端给的 expected_position，缺失时按 start + delta 兜底
const stepExpectedPosition = (step: FineTuningBatch['steps'][number] | null) => {
  if (!step) return null;
  const expected = stepNumber(step.expected_position);
  if (expected !== null) return expected;
  const start = stepNumber(step.start_position);
  const delta = stepNumber(step.position);
  return start !== null && delta !== null ? start + delta : null;
};
// 应到 = 起点 + 微调量。关键区别在“起点”取哪个：
// 没下发时起点是当前位置（预览，输入多少就离多少）；一旦这一批登记了，起点就是批次冻结的 start_position，
// 因为机械臂随后会一直动，实际位置每秒都在变，拿它当起点会让应到跟着一起涨（ROSB 实测发现的漂移）。
// 批次结束后输入框归零，应到仍停在冻结值上，和结果行五段式的「应到」是同一个数；等操作员输入新一轮增量才回到实时预览。
const displayAxisTarget = (index: number) => {
  const adjust = finiteFeedbackNumber(armList.device[index].adjust) ?? 0;
  // 调试模式起点固定 0，坐标系是相对量，不参与批次冻结
  if (isDebugMode.value) return adjust.toFixed(2) + axisUnitOf(index);
  const step = axisBatchStep(index);
  // 本轴还没跑完 → 一定用冻结值（运动中实际位置一直在变）；已跑完但输入框归零 → 停在这一批的应到，
  // 两种情况都不能拿还在变的实际位置重算。后端没取到起点时这里同样显示 —，和结果行保持一致。
  if (step && (step.status !== 'completed' || adjust === 0)) {
    const frozen = stepExpectedPosition(step);
    return frozen === null ? '—' : frozen.toFixed(2) + axisUnitOf(index);
  }
  const initial = drawingAxisActual(index);
  if (initial === null) return '—';
  return (initial + adjust).toFixed(2) + axisUnitOf(index);
};
const stepChain = (step: FineTuningBatch['steps'][number]) => {
  const unit = stepUnit(step.parameter_name);
  const start = stepNumber(step.start_position);
  const requested = stepNumber(step.position);
  const expected = stepExpectedPosition(step);
  const observed = stepNumber(step.observed_angle);
  const deviation = stepNumber(step.deviation) ?? (observed !== null && start !== null && requested !== null ? observed - start - requested : null);
  return ['初始 ' + formatStepValue(start, unit), '微调 ' + formatStepSigned(requested, unit),
    '应到 ' + formatStepValue(expected, unit), '到位实测 ' + formatStepValue(observed, unit),
    '偏差 ' + formatStepSigned(deviation, unit)].join(' → ');
};

const parseStepStartedAtSeconds = (value: number | string | null | undefined): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    const parsedMs = Date.parse(value);
    if (Number.isFinite(parsedMs)) return parsedMs / 1000;
  }
  return null;
};

const batchAxisMatches = (batch: FineTuningBatch, step: FineTuningBatch['steps'][number], index: number) =>
  Boolean(batch.id &&
    moduleId.value !== null &&
    batch.module_id === moduleId.value && batch.seg === confirmedSeg.value &&
    batch.unit_id === Number(initConfig.unitId) && confirmedUnitIds.value.includes(batch.unit_id) &&
    step.device_id > 0 && step.device_id === armList.device[index]?.deviceId);
const isActiveBatchStep = (batch: FineTuningBatch, step: FineTuningBatch['steps'][number]) =>
  batch.status === 'executing' && batch.target_locked && step.status === 'sent_unconfirmed';
const positionFeedbackForStep = (batch: FineTuningBatch, step: FineTuningBatch['steps'][number]) => {
  const sample = batchPositionFeedback.value;
  return sample?.batchId === batch.id && sample.requestId === batch.request_id && sample.deviceId === step.device_id ? sample : null;
};

const stepProgressInfo = (step: FineTuningBatch['steps'][number]) => {
  const batch = batchState.value;
  const axisIdx = adjustmentKeys.indexOf(step.parameter_name as AxisParameterName);
  if (!batch || !batchAxisMatches(batch, step, axisIdx)) return null;
  const uncertain = batch.status === 'uncertain' && ['uncertain', 'sent_unconfirmed'].includes(step.status);
  if (!uncertain && !isActiveBatchStep(batch, step)) return null;
  const now = feedbackClock.value;
  const phase = uncertain ? 'uncertain' : step.phase === 'moving' ? 'moving' : 'waiting_start';
  const unit = stepUnit(step.parameter_name);
  const start = stepNumber(step.start_position);
  const expected = stepExpectedPosition(step);
  const sample = positionFeedbackForStep(batch, step);
  const fresh = !uncertain && sample?.receivedAt != null && feedbackConnected.value &&
    now - sample.receivedAt < Math.min(BATCH_POSITION_MAX_AGE_MS, timeouts.axis);
  const batchPosition = stepNumber(step.last_position);
  // 实时反馈中断后明确等待新帧，避免用滞后查询结果把进度跳回去。
  const current = uncertain ? batchPosition ?? sample?.position ?? null
    : fresh ? sample.position : sample ? null : batchPosition;
  const startedAt = parseStepStartedAtSeconds(step.started_at);
  const elapsed = !uncertain && startedAt !== null ? Math.max(0, Math.floor(Date.now() / 1000 - startedAt)) : null;
  const elapsedText = elapsed !== null ? `已耗时 ${elapsed}s` : '';

  let percent: number | null = null;
  if (phase === 'moving' && start !== null && expected !== null && current !== null && Math.abs(expected - start) > 0.001) {
    const rawRatio = ((current - start) / (expected - start)) * 100;
    percent = Math.max(0, Math.min(99, Math.round(rawRatio)));
  }

  const offset = isDebugMode.value ? start : 0;
  const format = (value: number | null) => value === null || offset === null ? null
    : isDebugMode.value ? formatRelativeAxisValue(value - offset) : value.toFixed(2);
  const currentText = format(current);
  const expectedText = format(expected);
  const positionText = currentText === null ? (uncertain ? '缺少位置采样' : sample ? '等待新的位置反馈' : '等待位置反馈')
    : `${currentText}${expectedText === null ? unit : ''}`;
  const targetText = expectedText === null ? '' : currentText === null ? ` · 目标 ${expectedText}${unit}` : ` / ${expectedText}${unit}`;
  const sourceText = currentText !== null && !fresh ? (uncertain ? ' · 历史采样' : ' · 批次采样') : '';
  const axisName = axisLabels[step.parameter_name] || step.parameter_name;

  return {
    phase,
    phaseLabel: phase === 'moving' ? '运动中' : phase === 'uncertain' ? '待核实' : '等待起步',
    summary: `${axisName} · ${positionText}${targetText}${sourceText}`,
    elapsedText,
    percent,
  };
};
const batchSteps = computed(() => (batchState.value?.steps ?? []).map(step => ({ step, progress: stepProgressInfo(step) })));
// 运动结论：默认已动，只在确认没动时人工标记；unknown 表示没有证据可判
const outcomeLabels: Record<string, string> = { moved: '已动', no_motion: '未动（人工）', unknown: '待核实' };
// 结论缺失时按状态兜底：只有“已完成”才能说已动，其余一律待核实，不能默认已动
const outcomeLabelOf = (step: FineTuningBatch['steps'][number]) =>
  outcomeLabels[step.outcome || ''] || (step.status === 'completed' ? '已动' : '待核实');
const outcomeBusy = ref(false);
const canMarkOutcome = (step: FineTuningBatch['steps'][number]) => Boolean(batchState.value?.id) &&
  ['completed', 'uncertain', 'blocked', 'closed'].includes(batchState.value?.status || '') && step.status !== 'pending';
const batchDetailLines = computed(() => (batchState.value?.steps || [])
  .filter(step => step.status !== 'pending')
  .map(step => {
    const unit = stepUnit(step.parameter_name);
    const tolerance = step.parameter_name === 'telescopic' ? 0.1 : 0.2;
    const error = stepNumber(step.position_error);
    const parts = ['固件自报误差 ' + formatStepSigned(error, unit), '容差 ±' + tolerance + unit];
    if (step.completion_evidence) parts.push('完成证据 ' + (step.completion_evidence === 'run_arrive_idle' ? '运行+到位+空闲' : '到位+正常停止'));
    return axisLabels[step.parameter_name] + '：' + parts.join('，');
  }));
const markOutcome = async (step: FineTuningBatch['steps'][number], noMotion: boolean) => {
  // 批次还在下发/执行中时没有可判定的结论，界面不显示按钮，这里也拒绝写入
  if (!batchState.value?.id || outcomeBusy.value || !canMarkOutcome(step)) return;
  if (noMotion) {
    try {
      await ElMessageBox.confirm('确认' + (axisLabels[step.parameter_name] || step.parameter_name) + '轴本次没有动作？会记录到数据库，可随时撤销；不会发送任何运动指令。', '标记未动', { confirmButtonText: '确认未动', cancelButtonText: '取消' });
    } catch {
      return;
    }
  }
  outcomeBusy.value = true;
  try {
    const result = await markFineTuningAxisOutcome(batchState.value.id, step.parameter_name, noMotion);
    if (result.data) applyBatch(result.data, true);
    ElMessage.success(noMotion ? '已记录：该轴本次未动' : '已撤销：该轴本次已动');
  } catch (error: any) {
    const detail = error.response?.data?.detail;
    ElMessage.error(typeof detail === 'string' ? detail : '标记失败，请稍后重试');
  } finally {
    outcomeBusy.value = false;
  }
};
// 到位误差超容差只做提示，不影响批次状态与下发能力
const hasStepWarnings = computed(() => Boolean(batchState.value?.steps?.some(step => step.warning)));
// 反馈 device_id → 轴下标映射：按选中机械臂的 V2 轴号动态构建，见 rebuildFeedbackIndex
let feedbackDeviceIndex: Record<number, number> = {};
// 陀螺仪仍用臂号。真实压力只接受当前模块与机械臂已登记的协议编号。
let armLevelId = 0;
let lastLoadedUnitRowId = 0;
const pressureSensorId = computed(() => pressureMode.value === 'real' ? initConfig.sensorId || null : null);
const pressureRegistration = ref<'idle' | 'loading' | 'missing' | 'error' | 'ready'>('idle');
const pressureSaveBlocked = computed(() => pressureMode.value === 'real' && !pressureSensorId.value);
const pressureNotice = computed(() => {
  if (pressureRegistration.value === 'loading') return '正在核对压力传感器登记…';
  if (pressureRegistration.value === 'error') return '查询压力传感器登记失败，暂时无法保存。请检查连接后重试。';
  return '当前机械臂未找到有效的压力传感器登记。请在设备信息管理中核对后重新查询。若暂未接入，请在个人中心 → 调试设置选择“未接入”，再重新确认机械臂。';
});
let pressureQuery = 0;

const cloneDevices = () => armList.device.map((item: any) => ({ ...item }));

const saveActiveProfile = (force = false) => {
  if (!initConfig.unitRowId || !confirmedUnitIds.value.includes(Number(initConfig.unitId))) return;
  if (!isDebugMode.value && !initConfig.drawingId && initConfig.drawingSource !== 'builtin_mock') return;
  const existingProfile = armProfiles[String(initConfig.unitRowId)];
  if (!force && !existingProfile?.configured) return;
  armProfiles[String(initConfig.unitRowId)] = {
    unitRowId: Number(initConfig.unitRowId),
    unitId: Number(initConfig.unitId),
    drawingId: Number(initConfig.drawingId),
    drawingSource: initConfig.drawingSource,
    drawingSimulated: drawingSimulated.value,
    configured: true,
    device: cloneDevices(),
    imu: { ...imuFeedback },
    pressureSensorId: Number(pressureSensorId.value || 0),
    feedbackMarks: Object.fromEntries(FEEDBACK_FIELDS.map(field => [field, { ...feedbackMarks[field] }])),
    pointCloudViews: pointCloudViews.value.map((item) => ({ ...item })),
    showPointCloudViews: Boolean(showPointCloudViews.value),
    batch: batchState.value ? { ...batchState.value, steps: batchState.value.steps.map(step => ({ ...step })) } : null,
    ackEvents: ackEvents.value.map(event => ({ ...event })),
  };
};

const resetControlState = (preserveBatch = false) => {
  batchPositionFeedback.value = null;
  ackEvents.value = [];
  deviceEvents.value = [];
  deviceFaults.value = [];
  // CAN 故障是总线级状态，切换机械臂/重配不应清除；由 state=ok 或重新连接决定
  faultDedup.clear();
  if (!preserveBatch) {
    batchState.value = null;
    if (batchTimer !== undefined) clearInterval(batchTimer);
    batchTimer = undefined;
  }
  armList.device.forEach((item: any, index: number) => {
    item.initial = 0;
    item.adjust = index < 3 ? 0 : undefined;
    item.current = 0;
    if (index < 3) {
      item.requestedDelta = null;
      item.referencePosition = null;
      item.referenceReady = false;
    }
    item.initialLocked = true;
  });
  calibrateMode.value = false;
  Object.assign(imuFeedback, { swingAngle: 0, rotationAngle: 0, x: 0, y: 0, z: 0 });
  pressureQuery++;
  pressureRegistration.value = 'idle';
  initConfig.sensorId = 0;
  pointCloudViews.value = [];
  showPointCloudViews.value = false;
  loading.value = false;
  Object.assign(feedbackMarks, emptyFeedbackMarks());
};

const restoreArmProfile = (profile: any) => {
  batchPositionFeedback.value = null;
  ackEvents.value = (profile.ackEvents || []).map((event: any) => ({ ...event }));
  if (batchTimer !== undefined) clearInterval(batchTimer);
  batchTimer = undefined;
  batchState.value = profile.batch ? { ...profile.batch, steps: profile.batch.steps.map((step: any) => ({ ...step })) } : null;
  initConfig.unitRowId = Number(profile.unitRowId);
  initConfig.unitId = Number(profile.unitId);
  initConfig.drawingId = Number(profile.drawingId);
  initConfig.drawingSource = profile.drawingSource || 'database';
  drawingSimulated.value = Boolean(profile.drawingSimulated);
  armList.device.splice(0, armList.device.length, ...profile.device.map((item: any, index: number) => {
    if (index >= 3) return { ...item };
    const referencePosition = finiteFeedbackNumber(item.referencePosition);
    const lastStep = batchState.value?.steps.find(step =>
      step.parameter_name === adjustmentKeys[index] && step.status !== 'pending');
    return {
      ...item,
      requestedDelta: finiteFeedbackNumber(item.requestedDelta === undefined ? lastStep?.position : item.requestedDelta),
      referencePosition,
      referenceReady: referencePosition !== null && item.referenceReady !== false,
    };
  }));
  Object.assign(imuFeedback, profile.imu || {});
  pointCloudViews.value = (profile.pointCloudViews || []).map((item: any) => ({ ...item }));
  showPointCloudViews.value = Boolean(profile.showPointCloudViews);
  applyAxisEncoding(initConfig.unitId);
  armList.id = initConfig.unitId;
  lastLoadedUnitRowId = initConfig.unitRowId;
  Object.assign(feedbackMarks, emptyFeedbackMarks());
  for (const field of FEEDBACK_FIELDS) {
    const saved = profile.feedbackMarks?.[field];
    if (saved?.receivedAt !== null && saved?.receivedAt !== undefined) {
      feedbackMarks[field] = { receivedAt: saved.receivedAt, historical: true };
    }
  }
  feedbackClock.value = performance.now();
  syncActiveDrawingSamples();
  if (batchState.value) void refreshLegacyBatch(batchState.value);
  return loadSensorsForUnit(initConfig.unitRowId, profile.pressureSensorId);
};

// 压力编号需另查登记，不能用机械臂编号代替。
const applyAxisEncoding = (unitId: number) => {
  const armIndex = armIndexFromUnitId(unitId);
  const axisIds = adjustmentKeys.map((key) => axisDeviceId(armIndex, key));
  armList.device.forEach((item: any, index: number) => {
    item.deviceId = index < 3 ? axisIds[index] : 0;
  });
  armLevelId = armLevelDeviceId(armIndex);
  rebuildFeedbackIndex();
};

const rebuildFeedbackIndex = () => {
  feedbackDeviceIndex = {};
  armList.device.slice(0, 3).forEach((item: any, index: number) => {
    if (item.deviceId) {
      feedbackDeviceIndex[Number(item.deviceId)] = index;
    }
  });
};

const clearPressureReading = () => {
  initConfig.sensorId = 0;
  armList.device[3].deviceId = 0;
  armList.device[3].current = pressureMode.value === 'mock' ? MOCK_PRESSURE_N : 0;
  feedbackMarks.pressure = { receivedAt: null, historical: false };
  loading.value = pressureMode.value === 'mock';
};

// 恢复会话也要重查，避免缓存中的 0 永久阻断保存。模拟值没有设备编号或采样时间。
const loadSensorsForUnit = async (unitRowId: number, previousId?: number) => {
  const query = ++pressureQuery;
  const module = moduleId.value;
  const unit = initConfig.unitId;
  const revision = confirmedConnectionRevision.value;
  const isCurrent = () => isPageAlive() && query === pressureQuery && module === moduleId.value &&
    unit === initConfig.unitId && unitRowId === initConfig.unitRowId && revision === confirmedConnectionRevision.value;
  const previousMark = feedbackMarks.pressure;
  const previousValue = armList.device[3].current;
  clearPressureReading();
  pressureRegistration.value = 'idle';
  if (pressureMode.value !== 'real' || module === null) return;
  pressureRegistration.value = 'loading';
  try {
    const res = await getSensorsByUnitApi(unitRowId, true);
    if (!isCurrent()) return;
    const rows = Array.isArray(res) ? res : res?.data;
    if (!Array.isArray(rows) || (res?.code !== undefined && res.code !== 200)) {
      pressureRegistration.value = 'error';
      return;
    }
    const id = registeredPressureId(rows, module, unit);
    if (!id) {
      pressureRegistration.value = 'missing';
      return;
    }
    initConfig.sensorId = id;
    armList.device[3].deviceId = id;
    pressureRegistration.value = 'ready';
    if (id === previousId && previousMark.historical && Number.isFinite(previousValue)) {
      armList.device[3].current = previousValue;
      feedbackMarks.pressure = previousMark;
      loading.value = true;
    }
  } catch {
    if (isCurrent()) pressureRegistration.value = 'error';
  }
};

const retryPressureRegistration = async () => {
  if (!isPageAlive() || busy.value || !isReady.value || !pressureSaveBlocked.value ||
      pressureRegistration.value === 'loading') return;
  await loadSensorsForUnit(initConfig.unitRowId);
};

const togglePointCloudViews = () => {
  if (isDebugMode.value || busy.value) return;
  if (pointCloudViews.value.length === 0) {
    ElMessage.warning("暂无点云图，请确认点云服务已生成");
    return;
  }
  showPointCloudViews.value = !showPointCloudViews.value;
};

const updateAxisCurrent = (index: number, position: number, validEncoderSample = false) => {
  const axis = armList.device[index] as any;
  // 基准初始值固定为 0：首帧反馈只更新实测值，不能当基准
  axis.initial = 0;
  axis.initialLocked = true;
  axis.current = position;
  axis.referenceReady = finiteFeedbackNumber(axis.referencePosition) !== null;
  markReceived(adjustmentKeys[index]);
  const totals = activeTuningTotals();
  if (validEncoderSample && isDebugMode.value && totals?.schemaVersion === 2 && totals.origins[index] === null) {
    const evidence = debugOriginEvidence(totals, index);
    if (evidence.started) return;
    evidence.sample = { position, receivedAt: performance.now() };
    evidence.preview ??= position;
  }
};

const applyAxisPositionFeedback = (index: number, position: number, sourceAt: number | null,
  validEncoderSample: boolean, validForProgress = true) => {
  const batch = batchState.value;
  const step = batch?.steps.find(item => item.parameter_name === adjustmentKeys[index]);
  if (batch && step && isActiveBatchStep(batch, step) && batchAxisMatches(batch, step, index)) {
    const previous = positionFeedbackForStep(batch, step);
    const startedAt = parseStepStartedAtSeconds(step.started_at);
    // 两个时间戳都来自后端；无时间戳的兼容帧须在本页看到该步骤已发送后收到。
    if (sourceAt !== null && ((startedAt !== null && sourceAt < startedAt) ||
        (previous?.sourceAt != null && sourceAt <= previous.sourceAt))) return;
    if (validForProgress) {
      batchPositionFeedback.value = {
        batchId: batch.id, requestId: batch.request_id, deviceId: step.device_id, position,
        sourceAt: sourceAt ?? previous?.sourceAt ?? null, receivedAt: performance.now(),
      };
    } else if (previous) {
      previous.receivedAt = null;
      previous.sourceAt = sourceAt ?? previous.sourceAt;
    }
  }
  updateAxisCurrent(index, position, validEncoderSample);
};

const syncActiveDrawingSamples = () => {
  if (isDebugMode.value) return;
  const baseline = activeDrawingBaseline.value;
  if (!baseline) return;
  baseline.samples.forEach((sample, index) => {
    if (!sample) return;
    armList.device[index].current = sample.position;
    feedbackMarks[adjustmentKeys[index]] = { receivedAt: sample.receivedAt, historical: false };
  });
};

const interruptPendingDrawingBaselines = () => {
  Object.values(drawingBaselines).forEach(interruptDrawingBaseline);
};

const observeDrawingFeedback = (feedback: any) => {
  const deviceId = finiteFeedbackNumber(feedback.device_id);
  if (deviceId === null || !Number.isInteger(deviceId) || deviceId < 1 || deviceId > 15) return;
  const unitId = confirmedUnitIds.value.find(unit => {
    const first = axisDeviceId(armIndexFromUnitId(unit), 'rotation');
    return deviceId >= first && deviceId < first + 3;
  });
  const baseline = unitId === undefined ? null : drawingBaselines[String(unitId)];
  if (!baseline || baseline.seg !== confirmedSeg.value || baseline.connectionRevision !== confirmedConnectionRevision.value) return;
  const index = (deviceId - 1) % 3;
  const kind = feedback.data_type;
  const now = performance.now();
  const types = ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'];
  if (kind === 'axis_encoder' || kind === types[index]) {
    observeDrawingPosition(baseline, index, feedback.position_valid === false ? null : finiteFeedbackNumber(feedback.position), now);
  } else if (kind === 'axis_status') {
    const bits = finiteFeedbackNumber(feedback.status_bits);
    if (feedback.axis_state === 1 || (bits !== null && Number.isInteger(bits) && (bits & 2))) observeDrawingRunning(baseline, now);
  }
};

const applyMockInitialFeedback = () => {
  [0, 1, 2].forEach((index) => updateAxisCurrent(index, 0, true));
};

const applyImuFeedback = (feedback: any) => {
  const fields = { swing_angle: 'swingAngle', rotation_angle: 'rotationAngle', x: 'x', y: 'y', z: 'z' } as const;
  for (const [field, target] of Object.entries(fields)) {
    const value = finiteFeedbackNumber(feedback[field]);
    if (value === null || (Array.isArray(feedback.valid_fields) && !feedback.valid_fields.includes(field))) continue;
    imuFeedback[target as keyof typeof imuFeedback] = value;
    markReceived(field as FeedbackField);
  }
};

const getFeedbackWsUrl = () => {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/api/control/feedback/ws`;
};

const axisNameFromDeviceId = (deviceId: number): string => {
  const mod = ((deviceId - 1) % 3 + 3) % 3;
  return mod === 0 ? '旋转轴' : mod === 1 ? '摆动轴' : '伸缩轴';
};

const applyAck = (feedback: any) => {
  if (!isReady.value) return;
  const deviceId = finiteFeedbackNumber(feedback.device_id);
  const result = finiteFeedbackNumber(feedback.result);
  const command = finiteFeedbackNumber(feedback.ack_msg);
  if (deviceId === null || !Number.isInteger(deviceId) || result === null || !Number.isInteger(result) || command === null || !Number.isInteger(command)) return;
  const belongs = feedback.module_resolution === 'resolved' &&
    moduleId.value !== null &&
    finiteFeedbackNumber(feedback.business_module_id) === moduleId.value;
  if (feedback.module_resolution === 'resolved' && !belongs) return;
  if (feedbackDeviceIndex[deviceId] === undefined) return;
  const detailVal = finiteFeedbackNumber(feedback.detail);
  const axisName = axisNameFromDeviceId(deviceId);
  const overLimitDir = detailVal === 1 ? '超出上限' : detailVal === 2 ? '超出下限' : '参数越界';
  const labels: Record<number, string> = {
    0: '接受',
    1: '拒绝：轴忙',
    2: '拒绝：未绑定或基准无效',
    3: `拒绝：参数越界（目标超位：${overLimitDir}）`,
    4: '拒绝：轴故障',
    5: '拒绝：急停锁存',
  };
  const scope = belongs ? `模块 ${moduleId.value} · ${axisName}（轴 ${deviceId}）` : `归属待确认 · 原模块号 ${feedback.module_id} · ${axisName}（轴 ${deviceId}）`;
  const description = labels[result] || `未知结果 ${result}`;
  const detailText = result === 3 ? `${overLimitDir}（detail=${feedback.detail ?? '未知'}）` : `detail=${feedback.detail ?? '未知'}`;
  ackEvents.value.unshift({
    id: ++ackSequence,
    text: `${scope}：收到${description}回执（MSG=${command}，${detailText}）。来源及请求关联未确认，不表示运动完成。`,
    type: !belongs || result !== 0 ? 'warning' : 'info',
    raw: JSON.stringify(feedback, null, 2),
  });
  ackEvents.value = ackEvents.value.slice(0, 20);

  // 超位（result=3）弹必须点「知道了」才关的居中弹窗；其余拒绝码给清晰中文提示（带 2s 去重防刷屏）
  if (result !== 0 && shouldRecordFault(`ack:${deviceId}:${result}:${detailVal ?? 'none'}`, 2000)) {
    if (result === 3) {
      const alertText = `${axisName}（轴 ${deviceId}）目标超位（${overLimitDir}），本次微调指令已被拒绝并停止后续下发。请减小调整量后重试。`;
      if (typeof ElMessageBox.alert === 'function') {
        void ElMessageBox.alert(alertText, '指令超位被拒绝', {
          type: 'warning',
          confirmButtonText: '知道了',
          closeOnClickModal: false,
        }).catch(() => {});
      } else {
        ElMessage.warning(alertText);
      }
    } else {
      const reason = labels[result]?.replace(/^拒绝：/, '') || `错误码 ${result}`;
      ElMessage.warning(`${axisName}（轴 ${deviceId}）指令被拒绝（${reason}），已停止后续下发`);
    }
  }
};

// 到位事件自带设备实测角度（0.01°/0.01mm）：页面“当前实测值”因此可以在静止无位置帧时也更新
const applyArrival = (feedback: any) => {
  if (!isReady.value) return;
  const deviceId = finiteFeedbackNumber(feedback.device_id);
  if (deviceId === null || !Number.isInteger(deviceId)) return;
  const index = feedbackDeviceIndex[deviceId];
  if (index === undefined) return;
  const angle = finiteFeedbackNumber(feedback.angle);
  const error = finiteFeedbackNumber(feedback.pos_error);
  const bits = finiteFeedbackNumber(feedback.status_bits);
  const flags = finiteFeedbackNumber(feedback.flags);
  const unit = index === 2 ? 'mm' : '°';
  const baseValid = flags !== null && Number.isInteger(flags) && (flags & 1) === 1;
  const faulted = bits !== null && Number.isInteger(bits) && (bits & ((1 << 5) | (1 << 7))) !== 0;
  const detail = [
    angle === null ? '角度未知' : '到位实测 ' + (angle / 100).toFixed(2) + unit + '（固件原始 ' + angle + '）',
    error === null ? null : '固件误差 ' + (error / 100).toFixed(2) + unit,
    bits === null ? null : '状态字 0x' + bits.toString(16).padStart(2, '0'),
    flags === null ? null : 'flags 0x' + flags.toString(16) + (baseValid ? '' : '（基准无效）'),
  ].filter(Boolean).join(' · ');
  if (angle !== null) applyAxisPositionFeedback(index, angle / 100, finiteFeedbackNumber(feedback.time_id), false,
    baseValid && !faulted && bits !== null && (bits & 4) !== 0);
  // 收到设备事件即证明反馈通道仍在工作
  feedbackConnected.value = true;
  deviceEvents.value.unshift({
    id: ++deviceSequence,
    text: '轴 ' + deviceId + ' 到位事件：' + detail,
    type: baseValid && !faulted ? 'info' : 'warning',
    raw: JSON.stringify(feedback, null, 2),
  });
  deviceEvents.value = deviceEvents.value.slice(0, 20);
};

const applyStop = (feedback: any) => {
  if (!isReady.value) return;
  const deviceId = finiteFeedbackNumber(feedback.device_id);
  const reason = finiteFeedbackNumber(feedback.stop_reason);
  if (deviceId === null || !Number.isInteger(deviceId) || reason === null) return;
  if (feedbackDeviceIndex[deviceId] === undefined) return;
  const labels: Record<number, string> = { 1: '到位', 2: '急停', 3: '指令停止', 4: '限位', 5: '故障', 6: '看门狗' };
  deviceEvents.value.unshift({
    id: ++deviceSequence,
    text: `${axisNameFromDeviceId(deviceId)}（轴 ${deviceId}）停止事件：原因 ${labels[reason] || '未知 ' + reason}（output_level=${feedback.output_level ?? '未知'}）`,
    type: reason === 1 ? 'info' : 'warning',
    raw: JSON.stringify(feedback, null, 2),
  });
  deviceEvents.value = deviceEvents.value.slice(0, 20);
};

// 固件 CAN 故障位定义（与底层总线协议一致）：
// bit0堵转 bit1电机无响应 bit2编码器异常 bit3上限位 bit4下限位 bit5位置超差 bit6驱动故障 bit7急停/故障
const FAULT_BIT_LABELS: Record<number, string> = {
  0: '堵转',
  1: '电机无响应',
  2: '编码器异常',
  3: '上限位',
  4: '下限位',
  5: '位置超差',
  6: '驱动故障',
  7: '急停/故障',
};
const describeFaultBits = (bits: number) => {
  const known: string[] = [];
  const unknown: string[] = [];
  for (let bit = 0; bit < 32; bit += 1) {
    if ((bits & (1 << bit)) === 0) continue;
    const label = FAULT_BIT_LABELS[bit];
    if (label && !known.includes(label)) known.push(label);
    else if (!label) unknown.push('bit ' + bit);
  }
  const parts = [...known];
  if (unknown.length) parts.push('未定义 ' + unknown.join('/'));
  return parts.join('、') || '无已定义位';
};
const LIMIT_TYPE_LABELS: Record<number, string> = { 1: '上限位', 2: '下限位' };

// CAN 总线级故障：全局横幅，state=ok 自动消失；重发只刷新内容不重复记录
const applyCanFault = (feedback: any) => {
  const state = typeof feedback.state === 'string' ? feedback.state.trim().toLowerCase() : '';
  if (state === 'ok') {
    canFault.value = null;
    faultDedup.delete('can');
    return;
  }
  // 字段缺失时按故障处理：宁可多提示，不能让 CAN 掉线静默
  if (!shouldRecordFault('can', FAULT_DEDUP_MS.can) && canFault.value) {
    canFault.value = { ...canFault.value, raw: JSON.stringify(feedback, null, 2) };
    return;
  }
  const message = typeof feedback.message === 'string' && feedback.message.trim()
    ? feedback.message.trim()
    : 'CAN 连接失败，请检查 USB 端口或更换一个端口进行重试';
  const detailParts = [
    feedback.detail ? '明细：' + feedback.detail : null,
    feedback.channel !== null && feedback.channel !== undefined ? '通道 ' + feedback.channel : null,
    feedback.timestamp !== null && feedback.timestamp !== undefined ? '时间 ' + feedback.timestamp : null,
  ].filter(Boolean);
  canFault.value = {
    text: '连接失败：' + message,
    detail: detailParts.join(' · '),
    raw: JSON.stringify(feedback, null, 2),
  };
  feedbackConnected.value = false;
};

// 轴故障 / 限位 / 失压：三类共用一个入卡函数，按事件类型分别去重
const applyDeviceFault = (feedback: any) => {
  const deviceId = finiteFeedbackNumber(feedback.device_id);
  const kind = feedback.data_type;
  let key = '';
  let windowMs = FAULT_DEDUP_MS.axis;
  let text = '';
  let type: 'warning' | 'error' = 'warning';

  if (kind === 'axis_fault') {
    if (deviceId === null || !Number.isInteger(deviceId)) return;
    const bits = finiteFeedbackNumber(feedback.fault_bits);
    key = `fault:${deviceId}:${bits ?? 'none'}`;
    windowMs = FAULT_DEDUP_MS.axis;
    type = 'error';
    const parts = [
      '轴 ' + deviceId + ' 故障',
      bits === null ? 'fault_bits 未知' : 'fault_bits 0x' + bits.toString(16).toUpperCase() +
        '（' + describeFaultBits(bits) + '）',
      feedback.local_action !== null && feedback.local_action !== undefined
        ? '本地动作：' + feedback.local_action : null,
      feedback.detail !== null && feedback.detail !== undefined ? '明细：' + feedback.detail : null,
      feedback.duration_ms !== null && feedback.duration_ms !== undefined
        ? '持续 ' + feedback.duration_ms + 'ms' : null,
    ].filter(Boolean);
    text = parts.join(' · ');
  } else if (kind === 'limit_event') {
    if (deviceId === null || !Number.isInteger(deviceId)) return;
    const limitType = finiteFeedbackNumber(feedback.limit_type);
    key = `limit:${deviceId}:${limitType ?? 'none'}`;
    windowMs = FAULT_DEDUP_MS.limit;
    type = 'error';
    const label = limitType === null ? '限位' : (LIMIT_TYPE_LABELS[limitType] ?? '限位类型 ' + limitType);
    text = `${axisNameFromDeviceId(deviceId)}（轴 ${deviceId}）触发${label}` +
      (feedback.output_level !== null && feedback.output_level !== undefined
        ? ' · 输出档位 ' + feedback.output_level : '');
  } else if (kind === 'vacuum_loss_event') {
    const seg = parseSeg(feedback.module_id);
    if (seg === null || deviceId === null || !Number.isInteger(deviceId) || deviceId < 31 || deviceId > 35) return;
    key = `vacuum:${seg}:${deviceId}`;
    windowMs = FAULT_DEDUP_MS.vacuum;
    type = 'warning';
    text = `模块 ${seg} · 臂 ${deviceId - 30} 吸盘失压：压力值 ` +
      (feedback.pressure_raw ?? '未知') + ' / 阈值 ' + (feedback.loss_threshold ?? '未知');
  } else {
    return;
  }

  if (!shouldRecordFault(key, windowMs)) return;
  deviceFaults.value.unshift({
    id: ++deviceFaultSequence,
    text,
    type,
    raw: JSON.stringify(feedback, null, 2),
  });
  deviceFaults.value = deviceFaults.value.slice(0, 20);
  // 收到设备告警即证明反馈通道仍在工作
  feedbackConnected.value = true;
};

const applyFeedback = (feedback: any) => {
  if (feedback?.data_type === 'config_changed') { connectionChanged(); return; }
  if (!feedback || feedback.data_type === "error") {
    invalidateBatchPosition();
    interruptPendingDrawingBaselines();
    feedbackConnected.value = false;
    if (feedback?.message) {
      console.warn("ROS 反馈订阅异常：", feedback.message);
    }
    return;
  }
  if (feedback.data_type === 'cmd_ack') {
    applyAck(feedback);
    return;
  }
  // 告警类不依赖当前确认臂上下文：CAN 故障是全局的，轴故障/限位/失压要能看到别的臂。
  // 必须放在 seg 与 unitId 过滤之前，否则 vacuum_loss_event（臂级编号）会被静默丢弃。
  if (feedback.data_type === 'can_fault') {
    applyCanFault(feedback);
    return;
  }
  if (feedback.data_type === 'axis_fault' || feedback.data_type === 'limit_event' ||
      feedback.data_type === 'vacuum_loss_event') {
    applyDeviceFault(feedback);
    return;
  }
  // 仅这些已核对的遥测话题使用 CAN SEG；均值和回执不能套用本规则。
  if (confirmedSeg.value === null) return;
  if (feedback.module_id_space && feedback.module_id_space !== 'seg') return;
  if (finiteFeedbackNumber(feedback.module_id) !== confirmedSeg.value) return;
  if (feedback.connection_revision !== undefined && confirmedConnectionRevision.value !== null &&
      finiteFeedbackNumber(feedback.connection_revision) !== confirmedConnectionRevision.value) return;
  // 只消费本臂的瞬时实测值。压力显示不改变轴、IMU 或全局连接的模拟标记。
  if (feedback.data_type === 'pressure_sensor') {
    const revision = confirmedConnectionRevision.value ?? drawingContextRevision.value;
    const expectedDevice = pressureFeedbackDeviceId(initConfig.unitId);
    if (pressureMode.value !== 'real' || feedback.simulated === true || !pressureSensorId.value ||
        (expectedDevice === pressureSensorId.value && confirmedSeg.value !== moduleId.value) ||
        (feedback.connection_revision !== undefined && revision !== null && feedback.connection_revision !== revision) ||
        !confirmedUnitIds.value.includes(initConfig.unitId) || feedback.device_id !== expectedDevice ||
        feedback.position_valid === false) return;
    const pressure = finiteFeedbackNumber(feedback.position);
    if (pressure === null) return;
    armList.device[3].current = pressure;
    markReceived('pressure');
    loading.value = true;
    feedbackConnected.value = true;
    return;
  }
  if (feedback.data_type === 'pressure_average') return;
  observeDrawingFeedback(feedback);
  if (!confirmedUnitIds.value.includes(Number(initConfig.unitId))) return;
  feedbackSimulated.value = feedback.simulated === true;
  if (feedback.data_type === 'arrive_notification') {
    applyArrival(feedback);
    return;
  }
  if (feedback.data_type === 'stop_notification') {
    applyStop(feedback);
    return;
  }
  const position = finiteFeedbackNumber(feedback.position);
  if (
    feedback.data_type === "axis_encoder" ||
    feedback.data_type === "rotation_axis_encoder" ||
    feedback.data_type === "swing_axis_encoder" ||
    feedback.data_type === "telescope_axis_encoder"
  ) {
    const index = feedbackDeviceIndex[Number(feedback.device_id)];
    const expectedTypes = ['rotation_axis_encoder', 'swing_axis_encoder', 'telescope_axis_encoder'];
    if (index !== undefined && (feedback.data_type === 'axis_encoder' || feedback.data_type === expectedTypes[index])) {
      if (position === null || feedback.position_valid === false) {
        const totals = activeTuningTotals();
        const evidence = totals && debugOrigins.get(totals)?.[index];
        if (evidence) evidence.sample = null;
        return;
      }
      applyAxisPositionFeedback(index, position, finiteFeedbackNumber(feedback.time_id), true);
      feedbackConnected.value = true;
    }
    return;
  }

  if (feedback.data_type === "imu_pose") {
    if (Number(feedback.device_id) !== Number(armLevelId)) {
      return;
    }
    applyImuFeedback(feedback);
    feedbackConnected.value = true;
  }
};

// 反馈 WS 意外断开自动重连。
// 关键：onclose 里先经 feedbackSocket===socket 守卫——只有"当前活跃连接意外断开"才重连；
// 手动断开（连接设置变更/组件卸载/重新连接）会先把 feedbackSocket 置 null 或指向新连接，
// 此时旧连接的 onclose 直接 return，不会误触发重连。手动断开点再配 clearFeedbackReconnect 取消挂起的重连。
let feedbackReconnectTimer: ReturnType<typeof setTimeout> | null = null;
let feedbackReconnectDelay = 1000;
const clearFeedbackReconnect = () => {
  if (feedbackReconnectTimer !== null) { clearTimeout(feedbackReconnectTimer); feedbackReconnectTimer = null; }
};
const scheduleFeedbackReconnect = () => {
  if (noRosDebug || !isPageAlive()) return;
  const reconnectEpoch = mountedAuthEpoch;
  clearFeedbackReconnect();
  feedbackReconnectTimer = setTimeout(() => {
    feedbackReconnectTimer = null;
    if (!isPageAlive(reconnectEpoch)) return;
    connectFeedbackSocket();
  }, feedbackReconnectDelay);
  feedbackReconnectDelay = Math.min(feedbackReconnectDelay * 2, 5000);  // 1s→2s→4s→5s 封顶
};

const connectFeedbackSocket = () => {
  if (!isPageAlive()) return;
  // 无 ROS 调试模式：不连接真实反馈 WebSocket，方便只调页面跳转和微调交互。
  if (noRosDebug) {
    feedbackConnected.value = false;
    applyMockInitialFeedback();
    applyImuFeedback({ swing_angle: 1.25, rotation_angle: -2.5, x: 12.3, y: 4.56, z: 7.89 });
    return;
  }

  if (feedbackSocket) {
    const oldSocket = feedbackSocket;
    feedbackSocket = null;
    oldSocket.close();
  }

  invalidateBatchPosition();
  const socketEpoch = mountedAuthEpoch;
  const socket = new WebSocket(getFeedbackWsUrl());
  feedbackSocket = socket;
  socket.onopen = () => {
    if (!isPageAlive(socketEpoch) || feedbackSocket !== socket) {
      socket.close();
      return;
    }
    // 新连接要等一帧新的压力实测，旧连接的读数只能作为历史显示。
    if (feedbackMarks.pressure.receivedAt !== null) feedbackMarks.pressure.historical = true;
    feedbackConnected.value = true;
    feedbackReconnectDelay = 1000;
  };
  socket.onmessage = (event) => {
    if (!isPageAlive(socketEpoch) || feedbackSocket !== socket) {
      socket.close();
      return;
    }
    try {
      applyFeedback(JSON.parse(event.data));
    } catch (err) {
      console.warn("ROS 反馈解析失败：", err);
    }
  };
  socket.onclose = () => {
    if (feedbackSocket !== socket) return;  // 被取代或手动关闭：不自动重连
    feedbackSocket = null;
    if (!isPageAlive(socketEpoch)) return;
    interruptPendingDrawingBaselines();
    invalidateBatchPosition();
    feedbackConnected.value = false;
    feedbackClock.value = performance.now();
    scheduleFeedbackReconnect();  // 当前活跃连接意外断开：自动重连，不再永久断流
  };
  socket.onerror = () => {
    if (!isPageAlive(socketEpoch) || feedbackSocket !== socket) return;
    invalidateBatchPosition();
    feedbackConnected.value = false;
    interruptPendingDrawingBaselines();
  };
};

const openDrawingDialog = () => {
  // 已配置即允许重新选图：续接的会话可能没有本机图纸记录
  if (isDebugMode.value || busy.value || !activeProfile.value?.configured || sessionVerifyError.value) return;
  dialogMode.value = "redraw";
  draftInitConfig.unitRowIds = [Number(initConfig.unitRowId)];
  draftInitConfig.unitRowId = Number(initConfig.unitRowId || selectedArmRowId.value || armIdList.value[0]?.id || 0);
  draftInitConfig.unitId = Number(armIdList.value.find((item: any) => Number(item.id) === draftInitConfig.unitRowId)?.Unit_ID || 0);
  draftInitConfig.drawingId = Number(initConfig.drawingId || drawingList.value[0]?.drawingId || 0);
  initDialogVisible.value = true;
};

const handleDialogCancel = () => {
  if (busy.value) return;
  if (dialogMode.value === "redraw" && initConfig.unitRowId && activeProfile.value?.configured) {
    selectedArmRowId.value = Number(initConfig.unitRowId);
    initDialogVisible.value = false;
    return;
  }
  goBack();
};

const handleArmSwitch = async (rowId: number) => {
  if (!isPageAlive() || busy.value || !isReady.value || Number(rowId) === Number(initConfig.unitRowId)) return;
  const target = armIdList.value.find((item: any) => Number(item.id) === Number(rowId));
  if (!target || !confirmedUnitIds.value.includes(Number(target.Unit_ID))) return;
  saveActiveProfile();
  const profile = armProfiles[String(rowId)];
  selectedArmRowId.value = Number(rowId);
  if (profile?.configured && Number(profile.unitId) === Number(target.Unit_ID)) {
    await restoreArmProfile(profile);
    if (!isPageAlive() || initConfig.unitRowId !== Number(rowId) || !isReady.value) return;
    syncTabWorkflowFromFineTuning(3);
    return;
  }
  // 尚未操作过的已确认臂继承本次模式及首次图纸（调试模式图纸为空）。
  // 机械臂切换是运行态状态切换，不重新打开初始化弹窗。
  const opEpoch = mountedAuthEpoch;
  const opGeneration = configurationGeneration;
  const targetRowId = Number(rowId);
  resetControlState();
  initConfig.unitRowId = targetRowId;
  initConfig.unitId = Number(target.Unit_ID);
  initConfig.drawingId = isDebugMode.value ? 0 : Number(sharedDrawingId.value);
  initConfig.drawingSource = isDebugMode.value ? 'database' : sharedDrawingSource.value;
  pointCloudViews.value = sharedDrawingViews.value.map((item) => ({ ...item }));
  applyAxisEncoding(initConfig.unitId);
  armList.id = initConfig.unitId;
  busy.value = true;
  try {
    await loadSensorsForUnit(initConfig.unitRowId);
    if (!isPageAlive(opEpoch) || configurationGeneration !== opGeneration || Number(initConfig.unitRowId) !== targetRowId) {
      return;
    }
    if (noRosDebug) connectFeedbackSocket();
    syncActiveDrawingSamples();
    saveActiveProfile(true);
    syncTabWorkflowFromFineTuning(3);
  } finally {
    if (!isComponentUnmounted) busy.value = false;
  }
};

const confirmInitConfig = async () => {
  if (!isPageAlive() || busy.value || moduleId.value === null) return;
  const selectedRowIds = dialogMode.value === "initial"
    ? [...draftInitConfig.unitRowIds]
    : [Number(draftInitConfig.unitRowId)];
  if (selectedRowIds.length === 0 || selectedRowIds.length > 5) {
    ElMessage.warning("请选择 1-5 台机械臂");
    return;
  }
  const drawingChoice = drawingList.value.find(item => Number(item.drawingId || 0) === Number(draftInitConfig.drawingId));
  const builtinDrawing = drawingChoice?.drawingSource === 'builtin_mock';
  if (!isDebugMode.value && !draftInitConfig.drawingId && !builtinDrawing) {
    ElMessage.warning("必须选择一张图纸才能继续");
    return;
  }

  const selectedUnits = selectedRowIds
    .map((rowId) => armIdList.value.find((item: any) => Number(item.id) === Number(rowId)))
    .filter(Boolean);
  if (selectedUnits.length !== selectedRowIds.length) {
    ElMessage.warning("所选机械臂已不可用，请重新选择");
    return;
  }

  const opEpoch = mountedAuthEpoch;
  const operationGeneration = ++configurationGeneration;
  const operationIsCurrent = () => isPageAlive(opEpoch) && configurationGeneration === operationGeneration;
  let drawingGeneration: string | null = null;
  let drawingScope: number[] = [];
  let drawingSeg: number | null = null;
  let drawingRevision: number | null = null;
  const drawingIsCurrent = () => operationIsCurrent() && drawingGeneration !== null && confirmedSeg.value === drawingSeg &&
    confirmedConnectionRevision.value === drawingRevision && drawingScope.every(unitId =>
      drawingBaselines[String(unitId)]?.generation === drawingGeneration);
  busy.value = true;
  try {
    let confirmedUnits = selectedUnits;
    if (dialogMode.value === "initial") {
      for (const unit of selectedUnits) {
        const active = await getActiveFineTuningBatch(Number(moduleId.value), Number(unit.Unit_ID));
        if (!operationIsCurrent()) return;
        if (active.data) { await restoreBatch(unit, active.data); return; }
      }
      const qX = Number(route.query.x || 0);
      const qY = Number(route.query.y || 0);
      const moduleRes: any = await createModule({
        x: qX,
        y: qY,
        module_id: Number(moduleId.value),
        device_id: Number(initConfig.deviceId),
        unit_ids: selectedUnits.map((item: any) => Number(item.Unit_ID)),
        position: 0,
        ...(drawingContextRevision.value !== null ? { connection_revision: drawingContextRevision.value } : {}),
      });
      if (!operationIsCurrent()) return;
      if (!moduleRes || moduleRes.code !== 200 || moduleRes.dispatch?.confirmed === false) {
        throw new Error(moduleRes?.message || moduleRes?.msg || "机械臂模块确认失败");
      }
      const confirmedIds = Array.isArray(moduleRes.data?.confirmations)
        ? moduleRes.data.confirmations.filter((item: any) => item.confirmed === true).map((item: any) => Number(item.unit_id))
        : selectedUnits.map((item: any) => Number(item.Unit_ID));
      confirmedUnits = selectedUnits.filter((item: any) => confirmedIds.includes(Number(item.Unit_ID)));
      if (confirmedUnits.length !== selectedUnits.length) {
        throw new Error("所选机械臂未全部确认成功，请重新确认");
      }
      const seg = finiteFeedbackNumber(moduleRes.data?.seg);
      if (!noRosDebug && (seg === null || !Number.isInteger(seg) || seg < 0 || seg > 14)) {
        throw new Error('模块确认响应缺少有效 SEG，无法核验反馈归属');
      }
      confirmedSeg.value = seg;
      confirmedConnectionRevision.value = typeof moduleRes.data?.connection_revision === 'number' ? moduleRes.data.connection_revision : null;
      confirmedUnitIds.value = confirmedUnits.map((item: any) => Number(item.Unit_ID));
      armIdList.value = confirmedUnits;
      // 后端在握手中登记可续接会话；登记失败时如实提示本次不可续接
      const registeredSession = (moduleRes.data?.session ?? null) as ControlSession | null;
      activeSession.value = registeredSession?.id ? registeredSession : null;
      resumedFromSession.value = false;
      if (!activeSession.value && moduleRes.data?.session_error) {
        ElMessage.warning("本次握手已完成，但会话登记失败，离开页面后需重新握手");
      }
    }

    const drawingId = isDebugMode.value ? 0 : Number(draftInitConfig.drawingId);
    if (dialogMode.value === 'initial') {
      for (const key of Object.keys(drawingBaselines)) delete drawingBaselines[key];
      for (const key of Object.keys(tuningTotals)) delete tuningTotals[key];
      if (isDebugMode.value) for (const unitId of confirmedUnitIds.value) {
        tuningTotals[tuningTotalsKey(moduleId.value, confirmedSeg.value, unitId)] = newTuningTotals('debug');
      }
    }
    let firstDrawingResponse: any = null;
    if (!isDebugMode.value) {
      drawingGeneration = globalThis.crypto?.randomUUID?.() || `drawing_${Date.now()}_${Math.random().toString(36).slice(2)}`;
      drawingScope = [...confirmedUnitIds.value];
      drawingSeg = confirmedSeg.value;
      drawingRevision = confirmedConnectionRevision.value;
      const now = performance.now();
      // 图纸 ROS 消息只携带路径，按本次已确认臂分别重新观察。
      for (const unitId of drawingScope) {
        const previous = drawingBaselines[String(unitId)];
        const seeds = previous?.samples.map(sample => sample && now - sample.receivedAt <= DRAWING_BASELINE_MAX_SAMPLE_GAP_MS
          ? sample.position : null);
        drawingBaselines[String(unitId)] = createDrawingBaseline({
          generation: drawingGeneration, unitId, seg: Number(drawingSeg), connectionRevision: drawingRevision,
          drawingId: builtinDrawing ? null : drawingId, drawingSource: builtinDrawing ? 'builtin_mock' : 'database',
        }, seeds);
      }
      // 若为重新下发图纸，清空其他模块旧缓存基准（全部已绑模块均会随作业级图纸重新运动）
      if (dialogMode.value === 'redraw') {
        for (const key of Object.keys(crossModuleDrawingBaselines)) delete crossModuleDrawingBaselines[key];
      }
      if (!noRosDebug && !feedbackSocket) connectFeedbackSocket();
      for (const unit of confirmedUnits) {
        if (!drawingIsCurrent()) return;
        const response: any = await sendCoordination({
          ...(activeSession.value?.id ? { session_id: activeSession.value.id } : {}),
          device_id: Number(initConfig.deviceId),
          module_id: moduleId.value,
          unit_id: Number(unit.Unit_ID),
          unit_row_id: Number(unit.id),
          drawing_id: builtinDrawing ? null : drawingId,
          drawing_source: builtinDrawing ? 'builtin_mock' : 'database',
          ...(confirmedConnectionRevision.value !== null ? { connection_revision: confirmedConnectionRevision.value } : {}),
        });
        if (!drawingIsCurrent()) return;
        if (!response || response.code !== 200) {
          throw new Error(response?.message || response?.msg || `机械臂 ${unit.Unit_ID} 图纸下发失败`);
        }
        firstDrawingResponse ||= response;
      }
      const confirmedAt = performance.now();
      for (const binding of sessionBindings.value) {
        const bindingModule = parseSeg(binding.module_id);
        if (bindingModule === null) continue;
        const bindingSeg = parseSeg(binding.seg) ?? bindingModule;
        const isActiveModule = bindingModule === moduleId.value;
        const baselines = isActiveModule ? drawingBaselines : (crossModuleDrawingBaselines[bindingModule] = {});
        const unitIds = (binding.unit_ids || binding.arm_ids || []).map(Number);
        for (const unitId of unitIds) {
          const key = tuningTotalsKey(bindingModule, bindingSeg, unitId);
          const baseline = isActiveModule ? baselines[unitId] : createDrawingBaseline({
            generation: drawingGeneration, unitId, seg: bindingSeg,
            connectionRevision: drawingRevision, drawingId: builtinDrawing ? null : drawingId,
            drawingSource: builtinDrawing ? 'builtin_mock' : 'database',
          });
          if (!baseline) continue;
          if (!isActiveModule && (firstDrawingResponse?.simulated || builtinDrawing)) baseline.motionObserved = true;
          confirmDrawingBaseline(baseline, confirmedAt);
          baselines[unitId] = baseline;
          const oldBatches = [batchState.value, ...Object.values(armProfiles).map(profile => profile.batch)]
            .filter((batch): batch is FineTuningBatch => Boolean(batch?.id && batch.module_id === bindingModule && batch.seg === bindingSeg && batch.unit_id === unitId));
          tuningTotals[key] = resetDrawingTuningTotals(drawingGeneration, tuningTotals[key], oldBatches.map(batch => batch.id));
        }
      }
    }

    const activeUnit = confirmedUnits[0];
    if (dialogMode.value === "initial") {
      for (const key of Object.keys(armProfiles)) delete armProfiles[key];
      resetControlState();
      initConfig.unitRowId = Number(activeUnit.id);
      initConfig.unitId = Number(activeUnit.Unit_ID);
      selectedArmRowId.value = initConfig.unitRowId;
      applyAxisEncoding(initConfig.unitId);
      await loadSensorsForUnit(initConfig.unitRowId);
      if (!operationIsCurrent()) return;
      if (noRosDebug) connectFeedbackSocket();
      lastLoadedUnitRowId = initConfig.unitRowId;
      armList.id = initConfig.unitId;
    }
    initConfig.drawingId = drawingId;
    initConfig.drawingSource = !isDebugMode.value && builtinDrawing ? 'builtin_mock' : 'database';
    drawingSimulated.value = firstDrawingResponse?.simulated === true;
    // 图纸消息携带路径，同步本次已确认会话内的图纸关联。
    if (dialogMode.value === "initial" || !isDebugMode.value) {
      sharedDrawingId.value = drawingId;
      sharedDrawingSource.value = initConfig.drawingSource;
    }

    const viewLabels: Record<string, string> = { top: "俯视图", front: "正视图", side: "侧视图" };
    const timestamp = Date.now();
    const dispatchedViews = Object.entries(firstDrawingResponse?.views || {}).map(([name, url]) => ({
      name,
      label: viewLabels[name] || name,
      url: `${url}${String(url).includes("?") ? "&" : "?"}t=${timestamp}`,
    }));
    pointCloudViews.value = dispatchedViews;
    if (dialogMode.value === "initial" || !isDebugMode.value) {
      sharedDrawingViews.value = dispatchedViews.map((item) => ({ ...item }));
    }
    for (const profile of Object.values(armProfiles)) {
      if (!drawingScope.includes(Number(profile.unitId))) continue;
      profile.drawingId = drawingId;
      profile.drawingSource = initConfig.drawingSource;
      profile.drawingSimulated = drawingSimulated.value;
      profile.pointCloudViews = dispatchedViews.map(item => ({ ...item }));
      profile.showPointCloudViews = false;
    }
    showPointCloudViews.value = false;
    syncActiveDrawingSamples();
    saveActiveProfile(true);
    syncTabWorkflowFromFineTuning(3);
    initDialogVisible.value = false;
    if (!noRosDebug && !feedbackSocket) connectFeedbackSocket();
    ElMessage.success(isDebugMode.value
      ? `已确认 ${confirmedUnits.length} 台机械臂，进入无图纸调试模式`
      : dialogMode.value === "redraw"
        ? "已重新下发作业图纸，正在观察全部已绑机械臂运动并重新锁定基准"
        : `已确认 ${confirmedUnits.length} 台机械臂并完成图纸下发`);
  } catch (err: any) {
    if (!isPageAlive(opEpoch)) return;
    if (drawingGeneration !== null) {
      for (const unitId of drawingScope) {
        const baseline = drawingBaselines[String(unitId)];
        if (baseline?.generation !== drawingGeneration) continue;
        baseline.status = 'failed';
        baseline.values = null;
        baseline.stableSince = null;
      }
    }
    console.error("机械臂确认或图纸下发失败：", err.response?.data || err);
    const detail = err.response?.data?.detail;
    ElMessage.error(typeof detail === 'string' ? detail : detail?.reason || err.message || "机械臂确认或图纸下发失败");
  } finally {
    if (!isComponentUnmounted) {
      busy.value = Boolean(batchState.value?.target_locked);
    }
  }
};
const applyBatch = (batch: FineTuningBatch, preserveDrafts = false) => {
  if (!isPageAlive() || moduleId.value === null || batch.module_id !== moduleId.value || batch.unit_id !== Number(initConfig.unitId)) return;
  batchState.value = batch;
  recordTuningTotals(batch);
  busy.value = batch.target_locked;
  if (batch.status === 'completed' && batch.steps.some(step => step.warning) && !warnedDeviationBatches.has(batch.id)) {
    warnedDeviationBatches.add(batch.id);
    ElMessage.warning('本批次有轴偏差超出容差，已记录提示；不影响后续下发');
  }
  for (const step of batch.steps) {
    const index = adjustmentKeys.indexOf(step.parameter_name as AxisParameterName);
    if (index < 0 || step.status === 'pending') continue;
    const axis = armList.device[index];
    axis.requestedDelta = finiteFeedbackNumber(step.position);
    const start = finiteFeedbackNumber(step.start_position);
    if (isDebugMode.value && step.start_position !== undefined && axis.referencePosition !== start) {
      axis.referencePosition = start;
      axis.referenceReady = false;
    }
    if (step.status !== 'completed') continue;
    if (!preserveDrafts) axis.adjust = 0;
    // 只有明确的无 ROS 模拟可本地更新模拟位置；真实实测仍只来自遥测。
    if (!preserveDrafts && noRosDebug && batch.simulated && appliedSimulationId !== batch.id) {
      if (isDebugMode.value && start === null) axis.referencePosition = axis.current;
      updateAxisCurrent(index, Number(axis.current) + step.position);
    }
  }
  if (batch.simulated) appliedSimulationId = batch.id;
  if (!batch.target_locked && batchTimer !== undefined) {
    clearInterval(batchTimer);
    batchTimer = undefined;
  }
  saveActiveProfile();
  syncTabWorkflowFromFineTuning(3);
};

const applyRecoveredBatch = (batch: FineTuningBatch, preserveDrafts: boolean) => {
  const totals = activeTuningTotals();
  if (moduleId.value !== null && totals?.schemaVersion === 2 && batch.id && batch.module_id === moduleId.value &&
      batch.unit_id === initConfig.unitId && batch.seg === confirmedSeg.value && batch.request_id !== batchState.value?.request_id &&
      !totals.excludedBatchIds?.includes(batch.id) &&
      !batch.steps.some(step => Object.prototype.hasOwnProperty.call(totals.sent, `${batch.id}:${step.parameter_name}`))) {
    // 由活动批次接口发现的记录可能来自重下图纸前或其他标签页。
    // 恢复其控制状态，但后续轮询和人工标记也不能让它进入本地新周期。
    totals.excludedBatchIds = [...(totals.excludedBatchIds ?? []), batch.id];
  }
  applyBatch(batch, preserveDrafts);
};

// 手动点“刷新执行状态”时回执一次，自动轮询保持静默，避免每秒弹提示
const batchStatusLabels: Record<string, string> = {
  submitting: '正在登记请求',
  queued: '排队中，尚未发送运动指令',
  checking: '正在检查三轴状态',
  executing: '执行中',
  completed: '本批次各轴已完成',
  blocked: '尚未发送即受阻',
  uncertain: '结果待核实',
  closed: '已人工核实关闭',
};

const pollBatch = async (silent = true) => {
  if (!isPageAlive()) return;
  if (!silent) {
    if (batchPolling) { ElMessage.info('正在刷新，请稍候'); return; }
    if (!batchState.value) { ElMessage.info('当前没有可刷新的批次'); return; }
    if (noRosDebug && batchState.value.simulated) { ElMessage.info('当前为无 ROS 模拟批次，状态由本页模拟推进'); return; }
  }
  if (batchPolling || !batchState.value || (noRosDebug && batchState.value.simulated)) return;
  const pollEpoch = mountedAuthEpoch;
  const pollGeneration = configurationGeneration;
  const requestedBatch = batchState.value;
  const isCurrent = () => isPageAlive(pollEpoch) && configurationGeneration === pollGeneration &&
    batchState.value === requestedBatch &&
    moduleId.value !== null && requestedBatch.module_id === moduleId.value && requestedBatch.unit_id === Number(initConfig.unitId);
  batchPolling = true;
  try {
    const result = requestedBatch.id
      ? await getFineTuningBatch(requestedBatch.id)
      : await getFineTuningBatchByRequest(requestedBatch.request_id);
    if (!isCurrent()) return;
    if (result.data) {
      if (result.data.request_id !== requestedBatch.request_id || (requestedBatch.id && result.data.id !== requestedBatch.id)) return;
      applyBatch(result.data);
      if (!silent) {
        const label = batchStatusLabels[requestedBatch.status] || requestedBatch.status;
        ElMessage.success(`已刷新 · ${label} · ${new Date().toLocaleTimeString('zh-CN', { hour12: false })}`);
      }
    }
    else {
      requestedBatch.message = '暂未找到提交记录，结果仍待核实；请勿重新提交增量';
      if (!silent) ElMessage.warning('没有查到这条批次记录，结果仍需现场核实');
    }
  } catch {
    if (!isCurrent()) return;
    requestedBatch.message = '执行状态查询失败；不会重发指令，请恢复连接后查询';
    if (!silent) ElMessage.error('执行状态查询失败；未重发任何指令');
  } finally {
    batchPolling = false;
  }
};

const startBatchPolling = () => {
  if (batchTimer !== undefined) {
    clearInterval(batchTimer);
    batchTimer = undefined;
  }
  if (!isPageAlive() || !batchState.value?.target_locked) return;
  const pollEpoch = mountedAuthEpoch;
  batchTimer = setInterval(() => {
    if (!isPageAlive(pollEpoch)) {
      if (batchTimer !== undefined) {
        clearInterval(batchTimer);
        batchTimer = undefined;
      }
      return;
    }
    void pollBatch();
  }, 1000);
};

const refreshLegacyBatch = async (cached: FineTuningBatch) => {
  if (!isPageAlive() || cached.finetuning_preflight_enabled === false) return;
  const needsRefresh = cached.id && cached.steps.some(step => step.status !== 'pending' &&
    (finiteFeedbackNumber(step.start_position) === null ||
      (step.status === 'completed' && finiteFeedbackNumber(step.observed_delta) === null)) &&
    (step.expected_position !== undefined || step.observed_angle !== undefined || step.warning));
  if (!needsRefresh) return;
  for (const step of cached.steps) {
    if (step.warning && cached.message.includes(step.warning)) cached.message = '正在读取历史批次的相对运动结果';
    delete step.warning;
  }
  const opEpoch = mountedAuthEpoch;
  const opGeneration = configurationGeneration;
  const revision = confirmedConnectionRevision.value;
  const seg = confirmedSeg.value;
  const isCurrent = () => isPageAlive(opEpoch) && configurationGeneration === opGeneration &&
    batchState.value === cached && confirmedConnectionRevision.value === revision &&
    confirmedSeg.value === seg && confirmedUnitIds.value.includes(cached.unit_id);
  try {
    const result = await getFineTuningBatch(cached.id);
    if (!isCurrent()) return;
    if (result.data?.id === cached.id && result.data.request_id === cached.request_id) applyBatch(result.data, true);
    else cached.message = '历史批次的相对运动结果待核实，请刷新执行状态';
  } catch {
    if (isCurrent()) cached.message = '历史批次的相对运动结果读取失败，请刷新执行状态';
  }
};

const restoreBatch = async (unit: any, batch: FineTuningBatch) => {
  if (!isPageAlive()) return;
  initConfig.unitRowId = Number(unit.id);
  initConfig.unitId = Number(unit.Unit_ID);
  selectedArmRowId.value = initConfig.unitRowId;
  confirmedSeg.value = batch.seg;
  confirmedUnitIds.value = [initConfig.unitId];
  applyAxisEncoding(initConfig.unitId);
  armList.id = initConfig.unitId;
  for (const step of batch.steps) {
    const index = adjustmentKeys.indexOf(step.parameter_name as AxisParameterName);
    if (index >= 0) armList.device[index].adjust = step.position;
  }
  initDialogVisible.value = false;
  applyBatch(batch);
  startBatchPolling();
  connectFeedbackSocket();
  await loadSensorsForUnit(initConfig.unitRowId);
};

let connectionRead = 0;
const readConnectionContext = async () => {
  const opEpoch = mountedAuthEpoch;
  const read = ++connectionRead;
  const value = (await getConnectionSettings()).data;
  if (!isPageAlive(opEpoch) || read !== connectionRead) return;
  isDebugMode.value = value.drawing_mode === 'skip';
  pressureMode.value = configuredPressureMode(value);
  finetuningPreflightEnabled.value = value.finetuning_preflight_enabled !== false;
  drawingContextRevision.value = value.revision;
};

const redirectToWorkbench = () => {
  if (!isPageAlive()) return;
  if (typeof router.replace === 'function') router.replace('/ModuleManagement');
  else router.push('/ModuleManagement');
};

const openConfiguration = async () => {
  if (busy.value) return;
  redirectToWorkbench();
};

const confirmAdjustments = async () => {
  if (!isPageAlive() || busy.value || !isReady.value || moduleId.value === null) return;
  if (hasLocalStop.value) {
    ElMessage.warning('该模块处于局部停状态，请先清除局部停记录再下发');
    return;
  }
  const adjustments = adjustmentKeys.map((parameter_name, index) => ({ parameter_name, position: Number(armList.device[index].adjust) }));
  if (adjustments.some(item => !Number.isFinite(item.position))) {
    ElMessage.warning('请输入有效的微调增量');
    return;
  }
  const pending = adjustments.filter(item => item.position !== 0);
  if (!pending.length) { ElMessage.warning('没有待下发的非零调整'); return; }
  // 图纸模式下基准未锁定时算不出起点和应到，下发就是盲发；按钮已置灰，这里再拦一次
  if (!axisBaselineLocked.value) { ElMessage.warning('图纸基准尚未锁定，暂时算不出应到；请等三轴静止锁定后再下发'); return; }
  pending.forEach(item => {
    const axis = armList.device[adjustmentKeys.indexOf(item.parameter_name)];
    if (isDebugMode.value) {
      axis.referencePosition = null;
      axis.referenceReady = false;
    }
  });
  const requestId = globalThis.crypto?.randomUUID?.() || `batch_${Date.now()}_${Math.random().toString(36).slice(2)}`;
  const totals = activeTuningTotals();
  if (isDebugMode.value && totals?.schemaVersion === 2) {
    const now = performance.now();
    for (const item of pending) {
      const index = adjustmentKeys.indexOf(item.parameter_name);
      if (totals.origins[index] !== null) continue;
      const evidence = debugOriginEvidence(totals, index);
      const sample = evidence.sample;
      if (!evidence.started) {
        const usableSample = sample && (feedbackConnected.value || noRosDebug) &&
          !feedbackMarks[item.parameter_name].historical && now - sample.receivedAt < timeouts.axis &&
          sample.position === finiteFeedbackNumber(armList.device[index].current);
        evidence.submission = { requestId, position: usableSample ? sample.position : null };
      }
    }
  }
  batchState.value = { id: '', request_id: requestId, module_id: Number(moduleId.value), unit_id: Number(initConfig.unitId), seg: Number(confirmedSeg.value),
    status: 'submitting', message: '正在登记本次调整', target_locked: true, steps: pending.map(item => ({ ...item, device_id: 0, status: 'pending' })) };
  const submittingBatch = batchState.value;
  const submitEpoch = mountedAuthEpoch;
  const submitGeneration = configurationGeneration;
  const submitSessionId = activeSession.value?.id ?? null;
  const requestedRevision = confirmedConnectionRevision.value;
  const requestedSeg = confirmedSeg.value;
  const isCurrent = () => isPageAlive(submitEpoch) && configurationGeneration === submitGeneration &&
    (activeSession.value?.id ?? null) === submitSessionId &&
    batchState.value === submittingBatch &&
    confirmedConnectionRevision.value === requestedRevision && confirmedSeg.value === requestedSeg &&
    confirmedUnitIds.value.includes(submittingBatch.unit_id);
  busy.value = true;
  // 提交前即以同一 request_id 写入活动档案与同标签页内存，便于离页后返回按原 request_id 轮询交接，不重复下发。
  saveActiveProfile();
  syncTabWorkflowFromFineTuning(3);
  try {
    const result = await submitFineTuningBatch({ request_id: requestId, module_id: Number(moduleId.value), unit_id: Number(initConfig.unitId), adjustments: pending,
      ...(confirmedConnectionRevision.value !== null ? { connection_revision: confirmedConnectionRevision.value } : {}) });
    if (!isCurrent()) return;
    applyBatch(result.data);
  } catch (error: any) {
    if (!isCurrent()) return;
    // 网络失败可能发生在服务已登记之后，保留请求号，查询而不重发。
    if (error.response?.status === 409) {
      try {
        const active = await getActiveFineTuningBatch(Number(moduleId.value), Number(initConfig.unitId));
        if (!isCurrent()) return;
        if (active.data) { applyRecoveredBatch(active.data, false); startBatchPolling(); return; }
        batchState.value.target_locked = false;
        batchState.value.status = 'blocked';
        busy.value = false;
      } catch { /* 归属不明时继续保持锁定并查询原请求。 */ }
    }
    if (!isCurrent()) return;
    if (error.response?.status === 422 || error.response?.status === 401) {
      batchState.value.target_locked = false;
      batchState.value.status = 'blocked';
      busy.value = false;
    }
    batchState.value.message = error.response?.data?.detail || '提交结果待确认，请查询本次请求；不会自动重发';
    saveActiveProfile();
    syncTabWorkflowFromFineTuning(3);
  }
  if (!isPageAlive(submitEpoch) || configurationGeneration !== submitGeneration) return;
  startBatchPolling();
};

const interruptBatch = async () => {
  if (!isPageAlive() || !batchState.value?.id) return;
  const opEpoch = mountedAuthEpoch;
  const opGeneration = configurationGeneration;
  const targetBatchId = batchState.value.id;
  const res = await interruptFineTuningBatch(targetBatchId);
  if (!isPageAlive(opEpoch) || configurationGeneration !== opGeneration || batchState.value?.id !== targetBatchId) return;
  applyBatch(res.data);
};

const acknowledgeBatch = async () => {
  if (!isPageAlive() || !batchState.value?.id) return;
  const opEpoch = mountedAuthEpoch;
  const opGeneration = configurationGeneration;
  const targetBatchId = batchState.value.id;
  try {
    await ElMessageBox.confirm(batchState.value.simulated
      ? '请核对模拟批次的已执行项与未执行项。此操作只关闭模拟记录，不修改真实设备急停或故障状态，也不会重发指令。'
      : '请先在现场确认该机械臂已停止，并核对已执行的增量。此操作只关闭 MES 待核实记录，不解除急停或轴故障，也不会重发指令。', batchState.value.simulated ? '模拟记录确认' : '现场核实确认', { type: 'warning' });
    if (!isPageAlive(opEpoch) || configurationGeneration !== opGeneration || batchState.value?.id !== targetBatchId) return;
    const result = await acknowledgeFineTuningBatch(targetBatchId);
    if (!isPageAlive(opEpoch) || configurationGeneration !== opGeneration || batchState.value?.id !== targetBatchId) return;
    for (const step of result.data.steps) {
      const index = adjustmentKeys.indexOf(step.parameter_name as AxisParameterName);
      if (index >= 0 && step.status !== 'pending') armList.device[index].adjust = 0;
    }
    applyBatch(result.data);
  } catch { /* 取消或 API 错误时保持原锁定状态。 */ }
};

const calibrationStamp = () => {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`;
};

// 写入 fine_tuning_config.notes：让人翻数据库时能直接看出这条是校零值，不是微调值
const buildCalibrationNote = () => {
  const values = [0, 1, 2].map(index => isDebugMode.value ? '0.00' : displayDrawingReference(index));
  const label = isDebugMode.value ? '三轴基准初始值' : '图纸三轴固定基准';
  return `校零：机械臂 ${armNumber(initConfig.unitId)}，${label} ${values.join("/")}（人工下发归位后保存）${calibrationStamp()}`;
};

const handleSaveConfig = async () => {
  if (!isPageAlive() || busy.value || moduleId.value === null) return;
  if (!isReady.value) {
    ElMessage.warning(isDebugMode.value ? "请先完成机械臂确认" : "请先确认机械臂并完成图纸下发");
    return;
  }
  if (pressureSaveBlocked.value) return;

  const opEpoch = mountedAuthEpoch;
  const opGeneration = configurationGeneration;
  busy.value = true;
  try {
    const savedAt = performance.now();
    feedbackClock.value = savedAt;
    const payload = {
      module_id: Number(moduleId.value),
      device_id: Number(initConfig.deviceId),
      unit_id: Number(initConfig.unitId),
      sensor_id: pressureSensorId.value,
      is_debug: isDebugMode.value,
      drawing_id: isDebugMode.value || initConfig.drawingSource === 'builtin_mock' ? null : Number(initConfig.drawingId),
      drawing_source: initConfig.drawingSource,
      ...(confirmedConnectionRevision.value !== null ? { connection_revision: confirmedConnectionRevision.value } : {}),
      x: feedbackMarks.x.receivedAt === null ? null : imuFeedback.x,
      y: feedbackMarks.y.receivedAt === null ? null : imuFeedback.y,
      z: feedbackMarks.z.receivedAt === null ? null : imuFeedback.z,
      feedback_state: Object.fromEntries(FEEDBACK_FIELDS.map(field => [field, {
        status: fieldStatus(field),
        age_ms: feedbackMarks[field].receivedAt === null ? null : Math.max(0, savedAt - feedbackMarks[field].receivedAt!),
      }])),
      // 点亮「校准」保存时由后端发布 ROS 校零命令并写入备注；普通保存不发布
      calibrated: calibrateMode.value,
      notes: calibrateMode.value ? buildCalibrationNote() : null,
      devices: armList.device.map((item: any, index: number) => {
        const reference = index < 3 ? axisReferencePosition(index) : null;
        if (index === 3) {
          return {
            device_id: pressureSensorId.value, sensor_id: pressureSensorId.value,
            unit_id: Number(initConfig.unitId), parameter_name: 'pressure',
            label: '压力传感器', initial: null,
            current: pressureMode.value === 'mock' ? MOCK_PRESSURE_N :
              fieldStatus('pressure') === 'current' ? Number(item.current) : null,
          };
        }
        const rawCurrent = feedbackMarks[adjustmentKeys[index]].receivedAt === null ? null : Number(item.current);
        const base = {
          device_id: Number(item.deviceId || 0),
          unit_id: Number(initConfig.unitId),
          parameter_name: adjustmentKeys[index],
          label: item.label,
          initial: isDebugMode.value && index < 3 ? 0 : reference,
          current: rawCurrent,
        };
        return {
          ...base, current: relativeAxisValue(index), position_mode: 'relative',
          requested_delta: item.requestedDelta,
          reference_source: isDebugMode.value ? 'command_start' : 'drawing_settled',
          reference_position: reference, raw_current: rawCurrent,
        };
      }),
    };

    const res: any = await saveFineTuningConfig(payload);
    if (!isPageAlive(opEpoch) || configurationGeneration !== opGeneration) return;
    if (res && res.code === 200) {
      const calibrated = calibrateMode.value;
      // 保存成功即复位，避免下一组微调值被误标成校零
      if (calibrated) calibrateMode.value = false;
      saveActiveProfile();
      syncTabWorkflowFromFineTuning(3);
      ElMessage.success(
        noRosDebug
          ? calibrated ? "校准标记模拟保存完成（未写入数据库）" : "配置模拟保存完成（未写入数据库）"
          : calibrated ? "ROS 校零命令已发送，配置和备注已保存"
          : isDebugMode.value ? "调试配置保存成功（未绑定图纸）" : "配置保存成功",
      );
    } else {
      ElMessage.error(res?.message || res?.msg || "配置保存失败");
    }
  } catch (err: any) {
    if (!isPageAlive(opEpoch) || configurationGeneration !== opGeneration) return;
    if (err.response?.status === 401) return; // 登录失效由请求层统一处理
    const detail = err.response?.data?.detail;
    if (pressureMode.value === 'real' && err.response?.status === 422 &&
        typeof detail === 'string' && detail.includes('压力传感器未登记')) {
      // 登记可能在页面打开后被移除。只允许手动重查，不重发保存或校零。
      pressureQuery++;
      clearPressureReading();
      pressureRegistration.value = 'missing';
      return;
    }
    const cause = Array.isArray(detail) ? detail.map(item => item?.msg).filter(Boolean).join('，') : detail;
    ElMessage.error((typeof cause === 'string' && cause) || err.response?.data?.message || '配置保存失败，请检查后端服务');
  } finally {
    if (!isComponentUnmounted) busy.value = false;
  }
};

// 返回模块管理页面
const goBack = () => {
  if (busy.value) return;
  explicitWorkbenchReturn = true;
  syncTabWorkflowFromFineTuning(1);
  persistSnapshot();
  if (sessionStore.enabled && activeSession.value?.id) {
    router.push({
      path: "/ModuleManagement",
      query: { step: "1", session: activeSession.value.id },
    });
  } else {
    router.push({ path: "/ModuleManagement", query: {} });
  }
};

// ========== 会话保持 ==========
// 握手结果由后端登记为会话；续接只读记录，不发送模块确认，也不自动重发运动。
const buildSessionSnapshot = () => {
  const profiles = JSON.parse(JSON.stringify(armProfiles));
  const currentProfile = profiles[String(initConfig.unitRowId)];
  if (currentProfile) {
    currentProfile.device = cloneDevices();
    currentProfile.imu = { ...imuFeedback };
    currentProfile.feedbackMarks = Object.fromEntries(FEEDBACK_FIELDS.map(field => [field, { ...feedbackMarks[field] }]));
  }
  return {
    moduleDisplay: moduleDisplay.value,
    x: moduleX.value,
    y: moduleY.value,
    confirmedSeg: confirmedSeg.value,
    confirmedConnectionRevision: confirmedConnectionRevision.value,
    confirmedUnitIds: [...confirmedUnitIds.value],
    selectedArmRowId: selectedArmRowId.value,
    initConfig: { ...initConfig },
    armList: { id: armList.id, device: cloneDevices() },
    imuFeedback: { ...imuFeedback },
    pressureSensorId: pressureSensorId.value,
    pointCloudViews: pointCloudViews.value.map((item) => ({ ...item })),
    showPointCloudViews: showPointCloudViews.value,
    drawingSimulated: drawingSimulated.value,
    sharedDrawingId: sharedDrawingId.value,
    sharedDrawingSource: sharedDrawingSource.value,
    sharedDrawingViews: sharedDrawingViews.value.map((item) => ({ ...item })),
    armProfiles: profiles,
    drawingBaselines: JSON.parse(JSON.stringify(drawingBaselines)),
    crossModuleDrawingBaselines: JSON.parse(JSON.stringify(
      moduleId.value !== null
        ? { ...crossModuleDrawingBaselines, [moduleId.value]: drawingBaselines }
        : crossModuleDrawingBaselines,
    )),
    tuningTotals: JSON.parse(JSON.stringify(tuningTotals)),
  };
};

const buildCurrentFineTuningQuery = (): TabFineTuningRouteQuery | null => {
  const sessionId = activeSession.value?.id;
  if (!sessionId || moduleId.value === null) return null;
  const query: TabFineTuningRouteQuery = {
    module_id: moduleId.value,
    device_id: Number(initConfig.deviceId ?? moduleId.value),
    ...(moduleX.value !== null ? { x: moduleX.value } : {}),
    ...(moduleY.value !== null ? { y: moduleY.value } : {}),
    ...(initConfig.unitId ? { unit_id: Number(initConfig.unitId) } : {}),
    session: sessionId,
    from_workbench: '1',
  };
  if (!isDebugMode.value && (sharedDrawingId.value > 0 || sharedDrawingSource.value === 'builtin_mock')) {
    query.drawing_source = sharedDrawingSource.value;
    if (sharedDrawingId.value > 0) query.drawing_id = sharedDrawingId.value;
    if (drawingSimulated.value) query.drawing_simulated = '1';
    if (pointCloudViews.value.length || sharedDrawingViews.value.length) query.views_ready = '1';
  }
  return query;
};

const syncTabWorkflowFromFineTuning = (step: 1 | 2 | 3 = 3) => {
  const session = activeSession.value;
  if (!session?.id || sessionVerifyError.value || moduleId.value === null || sessionStore.authEpoch !== mountedAuthEpoch) {
    return;
  }
  const snapshot = buildSessionSnapshot();
  const query = buildCurrentFineTuningQuery();
  const existingStep2 = sessionStore.tabWorkflow?.sessionId === session.id
    ? sessionStore.tabWorkflow.step2
    : null;
  const allBaselines: Record<string, unknown> = {};
  const mergedCross = {
    ...crossModuleDrawingBaselines,
    [moduleId.value]: drawingBaselines,
  };
  for (const [mKey, perUnit] of Object.entries(mergedCross)) {
    if (!perUnit) continue;
    for (const [uKey, b] of Object.entries(perUnit)) {
      if (b) allBaselines[`${mKey}:${uKey}`] = JSON.parse(JSON.stringify(b));
    }
  }
  const hasDrawing = !isDebugMode.value && (sharedDrawingId.value > 0 || sharedDrawingSource.value === 'builtin_mock');
  const step2Patch = hasDrawing
    ? {
        selectedDrawingKey: `${sharedDrawingSource.value}:${sharedDrawingSource.value === 'builtin_mock' ? 'builtin' : sharedDrawingId.value}`,
        drawingId: sharedDrawingSource.value === 'builtin_mock' ? null : sharedDrawingId.value,
        drawingSource: sharedDrawingSource.value,
        drawingSimulated: drawingSimulated.value,
        dispatchStatus: 'dispatched' as const,
        dispatchError: '',
        pointCloudViews: (sharedDrawingViews.value.length ? sharedDrawingViews.value : pointCloudViews.value).map((v) => ({ ...v })),
        step2Baselines: Object.keys(allBaselines).length ? allBaselines : (existingStep2?.step2Baselines ?? {}),
      }
    : undefined;
  sessionStore.upsertTabWorkflow({
    sessionId: session.id,
    connectionRevision: confirmedConnectionRevision.value ?? session.connection_revision ?? null,
    bindings: sessionBindings.value,
    step,
    fineTuningQuery: query,
    ...(step2Patch ? { step2: step2Patch } : {}),
    fineTuningSnapshot: snapshot,
  }, mountedAuthEpoch);
};

let snapshotTimer: ReturnType<typeof setTimeout> | undefined;
const persistSnapshot = () => {
  const id = activeSession.value?.id;
  if (!id || !sessionStore.enabled || sessionStore.authEpoch !== mountedAuthEpoch) return;
  sessionStore.saveSnapshot(id, buildSessionSnapshot(), mountedAuthEpoch);
};

watch(buildSessionSnapshot, () => {
  if (!isPageAlive() || !activeSession.value || !sessionStore.enabled || snapshotTimer !== undefined) return;
  const watchEpoch = mountedAuthEpoch;
  snapshotTimer = setTimeout(() => {
    snapshotTimer = undefined;
    if (!isPageAlive(watchEpoch)) return;
    persistSnapshot();
  }, 500);
}, { deep: true });

const clearSessionState = () => {
  if (snapshotTimer !== undefined) clearTimeout(snapshotTimer);
  snapshotTimer = undefined;
  activeSession.value = null;
  resumedFromSession.value = false;
};

const notifySessionUnavailable = (reason: string | null) => {
  ElMessage.warning(`上次会话不可续接：${SESSION_REASON_LABELS[reason || ""] || "已失效"}，请重新握手`);
};

const restoreBindingTotals = (snapshot: any, binding: ControlSessionBinding, singleModule: boolean) => {
  const mod = parseSeg(binding.module_id);
  if (mod === null) return;
  const bindingSeg = parseSeg(binding.seg) ?? mod;
  const unitIds = (binding.unit_ids || binding.arm_ids || []).map(Number);
  for (const uid of unitIds) {
    const key = tuningTotalsKey(mod, bindingSeg, uid);
    const saved = snapshot?.tuningTotals?.[key] ?? legacyTuningTotals(snapshot, binding, uid, singleModule);
    const generation = isDebugMode.value ? 'debug' : crossModuleDrawingBaselines[mod]?.[uid]?.generation;
    if (!saved || saved.generation !== generation ||
        (saved.schemaVersion !== undefined && saved.schemaVersion !== 2) ||
        !Array.isArray(saved.origins) || saved.origins.length !== 3 ||
        !saved.origins.every((value: unknown) => value === null || typeof value === 'number' && Number.isFinite(value)) ||
        !saved.sent || typeof saved.sent !== 'object' || Array.isArray(saved.sent) ||
        !Object.values(saved.sent).every(value => typeof value === 'number' && Number.isFinite(value)) ||
        (saved.excludedBatchIds !== undefined && (!Array.isArray(saved.excludedBatchIds) ||
          !saved.excludedBatchIds.every((value: unknown) => typeof value === 'string')))) continue;
    const restored: AxisTuningTotals = JSON.parse(JSON.stringify(saved));
    if (restored.schemaVersion === undefined && Object.keys(restored.sent).length === 0) restored.schemaVersion = 2;
    tuningTotals[key] = restored;
    if (!isDebugMode.value || restored.schemaVersion !== 2) continue;
    // 快照只留每臂最近一批。有过批次时，空原点可能来自更早一次无起点的中断。
    const hasBatch = Object.values(snapshot?.armProfiles ?? {}).some((profile: any) => {
      const batch = profile?.batch;
      return Number(profile?.unitId) === uid && batch && Number(batch.module_id) === mod && Number(batch.seg) === bindingSeg;
    });
    if (hasBatch || Object.keys(restored.sent).length > 0) {
      for (let index = 0; index < 3; index++) {
        if (restored.origins[index] === null) debugOriginEvidence(tuningTotals[key], index).started = true;
      }
    }
  }
};

const restoreSessionContext = async (session: ControlSession, expectedModuleId: number | null = null) => {
  const opEpoch = mountedAuthEpoch;
  const opGeneration = configurationGeneration;
  const isRestoreCurrent = () => isPageAlive(opEpoch) && configurationGeneration === opGeneration;
  if (!isRestoreCurrent()) return false;
  const tabSnapshot = sessionStore.loadTabFineTuningSnapshot<any>(session.id);
  const storageSnapshot = sessionStore.loadSnapshot<any>(session.id);
  const snapshot = tabSnapshot ?? storageSnapshot;
  // 跨模块会话进入时，优先定位与目标模块匹配的绑定记录，不强行切到顶层最后一次绑定的模块
  const targetBinding = (expectedModuleId !== null
    ? session.bindings?.find(item => Number(item.module_id) === Number(expectedModuleId))
    : null) || session.bindings?.[0] || null;
  const resolvedSeg = parseSeg(targetBinding?.module_id ?? session.module_id);
  if (resolvedSeg === null) {
    ElMessage.error("会话缺少有效模块 SEG，请返回工作台重新绑定");
    return false;
  }
  moduleId.value = resolvedSeg;
  initConfig.deviceId = Number(targetBinding?.device_id ?? session.device_id ?? resolvedSeg);
  const rawX = targetBinding ? targetBinding.x : session.x;
  const rawY = targetBinding ? targetBinding.y : session.y;
  moduleX.value = rawX === null || rawX === undefined ? null : Number(rawX);
  moduleY.value = rawY === null || rawY === undefined ? null : Number(rawY);
  moduleDisplay.value = moduleX.value !== null && moduleY.value !== null
    ? `模块 ${moduleId.value} (${moduleX.value},${moduleY.value})`
    : `模块 ${moduleId.value}`;

  // 模式与连接版本以服务端当前配置为准，不用快照里的旧值覆盖
  await readConnectionContext();
  if (!isRestoreCurrent()) return false;
  if (!isDebugMode.value) {
    // 真实模式需要图纸列表才能重新下发；拉取失败不阻断续接，只是暂时不能下发图纸
    try {
      const drawingRes: any = await getFineTuningDrawingOptions();
      if (!isRestoreCurrent()) return false;
      const drawings = Array.isArray(drawingRes) ? drawingRes : Array.isArray(drawingRes?.data) ? drawingRes.data : [];
      drawingList.value = drawings.filter((item: any) => Number.isFinite(Number(item.drawingId)));
    } catch {
      if (!isRestoreCurrent()) return false;
      drawingList.value = [];
    }
  }
  const rawSeg = parseSeg(targetBinding ? targetBinding.seg : session.seg);
  if (rawSeg === null) {
    ElMessage.error("会话缺少有效 SEG，请返回工作台重新绑定");
    return false;
  }
  confirmedSeg.value = rawSeg;
  confirmedConnectionRevision.value = session.connection_revision ?? null;
  const targetUnitsRaw = targetBinding?.unit_ids ?? targetBinding?.arm_ids ?? session.unit_ids;
  confirmedUnitIds.value = targetUnitsRaw.map((item) => Number(item));
  const bindings: ControlSessionBinding[] = session.bindings?.length ? session.bindings : [{
    module_id: resolvedSeg, device_id: initConfig.deviceId, seg: rawSeg,
    x: moduleX.value, y: moduleY.value, unit_ids: confirmedUnitIds.value,
  }];
  for (const key of Object.keys(drawingBaselines)) delete drawingBaselines[key];
  for (const key of Object.keys(crossModuleDrawingBaselines)) delete crossModuleDrawingBaselines[key];
  for (const key of Object.keys(tuningTotals)) delete tuningTotals[key];
  for (const binding of bindings) {
    const mod = parseSeg(binding.module_id);
    if (mod === null) continue;
    const bindingSeg = parseSeg(binding.seg) ?? mod;
    const bindingUnits = (binding.unit_ids || binding.arm_ids || []).map(Number);
    const baselines = crossModuleDrawingBaselines[mod] = {} as Record<string, DrawingBaselineState>;
    for (const uid of bindingUnits) {
      const saved = snapshot?.crossModuleDrawingBaselines?.[mod]?.[uid] ??
        (mod === resolvedSeg ? snapshot?.drawingBaselines?.[uid] : undefined);
      const baseline = restoreDrawingBaseline(saved);
      if (baseline && baseline.unitId === uid && baseline.seg === bindingSeg &&
          baseline.connectionRevision === confirmedConnectionRevision.value &&
          (!snapshot?.sharedDrawingSource || snapshot.sharedDrawingSource === baseline.drawingSource) &&
          (!snapshot?.sharedDrawingId || Number(snapshot.sharedDrawingId) === baseline.drawingId)) baselines[uid] = baseline;
    }
    restoreBindingTotals(snapshot, binding, bindings.length === 1);
    if (isDebugMode.value && !snapshot && route.query.from_workbench === '1') {
      for (const uid of bindingUnits) {
        tuningTotals[tuningTotalsKey(mod, bindingSeg, uid)] = newTuningTotals('debug');
      }
    }
  }
  Object.assign(drawingBaselines, crossModuleDrawingBaselines[resolvedSeg]);

  const units = await loadModuleUnits(resolvedSeg);
  if (!isRestoreCurrent()) return false;
  const bound = units.filter((item: any) => confirmedUnitIds.value.includes(Number(item.Unit_ID)));
  armIdList.value = bound.length ? bound : units;
  if (!armIdList.value.length) {
    ElMessage.warning("会话对应的模块已没有可用机械臂，请重新握手");
    return false;
  }

  for (const key of Object.keys(armProfiles)) delete armProfiles[key];
  if (snapshot?.armProfiles) {
    for (const [key, value] of Object.entries(snapshot.armProfiles)) {
      armProfiles[key] = JSON.parse(JSON.stringify(value));
    }
  }
  sharedDrawingId.value = Number(snapshot?.sharedDrawingId || 0);
  sharedDrawingSource.value = snapshot?.sharedDrawingSource === "builtin_mock" ? "builtin_mock" : "database";
  sharedDrawingViews.value = Array.isArray(snapshot?.sharedDrawingViews)
    ? snapshot.sharedDrawingViews.map((item: any) => ({ ...item }))
    : [];

  const fallbackUnit = armIdList.value.find((item: any) => Number(item.Unit_ID) === confirmedUnitIds.value[0])
    || armIdList.value[0];
  const rowId = Number(snapshot?.selectedArmRowId || 0) || Number(fallbackUnit.id);
  const profile = armProfiles[String(rowId)];
  // 快照里的臂可能已被删除或不再属于本次绑定，必须改用仍在会话中的臂
  const profileUsable = Boolean(profile?.configured) && armIdList.value.some((unit: any) =>
    Number(unit.id) === rowId && Number(unit.Unit_ID) === Number(profile.unitId) && confirmedUnitIds.value.includes(Number(unit.Unit_ID)));
  if (profileUsable) {
    selectedArmRowId.value = rowId;
    await restoreArmProfile(profile);
    if (!isRestoreCurrent()) return false;
  } else {
    // 跨端或快照丢失：按会话绑定重建最小可用状态（图纸需重新下发，不自动继承）
    resetControlState();
    const unit = armIdList.value.find((item: any) => Number(item.id) === Number(rowId)) || fallbackUnit;
    initConfig.unitRowId = Number(unit.id);
    initConfig.unitId = Number(unit.Unit_ID);
    initConfig.drawingId = 0;
    initConfig.drawingSource = "database";
    selectedArmRowId.value = initConfig.unitRowId;
    applyAxisEncoding(initConfig.unitId);
    armList.id = initConfig.unitId;
    lastLoadedUnitRowId = initConfig.unitRowId;
    await loadSensorsForUnit(initConfig.unitRowId);
    if (!isRestoreCurrent()) return false;
    // 该臂的绑定仍在，标记为已配置但图纸为空；真实模式下必须重新下发图纸才能下发调整
    armProfiles[String(initConfig.unitRowId)] = {
      unitRowId: initConfig.unitRowId,
      unitId: initConfig.unitId,
      drawingId: 0,
      drawingSource: "database",
      drawingSimulated: false,
      configured: true,
      device: cloneDevices(),
      imu: { ...imuFeedback },
      pressureSensorId: Number(pressureSensorId.value || 0),
      feedbackMarks: Object.fromEntries(FEEDBACK_FIELDS.map((field) => [field, { ...feedbackMarks[field] }])),
      pointCloudViews: [],
      showPointCloudViews: false,
      batch: null,
      ackEvents: [],
    };
  }
  initDialogVisible.value = false;
  busy.value = Boolean(batchState.value?.target_locked);
  if (!feedbackSocket) connectFeedbackSocket();
  if (batchState.value?.target_locked) startBatchPolling();
  activeSession.value = session;
  resumedFromSession.value = true;

  // 若从工作台步骤 2 刚下发完图纸进入，继承步骤 2 的图纸上下文、三视图与跨模块基准观测状态
  if (route.query.from_workbench === '1' && !isDebugMode.value) {
    const cachedBaseline = activeDrawingBaseline.value;
    const qDrawingId = Number(route.query.drawing_id ?? (cachedBaseline?.confirmed ? cachedBaseline.drawingId : 0));
    const qDrawingSource = (route.query.drawing_source ?? (cachedBaseline?.confirmed ? cachedBaseline.drawingSource : null)) === 'builtin_mock'
      ? 'builtin_mock' : 'database';
    const isSimulatedDrawing = route.query.drawing_simulated === '1' || snapshot?.drawingSimulated === true || qDrawingSource === 'builtin_mock';
    if (isSimulatedDrawing) drawingSimulated.value = true;
    if ((qDrawingId > 0 || qDrawingSource === 'builtin_mock') && !initConfig.drawingId && initConfig.drawingSource !== 'builtin_mock') {
      sharedDrawingId.value = qDrawingSource === 'builtin_mock' ? 0 : qDrawingId;
      sharedDrawingSource.value = qDrawingSource;
      initConfig.drawingId = sharedDrawingId.value;
      initConfig.drawingSource = sharedDrawingSource.value;
      pointCloudViews.value = sharedDrawingViews.value.map(v => ({ ...v }));
      if (route.query.views_ready === '1') {
        const rev = confirmedConnectionRevision.value !== null ? `?connection_revision=${confirmedConnectionRevision.value}` : '';
        sharedDrawingViews.value = [
          { name: 'top', label: '俯视图', url: `/api/coordination/views/top${rev}` },
          { name: 'front', label: '正视图', url: `/api/coordination/views/front${rev}` },
          { name: 'side', label: '侧视图', url: `/api/coordination/views/side${rev}` },
        ];
        pointCloudViews.value = sharedDrawingViews.value.map(v => ({ ...v }));
      }
      const gen = `wb-${Date.now()}`;
      for (const uid of confirmedUnitIds.value) {
        if (!drawingBaselines[String(uid)]) {
          const b = createDrawingBaseline({
            generation: gen, unitId: uid, seg: confirmedSeg.value ?? 0,
            connectionRevision: confirmedConnectionRevision.value,
            drawingId: sharedDrawingSource.value === 'builtin_mock' ? null : sharedDrawingId.value,
            drawingSource: sharedDrawingSource.value,
          });
          if (isSimulatedDrawing) b.motionObserved = true;
          confirmDrawingBaseline(b, feedbackClock.value);
          drawingBaselines[String(uid)] = b;
        } else if (isSimulatedDrawing && !drawingBaselines[String(uid)].motionObserved && drawingBaselines[String(uid)].status === 'waiting_motion') {
          drawingBaselines[String(uid)].motionObserved = true;
          confirmDrawingBaseline(drawingBaselines[String(uid)], feedbackClock.value);
        }
      }
      saveActiveProfile(true);
    }
  }
  // 若从工作台步骤 1/2 指定了某台机械臂进入，自动聚焦到该臂（含跳过图纸调试模式）
  if (route.query.from_workbench === '1') {
    const qUnitId = Number(route.query.unit_id || 0);
    if (qUnitId > 0 && Number(initConfig.unitId) !== qUnitId) {
      const targetArm = armIdList.value.find((item: any) => Number(item.Unit_ID) === qUnitId);
      if (targetArm) {
        selectedArmRowId.value = Number(targetArm.id);
        await handleArmSwitch(Number(targetArm.id));
        if (!isRestoreCurrent()) return false;
      }
    }
  }
  if (!sessionStore.enabled && storageSnapshot?.tuningTotals) {
    // 关闭续接时，sessionStorage 账本只用于当次交接。保留快照里的基准，避免下一次把上次交接的初始零误作历史累计。
    // 同标签页内存快照由 tabWorkflow 独立维护，不写入 sessionStorage。
    delete storageSnapshot.tuningTotals;
    sessionStore.saveSnapshot(session.id, storageSnapshot, opEpoch);
  }
  syncTabWorkflowFromFineTuning(3);
  return true;
};

// 跨模块已绑定清单与切换支持（配合三步式联调工作台）
const sessionBindings = computed<ControlSessionBinding[]>(() => {
  if (activeSession.value?.bindings?.length) {
    return activeSession.value.bindings;
  }
  if (moduleId.value !== null && confirmedSeg.value !== null && confirmedUnitIds.value.length) {
    return [{
      module_id: moduleId.value,
      device_id: Number(initConfig.deviceId ?? moduleId.value),
      x: moduleX.value,
      y: moduleY.value,
      seg: confirmedSeg.value,
      unit_ids: [...confirmedUnitIds.value],
    }];
  }
  return [];
});

const goToWorkbenchStep = (step: 1 | 2) => {
  if (busy.value) return;
  explicitWorkbenchReturn = true;
  syncTabWorkflowFromFineTuning(step);
  persistSnapshot();
  router.push({
    path: '/ModuleManagement',
    query: sessionStore.enabled && activeSession.value?.id
      ? { step: String(step), session: activeSession.value.id }
      : {},
  });
};

const switchToBoundArm = async (binding: ControlSessionBinding, targetUnitId: number) => {
  if (!isPageAlive() || busy.value) return;
  const targetSeg = parseSeg(binding.module_id);
  if (targetSeg === null) {
    ElMessage.warning("目标模块 SEG 编号无效，无法切换");
    return;
  }
  if (moduleId.value !== null && targetSeg === moduleId.value) {
    const matched = armIdList.value.find((item: any) => Number(item.Unit_ID) === Number(targetUnitId));
    if (matched) await handleArmSwitch(Number(matched.id));
    return;
  }
  const opEpoch = mountedAuthEpoch;
  const targetDevice = Number(binding.device_id ?? targetSeg);
  const bindingSeg = parseSeg(binding.seg) ?? targetSeg;
  const switchGeneration = ++configurationGeneration;
  try {
    const units = await loadModuleUnits(targetSeg);
    if (!isPageAlive(opEpoch) || configurationGeneration !== switchGeneration || busy.value) return;
    const unitIds = (binding.unit_ids || binding.arm_ids || []).map(Number);
    const boundUnits = units.filter((item: any) => unitIds.includes(Number(item.Unit_ID)));
    const targetUnit = boundUnits.find((item: any) => Number(item.Unit_ID) === Number(targetUnitId));
    if (!targetUnit) {
      ElMessage.warning(`模块 ${targetSeg} 下未找到机械臂 ${targetUnitId}`);
      return;
    }

    // 模块下的所有臂都保留各自的基准，操作记录以 Unit 行 ID 保存在原有会话快照中。
    saveActiveProfile(true);
    if (moduleId.value !== null) {
      crossModuleDrawingBaselines[moduleId.value] = { ...drawingBaselines };
    }
    moduleId.value = targetSeg;
    moduleX.value = binding.x ?? null;
    moduleY.value = binding.y ?? null;
    initConfig.deviceId = targetDevice;
    moduleDisplay.value = moduleX.value !== null && moduleY.value !== null
      ? `模块 ${moduleId.value} (${moduleX.value},${moduleY.value})`
      : `模块 ${moduleId.value}`;
    confirmedSeg.value = bindingSeg;
    confirmedUnitIds.value = unitIds;
    armIdList.value = boundUnits;
    for (const key of Object.keys(drawingBaselines)) delete drawingBaselines[key];
    for (const uid of unitIds) {
      const baseline = crossModuleDrawingBaselines[targetSeg]?.[uid];
      if (baseline?.seg === confirmedSeg.value && baseline.unitId === uid &&
          baseline.connectionRevision === confirmedConnectionRevision.value) drawingBaselines[uid] = baseline;
    }
    if (!drawingBaselines[targetUnitId] && !isDebugMode.value && (sharedDrawingId.value > 0 || sharedDrawingSource.value === 'builtin_mock')) {
      const b = createDrawingBaseline({
        generation: `cm-${Date.now()}`,
        unitId: Number(targetUnit.Unit_ID),
        seg: bindingSeg,
        connectionRevision: confirmedConnectionRevision.value,
        drawingId: sharedDrawingSource.value === 'builtin_mock' ? null : sharedDrawingId.value,
        drawingSource: sharedDrawingSource.value,
      });
      if (drawingSimulated.value || sharedDrawingSource.value === 'builtin_mock') b.motionObserved = true;
      confirmDrawingBaseline(b, feedbackClock.value);
      drawingBaselines[String(targetUnit.Unit_ID)] = b;
    }

    selectedArmRowId.value = Number(targetUnit.id);
    const profile = armProfiles[String(targetUnit.id)];
    if (profile?.configured && Number(profile.unitId) === Number(targetUnit.Unit_ID)) {
      await restoreArmProfile(profile);
      if (!isPageAlive(opEpoch) || configurationGeneration !== switchGeneration) return;
    } else {
      resetControlState();
      initConfig.unitRowId = Number(targetUnit.id);
      initConfig.unitId = Number(targetUnit.Unit_ID);
      initConfig.drawingId = isDebugMode.value ? 0 : sharedDrawingId.value;
      initConfig.drawingSource = isDebugMode.value ? 'database' : sharedDrawingSource.value;
      pointCloudViews.value = sharedDrawingViews.value.map(item => ({ ...item }));
      applyAxisEncoding(initConfig.unitId);
      armList.id = initConfig.unitId;
      lastLoadedUnitRowId = initConfig.unitRowId;
      await loadSensorsForUnit(initConfig.unitRowId);
      if (!isPageAlive(opEpoch) || configurationGeneration !== switchGeneration) return;
      saveActiveProfile(true);
    }
    void loadStopHolds();
    syncTabWorkflowFromFineTuning(3);
    const previousBatch = batchState.value;
    const active = await getActiveFineTuningBatch(moduleId.value, Number(initConfig.unitId));
    if (!isPageAlive(opEpoch) || configurationGeneration !== switchGeneration || Number(initConfig.unitRowId) !== Number(targetUnit.id) ||
        previousBatch !== batchState.value) return;
    if (active?.data) applyRecoveredBatch(active.data, true);
    ElMessage.info(`已切换至 模块 ${targetSeg} · 机械臂 ${armNumber(targetUnit.Unit_ID)}`);
  } catch {
    if (!isPageAlive(opEpoch) || configurationGeneration !== switchGeneration) return;
    ElMessage.error(`切换到模块 ${targetSeg} 失败，请重试`);
  }
};

let lastResumeNotified = false;
const tryResumeSession = async (expectedModuleId: number | null, explicitSessionId?: string) => {
  lastResumeNotified = false;
  lastResumeVerifyError = false;
  const fromWorkbench = route.query.from_workbench === '1';
  const tabWf = sessionStore.tabWorkflow;
  const hasMatchingTabWorkflow = Boolean(
    tabWf?.sessionId && (!explicitSessionId || tabWf.sessionId === explicitSessionId),
  );
  // 关闭「会话保持」时，仅允许同标签页内存 tabWorkflow 触发恢复；冷刷新即使地址栏仍带 session/from_workbench 也回到初始态。
  if (!sessionStore.enabled && !hasMatchingTabWorkflow) return false;
  const resumeEpoch = mountedAuthEpoch;
  const resumeGeneration = configurationGeneration;
  const isResumeCurrent = () => isPageAlive(resumeEpoch) && resumeGeneration === configurationGeneration;
  let targetId = explicitSessionId || (hasMatchingTabWorkflow ? tabWf!.sessionId : '');
  try {
    // 没有显式会话参数且无内存工作流时（仅会话保持开启的冷刷新）：向后端查询是否存在可续接记录
    if (!targetId) {
      const state = (await getControlSession(sessionStore.ttlSeconds)).data;
      if (!isResumeCurrent()) return false;
      if (!state.session) return false;
      targetId = state.session.id;
    }
    // 有效性以服务端判定为准，并滑动有效期（从最后一次续接起算）
    const result = (await resumeControlSession(targetId, sessionStore.ttlSeconds)).data;
    if (!isResumeCurrent()) return false;
    if (!result?.valid || !result.session) {
      sessionVerifyError.value = '';
      sessionStore.clearTabWorkflow(targetId);
      sessionStore.clearSnapshot(targetId);
      if (explicitSessionId || fromWorkbench || sessionStore.enabled) {
        notifySessionUnavailable(result?.reason ?? null);
        lastResumeNotified = true;
      }
      return false;
    }
    sessionVerifyError.value = '';
    const session = result.session;
    const matchesModule = expectedModuleId === null
      || Number(session.module_id) === Number(expectedModuleId)
      || Boolean(session.bindings?.some(item => Number(item.module_id) === Number(expectedModuleId)));
    if (!matchesModule) {
      ElMessage.warning("当前会话未绑定目标模块，请返回工作台重新绑定");
      lastResumeNotified = true;
      return false;
    }
    if (!(await restoreSessionContext(session, expectedModuleId))) {
      if (!isResumeCurrent()) return false;
      lastResumeNotified = true;
      return false;
    }
    if (!isResumeCurrent()) return false;
    if (!fromWorkbench) {
      ElMessage.success("已续接上次微调会话，未重新握手");
    }
    return true;
  } catch (err: any) {
    if (!isResumeCurrent()) return false;
    console.error("[FineTuningSession] 续接会话失败：", err?.response?.data || err);
    const detail = err?.response?.data?.detail || err?.response?.data?.message || err?.message;
    // 同标签页内存在对应活跃工作流时，临时网络/5xx 故障不清空现场、不强退回 01
    if (targetId && sessionStore.tabWorkflow?.sessionId === targetId) {
      verifyExpectedModuleId = expectedModuleId;
      verifyExplicitSessionId = targetId;
      sessionVerifyError.value = typeof detail === "string" && detail
        ? `会话核对失败（${detail}），请检查网络或后端服务后重试核对`
        : "会话核对失败，请检查网络或后端服务后重试核对";
      ElMessage.error(sessionVerifyError.value);
      lastResumeNotified = true;
      lastResumeVerifyError = true;
      return false;
    }
    ElMessage.warning(typeof detail === "string" && detail
      ? `恢复绑定会话失败（${detail}），请返回工作台重新绑定`
      : "恢复机械臂绑定会话失败，请返回工作台重新绑定");
    lastResumeNotified = true;
    return false;
  }
};

const retrySessionVerification = async () => {
  if (!isPageAlive() || sessionVerifyBusy.value) return;
  const targetId = verifyExplicitSessionId || activeSession.value?.id || sessionStore.tabWorkflow?.sessionId;
  if (!targetId) {
    sessionVerifyError.value = '';
    return;
  }
  const opEpoch = mountedAuthEpoch;
  sessionVerifyBusy.value = true;
  try {
    const ok = await tryResumeSession(verifyExpectedModuleId, targetId);
    if (!isPageAlive(opEpoch)) return;
    if (!ok && !lastResumeVerifyError) {
      redirectToWorkbench();
    }
  } finally {
    if (!isComponentUnmounted) sessionVerifyBusy.value = false;
  }
};

const endSession = async () => {
  const session = activeSession.value;
  if (!isPageAlive() || !session) return;
  if (busy.value) {
    ElMessage.warning("存在执行中的调整，请处理完成后再结束会话");
    return;
  }
  const opEpoch = mountedAuthEpoch;
  try {
    await ElMessageBox.confirm(
      "结束会话将清除 MES 的本次联调与续接记录并返回绑定页，不会解绑设备、不会发送任何指令。下次进入微调需要重新握手。",
      "结束微调会话",
      { type: "warning", confirmButtonText: "结束并返回", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  if (!isPageAlive(opEpoch)) return;
  try {
    await closeControlSession(session.id);
  } catch {
    /* 拦截器已提示；仍清除本机快照，避免用失效记录误导下次续接 */
  }
  if (!isPageAlive(opEpoch)) return;
  explicitWorkbenchReturn = true;
  sessionStore.clearSnapshot(session.id);
  sessionStore.clearTabWorkflow(session.id);
  sessionVerifyError.value = '';
  clearSessionState();
  if (feedbackSocket) {
    const oldSocket = feedbackSocket;
    feedbackSocket = null;
    oldSocket.close();
  }
  ElMessage.success("已结束本次会话，已返回机械臂绑定页");
  router.push("/ModuleManagement");
};

// ========== 局部停（分级急停） ==========
// 只锁本模块或本轴；全局急停仍走侧栏长按，不复用本流程。
const stopHolds = ref<LocalStopHold[]>([]);
const stopBusy = ref(false);
const axisStopOptions = [
  { index: 0, label: '旋转' },
  { index: 1, label: '摆动' },
  { index: 2, label: '伸缩' },
];
const moduleHolds = computed(() =>
  moduleId.value === null
    ? []
    : stopHolds.value.filter((hold) => Number(hold.module_id) === moduleId.value),
);
const hasLocalStop = computed(() => moduleHolds.value.length > 0);
const localStopText = computed(() =>
  moduleHolds.value
    .map((hold) => (hold.scope === 'module' ? '整模块' : `轴 ${hold.device_id}`))
    .join('、'),
);

const loadStopHolds = async () => {
  if (!isPageAlive()) return;
  const opEpoch = mountedAuthEpoch;
  try {
    const res = await getLocalStopHolds();
    if (!isPageAlive(opEpoch)) return;
    stopHolds.value = res.data.holds ?? [];
  } catch {
    /* 读取失败已由拦截器提示；不假设“没有局部停”而放开下发 */
  }
};

const sendLocalStop = async (payload: { scope: 'module' | 'axis'; device_id?: number }) => {
  if (!isPageAlive() || stopBusy.value) return;
  if (moduleId.value === null) {
    ElMessage.warning('未进入模块会话，无法执行局部停');
    return;
  }
  const opEpoch = mountedAuthEpoch;
  stopBusy.value = true;
  try {
    const res = await requestLocalStop({
      module_id: moduleId.value,
      ...payload,
      ...(confirmedConnectionRevision.value !== null
        ? { connection_revision: confirmedConnectionRevision.value }
        : {}),
    });
    if (!isPageAlive(opEpoch)) return;
    ElMessage.warning(res.message || '局部停已记录');
    await loadStopHolds();
    if (isPageAlive(opEpoch) && batchState.value?.id) void pollBatch();
  } catch {
    if (!isPageAlive(opEpoch)) return;
    // 发送失败同样会留 MES 锁，刷新以显示真实状态
    await loadStopHolds();
  } finally {
    if (!isComponentUnmounted) stopBusy.value = false;
  }
};

const stopAxis = (index: number) => {
  const deviceId = Number(armList.device[index]?.deviceId || 0);
  if (!deviceId) {
    ElMessage.warning('当前轴号未就绪，无法单轴停');
    return;
  }
  return sendLocalStop({ scope: 'axis', device_id: deviceId });
};

const clearLocalStops = async () => {
  if (!isPageAlive() || stopBusy.value || moduleId.value === null) return;
  const opEpoch = mountedAuthEpoch;
  try {
    await ElMessageBox.confirm(
      '清除只恢复 MES 的下发能力，不会发送解除或运动指令。若设备侧仍锁存，需要按现场规程处理后再运动。',
      '清除局部停记录',
      { type: 'warning', confirmButtonText: '清除记录', cancelButtonText: '取消' },
    );
  } catch {
    return;
  }
  if (!isPageAlive(opEpoch)) return;
  stopBusy.value = true;
  try {
    const res = await clearLocalStopHolds(moduleId.value);
    if (!isPageAlive(opEpoch)) return;
    ElMessage.success(`已清除 ${res.data.cleared} 条局部停记录；未发送任何指令`);
    await loadStopHolds();
  } catch {
    /* 拦截器已提示 */
  } finally {
    if (!isComponentUnmounted) stopBusy.value = false;
  }
};


// ========== 6. 页面初始化 ==========
const connectionChanged = (event?: Event) => {
  if (!isPageAlive()) return;
  const config = (event as CustomEvent<ConnectionSettings> | undefined)?.detail;
  if (config) {
    const incomingRev = typeof config.revision === 'number' && Number.isFinite(config.revision)
      ? config.revision
      : null;
    const knownRev = confirmedConnectionRevision.value ?? drawingContextRevision.value;
    if (incomingRev !== null && knownRev !== null && incomingRev === knownRev) {
      // 同 revision 重复事件：绝不误清空当前微调现场与会话
      return;
    }
    connectionRead++;
    pressureMode.value = configuredPressureMode(config);
    finetuningPreflightEnabled.value = config.finetuning_preflight_enabled !== false;
    if (incomingRev !== null) drawingContextRevision.value = incomingRev;
  } else {
    void readConnectionContext().catch(() => {});
  }
  configurationGeneration++;
  for (const key of Object.keys(tuningTotals)) delete tuningTotals[key];
  // 服务端已因连接变更作废全部会话，本机快照与同标签页活跃状态同样不能再用
  sessionStore.clearSnapshot();
  sessionStore.clearTabWorkflow();
  sessionVerifyError.value = '';
  clearSessionState();
  // 局部停记录按环境保存，连接变更后需重新读取
  void loadStopHolds();
  initDialogVisible.value = false;
  confirmedSeg.value = null;
  confirmedConnectionRevision.value = null;
  confirmedUnitIds.value = [];
  for (const key of Object.keys(drawingBaselines)) delete drawingBaselines[key];
  for (const key of Object.keys(crossModuleDrawingBaselines)) delete crossModuleDrawingBaselines[key];
  for (const key of Object.keys(armProfiles)) delete armProfiles[key];
  Object.assign(feedbackMarks, emptyFeedbackMarks());
  feedbackConnected.value = false;
  feedbackSimulated.value = false;
  drawingSimulated.value = false;
  resetControlState(busy.value);
  clearFeedbackReconnect();
  if (feedbackSocket) {
    const oldSocket = feedbackSocket;
    feedbackSocket = null;
    oldSocket.close();
  }
  if (!busy.value) batchState.value = null;
  ElMessage.warning('连接设置已变更，请重新配置并确认机械臂');
};

onMounted(async () => {
  isComponentUnmounted = false;
  mountedAuthEpoch = sessionStore.authEpoch;
  const mountEpoch = mountedAuthEpoch;
  window.addEventListener?.('pagehide', persistSnapshot);
  window.addEventListener?.('ros-connection-changed', connectionChanged);
  feedbackTimer = setInterval(() => {
    if (!isPageAlive(mountEpoch)) {
      if (feedbackTimer !== undefined) {
        clearInterval(feedbackTimer);
        feedbackTimer = undefined;
      }
      return;
    }
    feedbackClock.value = performance.now();
    Object.values(drawingBaselines).forEach(baseline => tickDrawingBaseline(baseline, feedbackClock.value));
  }, 500);
  // 局部停记录按环境保存在后端：进入页面先读一次，随后低频刷新以反映其他窗口的操作
  void loadStopHolds();
  stopHoldTimer = setInterval(() => {
    if (!isPageAlive(mountEpoch)) {
      if (stopHoldTimer !== undefined) {
        clearInterval(stopHoldTimer);
        stopHoldTimer = undefined;
      }
      return;
    }
    void loadStopHolds();
  }, 8000);
  const qModuleId = Array.isArray(route.query.module_id) ? route.query.module_id[0] : route.query.module_id;
  const qDeviceId = route.query.device_id ?? route.query.Device_ID;
  const qX = route.query.x;
  const qY = route.query.y;
  const qSessionRaw = typeof route.query.session === 'string' ? route.query.session.trim() : '';
  const qSession = qSessionRaw || undefined;
  const qBatchId = typeof route.query.batch_id === 'string' ? route.query.batch_id.trim() : '';
  const expectedModuleId = parseSeg(qModuleId);

  // 优先恢复已绑定会话；三步工作台下不再允许未绑定直接弹出旧版 0/5 握手弹窗
  explicitWorkbenchReturn = false;
  if (await tryResumeSession(expectedModuleId, qSession)) return;
  if (!isPageAlive(mountEpoch) || lastResumeVerifyError) return;

  // 允许显式独立活动批次入口（携带 batch_id，或不带 session/from_workbench 的直接模块入口）恢复进行中/待核实批次；
  // 关闭会话保持且冷刷新带残留 session/from_workbench 的工作台地址时，不再借活动批次悄悄恢复步骤 03。
  const allowActiveBatchRecovery = Boolean(qBatchId) || (!qSession && route.query.from_workbench !== '1');
  if (allowActiveBatchRecovery && qBatchId) {
    try {
      await readConnectionContext();
      if (!isPageAlive(mountEpoch)) return;
      const batchRes = await getFineTuningBatch(qBatchId);
      if (!isPageAlive(mountEpoch)) return;
      const targetBatch = batchRes?.data;
      const targetMod = parseSeg(targetBatch?.module_id ?? expectedModuleId);
      if (targetBatch && targetMod !== null) {
        moduleId.value = targetMod;
        initConfig.deviceId = Number(qDeviceId ?? targetMod);
        moduleX.value = qX ? Number(qX) : null;
        moduleY.value = qY ? Number(qY) : null;
        moduleDisplay.value = moduleX.value !== null && moduleY.value !== null
          ? `模块 ${moduleId.value} (${moduleX.value},${moduleY.value})`
          : `模块 ${moduleId.value}`;
        const availableUnits = await loadModuleUnits(targetMod);
        if (!isPageAlive(mountEpoch)) return;
        armIdList.value = availableUnits;
        const unit = availableUnits.find((item: any) => Number(item.Unit_ID) === Number(targetBatch.unit_id));
        if (unit) {
          await restoreBatch(unit, targetBatch);
          return;
        }
      }
    } catch (err: any) {
      if (!isPageAlive(mountEpoch)) return;
      console.error("读取指定微调批次失败：", err?.response?.data || err);
    }
  }
  if (allowActiveBatchRecovery && expectedModuleId !== null) {
    moduleId.value = expectedModuleId;
    initConfig.deviceId = Number(qDeviceId ?? expectedModuleId);
    moduleX.value = qX ? Number(qX) : null;
    moduleY.value = qY ? Number(qY) : null;
    moduleDisplay.value = moduleX.value !== null && moduleY.value !== null
      ? `模块 ${moduleId.value} (${moduleX.value},${moduleY.value})`
      : `模块 ${moduleId.value}`;
    try {
      await readConnectionContext();
      if (!isPageAlive(mountEpoch)) return;
      const availableUnits = await loadModuleUnits(expectedModuleId);
      if (!isPageAlive(mountEpoch)) return;
      armIdList.value = availableUnits;
      for (const unit of availableUnits) {
        const active = await getActiveFineTuningBatch(expectedModuleId, Number(unit.Unit_ID));
        if (!isPageAlive(mountEpoch)) return;
        if (active.data && (!qBatchId || active.data.id === qBatchId)) {
          await restoreBatch(unit, active.data);
          return;
        }
      }
    } catch (err: any) {
      if (!isPageAlive(mountEpoch)) return;
      console.error("检查活动微调批次失败：", err?.response?.data || err);
    }
  }

  if (!isPageAlive(mountEpoch)) return;
  // 无有效绑定会话且无进行中批次：统一拦截回 01 逐台绑定页，彻底收口旧版 0/5 弹窗
  if (!lastResumeNotified) {
    ElMessage.warning("请先在工作台完成机械臂逐台绑定后再进入微调");
  }
  redirectToWorkbench();
});

onBeforeUnmount(() => {
  const canWriteBack = sessionStore.authEpoch === mountedAuthEpoch;
  if (snapshotTimer !== undefined) clearTimeout(snapshotTimer);
  snapshotTimer = undefined;
  if (canWriteBack && !explicitWorkbenchReturn && activeSession.value?.id && !sessionVerifyError.value) {
    syncTabWorkflowFromFineTuning(3);
  }
  if (canWriteBack) {
    persistSnapshot();
  }
  isComponentUnmounted = true;
  configurationGeneration++;
  window.removeEventListener?.('pagehide', persistSnapshot);
  window.removeEventListener?.('ros-connection-changed', connectionChanged);
  if (batchTimer !== undefined) {
    clearInterval(batchTimer);
    batchTimer = undefined;
  }
  if (feedbackTimer !== undefined) {
    clearInterval(feedbackTimer);
    feedbackTimer = undefined;
  }
  if (stopHoldTimer !== undefined) {
    clearInterval(stopHoldTimer);
    stopHoldTimer = undefined;
  }
  clearFeedbackReconnect();
  if (feedbackSocket) {
    const oldSocket = feedbackSocket;
    feedbackSocket = null;
    oldSocket.close();
  }
});
</script>


<style scoped>
.batch-controls { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin: 20px 0; }
.session-verify-alert { width: min(100%, 1240px); }
.session-verify-actions { margin-top: 8px; }
.local-stop-alert { width: min(100%, 1240px); }
.can-fault-alert { width: min(100%, 1240px); }
.can-fault-alert :deep(.el-alert__content) { width: 100%; }
.can-fault-alert p { margin: 4px 0 0; font-size: 13px; line-height: 1.6; }
.local-stop-alert :deep(.el-alert__content) { width: 100%; }
.local-stop-alert p { margin: 4px 0 10px; font-size: 13px; line-height: 1.6; }
.local-stop-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 16px 0 6px; }
.local-stop-title { color: #b91c1c; font-size: 13px; font-weight: 600; }
.local-stop-hint { color: #718096; font-size: 12px; }
.batch-controls span, .batch-progress p { color: #606266; font-size: 13px; }
.step-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 6px 0; font-size: 13px; color: #606266; }
.step-axis { min-width: 40px; font-weight: 600; color: #303133; }
.step-chain { font-variant-numeric: tabular-nums; }
.step-state { color: #909399; font-size: 12px; }
.step-outcome { padding: 0 6px; border-radius: 4px; background: #f0f9eb; color: #529b2e; font-size: 12px; }
.step-outcome.unmoved { background: #fef0f0; color: #c45656; }
.step-warning { margin-left: 8px; color: #b45309; }
.step-details { margin-top: 10px; }
.step-details p { margin: 2px 0; color: #718096; font-size: 12px; font-variant-numeric: tabular-nums; }
.batch-progress { padding: 16px; border: 1px solid #e4e7ed; border-radius: 8px; }
.ack-card { width: min(100%, 1240px); }
.ack-raw { white-space: pre-wrap; overflow-wrap: anywhere; }
.ack-card :deep(.el-collapse-item__header) { height: auto; min-height: 48px; line-height: 1.6; padding: 8px 0; }
.imu-item small { display: block; margin-top: 6px; color: #718096; font-size: 11px; }
.el-card__header{
  display: flex;
  justify-content: space-between;
}
.input-box {
  display: grid;
  grid-template-columns: 148px 150px;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.input-box :deep(.el-input-number) {
  width: min(150px, 100%);
}
.fine-tuning-container {
  overflow: auto;
  background:
    radial-gradient(circle at 88% 8%, rgba(37, 99, 235, 0.08), transparent 30%),
    #eef3f8;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 14px;
}

.back-button {
  font-size: 14px;
}

.header-right {
  display: flex;
  justify-content: end;
  gap: 10px;
}

/* ========== 卡片样式 ========== */
.arm-list {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  margin-top: 24px;
  gap: 16px;
}

.main-control-card {
  width: min(100%, 1240px);
  border-radius: 16px;
  border: 1px solid #dce6f0;
  box-shadow: 0 16px 36px rgba(15, 39, 67, 0.08) !important;
}

.runtime-toolbar {
  width: min(100%, 1240px);
  box-sizing: border-box;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  padding: 14px 16px;
  border: 1px solid #d9e4ef;
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.82);
  box-shadow: 0 8px 24px rgba(15, 39, 67, 0.06);
}

.runtime-context,
.runtime-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.runtime-context {
  color: #526274;
  font-size: 13px;
}

.runtime-context strong {
  color: #102a43;
  font-size: 15px;
}

.context-kicker {
  color: #718096;
  font-size: 11px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.context-divider {
  width: 1px;
  height: 18px;
  background: #d7e0e9;
}

.active-arm-chip {
  padding: 5px 10px;
  border: 1px solid #b8e3d6;
  border-radius: 999px;
  background: #ecfdf5;
  color: #087f5b;
  font-weight: 600;
}

.arm-switcher {
  width: 190px;
}

.pointcloud-card {
  width: min(100%, 1240px);
  border-radius: 12px;
  border: none;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.05) !important;
}

.pointcloud-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.pointcloud-view {
  min-width: 0;
}

.pointcloud-title {
  color: #606266;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}

.pointcloud-image {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 10;
  object-fit: contain;
  border: 1px solid #e4e7ed;
  border-radius: 6px;
  background: #f5f7fa;
}

@media (max-width: 900px) {
  .pointcloud-grid {
    grid-template-columns: 1fr;
  }
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.save-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.control-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  min-width: 0;
}

.control-caption {
  padding-left: 12px;
  border-left: 1px solid #d9e4ef;
  color: #718096;
  font-size: 12px;
  white-space: nowrap;
}

.header-text {
  font-weight: bold;
  font-size: 16px;
  color: #303133;
}

.config-form :deep(.el-form-item__label) {
  color: #425466;
  font-weight: 650;
}

.dialog-intro {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 20px;
  padding: 14px 16px;
  border: 1px solid #cfe4f5;
  border-radius: 12px;
  background: #f2f8fc;
}

.dialog-intro-icon {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border-radius: 9px;
  background: #0f5b78;
  color: #fff;
  font-size: 18px;
}

.dialog-intro strong {
  color: #153b50;
  font-size: 15px;
}

.dialog-intro p {
  margin: 4px 0 0;
  color: #6a7d8d;
  font-size: 12px;
  line-height: 1.5;
}

.dialog-arm-picker {
  width: 100%;
  padding: 12px;
  border: 1px solid #e1e8ef;
  border-radius: 12px;
  background: #f8fafc;
}

.redraw-scope-box {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.redraw-scope-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 13px;
  color: #334155;
}

.redraw-scope-row strong {
  color: #0f172a;
  font-weight: 600;
}

.dialog-field-meta {
  display: flex;
  justify-content: space-between;
  margin-bottom: 10px;
  color: #788797;
  font-size: 12px;
}

.dialog-field-meta b {
  color: #0f5b78;
}

.dialog-arm-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.dialog-arm-card {
  width: 100%;
  margin: 0 !important;
}

.dialog-arm-card :deep(.el-checkbox-button__inner) {
  display: flex;
  min-height: 60px;
  box-sizing: border-box;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid #d7e1ea !important;
  border-radius: 9px !important;
  background: #fff;
  box-shadow: none !important;
  color: #425466;
  text-align: left;
}

.dialog-arm-card.is-checked :deep(.el-checkbox-button__inner) {
  border-color: #168aad !important;
  background: #e8f7fb;
  color: #0f5b78;
}

.dialog-arm-card small {
  margin-top: 3px;
  color: #8a9aab;
  font-size: 10px;
}

@media (max-width: 700px) {
  .dialog-arm-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.control-grid {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 10px 20px;
}

.control-item {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.label-box {
  display: grid;
  grid-template-columns: 310px 110px minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  min-height: 40px;
}

.label-title {
  font-weight: 500;
  color: #606266;
  font-size: 14px;
  white-space: nowrap;
}

.axis-target-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.real-time-tag {
  font-size: 13px;
  color: #64748b;
  background: #f4f4f5;
  padding: 4px 10px;
  border-radius: 4px;
  box-sizing: border-box;
  min-width: 0;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

@media (max-width: 1100px) {
  .label-box {
    grid-template-columns: 110px minmax(0, 1fr);
    row-gap: 10px;
  }

  .input-box {
    grid-column: 1 / -1;
  }
}

@media (max-width: 480px) {
  .control-grid {
    padding-inline: 0;
  }

  .input-box {
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
  }

  .label-title {
    white-space: normal;
  }
}

.input-wrapper {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* 陀螺仪反馈面板 */
.imu-panel {
  margin-top: 34px;
  border: 1px solid var(--mes-border-light);
  border-radius: var(--mes-radius);
  padding: 18px 20px;
  background: #f8fafc;
}

.imu-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-top: 12px;
}

.imu-item {
  min-width: 0;
  border-radius: 6px;
  background: #fff;
  border: 1px solid #ebeef5;
  padding: 10px 8px;
  text-align: center;
}

.imu-label {
  display: block;
  color: #909399;
  font-size: 12px;
  margin-bottom: 6px;
}

.imu-value {
  display: block;
  color: #303133;
  font-size: 15px;
  font-weight: 600;
}

@media (max-width: 900px) {
  .imu-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .card-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .control-caption {
    padding-left: 0;
    border-left: 0;
  }

  .runtime-actions,
  .runtime-actions .arm-switcher,
  .runtime-actions .el-button {
    width: 100%;
  }
}

.sensor-panel {
  margin-top: 40px;
  background: linear-gradient(135deg, var(--mes-aside-bg-1), var(--mes-aside-bg-2));
  border-radius: var(--mes-radius);
  padding: 20px;
  color: #fff;
  text-align: center;
}

.sensor-title {
  font-size: 13px;
  color: #a8abb2;
  margin-bottom: 12px;
}

.sensor-value-box {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
}

.value-text {
  font-size: 14px;
  letter-spacing: 1px;
}

.batch-bar {
  margin-top: 30px;
  display: flex;
  gap: 16px;
  justify-content: center;
}

/* ============ 三步工作台头部 & 跨模块切换 & 三列精密微调卡片 ============ */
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
  padding: 5px 12px;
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
  opacity: 0.55;
}

.wb-step.is-done {
  color: #15803d;
  background: #ecfdf5;
}
.wb-step.is-done:hover:not(:disabled) {
  background: #dcfce7;
}

.wb-step.is-active {
  color: #ffffff;
  background: linear-gradient(135deg, var(--mes-primary-light), var(--mes-primary-dark));
  cursor: default;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.28);
}

.wb-step-num {
  font-size: 11px;
  font-weight: 700;
  opacity: 0.85;
}

.wb-step-line {
  width: 18px;
  height: 2px;
  border-radius: 2px;
  background: var(--mes-border);
}

.seg-chip {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 7px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 600;
  background: #eff6ff;
  color: var(--mes-primary);
  border: 1px solid #bfdbfe;
}

.cross-module-bar {
  width: min(100%, 1240px);
  box-sizing: border-box;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: 12px 16px;
  background: #ffffff;
  border: 1px solid var(--mes-border);
  border-radius: var(--mes-radius);
  box-shadow: var(--mes-shadow-card);
}

.cross-module-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--mes-text-sub);
  white-space: nowrap;
}

.cross-module-groups {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.cross-module-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid var(--mes-border-light);
}

.cm-module-tag {
  font-size: 12px;
  font-weight: 600;
  color: var(--mes-text-main);
  padding-right: 4px;
}

.cm-arm-pill {
  padding: 4px 10px;
  border-radius: 7px;
  border: 1px solid var(--mes-border);
  background: #ffffff;
  color: var(--mes-text-main);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.18s ease;
  font-family: inherit;
}

.cm-arm-pill:hover:not(:disabled) {
  border-color: var(--mes-primary-light);
  color: var(--mes-primary);
}

.cm-arm-pill.active {
  background: var(--mes-primary);
  border-color: var(--mes-primary);
  color: #ffffff;
  box-shadow: 0 2px 6px rgba(37, 99, 235, 0.28);
}

.axes-precision-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  margin-top: 14px;
}

.axes-precision-grid .control-grid {
  margin: 0;
  padding: 0;
  min-width: 0;
}

.axes-precision-grid .axis-card {
  height: 100%;
  min-width: 0;
  padding: 16px;
  border-radius: var(--mes-radius);
  background: #f8fafc;
  border: 1px solid var(--mes-border);
  box-sizing: border-box;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.axes-precision-grid .axis-card .label-box {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
  min-height: 0;
}

.axes-precision-grid .axis-card .input-box {
  display: block;
  width: 100%;
}

.axes-precision-grid .axis-card .input-box :deep(.el-input-number) {
  width: 100%;
}

.axes-precision-grid .axis-card .label-title {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 700;
  color: var(--mes-text-title);
}

.axes-precision-grid .axis-card:hover {
  border-color: #93c5fd;
  box-shadow: 0 4px 14px rgba(37, 99, 235, 0.08);
}

.axis-card-top {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.axis-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 22px;
  border-radius: 6px;
  background: #dbeafe;
  color: var(--mes-primary-dark);
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}

.axis-feedback-chip {
  margin-left: auto;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
  background: #ffffff;
  border: 1px solid var(--mes-border);
  color: var(--mes-text-sub);
  white-space: nowrap;
  flex-shrink: 0;
}

.axis-live-readout {
  padding: 9px 12px;
  border-radius: 8px;
  background: #ffffff;
  border: 1px solid var(--mes-border-light);
}

.axis-live-readout .live-label {
  display: block;
  font-size: 13px;
  font-weight: 700;
  color: var(--mes-text-title);
  font-variant-numeric: tabular-nums;
}

.axis-input-full {
  width: 100% !important;
}

.axis-metrics-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.axis-metrics-box .axis-target-summary {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.axis-metrics-box .real-time-tag {
  font-size: 12px;
  color: var(--mes-text-sub);
  background: #ffffff;
  border: 1px solid var(--mes-border-light);
  padding: 5px 10px;
  border-radius: 7px;
  font-variant-numeric: tabular-nums;
}

.axis-metrics-box .real-time-tag.is-target {
  color: var(--mes-primary-dark);
  background: #eff6ff;
  border-color: #bfdbfe;
  font-weight: 600;
}

.step-line-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid var(--mes-border-light);
}

.step-live-progress {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 4px;
}

.step-live-progress :deep(.el-progress-bar__inner) {
  transition: width 120ms ease-out;
}

@media (prefers-reduced-motion: reduce) {
  .step-live-progress :deep(.el-progress-bar__inner) {
    transition: none;
    animation: none;
  }
}

.step-progress-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.phase-pill {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.phase-pill.is-waiting_start,
.phase-pill.is-uncertain {
  background: #fef3c7;
  color: #b45309;
}

.phase-pill.is-moving {
  background: #dbeafe;
  color: #1d4ed8;
}

.progress-text {
  color: var(--mes-text-title);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.progress-elapsed {
  margin-left: auto;
  color: var(--mes-text-sub);
  font-variant-numeric: tabular-nums;
}

.batch-action-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.batch-hint-note {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--mes-text-sub);
}

.telemetry-row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(240px, 1fr);
  gap: 14px;
  margin-top: 16px;
  align-items: stretch;
}

.telemetry-row .imu-panel,
.telemetry-row .sensor-panel {
  margin-top: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.telemetry-row .sensor-panel .sensor-value-box {
  flex-direction: column;
  gap: 8px;
}

.telemetry-row .sensor-panel .sensor-value-box small {
  padding: 2px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  color: #cbd5e1;
  font-size: 12px;
}

.telemetry-row .sensor-panel .pressure-example small {
  color: #fde68a;
  background: rgba(217, 119, 6, 0.2);
}

.pressure-readout {
  font-size: 28px;
  line-height: 1.2;
  font-weight: 700;
  color: #ffffff;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1120px) {
  .axes-precision-grid {
    grid-template-columns: 1fr;
  }

  .telemetry-row {
    grid-template-columns: 1fr;
  }
}
</style>





