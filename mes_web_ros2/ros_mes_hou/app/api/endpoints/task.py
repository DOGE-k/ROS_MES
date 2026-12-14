from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import models
from app.db.database import get_db

router = APIRouter()

# V2 任务状态枚举（与 app/db/models.py Tasks.Status 一致）
TASK_STATUS_UNASSIGNED = 0  # 待分配
TASK_STATUS_ASSIGNED = 1    # 已分配
TASK_STATUS_RUNNING = 2     # 进行中
TASK_STATUS_COMPLETED = 3   # 已完成
TASK_STATUS_PAUSED = 4      # 已暂停
VALID_TASK_STATUSES = {
    TASK_STATUS_UNASSIGNED,
    TASK_STATUS_ASSIGNED,
    TASK_STATUS_RUNNING,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_PAUSED,
}

# V2 任务跟踪操作类型（与 app/db/models.py Tasks_tracing.Operate_type 一致）
OPERATE_START = 0     # 启动
OPERATE_PAUSE = 1     # 暂停
OPERATE_RESUME = 2    # 恢复
OPERATE_FINISH = 3    # 结束
OPERATE_EDIT = 4      # 编辑
OPERATE_DISPATCH = 5  # 调度入流水线
OPERATE_DELETE = 6    # 删除


def normalize_task_status(raw_status) -> int:
    """将数据库中的整数或遗留数字字符串状态安全归一化为 0~4 整数。"""
    if isinstance(raw_status, bool):
        raise ValueError(f"非法任务状态: {raw_status!r}")
    try:
        value = int(str(raw_status).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"非法任务状态: {raw_status!r}") from exc
    if value not in VALID_TASK_STATUSES:
        raise ValueError(f"未知任务状态: {value}")
    return value


def _read_task_status(task: models.Task) -> int:
    try:
        return normalize_task_status(task.Status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"任务当前状态非法: {task.Status!r}") from exc


class TaskCreate(BaseModel):
    Taskname: str
    Taskdescripte: Optional[str] = None
    Workflow_ID: Optional[int] = None
    Drawing_ID: Optional[int] = None
    TaskAssignment_id: Optional[int] = None
    Notes: Optional[str] = None


class TaskUpdate(BaseModel):
    Taskname: Optional[str] = None
    Taskdescripte: Optional[str] = None
    Workflow_ID: Optional[int] = None
    Drawing_ID: Optional[int] = None
    TaskAssignment_id: Optional[int] = None
    Notes: Optional[str] = None


class ProgressCreate(BaseModel):
    Notes: str


def task_to_dict(task: models.Task):
    try:
        status_value = normalize_task_status(task.Status)
    except ValueError:
        status_value = task.Status
    return {
        "Task_ID": task.Task_ID,
        "Taskname": task.Taskname,
        "Taskdescripte": task.Taskdescripte or "",
        "Workflow_ID": task.Workflow_ID,
        "Drawing_ID": task.Drawing_ID,
        "creater_id": task.creater_id,
        "Createtime": str(task.Createtime) if task.Createtime else "",
        "TaskAssignment_id": task.TaskAssignment_id,
        "Status": status_value,
        "Modifytime": str(task.Modifytime) if task.Modifytime else "",
        "del_flag": task.del_flag,
        "Notes": task.Notes or "",
    }


def tracing_to_dict(tracing: models.TasksTracing):
    return {
        "TasksTracing_ID": tracing.TasksTracing_ID,
        "Task_ID": tracing.Task_ID,
        "operate_type": tracing.operate_type,
        "Workflow_ID": tracing.Workflow_ID,
        "operater_ID": tracing.operater_ID,
        "operate_time": str(tracing.operate_time) if tracing.operate_time else "",
        "Notes": tracing.Notes or "",
    }


def get_work_subset(db: Session, workflow_id: Optional[int]):
    if workflow_id is None:
        return []

    relations = db.query(models.WorkFlowRelation).filter(
        models.WorkFlowRelation.Workflow_ID == workflow_id,
        models.WorkFlowRelation.del_flag == False,
    ).order_by(models.WorkFlowRelation.flow_seq).all()

    result = []
    for rel in relations:
        work = db.query(models.Work).filter(
            models.Work.Work_ID == rel.Work_ID
        ).first()

        if work:
            result.append({
                "Work_ID": work.Work_ID,
                "Workname": work.Workname,
                "WorkDescript": work.WorkDescript or "",
                "flow_seq": rel.flow_seq,
            })

    return result


