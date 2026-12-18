"""Chat sessions and history: the session list, a session's messages,
deleting one chat or all of them, and the pictures attached to chats.

The routes keep the /api/enhanced-chat prefix their clients use (the web UI,
the CLI and the mobile app). Chat turns themselves start at
/api/chat/unified (backend/api/unified_chat_api.py).
"""

import logging
import os
import uuid
from datetime import datetime
from typing import Dict, List, Optional

from flask import Blueprint, jsonify, request, send_file

from backend.utils.clock import iso_local
from backend.utils.db_utils import ensure_db_session_cleanup
from backend.utils.display_paths import display_params
from backend.utils.path_guard import contained_path
from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

enhanced_chat_bp = Blueprint("enhanced_chat", __name__, url_prefix="/api/enhanced-chat")



def _save_message(session_id: str, role: str, content: str, project_id: int = None,
                  extra_data: dict = None) -> Optional[int]:
    """Write one chat message row. Returns its id, or None when it was not saved."""
    from backend.models import db, LLMMessage
    from backend.utils.db_utils import safe_db_commit, safe_db_rollback

    if not session_id or not role or not content:
        logger.warning(f"Invalid message data: session_id={session_id}, role={role}, "
                       f"content_length={len(content) if content else 0}")
        return None
    try:
        message = LLMMessage(session_id=session_id, project_id=project_id, role=role,
                             content=content, extra_data=extra_data, timestamp=datetime.now())
        db.session.add(message)
        if safe_db_commit(f"save_message_{session_id}"):
            return message.id
        logger.error(f"Failed to commit message for session {session_id}")
    except Exception as db_error:
        logger.error(f"Database error saving message for session {session_id}: {db_error}")
        safe_db_rollback(f"save_message_{session_id}")
    return None


@enhanced_chat_bp.route("/<session_id>/history", methods=["GET"])
def get_chat_history(session_id: str):
    """Get chat history for a session"""
    try:
        from flask import request
        from backend.models import db, LLMMessage

        # Get query parameters
        limit = int(request.args.get('limit', 50))
        before_id = request.args.get('before_id')

        # Reading creates nothing: a session that does not exist yet has no
        # messages, and whatever saves its first message creates it.
        query = db.session.query(LLMMessage).filter(
            LLMMessage.session_id == session_id
        ).order_by(LLMMessage.timestamp.desc())

        # Apply before_id filter if provided
        if before_id:
            try:
                before_message = db.session.get(LLMMessage, int(before_id))
                if before_message:
                    query = query.filter(LLMMessage.timestamp < before_message.timestamp)
            except (ValueError, TypeError):
                logger.warning(f"Invalid before_id: {before_id}")

        # Get total count
        total_count = query.count()

        # Apply limit and get messages
        messages = query.limit(limit).all()
        # A clip that finished while no one was waiting for it lands now.
        from backend.services.chat_media_followup import resolve_history
        resolve_history(messages)

        # Convert to frontend format
        formatted_messages = []
        for msg in reversed(messages):  # Reverse to get chronological order
            msg_data = {
                "id": str(msg.id),
                # The row id as a number: what a thumb names (ChatPage, MessageItem).
                "message_id": msg.id,
                "role": msg.role,
                "content": msg.content,
                "timestamp": iso_local(msg.timestamp)
            }
            # Flatten extra_data fields into message for frontend rendering.
            # imageUrl is the turn's primary picture; imageUrls lists every
            # picture of a multi-picture turn, in the order they were attached.
            if msg.extra_data and isinstance(msg.extra_data, dict):
                flattened = ('imageUrl', 'imageUrls', 'imageFileName', 'messageType',
                             'relatedImageUrl', 'imageAnalysis', 'analysisDetails',
                             'generatedImages', 'agentThinkingSteps',
                             'orchestratorPlan', 'orchestratorPlanId',
                             'pendingMedia')
                for key in flattened:
                    if key in msg.extra_data:
                        msg_data[key] = msg.extra_data[key]
                # Restore tool call steps for unified chat rendering
                if 'steps' in msg.extra_data:
                    # Stored with the real paths the tools ran on; shown the
                    # way the live chat:tool_call event shows them.
                    msg_data['toolCalls'] = display_params(msg.extra_data['steps'])
                    msg_data['isUnifiedChat'] = True
                # Every other saved field (feedback, thinking, verified,
                # provenance, ...) as extra_data, where the chat page reads it
                # after a refresh.
                rest = {k: v for k, v in msg.extra_data.items()
                        if k not in flattened and k != 'steps'}
                if rest:
                    msg_data['extra_data'] = display_params(rest)
            formatted_messages.append(msg_data)

        # Check if there are more messages
        has_more = total_count > len(messages)

        # Retrieve active orchestrator plan if exists
        from backend.services.orchestrator_service import get_orchestrator
        orchestrator = get_orchestrator()
        active_plan_id = orchestrator._session_to_plan_id.get(session_id)
        active_plan = None
        if active_plan_id:
            plan = orchestrator._active_plans.get(active_plan_id)
            if plan:
                active_plan = orchestrator._serialize_plan(plan)

        logger.info(f"Retrieved {len(formatted_messages)} messages for session {session_id} (total: {total_count})")

        from backend.utils.screenshot_urls import sign_screenshot_urls

        # Screenshot links are signed as they go out, so messages saved before
        # a secret change (or before links were signed) still show them.
        return jsonify({
            "messages": sign_screenshot_urls(formatted_messages),
            "has_more": has_more,
            "session_id": session_id,
            "total_count": total_count,
            "active_plan": active_plan,
            "active_plan_id": active_plan_id
        })

    except Exception as e:
        logger.error(f"Error fetching chat history for session {session_id}: {e}")
        return jsonify({
            "error": "Failed to fetch chat history",
            "message": str(e)
        }), 500


