import assert from 'node:assert/strict'
import test from 'node:test'
import { unitFields, sensorFields, gridCoords, gridAddress } from '../src/api/deviceEncoding.ts'
import { dispatchSummary, operateTypeLabel, traceWorkflowLabel } from '../src/components/Main/TaskManage/taskDisplay.ts'

test('V2 ownership separates row, arm, device and segment including zero', () => {
  const rows = [14, 0].map((Module_id, i) => unitFields({
    Module_id, Unit_id: i + 1, Arm_id: 22, Unit_descript: '臂乙',
  }))
  const sensor = sensorFields({ Sensor_id: 9, Device_id: 4, Module_id: 0, Arm_id: 22,
    Sensor_descript: '旋转电机', Is_read: 1 })
  assert.equal(rows.find(u => u.Device_ID === sensor.Device_ID && u.Unit_ID === sensor.Unit_ID).id, 2)
  assert.equal(rows[0].Device_ID, 14)
  assert.equal(rows[0].UnitDescript, '臂乙')
  assert.deepEqual([sensor.id, sensor.sensor_ID, sensor.sensordescript, sensor.IsRead], [9, 4, '旋转电机', 1])
  for (const Module_id of [undefined, null, '', 15]) {
    assert.throws(() => unitFields({ Unit_id: 1, Arm_id: 22, Module_id }))
  }
  assert.equal(unitFields({ id: 1, Unit_ID: 21, Module_ID: 0 }).Device_ID, 0)
})

test('grid only accepts two filled integer coordinates', () => {
  for (const invalid of [null, undefined, '', 0, 1.5, 16]) {
    assert.equal(gridAddress(1, invalid), null)
    assert.equal(gridAddress(invalid, 1), null)
  }
  for (const invalid of [null, '0', '14', 16, 256, 273]) assert.equal(gridCoords(invalid), null)
  assert.deepEqual(gridCoords('18'), { x: 1, y: 2 })
  assert.equal(gridAddress(15, 15), 255)
})

test('operation codes accept decimal strings and disambiguate structured progress', () => {
  const piece = { piece_code: 'P1', code_type: '二维码', grab_time: '12:00',
    fixture_position: { x: 0, y: 0, z: 0 } }
  assert.equal(operateTypeLabel('4', JSON.stringify(piece)), '工件进度')
  for (const notes of ['{}', 'null', '其他', '{"piece_code":"P1"}']) {
    assert.equal(operateTypeLabel(4, notes), '编辑或进度')
  }
  const labels = ['启动任务', '暂停任务', '恢复任务', '结束任务', '编辑任务', '调度入流水线', '删除任务']
  labels.forEach((label, i) => {
    assert.equal(operateTypeLabel(i, '编辑任务'), label)
    assert.equal(operateTypeLabel(String(i), '编辑任务'), label)
  })
})

test('trace distinguishes no workflow from a historical zero and a bound workflow', () => {
  assert.equal(traceWorkflowLabel(null), '当时未绑定工作流')
  assert.equal(traceWorkflowLabel(0), '编号 0（待核实）')
  assert.equal(traceWorkflowLabel(10), '工作流 10')
})

test('dispatch lists every other running task even if names repeat', () => {
  const rows = [1, 2, 3].map(Task_ID => ({ Task_ID, Taskname: '甲' }))
  assert.equal(dispatchSummary(rows, 2), '甲 (#1)、甲 (#3)')
  assert.equal(dispatchSummary([], 2), '')
})
