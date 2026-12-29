# Sources of the create fixtures

Each file is the body the named function returns, with values filled in.

| File | Source |
|---|---|
| image_models.json | backend/api/batch_image_generation_api.py:list_models |
| image_presets.json | backend/api/batch_image_generation_api.py:get_content_presets |
| image_validate.json | backend/api/batch_image_generation_api.py:validate_settings |
| image_queued_201.json | backend/api/batch_image_generation_api.py:generate_from_prompts (queue_prompts_batch) |
| image_unknown_model_400.json | backend/api/batch_image_generation_api.py:unknown_image_model_message via generate_from_prompts |
| image_status_failed.json | backend/api/batch_image_generation_api.py:get_batch_generation_status, failure from backend/services/job_types.py:describe_failure |
| video_models.json | backend/api/batch_video_generation_api.py:list_video_models |
| video_queued.json | backend/api/batch_video_generation_api.py:generate_text_to_video_batch, gpu from _gpu_queue_hint |
| video_not_installed_400.json | backend/api/batch_video_generation_api.py:_failure_response |
| video_comfyui_down_400.json | backend/api/batch_video_generation_api.py:_failure_response |
| video_status_running.json | backend/api/batch_video_generation_api.py:get_batch_status |
| video_queue.json | backend/services/batch_video_generator.py:list_queue via get_queue |
| audio_models.json | backend/services/audio_foundry_models.py:list_models (_hub_row, _minimax_row) |
| audio_not_running_503.json | backend/api/audio_foundry_api.py:_not_running |
| audio_needs_install_400.json | backend/api/audio_foundry_api.py:start_music |
| audio_job_202.json | the Audio Foundry sidecar's async answer, proxied by backend/api/audio_foundry_api.py:_proxy_generate |
| audio_job_done.json | backend/api/audio_foundry_api.py:job_status |
| plan_music.json | backend/api/audio_foundry_api.py:plan_music (sidecar /plan/music, read by AudioFoundryPage arrangeMusic) |
| plugin_start.json | backend/api/plugins_api.py:start_plugin |
| upscale_image_200.json | backend/api/upscaling_api.py:upscale_image |
| upscale_not_running_503.json | backend/api/upscaling_api.py:_start_upscaling_for_job |
| upscale_gpu_busy_409.json | backend/api/upscaling_api.py:upscale_image (backend/services/upscale_supervisor.py UpscaleGpuBusy) |
| upscale_models.json | backend/api/upscaling_api.py:list_models (plugins/upscaling/service/model_manager.py:list_models) |
| audio_voices.json | backend/api/audio_foundry_api.py:voices (the stopped-plugin answer, from audio_foundry_models.kokoro_voice_groups) |
| song_document_ace15.json | backend/api/files_api.py:get_document (Document.to_dict; metadata filed by the Audio Foundry song job), live answer for an ACE-Step 1.5 song made from the phone, path shortened |
| video_comfyui_not_installed_409.json | backend/api/batch_video_generation_api.py:_failure_response, failure from backend/services/job_types.py:describe_failure for video_model_registry.comfyui_not_installed_failure |
| audio_comfyui_not_installed_409.json | backend/api/audio_foundry_api.py:start_music (a MiniMax Music 3 model on a machine without ComfyUI) |
| comfyui_not_installable_409.json | backend/services/comfyui_update_service.py:refusal_body, with not_installed's answer for a kept older copy |
| comfyui_install_202.json | backend/api/plugins_api.py:comfyui_install_start (comfyui_update_service.get_status) |
| comfyui_install_status_succeeded.json | backend/api/plugins_api.py:comfyui_update_status (comfyui_update_service.get_status) |