@enhanced_chat_bp.route("/history/all", methods=["GET", "DELETE"])
def clear_all_chat_history():
    """GET (and the HEAD Flask adds to it): counts of chat data. DELETE:
    clear all chat history. Only an explicit DELETE deletes: a page on any
    site can make a browser send HEAD without asking first."""
    from backend.models import db, LLMMessage, LLMSession
    from backend.config import CONTEXT_PERSISTENCE_DIR, STORAGE_DIR
    import glob as glob_mod

    def _count_json_files(*path_parts):
        d = os.path.join(*path_parts)
        if os.path.isdir(d):
            return len(glob_mod.glob(os.path.join(d, "*.json")))
        return 0

    if request.method != "DELETE":
        try:
            message_count = db.session.query(LLMMessage).count()
            session_count = db.session.query(LLMSession).count()
            context_files = _count_json_files(CONTEXT_PERSISTENCE_DIR)
            conv_dir = os.path.join(STORAGE_DIR, "conversations")
            conversation_files = (
                _count_json_files(conv_dir, "sessions") +
                _count_json_files(conv_dir, "daily") +
                _count_json_files(conv_dir, "summaries")
            )
            return jsonify({
                "messages": message_count,
                "sessions": session_count,
                "context_files": context_files,
                "conversation_files": conversation_files,
            })
        except Exception as e:
            logger.error(f"Error counting chat history: {e}")
            return jsonify({"error": str(e)}), 500

    # --- DELETE ---
    try:
        # Delete all messages and sessions from database
        deleted_messages = db.session.query(LLMMessage).delete()
        deleted_sessions = db.session.query(LLMSession).delete()
        db.session.commit()

        # Clear all chat-related files on disk
        deleted_disk_files = 0

        def _remove_json_files(*path_parts):
            nonlocal deleted_disk_files
            d = os.path.join(*path_parts)
            if os.path.isdir(d):
                for f in glob_mod.glob(os.path.join(d, "*.json")):
                    try:
                        os.remove(f)
                        deleted_disk_files += 1
                    except OSError:
                        pass

        _remove_json_files(CONTEXT_PERSISTENCE_DIR)
        conv_dir = os.path.join(STORAGE_DIR, "conversations")
        _remove_json_files(conv_dir, "sessions")
        _remove_json_files(conv_dir, "daily")
        _remove_json_files(conv_dir, "summaries")

        logger.info(f"Cleared all chat history: {deleted_messages} messages, "
                     f"{deleted_sessions} sessions, {deleted_disk_files} disk files")

        parts = []
        if deleted_messages:
            parts.append(f"{deleted_messages} messages")
        if deleted_sessions:
            parts.append(f"{deleted_sessions} sessions")
        if deleted_disk_files:
            parts.append(f"{deleted_disk_files} cached files")
        summary = ", ".join(parts) if parts else "No data found"

        return jsonify({
            'message': f'Cleared {summary}',
            'deleted_messages': deleted_messages,
            'deleted_sessions': deleted_sessions,
            'deleted_disk_files': deleted_disk_files,
        })

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error clearing all chat history: {e}")
        return jsonify({
            "error": "Failed to clear chat history",
            "message": str(e)
        }), 500

