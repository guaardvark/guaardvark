"""Celery entry points for long shots (backend/services/long_shot.py)."""

from __future__ import annotations

from celery import Celery
from flask import current_app


def create_long_shot_tasks(celery_app: Celery):
    from backend.services import long_shot

    @celery_app.task(name="long_shot.plan")
    def plan_task(project_id: str):
        with current_app.app_context():
            long_shot.run_plan(project_id)

    @celery_app.task(name="long_shot.keyframes")
    def keyframes_task(project_id: str, only=None):
        with current_app.app_context():
            long_shot.run_keyframes(project_id, only=only)

    @celery_app.task(name="long_shot.segments")
    def segments_task(project_id: str, only=None, join_after: bool = True):
        with current_app.app_context():
            long_shot.run_segments(project_id, only=only, join_after=join_after)

    @celery_app.task(name="long_shot.join")
    def join_task(project_id: str, blend_frames=None):
        with current_app.app_context():
            long_shot.run_join(project_id, blend_frames=blend_frames)

    @celery_app.task(name="long_shot.make")
    def make_task(project_id: str):
        with current_app.app_context():
            long_shot.run_all(project_id)

    @celery_app.task(name="long_shot.bridge")
    def bridge_task(bridge_id: str):
        from backend.services import clip_bridge
        with current_app.app_context():
            clip_bridge.run(bridge_id)

    return {"bridge": bridge_task, "make": make_task, "plan": plan_task, "keyframes": keyframes_task, "segments": segments_task, "join": join_task}