def enrich_task_response(db: Session, task: models.Task, d: dict):
    if task.Drawing_ID:
        drawing = db.query(models.Drawing).filter(
            models.Drawing.Drawing_ID == task.Drawing_ID
        ).first()
        d["DrawingName"] = drawing.Drawingname if drawing else ""
    else:
        d["DrawingName"] = ""

    if task.Workflow_ID is not None:
        workflow = db.query(models.Workflow).filter(
            models.Workflow.Workflow_ID == task.Workflow_ID
        ).first()
        d["WorkflowName"] = workflow.Workflowname if workflow else ""
    else:
        d["WorkflowName"] = ""

    if task.TaskAssignment_id:
        assignee = db.query(models.User).filter(
            models.User.User_ID == task.TaskAssignment_id
        ).first()
        d["AssigneeName"] = assignee.Name if assignee and assignee.Name else (
            assignee.Username if assignee else ""
        )
    else:
        d["AssigneeName"] = ""

    d["WorksSubset"] = get_work_subset(db, task.Workflow_ID)
    return d


def _validate_active_workflow(db: Session, workflow_id: Optional[int]):
    """新建任务、给任务改绑工作流只接受活跃工作流；None 表示未绑定。"""
    if workflow_id is None:
        return
    with db.no_autoflush:
        workflow = db.get(models.Workflow, workflow_id)
    if workflow is None or workflow.Del_flag:
        raise HTTPException(status_code=409, detail="工作流不存在或已删除，请重新选择或解除绑定")


def _validate_trace_workflow(db: Session, workflow_id: Optional[int]):
    """追踪记录只要求外键行存在；历史绑定允许工作流已软删，并保留原编号。

    SQLite 未开启外键时也不能写入悬空编号；真正不存在的引用仍然拒绝。
    """
    if workflow_id is None:
        return
    with db.no_autoflush:
        workflow = db.get(models.Workflow, workflow_id)
    if workflow is None:
        raise HTTPException(status_code=409, detail="任务绑定的工作流不存在，请重新选择或解除绑定")


def create_tracing_record(
    db: Session,
    task_id: int,
    operate_type: int,
    workflow_id: Optional[int],
    operater_id: int,
    notes: str,
):
    _validate_trace_workflow(db, workflow_id)
    record = models.TasksTracing(
        Task_ID=task_id,
        operate_type=operate_type,
        Workflow_ID=workflow_id,
        operater_ID=operater_id,
        operate_time=datetime.now(timezone.utc),
        Notes=notes,
    )
    db.add(record)
    return record


def begin_sqlite_write_lock(db: Session):
    """SQLite 默认 SELECT 不开启写事务。在首次业务查询前取得写锁，避免校验与写入之间的 TOCTOU。"""
    conn = db.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN IMMEDIATE")


