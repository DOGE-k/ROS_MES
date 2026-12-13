import json
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import models
from app.db.database import get_db

router = APIRouter()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "drawings")
os.makedirs(UPLOAD_DIR, exist_ok=True)


def drawing_to_dict(drawing: models.Drawing):
    return {
        "Drawing_id": drawing.Drawing_id,
        "Drawing_name": drawing.Drawingname,
        "Drawing_descript": drawing.Drawing_descript or "",
        "Drawing_file_address": drawing.Drawing_file_address or "",
        "Creator_id": drawing.Creator_id,
        "Create_time": str(drawing.Createtime) if drawing.Create_time else "",
        "Modify_time": str(drawing.Modifytime) if drawing.Modify_time else "",
        "latestVersionId": drawing.New_version_id,
        "Del_flag": drawing.Del_flag,
        "Notes": drawing.Notes or "",
    }


def version_to_dict(version: models.DrawingVersion):
    return {
        "Drawings_version_id": version.Drawings_version_id,
        "Drawing_id": version.Drawing_id,
        "Drawing_file_address": version.Drawing_file_address or "",
        "Creator_id": version.Creator_id,
        "Create_time": str(version.Createtime) if version.Create_time else "",
        "Modify_id": version.Modify_id,
        "Modify_time": str(version.Modifytime) if version.Modify_time else "",
        "Del_flag": version.Del_flag,
        "Notes": version.Notes or "",
    }


def extract_json_summary(json_data: dict) -> str:
    file_info = json_data.get("文件信息", {})
    if not file_info:
        return ""
    parts = []
    stp_path = file_info.get("STP文件路径", "")
    if stp_path:
        parts.append(f"STP文件路径: {stp_path}")
    cluster_threshold = file_info.get("聚类阈值(mm)", "")
    if cluster_threshold:
        parts.append(f"聚类阈值(mm): {cluster_threshold}")
    total_points = file_info.get("总坐标点数量", "")
    if total_points:
        parts.append(f"总坐标点数量: {total_points}")
    virtual_parts = file_info.get("虚拟部件数量", "")
    if virtual_parts:
        parts.append(f"虚拟部件数量: {virtual_parts}")
    return "; ".join(parts)


