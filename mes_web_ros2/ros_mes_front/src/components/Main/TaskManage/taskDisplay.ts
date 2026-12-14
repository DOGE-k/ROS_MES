export function traceWorkflowLabel(id: number | null): string {
  if (id === null) return '当时未绑定工作流'
  return id === 0 ? '编号 0（待核实）' : '工作流 ' + id
}

export function operateTypeLabel(type: number | string, notes?: string): string {
  switch (typeof type === 'string' && /^[0-6]$/.test(type.trim()) ? Number(type) : type) {
    case 0: return '启动任务'
    case 1: return '暂停任务'
    case 2: return '恢复任务'
    case 3: return '结束任务'
    case 4: {
      if (notes === '编辑任务') return '编辑任务'
      try {
        const piece = JSON.parse(notes ?? '')
        const position = piece?.fixture_position
        if (typeof piece?.piece_code === 'string' && piece.piece_code.trim() &&
            typeof piece.code_type === 'string' && typeof piece.grab_time === 'string' &&
            ['x', 'y', 'z'].every(axis => Number.isFinite(position?.[axis]))) return '工件进度'
      } catch { /* 非结构化旧备注无法判别 */ }
      return '编辑或进度'
    }
    case 5: return '调度入流水线'
    case 6: return '删除任务'
    default: return `操作(${type})`
  }
}

export function dispatchSummary(tasks: { Task_ID: number; Taskname: string }[], targetId: number) {
  return tasks.filter(item => item.Task_ID !== targetId)
    .map(item => `${item.Taskname} (#${item.Task_ID})`).join('、')
}
