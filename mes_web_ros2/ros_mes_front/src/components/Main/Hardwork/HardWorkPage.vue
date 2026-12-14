<template>
  <div class="hardwork-page mes-page">
    <div class="mes-page-header">
      <div>
        <h2 class="mes-page-title">设备信息管理</h2>
        <p class="mes-page-sub">型号 → 模块 → 机械臂 → 传感器 四层设备树维护</p>
      </div>
    </div>
    <el-alert v-if="configError" type="error" :closable="false" show-icon>
      <template #title>
        设备配置加载失败，暂时无法新增机械臂、传感器或编辑传感器。
        <el-button link type="primary" :loading="configLoading" @click="loadDeviceConfig">重试</el-button>
      </template>
    </el-alert>
    <div class="page-body">
      <div class="tree-panel">
        <div class="tree-header">
          <span class="tree-title">设备树</span>
          <el-button type="primary" size="small" @click="handleAddModel">新增型号</el-button>
        </div>
        <el-input
          v-model="filterText"
          placeholder="搜索设备..."
          size="small"
          clearable
          class="tree-filter"
        />
        <el-tree
          ref="treeRef"
          :data="treeData"
          :props="treeProps"
          :filter-node-method="filterNode"
          :highlight-current="true"
          :expand-on-click-node="true"
          node-key="id"
          @node-click="handleNodeClick"
          :default-expanded-keys="expandedKeys"
        >
          <template #default="{ node, data }">
            <span class="tree-node-row">
              <span class="tree-type-pill" :class="`is-${data.type}`">
                {{ data.type === 'model' ? '型号' : data.type === 'device' ? '模块' : data.type === 'unit' ? '臂' : '传感' }}
              </span>
              <span class="tree-node-label">{{ node.label }}</span>
            </span>
          </template>
        </el-tree>
      </div>
      <div class="form-panel">
        <div v-if="!selectedNode" class="placeholder">
          <el-empty description="请从左侧设备树中选择一个型号、模块、机械臂或传感器节点" :image-size="72" />
        </div>
        <div v-else class="detail-form">
          <div class="form-header">
            <span class="form-title">
              <template v-if="selectedNode.type === 'model'">型号详情</template>
              <template v-else-if="selectedNode.type === 'device'">模块详情</template>
              <template v-else-if="selectedNode.type === 'unit'">机械臂详情</template>
              <template v-else>传感器详情</template>
            </span>
            <div class="form-actions">
              <el-button v-if="!isEditing" type="primary" size="small" @click="startEdit">编辑</el-button>
              <el-button v-if="isEditing" type="primary" size="small" @click="saveEdit">保存</el-button>
              <el-button v-if="isEditing" size="small" @click="cancelEdit">取消</el-button>
              <el-button
                v-if="selectedNode.type === 'model'"
                size="small"
                @click="showAddDialog('device')"
              >新增模块</el-button>
              <el-button
                v-if="selectedNode.type === 'device'"
                size="small"
                @click="showAddDialog('unit')"
              >新增机械臂</el-button>
              <el-button
                v-if="selectedNode.type === 'unit'"
                size="small"
                @click="showAddDialog('sensor')"
              >新增传感器</el-button>
              <el-button
                size="small"
                type="danger"
                plain
                @click="confirmDelete"
              >删除</el-button>
            </div>
          </div>
          <el-form
            :model="formData"
            label-width="105px"
            size="small"
            class="detail-el-form"
          >
            <template v-if="selectedNode.type === 'model'">
              <el-form-item label="型号ID">
                <el-input :model-value="formData.Model_ID" disabled />
              </el-form-item>
              <el-form-item label="型号名称">
                <el-input v-model="formData.Modelname" :disabled="!isEditing" />
              </el-form-item>
              <el-form-item label="型号描述">
                <el-input v-model="formData.Modeldescripte" :disabled="!isEditing" type="textarea" :rows="3" />
              </el-form-item>
              <el-form-item label="创建人">
                <el-input :model-value="formData.creater_id" disabled />
              </el-form-item>
              <el-form-item label="创建时间">
                <el-input :model-value="formData.Createtime" disabled />
              </el-form-item>
              <el-form-item label="备注">
                <el-input v-model="formData.Notes" :disabled="!isEditing" type="textarea" :rows="2" />
              </el-form-item>
            </template>
            <template v-else-if="selectedNode.type === 'device'">
              <el-form-item label="模块ID (SEG)">
                <el-input :model-value="formData.Module_ID ?? formData.Device_ID" disabled />
              </el-form-item>
              <el-form-item label="所属型号">
                <el-select v-model="formData.Model_ID" :disabled="!isEditing" style="width:100%">
                  <el-option
                    v-for="m in modelOptions"
                    :key="m.Model_ID"
                    :label="m.Modelname"
                    :value="m.Model_ID"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="模块坐标">
                <div style="display:flex;gap:8px;align-items:center">
                  <span>(</span>
                  <el-input-number v-model="formData.deviceCoordX" :disabled="!isEditing" :min="1" :max="15" controls-position="right" style="width:120px" />
                  <span>,</span>
                  <el-input-number v-model="formData.deviceCoordY" :disabled="!isEditing" :min="1" :max="15" controls-position="right" style="width:120px" />
                  <span>)</span>
                  <span style="color:#909399;font-size:12px;margin-left:4px">
                    二进制: {{ binaryAddress }}
                   </span>
                 </div>
                 <div v-if="isEditing && editCoordDuplicate" style="color:#e6a23c;font-size:12px;margin-top:4px">
                   ⚠️ 该坐标的模块已存在
                 </div>
               </el-form-item>
              <el-form-item label="模块描述">
                <el-input v-model="formData.Devicedescript" :disabled="!isEditing" type="textarea" :rows="3" />
              </el-form-item>
              <el-form-item label="创建人">
                <el-input :model-value="formData.creater_id" disabled />
              </el-form-item>
              <el-form-item label="创建时间">
                <el-input :model-value="formData.Createtime" disabled />
              </el-form-item>
              <el-form-item label="备注">
                <el-input v-model="formData.Notes" :disabled="!isEditing" type="textarea" :rows="2" />
              </el-form-item>
            </template>
            <template v-else-if="selectedNode.type === 'unit'">
              <el-form-item label="机械臂ID">
                <el-input :model-value="formData.Unit_ID" disabled />
              </el-form-item>
              <el-form-item label="所属模块">
                <el-select v-model="formData.Device_ID" :disabled="!isEditing" style="width:100%">
                  <el-option
                    v-for="d in deviceOptions"
                    :key="d.Device_ID"
                    :label="moduleLabel(d)"
                    :value="d.Device_ID"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="机械臂名称">
                <el-input v-model="formData.UnitDescript" :disabled="!isEditing" />
              </el-form-item>
              <el-form-item label="创建人">
                <el-input :model-value="formData.creater_id" disabled />
              </el-form-item>
              <el-form-item label="创建时间">
                <el-input :model-value="formData.Createtime" disabled />
              </el-form-item>
              <el-form-item label="备注">
                <el-input v-model="formData.Notes" :disabled="!isEditing" type="textarea" :rows="2" />
              </el-form-item>
            </template>
            <template v-else-if="selectedNode.type === 'sensor'">
              <el-form-item label="传感器ID">
                <el-input :model-value="formData.sensor_ID" disabled />
              </el-form-item>
              <el-form-item label="所属机械臂">
                <el-select v-model="formData.unit_row_id" :disabled="!isEditing" style="width:100%">
                  <el-option
                    v-for="u in unitOptions"
                    :key="u.id"
                    :label="'模块 ' + u.Device_ID + ' · ' + u.Unit_ID + ' · ' + (u.UnitDescript || '机械臂')"
                    :value="u.id"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="传感器名称">
                <el-select v-model="formData.sensordescript" :disabled="!isEditing" style="width:100%" placeholder="请选择传感器类型" @change="onEditSensorNameChange">
                  <el-option
                    v-for="opt in editAvailableSensorOptions"
                    :key="opt.label"
                    :label="opt.label"
                    :value="opt.label"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="传感器地址">
                <el-input :model-value="formData.Unit_address" disabled />
              </el-form-item>
              <el-form-item label="是否启用">
                <el-switch
                  v-model="formData.IsRead"
                  :active-value="1"
                  :inactive-value="0"
                  :disabled="!isEditing"
                />
              </el-form-item>
              <el-form-item label="创建人">
                <el-input :model-value="formData.creater_id" disabled />
              </el-form-item>
              <el-form-item label="创建时间">
                <el-input :model-value="formData.Createtime" disabled />
              </el-form-item>
              <el-form-item label="备注">
                <el-input v-model="formData.Notes" :disabled="!isEditing" type="textarea" :rows="2" />
              </el-form-item>
            </template>
          </el-form>
        </div>
      </div>
    </div>

    <el-dialog
      v-model="addDialogVisible"
      :title="addDialogTitle"
      width="500px"
    >
      <el-form :model="addForm" label-width="100px" size="small">
        <template v-if="addTargetType === 'device'">
          <el-form-item label="所属型号">
            <el-input :model-value="selectedNode?.raw_id" disabled />
          </el-form-item>
          <el-form-item label="模块ID (SEG)" required>
            <el-input-number
              v-model="addForm.Module_id"
              :min="0"
              :max="14"
              :step="1"
              :precision="0"
              step-strictly
              controls-position="right"
              style="width:100%"
              placeholder="请输入 0~14 的整数（CAN SEG）"
            />
            <div v-if="addModuleIdInvalid" style="color:#f56c6c;font-size:12px;margin-top:4px">
              请输入 0~14 之间的整数作为模块 CAN SEG
            </div>
            <div v-else-if="addModuleIdDuplicate" style="color:#e6a23c;font-size:12px;margin-top:4px">
              ⚠️ 该模块 ID（CAN SEG）已被占用
            </div>
          </el-form-item>
          <el-form-item label="模块坐标">
            <div style="display:flex;gap:8px;align-items:center">
              <span>(</span>
              <el-input-number v-model="addForm.coordX" :min="1" :max="15" controls-position="right" style="width:120px" />
              <span>,</span>
              <el-input-number v-model="addForm.coordY" :min="1" :max="15" controls-position="right" style="width:120px" />
              <span>)</span>
              <span style="color:#909399;font-size:12px;margin-left:4px">
                二进制: {{ addCoordBinary }}
              </span>
            </div>
            <div v-if="addCoordDuplicate" style="color:#e6a23c;font-size:12px;margin-top:4px">
              ⚠️ 该坐标的模块已存在
            </div>
          </el-form-item>
          <el-form-item label="模块描述">
            <el-input v-model="addForm.Devicedescript" type="textarea" :rows="2" />
          </el-form-item>
        </template>
        <template v-else-if="addTargetType === 'unit'">
          <el-form-item label="所属模块">
            <el-input :model-value="selectedNode?.raw_id" disabled />
          </el-form-item>
          <el-form-item label="机械臂">
            <el-select v-model="addForm.Unit_ID" style="width:100%">
              <el-option
                v-for="opt in availableArmOptions"
                :key="opt.value"
                :label="opt.label"
                :value="opt.value"
              />
            </el-select>
          </el-form-item>
        </template>
        <template v-else-if="addTargetType === 'sensor'">
          <el-form-item label="所属机械臂">
            <el-input :model-value="selectedNode?.label" disabled />
          </el-form-item>
          <el-form-item label="传感器名称">
            <el-select v-model="addForm.sensordescript" style="width:100%" placeholder="请选择传感器类型" @change="onSensorNameChange">
              <el-option
                v-for="opt in availableSensorOptions"
                :key="opt.label"
                :label="opt.label"
                :value="opt.label"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="传感器地址">
            <el-input :model-value="addForm.Unit_address" disabled />
          </el-form-item>
          <el-form-item label="是否启用">
            <el-switch v-model="addForm.IsRead" :active-value="1" :inactive-value="0" />
          </el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="addDialogVisible = false">取消</el-button>
        <el-button
          type="primary"
          @click="submitAdd"
          :disabled="addCoordDuplicate || (addTargetType === 'device' && (addAddress === null || addModuleIdInvalid || addModuleIdDuplicate)) || (addTargetType === 'unit' && !addForm.Unit_ID) || (addTargetType === 'sensor' && !addForm.sensordescript)"
        >确认</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, nextTick } from 'vue'
