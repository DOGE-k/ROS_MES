import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import models
from app.db.database import get_db

work_router = APIRouter()
workflow_router = APIRouter()


def work_to_dict(work: models.Work):
    module_id = work.Module_ID
    return {
        "Work_id": work.Work_id,
        "Work_name": work.Work_name,
        "Work_descript": work.Work_descript or "",
        "Drawing_id": work.Drawing_id,
        "Module_id": Module_id,
        "Device_id": Module_id,
        "Unit_id": work.Unit_id,
        "Sensor_id": work.Sensor_id,
        "Data": work.Data or "",
        "Creator_id": work.Creator_id,
        "Create_time": str(work.Create_time) if work.Create_time else "",
        "Modify_time": str(work.Modify_time) if work.Modify_time else "",
        "Del_flag": work.Del_flag,
        "Notes": work.Notes or "",
    }


def workflow_to_dict(wf: models.Workflow):
    return {
        "Workflow_id": wf.Workflow_id,
        "Workflow_name": wf.Workflow_name,
        "Workflow_descript": wf.Workflow_descript or "",
        "Creator_id": wf.Creator_id,
        "Create_time": str(wf.Create_time) if wf.Create_time else "",
        "Modify_time": str(wf.Modify_time) if wf.Modify_time else "",
        "Del_flag": wf.Del_flag,
        "Notes": wf.Notes or "",
    }


def relation_to_dict(rel: models.WorkFlowRelation):
    return {
        "Work_flow_relation_id": rel.Work_flow_relation_id,
        "Workflow_id": rel.Workflow_id,
        "Work_id": rel.Work_id,
        "Flow_seq": rel.Flow_seq,
        "Creator_id": rel.Creator_id,
        "Create_time": str(rel.Create_time) if rel.Create_time else "",
        "Modify_time": str(rel.Modify_time) if rel.Modify_time else "",
        "Del_flag": rel.Del_flag,
        "Notes": rel.Notes or "",
    }


# ==================== 工作接口 ====================


