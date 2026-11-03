"""素材 Service。"""
from hotpress.repositories import source_repo
from hotpress.services import management_service
from hotpress.services.errors import NotFoundError


def list_materials(platform=None, domain=None, date=None, page=1, size=20) -> dict:
    return source_repo.list_materials(platform, domain, date, page, size)


def delete_all() -> dict:
    return management_service.delete_all_materials()


def delete(material_id: int) -> dict:
    result = management_service.delete_material(material_id)
    if not result["deleted"]:
        raise NotFoundError("素材不存在或已经被删除")
    return result