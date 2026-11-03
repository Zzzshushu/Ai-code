"""管线 Controller：启动、轮询与采集平台暂停状态。"""
from fastapi import APIRouter, Depends, HTTPException

from hotpress.auth import get_current_user
from hotpress.schemas import PipelineRunIn
from hotpress.services import pipeline_service
from hotpress.services.pipeline_service import PIPELINE_PLATFORMS, _expand_pipeline_steps

router = APIRouter(tags=["pipeline"])


@router.post("/pipeline/run", status_code=202)
def run_pipeline(body: PipelineRunIn, _user: str = Depends(get_current_user)):
    stages = [stage.strip() for stage in body.stages if stage and stage.strip()]
    if not stages:
        stages = ["collect", "analysis", "content"]
    stages = [stage for stage in stages if stage in {"collect", "analysis", "content"}]
    steps = _expand_pipeline_steps(stages)
    if not steps:
        raise HTTPException(status_code=400, detail="没有选择可执行的步骤，请至少选择一项")
    return pipeline_service.start_job(
        steps=steps,
        limit=body.limit,
        top_n=body.top_n,
        platforms=body.platforms,
        min_match_score=body.min_match_score,
        generate_cover=body.generate_cover,
        continue_on_error=body.continue_on_error,
        remark=body.remark,
        allow_regenerate=body.allow_regenerate,
        max_regenerate_rounds=body.max_regenerate_rounds,
    )


@router.get("/pipeline/status/{job_id}")
def pipeline_status(job_id: str, _user: str = Depends(get_current_user)):
    snapshot = pipeline_service.get_job(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="这条执行任务不存在或已被清理")
    return snapshot


@router.get("/pipeline/active")
def active_pipeline(_user: str = Depends(get_current_user)):
    return {"job": pipeline_service.get_active_job()}


@router.post("/pipeline/resume/{job_id}")
def resume_pipeline(job_id: str, _user: str = Depends(get_current_user)):
    """从 SqliteSaver 检查点续跑未完成管线（同一 thread_id）。"""
    snapshot = pipeline_service.resume_job(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="没有可恢复的检查点（thread_id 不存在）")
    return snapshot


@router.get("/pipeline/platforms")
def list_pipeline_platform_states(_user: str = Depends(get_current_user)):
    """查看各采集平台的连续失败次数与暂停状态。"""
    return {"items": pipeline_service.list_platform_states()}


@router.post("/pipeline/platforms/{platform}/resume")
def resume_pipeline_platform(platform: str, _user: str = Depends(get_current_user)):
    """人工恢复被自动暂停的平台采集。"""
    if platform not in PIPELINE_PLATFORMS:
        raise HTTPException(status_code=400, detail="未知的采集平台")
    return pipeline_service.resume_platform(platform)