import { parseSeg, unitFields, sensorFields, gridAddress, gridCoords } from '@/api/deviceEncoding'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getDeviceTreeApi,
  getDeviceConfigApi,
  getModelApi,
  getDeviceApi,
  isSegmentFree,
  getUnitApi,
  getSensorApi,
  createModelApi,
  updateModelApi,
  deleteModelApi,
  createDeviceApi,
  updateDeviceApi,
  deleteDeviceApi,
  createUnitApi,
  updateUnitApi,
  deleteUnitApi,
  createSensorApi,
  updateSensorApi,
  deleteSensorApi,
  getModelListApi,
  getDeviceListApi,
  getDevicesByModelApi,
  getUnitListApi,
  getSensorsByUnitApi,
  type TreeNode,
  type DeviceConfig,
} from '@/api/rosApi'

const treeRef = ref()
const filterText = ref('')
const treeData = ref<TreeNode[]>([])
const selectedNode = ref<TreeNode | null>(null)
const isEditing = ref(false)
const expandedKeys = ref<string[]>([])

const treeProps = {
  children: 'children',
  label: 'label',
}

interface FormDataType {
  [key: string]: any
}

const formData = ref<FormDataType>({})
const formSnapshot = ref<FormDataType>({})

const modelOptions = ref<any[]>([])
const deviceOptions = ref<any[]>([])
const unitOptions = ref<any[]>([])

