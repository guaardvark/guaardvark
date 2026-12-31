"""Celery entry points for long shots (backend/services/long_shot.py).

Each stage runs only for the claim that queued it: a message delivered again
after its take was stopped, failed or started over (a worker that died holds
its message unacknowledged, and Redis hands it out later) does nothing.
"""

from __future__ import annotations

import logging

from celery import Celery
from flask import current_app

logger = logging.getLogger(__name__)


def create_long_shot_tasks(celery_app: Celery):
    from backend.services import long_shot

    def _claimed(task, project_id: str) -> bool:
        if long_shot.claimed_by(project_id, task.request.id):
            return True
        logger.info("long shot %s: task %s (%s) no longer holds the take; nothing done",
                    project_id, task.request.id, task.name)
        return False

    @celery_app.task(bind=True, name="long_shot.plan")
    def plan_task(self, project_id: str):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_plan(project_id)

    @celery_app.task(bind=True, name="long_shot.keyframes")
    def keyframes_task(self, project_id: str, only=None):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_keyframes(project_id, only=only)

    @celery_app.task(bind=True, name="long_shot.segments")
    def segments_task(self, project_id: str, only=None, join_after: bool = True):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_segments(project_id, only=only, join_after=join_after)

    @celery_app.task(bind=True, name="long_shot.clips")
    def clips_task(self, project_id: str, only=None, redo=None):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_clips(project_id, only=only, redo=redo)

    @celery_app.task(bind=True, name="long_shot.finish")
    def finish_task(self, project_id: str, gpu: bool = True, asked: bool = False):
        # A stitch of stored clips; it claims no stage. long_shot.start_finish chooses the worker: the
        # render worker when it may paint mouths or smooth (GPU, each under its own lease), the main
        # worker with gpu=False beside the take's own clip run. asked: a person pressed Finish.
        with current_app.app_context():
            try:
                long_shot.finish_clips(project_id, gpu=gpu, asked=asked)
            except long_shot.LongShotError as e:
                logger.info("long shot %s: nothing stitched: %s", project_id, e)

    @celery_app.task(bind=True, name="long_shot.between")
    def between_task(self, project_id: str, index: int, direction: str = "right"):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_between(project_id, index, direction)

    @celery_app.task(bind=True, name="long_shot.restyle")
    def restyle_task(self, project_id: str, index: int):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_restyle(project_id, index)

    @celery_app.task(bind=True, name="long_shot.join")
    def join_task(self, project_id: str, blend_frames=None):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_join(project_id, blend_frames=blend_frames)

    @celery_app.task(bind=True, name="long_shot.make")
    def make_task(self, project_id: str):
        with current_app.app_context():
            if _claimed(self, project_id):
                long_shot.run_all(project_id)

    @celery_app.task(bind=True, name="long_shot.bridge")
    def bridge_task(self, bridge_id: str):
        from backend.services import clip_bridge
        with current_app.app_context():
            if clip_bridge.claimed_by(bridge_id, self.request.id):
                clip_bridge.run(bridge_id)
            else:
                logger.info("bridge %s: task %s no longer holds the bridge; nothing done",
                            bridge_id, self.request.id)

    return {"bridge": bridge_task, "make": make_task, "clips": clips_task, "finish": finish_task, "between": between_task, "restyle": restyle_task, "plan": plan_task, "keyframes": keyframes_task, "segments": segments_task, "join": join_task}
