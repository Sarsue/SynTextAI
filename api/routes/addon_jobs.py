"""Watch and stop add-on jobs (api/addon/jobs.py), for the pages that start them.

Both handlers go through the toolbox, which answers "not found" to anyone who
cannot read the job's workspace and lets only the person who started a job, or
someone who may delete documents there, stop it.
"""
from fastapi import APIRouter

from ..addon import jobs, signed_in
from ..addon.context import Context

addon_jobs_router = APIRouter(prefix="/api/v1/addon-jobs", tags=["add-on jobs"])


@addon_jobs_router.get("/{job_id}")
async def get_addon_job(job_id: str, ctx: Context = signed_in):
    """A job's status, progress, and what it made."""
    return await jobs.get(ctx, job_id)


@addon_jobs_router.post("/{job_id}/stop")
async def stop_addon_job(job_id: str, ctx: Context = signed_in):
    """Stop a job; anything it saved is removed."""
    return await jobs.stop(ctx, job_id)