const addDialogVisible = ref(false)
const addTargetType = ref<'device' | 'unit' | 'sensor'>('device')
const addForm = ref<any>({})

const addDialogTitle = ref('')
const existingDevices = ref<any[]>([])
const allRegisteredDevices = ref<any[]>([])
const allUnits = ref<any[]>([])
const existingSensorsInUnit = ref<any[]>([])

function moduleLabel(device: any) {
  const coords = gridCoords(device.DeviceAddress)
  const label = coords ? `(${coords.x},${coords.y})` : '坐标未知'
  return `模块 ${device.Device_ID} · ${label}`
}

const deviceConfig = ref<DeviceConfig | null>(null)
const configLoading = ref(false)
const configError = ref(false)
const armOptions = computed(() => deviceConfig.value?.arms ?? [])
const sensorOptions = computed(() => deviceConfig.value?.sensor_types ?? [])

async function loadDeviceConfig() {
  configLoading.value = true
  try {
    const res = await getDeviceConfigApi()
    if (!res.data?.arms?.length || !res.data?.sensor_types?.length) throw new Error('设备配置为空')
    deviceConfig.value = res.data
    configError.value = false
    return true
  } catch {
    deviceConfig.value = null
    configError.value = true
    return false
  } finally {
    configLoading.value = false
  }
}