@router.post("/create")
def create_task(
    data: TaskCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if not data.Taskname or not data.Taskname.strip():
        raise HTTPException(status_code=400, detail="任务名称不能为空")

    try:
        begin_sqlite_write_lock(db)
        task = _create_task_locked(db, data, current_user)
        db.commit()
        db.refresh(task)
        return {
            "code": 200,
            "message": "创建任务成功",
            "data": task_to_dict(task),
        }
    except Exception:
        db.rollback()
        raise


def _create_task_locked(
    db: Session,
    data: TaskCreate,
    current_user: models.User,
):
    _validate_active_workflow(db, data.Workflow_ID)
    initial_status = (
        TASK_STATUS_ASSIGNED
        if data.TaskAssignment_id is not None
        else TASK_STATUS_UNASSIGNED
    )
    task = models.Task(
        Taskname=data.Taskname.strip(),
        Taskdescripte=data.Taskdescripte.strip() if data.Taskdescripte else None,
        Workflow_ID=data.Workflow_ID,
        Drawing_ID=data.Drawing_ID,
        creater_id=current_user.User_ID,
        TaskAssignment_id=data.TaskAssignment_id,
        Status=initial_status,
        del_flag=False,
        Notes=data.Notes.strip() if data.Notes else None,
    )
    db.add(task)
    return task


@router.get("/list")
def list_tasks(
    keyword: Optional[str] = None,
    status: Optional[int] = None,
    drawing_id: Optional[int] = None,
    workflow_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.Task).filter(models.Task.del_flag == False)

    if keyword and keyword.strip():
        like_pattern = f"%{keyword.strip()}%"
        query = query.filter(models.Task.Taskname.ilike(like_pattern))

    if status is not None:
        if status not in VALID_TASK_STATUSES:
            raise HTTPException(status_code=422, detail="任务状态必须是 0~4 之间的整数")
        query = query.filter(models.Task.Status.in_([status, str(status)]))

    if drawing_id is not None:
        query = query.filter(models.Task.Drawing_ID == drawing_id)

    if workflow_id is not None:
        query = query.filter(models.Task.Workflow_ID == workflow_id)

    tasks = query.order_by(models.Task.Createtime.desc()).all()

    result = []
    for t in tasks:
        d = task_to_dict(t)
        enrich_task_response(db, t, d)
        result.append(d)

    return {
        "code": 200,
        "message": "获取任务列表成功",
        "data": result,
    }


@router.get("/{task_id}")
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    d = task_to_dict(task)
    enrich_task_response(db, task, d)

    return {
        "code": 200,
        "message": "获取任务详情成功",
        "data": d,
    }


@router.put("/{task_id}")
def update_task(
    task_id: int,
    data: TaskUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    try:
        begin_sqlite_write_lock(db)
        task = _update_task_locked(db, task_id, data, current_user)
        db.commit()
        db.refresh(task)
        return {
            "code": 200,
            "message": "更新任务成功",
            "data": task_to_dict(task),
        }
    except Exception:
        db.rollback()
        raise


def _update_task_locked(
    db: Session,
    task_id: int,
    data: TaskUpdate,
    current_user: models.User,
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    current_status = _read_task_status(task)
    provided_fields = data.model_fields_set

    if data.Taskname is not None:
        if not data.Taskname.strip():
            raise HTTPException(status_code=400, detail="任务名称不能为空")
        task.Taskname = data.Taskname.strip()

    if "Taskdescripte" in provided_fields:
        task.Taskdescripte = data.Taskdescripte.strip() if data.Taskdescripte else None

    if "Workflow_ID" in provided_fields:
        # 仅当实际改绑到另一个工作流时要求其为活跃工作流；编辑已绑软删工作流的
        # 任务时前端会原样回传当前编号，不应因此拦住改名等非绑定操作。
        if data.Workflow_ID is not None and data.Workflow_ID != task.Workflow_ID:
            _validate_active_workflow(db, data.Workflow_ID)
        task.Workflow_ID = data.Workflow_ID

    if "Drawing_ID" in provided_fields:
        task.Drawing_ID = data.Drawing_ID

    if "TaskAssignment_id" in provided_fields:
        task.TaskAssignment_id = data.TaskAssignment_id
        if current_status in (TASK_STATUS_UNASSIGNED, TASK_STATUS_ASSIGNED):
            task.Status = (
                TASK_STATUS_ASSIGNED
                if data.TaskAssignment_id is not None
                else TASK_STATUS_UNASSIGNED
            )

    if "Notes" in provided_fields:
        task.Notes = data.Notes.strip() if data.Notes else None

    task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_EDIT,
        task.Workflow_ID,
        current_user.User_ID,
        "编辑任务",
    )
    return task


@router.delete("/{task_id}")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    current_status = _read_task_status(task)
    if current_status == TASK_STATUS_RUNNING:
        raise HTTPException(status_code=400, detail="进行中的任务不允许删除，请先暂停或结束")

    task.del_flag = True
    task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_DELETE,
        task.Workflow_ID,
        current_user.User_ID,
        "删除任务",
    )

    db.commit()

    return {
        "code": 200,
        "message": "删除任务成功",
        "data": {"Task_ID": task_id},
    }


@router.post("/{task_id}/start")
def start_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    current_status = _read_task_status(task)
    if current_status not in (TASK_STATUS_UNASSIGNED, TASK_STATUS_ASSIGNED):
        raise HTTPException(status_code=400, detail="当前状态下不允许启动任务")

    task.Status = TASK_STATUS_RUNNING
    task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_START,
        task.Workflow_ID,
        current_user.User_ID,
        "启动任务",
    )

    db.commit()
    db.refresh(task)

    return {
        "code": 200,
        "message": "任务已启动",
        "data": task_to_dict(task),
    }


@router.post("/{task_id}/pause")
def pause_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    current_status = _read_task_status(task)
    if current_status != TASK_STATUS_RUNNING:
        raise HTTPException(status_code=400, detail="当前状态下不允许暂停任务")

    task.Status = TASK_STATUS_PAUSED
    task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_PAUSE,
        task.Workflow_ID,
        current_user.User_ID,
        "暂停任务",
    )

    db.commit()
    db.refresh(task)

    return {
        "code": 200,
        "message": "任务已暂停",
        "data": task_to_dict(task),
    }