@router.get("/")
def list_drawings(
    keyword: str = None,
    for_tuning: bool = False,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    query = db.query(models.Drawing).filter(models.Drawing.Del_flag == FALSE)
    if keyword and keyword.strip():
        like_pattern = f"%{keyword.strip()}%"
        query = query.filter(
            models.Drawing.Drawing_name.ilike(like_pattern)
            | models.Drawing.Drawing_descript.ilike(like_pattern)
            | models.Drawing.Notes.ilike(like_pattern)
        )
    drawings = query.order_by(models.Drawing.Drawing_id.desc()).all()
    data = [drawing_to_dict(d) for d in drawings]
    if for_tuning:
        from app.ros.runtime_settings import runtime_settings
        data = [{**item, "drawingSource": "database"} for item in data]
        if runtime_settings.snapshot()["drawing_mode"] == "mock":
            data.insert(0, {"Drawing_id": None, "Drawing_name": "内置模拟图纸（无需导入）",
                            "Drawing_descript": "后端模拟示例，不是正式图纸记录", "Drawing_file_address": "",
                            "drawingSource": "builtin_mock", "simulated": True})
    return {
        "code": 200,
        "message": "获取图纸列表成功",
        "data": data,
    }


@router.get("/{drawing_id}")
def get_drawing(
    drawing_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    drawing = (
        db.query(models.Drawing)
        .filter(models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == FALSE)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    return {
        "code": 200,
        "message": "获取图纸详情成功",
        "data": drawing_to_dict(drawing),
    }


@router.get("/{drawing_id}/versions")
def get_drawing_versions(
    drawing_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    drawing = (
        db.query(models.Drawing)
        .filter(models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == FALSE)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    versions = (
        db.query(models.Drawings_version)
        .filter(models.DrawingVersion.Drawing_id == drawing_id)
        .order_by(models.DrawingVersion.Drawings_version_id.desc())
        .all()
    )
    return {
        "code": 200,
        "message": "获取版本列表成功",
        "data": [version_to_dict(v) for v in versions],
    }


@router.get("/{drawing_id}/file")
def get_drawing_file_content(
    drawing_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    drawing = (
        db.query(models.Drawing)
        .filter(models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == FALSE)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    file_path = drawing.Drawingfile
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="图纸文件不存在")

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        preview = content[:10000]
        return {
            "code": 200,
            "message": "获取文件内容成功",
            "data": {
                "content": preview,
                "fullLength": len(content),
                "truncated": len(content) > 10000,
            },
        }
    except Exception:
        raise HTTPException(status_code=500, detail="读取图纸文件失败")


@router.post("/import")
async def import_drawing(
    drawing_name: str = Form(...),
    drawing_description: str = Form(""),
    drawing_id: int = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if not drawing_name or not drawing_name.strip():
        raise HTTPException(status_code=400, detail="图纸名称不能为空")

    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="请上传 JSON 图纸文件")

    if not file.filename.lower().endswith(".json"):
        raise HTTPException(status_code=400, detail="仅支持 JSON 格式文件")

    content = await file.read()
    try:
        json_data = json.loads(content.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="JSON 文件格式不正确")

    summary_notes = extract_json_summary(json_data)
    if drawing_description and drawing_description.strip():
        user_notes = drawing_description.strip()
        if summary_notes:
            summary_notes = user_notes + " | " + summary_notes
        else:
            summary_notes = user_notes

    ext = os.path.splitext(file.filename)[1] or ".json"
    unique_name = f"{uuid.uuid4().hex}{ext}"
    file_path = os.path.join(UPLOAD_DIR, unique_name)
    # 路径穿越防护：ext 源自用户上传文件名，最终写入路径必须仍在上传目录内
    _base = os.path.realpath(UPLOAD_DIR)
    _target = os.path.realpath(file_path)
    try:
        if os.path.commonpath([_base, _target]) != _base:
            raise HTTPException(status_code=400, detail="非法的文件保存路径")
    except ValueError:
        raise HTTPException(status_code=400, detail="非法的文件保存路径")
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(json_data, f, ensure_ascii=False, indent=2)

    if drawing_id:
        drawing = (
            db.query(models.Drawing)
            .filter(models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == FALSE)
            .first()
        )
        if not drawing:
            raise HTTPException(status_code=404, detail="图纸不存在")

        drawing.Drawing_file_address = file_path
        drawing.Modify_time = datetime.now(timezone.utc)
        if drawing_description is not None:
            drawing.Drawing_descript = drawing_description.strip()
        if summary_notes:
            drawing.Notes = summary_notes

        version = models.DrawingVersion(
            Drawing_id=drawing.Drawing_id,
            Drawing_file_address=file_path,
            Creator_id=current_user.User_id,
            Modify_id=current_user.User_id,
            Notes=summary_notes,
        )
        db.add(version)
        db.flush()

        drawing.New_version_id = version.Drawings_version_id
        db.commit()
        db.refresh(drawing)

        return {
            "code": 200,
            "message": f"图纸 [{drawing.Drawingname}] 新版本导入成功",
            "data": drawing_to_dict(drawing),
        }
    else:
        drawing = models.Drawing(
            Drawing_name=drawing_name.strip(),
            Drawing_descript=drawing_description.strip() if drawing_description else "",
            Drawing_file_address=file_path,
            Creator_id=current_user.User_ID,
            Notes=summary_notes,
            New_version_id=1,
        )
        db.add(drawing)
        db.flush()

        version = models.DrawingVersion(
            Drawing_id=drawing.Drawing_id,
            Drawing_file_address=file_path,
            Creator_id=current_user.User_id,
            Modify_id=current_user.User_id,
            Notes=summary_notes,
        )
        db.add(version)
        db.flush()

        drawing.NewVersion_ID = version.DrawingsVersion_ID
        db.commit()
        db.refresh(drawing)

        return {
            "code": 200,
            "message": "图纸导入成功",
            "data": drawing_to_dict(drawing),
        }


@router.put("/{drawing_id}")
def update_drawing(
    drawing_id: int,
    drawing_name: str = Form(None),
    drawing_description: str = Form(None),
    notes: str = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    drawing = (
        db.query(models.Drawing)
        .filter(models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == FALSE)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    if drawing_name is not None:
        if not drawing_name.strip():
            raise HTTPException(status_code=400, detail="图纸名称不能为空")
        drawing.Drawing_name = drawing_name.strip()

    if drawing_description is not None:
        drawing.Drawing_descript = drawing_description.strip()

    if notes is not None:
        drawing.Notes = notes.strip()

    drawing.Modify_time = datetime.now(timezone.utc)
    db.commit()
    db.refresh(drawing)

    return {
        "code": 200,
        "message": "更新图纸信息成功",
        "data": drawing_to_dict(drawing),
    }


@router.delete("/{drawing_id}")
def delete_drawing(
    drawing_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    drawing = (
        db.query(models.Drawing)
        .filter(models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == FALSE)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    drawing.Del_flag = True
    drawing.Modify_time = datetime.now(timezone.utc)
    db.commit()

    return {
        "code": 200,
        "message": "删除图纸成功",
        "data": {"Drawing_id": drawing_id},
    }