# ===== SESSION MANAGEMENT ENDPOINTS =====

@enhanced_chat_bp.route("/sessions", methods=["GET"])
@ensure_db_session_cleanup
def list_chat_sessions():
    """List chat sessions for a project, with preview and message count."""
    try:
        from backend.models import db, LLMMessage, LLMSession
        from sqlalchemy import func

        project_id = request.args.get("project_id", type=int)
        limit = request.args.get("limit", 50, type=int)
        offset = request.args.get("offset", 0, type=int)

        query = db.session.query(LLMSession)
        if project_id is not None:
            query = query.filter(LLMSession.project_id == project_id)

        total = query.count()

        sessions = query.order_by(LLMSession.created_at.desc()).offset(offset).limit(limit).all()

        # Counts, last activity, size and the first user and assistant lines
        # for the whole page in two queries. They were five queries per
        # session (251 for the default page of 50).
        ids = [session.id for session in sessions]
        stats = {}
        firsts = {}
        if ids:
            for sid, count, last, chars in db.session.query(
                LLMMessage.session_id,
                func.count(LLMMessage.id),
                func.max(LLMMessage.timestamp),
                func.sum(func.length(LLMMessage.content)),
            ).filter(LLMMessage.session_id.in_(ids)).group_by(LLMMessage.session_id):
                stats[sid] = (count, last, chars)

            # The earliest message per (session, role); 101 characters are
            # enough to tell whether a preview needs its ellipsis.
            first_rank = func.row_number().over(
                partition_by=(LLMMessage.session_id, LLMMessage.role),
                order_by=(LLMMessage.timestamp.asc(), LLMMessage.id.asc()),
            ).label("rank")
            ranked = db.session.query(
                LLMMessage.session_id.label("sid"),
                LLMMessage.role.label("role"),
                func.substr(LLMMessage.content, 1, 101).label("head"),
                first_rank,
            ).filter(
                LLMMessage.session_id.in_(ids),
                LLMMessage.role.in_(("user", "assistant")),
            ).subquery()
            for sid, role, head in db.session.query(
                ranked.c.sid, ranked.c.role, ranked.c.head
            ).filter(ranked.c.rank == 1):
                firsts[(sid, role)] = head

        def _clip(text, size):
            if not text:
                return ""
            return text[:size] + "..." if len(text) > size else text

        results = []
        for session in sessions:
            msg_count, last_msg, total_size = stats.get(session.id, (0, None, 0))
            total_size = total_size or 0
            preview = _clip(firsts.get((session.id, "user")), 100)
            response_preview = _clip(firsts.get((session.id, "assistant")), 80)

            results.append({
                "session_id": session.id,
                "project_id": session.project_id,
                # The stored session mode ("chat" or "agent"), the same value
                # GET /api/chat-sessions/<id>/mode serves; the session list
                # shows it, so it never has to guess from the preview text.
                "mode": (session.mode or "chat").strip(),
                "created_at": iso_local(session.created_at),
                "last_activity": iso_local(last_msg),
                "message_count": msg_count,
                "preview": preview,
                "response_preview": response_preview,
                "total_chars": total_size,
            })

        return jsonify({"sessions": results, "total": total})

    except Exception as e:
        logger.error(f"Error listing chat sessions: {e}")
        return jsonify({"error": "Failed to list sessions", "message": str(e)}), 500