const availableArmOptions = computed(() => {
  const parentDeviceId = selectedNode.value?.raw_id
  if (parentDeviceId === undefined || parentDeviceId === null) return armOptions.value
  return armOptions.value.filter(opt => !allUnits.value.some(
    u => Number(u.Unit_ID) === Number(opt.value) && Number(u.Device_ID) === Number(parentDeviceId)
  ))
})

const availableSensorOptions = computed(() => {
  const unitRowId = selectedNode.value?.raw_id
  if (!unitRowId) return sensorOptions.value
  return sensorOptions.value.filter(opt => !existingSensorsInUnit.value.some(
    s => s.sensordescript === opt.label
  ))
})

const editAvailableSensorOptions = computed(() => {
  if (selectedNode.value?.type !== 'sensor') return sensorOptions.value
  const currentRowId = selectedNode.value.raw_id
  return sensorOptions.value.filter(opt => {
    const existing = existingSensorsInUnit.value.find(
      s => s.sensordescript === opt.label
    )
    if (existing && existing.id === currentRowId) return true
    return !existing
  })
})

const editAddress = computed(() => gridAddress(formData.value.deviceCoordX, formData.value.deviceCoordY))
const addAddress = computed(() => gridAddress(addForm.value.coordX, addForm.value.coordY))
const binaryAddress = computed(() => editAddress.value?.toString(2).padStart(8, '0') ?? '请填写有效坐标')
const addCoordBinary = computed(() => addAddress.value?.toString(2).padStart(8, '0') ?? '请填写有效坐标')
const editCoordDuplicate = computed(() => deviceOptions.value.some(
  d => d.Model_ID === formData.value.Model_ID && d.DeviceAddress === editAddress.value && d.Device_ID !== selectedNode.value?.raw_id
))
const addCoordDuplicate = computed(() => addTargetType.value === 'device' &&
  existingDevices.value.some(d => d.DeviceAddress === addAddress.value))

