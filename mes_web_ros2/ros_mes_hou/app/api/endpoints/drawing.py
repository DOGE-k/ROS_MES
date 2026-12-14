import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.db import models
from app.db.database import get_db
from app.services.drawing_preview import DrawingPreviewError, PreviewDependencyError, build_drawing_preview

router = APIRouter()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "drawings")
os.makedirs(UPLOAD_DIR, exist_ok=True)


def drawing_to_dict(drawing: models.Drawing):
    return {
        "drawingId": drawing.Drawing_ID,
        "drawingName": drawing.Drawingname,
        "drawingDescription": drawing.Drawingdescripte or "",
        "drawingFile": drawing.Drawingfile or "",
        "creatorId": drawing.Creator_ID,
        "createTime": str(drawing.Createtime) if drawing.Createtime else "",
        "modifyTime": str(drawing.Modifytime) if drawing.Modifytime else "",
        "latestVersionId": drawing.NewVersion_ID,
        "delFlag": drawing.del_flag,
        "notes": drawing.Notes or "",
    }


def version_to_dict(version: models.DrawingVersion):
    return {
        "versionId": version.DrawingsVersion_ID,
        "drawingId": version.Drawing_ID,
        "drawingFile": version.Drawingfile or "",
        "creatorId": version.Creator_ID,
        "createTime": str(version.Createtime) if version.Createtime else "",
        "modifyId": version.Modify_ID,
        "modifyTime": str(version.Modifytime) if version.Modifytime else "",
        "delFlag": version.del_flag,
        "notes": version.Notes or "",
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
    query = db.query(models.Drawing).filter(models.Drawing.del_flag == False)
    if keyword and keyword.strip():
        like_pattern = f"%{keyword.strip()}%"
        query = query.filter(
            models.Drawing.Drawingname.ilike(like_pattern)
            | models.Drawing.Drawingdescripte.ilike(like_pattern)
            | models.Drawing.Notes.ilike(like_pattern)
        )
    drawings = query.order_by(models.Drawing.Drawing_ID.desc()).all()
    data = [drawing_to_dict(d) for d in drawings]
    if for_tuning:
        from app.ros.runtime_settings import runtime_settings
        data = [{**item, "drawingSource": "database"} for item in data]
        if runtime_settings.snapshot()["drawing_mode"] == "mock":
            data.insert(0, {"drawingId": None, "drawingName": "内置模拟图纸（无需导入）",
                            "drawingDescription": "后端模拟示例，不是正式图纸记录", "drawingFile": "",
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
        .filter(models.Drawing.Drawing_ID == drawing_id, models.Drawing.del_flag == False)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    return {
        "code": 200,
        "message": "获取图纸详情成功",
        "data": drawing_to_dict(drawing),
    }


@router.get("/{drawing_id}/preview-3d")
def get_drawing_preview_3d(
    drawing_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if not -(2**63) <= drawing_id < 2**63:
        raise HTTPException(404, "图纸不存在")
    drawing = db.query(models.Drawing).filter(
        models.Drawing.Drawing_id == drawing_id, models.Drawing.Del_flag == False
    ).first()
    if not drawing:
        raise HTTPException(404, "图纸不存在")

    address = drawing.Drawing_file_address
    if drawing.New_version_id is not None:
        version = db.query(models.DrawingVersion).filter(
            models.DrawingVersion.Drawings_version_id == drawing.New_version_id,
            models.DrawingVersion.Drawing_id == drawing_id,
            models.DrawingVersion.Del_flag == False,
        ).first()
        if not version or version.Drawing_file_address != address:
            raise HTTPException(404, "图纸版本不存在或与当前图纸不一致")

    try:
        path = Path(address or "")
        if path.anchor.startswith("\\\\") or ".." in path.parts or ":" in str(path)[len(path.drive):]:
            raise HTTPException(404, "图纸文件不存在")
        if not path.is_absolute():
            path = Path(settings.PROJECT_ROOT) / path
        # 先排除目录外地址，再验证真实路径，避免通过子目录链接越界。
        roots = (Path(UPLOAD_DIR), Path(settings.PROJECT_ROOT) / "Drawing")
        root = next((root for root in roots if path.is_relative_to(root)), None)
        if root is None:
            raise HTTPException(404, "图纸文件不存在")
        path = path.resolve(strict=True)
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise HTTPException(404, "图纸文件不存在")
        with path.open(encoding="utf-8-sig") as file:
            payload = json.load(file)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "图纸 JSON 格式不正确") from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(404, "图纸文件不存在或无法读取") from exc

    try:
        preview = build_drawing_preview(payload, settings)
    except PreviewDependencyError as exc:
        raise HTTPException(503, str(exc)) from exc
    except DrawingPreviewError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "code": 200,
        "message": "获取图纸 3D 预览成功",
        "data": {
            "drawing_id": drawing.Drawing_id,
            "drawing_name": drawing.Drawing_name or "",
            "is_simulated_preview": True,
            **preview,
        },
    }


@router.get("/{drawing_id}/versions")
def get_drawing_versions(
    drawing_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    drawing = (
        db.query(models.Drawing)
        .filter(models.Drawing.Drawing_ID == drawing_id, models.Drawing.del_flag == False)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    versions = (
        db.query(models.DrawingVersion)
        .filter(models.DrawingVersion.Drawing_ID == drawing_id)
        .order_by(models.DrawingVersion.DrawingsVersion_ID.desc())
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
        .filter(models.Drawing.Drawing_ID == drawing_id, models.Drawing.del_flag == False)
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
            .filter(models.Drawing.Drawing_ID == drawing_id, models.Drawing.del_flag == False)
            .first()
        )
        if not drawing:
            raise HTTPException(status_code=404, detail="图纸不存在")

        drawing.Drawingfile = file_path
        drawing.Modifytime = datetime.now(timezone.utc)
        if drawing_description is not None:
            drawing.Drawingdescripte = drawing_description.strip()
        if summary_notes:
            drawing.Notes = summary_notes

        version = models.DrawingVersion(
            Drawing_ID=drawing.Drawing_ID,
            Drawingfile=file_path,
            Creator_ID=current_user.User_ID,
            Modify_ID=current_user.User_ID,
            Notes=summary_notes,
        )
        db.add(version)
        db.flush()

        drawing.NewVersion_ID = version.DrawingsVersion_ID
        db.commit()
        db.refresh(drawing)

        return {
            "code": 200,
            "message": f"图纸 [{drawing.Drawingname}] 新版本导入成功",
            "data": drawing_to_dict(drawing),
        }
    else:
        drawing = models.Drawing(
            Drawingname=drawing_name.strip(),
            Drawingdescripte=drawing_description.strip() if drawing_description else "",
            Drawingfile=file_path,
            Creator_ID=current_user.User_ID,
            Notes=summary_notes,
            NewVersion_ID=1,
        )
        db.add(drawing)
        db.flush()

        version = models.DrawingVersion(
            Drawing_ID=drawing.Drawing_ID,
            Drawingfile=file_path,
            Creator_ID=current_user.User_ID,
            Modify_ID=current_user.User_ID,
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
        .filter(models.Drawing.Drawing_ID == drawing_id, models.Drawing.del_flag == False)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    if drawing_name is not None:
        if not drawing_name.strip():
            raise HTTPException(status_code=400, detail="图纸名称不能为空")
        drawing.Drawingname = drawing_name.strip()

    if drawing_description is not None:
        drawing.Drawingdescripte = drawing_description.strip()

    if notes is not None:
        drawing.Notes = notes.strip()

    drawing.Modifytime = datetime.now(timezone.utc)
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
        .filter(models.Drawing.Drawing_ID == drawing_id, models.Drawing.del_flag == False)
        .first()
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="图纸不存在")

    drawing.del_flag = True
    drawing.Modifytime = datetime.now(timezone.utc)
    db.commit()

    return {
        "code": 200,
        "message": "删除图纸成功",
        "data": {"drawingId": drawing_id},
    }