@enhanced_chat_bp.route("/sessions/<session_id>", methods=["DELETE"])
@ensure_db_session_cleanup
def delete_chat_session(session_id):
    """Delete a single chat session and its messages."""
    try:
        from backend.models import db, LLMMessage, LLMSession

        session = db.session.query(LLMSession).filter(LLMSession.id == session_id).first()
        if not session:
            return jsonify({"error": "Session not found"}), 404

        deleted_messages = db.session.query(LLMMessage).filter(
            LLMMessage.session_id == session_id
        ).delete()

        db.session.delete(session)
        db.session.commit()

        logger.info(f"Deleted session {session_id}: {deleted_messages} messages removed")

        return jsonify({
            "message": "Session deleted successfully",
            "session_id": session_id,
            "deleted_messages": deleted_messages
        })

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting session {session_id}: {e}")
        return jsonify({"error": "Failed to delete session", "message": str(e)}), 500


# ===== VISION CHAT ENDPOINTS =====

@enhanced_chat_bp.route("/vision/analyze", methods=["POST"])
@ensure_db_session_cleanup
def vision_analyze_image():
    """Analyze an uploaded image in chat context"""
    try:
        # Validate request
        if 'image' not in request.files:
            return error_response("No image file provided", 400)

        if 'session_id' not in request.form:
            return error_response("Missing session_id", 400)

        image_file = request.files['image']
        session_id = request.form['session_id']
        user_message = request.form.get('message', '')
        analysis_type = request.form.get('analysis_type', 'describe')
        project_id = request.form.get('project_id')
        if project_id is not None:
            try:
                project_id = int(project_id)
            except (ValueError, TypeError):
                project_id = None

        if image_file.filename == '':
            return error_response("No image file selected", 400)

        # Read image data
        image_data = image_file.read()

        # Save image permanently for chat history
        try:
            import os
            import uuid
            from datetime import datetime
            from pathlib import Path

            # Create permanent storage directory
            from backend.config import UPLOAD_DIR
            permanent_dir = os.path.join(UPLOAD_DIR, "chat_images")
            os.makedirs(permanent_dir, exist_ok=True)

            # Generate permanent filename
            file_extension = Path(image_file.filename).suffix.lower()
            if not file_extension:
                file_extension = '.png'  # Default extension

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            unique_id = str(uuid.uuid4())[:8]
            permanent_filename = f"chat_image_{timestamp}_{unique_id}{file_extension}"
            permanent_path = contained_path(permanent_dir, permanent_filename)

            # Save image permanently
            with open(permanent_path, 'wb') as f:
                f.write(image_data)

            # Create accessible URL for the image
            image_url = f"/api/enhanced-chat/vision/image/{permanent_filename}"

            logger.info(f"Saved permanent chat image: {permanent_path}")

        except Exception as e:
            logger.error(f"Failed to save permanent image: {e}")
            image_url = None
            permanent_filename = image_file.filename

        # Process image using vision chat service
        try:
            from backend.services.vision_chat_service import process_pasted_image

            analysis_result = process_pasted_image(image_data, user_message)

            # Save the user message with image indicator to chat history
            image_message = f"[Image uploaded: {image_file.filename}]"
            if user_message:
                image_message += f" {user_message}"

            # Save user message with image metadata in extra_data
            user_extra_data = {
                'imageUrl': image_url,
                'imageFileName': permanent_filename,
                'messageType': 'image_upload'
            }
            _save_message(session_id, 'user', image_message, project_id=project_id, extra_data=user_extra_data)

            # Save the AI response with image metadata
            if analysis_result.get('analysis_successful'):
                chat_response = analysis_result.get('chat_response', 'Image analysis completed.')

                # Save assistant message with image metadata
                assistant_extra_data = {
                    'relatedImageUrl': image_url,
                    'imageAnalysis': True,
                    'analysisDetails': analysis_result.get('analysis_details', {})
                }
                _save_message(session_id, 'assistant', chat_response, project_id=project_id, extra_data=assistant_extra_data)

                return success_response({
                    "type": "vision_analysis",
                    "success": True,
                    "response": chat_response,
                    "image_url": image_url,
                    "image_filename": permanent_filename,
                    "analysis_details": analysis_result.get('analysis_details', {}),
                    "processing_time": analysis_result.get('processing_time', 0)
                })
            else:
                error_response_text = analysis_result.get('chat_response', 'Image analysis failed.')
                _save_message(session_id, 'assistant', error_response_text, project_id=project_id)

                return success_response({
                    "type": "vision_analysis",
                    "success": False,
                    "response": error_response_text,
                    "image_url": image_url,
                    "image_filename": permanent_filename,
                    "error": analysis_result.get('error', 'Unknown error')
                })

        except ImportError:
            return error_response("Vision chat service not available", 503)
        except Exception as e:
            logger.error(f"Error in vision image analysis: {e}")
            return error_response(f"Vision analysis failed: {str(e)}", 500)

    except Exception as e:
        logger.error(f"Error in vision analyze endpoint: {e}")
        return error_response(f"Request processing failed: {str(e)}", 500)

