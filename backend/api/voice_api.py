# backend/api/voice_api.py
# Version 2.1: Performance Optimized Voice API with Rate Limiting and Resource Management

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import hashlib
import threading
import re
from datetime import datetime, timedelta
from typing import Optional, Dict, Set
from backend.utils.clock import now_iso
import json
import psutil
import requests
from pathlib import Path

from flask import Blueprint, Response, current_app, jsonify, request, send_file
from werkzeug.utils import secure_filename
from backend.services import model_license
from backend.utils import network_access as na
from backend.utils.response_utils import success_response, error_response
from backend.utils.model_file_integrity import MISSING, file_complete, file_incomplete, file_problem
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path
from backend.utils.privileged_apt import (
    escalation_method,
    manual_apt_command,
    run_privileged_apt,
)

# Audio Foundry plugin endpoint — Kokoro primary (natural, fast per team voice audit),
# Chatterbox for reference-clip cloning. Fallback to Piper. See plugins/audio_foundry/.
AUDIO_FOUNDRY_URL = os.environ.get("AUDIO_FOUNDRY_URL", "http://127.0.0.1:8206")

# Optional: use an already-running whisper.cpp *server* (HTTP) for STT instead of
# building/running Guaardvark's own whisper-cli. Set GUAARDVARK_USE_WHISPER_SERVER=1
# (and optionally GUAARDVARK_WHISPER_SERVER_URL) to enable. Mirrors the
# GUAARDVARK_ZIMAGE_USE_COMFYUI=1 opt-in pattern.
USE_WHISPER_SERVER = os.environ.get("GUAARDVARK_USE_WHISPER_SERVER", "").strip().lower() in ("1", "true", "yes", "on")
WHISPER_SERVER_URL = os.environ.get("GUAARDVARK_WHISPER_SERVER_URL", "http://127.0.0.1:5800").rstrip("/")

# --- Blueprint Definition ---
voice_bp = Blueprint("voice_api", __name__, url_prefix="/api/voice")

logger = logging.getLogger(__name__)


def _license_details(refusal):
    """error.details for a Commercial-safe models refusal: the license the
    person can acknowledge to go ahead, when there is one."""
    from backend.services.model_license import refusal_details
    ack = refusal_details(refusal)
    return {"license": ack} if ack else None

# ── Voice Model Download Progress Tracking ───────────────────────────────
_voice_download_lock = threading.Lock()
_voice_download_status = {
    "is_downloading": False,
    "current_model": None,
    "model_type": None,   # "piper" or "whisper"
    "progress": 0,
    "status": "idle",
    "error": None,
    "speed_mbps": 0,
    "downloaded_mb": 0,
    "total_mb": 0,
}

# Known Whisper model sizes in MB (ggml format)
WHISPER_MODEL_SIZES_MB = {
    "tiny": 75,
    "tiny.en": 75,
    "base": 142,
    "base.en": 142,
    "small": 466,
    "small.en": 466,
    "medium": 1500,
    "medium.en": 1500,
    "large": 2900,
    "large-v3-turbo": 1536,
}

# Piper TTS model sizes in MB (approximate)
PIPER_MODEL_SIZES_MB = {
    "kristin": 63,
    "ryan": 85,
    "amy": 63,
    "joe": 63,
    "lessac": 85,
    "libritts": 85,
    "ljspeech": 85,
}