const addModuleIdInvalid = computed(() => {
  if (addTargetType.value !== 'device') return false
  const val = addForm.value.Module_id
  if (val === null || val === undefined || val === '') return true
  const num = Number(val)
  return !Number.isInteger(num) || num < 0 || num > 14
})

const addModuleIdDuplicate = computed(() => {
  if (addTargetType.value !== 'device' || addModuleIdInvalid.value) return false
  const target = Number(addForm.value.Module_id)
  return allRegisteredDevices.value.some(
    d => Number(d.Module_ID ?? d.Module_id ?? d.Device_ID) === target
  )
})

function findNodePath(nodes: TreeNode[], targetId: string, path: string[] = []): string[] | null {
  for (const node of nodes) {
    const nextPath = [...path, node.id]
    if (node.id === targetId) return nextPath
    const childPath = node.children ? findNodePath(node.children, targetId, nextPath) : null
    if (childPath) return childPath
  }
  return null
}

async function reloadTreeAndFocus(targetId?: string) {
  await loadTree()
  if (!targetId) return
  const path = findNodePath(treeData.value, targetId)
  if (!path) return
  expandedKeys.value = path.slice(0, -1)
  await nextTick()
  for (const key of expandedKeys.value) {
    treeRef.value?.getNode(key)?.expand()
  }
  treeRef.value?.setCurrentKey(targetId)
  const focused = treeRef.value?.getNode(targetId)?.data
  if (focused) await handleNodeClick(focused)
}

watch(filterText, (val) => {
  treeRef.value?.filter(val)
})

function filterNode(value: string, data: any) {
  if (!value) return true
  return data.label.toLowerCase().includes(value.toLowerCase())
}

async function loadTree() {
  try {
    const res = await getDeviceTreeApi()
    treeData.value = res.data || []
  } catch {
    ElMessage.error('加载设备树失败')
  }
}

async function loadModelOptions() {
  try {
    const res = await getModelListApi()
    modelOptions.value = res.data || []
  } catch {
    modelOptions.value = []
  }
}

async function loadDeviceOptions() {
  try {
    const res = await getDeviceListApi()
    deviceOptions.value = res.data || []
  } catch {
    deviceOptions.value = []
  }
}

async function loadUnitOptions() {
  try {
    const res = await getUnitListApi()
    unitOptions.value = res.data.map(unitFields)
  } catch {
    unitOptions.value = []
  }
}

const detailReady = ref(false)
async function handleNodeClick(node: TreeNode) {
  detailReady.value = false
  formData.value = {}
  selectedNode.value = node
  isEditing.value = false
  try {
    if (node.type === 'model') {
      const res = await getModelApi(node.raw_id)
      if (selectedNode.value?.id !== node.id) return
      formData.value = res.data || {}
    } else if (node.type === 'device') {
      const res = await getDeviceApi(node.raw_id)
      if (selectedNode.value?.id !== node.id) return
      formData.value = res.data || {}
      const coords = gridCoords(formData.value.DeviceAddress)
      formData.value.deviceCoordX = coords?.x ?? null
      formData.value.deviceCoordY = coords?.y ?? null
    } else if (node.type === 'unit') {
      const [res] = await Promise.all([getUnitApi(node.raw_id), loadDeviceOptions()])
      if (selectedNode.value?.id !== node.id) return
      const unit = unitFields(res.data)
      if (unit.id !== node.raw_id || unit.Device_ID !== node.module_id || unit.Unit_ID !== node.arm_type) throw new Error()
      formData.value = unit
    } else if (node.type === 'sensor') {
      const [res] = await Promise.all([getSensorApi(node.raw_id), loadUnitOptions()])
      if (selectedNode.value?.id !== node.id) return
      const sensor = sensorFields(res.data)
      const unit = unitOptions.value.find(u => u.Device_ID === sensor.Device_ID && u.Unit_ID === sensor.Unit_ID)
      if (!unit || sensor.id !== node.raw_id || sensor.Device_ID !== node.module_id) throw new Error()
      const list = await getSensorsByUnitApi(unit.id)
      if (selectedNode.value?.id !== node.id) return
      existingSensorsInUnit.value = list.data.map(sensorFields)
      formData.value = { ...sensor, unit_row_id: unit.id }
    }
    detailReady.value = true
    formSnapshot.value = JSON.parse(JSON.stringify(formData.value))
  } catch {
    ElMessage.error('获取详情失败')
  }
}

