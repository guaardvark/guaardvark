"""Music and speech through Audio Foundry, for MCP clients.

Both tools call the backend's Audio Foundry routes, the same ones the Studio's
Audio page uses, so a song or a voice line made from an agent lands in the
library like any other.

No clip is cloned from here: cloning needs a consent record for the reference
clip, which only the Audio Studio's consent step writes, after the person
confirms they have the right to clone that voice. A voice already saved there
(a consented clip, id ``clone:<clip file>``) can be spoken by id like a
built-in voice; Audio Foundry checks its consent again on every request.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult
from backend.services.tool_jobs import MAX_WAIT_S as _SPEECH_MAX_WAIT_S

logger = logging.getLogger(__name__)

STUDIO_URL = "/audio"
MAX_SPEECH_CHARS = 3000

# generate_speech runs as an Audio Foundry job and waits for its file at most
# tool_jobs.wait_seconds() (60 s, or half the MCP per-call timeout when that
# is shorter), then answers with the job id to poll, so the answer reaches an
# MCP client before its call times out. That bound comes from the timeout,
# not from a timed render. What makes the job necessary is the plugin's own
# estimate (config.yaml async.chars_per_sec_est: 30): about 100 s of synthesis
# for a 3000-character read, before Chatterbox's 3.3 GB load.
SPEECH_POLL_S = 2.0
# The submit itself answers as soon as the job is queued. An Audio Foundry
# started before the `queue` field existed still renders short text inline
# on this request, which must fit: 110 s stays under the MCP server's
# default 120 s per-call timeout (backend/mcp/config.py).
SPEECH_SUBMIT_TIMEOUT_S = 110

# The older wording; the tools now give plugin_bridge.service_down_message.
AUDIO_FOUNDRY_NOT_RUNNING = (
    "Audio Foundry is not running. Start it from the Studio's Plugins page "
    "(or POST /api/plugins/audio_foundry/start), then try again."
)


def _kokoro_voice_ids() -> list[str]:
    from backend.services.audio_foundry_models import kokoro_voice_ids
    return kokoro_voice_ids()


def _saved_voices() -> list[dict]:
    """The saved cloned voices as ``{id, label, ...}``."""
    from backend.services.audio_foundry_models import saved_voice_choices
    return saved_voice_choices()


def _is_saved_voice(voice: str) -> bool:
    from backend.services.audio_foundry_models import is_saved_voice_id
    return is_saved_voice_id(voice)


def _system_voice() -> str:
    """The system voice (backend/services/system_voice.py), or '' when none is
    set or it is gone. Asked of the backend, which holds the setting: the MCP
    server runs these tools in a process with no database."""
    body, err = _call("GET", "/api/audio-foundry/system-voice", read_timeout=5)
    if err:
        logger.info("generate_speech: system voice not read (%s)", err)
        return ""
    return str((body or {}).get("voice") or "")


def plugin_stopped(error) -> bool:
    """True when the backend answered that the Audio Foundry service itself
    is not running (its proxy's 503), as opposed to a 503 the running plugin
    sent (a model that cannot run on this machine), which carries FastAPI's
    ``detail`` and is reported in its own words."""
    if getattr(error, "kind", None) != "plugin_offline":
        return False
    body = error.body if isinstance(getattr(error, "body", None), dict) else {}
    return body.get("plugin_running") is False or "detail" not in body


def _backend_error_text(error) -> str:
    """What a failed backend call says, as a job_types.RenderFailure when the
    failure has a kind (a stopped Audio Foundry is SERVICE_DOWN; a refusal
    whose body names its ``error_kind`` keeps it)."""
    from backend.services.job_types import RenderErrorKind, RenderFailure

    body = error.body if isinstance(getattr(error, "body", None), dict) else {}
    if plugin_stopped(error):
        # The backend's own sentence (plugin_bridge.service_down_message): it
        # knows whether automatic start is on there. Older backends lack it.
        from backend.services.plugin_bridge import service_down_message
        return RenderFailure(RenderErrorKind.SERVICE_DOWN, str(
            body.get("message") or service_down_message("audio_foundry", context="audio")))
    if error.kind in ("plugin_offline", "auth", "http") and body.get("detail"):
        # The plugin's own words; backend_http's hints are about the backend.
        text = str(body["detail"])
    else:
        text = str(error)
    try:
        kind = RenderErrorKind(body["error_kind"]) if body.get("error_kind") else None
    except ValueError:
        kind = None
    return RenderFailure(kind, text) if kind else text


def _refused(err) -> ToolResult:
    """A failed call, with ``metadata.error_kind`` when the failure has one."""
    from backend.services.job_types import failure_kind
    kind = failure_kind(err)
    return ToolResult(success=False, error=str(err),
                      metadata={"error_kind": kind.value} if kind else {})


def _call(method: str, path: str, payload: Optional[dict] = None,
          read_timeout: float = 30) -> tuple[Optional[dict], Optional[str]]:
    from backend.utils.backend_http import BackendError, request_json
    try:
        reply = request_json(method, path, payload=payload, read_timeout=read_timeout)
    except BackendError as e:
        return None, _backend_error_text(e)
    body = reply.body if isinstance(reply.body, dict) else {}
    return body, None


def _post(path: str, payload: dict, read_timeout: float) -> tuple[Optional[dict], Optional[str]]:
    return _call("POST", path, payload, read_timeout)


def _speech_wait_s() -> float:
    from backend.services.tool_jobs import wait_seconds
    return wait_seconds()


def _file_entry(result: dict) -> dict:
    """What a caller needs to find a finished audio file: its name, library
    document and a download link on the backend."""
    from backend.utils.backend_http import backend_base_url

    entry: dict[str, Any] = {"file": Path(str(result.get("path") or "audio")).name}
    if result.get("duration_s") is not None:
        entry["duration_s"] = round(float(result["duration_s"]), 1)
    doc_id = result.get("document_id")
    if doc_id:
        entry["document_id"] = doc_id
        entry["url"] = f"/api/files/document/{doc_id}/download"
        entry["download"] = f"{backend_base_url()}{entry['url']}"
    elif result.get("registration_error"):
        entry["note"] = "Saved, but not yet in the library: " + str(result["registration_error"])
    return entry


MUSIC_MODELS = ("ace-step", "ace-step-1.5")

# generate_music with wait_for_result=true polls its job this often and gives up
# after MUSIC_MAX_WAIT_S, answering with the job id; tools_adapter._call_timeout
# keeps the MCP call open that long plus its headroom. 20 minutes covers a
# 240-second ACE-Step 1.5 song with a cold planner and a first MIOpen pass.
MUSIC_POLL_S = 5.0
MUSIC_MAX_WAIT_S = 20 * 60
# The planner writes lyrics within one call; a cold start loads it first.
MUSIC_PLAN_TIMEOUT_S = 300

# How many sung lines ACE-Step 1.5 fits into a minute. Measured 2026-12-30 on
# an RX 7900 XTX: the same 30 lines (8-9 syllables each), 60 s, seed 4242,
# counted with faster-whisper small. A folk ballad at 70 bpm sang 15 lines, an
# upbeat pop song at 110 bpm 24, a punk song at 170 bpm 8 (no singing for the
# first ~20 s, then the vocals stopped at ~49 s). 15 is the middle of those.
# More than this for the requested length is a warning, not a refusal: the song
# starts and the answer says how long it would need.
SUNG_LINES_PER_MINUTE = 15
MEASURED_LINES_PER_MINUTE = (8, 24)


def sung_lines(lyrics: str) -> int:
    """Lines that are sung: not blank and not a section tag such as [chorus]."""
    count = 0
    for line in (lyrics or "").splitlines():
        line = line.strip()
        if line and not (line.startswith("[") and line.endswith("]")):
            count += 1
    return count


def lyrics_fit(lyrics: str, seconds: float) -> Optional[str]:
    """A warning when the lyrics likely run longer than ``seconds``, else None."""
    lines = sung_lines(lyrics)
    fits = int(seconds / 60.0 * SUNG_LINES_PER_MINUTE)
    if lines <= fits:
        return None
    needed = min(240, -(-lines * 60 // SUNG_LINES_PER_MINUTE))
    tail = (f"about {needed} s would fit them" if needed < 240 or lines * 60 <= 240 * SUNG_LINES_PER_MINUTE
            else "even 240 s, the longest song, is likely too short; shorten them")
    return (f"The lyrics have {lines} sung lines; {seconds:.0f} s fits about {fits} "
            f"(about {SUNG_LINES_PER_MINUTE} a minute; {MEASURED_LINES_PER_MINUTE[0]} to "
            f"{MEASURED_LINES_PER_MINUTE[1]} measured, depending on the style), so the song will "
            "probably end before "
            f"the words do: {tail}. The song was started anyway.")
SPEECH_EMOTIONS = (
    "flat", "calm", "sad", "narration", "neutral",
    "warm", "happy", "emphatic", "dramatic", "angry", "yell",
)
SPEECH_EMOTION_ALIASES = frozenset({
    "soft", "whisper", "whispering", "somber", "excited", "shout", "scream", "yelling",
})
CHATTERBOX_MODELS = ("english", "multilingual", "turbo")


class GenerateMusicTool(BaseTool):
    """Queue a song (ACE-Step v1, or ACE-Step 1.5 when installed) in Audio Foundry."""

    name = "generate_music"
    read_only = False
    destructive = False
    description = (
        "Make a song on this machine with ACE-Step in Guaardvark's Audio Foundry: a style prompt "
        "(genre, instruments, mood, tempo, voice) and optional lyrics, up to 240 seconds, sung or "
        "instrumental. By default it returns at once with a job_id; a 30-second song usually takes "
        "one to two minutes. Poll get_generation_status with that job_id; when it reports complete it "
        "gives the file name, its library document id and a download link. With wait_for_result=true "
        f"it waits for the file itself, up to {MUSIC_MAX_WAIT_S // 60} minutes, and answers with the "
        "job_id if the song is still running then. For a song with words, pass lyrics, or set "
        "instrumental=false without lyrics and ACE-Step 1.5 writes them. The song is also listed on the "
        "Studio's Audio page. Needs the Audio Foundry plugin running (it answers that it is not "
        "running otherwise). With no model named it uses the installed one, ACE-Step 1.5 ahead "
        "of v1. A named model that is not installed (Audio Studio → Manage models) is refused, "
        "never downloaded. ACE-Step 1.5 expands a plain-language style into a caption, lyrics, "
        "tempo, key and meter with the planner loaded beside it, and keeps a bpm or key "
        "written in the style. With Verbatim Prompts on in Settings it skips the planner and "
        "renders the style and lyrics as written. For a spoken line use generate_speech; for a music video "
        "set to a song, generate_music_video."
    )
    parameters = {
        "style": ToolParameter(
            name="style", type="string", required=True,
            description="The sound in plain tags, e.g. 'upbeat synthwave, analog bass, female vocals, 110 bpm'. "
                        "Concrete genre, instrument and tempo words work better than 'professional' or 'epic'.",
        ),
        "lyrics": ToolParameter(
            name="lyrics", type="string", required=False,
            description="Words to sing. Section tags like [verse] and [chorus] on their own lines help. "
                        f"About {SUNG_LINES_PER_MINUTE} sung lines fit a minute; longer lyrics are cut "
                        "off with the song (the answer warns). Omit with instrumental=false and "
                        "ACE-Step 1.5 writes the lyrics; omit with instrumental left out for an "
                        "instrumental.",
        ),
        "seconds": ToolParameter(
            name="seconds", type="float", required=False, default=30.0, minimum=5, maximum=240,
            description="Length in seconds, 5-240 (default 30).",
        ),
        "instrumental": ToolParameter(
            name="instrumental", type="bool", required=False,
            description="true: no vocals, lyrics are ignored. false: a sung song; without lyrics "
                        "ACE-Step 1.5's planner writes them from the style (with ACE-Step v1 or "
                        "Verbatim Prompts on there is no planner, so lyrics are then needed). "
                        "Left out: sung when lyrics are given, an instrumental when not.",
        ),
        "wait_for_result": ToolParameter(
            name="wait_for_result", type="bool", required=False, default=False,
            description=f"true: wait for the song, up to {MUSIC_MAX_WAIT_S // 60} minutes, and return "
                        "the file; if it is still running then, the answer gives the job_id to poll. "
                        "false (default): return the job_id at once.",
        ),
        "seed": ToolParameter(
            name="seed", type="int", required=False,
            description="Repeat a take exactly with the same seed and inputs. Omit for a new one.",
        ),
        "model": ToolParameter(
            name="model", type="string", required=False,
            enum=list(MUSIC_MODELS),
            description="Omit to use the installed model (ACE-Step 1.5 ahead of v1). 'ace-step': ACE-Step v1, "
                        "tag-style prompts. 'ace-step-1.5': ACE-Step 1.5, "
                        "available once installed in Audio Studio → Manage models. 1.5 expands a sentence "
                        "into the caption it renders and keeps a stated bpm or key, unless Verbatim "
                        "Prompts is on, when it renders the text as written.",
        ),
    }

    MAX_WAIT_S = MUSIC_MAX_WAIT_S

    @staticmethod
    def _asked_sung(instrumental) -> bool:
        return instrumental is not None and str(instrumental).lower() in ("0", "false", "no")

    def call_ceiling_s(self, arguments: dict) -> float:
        """How long the MCP call may take without wait_for_result: the planner
        writes missing lyrics before there is a job id, and a cold start loads
        it first. 0 leaves the configured timeout."""
        if (arguments.get("lyrics") or "").strip() or not self._asked_sung(arguments.get("instrumental")):
            return 0
        return MUSIC_PLAN_TIMEOUT_S + 120  # the settings read and starting the song

    def execute(self, style: str = "", lyrics: str = None, seconds: float = None,
                instrumental: bool = None, seed: int = None, model: str = None,
                wait_for_result: bool = False, **kwargs) -> ToolResult:
        style = (style or "").strip()
        if not style:
            return ToolResult(success=False, error="style is required: describe the sound, e.g. 'lo-fi hip hop, soft piano, 80 bpm'")
        try:
            seconds = float(seconds if seconds is not None else 30.0)
        except (TypeError, ValueError):
            return ToolResult(success=False, error="seconds must be a number from 5 to 240")
        if not 5 <= seconds <= 240:
            return ToolResult(success=False, error="seconds must be from 5 to 240")
        model = (model or "").strip().lower()
        if model and model not in MUSIC_MODELS:
            return ToolResult(success=False, error=f"model must be one of {', '.join(MUSIC_MODELS)}")

        started = time.monotonic()
        wait = str(wait_for_result).lower() in ("1", "true", "yes")
        lyrics = (lyrics or "").strip()
        asked_sung = self._asked_sung(instrumental)
        plan: Optional[dict] = None
        if asked_sung and not lyrics:
            # instrumental=false and no words: ACE-Step 1.5's planner writes them,
            # the same /plan-music step Audio Studio's Arrange uses (#698).
            plan, refusal = self._planned(style, seconds, model)
            if refusal is not None:
                return refusal
            lyrics = (plan.get("lyrics") or "").strip()
            if not lyrics or lyrics.lower() == "[instrumental]":
                return ToolResult(success=False, error=(
                    "ACE-Step 1.5's planner wrote no lyrics for this style. Pass lyrics, or "
                    "describe the song's subject in the style."))
        # Otherwise no lyrics means an instrumental, as the lyrics parameter promises.
        # Sent as instrumental_only so ACE-Step gets its "[instrumental]" marker;
        # empty lyrics alone let it sing made-up words.
        instrumental = (not asked_sung and bool(instrumental)) or not lyrics
        payload: dict[str, Any] = {"style_prompt": style, "duration_s": seconds,
                                   "instrumental_only": instrumental, "async": True}
        if not instrumental:
            payload["lyrics"] = lyrics
        if plan is not None:
            # The caption, tempo, key and meter the planner chose go with its
            # lyrics, and the render does not plan the song a second time.
            model = "ace-step-1.5"
            payload["style_prompt"] = plan.get("caption") or style
            payload["arrangement_accepted"] = True
            for key in ("bpm", "keyscale", "timesignature", "vocal_language"):
                if plan.get(key):
                    payload[key] = plan[key]
        if seed is not None:
            payload["seed"] = int(seed)
        # Unnamed, the backend picks the installed default.
        if model:
            payload["model"] = model

        body, err = _post("/api/audio-foundry/generate/music", payload, read_timeout=60)
        if err:
            return _refused(err)
        notes: dict[str, Any] = {}
        if plan is not None:
            notes["lyrics_written"] = lyrics
        if not instrumental and plan is None:
            # The planner sized its own lyrics for this length.
            warning = lyrics_fit(lyrics, seconds)
            if warning:
                notes["warning"] = warning
        job_id = body.get("job_id")
        if job_id:
            if wait:
                return self._waited(job_id, body, started, notes)
            return ToolResult(
                success=True,
                output={
                    "job_id": job_id,
                    "status": body.get("status", "queued"),
                    "estimate_s": body.get("estimate_s"),
                    "studio_url": STUDIO_URL,
                    **notes,
                    "next": "Poll get_generation_status with this job_id; the song is ready when it reports complete.",
                },
                metadata={"style": style, "seconds": seconds, "model": model},
            )
        if body.get("path"):
            # Short requests can finish inline instead of queueing.
            return ToolResult(success=True, output={"status": "complete", **_file_entry(body), **notes})
        return ToolResult(success=False, error=body.get("error") or "Audio Foundry did not start the song")

    @staticmethod
    def _planned(style: str, seconds: float, model: str) -> tuple[Optional[dict], Optional[ToolResult]]:
        """(arrangement, None) from ACE-Step 1.5's planner, or (None, refusal)."""
        no_planner = ("{why} has no planner to write lyrics, so pass lyrics to sing, or "
                      "leave instrumental out for an instrumental.")
        if model == "ace-step":
            return None, ToolResult(success=False, error=no_planner.format(why="ACE-Step v1"))
        verbatim, err = _call("GET", "/api/settings/verbatim_prompts", read_timeout=10)
        if not err:
            data = verbatim.get("data") if isinstance(verbatim.get("data"), dict) else verbatim
            if data.get("enabled"):
                return None, ToolResult(success=False, error=no_planner.format(
                    why="With Verbatim Prompts on in Settings, ACE-Step 1.5 renders as written and"))
        from backend.utils.backend_http import BackendError, request_json
        try:
            reply = request_json("POST", "/api/audio-foundry/plan-music", payload={
                "style_prompt": style, "lyrics": "", "instrumental_only": False,
                "duration_s": seconds, "model": "ace-step-1.5"},
                read_timeout=MUSIC_PLAN_TIMEOUT_S)
        except BackendError as e:
            body = e.body if isinstance(e.body, dict) else {}
            if body.get("needs_install") and not model:
                # Unnamed, the song would go to ACE-Step v1 or MiniMax, neither of
                # which writes words.
                return None, ToolResult(success=False, error=no_planner.format(
                    why="ACE-Step 1.5 is not installed (Audio Studio → Manage models), and the "
                        "installed music model"))
            return None, _refused(_backend_error_text(e))
        body = reply.body if isinstance(reply.body, dict) else {}
        arrangement = body.get("arrangement")
        if not isinstance(arrangement, dict):
            return None, ToolResult(success=False, error="ACE-Step 1.5's planner sent no arrangement back")
        return arrangement, None

    @staticmethod
    def _waited(job_id: str, body: dict, started: float, notes: dict) -> ToolResult:
        """Poll the song's job until it is done or MUSIC_MAX_WAIT_S has passed."""
        deadline = started + MUSIC_MAX_WAIT_S
        job: dict = {"status": body.get("status") or "queued"}
        while time.monotonic() + MUSIC_POLL_S <= deadline:
            time.sleep(MUSIC_POLL_S)
            polled, poll_err = _call("GET", f"/api/audio-foundry/jobs/{job_id}", read_timeout=10)
            if poll_err:
                logger.info("generate_music: reading job %s failed (%s)", job_id, poll_err)
                continue
            job = polled
            status = job.get("status")
            if status in ("done", "complete", "completed"):
                result = job.get("result") or {}
                if not result.get("path"):
                    return ToolResult(success=False, error="Audio Foundry finished the song without a file",
                                      metadata={"job_id": job_id, "error_kind": "output_missing"})
                entry = _file_entry(result)
                metadata = {"job_id": job_id, **({"audio_url": entry["url"]} if entry.get("url") else {})}
                return ToolResult(success=True, output={"status": "complete", "job_id": job_id,
                                                        **entry, **notes}, metadata=metadata)
            if status in ("error", "failed", "cancelled"):
                kind = job.get("error_kind") or ("cancelled" if status == "cancelled" else None)
                return ToolResult(success=False, error=(
                    f"Song job {job_id} {'was cancelled' if status == 'cancelled' else 'failed'}: "
                    f"{job.get('error') or 'no reason given'}"),
                    metadata={"job_id": job_id, **({"error_kind": kind} if kind else {})})
        return ToolResult(success=True, output={
            "job_id": job_id, "status": job.get("status") or "running", "studio_url": STUDIO_URL, **notes,
            "next": (f"Still running after {MUSIC_MAX_WAIT_S // 60} minutes. Poll get_generation_status "
                     "with this job_id; do not call generate_music again for the same song."),
        }, metadata={"job_id": job_id})


class GenerateSpeechTool(BaseTool):
    """Speak a line of text with a built-in voice (Kokoro or Chatterbox) or a saved voice."""

    name = "generate_speech"
    read_only = False
    destructive = False
    description = (
        "Turn text into speech on this machine with Guaardvark's Audio Foundry. Unlike the other "
        "generate tools, which over MCP answer at once with a job or batch id to poll, this waits "
        "for the file: up to "
        f"{_SPEECH_MAX_WAIT_S:.0f} s, or half the MCP per-call timeout when that is shorter "
        "(usually it takes seconds), and returns its name, library document id, length and a "
        "download link. A longer read, such as a script near the 3000-character limit or a "
        "cold start, answers with a job_id instead: poll get_generation_status with it, and do not "
        "call again, since the file lands in the library either way. Up to 3000 characters per "
        "call; split longer scripts. Voices: naming a Kokoro id "
        "such as 'af_heart' or 'bm_george' always speaks with Kokoro. A saved voice, one the person "
        "recorded or imported in Audio Studio and confirmed consent for, is named by its id "
        "'clone:<clip file>' and is cloned by Chatterbox; an unknown voice is refused with the "
        "list of ids, saved voices by name. With no voice, the system voice chosen in Settings → "
        "Voice speaks when one is set; otherwise engine 'auto' "
        "uses Chatterbox's single stock voice when Chatterbox is installed and Kokoro's default "
        "voice otherwise. Chatterbox has no voice ids of its own, so engine 'chatterbox' with a "
        "Kokoro voice is refused, as is engine 'kokoro' with a saved voice. A model or voice pack "
        "that is not installed is refused with a pointer to Audio "
        "Studio → Manage models; nothing is downloaded. Needs the Audio Foundry plugin running. "
        "This tool cannot clone a voice from a clip or file you give it: a voice becomes a saved "
        "voice only in Audio Studio, where the person confirms they have the right to clone it, "
        "and a saved voice whose clip was deleted or consent withdrawn is refused. "
        "For a song use generate_music."
    )
    parameters = {
        "text": ToolParameter(
            name="text", type="string", required=True,
            description="What to say, as it should be spoken (spell out numbers and names the way they sound). "
                        "Supports expressive markup: [pause 1.5s] / [pause 500ms] (blank lines insert a 0.45s breath), "
                        "inline emotion spans ([calm]...[/calm], [sad]...[/sad], [warm]...[/warm], "
                        "[dramatic]...[/dramatic], [angry]...[/angry], [yell]...[/yell]), and reaction tags "
                        "([laugh], [chuckle], [sigh], [gasp], [cough], [sniff], [clear throat], [groan], [shush]) "
                        "when chatterbox_model='turbo' (silently stripped on other engines).",
        ),
        "voice": ToolParameter(
            name="voice", type="string", required=False,
            description="A Kokoro voice id: language and gender prefix plus a name, e.g. 'af_heart' "
                        "(American female, the default), 'am_michael', 'bf_emma', 'bm_george', "
                        "'ef_dora' (Spanish), 'ff_siwis' (French), 'if_sara' (Italian), 'pf_dora' "
                        "(Brazilian Portuguese), 'hf_alpha' (Hindi), 'jf_alpha' (Japanese), "
                        "'zf_xiaoxiao' (Mandarin). The text is read in the voice's language, so "
                        "write it in that language. Naming one selects Kokoro. Or a saved voice "
                        "id, 'clone:<clip file>' (e.g. 'clone:my-voice.wav'), which Chatterbox "
                        "clones. An unknown id is refused with the full list. Omit for the system "
                        "voice when one is set, else the engine's default voice.",
        ),
        "engine": ToolParameter(
            name="engine", type="string", required=False, default="auto",
            enum=["auto", "kokoro", "chatterbox"],
            description="'auto' (default): Kokoro when voice is set to a Kokoro id, Chatterbox for "
                        "a saved voice; with no voice and no system voice, Chatterbox when it is "
                        "installed, falling back to Kokoro. 'kokoro': the named Kokoro voice, else "
                        "the system voice when it is a Kokoro voice, else af_heart. 'chatterbox': "
                        "a saved voice, else the system voice when it is a saved voice, else its "
                        "one stock voice; do not combine with a Kokoro voice.",
        ),
        "emotion": ToolParameter(
            name="emotion", type="string", required=False,
            enum=list(SPEECH_EMOTIONS),
            description="Chatterbox Standard/Multilingual base delivery preset: "
                        "flat, calm, sad, narration, neutral (default), warm, happy, emphatic, "
                        "dramatic, angry, or yell. Ignored by Kokoro and Chatterbox Turbo.",
        ),
        "exaggeration": ToolParameter(
            name="exaggeration", type="float", required=False, minimum=0.0, maximum=2.0,
            description="Chatterbox Standard/Multilingual emotional intensity (0.0–2.0; default 0.5). "
                        "Overrides the emotion preset's intensity.",
        ),
        "cfg_weight": ToolParameter(
            name="cfg_weight", type="float", required=False, minimum=0.0, maximum=1.0,
            description="Chatterbox Standard/Multilingual reference adherence & pacing (0.0–1.0; default 0.5). "
                        "Lower values slow pacing for dramatic reads.",
        ),
        "temperature": ToolParameter(
            name="temperature", type="float", required=False, minimum=0.05, maximum=2.0,
            description="Chatterbox sampling variation (0.05–2.0; default 0.8).",
        ),
        "seed": ToolParameter(
            name="seed", type="int", required=False,
            description="Optional seed to reproduce a take consistently.",
        ),
        "chatterbox_model": ToolParameter(
            name="chatterbox_model", type="string", required=False,
            enum=list(CHATTERBOX_MODELS),
            description="Chatterbox model variant: 'english' (default), 'multilingual' (23 languages), "
                        "or 'turbo' (optional install; fast English with native [laugh]/[sigh] tags).",
        ),
    }

    def execute(
        self,
        text: str = "",
        voice: str = None,
        engine: str = None,
        emotion: str = None,
        exaggeration: float = None,
        cfg_weight: float = None,
        temperature: float = None,
        seed: int = None,
        chatterbox_model: str = None,
        **kwargs,
    ) -> ToolResult:
        text = (text or "").strip()
        if not text:
            return ToolResult(success=False, error="text is required")
        if len(text) > MAX_SPEECH_CHARS:
            return ToolResult(success=False, error=(
                f"text is {len(text)} characters; the limit is {MAX_SPEECH_CHARS} per call. "
                "Split it at sentence ends and call once per part."))
        engine = (engine or "auto").strip().lower()
        if engine not in ("auto", "kokoro", "chatterbox"):
            return ToolResult(success=False, error="engine must be auto, kokoro or chatterbox")
        emotion_val = (emotion or "").strip().lower() or None
        if emotion_val and emotion_val not in SPEECH_EMOTIONS and emotion_val not in SPEECH_EMOTION_ALIASES:
            return ToolResult(success=False, error=f"emotion must be one of {', '.join(SPEECH_EMOTIONS)}")
        cb_model = (chatterbox_model or "").strip().lower() or None
        if cb_model and cb_model not in CHATTERBOX_MODELS:
            return ToolResult(success=False, error=f"chatterbox_model must be one of {', '.join(CHATTERBOX_MODELS)}")
        if exaggeration is not None:
            try:
                exaggeration = float(exaggeration)
            except (TypeError, ValueError):
                return ToolResult(success=False, error="exaggeration must be a number from 0.0 to 2.0")
            if not 0.0 <= exaggeration <= 2.0:
                return ToolResult(success=False, error="exaggeration must be from 0.0 to 2.0")
        if cfg_weight is not None:
            try:
                cfg_weight = float(cfg_weight)
            except (TypeError, ValueError):
                return ToolResult(success=False, error="cfg_weight must be a number from 0.0 to 1.0")
            if not 0.0 <= cfg_weight <= 1.0:
                return ToolResult(success=False, error="cfg_weight must be from 0.0 to 1.0")
        if temperature is not None:
            try:
                temperature = float(temperature)
            except (TypeError, ValueError):
                return ToolResult(success=False, error="temperature must be a number from 0.05 to 2.0")
            if not 0.0 < temperature <= 2.0:
                return ToolResult(success=False, error="temperature must be greater than 0 and at most 2.0")
        voice = (voice or "").strip()
        if voice:
            # Validated here as well as in the plugin: Kokoro reads a value
            # ending in .pt as a file path and a comma as a blend of voices.
            kokoro = _kokoro_voice_ids()
            saved = _saved_voices()
            if voice not in kokoro and voice not in [v["id"] for v in saved]:
                mine = ("Saved voices: " + ", ".join(f"{v['id']} ({v['label']})" for v in saved) + ". "
                        if saved else "")
                return ToolResult(success=False, error=(
                    f"Unknown voice {voice!r}. {mine}Kokoro voices: {', '.join(kokoro)}. "
                    "Omit voice for the default."))
            if _is_saved_voice(voice):
                if engine == "kokoro":
                    return ToolResult(success=False, error=(
                        f"{voice!r} is a saved voice, which Chatterbox clones; Kokoro cannot speak "
                        "it. Use engine 'auto' or 'chatterbox' for that voice."))
            elif engine == "chatterbox":
                return ToolResult(success=False, error=(
                    f"Chatterbox has no built-in voices, so voice {voice!r} cannot be used with "
                    "engine 'chatterbox'. Use engine 'kokoro' (or 'auto') for that voice, or omit "
                    "voice to hear Chatterbox's stock voice."))
        else:
            # No voice named: the system voice speaks, unless the caller asked
            # for the engine that cannot speak it.
            chosen = _system_voice()
            other = "kokoro" if _is_saved_voice(chosen) else "chatterbox"
            if chosen and engine != other:
                voice = chosen
        if voice:
            # A saved voice is Chatterbox's and a built-in one Kokoro's. Audio
            # Foundry routes both that way itself, but naming the engine keeps
            # the request unambiguous.
            engine = "chatterbox" if _is_saved_voice(voice) else "kokoro"
        # Always an Audio Foundry job (``queue``), so a long or cold read that
        # outlasts the wait still has an id to poll instead of an error while
        # the file is made anyway.
        payload: dict[str, Any] = {"text": text, "backend": engine, "async": True, "queue": True}
        if voice:
            payload["voice_id"] = voice
        if emotion_val:
            payload["emotion"] = emotion_val
        if exaggeration is not None:
            payload["exaggeration"] = exaggeration
        if cfg_weight is not None:
            payload["cfg_weight"] = cfg_weight
        if temperature is not None:
            payload["temperature"] = temperature
        if seed is not None:
            payload["seed"] = int(seed)
        if cb_model:
            payload["chatterbox_model"] = cb_model

        started = time.monotonic()
        body, err = _post("/api/audio-foundry/generate/voice", payload, read_timeout=SPEECH_SUBMIT_TIMEOUT_S)
        if err:
            return _refused(err)
        if body.get("path"):
            return self._finished(body, voice=voice)
        job_id = body.get("job_id")
        if not job_id:
            return ToolResult(success=False, error=body.get("error") or body.get("detail") or "No audio came back")

        deadline = started + _speech_wait_s()
        job: dict = {"status": body.get("status") or "queued"}
        while True:
            now = time.monotonic()
            if now + SPEECH_POLL_S > deadline:
                break
            time.sleep(SPEECH_POLL_S)
            polled, poll_err = _call("GET", f"/api/audio-foundry/jobs/{job_id}", read_timeout=10)
            if poll_err:
                # The job was accepted; the client can poll once the reader recovers.
                logger.info("generate_speech: reading job %s failed (%s)", job_id, poll_err)
                break
            job = polled
            status = job.get("status")
            if status == "done":
                return self._finished(job.get("result") or {}, job_id=job_id, voice=voice)
            if status in ("error", "cancelled"):
                kind = job.get("error_kind") or ("cancelled" if status == "cancelled" else None)
                return ToolResult(success=False, error=(
                    f"Speech job {job_id} {'failed' if status == 'error' else 'was cancelled'}: "
                    f"{job.get('error') or 'no reason given'}"),
                    metadata={"job_id": job_id, **({"error_kind": kind} if kind else {})})

        progress = job.get("progress") or {}
        output: dict[str, Any] = {
            "status": job.get("status") or "queued",
            "job_id": job_id,
            "estimate_s": body.get("estimate_s"),
            "studio_url": STUDIO_URL,
            "next": ("Poll get_generation_status with this job_id (wait_seconds lets it wait); "
                     "the file is saved to the library when it finishes. Do not call "
                     "generate_speech again for the same text."),
        }
        if progress.get("total"):
            output["progress"] = f"{progress.get('current') or 0}/{progress['total']} parts"
        return ToolResult(success=True, output=output, metadata={"job_id": job_id})

    @staticmethod
    def _finished(result: dict, job_id: Optional[str] = None, voice: str = "") -> ToolResult:
        if not result.get("path"):
            return ToolResult(success=False, error="Audio Foundry finished without a file",
                              metadata={"error_kind": "output_missing"})
        meta = result.get("meta") or {}
        output = {"status": "complete", **_file_entry(result),
                  "engine": meta.get("backend") or meta.get("engine"),
                  # Chatterbox's meta names no voice; a saved voice is the id that was sent.
                  "voice": meta.get("voice") or meta.get("voice_id")
                  or (voice if voice and _is_saved_voice(voice) else None)}
        if job_id:
            output["job_id"] = job_id
        # audio_url lets chat play the file in the reply (chat:audio).
        metadata = {"audio_url": output["url"]} if output.get("url") else None
        return ToolResult(success=True, output=output, metadata=metadata)
