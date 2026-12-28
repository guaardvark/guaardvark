# Sources of the studio fixtures

Every file but one is written by `mobile/android/tools/make_studio_fixtures.py`: the answer the named route gave through the backend's Flask test client, with the stubs of `backend/tests/api/test_remote_client_contract.py` behind it. Regenerate them with that tool after a backend change to these routes, never by hand; StudioApiTest then shows what the app's models no longer read.

| File | Source |
|---|---|
| varkvid_status.json | backend/api/varkvid_api.py:status_route (services/varkvid/service.py:status) |
| varkvid_plan_202.json | backend/api/varkvid_api.py:plan_route (services/tool_jobs.py:_Job.snapshot) |
| varkvid_make_202.json | backend/api/varkvid_api.py:make_route (service.py:_submit adds progress_key and run_id) |
| varkvid_brief_too_short_400.json | backend/api/varkvid_api.py:plan_route (service.py:check_request) |
| varkvid_cannot_render_400.json | backend/api/varkvid_api.py:run_render_route (service.py:render_blocker) |
| varkvid_runs.json | backend/api/varkvid_api.py:runs_route (service.py:_describe) |
| varkvid_run_review.json | backend/api/varkvid_api.py:run_route, a plan kept for review |
| varkvid_run_not_found_404.json | backend/api/varkvid_api.py:run_route |
| varkvid_progress_idle.json, varkvid_progress_draw.json | backend/api/varkvid_api.py:progress_route (service.py:_set_progress) |
| tooljob_plan_done.json | backend/api/tools_api.py:tool_job_status; result.output is the plan (service.py:_write_plan) |
| tooljob_make_review_done.json | the same route; result as service.py:_plan_then leaves it for review |
| tooljob_make_rendered_done.json | the same route; result as service.py:_render_kept leaves it |
| tooljob_render_done.json | the same route; result.output is the run (service.py:_render_all) |
| tooljob_failed.json | the same route; a job whose ToolResult failed |
| tooljob_waiting_for_gpu.json | the same route; a running job with a GPU wait note reads "queued" |
| tooljob_restarted_404.json | backend/api/tools_api.py:tool_job_status (tool_jobs.py:missing) |
| long_take_created_202.json | backend/api/long_shot_api.py:create (_dispatch, _view) |
| long_take_running.json | backend/api/long_shot_api.py:get_one, the plan stage running with a heartbeat |
| long_take_done.json | backend/api/long_shot_api.py:get_one, a planned and joined take |
| long_takes.json | backend/api/long_shot_api.py:list_all (limits.lengths cut to two) |
| long_take_running_409.json, long_take_not_found_404.json | backend/api/long_shot_api.py:_error |
| long_take_deleted.json | backend/api/long_shot_api.py:delete |
| gif_limits.json | backend/api/video_gif_api.py:gif_limits (services/video_to_gif.py:limits_dict) |
| gif_probe.json | backend/api/video_gif_api.py:probe (video_to_gif.py:suggest_gif, aspect_choices) |
| gif_made_201.json | backend/api/video_gif_api.py:convert (video_to_gif.py:make_gif, models.py:Document.to_dict) |
| gif_invalid_field_400.json, gif_not_a_video_400.json | backend/api/video_gif_api.py:convert |
| audio_job_music3_done.json, audio_job_music3_failed.json | backend/api/audio_foundry_api.py:job_status, a MiniMax Music 3 job |
| audio_job_done_mp3.json | By hand: plugins/audio_foundry/service/jobs.py:Job.public with the result of service/app.py:_finalize and the meta of backends/music_gen_acestep.py, proxied unchanged by backend/api/audio_foundry_api.py:job_status |
| image3d_capabilities.json | backend/api/image_to_3d_api.py:capabilities, the model pack installed and ComfyUI running |
| image3d_models.json | backend/api/image_to_3d_api.py:models (cut to two) |
| image3d_model_moves.json | backend/api/image_to_3d_api.py:models, one figure after image_to_3d.py:add_moves |
| image3d_capabilities_moves.json | backend/api/image_to_3d_api.py:capabilities, with the skeleton model installed and the picture-to-3D pack not |