async function startEdit() {
  if (!detailReady.value) return ElMessage.warning('请先重新加载设备详情')
  if (selectedNode.value?.type === 'sensor' && !deviceConfig.value && !await loadDeviceConfig()) return
  formSnapshot.value = JSON.parse(JSON.stringify(formData.value))
  isEditing.value = true
}

function cancelEdit() {
  formData.value = JSON.parse(JSON.stringify(formSnapshot.value))
  isEditing.value = false
}

async function saveEdit() {
  if (!selectedNode.value) return
  const node = selectedNode.value
  try {
    if (node.type === 'model') {
      await updateModelApi(node.raw_id, {
        Modelname: formData.value.Modelname,
        Modeldescripte: formData.value.Modeldescripte,
        Notes: formData.value.Notes,
      })
    } else if (node.type === 'device') {
      if (editAddress.value === null || editCoordDuplicate.value) return ElMessage.warning('请填写有效且未占用的坐标')
      await updateDeviceApi(node.raw_id, {
        Model_ID: formData.value.Model_ID,
        DeviceAddress: editAddress.value,
        Devicedescript: formData.value.Devicedescript,
        Notes: formData.value.Notes,
      })
    } else if (node.type === 'unit') {
      const seg = parseSeg(formData.value.Device_ID)
      if (seg === null || !deviceOptions.value.some(d => d.Device_ID === seg)) return ElMessage.warning('请选择有效模块')
      await updateUnitApi(node.raw_id, {
        Module_ID: seg,
        UnitDescript: formData.value.UnitDescript,
        Notes: formData.value.Notes,
      })
    } else if (node.type === 'sensor') {
      const selectedUnit = unitOptions.value.find(u => u.id === formData.value.unit_row_id)
      if (!selectedUnit) return ElMessage.warning('请选择有效机械臂')
      await updateSensorApi(node.raw_id, {
        unit_row_id: selectedUnit.id,
        Module_ID: selectedUnit.Device_ID,
        Unit_ID: selectedUnit.Unit_ID,
        sensordescript: formData.value.sensordescript,
        IsRead: formData.value.IsRead,
        Notes: formData.value.Notes,
      })
    }
    ElMessage.success('保存成功')
    isEditing.value = false
    formSnapshot.value = JSON.parse(JSON.stringify(formData.value))
    if (node.type === 'device') {
      void loadDeviceOptions()
    }
    await reloadTreeAndFocus(node.id)
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.detail || err?.message || '保存失败')
  }
}