def _test_ffmpeg_audio_encoding(ffmpeg_path: str) -> bool:
    """Test if an FFmpeg binary can actually encode audio (not just report version flags)."""
    try:
        # Generate 0.1s of silence and encode to wav - tests actual encoding capability
        result = subprocess.run(
            [ffmpeg_path, "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
             "-t", "0.1", "-f", "wav", "-y", "/dev/null"],
            capture_output=True, text=True, timeout=5
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return False


def find_ffmpeg_executable():
    """Find FFmpeg executable, preferring system FFmpeg with full audio encoding capabilities."""
    import shutil

    # Build candidate list: system paths first, then shutil.which
    candidates = [
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",  # macOS Homebrew
    ]
    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg and which_ffmpeg not in candidates:
        candidates.insert(0, which_ffmpeg)  # Prefer PATH result

    # Test each candidate for actual audio encoding capability
    for ffmpeg_path in candidates:
        try:
            result = subprocess.run([ffmpeg_path, "-version"],
                                    capture_output=True, text=True, timeout=5)
            if result.returncode != 0:
                continue

            # Quick check: config flags (fast) or actual encoding test (reliable)
            has_flags = "enable-libmp3lame" in result.stdout or "enable-libopus" in result.stdout
            if has_flags or _test_ffmpeg_audio_encoding(ffmpeg_path):
                logger.info(f"VOICE API: Using system FFmpeg with audio encoding: {ffmpeg_path}")
                return ffmpeg_path
            else:
                logger.warning(f"VOICE API: Found FFmpeg at {ffmpeg_path} but audio encoding test failed")
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            continue

    # Fallback: Playwright's FFmpeg (limited, warn loudly)
    try:
        import playwright

        playwright_cache_dir = os.path.expanduser("~/.cache/ms-playwright")
        playwright_paths = []

        if os.path.isdir(playwright_cache_dir):
            try:
                playwright_paths = [
                    os.path.join(playwright_cache_dir, d, "ffmpeg-linux")
                    for d in os.listdir(playwright_cache_dir)
                    if d.startswith("ffmpeg-") and os.path.isdir(os.path.join(playwright_cache_dir, d))
                ]
            except OSError:
                pass

        playwright_paths.extend([
            os.path.join(os.path.dirname(playwright.__file__), "driver", "bin", "ffmpeg"),
            os.path.join(os.path.dirname(playwright.__file__), "driver", "ffmpeg-linux"),
        ])

        for path in playwright_paths:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                if _test_ffmpeg_audio_encoding(path):
                    logger.warning(f"VOICE API: Using Playwright's FFmpeg (limited): {path}")
                    logger.warning("VOICE API: Install system FFmpeg for better audio support: sudo apt-get install ffmpeg")
                    return path
                else:
                    logger.error(f"VOICE API: Playwright FFmpeg at {path} FAILED audio encoding test - skipping")

    except ImportError:
        logger.debug("VOICE API: Playwright not found")

    raise FileNotFoundError(
        "FFmpeg with audio encoding capabilities not found. Please install full FFmpeg:\n"
        "  - Ubuntu/Debian: sudo apt-get install ffmpeg\n"
        "  - macOS: brew install ffmpeg\n"
        "  - Windows: Download from https://ffmpeg.org/\n"
        "Note: Playwright's FFmpeg has limited audio encoding capabilities and may not work for voice conversion."
    )

# =============================================================================
# PERFORMANCE OPTIMIZATION: Rate Limiting and Resource Management
# =============================================================================

class VoiceRateLimiter:
    """Rate limiter for voice API endpoints to prevent system overload."""
    
    def __init__(self):
        self.request_times: Dict[str, list] = {}
        self.lock = threading.Lock()
        
        # Rate limiting configuration
        self.max_requests_per_minute = 10  # Max 10 voice requests per minute
        self.max_concurrent_requests = 3   # Max 3 concurrent voice requests
        self.active_requests: Set[str] = set()
        
    def is_allowed(self, client_id: str = "default") -> tuple[bool, str]:
        """Check if request is allowed based on rate limiting rules."""
        with self.lock:
            now = time.time()
            
            # Clean old requests (older than 1 minute)
            if client_id in self.request_times:
                self.request_times[client_id] = [
                    req_time for req_time in self.request_times[client_id]
                    if now - req_time < 60
                ]
            
            # Check concurrent requests
            if len(self.active_requests) >= self.max_concurrent_requests:
                return False, "Too many concurrent voice requests. Please wait."
            
            # Check rate limit
            if client_id not in self.request_times:
                self.request_times[client_id] = []
            
            if len(self.request_times[client_id]) >= self.max_requests_per_minute:
                return False, "Rate limit exceeded. Please wait before making another voice request."
            
            # Add current request
            self.request_times[client_id].append(now)
            self.active_requests.add(client_id)
            
            return True, "Request allowed"
    
    def release_request(self, client_id: str = "default"):
        """Release a request slot when processing is complete."""
        with self.lock:
            self.active_requests.discard(client_id)

# Global rate limiter instance
rate_limiter = VoiceRateLimiter()

class AudioCache:
    """Cache for processed audio files to avoid re-processing."""
    
    def __init__(self, max_size_mb: int = 100):
        # Create cache directory using config
        from backend.config import CACHE_DIR
        self.cache_dir = os.path.join(CACHE_DIR, "audio")
        self.max_size_bytes = max_size_mb * 1024 * 1024
        self.cache_index: Dict[str, dict] = {}
        self.lock = threading.Lock()
        
        # Ensure cache directory exists
        os.makedirs(self.cache_dir, exist_ok=True)
        
        # Load existing cache index
        self._load_cache_index()
    
    def _load_cache_index(self):
        """Load cache index from disk."""
        index_file = os.path.join(self.cache_dir, "index.json")
        if os.path.exists(index_file):
            try:
                with open(index_file, 'r') as f:
                    self.cache_index = json.load(f)
            except (OSError, IOError, json.JSONDecodeError):
                self.cache_index = {}
    
    def _save_cache_index(self):
        """Save cache index to disk."""
        index_file = os.path.join(self.cache_dir, "index.json")
        try:
            with open(index_file, 'w') as f:
                json.dump(self.cache_index, f)
        except (OSError, IOError, json.JSONEncodeError) as e:
            logger.warning(f"Failed to save cache index: {e}")
    
    def _get_file_hash(self, file_path: str) -> str:
        """Generate hash for file content."""
        hash_md5 = hashlib.md5()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()
    
    def get_cached_result(self, file_path: str, operation: str) -> Optional[str]:
        """Get cached result if available."""
        with self.lock:
            file_hash = self._get_file_hash(file_path)
            cache_key = f"{file_hash}_{operation}"
            
            if cache_key in self.cache_index:
                cached_file = self.cache_index[cache_key]["file"]
                if os.path.exists(cached_file):
                    # Update access time
                    self.cache_index[cache_key]["last_access"] = time.time()
                    self._save_cache_index()
                    return cached_file
            
            return None
    
    def cache_result(self, file_path: str, operation: str, result_file: str):
        """Cache a processing result."""
        with self.lock:
            file_hash = self._get_file_hash(file_path)
            cache_key = f"{file_hash}_{operation}"
            
            # Check cache size and clean if needed
            self._cleanup_cache()
            
            # Add to cache
            self.cache_index[cache_key] = {
                "file": result_file,
                "size": os.path.getsize(result_file),
                "created": time.time(),
                "last_access": time.time()
            }
            
            self._save_cache_index()
    
    def _cleanup_cache(self):
        """Clean up old cache entries to stay within size limit."""
        current_size = sum(entry["size"] for entry in self.cache_index.values())
        
        if current_size > self.max_size_bytes:
            # Sort by last access time (oldest first)
            sorted_entries = sorted(
                self.cache_index.items(),
                key=lambda x: x[1]["last_access"]
            )
            
            # Remove oldest entries until under limit
            for key, entry in sorted_entries:
                try:
                    if os.path.exists(entry["file"]):
                        os.remove(entry["file"])
                    del self.cache_index[key]
                    current_size -= entry["size"]
                    
                    if current_size <= self.max_size_bytes * 0.8:  # Leave 20% buffer
                        break
                except (OSError, IOError) as e:
                    logger.warning(f"Failed to remove cache entry {key}: {e}")

# Global audio cache instance
audio_cache = AudioCache()


def _running_chat_turns() -> int:
    try:
        from backend.services.unified_chat_engine import running_turn_count
        return running_turn_count()
    except Exception:
        return 0


def _stop_model_work() -> dict:
    """What the kill switch does to model work: every running chat reply is
    stopped and Ollama's loaded models are unloaded. Never raises."""
    out = {"stopped_chats": 0, "unloaded_models": []}
    try:
        from backend.services.unified_chat_engine import stop_all_turns
        out["stopped_chats"] = len(stop_all_turns())
    except Exception as e:
        logger.error(f"Kill switch could not stop running chats: {e}")
        out["chat_error"] = str(e)
    try:
        from backend.services.gpu_resource_coordinator import unload_ollama_models
        out["unloaded_models"] = list((unload_ollama_models() or {}).get("models_unloaded") or [])
    except Exception as e:
        logger.error(f"Kill switch could not unload Ollama models: {e}")
        out["unload_error"] = str(e)
    return out

class ProcessMonitor:
    """Monitor and manage LLM processes to prevent system overload."""
    
    def __init__(self):
        self.active_processes: Dict[int, dict] = {}
        self.lock = threading.Lock()
        self.max_cpu_percent = 80  # Max CPU usage before throttling
        self.max_memory_percent = 80  # Max memory usage before throttling
    
    def register_process(self, pid: int, process_type: str, metadata: dict = None):
        """Register a new process for monitoring."""
        with self.lock:
            self.active_processes[pid] = {
                "type": process_type,
                "start_time": time.time(),
                "metadata": metadata or {},
                "last_check": time.time()
            }
            logger.info(f"ProcessMonitor: Registered {process_type} process (PID: {pid})")
    
    def unregister_process(self, pid: int):
        """Unregister a process from monitoring."""
        with self.lock:
            if pid in self.active_processes:
                process_info = self.active_processes[pid]
                duration = time.time() - process_info["start_time"]
                logger.info(f"ProcessMonitor: Unregistered {process_info['type']} process (PID: {pid}, duration: {duration:.2f}s)")
                del self.active_processes[pid]
    
    def get_system_status(self) -> dict:
        """Get current system resource status."""
        try:
            cpu_percent = psutil.cpu_percent(interval=1)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage('/')
            
            return {
                "cpu_percent": cpu_percent,
                "memory_percent": memory.percent,
                "memory_available_gb": memory.available / (1024**3),
                "disk_percent": disk.percent,
                "disk_free_gb": disk.free / (1024**3),
                "active_processes": len(self.active_processes) + _running_chat_turns(),
                "system_overloaded": (
                    cpu_percent > self.max_cpu_percent or 
                    memory.percent > self.max_memory_percent
                )
            }
        except (psutil.Error, OSError) as e:
            logger.error(f"ProcessMonitor: Failed to get system status: {e}")
            return {"error": str(e)}
    
    def kill_all_llm_processes(self) -> dict:
        """Kill all registered LLM processes."""
        killed_processes = []
        failed_processes = []
        
        with self.lock:
            pids_to_kill = list(self.active_processes.keys())
        
        for pid in pids_to_kill:
            try:
                process = psutil.Process(pid)
                process_info = self.active_processes.get(pid, {})
                
                # Try graceful termination first
                process.terminate()
                try:
                    process.wait(timeout=5)
                except psutil.TimeoutExpired:
                    # Force kill if graceful termination fails
                    process.kill()
                    process.wait(timeout=2)
                
                killed_processes.append({
                    "pid": pid,
                    "type": process_info.get("type", "unknown"),
                    "duration": time.time() - process_info.get("start_time", time.time())
                })
                
                self.unregister_process(pid)
                logger.info(f"ProcessMonitor: Successfully killed process {pid}")
                
            except psutil.NoSuchProcess:
                # Process already dead
                self.unregister_process(pid)
                killed_processes.append({
                    "pid": pid,
                    "type": "unknown",
                    "status": "already_terminated"
                })
            except (psutil.Error, OSError) as e:
                failed_processes.append({
                    "pid": pid,
                    "error": str(e)
                })
                logger.error(f"ProcessMonitor: Failed to kill process {pid}: {e}")
        
        return {
            "killed_processes": killed_processes,
            "failed_processes": failed_processes,
            "total_killed": len(killed_processes),
            "total_failed": len(failed_processes)
        }
    
    def cleanup_dead_processes(self):
        """Remove references to dead processes."""
        with self.lock:
            dead_pids = []
            for pid in self.active_processes:
                try:
                    psutil.Process(pid)
                except psutil.NoSuchProcess:
                    dead_pids.append(pid)
            
            for pid in dead_pids:
                del self.active_processes[pid]
                logger.info(f"ProcessMonitor: Cleaned up dead process {pid}")

# Global process monitor instance
process_monitor = ProcessMonitor()

# =============================================================================
# PERFORMANCE OPTIMIZATION: Enhanced Audio Processing
# =============================================================================

def get_client_id(request) -> str:
    """Get client identifier for rate limiting."""
    # Use IP address as client ID
    return request.remote_addr or "unknown"

def check_rate_limit(request) -> tuple[bool, str]:
    """Check rate limit for current request."""
    client_id = get_client_id(request)
    return rate_limiter.is_allowed(client_id)

def release_rate_limit(request):
    """Release rate limit slot for current request."""
    client_id = get_client_id(request)
    rate_limiter.release_request(client_id)

# Test endpoint to verify voice API is accessible
@voice_bp.route("/test", methods=["GET"])
def test_voice_api():
    """Simple test endpoint to verify voice API is accessible."""
    logger.info("VOICE API: Test endpoint called - voice API is accessible")
    return jsonify({
        "status": "success",
        "message": "Voice API is accessible",
        "timestamp": now_iso()
    })

# =============================================================================
# PERFORMANCE MONITORING AND KILL SWITCH ENDPOINTS
# =============================================================================

@voice_bp.route("/system-status", methods=["GET"])
def get_system_status():
    """Get current system resource status and active processes."""
    try:
        status = process_monitor.get_system_status()
        return jsonify({
            "status": "success",
            "system_status": status,
            "timestamp": now_iso()
        })
    except (psutil.Error, OSError) as e:
        logger.error(f"Failed to get system status: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500

def _kill_switch_web_access_off() -> dict:
    """Set Network Access to This machine only, turn web search and its "code
    it runs" sub-option off, and make the agent browser follow. Never raises:
    a failure here is reported, the rest of the kill switch still runs."""
    out = {"allow_web_search": None}
    try:
        from backend.utils import network_access

        out["network_access_mode"] = network_access.set_mode(network_access.OFF)
    except Exception as e:
        logger.error(f"Kill switch could not turn Network Access off: {e}")
        out["network_access_error"] = f"could not turn Network Access off: {e}"
    try:
        from backend.utils import network_access

        network_access.set_web_search(False)
        out["allow_web_search"] = False
        out["model_code_network"] = False
    except Exception as e:
        logger.error(f"Kill switch could not turn web access off: {e}")
        out["error"] = f"could not turn web access off: {e}"
    try:
        from backend.utils.agent_web_gate import enforce
        out["agent_browser"] = enforce(False, "kill switch")
    except Exception as e:
        logger.error(f"Kill switch could not close the agent browser: {e}")
        out["agent_browser_error"] = str(e)
    return out


@voice_bp.route("/kill-all-processes", methods=["POST"])
def kill_all_llm_processes():
    """Kill all active LLM processes (EMERGENCY KILL SWITCH)."""
    try:
        logger.warning("EMERGENCY KILL SWITCH ACTIVATED - Killing all LLM processes")
        
        # Get system status before killing
        before_status = process_monitor.get_system_status()
        
        # Stop running chat replies and unload the models, then any process
        # that registered itself with the monitor.
        model_work = _stop_model_work()
        result = process_monitor.kill_all_llm_processes()
        
        # Get system status after killing
        after_status = process_monitor.get_system_status()

        # The kill switch also cuts outside access: Network Access goes to
        # This machine only, web access and internet for code the assistant
        # runs go off (they stay off until turned back on in Settings), the
        # running screen task stops and the agent browser closes.
        web_off = _kill_switch_web_access_off()

        return jsonify({
            "status": "success",
            "message": (f"Stopped {model_work['stopped_chats']} running chat reply(ies) and unloaded "
                        f"{len(model_work['unloaded_models'])} model(s); Network Access set to This machine only"),
            "web_access": web_off,
            "stopped_chats": model_work["stopped_chats"],
            "unloaded_models": model_work["unloaded_models"],
            "model_work_errors": [model_work[k] for k in ("chat_error", "unload_error") if k in model_work],
            "killed_processes": result["killed_processes"],
            "failed_processes": result["failed_processes"],
            "total_killed": result["total_killed"],
            "total_failed": result["total_failed"],
            "before_status": before_status,
            "after_status": after_status,
            "timestamp": now_iso()
        })
    except (psutil.Error, OSError) as e:
        logger.error(f"Failed to kill processes: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500

@voice_bp.route("/cleanup-processes", methods=["POST"])
def cleanup_dead_processes():
    """Clean up references to dead processes."""
    try:
        process_monitor.cleanup_dead_processes()
        return jsonify({
            "status": "success",
            "message": "Dead processes cleaned up",
            "timestamp": now_iso()
        })
    except (psutil.Error, OSError) as e:
        logger.error(f"Failed to cleanup processes: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500

# Audio format conversion function using Python libraries
def convert_audio_to_wav(input_path, output_path):
    """Convert audio file to WAV format compatible with Whisper.cpp, avoiding ffprobe dependency."""
    # Try pydub first (more reliable, no ffprobe dependency)
    logger.info(f"VOICE API: Converting audio from {input_path} to {output_path} - trying pydub first")
    success, message = convert_audio_to_wav_pydub(input_path, output_path)
    if success:
        return success, message
        
    # Fallback to librosa if pydub fails
    logger.info(f"VOICE API: pydub failed, trying librosa without ffprobe")
    try:
        import librosa
        import soundfile as sf
        
        # Use librosa with minimal dependencies to avoid ffprobe issues
        # Load file directly without extensive metadata inspection
        audio_data, sample_rate = librosa.load(
            input_path, 
            sr=16000, 
            mono=True,
            res_type='kaiser_fast',  # Faster resampling to avoid complex operations
            dtype='float32'
        )
        logger.info(f"VOICE API: Loaded audio - Duration: {len(audio_data)/sample_rate:.2f}s, Sample rate: {sample_rate}Hz")
        
        # Save as 16-bit WAV file
        sf.write(output_path, audio_data, sample_rate, subtype='PCM_16')
        
        # Verify output file was created
        if not os.path.exists(output_path):
            logger.error(f"VOICE API: Converted audio file not found: {output_path}")
            return False, "Converted audio file not created"
        
        converted_size = os.path.getsize(output_path)
        logger.info(f"VOICE API: Audio conversion successful - Output size: {converted_size} bytes")
        return True, "Audio conversion successful"
        
    except ImportError as e:
        logger.error(f"VOICE API: librosa/soundfile not available: {e}")
        # Final fallback to FFmpeg
        return convert_audio_to_wav_ffmpeg(input_path, output_path)
    except (RuntimeError, ValueError, OSError) as e:
        logger.error(f"VOICE API: librosa audio conversion error: {e}")
        # Final fallback to FFmpeg
        return convert_audio_to_wav_ffmpeg(input_path, output_path)

# Fallback pydub conversion function
def convert_audio_to_wav_pydub(input_path, output_path):
    """Fallback pydub-based audio conversion."""
    try:
        from pydub import AudioSegment
        
        logger.info(f"VOICE API: Converting audio with pydub from {input_path} to {output_path}")
        
        # Load audio file (pydub automatically detects format)
        audio = AudioSegment.from_file(input_path)
        logger.info(f"VOICE API: Loaded audio - Duration: {len(audio)}ms, Channels: {audio.channels}, Sample rate: {audio.frame_rate}Hz")
        
        # Convert to Whisper-compatible format:
        # - 16kHz sample rate
        # - Mono (1 channel)  
        # - 16-bit PCM
        audio = audio.set_frame_rate(16000)  # 16kHz sample rate
        audio = audio.set_channels(1)        # Mono audio
        audio = audio.set_sample_width(2)    # 16-bit (2 bytes per sample)
        
        # Export as WAV
        audio.export(output_path, format="wav")
        
        # Verify output file was created
        if not os.path.exists(output_path):
            logger.error(f"VOICE API: Converted audio file not found: {output_path}")
            return False, "Converted audio file not created"
        
        converted_size = os.path.getsize(output_path)
        logger.info(f"VOICE API: Audio conversion successful - Output size: {converted_size} bytes")
        return True, "Audio conversion successful"
        
    except ImportError as e:
        logger.error(f"VOICE API: pydub not available, falling back to FFmpeg: {e}")
        # Last resort: FFmpeg
        return convert_audio_to_wav_ffmpeg(input_path, output_path)
    except (RuntimeError, ValueError, OSError) as e:
        logger.error(f"VOICE API: pydub audio conversion error: {e}")
        return False, f"Audio conversion error: {e}"

# Fallback FFmpeg conversion function
def convert_audio_to_wav_ffmpeg(input_path, output_path):
    """Fallback FFmpeg-based audio conversion."""
    try:
        # Find FFmpeg executable (try Playwright's bundled version first)
        ffmpeg_path = find_ffmpeg_executable()
        
        # Use ffmpeg to convert to 16kHz mono WAV (Whisper-compatible format)
        cmd = [
            ffmpeg_path, "-i", input_path,
            "-ar", "16000",  # 16kHz sample rate
            "-ac", "1",      # mono audio
            "-acodec", "pcm_s16le",  # 16-bit PCM
            output_path, "-y"  # overwrite output file
        ]
        
        logger.info(f"VOICE API: Converting audio format with FFmpeg: {' '.join(cmd)}")
        
        process = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30  # 30 second timeout for conversion
        )
        
        if process.returncode != 0:
            logger.error(f"VOICE API: Audio conversion failed: {process.stderr}")
            return False, f"Audio conversion failed: {process.stderr}"
        
        # Verify output file was created
        if not os.path.exists(output_path):
            logger.error(f"VOICE API: Converted audio file not found: {output_path}")
            return False, "Converted audio file not created"
        
        converted_size = os.path.getsize(output_path)
        logger.info(f"VOICE API: Audio conversion successful - Output size: {converted_size} bytes")
        return True, "Audio conversion successful"
        
    except subprocess.TimeoutExpired:
        logger.error("VOICE API: Audio conversion timed out")
        return False, "Audio conversion timed out"
    except (subprocess.CalledProcessError, OSError, RuntimeError) as e:
        logger.error(f"VOICE API: Audio conversion error: {e}")
        return False, f"Audio conversion error: {e}"

# Local tool paths (relative to backend directory)
WHISPER_CLI_PATH = "tools/voice/whisper.cpp/build/bin/whisper-cli"
WHISPER_MODEL_PATH = "tools/voice/whisper.cpp/models/ggml-base.bin"

# cmake + a compiler to build whisper.cpp; git to clone it. Allowlisted because
# the names are interpolated into a shell line run as root (same gate as the
# agent-display installer).
_WHISPER_APT_PACKAGES = frozenset({"git", "cmake", "build-essential"})
PIPER_MODEL_PATH = "tools/voice/piper-models/en_US-libritts-high.onnx"

# PERFORMANCE OPTIMIZATION: Voice configuration constants
DEFAULT_VOICE = "libritts"

# PERFORMANCE OPTIMIZATION: Whisper enhanced parameters for better accuracy
WHISPER_ENHANCED_PARAMS = {
    "temperature": 0.0,        # Lower temperature for more consistent results
    "temperature_inc": 0.2,    # Incremental temperature for beam search
    "no_speech_thold": 0.6,    # Threshold for detecting speech vs silence
    "entropy_thold": 2.4,      # Entropy threshold for word detection
    "logprob_thold": -1.0,     # Log probability threshold
    "best_of": 5,              # Number of best candidates to consider
    "beam_size": 5,            # Beam search size
    "word_thold": 0.01         # Word probability threshold
}

# ``license``: Whisper's weights, whisper.cpp's ggml conversions and the
# faster-whisper conversions are all MIT (read 2026-12-02).
# PERFORMANCE OPTIMIZATION: Multiple Whisper models for different use cases
WHISPER_MODELS = {
    "tiny": {
        "license": model_license.MIT,
        "path": "tools/voice/whisper.cpp/models/ggml-tiny.bin",
        "name": "Tiny (Fastest)",
        "description": "Fastest processing, good for real-time chat",
        "max_audio_seconds": 30,
        "avg_processing_ratio": 0.1  # 10% of audio length
    },
    "tiny.en": {
        "license": model_license.MIT,
        "path": "tools/voice/whisper.cpp/models/ggml-tiny.en.bin", 
        "name": "Tiny English (Fastest)",
        "description": "Fastest English-only processing, optimal for voice chat",
        "max_audio_seconds": 30,
        "avg_processing_ratio": 0.08  # 8% of audio length
    },
    "base": {
        "license": model_license.MIT,
        "path": "tools/voice/whisper.cpp/models/ggml-base.bin",
        "name": "Base (Balanced)",
        "description": "Good balance of speed and accuracy",
        "max_audio_seconds": 120,
        "avg_processing_ratio": 0.25  # 25% of audio length
    },
    "small": {
        "license": model_license.MIT,
        "path": "tools/voice/whisper.cpp/models/ggml-small.bin",
        "name": "Small (Accurate)",
        "description": "More accurate, slower processing",
        "max_audio_seconds": 300,
        "avg_processing_ratio": 0.4  # 40% of audio length
    },
    # faster-whisper names it "large-v3-turbo" (mobiuslabsgmbh/faster-whisper-large-v3-turbo)
    # and whisper.cpp publishes ggml-large-v3-turbo.bin in the same Hugging Face
    # repo as the others, so one id serves both engines. No avg_processing_ratio:
    # it has not been measured here.
    "large-v3-turbo": {
        "license": model_license.MIT,
        "path": "tools/voice/whisper.cpp/models/ggml-large-v3-turbo.bin",
        "name": "Large v3 Turbo (Most accurate)",
        "description": "Most accurate, multilingual; the largest download",
        "max_audio_seconds": 300,
    },
}

# DEFAULT MODEL for performance optimization
DEFAULT_WHISPER_MODEL = "tiny.en"  # Changed from base to tiny.en for performance

# Settings row holding the model chosen in Settings → Voice; transcription uses
# it whenever a request names no model. Unset means DEFAULT_WHISPER_MODEL.
SPEECH_MODEL_SETTING = "voice_speech_model"

# Chosen models already logged as falling back, so a deleted model warns once
# rather than on every utterance. Cleared when a choice is saved.
_speech_model_fallback_warned: Set[str] = set()


def get_speech_model() -> str:
    """The Whisper model chosen in Settings → Voice, or DEFAULT_WHISPER_MODEL."""
    from backend.utils.settings_utils import get_setting
    chosen = (get_setting(SPEECH_MODEL_SETTING, default="") or "").strip()
    return chosen if chosen in WHISPER_MODELS else DEFAULT_WHISPER_MODEL


def _faster_whisper_weights_installed(model_id: str) -> bool:
    from backend.utils import faster_whisper_utils as fw
    return fw.is_model_installed(model_id)


def resolve_speech_model(is_installed=None) -> str:
    """The model a transcription uses when its request names none.

    The saved choice; if its weights are gone and DEFAULT_WHISPER_MODEL's are
    present, the default, with one warning. Otherwise the choice itself, so a
    missing model is reported by name (SPEECH_MODEL_MISSING). Never downloads.

    `is_installed(model_id)` checks the engine the caller runs; the default is
    the faster-whisper weights /speech-to-text and the socket stream load.
    """
    chosen = get_speech_model()
    if chosen == DEFAULT_WHISPER_MODEL:
        return chosen
    check = is_installed or _faster_whisper_weights_installed
    if check(chosen) or not check(DEFAULT_WHISPER_MODEL):
        return chosen
    if chosen not in _speech_model_fallback_warned:
        _speech_model_fallback_warned.add(chosen)
        logger.warning(
            f"Voice API: speech model '{chosen}' is chosen in Settings but not installed; "
            f"transcribing with '{DEFAULT_WHISPER_MODEL}' until it is installed again"
        )
    return DEFAULT_WHISPER_MODEL

# ENHANCED WHISPER PARAMETERS for better speech detection
WHISPER_ENHANCED_PARAMS = {
    "no_speech_thold": 0.2,      # Lowered from 0.4 to 0.2 for better sensitivity (DEBUG: Very lenient)
    "temperature": 0.0,          # Use deterministic output
    "temperature_inc": 0.2,      # Fallback temperature increment
    "entropy_thold": 2.4,        # Entropy threshold for decoder fail
    "logprob_thold": -1.0,       # Log probability threshold
    "best_of": 3,                # Increased from 2 to 3 for better quality
    "beam_size": 5,              # Use beam search for better accuracy
    "word_thold": 0.01,          # Word timestamp probability threshold
    "max_len": 0,                # No character limit per segment
    "audio_ctx": 0,              # Use full audio context
}

# Configuration for Piper TTS voices
# ``license``: a Piper voice takes the license of the recordings it was
# trained on, named in its MODEL_CARD (rhasspy/piper-voices, read 2026-12-02).
_LESSAC_LICENSE = {
    "name": "Blizzard Challenge 2013 (Lessac) data license",
    "url": "https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html",
    "commercial": "no",
    "condition": "The recordings are licensed for research purposes only.",
}
PIPER_VOICES = {
    "kristin": {
        "license": model_license.PUBLIC_DOMAIN,  # LibriVox recordings
        "model": "tools/voice/piper-models/en_US-kristin-medium.onnx",
        "name": "Kristin (English US)",
        "description": "Natural female American English voice"
    },
    "ryan": {
        "license": model_license.CC_BY_NC_SA_4,  # RyanSpeech
        "model": "tools/voice/piper-models/en_US-ryan-high.onnx",
        "name": "Ryan (English US)",
        "description": "Natural male American English voice - High Quality"
    },
    "amy": {
        "license": model_license.CC_BY_4,  # Hi-Fi TTS
        "model": "tools/voice/piper-models/en_US-amy-medium.onnx",
        "name": "Amy (English US)",
        "description": "Clear female American English voice"
    },
    "joe": {
        "license": model_license.CC0_1,
        "model": "tools/voice/piper-models/en_US-joe-medium.onnx",
        "name": "Joe (English US)",
        "description": "Warm male American English voice"
    },
    "lessac": {
        "license": _LESSAC_LICENSE,
        "model": "tools/voice/piper-models/en_US-lessac-high.onnx",
        "name": "Lessac (English US)",
        "description": "Clear American English voice - High Quality"
    },
    "libritts": {
        "license": model_license.CC_BY_4,  # LibriTTS
        "model": "tools/voice/piper-models/en_US-libritts-high.onnx",
        "name": "LibriTTS (English US)",
        "description": "Natural expressive American English voice - High Quality"
    },
    "ljspeech": {
        "license": model_license.PUBLIC_DOMAIN,  # LJ Speech
        "model": "tools/voice/piper-models/en_US-ljspeech-high.onnx",
        "name": "LJ Speech (English US)",
        "description": "Clear female American English voice - High Quality"
    }
    # Can add more voices here as we download them
}
DEFAULT_VOICE = "libritts"

# What a stock machine (no Piper model downloaded, Audio Foundry off) is told
# when a reply should be spoken; the UI shows it once per failed reply. Voice
# settings are a dialog off the Chat section of Settings, and Audio Foundry
# speaks only with a Kokoro voice pack installed (see reply_tts_engine).
NO_VOICE_INSTALLED_MESSAGE = (
    "No voice is installed, so replies cannot be spoken. "
    "Install a voice in Voice Settings (Settings > Chat > Voice chat), "
    "or start the Audio Foundry plugin with a Kokoro voice pack installed."
)


def _piper_label(config: dict) -> str:
    return f"The Piper voice {config['name']}"


def _whisper_label(config: dict) -> str:
    return f"Whisper {config['name']}"


def license_entries():
    """``(entry, name)`` for every Piper voice and Whisper model, as the Commercial-safe models gates
    hand them to model_license. model_license builds its index of licenses
    that can be acknowledged from this."""
    for config in PIPER_VOICES.values():
        yield config, _piper_label(config)
    for config in WHISPER_MODELS.values():
        yield config, _whisper_label(config)


def piper_block_reason(voice_id: str) -> Optional[str]:
    """Why Commercial-safe models refuses a Piper voice, or None (also for an id the table lacks)."""
    config = PIPER_VOICES.get(voice_id)
    if not config:
        return None
    return model_license.commercial_block_reason(config, _piper_label(config))


def piper_file_block_reason(filename: str) -> Optional[str]:
    """piper_block_reason for a voice named by its .onnx file. A file the
    table does not list has no license on record here and is not refused."""
    for voice_id, config in PIPER_VOICES.items():
        if os.path.basename(config["model"]) == os.path.basename(filename):
            return piper_block_reason(voice_id)
    return None


def whisper_block_reason(model_id: str) -> Optional[str]:
    """Why Commercial-safe models refuses a Whisper model, or None."""
    config = WHISPER_MODELS.get(model_id)
    if not config:
        return None
    return model_license.commercial_block_reason(config, _whisper_label(config))


def _installed_piper_voice(voice: str) -> Optional[str]:
    """The Piper voice to speak with: the one asked for when its model is
    installed, else the default, else any installed voice; None when no Piper
    voice is installed. A caller's configured voice may name one this machine
    never downloaded (a fresh install has only the default)."""
    backend_path = get_backend_path()

    def installed(voice_id):
        config = PIPER_VOICES.get(voice_id)
        # A voice Commercial-safe models refuses is passed over like one that is not here.
        return (bool(config) and not piper_block_reason(voice_id)
                and file_complete(os.path.join(backend_path, config["model"])))

    for candidate in (voice, DEFAULT_VOICE, *PIPER_VOICES):
        if installed(candidate):
            return candidate
    return None

# Supported audio formats
# ogg: Firefox's MediaRecorder records Ogg/Opus; faster-whisper decodes it like webm.
SUPPORTED_AUDIO_FORMATS = {
    "mp3", "mp4", "mpeg", "mpga", "m4a", "wav", "webm", "ogg"
}

def allowed_audio_file(filename):
    """Check if the uploaded file is an allowed audio format."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in SUPPORTED_AUDIO_FORMATS


def get_audio_duration(file_path):
    """Get audio duration in seconds using ffprobe or estimate from file size."""
    logger.info(f"VOICE API: Getting audio duration for file: {file_path}")
    
    # Try ffprobe first (most accurate)
    try:
        cmd = ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0", file_path]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            duration = float(result.stdout.strip())
            logger.info(f"VOICE API: ffprobe detected duration: {duration:.2f} seconds")
            return duration
        else:
            logger.warning(f"VOICE API: ffprobe failed with return code {result.returncode}: {result.stderr}")
    except FileNotFoundError:
        logger.info("VOICE API: ffprobe not found in system PATH - using fallback duration estimation")
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, ValueError, OSError) as e:
        logger.warning(f"VOICE API: ffprobe error: {e} - using fallback duration estimation")
    except (RuntimeError, AttributeError) as e:
        logger.warning(f"VOICE API: Unexpected ffprobe error: {e} - using fallback duration estimation")
    
    # Try Python librosa for accurate duration (if available)
    try:
        import librosa
        duration = librosa.get_duration(path=file_path)
        logger.info(f"VOICE API: librosa detected duration: {duration:.2f} seconds")
        return duration
    except ImportError:
        logger.debug("VOICE API: librosa not available for duration detection")
    except (RuntimeError, ValueError, OSError) as e:
        logger.warning(f"VOICE API: librosa duration detection failed: {e}")
    
    # Try pydub for duration detection
    try:
        from pydub import AudioSegment
        audio = AudioSegment.from_file(file_path)
        duration = len(audio) / 1000.0  # Convert milliseconds to seconds
        logger.info(f"VOICE API: pydub detected duration: {duration:.2f} seconds")
        return duration
    except ImportError:
        logger.debug("VOICE API: pydub not available for duration detection")
    except (RuntimeError, ValueError, OSError) as e:
        logger.warning(f"VOICE API: pydub duration detection failed: {e}")
    
    # Fallback: estimate from file size (rough approximation)
    try:
        file_size = os.path.getsize(file_path)
        # Improved estimate based on typical audio compression ratios
        # WebM/Opus: ~8KB/sec, MP3: ~16KB/sec, WAV: ~176KB/sec
        # Use conservative estimate of ~12KB/sec for voice recordings
        estimated_duration = file_size / (12 * 1024)  # 12KB per second
        estimated_duration = max(1.0, min(estimated_duration, 600))  # Between 1 sec and 10 minutes
        logger.info(f"VOICE API: File size estimation - {file_size} bytes → {estimated_duration:.2f} seconds")
        return estimated_duration
    except (OSError, IOError) as e:
        logger.error(f"VOICE API: File size estimation failed: {e}")
        logger.info("VOICE API: Using default duration assumption of 30 seconds")
        return 30.0  # Conservative default for voice recordings


def select_optimal_whisper_model(audio_duration_seconds, preferred_model=None):
    """
    Select the optimal Whisper model based on audio duration and preferences.
    
    Args:
        audio_duration_seconds: Duration of audio in seconds
        preferred_model: User preferred model (overrides automatic selection)
        
    Returns:
        dict: Selected model configuration
    """
    # If user has a preference, use it (if available)
    if preferred_model and preferred_model in WHISPER_MODELS:
        return WHISPER_MODELS[preferred_model]
    
    # Automatic selection based on audio duration
    if audio_duration_seconds <= 15:
        # Very short audio: prioritize speed
        return WHISPER_MODELS["tiny.en"]
    elif audio_duration_seconds <= 60:
        # Short audio: balance speed and accuracy
        return WHISPER_MODELS["tiny"]
    elif audio_duration_seconds <= 300:
        # Medium audio: prefer accuracy
        return WHISPER_MODELS["base"]
    else:
        # Long audio: use most accurate model
        return WHISPER_MODELS["small"]


def ensure_whisper_model_downloaded(model_config):
    """
    Report whether a ggml Whisper model is on disk. Never downloads: weights
    arrive only through the voice model Install (_do_whisper_download).

    Args:
        model_config: Model configuration dict

    Returns:
        tuple: (available: bool, model_path: str, error_message: str)
    """
    backend_path = get_backend_path()
    model_path = os.path.join(backend_path, model_config["path"])

    problem = file_problem(model_path)
    if problem is None:
        return True, model_path, None
    if problem != MISSING:
        return False, model_path, f"{os.path.basename(model_path)} is incomplete ({problem}); install it again"

    return False, model_path, f"{os.path.basename(model_path)} is not installed"


def _whisper_missing_parts(backend_path, model_id, model_config):
    """Weights one Whisper model still needs on this machine.

    "ggml" is the file whisper-cli reads (/stream), needed only where
    whisper.cpp is built; "faster-whisper" is the CTranslate2 weights the
    in-process engine reads (/speech-to-text and the socket stream), needed
    only where faster-whisper is installed.
    """
    missing = []
    whisper_cli_built = os.path.exists(os.path.join(backend_path, WHISPER_CLI_PATH))
    if whisper_cli_built and not file_complete(os.path.join(backend_path, model_config["path"])):
        missing.append("ggml")
    try:
        from backend.utils import faster_whisper_utils as fw
        if fw.FASTER_WHISPER_AVAILABLE and not fw.is_model_installed(model_id):
            missing.append("faster-whisper")
    except Exception as e:  # noqa: BLE001 - a status read must not fail here
        logger.warning(f"Voice API: could not check faster-whisper weights for {model_id}: {e}")
        missing.append("faster-whisper")
    return missing


def _whisper_download_mb(model_id, missing):
    """Approximate download size for the missing parts of one Whisper model.

    The CTranslate2 weights are about the size of the ggml file (tiny.en: 75 MB
    of weights against a 74 MB ggml file; small.en: 464 MB against the 466 MB
    listed in WHISPER_MODEL_SIZES_MB), so each missing part counts once.
    """
    return WHISPER_MODEL_SIZES_MB.get(model_id, 100) * max(len(missing), 1)


def _speech_model_missing_response(model_id):
    """409 whose error text voice clients show as-is, naming the model to install."""
    from backend.utils.faster_whisper_utils import SPEECH_MODEL_MISSING_MESSAGE
    return jsonify({
        "error": SPEECH_MODEL_MISSING_MESSAGE,
        "code": "SPEECH_MODEL_MISSING",
        "model_type": "whisper",
        "model_id": model_id,
    }), 409


def _download_ggml_model_direct(model_name, model_path):
    """Download a ggml whisper model straight from Hugging Face.

    The old path shelled out to whisper.cpp/models/download-ggml-model.sh,
    which only exists after the whisper.cpp repo has been cloned — on a
    machine where step 7 of start.sh never ran (or ran --no-voice), every
    model download failed with 'Download script not found'. The script is
    just a wget wrapper around this exact URL, so depend on the URL, not
    the clone. (Recurring issue — this removes the dependency for good.)
    """
    from urllib.request import urlopen, Request

    os.makedirs(os.path.dirname(model_path), exist_ok=True)
    url = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
           f"ggml-{model_name}.bin")
    tmp_path = model_path + ".download"
    req = Request(url, headers={"User-Agent": "guaardvark-voice/1.0"})
    with urlopen(req, timeout=60) as resp, open(tmp_path, "wb") as f:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    size = os.path.getsize(tmp_path)
    if size < 1024 * 1024:  # every ggml whisper model is >1MB
        os.unlink(tmp_path)
        raise RuntimeError(
            f"Downloaded ggml-{model_name}.bin is suspiciously small "
            f"({size} bytes) — aborting")
    os.replace(tmp_path, model_path)

def _narrations_dir() -> str:
    """Folder narration audio is written to and served from, under the configured output root."""
    from backend import config

    return os.path.join(config.OUTPUT_DIR, "narrations")


def get_backend_path():
    """Get the absolute path to the backend directory."""
    return os.path.dirname(os.path.abspath(__file__)).replace('/api', '')

def parse_whisper_output(raw_output):
    """Enhanced parsing of Whisper output with better text extraction."""
    if not raw_output:
        return ""
    
    # Find lines that contain the actual transcription (not debug info)
    lines = raw_output.strip().split('\n')
    text_lines = []
    
    for line in lines:
        stripped_line = line.strip()
        # Skip debug/technical lines but keep transcription text
        if (stripped_line and 
            not stripped_line.startswith('whisper_') and
            not stripped_line.startswith('system_info:') and
            not stripped_line.startswith('main:') and
            not stripped_line.startswith('loading model') and
            not stripped_line.startswith('processing') and
            not stripped_line.startswith('backends') and
            'time =' not in stripped_line and
            'use gpu' not in stripped_line and
            'threads' not in stripped_line and
            'model size' not in stripped_line and
            'compute buffer' not in stripped_line and
            'mel length' not in stripped_line and
            'total time' not in stripped_line and
            'load time' not in stripped_line and
            'fallbacks' not in stripped_line and
            'sampling strategy' not in stripped_line and
            '[' not in stripped_line and ']' not in stripped_line):  # Skip timestamp lines
            text_lines.append(stripped_line)
    
    # Join meaningful lines and clean up
    final_text = ' '.join(text_lines).strip()
    
    # Additional cleanup for common whisper artifacts
    final_text = final_text.replace('(music)', '').replace('(applause)', '').replace('(laughter)', '').strip()
    
    return final_text

def _transcribe_via_whisper_server(audio_path: str) -> str:
    """Transcribe an audio file via a running whisper.cpp HTTP server.

    whisper.cpp's server exposes POST /inference as multipart/form-data with a
    ``file`` part carrying the audio bytes (not a path). We save the uploaded
    audio to a temp WAV, POST it as the file part, and return the transcribed
    text.
    """
    try:
        with open(audio_path, "rb") as f:
            resp = requests.post(
                f"{WHISPER_SERVER_URL}/inference",
                files={"file": (Path(audio_path).name, f, "audio/wav")},
                data={"temperature": "0.0", "response_format": "json"},
                timeout=120,
            )
        resp.raise_for_status()
        data = resp.json()
        text = (data.get("text") or "").strip()
        return text
    except Exception as e:
        logger.error(f"Voice API: whisper-server transcription failed: {e}")
        raise


@voice_bp.route("/speech-to-text", methods=["POST"])
def speech_to_text():
    """Transcribe one uploaded recording on this machine.

    The voice session sends one request per utterance, so every way out of
    the handler, silence and errors included, gives the rate-limit slot back.
    """
    logger.info("Voice API: Received speech-to-text request (LOCAL) - PERFORMANCE OPTIMIZED")

    # PERFORMANCE OPTIMIZATION: Rate limiting check
    allowed, message = check_rate_limit(request)
    if not allowed:
        return error_response(f"Rate limit exceeded: {message}", 429, "RATE_LIMITED")
    try:
        return _speech_to_text_response()
    finally:
        release_rate_limit(request)


def _speech_runs_on_cpu() -> bool:
    """Would this request's transcription compete with load on the processor?"""
    if USE_WHISPER_SERVER:
        # An outside whisper.cpp server: where it runs is not known here.
        return True
    try:
        from backend.utils.faster_whisper_utils import runs_on_cpu
        return runs_on_cpu()
    except Exception:  # noqa: BLE001
        return True


def _speech_to_text_response():
    """Body of POST /speech-to-text, run while holding a rate-limit slot."""
    # A busy processor turns speech away only when the speech model would run
    # on it too; on the card, transcription does not compete with that load.
    # The device is checked first because measuring the load takes a second.
    if _speech_runs_on_cpu():
        system_status = process_monitor.get_system_status()
        if system_status.get("system_overloaded", False):
            return jsonify({
                "error": "The processor is too busy to turn speech into text right now. Try again in a moment.",
                "code": "CPU_BUSY",
                "system_status": system_status,
            }), 503
    
    try:
        # Check for file upload
        if "audio" not in request.files:
            return error_response("No audio file provided", 400, "MISSING_FILE")
        
        audio_file = request.files["audio"]
        if audio_file.filename == "":
            return error_response("No audio file selected", 400, "EMPTY_FILE")
        
        if not allowed_audio_file(audio_file.filename):
            return error_response("Unsupported audio format", 400, "UNSUPPORTED_FORMAT")
        
        # Optional: route STT through an already-running whisper.cpp HTTP server.
        if USE_WHISPER_SERVER:
            try:
                import io
                from backend.utils.faster_whisper_utils import decode_audio
                audio_bytes = audio_file.read()
                audio_array = decode_audio(io.BytesIO(audio_bytes))
                audio_duration = len(audio_array) / 16000.0

                # Save to a temp WAV the whisper-server can read from disk.
                tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
                tmp_path = tmp.name
                tmp.close()
                try:
                    import wave
                    with wave.open(tmp_path, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(16000)
                        wf.writeframes((audio_array * 32767).astype("int16").tobytes())

                    start_time = time.time()
                    final_text = _transcribe_via_whisper_server(tmp_path)
                    processing_time = time.time() - start_time
                    logger.info(f"Voice API: whisper-server completed in {processing_time:.2f}s")

                    if final_text:
                        return jsonify({
                            "text": final_text,
                            "transcribed_text": final_text,
                            "duration": audio_duration,
                            "processing_time": round(processing_time, 3),
                            "model_used": "whisper-server",
                            "engine": "whisper-server",
                        })
                    else:
                        return jsonify({"error": "No speech detected in audio"}), 400
                finally:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            except Exception as ws_err:
                logger.error(f"Voice API: whisper-server path failed ({ws_err})")
                return jsonify({"error": f"Speech recognition failed: {str(ws_err)}"}), 500
        
        # A model named in the request wins; otherwise the one chosen in
        # Settings → Voice. Either way select_optimal_whisper_model returns it
        # as given, so its duration-based pick never replaces a choice.
        requested_model = (request.form.get('model') or '').strip()
        preferred_model = requested_model if requested_model in WHISPER_MODELS else resolve_speech_model()
        
        # PERFORMANCE OPTIMIZATION: In-memory audio decoding & STT
        try:
            from backend.utils.faster_whisper_utils import decode_audio
            from backend.utils.faster_whisper_utils import (
                transcribe_audio_faster, FASTER_WHISPER_AVAILABLE, SpeechModelMissing,
            )

            if FASTER_WHISPER_AVAILABLE:
                logger.info("Voice API: Using faster-whisper with in-memory audio decoding")
                # Read audio file into memory
                audio_bytes = audio_file.read()
                import io
                audio_io = io.BytesIO(audio_bytes)
                
                # Decode audio in memory
                audio_array = decode_audio(audio_io)
                audio_duration = len(audio_array) / 16000.0
                
                # Select optimal model based on audio duration
                selected_model = select_optimal_whisper_model(audio_duration, preferred_model)
                model_id = os.path.basename(selected_model.get('path', 'ggml-tiny.en.bin'))
                model_id = model_id.replace('ggml-', '').replace('.bin', '') or 'tiny.en'
                
                logger.info(f"Voice API: Using faster-whisper (model={model_id}), duration={audio_duration:.2f}s")
                start_time = time.time()
                try:
                    final_text, processing_time = transcribe_audio_faster(audio_array, model_size=model_id)
                except SpeechModelMissing as missing:
                    logger.info(f"Voice API: speech model '{missing.model_size}' is not installed")
                    return _speech_model_missing_response(missing.model_size)
                logger.info(f"Voice API: faster-whisper completed in {processing_time:.2f}s")
                
                if final_text:
                    return jsonify({
                        "text": final_text,
                        "transcribed_text": final_text,
                        "duration": audio_duration,
                        "processing_time": round(processing_time, 3),
                        "model_used": model_id,
                        "engine": "faster-whisper",
                    })
                else:
                    logger.warning("Voice API: faster-whisper returned empty text")
                    return jsonify({"error": "No speech detected in audio"}), 400
        except Exception as fw_err:
            logger.error(f"Voice API: faster-whisper unavailable or failed ({fw_err})")
            return jsonify({"error": f"Speech recognition failed: {str(fw_err)}"}), 500
            
    except Exception as e:
        logger.error(f"Voice API: Speech-to-text failed: {e}", exc_info=True)
        return jsonify({"error": f"Speech recognition failed: {str(e)}"}), 500

import uuid
import struct

# In-memory queue for TTS streaming requests
# Maps stream_id -> {"text": "...", "voice": "..."}
tts_stream_queue = {}

@voice_bp.route("/text-to-speech", methods=["POST"])
def text_to_speech():
    """Convert text to speech using local Piper TTS."""
    logger.info("Voice API: Received text-to-speech request (LOCAL)")
    
    try:
        data = request.get_json()
        if not data:
            return jsonify({"error": "Request must be JSON"}), 400
        
        text = data.get("text")
        # A caller that names no voice (the Discord bot, tools) speaks with
        # the system voice when one is chosen.
        voice = data["voice"] if "voice" in data else (_system_voice() or DEFAULT_VOICE)
        # The voice a person chose (in the request, or as the system voice);
        # None when the engine's default is all that was asked for.
        picked = (data["voice"] if "voice" in data else _system_voice()) or None
        stream = bool(data.get("stream", False))
        
        if not text:
            return jsonify({"error": "Text is required"}), 400
        
        # Clean text for better speech synthesis
        cleaned_text = text
        cleaned_text = re.sub(r'\*{1,3}([^*]+)\*{1,3}', r'\1', cleaned_text)
        cleaned_text = re.sub(r'_{1,3}([^_]+)_{1,3}', r'\1', cleaned_text)
        cleaned_text = re.sub(r'#{1,6}\s*([^\n]+)', r'\1', cleaned_text)
        cleaned_text = re.sub(r'```[^`]*```', '', cleaned_text)
        cleaned_text = re.sub(r'`([^`]+)`', r'\1', cleaned_text)
        cleaned_text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned_text)
        cleaned_text = re.sub(r'<[^>]*>', '', cleaned_text)
        cleaned_text = re.sub(r'\s+', ' ', cleaned_text)
        cleaned_text = re.sub(r'[•\-\*]\s*', '', cleaned_text)
        cleaned_text = re.sub(r'\n\s*\n', '. ', cleaned_text)
        cleaned_text = re.sub(r'\n', ', ', cleaned_text)
        cleaned_text = re.sub(r'\s*\.\s*\.\s*\.', '. ', cleaned_text)
        cleaned_text = re.sub(r'[!]{2,}', '!', cleaned_text)
        cleaned_text = re.sub(r'[?]{2,}', '?', cleaned_text)
        cleaned_text = cleaned_text.strip()
        if cleaned_text and not cleaned_text[-1] in '.!?':
            cleaned_text += '.'
        
        text_for_tts = cleaned_text if cleaned_text else text

        # Conversational TTS: try Audio Foundry (Kokoro — natural, fast) FIRST,
        # then fall through to Piper (CPU-floor) on miss/timeout. Mirrors the
        # /narrate expressive route so no-plugin installs still speak.
        narrations_dir = _narrations_dir()
        os.makedirs(narrations_dir, exist_ok=True)

        if _is_saved_voice(voice):
            # A saved voice is the person's own; no other voice stands in for
            # it. Chatterbox does not stream, so the file path serves it.
            af_result, failure = _speak_saved_voice(text_for_tts, "wav", narrations_dir, voice)
            if failure is not None:
                return failure
            af_result["audio_url"] = f"/api/voice/audio/{af_result['filename']}"
            af_result["text"] = text
            return jsonify(af_result)

        # The voice setting names Piper voices; Kokoro speaks one only when it
        # is also a Kokoro voice id, and its default voice otherwise.
        kokoro_voice = _kokoro_voice_for(voice)
        kokoro_note = None if kokoro_voice else voice_substitution(picked, _kokoro_default_voice(), "kokoro")
        if stream:
            # Streaming response for first-chunk latency (voice specialist rec).
            audio_chunks = _open_audio_foundry_stream(text_for_tts, kokoro_voice)
            if audio_chunks is not None:
                return Response(audio_chunks, mimetype="audio/wav",
                                headers=_substitution_headers(kokoro_note))
        af_result = _try_audio_foundry_voice(text_for_tts, "wav", narrations_dir, voice_id=kokoro_voice)
        if af_result is not None:
            if kokoro_note:
                af_result["substituted"] = kokoro_note
            # _try_audio_foundry_voice yields a /voice/audio/<file> path (the
            # /narrate convention, consumed under BASE_URL=/api). The
            # /text-to-speech consumer (VoiceContext.speak) prepends BACKEND_URL
            # (origin, no /api), so rewrite to the fully-prefixed route.
            af_result["audio_url"] = f"/api/voice/audio/{af_result['filename']}"
            af_result["text"] = text
            logger.info("Voice API: text-to-speech via audio_foundry (%s)", af_result["engine"])
            return jsonify(af_result)
        logger.info("Voice API: text-to-speech falling back to Piper (voice=%s)", voice)

        # The chosen voice may be a Kokoro id (Audio Foundry was running when
        # it was picked); Piper then speaks with its default or any installed voice.
        blocked = piper_block_reason(voice)
        if blocked:
            return jsonify({"error": str(blocked), "code": "license_not_commercial",
                            "license": model_license.refusal_details(blocked)}), 409
        piper_voice = _installed_piper_voice(voice)
        if piper_voice is None:
            return jsonify({
                "error": NO_VOICE_INSTALLED_MESSAGE,
                "code": "no_voice_installed",
            }), 503
        substituted = voice_substitution(picked, piper_voice, "piper-tts")
        if piper_voice != voice:
            logger.info("Voice API: Piper voice %s is not installed; speaking with %s", voice, piper_voice)
            voice = piper_voice

        # Generate a unique stream ID
        stream_id = str(uuid.uuid4())
        tts_stream_queue[stream_id] = {
            "text": text_for_tts,
            "voice": voice,
            "created_at": time.time()
        }
        
        # Clean up old stream requests (older than 5 minutes)
        current_time = time.time()
        keys_to_delete = [k for k, v in tts_stream_queue.items() if current_time - v.get("created_at", 0) > 300]
        for k in keys_to_delete:
            del tts_stream_queue[k]
            
        return jsonify({
            "audio_url": f"/api/voice/stream-tts/{stream_id}",
            "text": text,
            "voice": voice,
            "engine": "piper-tts-stream",
            **({"substituted": substituted} if substituted else {}),
        })
    except Exception as e:
        logger.error(f"Voice API: Text-to-speech request failed: {e}", exc_info=True)
        return jsonify({"error": f"Text-to-speech request failed: {str(e)}"}), 500

@voice_bp.route("/stream-tts/<stream_id>", methods=["GET"])
def stream_tts(stream_id):
    """Stream TTS audio for a given stream ID."""
    if stream_id not in tts_stream_queue:
        return jsonify({"error": "Stream ID not found or expired"}), 404
        
    request_data = tts_stream_queue.get(stream_id)
    text = request_data["text"]
    voice = request_data["voice"]
    
    backend_path = get_backend_path()
    voice_config = PIPER_VOICES[voice]
    piper_model = os.path.join(backend_path, voice_config["model"])
    
    if not file_complete(piper_model):
        return jsonify({"error": f"Piper model not found: {voice}"}), 500

    # Get sample rate from config
    sample_rate = 22050
    config_path = piper_model + ".json"
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r') as f:
                config_data = json.load(f)
                sample_rate = config_data.get("audio", {}).get("sample_rate", 22050)
        except Exception:
            pass

    def generate_audio():
        channels = 1
        bits_per_sample = 16
        byte_rate = sample_rate * channels * (bits_per_sample // 8)
        block_align = channels * (bits_per_sample // 8)

        # WAV header with 0xFFFFFFFF for unknown size
        header = b'RIFF' + struct.pack('<I', 0xFFFFFFFF) + b'WAVE'
        header += b'fmt ' + struct.pack('<I', 16) + struct.pack('<H', 1) + struct.pack('<H', channels)
        header += struct.pack('<I', sample_rate) + struct.pack('<I', byte_rate)
        header += struct.pack('<H', block_align) + struct.pack('<H', bits_per_sample)
        header += b'data' + struct.pack('<I', 0xFFFFFFFF)
        
        yield header

        import sys
        cmd = [
            sys.executable, "-m", "piper",
            "--model", piper_model,
            "--output-raw"
        ]
        
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=backend_path
        )
        
        try:
            process.stdin.write(text.encode('utf-8'))
            process.stdin.close()
            
            while True:
                chunk = process.stdout.read(4096)
                if not chunk:
                    break
                yield chunk
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=2)

    from flask import Response
    return Response(generate_audio(), mimetype="audio/wav")

def _kokoro_voice_for(voice: Optional[str]) -> Optional[str]:
    """``voice`` when it is one of Audio Foundry's Kokoro voices, else None
    (Kokoro's default voice).

    Piper ids such as 'libritts' are not Kokoro voices, and Audio Foundry
    refuses a voice it does not offer rather than substitute one.
    """
    if not voice:
        return None
    try:
        from backend.services.audio_foundry_models import kokoro_voice_ids
        return voice if voice in kokoro_voice_ids() else None
    except Exception as e:  # noqa: BLE001 - catalog unreadable: speak with the default voice
        logger.warning("Voice API: Kokoro voice catalog unreadable (%s)", e)
        return None


def _voice_name(voice_id: str) -> str:
    """The name a person sees for a Piper or Kokoro voice id."""
    if voice_id in PIPER_VOICES:
        return PIPER_VOICES[voice_id]["name"]
    try:
        from backend.services.audio_foundry_models import voice_label
        return voice_label(voice_id)
    except Exception:  # noqa: BLE001 - the id still names it
        return voice_id


def _kokoro_default_voice() -> Optional[str]:
    try:
        from backend.services.audio_foundry_models import kokoro_catalog
        return kokoro_catalog().get("default")
    except Exception:  # noqa: BLE001 - the note then names the engine only
        return None


def voice_substitution(picked: Optional[str], used: Optional[str], engine: str) -> Optional[dict]:
    """What to tell a caller whose picked voice is not the one that spoke, or
    None when it is (or when no voice was picked).

    ``reason`` is ``voice_not_installed`` (a Piper voice whose model is not on
    this machine; ``install`` names it), ``engine_not_running`` (a Kokoro voice
    while Audio Foundry cannot speak; ``install`` names the plugin) or
    ``kokoro_speaks`` (a Piper voice while Kokoro speaks replies).
    """
    if not picked or picked == used:
        return None
    note = {"picked": picked, "picked_name": _voice_name(picked), "used": used,
            "used_name": _voice_name(used) if used else None, "engine": engine}
    used_name = note["used_name"] or "its default voice"
    if engine == "kokoro":
        note["reason"] = "kokoro_speaks"
        note["message"] = (
            f"'{note['picked_name']}' is a Piper voice. Kokoro speaks replies while Audio Foundry "
            f"runs, so this was spoken with {used_name}. Pick a Kokoro voice in Voice Settings, "
            "or stop Audio Foundry to hear Piper voices.")
    elif picked in PIPER_VOICES:
        note["reason"] = "voice_not_installed"
        note["install"] = {"type": "piper", "voice_id": picked}
        note["message"] = (
            f"The voice '{note['picked_name']}' is not installed, so this was spoken with "
            f"{used_name}. Install it in Voice Settings (Settings > Chat > Voice chat).")
    else:
        note["reason"] = "engine_not_running"
        note["install"] = {"type": "plugin", "plugin": "audio_foundry"}
        note["message"] = (
            f"'{note['picked_name']}' is spoken by Kokoro in Audio Foundry, which did not answer "
            f"(stopped, or no Kokoro voice pack installed), so this was spoken with Piper's "
            f"{used_name}. Start Audio Foundry on the Plugins page to hear it.")
    return note


def _substitution_headers(note: Optional[dict]) -> dict:
    """The note for a response whose body is audio bytes."""
    if not note:
        return {}
    return {"X-Voice-Substituted": json.dumps(note, ensure_ascii=True),
            "Access-Control-Expose-Headers": "X-Voice-Substituted"}


def _system_voice() -> str:
    """The chosen system voice (backend/services/system_voice.py), '' when none."""
    try:
        from backend.services.system_voice import system_voice
        return system_voice()
    except Exception as e:  # noqa: BLE001 - settings unreadable: the caller's own default speaks
        logger.warning("Voice API: system voice unreadable (%s)", e)
        return ""


def _is_saved_voice(voice) -> bool:
    """Whether ``voice`` is a saved cloned voice id (``clone:<clip>``)."""
    from backend.services.audio_foundry_models import is_saved_voice_id
    return is_saved_voice_id(voice)


def _saved_voice_name(voice: str) -> str:
    from backend.services.audio_foundry_models import voice_label
    label = voice_label(voice)
    return label[len("clone:"):] if label == voice else label


def _saved_voice_problem(voice: str) -> Optional[str]:
    """Why the saved voice cannot be spoken with (its clip was deleted, or
    consent was withdrawn), or None. Read from disk, so the reason is known
    with Audio Foundry stopped."""
    from backend.services.audio_foundry_models import saved_voices, voice_consent
    try:
        saved_voices().resolve(voice)
    except (voice_consent().ConsentRequired, saved_voices().UnknownSavedVoice) as e:
        return str(e)
    return None


def _speak_saved_voice(text: str, output_format: str, narrations_dir: str, voice: str):
    """Speak ``text`` with a saved voice through Audio Foundry (Chatterbox).

    Returns ``(result, None)``, or ``(None, error response)`` saying why the
    voice could not speak. Never falls back to another voice: a person who
    chose their own voice is told when it cannot be used.
    """
    name = _saved_voice_name(voice)
    problem = _saved_voice_problem(voice)
    if problem:
        return None, (jsonify({
            "error": f"Your saved voice '{name}' can no longer be used: {problem}",
            "code": "saved_voice_unavailable",
            "voice": voice,
        }), 403)
    result, failure = _request_audio_foundry_voice(text, output_format, narrations_dir, voice_id=voice)
    if result is not None:
        logger.info("Voice API: saved voice %s spoken via audio_foundry (%s)", voice, result["engine"])
        return result, None
    if failure["kind"] == "unreachable":
        return None, (jsonify({
            "error": (f"Your saved voice '{name}' is spoken by the Audio Foundry plugin, which is not "
                      "running. Start Audio Foundry on the Plugins page, or choose another voice."),
            "code": "audio_foundry_not_running",
            "voice": voice,
        }), 503)
    if failure["kind"] == "refused":
        # 403 is the plugin's consent check; other refusals (Chatterbox not
        # installed, a bad request) carry their own status.
        status = failure["status"] if 400 <= failure["status"] < 500 else 502
        return None, (jsonify({
            "error": f"Your saved voice '{name}' could not speak: {failure['message']}",
            "code": "saved_voice_unavailable" if status == 403 else "saved_voice_failed",
            "voice": voice,
        }), status)
    return None, (jsonify({
        "error": f"Your saved voice '{name}' could not speak: {failure['message']}",
        "code": "saved_voice_failed",
        "voice": voice,
    }), 502)


def _audio_foundry_error_text(resp) -> str:
    """The plugin's own words for a refusal (FastAPI's ``detail``), else the body."""
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    return (resp.text or "").strip()[:300] or f"Audio Foundry answered {resp.status_code}."


def _open_audio_foundry_stream(text: str, voice_id: Optional[str]):
    """Start Audio Foundry's streamed Kokoro voice; an iterator of WAV bytes, or None.

    The request is sent and its status read before anything is returned, so a
    refusal or a stopped plugin falls back to the file path (and Piper) instead
    of reaching the client as bytes of an error message played as audio.
    """
    payload = {"text": text, "backend": "kokoro", "output_format": "wav"}
    if voice_id:
        payload["voice_id"] = voice_id
    try:
        resp = requests.post(
            f"{AUDIO_FOUNDRY_URL}/generate/voice/stream", json=payload, stream=True,
            timeout=(2, 180),  # 2s connect — fails fast when plugin is off
        )
    except requests.exceptions.RequestException as e:
        logger.info("Voice API: audio_foundry stream unreachable (%s) — using the file path", e)
        return None
    if resp.status_code != 200:
        logger.warning("Voice API: audio_foundry stream returned %d: %s — using the file path",
                       resp.status_code, resp.text[:200])
        resp.close()
        return None

    def chunks():
        try:
            for chunk in resp.iter_content(chunk_size=4096):
                if chunk:
                    yield chunk
        finally:
            resp.close()

    return chunks()


def _try_audio_foundry_voice(text: str, output_format: str, narrations_dir: str,
                             voice_id: Optional[str] = None) -> Optional[Dict]:
    """Hand the request off to the Audio Foundry plugin (Kokoro primary for natural conversational TTS per team audit,
    with Chatterbox for cloning). Returns a Piper-shaped response dict on success, or None
    when the plugin is disabled, unreachable, or errors out — caller falls
    back to Piper so the user never sees a broken button.

    Multi-section scripts are flattened into a single text body; Chatterbox
    handles long-text chunking internally (see voice_gen_chatterbox.py).
    """
    result, _failure = _request_audio_foundry_voice(text, output_format, narrations_dir, voice_id=voice_id)
    return result


def _request_audio_foundry_voice(text: str, output_format: str, narrations_dir: str,
                                 voice_id: Optional[str] = None):
    """One /generate/voice call. Returns ``(result, None)`` on success, else
    ``(None, {"kind", "message", "status"})`` with kind ``unreachable`` (the
    plugin did not answer), ``refused`` (it answered with an error status) or
    ``failed`` (its answer or its file could not be used).

    ``backend`` is sent as "kokoro" for every voice: the plugin speaks a saved
    voice (``clone:<clip>``) with Chatterbox whatever backend is named.
    """
    payload = {"text": text, "backend": "kokoro", "output_format": output_format}
    if voice_id:
        payload["voice_id"] = voice_id
    try:
        resp = requests.post(
            f"{AUDIO_FOUNDRY_URL}/generate/voice",
            json=payload,
            timeout=(2, 180),  # 2s connect — fails fast when plugin is off
        )
    except (requests.exceptions.ConnectionError, requests.exceptions.ConnectTimeout) as e:
        # Connection refused / DNS / connect timeout. Plugin probably not running.
        logger.info("Voice API: audio_foundry unreachable (%s)", e)
        return None, {"kind": "unreachable", "message": str(e), "status": None}
    except requests.exceptions.RequestException as e:
        logger.info("Voice API: audio_foundry request failed (%s)", e)
        message = ("Audio Foundry took longer than 180 seconds to answer."
                   if isinstance(e, requests.exceptions.ReadTimeout) else str(e))
        return None, {"kind": "failed", "message": message, "status": None}

    if resp.status_code != 200:
        logger.warning("Voice API: audio_foundry returned %d: %s", resp.status_code, resp.text[:200])
        return None, {"kind": "refused", "message": _audio_foundry_error_text(resp), "status": resp.status_code}

    try:
        body = resp.json()
        src_path = body["path"]
        meta = body.get("meta") or {}
        actual_backend = meta.get("backend", "audio_foundry")
        duration = body.get("duration_s", 0.0)
    except (ValueError, KeyError) as e:
        logger.warning("Voice API: audio_foundry response malformed (%s)", e)
        return None, {"kind": "failed", "message": "Audio Foundry's answer could not be read.", "status": None}

    if not os.path.exists(src_path):
        logger.warning("Voice API: audio_foundry path %s missing", src_path)
        return None, {"kind": "failed", "message": "Audio Foundry's audio file is missing.", "status": None}

    # Copy into narrations dir under the existing naming so /voice/audio/ can
    # serve it without changing the security check on that endpoint.
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_filename = f"narration_{timestamp}.{output_format}"
    try:
        out_path = contained_path(narrations_dir, out_filename)
        shutil.copy2(src_path, out_path)
    except (OSError, IOError, PathEscapesRoot) as e:
        logger.warning("Voice API: failed to stage audio_foundry output (%s)", e)
        return None, {"kind": "failed", "message": f"The audio could not be saved: {e}", "status": None}

    return {
        "audio_url": f"/voice/audio/{out_filename}",
        "filename": out_filename,
        "duration_seconds": round(float(duration), 2),
        "sections": 1,
        "total_sections": 1,
        "voice": meta.get("voice") or actual_backend,
        "output_format": output_format,
        "engine": actual_backend,  # "chatterbox" or "kokoro" — whichever ran
    }, None


@voice_bp.route("/narrate", methods=["POST"])
def narrate():
    """Generate narration audio from a multi-section script.

    Default path: per-section Piper TTS, concatenated with pydub. When the
    caller asks for the Expressive engine ("bark" kept as a back-compat
    alias), hand off to the audio_foundry plugin (Chatterbox/Kokoro). If
    that plugin is disabled or unreachable, transparently fall through to
    Piper so the user never sees a broken button.
    """
    logger.info("Voice API: Received narration request")

    try:
        data = request.get_json()
        if not data:
            return jsonify({"error": "Request must be JSON"}), 400

        script = data.get("script")
        engine = data.get("engine", "piper")
        voice = data.get("voice", DEFAULT_VOICE)
        # Checked for a saved voice only: the voice named, else the system voice.
        foundry_voice = data.get("voice") or _system_voice()
        pause_between = float(data.get("pause_between_sections", 1.0))
        output_format = data.get("output_format", "wav").lower()

        if not script:
            return jsonify({"error": "Script is required"}), 400

        # Validate output format early — needed by both engines.
        if output_format not in ("wav", "mp3"):
            output_format = "wav"

        # Ensure narrations output directory exists — both engines write here.
        narrations_dir = _narrations_dir()
        backend_path = get_backend_path()
        os.makedirs(narrations_dir, exist_ok=True)

        # A saved voice is spoken by Audio Foundry on either engine (Piper has
        # no cloned voices) and by nothing else: a failure is reported.
        if _is_saved_voice(foundry_voice):
            if isinstance(script, list):
                text_body = "\n\n".join(s for s in script if isinstance(s, str) and s.strip())
            else:
                text_body = str(script)
            af_result, failure = _speak_saved_voice(text_body, output_format, narrations_dir, foundry_voice)
            return failure if failure is not None else jsonify(af_result)

        # Expressive route: try audio_foundry first, fall through to Piper on miss.
        # "bark" stays accepted for back-compat with older frontend builds.
        if engine in ("expressive", "bark"):
            text_body = (
                "\n\n".join(s for s in script if isinstance(s, str) and s.strip())
                if isinstance(script, list)
                else str(script)
            )
            # The picked voice narrates when Audio Foundry has it; a Piper id
            # is not one of its voices, so its default voice speaks then.
            af_result = _try_audio_foundry_voice(
                text_body, output_format, narrations_dir, voice_id=_kokoro_voice_for(voice))
            if af_result is not None:
                if _kokoro_voice_for(voice) is None:
                    note = voice_substitution(data.get("voice"), _kokoro_default_voice(), "kokoro")
                    if note:
                        af_result["substituted"] = note
                logger.info("Voice API: Narration via audio_foundry (%s)", af_result["engine"])
                return jsonify(af_result)
            # else: fall through to Piper with the user-selected voice
            logger.info("Voice API: Expressive narration falling back to Piper (voice=%s)", voice)

        # Accept string (split on double-newline) or array of sections
        if isinstance(script, str):
            sections = [s.strip() for s in re.split(r'\n\s*\n', script) if s.strip()]
        elif isinstance(script, list):
            sections = [s.strip() for s in script if isinstance(s, str) and s.strip()]
        else:
            return jsonify({"error": "Script must be a string or array of strings"}), 400

        if not sections:
            return jsonify({"error": "Script contains no non-empty sections"}), 400

        # The voice setting lists Audio Foundry's voices while it runs; Piper
        # narrates one of those ids with its own default voice.
        if voice not in PIPER_VOICES and _kokoro_voice_for(voice) is None:
            return jsonify({
                "error": f"Invalid voice. Must be one of: {list(PIPER_VOICES.keys())}"
            }), 400

        blocked = piper_block_reason(voice)
        if blocked:
            return jsonify({"error": str(blocked), "code": "license_not_commercial",
                            "license": model_license.refusal_details(blocked)}), 409
        piper_voice = _installed_piper_voice(voice)
        if piper_voice is None:
            return jsonify({"error": "No Piper voice is installed on this machine."}), 503
        substituted = voice_substitution(data.get("voice"), piper_voice, "piper-tts")
        if piper_voice != voice:
            logger.info("Voice API: Piper voice %s is not installed; narrating with %s", voice, piper_voice)
            voice = piper_voice
        voice_config = PIPER_VOICES[voice]
        piper_model = os.path.join(backend_path, voice_config["model"])

        # Clean text helper (same logic as text_to_speech)
        def clean_section(text):
            cleaned = text
            cleaned = re.sub(r'\*{1,3}([^*]+)\*{1,3}', r'\1', cleaned)
            cleaned = re.sub(r'_{1,3}([^_]+)_{1,3}', r'\1', cleaned)
            cleaned = re.sub(r'#{1,6}\s*([^\n]+)', r'\1', cleaned)
            cleaned = re.sub(r'```[^`]*```', '', cleaned)
            cleaned = re.sub(r'`([^`]+)`', r'\1', cleaned)
            cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned)
            cleaned = re.sub(r'<[^>]*>', '', cleaned)
            cleaned = re.sub(r'[•\-\*]\s*', '', cleaned)
            cleaned = re.sub(r'\n', ' ', cleaned)
            cleaned = re.sub(r'\s+', ' ', cleaned)
            cleaned = cleaned.strip()
            if cleaned and cleaned[-1] not in '.!?':
                cleaned += '.'
            return cleaned

        # Generate audio for each section
        try:
            from pydub import AudioSegment
        except ImportError:
            return jsonify({"error": "pydub is required for narration. Install with: pip install pydub"}), 503

        temp_files = []
        combined = AudioSegment.empty()
        silence = AudioSegment.silent(duration=int(pause_between * 1000))
        sections_generated = 0

        try:
            for i, section in enumerate(sections):
                cleaned = clean_section(section)
                if not cleaned or len(cleaned) < 2:
                    logger.warning(f"Narration: Skipping empty section {i+1}")
                    continue

                # Generate temp WAV for this section
                with tempfile.NamedTemporaryFile(delete=False, suffix=".wav", prefix=f"narr_s{i}_") as tf:
                    section_path = tf.name
                    temp_files.append(section_path)

                cmd = [
                    sys.executable, "-m", "piper",
                    "--model", piper_model,
                    "--output_file", section_path
                ]

                process = subprocess.run(
                    cmd,
                    input=cleaned,
                    text=True,
                    capture_output=True,
                    timeout=60,
                    cwd=backend_path
                )

                if process.returncode != 0:
                    logger.warning(f"Narration: Piper failed on section {i+1}: {process.stderr}")
                    continue

                if not os.path.exists(section_path) or os.path.getsize(section_path) == 0:
                    logger.warning(f"Narration: Empty output for section {i+1}")
                    continue

                # Append to combined audio
                section_audio = AudioSegment.from_wav(section_path)
                if sections_generated > 0:
                    combined += silence
                combined += section_audio
                sections_generated += 1
                logger.info(f"Narration: Generated section {i+1}/{len(sections)} ({len(cleaned)} chars)")

            if sections_generated == 0:
                return jsonify({"error": "All sections failed to generate"}), 500

            # Export combined narration
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            ext = output_format
            out_filename = f"narration_{timestamp}.{ext}"
            out_path = os.path.join(narrations_dir, out_filename)

            if output_format == "mp3":
                combined.export(out_path, format="mp3", bitrate="192k")
            else:
                combined.export(out_path, format="wav")

            duration_seconds = round(len(combined) / 1000.0, 2)

            logger.info(f"Narration: Complete - {sections_generated} sections, {duration_seconds}s, saved to {out_path}")

            return jsonify({
                "audio_url": f"/voice/audio/{out_filename}",
                "filename": out_filename,
                "duration_seconds": duration_seconds,
                "sections": sections_generated,
                "total_sections": len(sections),
                "voice": voice,
                "output_format": output_format,
                "engine": "piper-tts",
                **({"substituted": substituted} if substituted else {}),
            })

        finally:
            # Clean up temp section files
            for tf in temp_files:
                try:
                    if os.path.exists(tf):
                        os.unlink(tf)
                except (OSError, IOError):
                    pass

    except subprocess.TimeoutExpired:
        logger.error("Narration: Piper TTS timeout")
        return jsonify({"error": "Narration timeout - script may be too long"}), 500
    except Exception as e:
        logger.error(f"Narration failed: {e}", exc_info=True)
        return jsonify({"error": f"Narration failed: {str(e)}"}), 500


@voice_bp.route("/audio/<filename>", methods=["GET"])
def get_audio_file(filename):
    """Serve generated audio files."""
    try:
        # SECURITY FIX: Enhanced security checks for filename
        # Only allow specific filename patterns and sanitize filename
        logger.info(f"VOICE API: Audio file request - Original filename: {filename}")
        filename = secure_filename(filename)
        logger.info(f"VOICE API: Audio file request - Secure filename: {filename}")
        
        # Check filename pattern
        starts_with_tts = filename.startswith("tts_")
        starts_with_voice_chat = filename.startswith("voice_chat_")
        starts_with_narration = filename.startswith("narration_")
        ends_with_wav = filename.endswith(".wav")
        ends_with_mp3 = filename.endswith(".mp3")

        valid_prefix = starts_with_tts or starts_with_voice_chat or starts_with_narration
        valid_ext = ends_with_wav or ends_with_mp3

        if not filename or not valid_prefix or not valid_ext:
            logger.error(f"VOICE API: Invalid filename rejected: {filename}")
            return jsonify({"error": "Invalid filename"}), 400

        # SECURITY FIX: Validate filename doesn't contain path traversal
        if '/' in filename or '\\' in filename or '..' in filename:
            return jsonify({"error": "Invalid filename"}), 400

        # Narration files are stored persistently under the output root.
        if starts_with_narration:
            search_dir = _narrations_dir()
        else:
            search_dir = current_app.config.get("TEMP_DIR", tempfile.gettempdir())

        file_path = os.path.join(search_dir, filename)

        # SECURITY FIX: Validate that final path is within expected directory
        search_dir_real = os.path.realpath(search_dir)
        file_path_real = os.path.realpath(file_path)
        if not file_path_real.startswith(search_dir_real + os.sep):
            return jsonify({"error": "Invalid file path"}), 400

        if not os.path.exists(file_path):
            return jsonify({"error": "Audio file not found"}), 404
        
        # Determine MIME type based on extension
        mime_type = "audio/wav" if filename.endswith(".wav") else "audio/mpeg"
        
        return send_file(
            file_path,
            mimetype=mime_type,
            as_attachment=True,
            download_name=filename
        )
    
    except (OSError, IOError, FileNotFoundError) as e:
        logger.error(f"Voice API: Failed to serve audio file {filename}: {e}")
        return jsonify({"error": "Failed to serve audio file"}), 500

def _audio_foundry_running() -> bool:
    """True when the Audio Foundry plugin is running, read from the plugin
    manager without a network call and without starting it."""
    try:
        from backend.services.audio_foundry_models import plugin_snapshot
        return bool(plugin_snapshot().get("running"))
    except Exception as e:  # noqa: BLE001 - plugin manager unavailable: Piper speaks
        logger.debug("Voice API: audio_foundry snapshot failed (%s)", e)
        return False


def _kokoro_reply_voices():
    """Installed Kokoro voices as the /voices shape, and the catalog default."""
    from backend.services.audio_foundry_models import kokoro_catalog, kokoro_voice_choices
    choices = kokoro_voice_choices(installed_only=True)
    voices = [
        {
            "id": choice["id"],
            "name": choice["label"].replace(" (default)", ""),
            "description": f"Kokoro, {choice['group']}",
            "available": True,
            "engine": "kokoro",
        }
        for choice in choices
    ]
    default = kokoro_catalog().get("default")
    if not any(v["id"] == default for v in voices):
        default = voices[0]["id"] if voices else None
    return voices, default


def _piper_reply_voices():
    """Every Piper voice with whether its model is installed, and the default."""
    backend_path = get_backend_path()
    voices = []
    for voice_id, voice_config in PIPER_VOICES.items():
        blocked = piper_block_reason(voice_id)
        voices.append({
            "id": voice_id,
            "name": voice_config["name"],
            "description": voice_config["description"],
            # Not available while Commercial-safe models refuses the voice's license.
            "available": not blocked and file_complete(os.path.join(backend_path, voice_config["model"])),
            "engine": "piper-tts",
            **model_license.block_fields(blocked),
        })
    default = next((v["id"] for v in voices if v["id"] == DEFAULT_VOICE and v["available"]), None)
    if not default:
        default = next((v["id"] for v in voices if v["available"]), None)
    return voices, default


def _saved_reply_voices():
    """The saved cloned voices as the /voices shape. Chatterbox speaks them
    inside Audio Foundry, so one can be chosen only while the plugin runs."""
    from backend.services.audio_foundry_models import saved_voice_choices
    running = _audio_foundry_running()
    return [
        {
            "id": choice["id"],
            "name": choice["label"],
            "description": "Your saved voice, spoken by Chatterbox in Audio Foundry",
            "available": running,
            "engine": "chatterbox",
        }
        for choice in saved_voice_choices()
    ]


def _default_reply_voice(voices, engine_default):
    """The system voice when one is chosen and listed, else the engine's default."""
    chosen = _system_voice()
    if chosen and any(v["id"] == chosen for v in voices):
        return chosen
    return engine_default


def reply_tts_engine() -> str:
    """The engine /text-to-speech will speak with right now: "kokoro" when
    Audio Foundry is running with a Kokoro voice pack installed, else "piper-tts"."""
    if _audio_foundry_running():
        try:
            voices, _default = _kokoro_reply_voices()
            if voices:
                return "kokoro"
        except Exception as e:  # noqa: BLE001 - catalog unreadable: Piper speaks
            logger.warning("Voice API: Kokoro voice catalog unreadable (%s)", e)
    return "piper-tts"


@voice_bp.route("/voices", methods=["GET"])
def get_available_voices():
    """The voices a reply can be spoken in, listed by the engine that will speak.

    /text-to-speech tries Audio Foundry (Kokoro) first and falls back to
    Piper, so with the plugin running the list is Kokoro's installed voices
    and the chosen id reaches Kokoro; otherwise it is the Piper voices. The
    `engine` field names which one.

    The saved cloned voices are listed first under either engine, each with
    ``engine: "chatterbox"`` and ``available`` false while Audio Foundry is
    stopped. ``default_voice`` is the system voice when it is in the list.
    """
    engine = reply_tts_engine()
    saved = _saved_reply_voices()
    if engine == "kokoro":
        voices, default = _kokoro_reply_voices()
        piper_voices, _piper_default = _piper_reply_voices()
        voices = saved + voices
        return jsonify({
            "voices": voices,
            "default_voice": _default_reply_voice(voices, default),
            "engine": "kokoro",
            "models_installed": True,
            "fallback_engine": "piper-tts",
            "fallback_installed": any(v["available"] for v in piper_voices),
        })

    piper_voices, default = _piper_reply_voices()
    voices = saved + piper_voices
    return jsonify({
        "voices": voices,
        "default_voice": _default_reply_voice(voices, default or DEFAULT_VOICE),
        "engine": "piper-tts",
        "models_installed": any(v["available"] for v in piper_voices),
    })

@voice_bp.route("/models", methods=["GET"])
def get_available_models():
    """Get available Whisper models with performance information."""
    try:
        backend_path = get_backend_path()
        available_models = {}
        
        for model_id, model_config in WHISPER_MODELS.items():
            model_path = os.path.join(backend_path, model_config["path"])
            is_available = file_complete(model_path)
            
            available_models[model_id] = {
                "name": model_config["name"],
                "description": model_config["description"],
                "available": is_available,
                "path": model_config["path"],
                "max_audio_seconds": model_config["max_audio_seconds"],
                "avg_processing_ratio": model_config.get("avg_processing_ratio"),
                "file_size": os.path.getsize(model_path) if is_available else 0
            }
        
        return jsonify({
            "models": available_models,
            "default_model": DEFAULT_WHISPER_MODEL,
            "optimization_enabled": True
        })
    
    except (OSError, IOError) as e:
        logger.error(f"Voice API: Model listing failed: {e}")
        return jsonify({
            "error": str(e)
        }), 500


@voice_bp.route("/status", methods=["GET"])
def voice_status():
    """Check voice API status and configuration with performance optimization details."""
    try:
        backend_path = get_backend_path()
        whisper_cli = os.path.join(backend_path, WHISPER_CLI_PATH)
        whisper_dir = os.path.join(backend_path, "tools/voice/whisper.cpp")

        # Check Whisper.cpp installation status
        whisper_cli_available = os.path.exists(whisper_cli)
        whisper_source_available = os.path.exists(os.path.join(whisper_dir, "CMakeLists.txt")) or os.path.exists(os.path.join(whisper_dir, "Makefile"))

        # Check available Whisper models
        available_models = []
        for model_id, model_config in WHISPER_MODELS.items():
            model_path = os.path.join(backend_path, model_config["path"])
            if file_complete(model_path):
                available_models.append(model_id)

        whisper_available = whisper_cli_available and len(available_models) > 0

        # The model voice transcribes with (Settings → Voice, else the default),
        # in every format this install reads; Settings offers its Install while
        # anything is missing.
        speech_model_id = resolve_speech_model()
        speech_model_installed = not _whisper_missing_parts(
            backend_path, speech_model_id, WHISPER_MODELS[speech_model_id]
        )

        # Check FFmpeg availability
        ffmpeg_available = shutil.which("ffmpeg") is not None

        # Installed Piper voices
        available_voices = []
        for voice_id, voice_config in PIPER_VOICES.items():
            model_path = os.path.join(backend_path, voice_config["model"])
            if file_complete(model_path):
                available_voices.append(voice_id)

        # Test Piper import
        try:
            import piper
            piper_import_ok = True
        except ImportError:
            piper_import_ok = False

        # /text-to-speech speaks with Kokoro while Audio Foundry has a voice
        # pack, else with any installed Piper voice (_installed_piper_voice).
        # A catalog voice this machine never downloaded stops neither.
        tts_engine = reply_tts_engine()
        tts_available = tts_engine == "kokoro" or (piper_import_ok and bool(available_voices))

        status = "available" if (whisper_available and tts_available) else "partial"
        if not whisper_available and not tts_available:
            status = "unavailable"

        whisper_build = _whisper_build_dep_status() if not whisper_cli_available else {
            "missing_build_packages": [],
            "can_auto_install": True,
            "install_method": None,
            "manual_command": None,
        }

        return jsonify({
            "status": status,
            "speech_recognition": whisper_available,
            "text_to_speech": tts_available,
            "piper_import": piper_import_ok,
            "whisper_installed": whisper_cli_available,
            "whisper_source_available": whisper_source_available,
            "whisper_models_available": available_models,
            "speech_model_id": speech_model_id,
            "speech_model_installed": speech_model_installed,
            "ffmpeg_available": ffmpeg_available,
            "supported_formats": list(SUPPORTED_AUDIO_FORMATS),
            "available_voices": available_voices,
            "engine": f"local (whisper + {tts_engine})",
            "missing_build_packages": whisper_build["missing_build_packages"],
            "can_auto_install": whisper_build["can_auto_install"],
            "install_method": whisper_build["install_method"],
            "manual_command": whisper_build["manual_command"],
            "optimization": {
                "enabled": True,
                "default_model": DEFAULT_WHISPER_MODEL,
                "available_models": available_models,
                "total_models": len(WHISPER_MODELS),
                "intelligent_selection": True
            },
            "paths": {
                "whisper_cli": whisper_cli,
                "backend_path": backend_path
            }
        })
    
    except (OSError, IOError) as e:
        logger.error(f"Voice API: Status check failed: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500 

@voice_bp.route("/stream", methods=["POST"])
def stream_voice_chat():
    """Real-time voice chat: transcribe → chat → TTS → return audio."""
    logger.info("VOICE API: Stream endpoint called")
    logger.debug(
        "VOICE API: Stream request metadata "
        f"method={request.method}, files={list(request.files.keys())}, "
        f"form_keys={list(request.form.keys())}"
    )
    
    try:
        # Check for audio file
        if "audio" not in request.files:
            logger.error("VOICE API: No audio file in request")
            return jsonify({"error": "No audio file provided"}), 400
        
        audio_file = request.files["audio"]
        logger.info(f"VOICE API: Audio file received - filename: {audio_file.filename}, content_type: {audio_file.content_type}")
        
        if audio_file.filename == "":
            logger.error("VOICE API: Audio file has empty filename")
            return jsonify({"error": "No audio file selected"}), 400
        
        if not allowed_audio_file(audio_file.filename):
            logger.error(f"VOICE API: Unsupported audio format: {audio_file.filename}")
            return jsonify({"error": "Unsupported audio format"}), 400
        
        # Get chat session ID from request
        session_id = request.form.get('session_id', 'default')
        logger.info(f"VOICE API: Processing for session_id: {session_id}")
        
        # SECURITY FIX: Save uploaded file temporarily with secure file creation
        backend_path = get_backend_path()
        logger.info(f"VOICE API: Backend path resolved to: {backend_path}")
        
        with tempfile.NamedTemporaryFile(delete=False, suffix=f".{secure_filename(audio_file.filename.rsplit('.', 1)[1])}") as temp_file:
            audio_file.save(temp_file.name)
            temp_file_path = temp_file.name
        
        logger.info(f"VOICE API: Audio file saved to temporary path: {temp_file_path}")
        
        # DEBUG: Add audio file analysis
        audio_size = os.path.getsize(temp_file_path)
        logger.info(f"VOICE API: Stream audio file analysis - Size: {audio_size} bytes, Format: {audio_file.filename}")
        
        # Basic audio file validation
        if audio_size == 0:
            logger.error("VOICE API: Audio file is empty (0 bytes)")
            return jsonify({"error": "Audio file is empty"}), 400
        elif audio_size < 1000:  # Less than 1KB
            logger.warning(f"VOICE API: Audio file is very small ({audio_size} bytes) - may not contain speech")
        
        # AUDIO FORMAT CONVERSION: Convert WebM/other formats to WAV for Whisper compatibility
        logger.info("VOICE API: Starting audio format conversion...")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as wav_temp_file:
            wav_temp_path = wav_temp_file.name
        
        conversion_success, conversion_message = convert_audio_to_wav(temp_file_path, wav_temp_path)
        
        if not conversion_success:
            logger.error(f"VOICE API: Audio conversion failed: {conversion_message}")
            # Clean up temp files
            try:
                os.unlink(temp_file_path)
                if os.path.exists(wav_temp_path):
                    os.unlink(wav_temp_path)
            except (OSError, IOError) as cleanup_error:
                logger.warning(f"VOICE API: Cleanup error: {cleanup_error}")
            return jsonify({"error": f"Audio conversion failed: {conversion_message}"}), 400
        
        logger.info(f"VOICE API: Audio conversion successful - Using WAV file: {wav_temp_path}")
        
        # Update audio file analysis after conversion
        wav_audio_size = os.path.getsize(wav_temp_path)
        logger.info(f"VOICE API: Converted WAV file analysis - Size: {wav_audio_size} bytes")
        
        # Optional: route STT through an already-running whisper.cpp HTTP server.
        if USE_WHISPER_SERVER:
            try:
                transcribed_text = _transcribe_via_whisper_server(wav_temp_path)
                logger.info(f"VOICE API: whisper-server transcription: '{transcribed_text}'")
                if not transcribed_text:
                    return jsonify({"error": "No speech detected in audio"}), 400
                return jsonify({
                    "transcribed_text": transcribed_text,
                    "session_id": session_id,
                    "streaming": True,
                    "tts_handled_by": "frontend"
                })
            except Exception as ws_err:
                logger.error(f"VOICE API: whisper-server transcription failed: {ws_err}")
                return jsonify({"error": f"Transcription failed: {str(ws_err)}"}), 500
            finally:
                try:
                    if os.path.exists(temp_file_path):
                        os.unlink(temp_file_path)
                    if os.path.exists(wav_temp_path):
                        os.unlink(wav_temp_path)
                except (OSError, IOError):
                    pass
        
        try:
            # Step 1: Enhanced transcription using optimized Whisper with better parameters
            whisper_cli = os.path.join(backend_path, WHISPER_CLI_PATH)
            logger.info(f"VOICE API: Checking Whisper CLI at: {whisper_cli}")
            
            if not os.path.exists(whisper_cli):
                logger.error(f"VOICE API: Whisper CLI not found at: {whisper_cli}")
                return jsonify({"error": "Whisper CLI not found"}), 500
            
            # PERFORMANCE OPTIMIZATION: Get audio duration for intelligent model selection
            logger.info("VOICE API: Getting audio duration...")
            audio_duration = get_audio_duration(wav_temp_path)  # Use converted WAV file
            logger.info(f"VOICE API: Stream audio duration estimated at {audio_duration:.2f} seconds")
            
            # The model chosen in Settings → Voice (tiny.en unless changed),
            # judged by its ggml file since whisper-cli reads that format.
            logger.info("VOICE API: Selecting Whisper model...")
            model_id = resolve_speech_model(
                lambda m: ensure_whisper_model_downloaded(WHISPER_MODELS[m])[0]
            )
            model_config = WHISPER_MODELS[model_id]
            logger.info(f"VOICE API: Attempting to use model: {model_config['name']}")
            
            model_available, model_path, error_msg = ensure_whisper_model_downloaded(model_config)
            if not model_available:
                logger.warning(f"VOICE API: Preferred model unavailable: {error_msg}")
                # Fallback to base model if available
                fallback_model = WHISPER_MODELS["base"]
                model_available, model_path, error_msg = ensure_whisper_model_downloaded(fallback_model)
                if not model_available:
                    logger.error(f"VOICE API: No Whisper model available: {error_msg}")
                    return _speech_model_missing_response(model_id)
                model_config = fallback_model
                logger.info(f"VOICE API: Falling back to model '{model_config['name']}'")
            
            logger.info(f"VOICE API: Using Whisper model '{model_config['name']}' for streaming chat")
            logger.info(f"VOICE API: Model path: {model_path}")
            
            # ENHANCED: Run Whisper transcription with improved parameters on converted WAV file
            cmd = [
                whisper_cli,
                "-m", model_path,
                "-f", wav_temp_path,  # Use converted WAV file instead of original
                "--language", "en",
                "--threads", "4",
                "--no-timestamps",
                "--no-fallback",
                "--temperature", str(WHISPER_ENHANCED_PARAMS["temperature"]),
                "--temperature-inc", str(WHISPER_ENHANCED_PARAMS["temperature_inc"]),
                "--no-speech-thold", str(WHISPER_ENHANCED_PARAMS["no_speech_thold"]),
                "--entropy-thold", str(WHISPER_ENHANCED_PARAMS["entropy_thold"]),
                "--logprob-thold", str(WHISPER_ENHANCED_PARAMS["logprob_thold"]),
                "--best-of", str(WHISPER_ENHANCED_PARAMS["best_of"]),
                "--beam-size", str(WHISPER_ENHANCED_PARAMS["beam_size"]),
                "--word-thold", str(WHISPER_ENHANCED_PARAMS["word_thold"]),
            ]
            
            # FIX: Set library path for whisper-cli to find libwhisper.so.1 and libggml.so
            whisper_lib_path = os.path.join(backend_path, "tools/voice/whisper.cpp/build/src")
            ggml_lib_path = os.path.join(backend_path, "tools/voice/whisper.cpp/build/ggml/src")
            # FIX: Ensure we're using the correct path from project root
            if not os.path.exists(whisper_lib_path):
                project_root = os.path.dirname(backend_path)
                whisper_lib_path = os.path.join(project_root, "tools/voice/whisper.cpp/build/src")
                ggml_lib_path = os.path.join(project_root, "tools/voice/whisper.cpp/build/ggml/src")
            
            env = os.environ.copy()
            # Include both whisper and ggml library paths. Linux uses LD_LIBRARY_PATH,
            # macOS uses DYLD_LIBRARY_PATH; set both (each OS ignores the other's) so
            # whisper-cli finds libwhisper.* (.so on Linux, .dylib on macOS — #41).
            joined_lib_paths = ":".join([whisper_lib_path, ggml_lib_path])
            for _ld_var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
                env[_ld_var] = f"{joined_lib_paths}:{env[_ld_var]}" if env.get(_ld_var) else joined_lib_paths
            
            logger.debug(
                "VOICE API: Running enhanced Whisper transcription "
                f"(cmd_args={len(cmd)}, has_library_path={bool(whisper_lib_path)})"
            )
            start_time = time.time()
            
            # Enhanced timeout based on audio duration
            timeout_seconds = max(15, int(audio_duration * 2))  # 2x audio length as timeout
            logger.info(f"VOICE API: Using timeout of {timeout_seconds} seconds")
            
            process = subprocess.run(
                cmd, 
                capture_output=True, 
                text=True, 
                timeout=timeout_seconds,
                cwd=backend_path,
                env=env
            )
            
            processing_time = time.time() - start_time
            logger.info(f"VOICE API: Stream transcription completed in {processing_time:.2f} seconds")
            logger.info(f"VOICE API: Whisper process return code: {process.returncode}")
            
            if process.returncode != 0:
                logger.error(f"VOICE API: Whisper transcription failed with return code {process.returncode}")
                logger.error(f"VOICE API: Whisper stderr: {process.stderr}")
                return jsonify({"error": f"Transcription failed: {process.stderr}"}), 500
            
            # ENHANCED: Extract transcribed text with better parsing
            transcribed_text = parse_whisper_output(process.stdout)
            
            # DEBUG: Enhanced logging for debugging speech detection
            logger.info(f"VOICE API: Raw Whisper stdout length: {len(process.stdout)} characters")
            logger.info(f"VOICE API: Raw Whisper stderr length: {len(process.stderr)} characters")
            logger.info(f"VOICE API: Parsed transcribed text: '{transcribed_text}' (length: {len(transcribed_text)})")
            
            if not transcribed_text:
                # DEBUG: Save failed audio file for analysis
                debug_dir = os.path.join(backend_path, "debug_audio")
                if not os.path.exists(debug_dir):
                    os.makedirs(debug_dir)
                
                debug_filename = f"stream_failed_audio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{secure_filename(audio_file.filename.rsplit('.', 1)[1])}"
                debug_path = os.path.join(debug_dir, debug_filename)
                
                try:
                    import shutil
                    shutil.copy2(temp_file_path, debug_path)
                    logger.warning(f"VOICE API: Saved failed stream audio file for analysis: {debug_path}")
                    
                    # Log raw whisper output for debugging
                    logger.warning(f"VOICE API: Raw Whisper stdout for debugging: {process.stdout}")
                    logger.warning(f"VOICE API: Raw Whisper stderr for debugging: {process.stderr}")
                    
                except Exception as debug_error:
                    logger.warning(f"VOICE API: Could not save debug audio file: {debug_error}")
                
                # Clean up temp files
                try:
                    os.unlink(temp_file_path)
                    if os.path.exists(wav_temp_path):
                        os.unlink(wav_temp_path)
                except (OSError, IOError) as cleanup_error:
                    logger.warning(f"VOICE API: Cleanup error: {cleanup_error}")
                
                logger.error("VOICE API: No speech detected in audio - returning 400 error")
                return jsonify({"error": "No speech detected in audio"}), 400
            
            logger.info(f"Voice API: Successfully transcribed stream audio to text: '{transcribed_text}'")
            
            # Step 2: Return transcription to frontend; frontend sends through normal chat pipeline
            return jsonify({
                "transcribed_text": transcribed_text,
                "session_id": session_id,
                "streaming": True,
                "tts_handled_by": "frontend"
            })
                
        finally:
            # SECURITY FIX: Ensure temporary file is always cleaned up
            try:
                if os.path.exists(temp_file_path):
                    os.unlink(temp_file_path)
                if os.path.exists(wav_temp_path):
                    os.unlink(wav_temp_path)
            except (OSError, IOError) as e:
                logger.warning(f"Failed to clean up temp file {temp_file_path}: {e}")
    
    except subprocess.TimeoutExpired:
        logger.error("Voice API: Stream Whisper.cpp timeout")
        # SECURITY FIX: Clean up temp file on timeout
        try:
            if 'temp_file_path' in locals() and os.path.exists(temp_file_path):
                os.unlink(temp_file_path)
            if 'wav_temp_path' in locals() and os.path.exists(wav_temp_path):
                os.unlink(wav_temp_path)
        except (OSError, IOError):
            pass
        return jsonify({"error": "Speech recognition timeout"}), 500
    except (subprocess.CalledProcessError, OSError, RuntimeError) as e:
        logger.error(f"Voice API: Stream voice chat failed: {e}", exc_info=True)
        # SECURITY FIX: Clean up temp file on error
        try:
            if 'temp_file_path' in locals() and os.path.exists(temp_file_path):
                os.unlink(temp_file_path)
            if 'wav_temp_path' in locals() and os.path.exists(wav_temp_path):
                os.unlink(wav_temp_path)
        except (OSError, IOError):
            pass
        return jsonify({"error": f"Voice chat failed: {str(e)}"}), 500


@voice_bp.route("/install-voice-model", methods=["POST"])
def install_voice_model():
    """
    Install a Piper TTS voice model from HuggingFace.
    Downloads the .onnx and .onnx.json files for the specified voice.

    Request body:
        voice_id: The voice ID to install (e.g., "libritts", "ryan")

    Returns:
        Success message or error
    """
    try:
        data = request.get_json() or {}
        voice_id = data.get("voice_id", "libritts")  # Default to LibriTTS

        if voice_id not in PIPER_VOICES:
            return jsonify({
                "success": False,
                "error": f"Unknown voice ID: {voice_id}",
                "available_voices": list(PIPER_VOICES.keys())
            }), 400

        blocked = piper_block_reason(voice_id)
        if blocked:
            return jsonify({"success": False, "error": str(blocked),
                            "license": model_license.refusal_details(blocked)}), 409

        voice_config = PIPER_VOICES[voice_id]
        model_rel_path = voice_config["model"]
        backend_path = get_backend_path()

        # Create piper-models directory if it doesn't exist
        piper_models_dir = os.path.join(backend_path, "tools/voice/piper-models")
        os.makedirs(piper_models_dir, exist_ok=True)

        model_path = os.path.join(backend_path, model_rel_path)
        config_path = model_path + ".json"

        # Check if already installed
        if file_complete(model_path) and os.path.exists(config_path):
            return jsonify({
                "success": True,
                "message": f"Voice model '{voice_config['name']}' is already installed",
                "voice_id": voice_id,
                "already_installed": True
            })

        na.require("https://huggingface.co", "model-install")

        # Extract voice name components from model path
        # Format: en_US-libritts-high.onnx
        model_filename = os.path.basename(model_rel_path)
        voice_name_full = model_filename.replace(".onnx", "")  # e.g., en_US-libritts-high

        logger.info(f"Voice API: Installing voice model '{voice_name_full}' to {piper_models_dir}")

        # Use piper's download functionality
        try:
            from piper.download_voices import download_voice
            from pathlib import Path

            _discard_incomplete_voice_model(model_path)
            download_voice(voice_name_full, Path(piper_models_dir))

            # Verify download was successful
            if file_complete(model_path) and os.path.exists(config_path):
                model_size = os.path.getsize(model_path)
                logger.info(f"Voice API: Successfully installed voice model '{voice_config['name']}' ({model_size / 1024 / 1024:.1f} MB)")

                return jsonify({
                    "success": True,
                    "message": f"Successfully installed voice model '{voice_config['name']}'",
                    "voice_id": voice_id,
                    "model_size_mb": round(model_size / 1024 / 1024, 1)
                })
            else:
                return jsonify({
                    "success": False,
                    "error": "Download completed but model files not found"
                }), 500

        except ImportError:
            logger.warning("Voice API: piper.download_voices not available, using manual download")

            # Fallback: Manual download from HuggingFace
            import re
            from urllib.request import urlopen
            import shutil

            # Parse voice name: en_US-libritts-high -> lang_family=en, lang_region=US, voice_name=libritts, quality=high
            pattern = re.compile(r"^(?P<lang_family>[^_]+)_(?P<lang_region>[^-]+)-(?P<voice_name>[^-]+)-(?P<voice_quality>.+)$")
            match = pattern.match(voice_name_full)

            if not match:
                return jsonify({
                    "success": False,
                    "error": f"Could not parse voice name: {voice_name_full}"
                }), 400

            lang_family = match.group("lang_family")
            lang_code = f"{lang_family}_{match.group('lang_region')}"
            voice_name = match.group("voice_name")
            voice_quality = match.group("voice_quality")

            url_format = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang_family}/{lang_code}/{voice_name}/{voice_quality}/{lang_code}-{voice_name}-{voice_quality}{extension}?download=true"

            format_args = {
                "lang_family": lang_family,
                "lang_code": lang_code,
                "voice_name": voice_name,
                "voice_quality": voice_quality,
            }

            # Download model file
            model_url = url_format.format(extension=".onnx", **format_args)
            logger.info(f"Voice API: Downloading model from {model_url}")

            with urlopen(model_url) as response:
                with open(model_path, "wb") as model_file:
                    shutil.copyfileobj(response, model_file)

            # Download config file
            config_url = url_format.format(extension=".onnx.json", **format_args)
            logger.info(f"Voice API: Downloading config from {config_url}")

            with urlopen(config_url) as response:
                with open(config_path, "wb") as config_file:
                    shutil.copyfileobj(response, config_file)

            # Verify
            if os.path.exists(model_path) and os.path.exists(config_path):
                model_size = os.path.getsize(model_path)
                logger.info(f"Voice API: Successfully installed voice model '{voice_config['name']}' ({model_size / 1024 / 1024:.1f} MB)")

                return jsonify({
                    "success": True,
                    "message": f"Successfully installed voice model '{voice_config['name']}'",
                    "voice_id": voice_id,
                    "model_size_mb": round(model_size / 1024 / 1024, 1)
                })
            else:
                return jsonify({
                    "success": False,
                    "error": "Download completed but model files not found"
                }), 500

    except na.NetworkAccessBlocked:
        raise
    except Exception as e:
        logger.error(f"Voice API: Failed to install voice model: {e}", exc_info=True)
        return jsonify({
            "success": False,
            "error": f"Failed to install voice model: {str(e)}"
        }), 500


@voice_bp.route("/voice-models-status", methods=["GET"])
def get_voice_models_status():
    """
    Get detailed status of all voice models including installation status.
    Returns which models are installed and which need to be downloaded.
    """
    try:
        backend_path = get_backend_path()
        piper_models_dir = os.path.join(backend_path, "tools/voice/piper-models")

        models_status = []
        installed_count = 0
        total_count = len(PIPER_VOICES)

        for voice_id, voice_config in PIPER_VOICES.items():
            model_path = os.path.join(backend_path, voice_config["model"])
            config_path = model_path + ".json"

            is_installed = os.path.exists(model_path) and os.path.exists(config_path)
            model_size = os.path.getsize(model_path) if is_installed else 0

            if is_installed:
                installed_count += 1

            models_status.append({
                "voice_id": voice_id,
                "name": voice_config["name"],
                "description": voice_config["description"],
                "installed": is_installed,
                "model_size_mb": round(model_size / 1024 / 1024, 1) if is_installed else None,
                "is_default": voice_id == "libritts"
            })

        # Sort: put default first, then installed, then not installed
        models_status.sort(key=lambda x: (not x["is_default"], not x["installed"], x["name"]))

        return jsonify({
            "success": True,
            "models": models_status,
            "installed_count": installed_count,
            "total_count": total_count,
            "all_installed": installed_count == total_count,
            "piper_models_dir": piper_models_dir,
            "default_voice": "libritts"
        })

    except Exception as e:
        logger.error(f"Voice API: Failed to get voice models status: {e}", exc_info=True)
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@voice_bp.route("/models/download-status", methods=["GET"])
def get_voice_download_status():
    """Get current voice model download progress."""
    try:
        with _voice_download_lock:
            return success_response(_voice_download_status.copy())
    except Exception as e:
        logger.error(f"Error getting voice download status: {e}")
        return error_response(str(e), 500)


@voice_bp.route("/models/download", methods=["POST"])
def download_voice_model():
    """Start downloading a voice model (Piper TTS or Whisper STT) with progress monitoring."""
    global _voice_download_status
    try:
        data = request.get_json() or {}
        model_type = data.get("model_type")  # "piper" or "whisper"
        model_id = data.get("model_id")

        if not model_type or not model_id:
            return error_response("model_type and model_id are required", 400)

        if model_type not in ("piper", "whisper"):
            return error_response(f"Unknown model type: {model_type}", 400)
        if model_type == "piper" and model_id not in PIPER_VOICES:
            return error_response(f"Unknown Piper voice: {model_id}", 400)
        if model_type == "whisper" and model_id not in WHISPER_MODELS:
            return error_response(f"Unknown Whisper model: {model_id}", 400)
        blocked = piper_block_reason(model_id) if model_type == "piper" else whisper_block_reason(model_id)
        if blocked:
            return error_response(str(blocked), 409, "LICENSE_NOT_COMMERCIAL", details=_license_details(blocked))

        whisper_missing = []
        if model_type == "whisper":
            whisper_missing = _whisper_missing_parts(
                get_backend_path(), model_id, WHISPER_MODELS[model_id]
            )
        # faster-whisper weights come through huggingface_hub (HF_ENDPOINT);
        # Piper voices and whisper.cpp files from huggingface.co itself.
        if "faster-whisper" in whisper_missing:
            na.require(na.hugging_face_url(), "model-install")
        if model_type == "piper" or "ggml" in whisper_missing:
            na.require("https://huggingface.co", "model-install")

        with _voice_download_lock:
            if _voice_download_status["is_downloading"]:
                return error_response(
                    f"Already downloading: {_voice_download_status['current_model']}", 409
                )

            if model_type == "piper":
                total_mb = PIPER_MODEL_SIZES_MB.get(model_id, 70)
                display_name = PIPER_VOICES.get(model_id, {}).get("name", model_id)
            else:
                total_mb = _whisper_download_mb(model_id, whisper_missing)
                display_name = WHISPER_MODELS.get(model_id, {}).get("name", model_id)

            _voice_download_status = {
                "is_downloading": True,
                "current_model": model_id,
                "model_type": model_type,
                "progress": 0,
                "status": "starting",
                "error": None,
                "speed_mbps": 0,
                "downloaded_mb": 0,
                "total_mb": total_mb,
            }

        def _download_task():
            global _voice_download_status
            _start_time = time.time()
            backend_path = get_backend_path()
            total_bytes = int(total_mb * 1024 * 1024)

            try:
                with _voice_download_lock:
                    _voice_download_status["status"] = "downloading"

                stop_monitor = threading.Event()
                # Folders whose every file counts as downloaded bytes.
                monitor_dirs = []

                if model_type == "piper":
                    voice_config = PIPER_VOICES[model_id]
                    model_rel_path = voice_config["model"]
                    target_path = os.path.join(backend_path, model_rel_path)
                    target_dir = os.path.dirname(target_path)
                    os.makedirs(target_dir, exist_ok=True)
                    monitor_paths = [target_path, target_path + ".json"]
                else:
                    model_config = WHISPER_MODELS[model_id]
                    target_path = os.path.join(backend_path, model_config["path"])
                    target_dir = os.path.dirname(target_path)
                    monitor_paths = [target_path] if "ggml" in whisper_missing else []
                    if "faster-whisper" in whisper_missing:
                        from backend.utils.faster_whisper_utils import weights_cache_dir
                        weights_dir = weights_cache_dir(model_id)
                        if weights_dir:
                            monitor_dirs.append(os.path.join(weights_dir, "blobs"))

                def _monitor_progress():
                    while not stop_monitor.is_set():
                        try:
                            downloaded = 0
                            for fpath in monitor_paths:
                                if os.path.exists(fpath):
                                    try:
                                        downloaded += os.path.getsize(fpath)
                                    except OSError:
                                        pass
                            # Also check for partial download files (.tmp, .incomplete;
                            # .download is the ggml downloader's)
                            if os.path.isdir(target_dir):
                                for fname in os.listdir(target_dir):
                                    full = os.path.join(target_dir, fname)
                                    if fname.endswith(('.tmp', '.incomplete', '.part', '.download')):
                                        try:
                                            downloaded += os.path.getsize(full)
                                        except OSError:
                                            pass
                            for mdir in monitor_dirs:
                                if os.path.isdir(mdir):
                                    for fname in os.listdir(mdir):
                                        try:
                                            downloaded += os.path.getsize(os.path.join(mdir, fname))
                                        except OSError:
                                            pass

                            elapsed = time.time() - _start_time
                            speed = (downloaded / (1024 * 1024)) / max(elapsed, 0.1)
                            pct = min(int((downloaded / max(total_bytes, 1)) * 100), 99)

                            with _voice_download_lock:
                                _voice_download_status.update({
                                    "progress": pct,
                                    "speed_mbps": round(speed, 1),
                                    "downloaded_mb": round(downloaded / (1024 * 1024), 1),
                                })
                        except Exception:
                            pass
                        stop_monitor.wait(1.0)

                monitor_thread = threading.Thread(target=_monitor_progress, daemon=True)
                monitor_thread.start()

                try:
                    if model_type == "piper":
                        _do_piper_download(backend_path, model_id, PIPER_VOICES[model_id])
                    else:
                        _do_whisper_download(backend_path, model_id, WHISPER_MODELS[model_id])
                finally:
                    stop_monitor.set()
                    monitor_thread.join(timeout=2)

                with _voice_download_lock:
                    _voice_download_status.update({
                        "status": "completed",
                        "progress": 100,
                        "downloaded_mb": total_mb,
                        "total_mb": total_mb,
                    })
                logger.info(f"Voice model downloaded: {model_type}/{model_id}")

            except Exception as e:
                logger.error(f"Voice model download failed: {e}", exc_info=True)
                with _voice_download_lock:
                    _voice_download_status.update({
                        "status": "failed",
                        "error": str(e),
                        "progress": 0,
                    })
            finally:
                with _voice_download_lock:
                    _voice_download_status["is_downloading"] = False

        thread = threading.Thread(target=_download_task, daemon=True)
        thread.start()

        return success_response({
            "message": f"Started downloading {display_name}",
            "status": "downloading",
        })

    except na.NetworkAccessBlocked:
        raise
    except Exception as e:
        logger.error(f"Error starting voice model download: {e}")
        return error_response(str(e), 500)


def _discard_incomplete_voice_model(model_path):
    """Remove a voice model that is on disk but cut short, so the download
    replaces it instead of taking it for the finished file."""
    reason = file_incomplete(model_path)
    if not reason:
        return
    logger.warning("Voice API: replacing %s (%s)", model_path, reason)
    try:
        os.unlink(model_path)
    except OSError as e:
        logger.warning("Voice API: could not remove %s: %s", model_path, e)


def _do_piper_download(backend_path, voice_id, voice_config):
    """Download a Piper TTS voice model (called from background thread)."""
    model_rel_path = voice_config["model"]
    piper_models_dir = os.path.join(backend_path, "tools/voice/piper-models")
    os.makedirs(piper_models_dir, exist_ok=True)

    model_path = os.path.join(backend_path, model_rel_path)
    config_path = model_path + ".json"

    if file_complete(model_path) and os.path.exists(config_path):
        return  # Already installed
    _discard_incomplete_voice_model(model_path)

    model_filename = os.path.basename(model_rel_path)
    voice_name_full = model_filename.replace(".onnx", "")

    # Try piper's download_voices first
    try:
        from piper.download_voices import download_voice
        from pathlib import Path
        download_voice(voice_name_full, Path(piper_models_dir))
        if file_complete(model_path) and os.path.exists(config_path):
            return
    except ImportError:
        pass

    # Fallback: Manual download from HuggingFace
    import re as _re
    from urllib.request import urlopen
    import shutil as _shutil

    pattern = _re.compile(r"^(?P<lang_family>[^_]+)_(?P<lang_region>[^-]+)-(?P<voice_name>[^-]+)-(?P<voice_quality>.+)$")
    match = pattern.match(voice_name_full)
    if not match:
        raise ValueError(f"Could not parse voice name: {voice_name_full}")

    lang_family = match.group("lang_family")
    lang_code = f"{lang_family}_{match.group('lang_region')}"
    voice_name = match.group("voice_name")
    voice_quality = match.group("voice_quality")

    url_format = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang_family}/{lang_code}/{voice_name}/{voice_quality}/{lang_code}-{voice_name}-{voice_quality}{extension}?download=true"
    format_args = {
        "lang_family": lang_family, "lang_code": lang_code,
        "voice_name": voice_name, "voice_quality": voice_quality,
    }

    model_url = url_format.format(extension=".onnx", **format_args)
    # An interrupted fetch must not leave its front part under the final name.
    part_path = model_path + ".part"
    with urlopen(model_url) as response:
        with open(part_path, "wb") as f:
            _shutil.copyfileobj(response, f)
    os.replace(part_path, model_path)

    config_url = url_format.format(extension=".onnx.json", **format_args)
    with urlopen(config_url) as response:
        with open(config_path, "wb") as f:
            _shutil.copyfileobj(response, f)

    problem = file_problem(model_path)
    if problem == MISSING:
        raise RuntimeError(f"Download completed but model file not found: {model_path}")
    if problem:
        raise RuntimeError(f"Downloaded voice model is incomplete ({problem}): {model_path}")


def _do_whisper_download(backend_path, model_id, model_config):
    """Install one Whisper STT model: whichever of its ggml file and its
    faster-whisper weights are missing. This is the only path that downloads
    Whisper weights, and only a person's Install click reaches it."""
    blocked = whisper_block_reason(model_id)
    if blocked:
        raise RuntimeError(blocked)
    missing = _whisper_missing_parts(backend_path, model_id, model_config)

    if "ggml" in missing:
        model_path = os.path.join(backend_path, model_config["path"])
        model_name = os.path.basename(model_config["path"]).replace("ggml-", "").replace(".bin", "")
        # direct HF download — no dependency on the whisper.cpp clone's helper
        # script (see _download_ggml_model_direct)
        _download_ggml_model_direct(model_name, model_path)

    if "faster-whisper" in missing:
        from backend.utils.faster_whisper_utils import install_model, is_model_installed
        install_model(model_id)
        if not is_model_installed(model_id):
            raise RuntimeError(f"faster-whisper weights for '{model_id}' are incomplete after download")


def voice_model_rows() -> list:
    """GET /models/all's rows: every speech model and Piper voice, with its install state."""
    backend_path = get_backend_path()

    models = []

    # Whisper STT models
    for model_id, model_config in WHISPER_MODELS.items():
        model_path = os.path.join(backend_path, model_config["path"])
        missing = _whisper_missing_parts(backend_path, model_id, model_config)
        is_installed = not missing
        if not is_installed:
            size_mb = _whisper_download_mb(model_id, missing)
        elif os.path.exists(model_path):
            size_mb = os.path.getsize(model_path) / (1024 * 1024)
        else:
            size_mb = WHISPER_MODEL_SIZES_MB.get(model_id, 0)

        models.append({
            "id": model_id,
            "name": model_config["name"],
            "description": model_config["description"],
            "model_type": "whisper",
            "category": "Speech-to-Text",
            "is_downloaded": is_installed,
            "size_mb": round(size_mb, 1),
            **model_license.license_fields(model_config, _whisper_label(model_config)),
        })

    # Piper TTS models
    for voice_id, voice_config in PIPER_VOICES.items():
        model_path = os.path.join(backend_path, voice_config["model"])
        config_path = model_path + ".json"
        is_installed = os.path.exists(model_path) and os.path.exists(config_path)
        size_mb = os.path.getsize(model_path) / (1024 * 1024) if is_installed else PIPER_MODEL_SIZES_MB.get(voice_id, 0)

        models.append({
            "id": voice_id,
            "name": voice_config["name"],
            "description": voice_config["description"],
            "model_type": "piper",
            "category": "Text-to-Speech",
            "is_downloaded": is_installed,
            "size_mb": round(size_mb, 1),
            **model_license.license_fields(voice_config, _piper_label(voice_config)),
        })

    return models


@voice_bp.route("/models/all", methods=["GET"])
def list_all_voice_models():
    """List all voice models (Piper TTS + Whisper STT) with installation status."""
    try:
        return success_response({"models": voice_model_rows()})

    except Exception as e:
        logger.error(f"Error listing all voice models: {e}", exc_info=True)
        return error_response(str(e), 500)


def _installed_whisper_models(backend_path):
    """Whisper model ids complete for every speech engine on this machine, in
    WHISPER_MODELS order. Empty when neither engine is present."""
    from backend.utils import faster_whisper_utils as fw
    whisper_cli_built = os.path.exists(os.path.join(backend_path, WHISPER_CLI_PATH))
    if not (fw.FASTER_WHISPER_AVAILABLE or whisper_cli_built):
        return []
    return [
        model_id for model_id, model_config in WHISPER_MODELS.items()
        if not _whisper_missing_parts(backend_path, model_id, model_config)
    ]


def _speech_model_payload():
    installed = _installed_whisper_models(get_backend_path())
    chosen = get_speech_model()
    return {
        "model": chosen,
        "model_name": WHISPER_MODELS[chosen]["name"],
        "in_use": resolve_speech_model(),
        "default_model": DEFAULT_WHISPER_MODEL,
        "installed": [
            {
                "id": model_id,
                "name": WHISPER_MODELS[model_id]["name"],
                "description": WHISPER_MODELS[model_id]["description"],
            }
            for model_id in installed
        ],
    }


@voice_bp.route("/speech-model", methods=["GET"])
def get_speech_model_route():
    """The speech recognition model chosen in Settings → Voice, the one in use,
    and the installed models it can be set to."""
    try:
        return success_response(_speech_model_payload())
    except Exception as e:
        logger.error(f"Voice API: could not read the speech model: {e}", exc_info=True)
        return error_response(str(e), 500)


@voice_bp.route("/speech-model", methods=["POST"])
def set_speech_model_route():
    """Choose the speech recognition model. Only an installed model is accepted;
    this never downloads (Install in Voice models does)."""
    data = request.get_json(silent=True) or {}
    model_id = str(data.get("model") or "").strip()
    if model_id not in WHISPER_MODELS:
        return error_response(f"Unknown speech model '{model_id}'", 400, "UNKNOWN_SPEECH_MODEL")
    if model_id not in _installed_whisper_models(get_backend_path()):
        return error_response(
            f"{WHISPER_MODELS[model_id]['name']} is not installed. Install it in Voice models first.",
            400,
            "SPEECH_MODEL_NOT_INSTALLED",
        )
    from backend.utils.settings_utils import save_setting
    save_setting(SPEECH_MODEL_SETTING, model_id)
    if get_speech_model() != model_id:
        return error_response("Could not save the speech model", 500)
    _speech_model_fallback_warned.clear()
    logger.info(f"Voice API: speech model set to '{model_id}'")
    return success_response(_speech_model_payload())


def _missing_whisper_apt() -> list:
    """Apt packages needed to clone and compile whisper.cpp that are not on PATH."""
    missing = []
    if not shutil.which("git"):
        missing.append("git")
    if not shutil.which("cmake"):
        missing.append("cmake")
    if not shutil.which("make") or not shutil.which("gcc"):
        missing.append("build-essential")
    return missing


def _whisper_build_dep_status() -> dict:
    """How (or whether) this host can install the whisper.cpp build tools."""
    missing = _missing_whisper_apt()
    if not missing:
        return {
            "missing_build_packages": [],
            "can_auto_install": True,
            "install_method": None,
            "manual_command": None,
        }
    method = escalation_method()
    return {
        "missing_build_packages": missing,
        "can_auto_install": method != "none",
        "install_method": method,
        "manual_command": None if method != "none" else manual_apt_command(missing),
    }


def _whisper_apt_failure(apt: dict, packages: list):
    """JSON response when privileged apt could not install whisper build tools."""
    if apt["method"] == "none":
        return jsonify({
            "success": False,
            "needs_manual_install": True,
            "manual_command": manual_apt_command(packages),
            "missing_build_packages": packages,
            "error": (
                "Building Whisper.cpp needs cmake and a compiler, and this session "
                "has no desktop to show a password prompt on. Run the command below "
                "on the machine itself, then click Install Whisper again."
            ),
        }), 409
    stderr = (apt.get("stderr") or "").strip()
    rc = apt["returncode"]
    if apt["method"] == "pkexec" and rc == 126:
        return jsonify({
            "success": False,
            "error": (
                "Authorisation was dismissed or the password was wrong. "
                "Click Install Whisper again and approve the prompt on your desktop."
            ),
        }), 403
    if rc == "timeout":
        return jsonify({
            "success": False,
            "error": (
                "Timed out waiting for the install. If a password prompt is open "
                "on your desktop, approve it and try again."
            ),
        }), 504
    return jsonify({
        "success": False,
        "needs_manual_install": True,
        "manual_command": manual_apt_command(packages),
        "missing_build_packages": packages,
        "error": (
            f"apt-get failed (exit {rc}) via {apt['method']}. "
            "Run the command below in a terminal, then click Install Whisper again."
        ),
        "stderr_tail": stderr[-500:],
    }), 500


@voice_bp.route("/install-whisper", methods=["POST"])
def install_whisper():
    """
    Install Whisper.cpp by cloning from GitHub and building from source.
    This enables speech recognition on machines where whisper.cpp is not pre-installed.

    Returns:
        JSON with success status and build details
    """
    try:
        backend_path = get_backend_path()
        whisper_dir = os.path.join(backend_path, "tools/voice/whisper.cpp")
        whisper_cli = os.path.join(whisper_dir, "build/bin/whisper-cli")
        whisper_lib = os.path.join(whisper_dir, "build/src/libwhisper.so.1")

        # Check if already installed and working
        if os.path.exists(whisper_cli):
            try:
                env = os.environ.copy()
                # Linux: LD_LIBRARY_PATH; macOS: DYLD_LIBRARY_PATH (#41 — set both).
                _whisper_src = os.path.join(whisper_dir, "build/src")
                env["LD_LIBRARY_PATH"] = _whisper_src
                env["DYLD_LIBRARY_PATH"] = _whisper_src
                result = subprocess.run(
                    [whisper_cli, "--help"],
                    capture_output=True, timeout=10, env=env
                )
                if result.returncode == 0:
                    return jsonify({
                        "success": True,
                        "already_installed": True,
                        "message": "Whisper.cpp is already installed and working"
                    })
            except Exception:
                pass  # Binary exists but doesn't work, proceed with reinstall

        missing_apt = _missing_whisper_apt()
        if missing_apt:
            na.require_mode(na.INTERNET, "package-install")
            logger.info("Voice API: Installing whisper.cpp build tools: %s", missing_apt)
            apt = run_privileged_apt(
                missing_apt,
                allowed=_WHISPER_APT_PACKAGES,
                timeout=300,
                log_label="Whisper.cpp install",
            )
            if not apt["ok"]:
                return _whisper_apt_failure(apt, missing_apt)
            still_missing = _missing_whisper_apt()
            if still_missing:
                return jsonify({
                    "success": False,
                    "needs_manual_install": True,
                    "manual_command": manual_apt_command(still_missing),
                    "missing_build_packages": still_missing,
                    "error": (
                        "Build tools still missing after install. "
                        "Run the command below, then click Install Whisper again."
                    ),
                }), 400
            logger.info("Voice API: Whisper.cpp build tools installed")

        # Remove placeholder directory if it exists but has no source
        if os.path.isdir(whisper_dir):
            has_source = os.path.exists(os.path.join(whisper_dir, "CMakeLists.txt")) or os.path.exists(os.path.join(whisper_dir, "Makefile"))
            if not has_source:
                logger.info("Voice API: Removing whisper.cpp placeholder directory")
                shutil.rmtree(whisper_dir)

        # Clone whisper.cpp
        if not os.path.isdir(whisper_dir):
            na.require("https://github.com", "package-install")
            logger.info("Voice API: Cloning whisper.cpp from GitHub...")
            clone_result = subprocess.run(
                ["git", "clone", "--depth", "1", "https://github.com/ggerganov/whisper.cpp.git", whisper_dir],
                capture_output=True, text=True, timeout=300
            )
            if clone_result.returncode != 0:
                return jsonify({
                    "success": False,
                    "error": f"Git clone failed: {clone_result.stderr}"
                }), 500

        # Build whisper.cpp
        logger.info("Voice API: Building whisper.cpp...")
        build_dir = os.path.join(whisper_dir, "build")
        os.makedirs(build_dir, exist_ok=True)

        # cmake configure
        cmake_result = subprocess.run(
            ["cmake", "-B", "build"],
            capture_output=True, text=True, timeout=120,
            cwd=whisper_dir
        )
        if cmake_result.returncode != 0:
            return jsonify({
                "success": False,
                "error": f"CMake configure failed: {cmake_result.stderr[-500:]}"
            }), 500

        # cmake build
        build_result = subprocess.run(
            ["cmake", "--build", "build", "--config", "Release", "-j4"],
            capture_output=True, text=True, timeout=600,
            cwd=whisper_dir
        )
        if build_result.returncode != 0:
            return jsonify({
                "success": False,
                "error": f"Build failed: {build_result.stderr[-500:]}"
            }), 500

        # Verify binary exists
        # Check for whisper-cli in various possible locations
        cli_found = False
        for cli_path in [whisper_cli, os.path.join(build_dir, "bin/whisper-cli"), os.path.join(build_dir, "whisper-cli")]:
            if os.path.exists(cli_path):
                cli_found = True
                break

        if not cli_found:
            return jsonify({
                "success": False,
                "error": "Build completed but whisper-cli binary not found. Check build output."
            }), 500

        logger.info("Voice API: Whisper.cpp installed successfully")
        return jsonify({
            "success": True,
            "message": "Whisper.cpp installed and built successfully",
            "whisper_cli": whisper_cli,
            "has_models": len([f for f in os.listdir(os.path.join(whisper_dir, "models")) if f.endswith(".bin")]) > 0 if os.path.isdir(os.path.join(whisper_dir, "models")) else False
        })

    except na.NetworkAccessBlocked:
        raise
    except subprocess.TimeoutExpired:
        logger.error("Voice API: Whisper.cpp installation timed out")
        return jsonify({
            "success": False,
            "error": "Installation timed out. The build may take longer on slower machines."
        }), 500
    except Exception as e:
        logger.error(f"Voice API: Failed to install Whisper.cpp: {e}", exc_info=True)
        return jsonify({
            "success": False,
            "error": f"Installation failed: {str(e)}"
        }), 500


@voice_bp.route("/install-whisper-model", methods=["POST"])
def install_whisper_model():
    """
    Download a specific Whisper speech recognition model.

    Request body:
        model_id: The model ID to download (e.g., "tiny.en", "base", "small")

    Returns:
        JSON with success status
    """
    try:
        data = request.get_json() or {}
        model_id = data.get("model_id", DEFAULT_WHISPER_MODEL)

        if model_id not in WHISPER_MODELS:
            return jsonify({
                "success": False,
                "error": f"Unknown model ID: {model_id}",
                "available_models": list(WHISPER_MODELS.keys())
            }), 400

        model_config = WHISPER_MODELS[model_id]
        backend_path = get_backend_path()
        model_path = os.path.join(backend_path, model_config["path"])
        missing = _whisper_missing_parts(backend_path, model_id, model_config)
        if "faster-whisper" in missing:
            na.require(na.hugging_face_url(), "model-install")
        if "ggml" in missing:
            na.require("https://huggingface.co", "model-install")
        try:
            _do_whisper_download(backend_path, model_id, model_config)
        except (OSError, RuntimeError, ImportError) as e:
            error_msg = f"Error downloading model: {str(e)}"
            logger.error(f"Voice API: {error_msg}")
            return jsonify({
                "success": False,
                "error": error_msg
            }), 500

        model_size = os.path.getsize(model_path) if os.path.exists(model_path) else 0
        return jsonify({
            "success": True,
            "message": f"Whisper model '{model_id}' is ready",
            "model_id": model_id,
            "model_size_mb": round(model_size / 1024 / 1024, 1)
        })

    except na.NetworkAccessBlocked:
        raise
    except Exception as e:
        logger.error(f"Voice API: Failed to install whisper model: {e}", exc_info=True)
        return jsonify({
            "success": False,
            "error": f"Failed to install whisper model: {str(e)}"
        }), 500