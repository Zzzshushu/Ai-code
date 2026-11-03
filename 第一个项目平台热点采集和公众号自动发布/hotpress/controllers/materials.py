"""素材 Controller。"""
from datetime import date as Date

from fastapi import APIRouter, Depends, Query

from hotpress.auth import get_current_user
from hotpress.services import material_service

router = APIRouter(tags=["materials"])


@router.get("/materials")
def list_materials(
    platform: str | None = None,
    domain: str | None = None,
    date: Date | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _user: str = Depends(get_current_user),
):
    return material_service.list_materials(platform, domain, date, page, size)


@router.delete("/materials/all")
def remove_all_materials(_user: str = Depends(get_current_user)):
    return material_service.delete_all()


@router.delete("/materials/{material_id}")
def remove_material(material_id: int, _user: str = Depends(get_current_user)):
    return material_service.delete(material_id)