async function confirmDelete() {
  if (!selectedNode.value) return
  const node = selectedNode.value
  const labels: Record<string, string> = { model: '型号', device: '模块', unit: '机械臂', sensor: '传感器' }
  try {
    await ElMessageBox.confirm(`确定删除该${labels[node.type]}吗？`, '确认删除', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    if (node.type === 'model') {
      await deleteModelApi(node.raw_id)
    } else if (node.type === 'device') {
      await deleteDeviceApi(node.raw_id)
    } else if (node.type === 'unit') {
      await deleteUnitApi(node.raw_id)
    } else if (node.type === 'sensor') {
      await deleteSensorApi(node.raw_id)
    }
    ElMessage.success('删除成功')
    selectedNode.value = null
    formData.value = {}
    isEditing.value = false
    if (node.type === 'device') {
      void loadDeviceOptions()
    }
    await loadTree()
  } catch {
    ElMessage.error('删除失败')
  }
}

function handleAddModel() {
  ElMessageBox.prompt('请输入型号名称', '新增型号', {
    confirmButtonText: '确定',
    cancelButtonText: '取消',
    inputPattern: /\S+/,
    inputErrorMessage: '型号名称不能为空',
  }).then(async ({ value }) => {
    try {
      await createModelApi({ Modelname: value })
      ElMessage.success('新增型号成功')
      await loadTree()
    } catch {
      ElMessage.error('新增型号失败')
    }
  }).catch(() => {})
}

async function showAddDialog(type: 'device' | 'unit' | 'sensor') {
  if (type !== 'device' && !deviceConfig.value && !await loadDeviceConfig()) return
  addTargetType.value = type
  const titles: Record<string, string> = { device: '新增模块', unit: '新增机械臂', sensor: '新增传感器' }
  addDialogTitle.value = titles[type]
  addForm.value = {}
  if (type === 'device') {
    addForm.value.coordX = 1
    addForm.value.coordY = 1
    addForm.value.Module_id = null
    const modelId = selectedNode.value?.raw_id
    const [allRes, modelRes] = await Promise.allSettled([
      getDeviceListApi(),
      modelId ? getDevicesByModelApi(modelId) : Promise.resolve({ data: [] }),
    ])
    allRegisteredDevices.value = allRes.status === 'fulfilled' ? (allRes.value.data || []) : []
    existingDevices.value = modelRes.status === 'fulfilled' ? (modelRes.value.data || []) : []
    const usedIds = new Set(
      allRegisteredDevices.value.map(d => Number(d.Module_ID ?? d.Module_id ?? d.Device_ID))
    )
    try {
      for (let seg = 0; seg <= 14; seg += 1) {
        if (!usedIds.has(seg) && await isSegmentFree(seg)) {
          addForm.value.Module_id = seg
          break
        }
      }
    } catch {
      return ElMessage.error('核对模块编号失败，请重试')
    }
  } else if (type === 'unit') {
    try {
      const res = await getUnitListApi()
      allUnits.value = res.data.map(unitFields)
    } catch {
      ElMessage.error('加载已登记机械臂失败，请重试')
      return
    }
    addForm.value.Unit_ID = availableArmOptions.value[0]?.value ?? null
    addForm.value.UnitDescript = ''
  } else if (type === 'sensor') {
    const unitRowId = selectedNode.value?.raw_id ?? 0
    try {
      const res = await getSensorsByUnitApi(unitRowId)
      existingSensorsInUnit.value = res.data.map(sensorFields)
    } catch {
      ElMessage.error('加载已登记传感器失败，请重试')
      return
    }
    addForm.value.sensordescript = ''
    addForm.value.Unit_address = 0
    addForm.value.IsRead = 1
    addForm.value.unit_row_id = unitRowId
    const seg = parseSeg(selectedNode.value?.module_id ?? selectedNode.value?.device_id)
    if (seg === null || !selectedNode.value?.arm_type) return ElMessage.warning('机械臂归属未知')
    addForm.value.Unit_ID = selectedNode.value.arm_type
    addForm.value.Module_ID = seg
    addForm.value.Device_ID = addForm.value.Module_ID
  }
  addDialogVisible.value = true
}

function onSensorNameChange(label: string) {
  const opt = sensorOptions.value.find(o => o.label === label)
  if (opt) {
    addForm.value.Unit_address = opt.Unit_address
  }
}

function onEditSensorNameChange(label: string) {
  const opt = sensorOptions.value.find(o => o.label === label)
  if (opt) {
    formData.value.Unit_address = opt.Unit_address
    const unit = unitOptions.value.find(u => u.id === formData.value.unit_row_id)
    formData.value.sensor_ID = opt.sensor_ids[String(unit?.Unit_ID ?? formData.value.Unit_ID)]
  }
}

watch(() => formData.value.unit_row_id, async (unitRowId) => {
  if (!isEditing.value || selectedNode.value?.type !== 'sensor' || !unitRowId) return
  onEditSensorNameChange(formData.value.sensordescript)
  try {
    const res = await getSensorsByUnitApi(Number(unitRowId))
    if (formData.value.unit_row_id === unitRowId) existingSensorsInUnit.value = res.data.map(sensorFields)
  } catch {
    if (formData.value.unit_row_id === unitRowId) existingSensorsInUnit.value = []
    ElMessage.error('加载目标机械臂传感器失败，请重试')
  }
})

async function submitAdd() {
  if (!selectedNode.value) return
  const parent = selectedNode.value
  let focusId = parent.id
  try {
    if (addTargetType.value === 'device') {
      if (addModuleIdInvalid.value) {
        ElMessage.warning('请输入 0~14 之间的整数作为模块 ID（CAN SEG）')
        return
      }
      if (addAddress.value === null || addCoordDuplicate.value) return ElMessage.warning('请填写有效且未占用的坐标')
      const moduleId = Number(addForm.value.Module_id)
      if (!await isSegmentFree(moduleId)) return ElMessage.warning('该模块编号已占用或保留，请更换')
      const res = await createDeviceApi({
        Module_id: moduleId,
        Model_ID: parent.raw_id,
        DeviceAddress: addAddress.value,
        Devicedescript: addForm.value.Devicedescript || '',
      })
      const createdId = res.data?.Module_ID ?? res.data?.Device_ID ?? moduleId
      focusId = `device-${createdId}`
      void loadDeviceOptions()
    } else if (addTargetType.value === 'unit') {
      const armName = armOptions.value.find(o => o.value === addForm.value.Unit_ID)?.label || ''
      const res = await createUnitApi({
        Unit_ID: addForm.value.Unit_ID,
        Module_ID: parent.raw_id,
        UnitDescript: armName,
      })
      focusId = `unit-${unitFields(res.data).id}`
    } else if (addTargetType.value === 'sensor') {
      const res = await createSensorApi({
        unit_row_id: parent.raw_id,
        Module_ID: addForm.value.Module_ID,
        Unit_ID: addForm.value.Unit_ID,
        sensordescript: addForm.value.sensordescript || '',
        IsRead: addForm.value.IsRead ?? 1,
      })
      focusId = `sensor-${sensorFields(res.data).id}`
    }
    ElMessage.success('新增成功')
    addDialogVisible.value = false
    await reloadTreeAndFocus(focusId)
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.detail || err?.message || '新增失败')
  }
}

