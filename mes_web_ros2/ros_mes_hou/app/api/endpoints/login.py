from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db import models
from app.core import security

router = APIRouter()


@router.post("/login")
def login_for_access_token(
    db: Session = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends()
):
    # 安全修复：已删除（软删除）的账号不允许登录
    user = db.query(models.User).filter(
        models.User.User_name == form_data.username,
        models.User.Del_flag == False,
    ).first()

    if not user or not security.verify_password(form_data.password, user.Password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.Is_lock:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该账号已被锁定，请联系管理员",
        )

    user.Lock_time = None
    db.commit()

    access_token_expires = timedelta(minutes=security.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = security.create_access_token(
        data={"sub": user.User_name},
        expires_delta=access_token_expires
    )

    headimage_url = f"/api/uploads/avatars/{user.Head_image}" if user.Head_image else ""

    return {
        "code": 200,
        "message": "登录成功",
        "data": {
            "account": user.User_name,
            "name": user.Name or user.User_name,
            "typeId": user.Type_id,
            "token": access_token,
            "tokenType": "bearer",
            "headImage": headimage_url,
            "updateTime": datetime.now().isoformat()
        }
    }