@enhanced_chat_bp.route("/vision/generate", methods=["POST"])
@ensure_db_session_cleanup
def vision_generate_image():
    """Generate an image based on text prompt in chat context"""
    try:
        # Validate request
        if not request.is_json:
            return error_response("Request must be JSON", 400)

        data = request.get_json()
        session_id = data.get('session_id')
        from backend.utils.session_ids import session_id_refusal
        _too_long = session_id_refusal(session_id)
        if _too_long:
            return error_response(_too_long, 400)
        prompt = data.get('prompt')
        style = data.get('style', 'realistic')
        size = data.get('size', [512, 512])
        project_id = data.get('project_id')
        if project_id is not None:
            try:
                project_id = int(project_id)
            except (ValueError, TypeError):
                project_id = None

        if not session_id or not prompt:
            return error_response("Missing session_id or prompt", 400)

        # Process image generation using vision chat service
        try:
            from backend.services.vision_chat_service import generate_chat_image

            generation_result = generate_chat_image(prompt, style, tuple(size))

            # Save the user request to chat history
            user_message = f"Generate an image: {prompt}"
            if style != 'realistic':
                user_message += f" (style: {style})"

            _save_message(session_id, 'user', user_message, project_id=project_id)

            # Handle generation result
            if generation_result.success:
                # Create response with image info
                chat_response = f"I've generated an image based on your prompt: '{prompt}'"
                if style != 'realistic':
                    chat_response += f" in {style} style"

                chat_response += f"\n\nGenerated using: {generation_result.model_used}"
                chat_response += f"\nGeneration time: {generation_result.generation_time:.2f}s"

                _save_message(session_id, 'assistant', chat_response, project_id=project_id)

                return success_response({
                    "type": "image_generation",
                    "success": True,
                    "response": chat_response,
                    "image_path": generation_result.image_path,
                    "generation_details": {
                        "prompt_used": generation_result.prompt_used,
                        "model_used": generation_result.model_used,
                        "generation_time": generation_result.generation_time,
                        "image_size": generation_result.image_size
                    }
                })
            else:
                error_msg = generation_result.error or "Image generation failed"
                chat_response = f"I wasn't able to generate an image for '{prompt}'. Error: {error_msg}"

                _save_message(session_id, 'assistant', chat_response, project_id=project_id)

                return success_response({
                    "type": "image_generation",
                    "success": False,
                    "response": chat_response,
                    "error": error_msg
                })

        except ImportError:
            return error_response("Vision chat service not available", 503)
        except Exception as e:
            logger.error(f"Error in vision image generation: {e}")
            return error_response(f"Image generation failed: {str(e)}", 500)

    except Exception as e:
        logger.error(f"Error in vision generate endpoint: {e}")
        return error_response(f"Request processing failed: {str(e)}", 500)