@work_router.post("/create")
def create_work(
    Workname: str,
    WorkDescript: str = "",
    Drawing_ID: int = None,
    Module_ID: int = None,
    Device_id: int = None,
    unit_id: int = None,
    sensor_id: int = None,
    data: str = "",
    Notes: str = "",
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if not Workname or not Workname.strip():
        raise HTTPException(status_code=400, detail="工作名称不能为空")

    if data and data.strip():
        try:
            json.loads(data)
        except (json.JSONDecodeError, ValueError):
            raise HTTPException(status_code=400, detail="data 字段不是合法的 JSON 格式")

    work = models.Work(
        Work_name=Workname.strip(),
        Work_descript=WorkDescript.strip() if WorkDescript else "",
        Drawing_id=Drawing_ID,
        Module_id=Module_ID if Module_ID is not None else Device_id,
        Unit_id=unit_id,
        Sensor_id=sensor_id,
        Data=data,
        Creator_id=current_user.User_ID,
        Notes=Notes.strip() if Notes else "",
    )
    db.add(work)
    db.commit()
    db.refresh(work)

    return {
        "code": 200,
        "message": "新建工作成功",
        "data": work_to_dict(work),
    }


@work_router.get("/list")
def list_works(
    keyword: str = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.Work).filter(models.Work.del_flag == False)
    if keyword and keyword.strip():
        like_pattern = f"%{keyword.strip()}%"
        query = query.filter(models.Work.Workname.ilike(like_pattern))
    works = query.order_by(models.Work.Work_ID.asc()).all()
    return {
        "code": 200,
        "message": "获取工作列表成功",
        "data": [work_to_dict(w) for w in works],
    }


@work_router.put("/{work_id}")
def update_work(
    work_id: int,
    Workname: str = None,
    WorkDescript: str = None,
    Drawing_ID: int = None,
    Module_ID: int = None,
    Device_id: int = None,
    unit_id: int = None,
    sensor_id: int = None,
    data: str = None,
    Notes: str = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    work = (
        db.query(models.Work)
        .filter(models.Work.Work_id == work_id, models.Work.Del_flag == FALSE)
        .first()
    )
    if not work:
        raise HTTPException(status_code=404, detail="工作不存在")

    if Workname is not None:
        if not Workname.strip():
            raise HTTPException(status_code=400, detail="工作名称不能为空")
        work.Work_name = Workname.strip()

    if WorkDescript is not None:
        work.Work_descript = WorkDescript.strip()

    if Drawing_ID is not None:
        work.Drawing_id = Drawing_ID

    if Module_ID is not None:
        work.Module_id = Module_ID
    elif Device_id is not None:
        work.Module_id = Device_id

    if unit_id is not None:
        work.Unit_id = unit_id

    if sensor_id is not None:
        work.Sensor_id = sensor_id

    if data is not None:
        if data.strip():
            try:
                json.loads(data)
            except (json.JSONDecodeError, ValueError):
                raise HTTPException(status_code=400, detail="data 字段不是合法的 JSON 格式")
        work.Data = data

    if Notes is not None:
        work.Notes = Notes.strip()

    work.Modify_time = datetime.now(timezone.utc)
    db.commit()
    db.refresh(work)

    return {
        "code": 200,
        "message": "更新工作成功",
        "data": work_to_dict(work),
    }


@work_router.delete("/{work_id}")
def delete_work(
    work_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    work = (
        db.query(models.Work)
        .filter(models.Work.Work_id == work_id, models.Work.Del_flag == FALSE)
        .first()
    )
    if not work:
        raise HTTPException(status_code=404, detail="工作不存在")

    work.Del_flag = True
    work.Modify_time = datetime.now(timezone.utc)
    db.commit()

    return {
        "code": 200,
        "message": "删除工作成功",
        "data": {"Work_id": work_id},
    }


# ==================== 工作流接口 ====================


@workflow_router.post("/create")
def create_workflow(
    Workflowname: str,
    WorkflowDescript: str = "",
    Notes: str = "",
    work_ids: str = "[]",
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if not Workflowname or not Workflowname.strip():
        raise HTTPException(status_code=400, detail="工作流名称不能为空")

    wf = models.Workflow(
        Workflow_name=Workflowname.strip(),
        Workflow_descript=WorkflowDescript.strip() if WorkflowDescript else "",
        Creator_id=current_user.User_ID,
        Notes=Notes.strip() if Notes else "",
    )
    db.add(wf)
    db.flush()

    try:
        work_id_list = json.loads(work_ids)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="work_ids 格式错误")

    if not isinstance(work_id_list, list):
        raise HTTPException(status_code=400, detail="work_ids 应为数组")

    for seq, wid in enumerate(work_id_list, start=1):
        relation = models.WorkFlowRelation(
            Workflow_id=wf.Workflow_ID,
            Work_id=wid,
            Flow_seq=seq,
            Creator_id=current_user.User_ID,
        )
        db.add(relation)

    db.commit()
    db.refresh(wf)

    return {
        "code": 200,
        "message": "创建工作流成功",
        "data": workflow_to_dict(wf),
    }


@workflow_router.get("/list")
def list_workflows(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.Workflow).filter(models.Workflow.del_flag == False)
    workflows = query.order_by(models.Workflow.Workflow_ID.asc()).all()

    result = []
    for wf in workflows:
        wf_dict = workflow_to_dict(wf)
        work_count = (
            db.query(models.WorkFlowRelation)
            .filter(
                models.WorkFlowRelation.Workflow_id == wf.Workflow_id,
                models.WorkFlowRelation.Del_flag == FALSE,
            )
            .count()
        )
        wf_dict["work_count"] = work_count
        result.append(wf_dict)

    return {
        "code": 200,
        "message": "获取工作流列表成功",
        "data": result,
    }


@workflow_router.get("/{workflow_id}")
def get_workflow(
    workflow_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    wf = (
        db.query(models.Workflow)
        .filter(
            models.Workflow.Workflow_id == workflow_id,
            models.Workflow.Del_flag == FALSE,
        )
        .first()
    )
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")

    relations = (
        db.query(models.WorkFlowRelation)
        .filter(
            models.WorkFlowRelation.Workflow_id == workflow_id,
            models.WorkFlowRelation.Del_flag == FALSE,
        )
        .order_by(models.WorkFlowRelation.flow_seq)
        .all()
    )

    work_list = []
    for rel in relations:
        work = db.query(models.Work).filter(models.Work.Work_id == rel.Work_id).first()
        if work:
            work_info = work_to_dict(work)
            work_info["flow_seq"] = rel.flow_seq
            work_list.append(work_info)
        else:
            work_list.append({
                "Work_id": rel.Work_id,
                "Work_name": "(已删除)",
                "Flow_seq": rel.Flow_seq,
            })

    wf_dict = workflow_to_dict(wf)
    wf_dict["works"] = work_list

    return {
        "code": 200,
        "message": "获取工作流详情成功",
        "data": wf_dict,
    }


@workflow_router.put("/{workflow_id}")
def update_workflow(
    workflow_id: int,
    Workflowname: str = None,
    WorkflowDescript: str = None,
    Notes: str = None,
    work_ids: str = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    wf = (
        db.query(models.Workflow)
        .filter(
            models.Workflow.Workflow_id == workflow_id,
            models.Workflow.Del_flag == FALSE,
        )
        .first()
    )
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")

    if Workflowname is not None:
        if not Workflowname.strip():
            raise HTTPException(status_code=400, detail="工作流名称不能为空")
        wf.Workflow_name = Workflowname.strip()

    if WorkflowDescript is not None:
        wf.Workflow_descript = WorkflowDescript.strip()

    if Notes is not None:
        wf.Notes = Notes.strip()

    wf.Modify_time = datetime.now(timezone.utc)

    if work_ids is not None:
        try:
            work_id_list = json.loads(work_ids)
        except (json.JSONDecodeError, ValueError):
            raise HTTPException(status_code=400, detail="work_ids 格式错误")

        if not isinstance(work_id_list, list):
            raise HTTPException(status_code=400, detail="work_ids 应为数组")

        old_relations = (
            db.query(models.WorkFlowRelation)
            .filter(models.WorkFlowRelation.Workflow_id == workflow_id)
            .all()
        )
        for rel in old_relations:
            rel.Del_flag = True
            rel.Modify_time = datetime.now(timezone.utc)

        for seq, wid in enumerate(work_id_list, start=1):
            relation = models.WorkFlowRelation(
                Workflow_id=wf.Workflow_ID,
                Work_id=wid,
                Flow_seq=seq,
                Creator_id=current_user.User_id,
            )
            db.add(relation)

    db.commit()
    db.refresh(wf)

    return {
        "code": 200,
        "message": "更新工作流成功",
        "data": workflow_to_dict(wf),
    }


@workflow_router.delete("/{workflow_id}")
def delete_workflow(
    workflow_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    wf = (
        db.query(models.Workflow)
        .filter(
            models.Workflow.Workflow_id == workflow_id,
            models.Workflow.Del_flag == False,
        )
        .first()
    )
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")

    wf.Del_flag = True
    wf.Modify_time = datetime.now(timezone.utc)

    relations = (
        db.query(models.WorkFlowRelation)
        .filter(models.WorkFlowRelation.Workflow_id == workflow_id)
        .all()
    )
    for rel in relations:
        rel.Del_flag = True
        rel.Modify_time = datetime.now(timezone.utc)

    db.commit()

    return {
        "code": 200,
        "message": "删除工作流成功",
        "data": {"Workflow_id": workflow_id},
    }