onMounted(async () => {
  void loadDeviceConfig()
  await loadTree()
  loadModelOptions()
  loadDeviceOptions()
  loadUnitOptions()
})
</script>

<style scoped>
.hardwork-page {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.page-body {
  flex: 1;
  display: flex;
  gap: 16px;
  overflow: hidden;
}

.tree-panel {
  width: 300px;
  min-width: 280px;
  background: #fff;
  border-radius: var(--mes-radius-lg);
  border: 1px solid var(--mes-border-light);
  box-shadow: var(--mes-shadow-card);
  display: flex;
  flex-direction: column;
  padding: 14px;
  overflow: auto;
}

.tree-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.tree-title {
  font-size: 15px;
  font-weight: 600;
  color: #303133;
}

.tree-filter {
  margin-bottom: 8px;
}

.tree-node-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.tree-type-pill {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  flex-shrink: 0;
}
.tree-type-pill.is-model { background: #ede9fe; color: #6d28d9; }
.tree-type-pill.is-device { background: #dbeafe; color: #1d4ed8; }
.tree-type-pill.is-unit { background: #dcfce7; color: #15803d; }
.tree-type-pill.is-sensor { background: #fef3c7; color: #b45309; }

.tree-node-label {
  display: inline-block;
  min-width: 0;
  cursor: default;
  user-select: none;
}

.form-panel {
  flex: 1;
  background: #fff;
  border-radius: var(--mes-radius-lg);
  border: 1px solid var(--mes-border-light);
  box-shadow: var(--mes-shadow-card);
  padding: 20px;
  overflow: auto;
}

.placeholder {
  display: flex;
  justify-content: center;
  align-items: center;
  height: 200px;
  color: #909399;
  font-size: 14px;
}

.form-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid #ebeef5;
}

.form-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}

.form-actions {
  display: flex;
  gap: 6px;
}

.detail-el-form {
  max-width: 600px;
}
</style>