@router.post("/{task_id}/resume")
def resume_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    current_status = _read_task_status(task)
    if current_status != TASK_STATUS_PAUSED:
        raise HTTPException(status_code=400, detail="当前状态下不允许恢复任务")

    task.Status = TASK_STATUS_RUNNING
    task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_RESUME,
        task.Workflow_ID,
        current_user.User_ID,
        "恢复任务",
    )

    db.commit()
    db.refresh(task)

    return {
        "code": 200,
        "message": "任务已恢复",
        "data": task_to_dict(task),
    }


@router.post("/{task_id}/finish")
def finish_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    current_status = _read_task_status(task)
    if current_status not in (TASK_STATUS_RUNNING, TASK_STATUS_PAUSED):
        raise HTTPException(status_code=400, detail="当前状态下不允许结束任务")

    task.Status = TASK_STATUS_COMPLETED
    task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_FINISH,
        task.Workflow_ID,
        current_user.User_ID,
        "结束任务",
    )

    db.commit()
    db.refresh(task)

    return {
        "code": 200,
        "message": "任务已结束",
        "data": task_to_dict(task),
    }


@router.post("/{task_id}/dispatch")
def dispatch_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    try:
        begin_sqlite_write_lock(db)
        result = _dispatch_locked(db, task_id, current_user)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def _dispatch_locked(db: Session, task_id: int, current_user: models.User):
    target_task = db.query(models.Task).populate_existing().filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not target_task:
        raise HTTPException(status_code=404, detail="目标任务不存在")

    current_status = _read_task_status(target_task)
    if current_status not in (
        TASK_STATUS_UNASSIGNED,
        TASK_STATUS_ASSIGNED,
        TASK_STATUS_PAUSED,
    ):
        raise HTTPException(status_code=400, detail="当前状态下不允许调度任务")

    running_tasks = db.query(models.Task).populate_existing().filter(
        models.Task.Status.in_([TASK_STATUS_RUNNING, str(TASK_STATUS_RUNNING)]),
        models.Task.del_flag == False,
        models.Task.Task_ID != task_id,
    ).order_by(models.Task.Task_ID).all()

    for running_task in running_tasks:
        running_task.Status = TASK_STATUS_PAUSED
        running_task.Modifytime = datetime.now(timezone.utc)

        create_tracing_record(
            db,
            running_task.Task_ID,
            OPERATE_PAUSE,
            running_task.Workflow_ID,
            current_user.User_ID,
            "因任务调度被暂停",
        )

    target_task.Status = TASK_STATUS_RUNNING
    target_task.Modifytime = datetime.now(timezone.utc)

    create_tracing_record(
        db,
        task_id,
        OPERATE_DISPATCH,
        target_task.Workflow_ID,
        current_user.User_ID,
        "任务被调度进入流水线",
    )

    db.flush()

    return {
        "code": 200,
        "message": "任务调度成功",
        "data": task_to_dict(target_task),
    }


@router.get("/{task_id}/tracing")
def get_task_tracing(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    tracings = db.query(models.TasksTracing).filter(
        models.TasksTracing.Task_ID == task_id,
    ).order_by(models.TasksTracing.operate_time.desc()).all()

    result = []
    for t in tracings:
        d = tracing_to_dict(t)

        if t.operater_ID:
            user = db.query(models.User).filter(
                models.User.User_ID == t.operater_ID
            ).first()
            d["OperatorName"] = user.Name if user and user.Name else (
                user.Username if user else ""
            )
        else:
            d["OperatorName"] = ""

        result.append(d)

    return {
        "code": 200,
        "message": "获取任务跟踪记录成功",
        "data": result,
    }


@router.get("/{task_id}/works")
def get_task_works(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    works = get_work_subset(db, task.Workflow_ID)

    return {
        "code": 200,
        "message": "获取工作子集成功",
        "data": works,
    }


@router.post("/{task_id}/progress")
def add_task_progress(
    task_id: int,
    data: ProgressCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    task = db.query(models.Task).filter(
        models.Task.Task_ID == task_id,
        models.Task.del_flag == False,
    ).first()

    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    record = create_tracing_record(
        db,
        task_id,
        OPERATE_EDIT,
        task.Workflow_ID,
        current_user.User_ID,
        data.Notes,
    )

    db.commit()
    db.refresh(record)

    return {
        "code": 200,
        "message": "添加进度记录成功",
        "data": tracing_to_dict(record),
    }