@enhanced_chat_bp.route("/vision/status", methods=["GET"])
def vision_chat_status():
    """Get status of vision chat capabilities"""
    try:
        from backend.services.vision_chat_service import get_vision_chat_status

        status = get_vision_chat_status()

        return success_response({
            "type": "vision_status",
            "vision_chat_status": status
        })

    except ImportError:
        return success_response({
            "type": "vision_status",
            "vision_chat_status": {
                "service_available": False,
                "error": "Vision chat service not installed"
            }
        })
    except Exception as e:
        logger.error(f"Error getting vision chat status: {e}")
        return error_response(f"Status check failed: {str(e)}", 500)

@enhanced_chat_bp.route("/vision/image/<image_id>", methods=["GET"])
def serve_chat_image(image_id):
    """Serve uploaded chat images for display in chat history"""
    try:
        import os

        # Sanitize image_id to prevent path traversal
        if not image_id.replace('_', '').replace('-', '').replace('.', '').isalnum():
            return error_response("Invalid image ID", 400)

        # Check in permanent chat images directory
        from backend.config import UPLOAD_DIR, CACHE_DIR
        image_dir = os.path.join(UPLOAD_DIR, "chat_images")
        image_path = contained_path(image_dir, image_id)

        if not os.path.exists(image_path):
            # Fallback to cache directory for recently uploaded images
            cache_dir = os.path.join(CACHE_DIR, "chat_images")
            image_path = contained_path(cache_dir, image_id)

            if not os.path.exists(image_path):
                return error_response("Image not found", 404)

        # Verify it's actually an image file
        valid_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp'}
        if not any(image_path.lower().endswith(ext) for ext in valid_extensions):
            return error_response("Invalid image file", 400)

        return send_file(image_path, as_attachment=False)

    except Exception as e:
        logger.error(f"Error serving chat image {image_id}: {e}")
        return error_response(f"Failed to serve image: {str(e)}", 500)

    def _parse_context_string(self, context_string: str) -> List[Dict[str, str]]:
        """Parse context string from context manager into conversation format"""
        if not context_string:
            return []
        
        conversation_context = []
        lines = context_string.strip().split('\n')
        
        for line in lines:
            line = line.strip()
            if not line:
                continue
                
            # Parse different context formats
            if line.startswith('[SYSTEM]'):
                # System messages
                content = line[8:].strip()  # Remove '[SYSTEM] '
                conversation_context.append({
                    'role': 'system',
                    'content': content
                })
            elif line.startswith('[SUMMARY]'):
                # Summary messages
                content = line[10:].strip()  # Remove '[SUMMARY] '
                conversation_context.append({
                    'role': 'assistant',
                    'content': f"Context Summary: {content}"
                })
            elif ':' in line:
                # Regular conversation format (user: message or assistant: message)
                try:
                    role_part, content = line.split(':', 1)
                    role = role_part.strip().lower()
                    content = content.strip()
                    
                    # Normalize role names
                    if role in ['user', 'assistant', 'system']:
                        conversation_context.append({
                            'role': role,
                            'content': content
                        })
                except ValueError:
                    # If splitting fails, treat as assistant message
                    conversation_context.append({
                        'role': 'assistant',
                        'content': line
                    })
            else:
                # Plain text, treat as assistant message
                conversation_context.append({
                    'role': 'assistant',
                    'content': line
                })
        
        return conversation_context
