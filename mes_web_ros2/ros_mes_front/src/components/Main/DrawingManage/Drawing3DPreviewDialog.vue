<template>
  <el-dialog v-model="isOpen" class="drawing-preview" append-to-body destroy-on-close
    width="96%" top="3vh" :fullscreen="isFullscreen" :close-on-click-modal="false"
    @opened="loadPreview" @close="dispose" @closed="emit('closed')">
    <template #header="{ titleId }">
      <div class="preview-header">
        <el-icon color="#2563eb" size="21"><Box /></el-icon>
        <strong :id="titleId">图纸 3D 预览</strong>
        <span class="drawing-name" :title="displayDrawingName">{{ displayDrawingName }}</span>
        <span class="offline"><el-icon><WarningFilled /></el-icon>离线仿真预览 · 仅用于查看图纸与逆解姿态，不控制真实设备</span>
        <el-button text :icon="FullScreen" :title="isFullscreen ? '退出全屏' : '全屏'" @click="isFullscreen = !isFullscreen" />
      </div>
    </template>
    <div v-if="error" class="preview-message" role="alert">
      <el-icon size="32"><WarningFilled /></el-icon><span>{{ error }}</span>
      <el-button @click="loadPreview">重新加载</el-button>
    </div>
    <div v-else-if="!preview" class="preview-message" v-loading="true" element-loading-text="正在计算离线姿态并加载模型…" />
    <template v-else>
      <div class="preview-layout">
        <aside class="tools">
          <section>
            <h3>场景图层</h3>
            <label v-for="(name, key) in layerNames" :key="key" class="toggle">
              <span><i :class="key" />{{ name }}</span>
              <el-switch v-model="layers[key]" size="small" :aria-label="name" />
            </label>
          </section>
          <section>
            <h3>显示样式</h3>
            <label class="toggle">机械臂线框<el-switch v-model="isWireframe" size="small" aria-label="机械臂线框" /></label>
            <div class="toggle">点云大小<span>{{ size }} px</span></div>
            <el-slider v-model="size" :min="1" :max="7" :step="0.5" size="small" aria-label="点云大小" />
          </section>
          <section>
            <h3>相机视角</h3>
            <div class="view-buttons">
              <el-button v-for="(name, view) in views" :key="view" size="small" @click="setView(view)">{{ name }}</el-button>
              <el-button size="small" :type="isRotating ? 'primary' : 'default'" @click="toggleRotation">
                {{ isRotating ? '停止旋转' : '自动旋转' }}
              </el-button>
            </div>
          </section>
          <section>
            <h3>人工增加模块</h3>
            <form @submit.prevent="addModule">
              <div class="coords">
                <label>列 X<input v-model="gridX" aria-label="列 X" inputmode="numeric" placeholder="1–8" /></label>
                <label>行 Y<input v-model="gridY" aria-label="行 Y" inputmode="numeric" placeholder="1–8" /></label>
              </div>
              <el-button type="primary" plain :icon="Plus" native-type="submit" size="small">添加模块</el-button>
            </form>
            <p :class="{ invalid: isInvalid }" aria-live="polite">{{ notice || '逻辑网格坐标（非硬件 SEG），仅本次预览有效' }}</p>
          </section>
        </aside>

        <main class="viewport">
          <div ref="host" class="scene" aria-label="可旋转、缩放的三维图纸" />
          <div class="viewport-heading">
            <span>{{ viewLabel }}</span>
            <span v-if="isRotating">自动旋转中</span>
          </div>
          <div v-if="layers.cloud" class="height-key">
            <span>高度 Z (cm)</span><i />
            <div><span>{{ preview.bbox.min[2].toFixed(1) }}</span><span>{{ mid.toFixed(1) }}</span><span>{{ preview.bbox.max[2].toFixed(1) }}</span></div>
          </div>
          <div class="gesture">拖动旋转　·　滚轮缩放　·　右键平移</div>
        </main>

        <aside ref="inspector" class="inspector">
          <section>
            <h3>选点与逆解 <small>{{ reachable }} / {{ arms.length }} 可达</small></h3>
            <div class="scroll">
              <table>
                <thead><tr><th>机械臂</th><th>状态</th><th>j1 (°)</th><th>j2 (°)</th><th>j3 (mm)</th></tr></thead>
                <tbody v-for="group in groups" :key="group.module_id" :data-module="group.module_id">
                  <tr><td colspan="5" class="module">
                    <button @click="focus(group)" :title="`聚焦 ${group.label}（逻辑网格坐标，非硬件 SEG 0~14）`">
                      {{ group.label }}<span>聚焦 <el-icon><Aim /></el-icon></span>
                    </button>
                  </td></tr>
                  <tr v-for="arm in group.arms" :key="armKey(arm)" :title="armTooltip(arm)">
                    <td>机械臂 {{ arm.arm_index }}</td>
                    <td><span :class="['status', arm.strategy]">{{ statusNames[arm.strategy] }}</span></td>
                    <td v-for="axis in axes" :key="axis.key">{{ arm[axis.key] !== null && arm[axis.key] !== undefined ? arm[axis.key]!.toFixed(2) : '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
          <section>
            <h3>关节仿真 <small>仅调整模型</small></h3>
            <div class="scroll">
              <table class="simulation">
                <thead><tr><th>机械臂</th><th v-for="axis in axes" :key="axis.key">{{ axis.name }}</th></tr></thead>
                <tbody v-for="group in groups" :key="group.module_id" :data-module="group.module_id">
                  <tr><td colspan="4" class="module">
                    <button @click="focus(group)" :title="`聚焦 ${group.label}（逻辑网格坐标，非硬件 SEG 0~14）`">{{ group.label }}<span>聚焦 <el-icon><Aim /></el-icon></span></button>
                  </td></tr>
                  <tr v-for="arm in group.arms" :key="armKey(arm)" :title="armTooltip(arm)">
                    <td>机械臂 {{ arm.arm_index }}</td>
                    <td v-for="axis in axes" :key="axis.key">
                      <input type="number" step="0.01" :min="axis.min" :max="axis.max"
                        :aria-label="armKey(arm) + ' ' + axis.name" :disabled="isZeroing"
                        :value="poses[armKey(arm)]?.[axis.key] ?? 0" @change="adjust($event, arm, axis)" @keydown.enter="blurInput" />
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="pose-buttons">
              <el-button plain type="primary" size="small" @click="restore">恢复逆解姿态</el-button>
              <el-button size="small" :disabled="isZeroing" @click="zero">平滑归零</el-button>
            </div>
          </section>
        </aside>
      </div>
      <footer>
        <span>工件 <b>{{ dimensions }}</b> cm</span>
        <span>总点数 <b>{{ preview.point_count_total.toLocaleString() }}</b>　渲染 <b>{{ preview.point_count_rendered.toLocaleString() }}</b>
          <em v-if="preview.point_count_rendered < preview.point_count_total">已抽稀</em></span>
        <span><b>{{ modules.length }}</b> 逻辑格 · <b>{{ arms.length }}</b> 臂（臂 1~5 对应 ROS2 21~25，格号非 SEG 0~14）</span>
        <span v-if="spec">零位 {{ spec.arm_tip_zero_cm }} cm　摆动 -{{ spec.swing_max_deg }} ~ {{ spec.swing_max_deg }}°　行程 {{ spec.telescopic_min_mm }} ~ {{ spec.telescopic_max_mm }} mm</span>
      </footer>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue';
import { Aim, Box, FullScreen, Plus, WarningFilled } from '@element-plus/icons-vue';
import type { DrawingPreview3D, DrawingPreviewModuleItem } from '@/api/types';
import { getDrawingPreview3DApi } from '@/api/rosApi';
import {
  armKey,
  armTooltip,
  buildManualModule,
  formatPreviewError,
  groupArmsByModule,
  initialPose,
  isPreviewRequestCanceled,
  validatePreviewResponse,
  type Pose,
  type PreviewArm,
} from './drawingPreviewHelper';
import { loadArmAsset } from './drawingPreviewArm';
import { createPreviewScene, middleHeight, type Layers, type View } from './drawingPreviewScene';

const props = defineProps<{ drawingId: number; drawingName: string }>();
const emit = defineEmits<{ closed: [] }>();
const isOpen = ref(true), isFullscreen = ref(false), error = ref('');
const preview = shallowRef<DrawingPreview3D>();
const displayDrawingName = computed(() => props.drawingName || preview.value?.drawing_name || `图纸 #${props.drawingId}`);
const mid = computed(() => (preview.value ? middleHeight(preview.value) : 0));
const modules = shallowRef<DrawingPreviewModuleItem[]>([]);
const arms = shallowRef<PreviewArm[]>([]);
const groups = computed(() => groupArmsByModule(arms.value, modules.value));
const reachable = computed(() => arms.value.filter(a => a.is_reachable).length);
const spec = computed(() => preview.value?.module_spec);
const dimensions = computed(() => {
  if (!preview.value) return '0.00 × 0.00 × 0.00';
  const box = preview.value.bbox;
  return box.max.map((n, i) => (n - box.min[i]).toFixed(2)).join(' × ');
});
const statusNames = { no_material: '无料', normal: '可达', unreachable: '不可达', manual: '人工' };
const layerNames = { arms: '机械臂', trays: '模块托盘', bands: '责任分带', cloud: '工件点云', targets: '托举点', labels: '编号' };
const layers = reactive<Layers>({ arms: true, trays: true, bands: true, cloud: true, targets: true, labels: true });
const isWireframe = ref(false), size = ref(3), isRotating = ref(false);
const views = { overview: '全景', top: '俯视', side: '侧视' };
const viewLabel = ref('全景');
const host = ref<HTMLDivElement>();
const inspector = ref<HTMLElement>();
let scene: ReturnType<typeof createPreviewScene> | undefined;
let loadController: AbortController | undefined;
const poses = reactive<Record<string, Pose>>({});
const isZeroing = ref(false);
let animation = 0, revision = 0;
const gridX = ref('2'), gridY = ref('1'), notice = ref(''), isInvalid = ref(false);
type Axis = { key: keyof Pose; name: string; min: number; max: number };
const axes = computed<Axis[]>(() => {
  const s = spec.value;
  const swingMax = s?.swing_max_deg ?? 20;
  return [
    { key: 'j1_deg', name: '旋转 (°)', min: -180, max: 180 },
    { key: 'j2_deg', name: '摆动 (°)', min: -swingMax, max: swingMax },
    { key: 'j3_mm', name: '伸缩 (mm)', min: s?.telescopic_min_mm ?? -20, max: s?.telescopic_max_mm ?? 20 },
  ];
});

function updateStyle() {
  scene?.setStyle(layers, isWireframe.value, size.value);
}
watch([layers, isWireframe, size], updateStyle);

function dispose() {
  revision++;
  loadController?.abort();
  loadController = undefined;
  cancelAnimationFrame(animation);
  isZeroing.value = false;
  isRotating.value = false;
  scene?.dispose();
  scene = undefined;
}
onBeforeUnmount(dispose);

watch(() => props.drawingId, () => {
  if (isOpen.value) loadPreview();
});

async function loadPreview() {
  // 切换图纸或重新加载前立即停止自动旋转并释放旧场景与在途请求，防止遗留旧渲染循环。
  dispose();
  const controller = new AbortController();
  loadController = controller;
  const current = ++revision;
  error.value = '';
  preview.value = undefined;
  notice.value = '';
  try {
    const [response, asset] = await Promise.all([
      getDrawingPreview3DApi(props.drawingId, { signal: controller.signal }),
      loadArmAsset(),
    ]);
    if (current !== revision || controller.signal.aborted) return;
    const data = validatePreviewResponse(response, props.drawingId);
    modules.value = data.modules;
    arms.value = data.arms;
    for (const key of Object.keys(poses)) delete poses[key];
    for (const arm of data.arms) poses[armKey(arm)] = initialPose(arm);
    preview.value = data;
    await nextTick();
    if (current !== revision || controller.signal.aborted || !host.value) return;
    scene = createPreviewScene(host.value, data, asset, mid.value, () => {
      dispose();
      error.value = '浏览器已释放 WebGL 上下文，请重新加载';
    });
    updateStyle();
    viewLabel.value = '全景';
    // 少量离群点可能使主体在全景中只占几个像素。保留全部点，打开时优先展示主体模块。
    const main = data.modules.find(m => m.point_count > 0.95 * data.point_count_total);
    const mainGroup = main && data.modules.length > 1
      ? groups.value.find(g => g.module_id === main.module_id)
      : undefined;
    if (mainGroup) focus(mainGroup);
  } catch (err: unknown) {
    if (controller.signal.aborted || isPreviewRequestCanceled(err) || current !== revision) return;
    dispose();
    error.value = formatPreviewError(err);
  } finally {
    if (loadController === controller) loadController = undefined;
  }
}

function stopRotation() {
  isRotating.value = false;
  scene?.rotate(false);
}
function setView(view: View) {
  stopRotation();
  viewLabel.value = views[view];
  scene?.fit(view);
}
function focus(group: DrawingPreviewModuleItem & { label: string }) {
  stopRotation();
  viewLabel.value = group.label;
  scene?.focus(group);
  inspector.value?.querySelectorAll<HTMLElement>(`tbody[data-module="${group.module_id}"]`).forEach(section => {
    const scroll = section.closest<HTMLElement>('.scroll');
    const headerHeight = section.closest('table')?.tHead?.offsetHeight ?? 0;
    if (!scroll) return;
    // 最后一组较短时也能从组标题开始阅读，避免只露出上一组的几条同名臂。
    const rest = scroll.clientHeight - headerHeight - section.offsetHeight;
    scroll.style.paddingBottom = !section.nextElementSibling && rest > 0 ? rest + 'px' : '';
    scroll.scrollTop += section.getBoundingClientRect().top - scroll.getBoundingClientRect().top - headerHeight;
  });
}
function toggleRotation() {
  isRotating.value = !isRotating.value;
  scene?.rotate(isRotating.value);
}

function addModule() {
  if (!spec.value || !scene) return;
  try {
    const addition = buildManualModule(gridX.value, gridY.value, modules.value, spec.value);
    scene.addModule(addition.module, addition.arms);
    for (const arm of addition.arms) poses[armKey(arm)] = initialPose(arm);
    modules.value = [...modules.value, addition.module];
    arms.value = [...arms.value, ...addition.arms];
    isInvalid.value = false;
    notice.value = `已添加逻辑格 ${addition.module.module_id}，可点全景或聚焦查看`;
  } catch (err) {
    isInvalid.value = true;
    notice.value = (err as Error).message;
  }
}

function blurInput(event: Event) {
  (event.target as HTMLInputElement).blur();
}
function adjust(event: Event, arm: PreviewArm, axis: Axis) {
  const input = event.target as HTMLInputElement;
  const key = armKey(arm);
  const value = input.valueAsNumber;
  if (Number.isFinite(value) && poses[key]) {
    poses[key][axis.key] = Number(Math.max(axis.min, Math.min(value, axis.max)).toFixed(2));
    scene?.updatePose(key, poses[key]);
  }
  input.value = String(poses[key]?.[axis.key] ?? 0);
}
function restore() {
  cancelAnimationFrame(animation);
  isZeroing.value = false;
  for (const arm of arms.value) {
    const key = armKey(arm);
    poses[key] = initialPose(arm);
    scene?.updatePose(key, poses[key]);
  }
}
function zero() {
  const start = performance.now();
  const from = arms.value.map(arm => ({ key: armKey(arm), pose: { ...(poses[armKey(arm)] ?? initialPose(arm)) } }));
  isZeroing.value = true;
  function step(now: number) {
    const t = Math.min(1, Math.max(0, now - start) / 600);
    const factor = 1 - t * t * (3 - 2 * t);
    for (const { key, pose } of from) {
      if (!poses[key]) continue;
      for (const { key: axis } of axes.value) poses[key][axis] = Number((pose[axis] * factor).toFixed(2));
      scene?.updatePose(key, poses[key]);
    }
    if (t < 1) animation = requestAnimationFrame(step);
    else isZeroing.value = false;
  }
  animation = requestAnimationFrame(step);
}
</script>

<style src="./drawingPreview.css"></style>
