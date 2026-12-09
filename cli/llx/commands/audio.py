"""Audio Foundry — TTS, music, SFX, voice list."""

import typer

from llx import output
from llx.client import LlxError, get_client, long_request_timeout
from llx.global_opts import get_global_json, get_global_server
from llx.media_preview import extract_media_path, play_audio
from llx.theme import make_console

console = make_console()
audio_app = typer.Typer(help="Audio Foundry (TTS, music, SFX)", no_args_is_help=True)


def _client(server):
    return get_client(server or get_global_server())


def _unwrap(data):
    return data.get("data", data) if isinstance(data, dict) else data


def voice_rows(data) -> list[dict]:
    """GET /api/audio-foundry/voices as table rows: the saved (cloned) voices
    first, then Kokoro's built-in voices in catalog order."""
    data = data if isinstance(data, dict) else {}
    rows = []
    for voice in data.get("saved") or []:
        rows.append({"id": voice.get("id", ""), "name": voice.get("label", ""),
                     "group": "My voices", "status": "saved voice"})
    kokoro = data.get("kokoro") if isinstance(data.get("kokoro"), dict) else {}
    for group in kokoro.get("groups") or []:
        for voice in group.get("voices") or []:
            if group.get("language_installed") is False:
                status = f"install {group.get('language') or 'its language'} first"
            else:
                status = "not installed" if voice.get("installed") is False else "installed"
            rows.append({"id": voice.get("id", ""), "name": voice.get("label", ""),
                         "group": group.get("label", ""), "status": status})
    return rows


@audio_app.command("voices")
def audio_voices(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List the voices speech can use: your saved voices, then the built-in ones."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        data = _unwrap(_client(server).get("/api/audio-foundry/voices"))
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
            return
        output.print_table(voice_rows(data), columns=["id", "name", "group", "status"], title="Voices")
        output.print_hint('Speak with one: guaardvark audio tts "Hello" --voice <id>')
    except LlxError as e:
        raise output.fail(e)


def _system_voice(client) -> str:
    """The system voice chosen in Settings, or '' when none is set or the
    server does not have the setting."""
    try:
        data = _unwrap(client.get("/api/audio-foundry/system-voice"))
    except LlxError:
        return ""
    return str(data.get("voice") or "") if isinstance(data, dict) else ""


@audio_app.command("tts")
def audio_tts(
    text: str = typer.Argument(..., help="Text to speak (supports [pause 1s], [angry]...[/angry], etc.)"),
    voice: str = typer.Option(None, "--voice", help="A voice id from 'guaardvark audio voices': "
                              "a built-in voice (af_heart) or a saved voice (clone:my-voice.wav). "
                              "Default: the system voice, when one is set"),
    engine: str = typer.Option(None, "--engine", help="Speech backend: auto, chatterbox, or kokoro"),
    emotion: str = typer.Option(None, "--emotion", help="Chatterbox emotion preset (flat, calm, sad, narration, neutral, warm, happy, emphatic, dramatic, angry, yell)"),
    exaggeration: float = typer.Option(None, "--exaggeration", help="Chatterbox intensity (0.0-2.0)"),
    cfg_weight: float = typer.Option(None, "--cfg-weight", help="Chatterbox pacing / reference adherence (0.0-1.0)"),
    temperature: float = typer.Option(None, "--temperature", help="Chatterbox sampling variation (0.05-2.0)"),
    seed: int = typer.Option(None, "--seed", help="Random seed for repeatable delivery"),
    chatterbox_model: str = typer.Option(None, "--model", help="Chatterbox model: english, multilingual, or turbo"),
    no_play: bool = typer.Option(False, "--no-play", help="Make the file without playing it"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Generate speech from text (Audio Foundry; with no voice chosen, falls back to /api/voice)."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    client = _client(server)
    try:
        body = {"text": text}
        if engine:
            body["backend"] = engine
        if emotion:
            body["emotion"] = emotion
        if exaggeration is not None:
            body["exaggeration"] = exaggeration
        if cfg_weight is not None:
            body["cfg_weight"] = cfg_weight
        if temperature is not None:
            body["temperature"] = temperature
        if seed is not None:
            body["seed"] = seed
        if chatterbox_model:
            body["chatterbox_model"] = chatterbox_model
        voice_id = (voice or "").strip() or _system_voice(client)
        if voice_id:
            # The other speech route would answer in a different voice, so a
            # chosen voice is spoken by Audio Foundry or reported as failed.
            body["voice_id"] = voice_id
            data = client.post("/api/audio-foundry/generate/voice", json=body)
        else:
            try:
                data = client.post("/api/audio-foundry/generate/voice", json=body)
            except LlxError:
                data = client.post("/api/voice/text-to-speech", json=body)
        result = _unwrap(data)
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": result})
            return
        path = extract_media_path(result if isinstance(result, dict) else {}, client.server_url)
        filename = (result.get("filename") if isinstance(result, dict) else None) or path or "audio"
        output.print_success(f"Audio generated: {str(filename).rsplit('/', 1)[-1]}")
        if path and not str(path).startswith("http"):
            player = play_audio(path, no_play=no_play)
            if player:
                console.print(f"[llx.dim]Playing with {player}[/llx.dim]")
        elif path:
            console.print(f"[llx.dim]{path}[/llx.dim]")
    except LlxError as e:
        raise output.fail(e)


@audio_app.command("music")
def audio_music(
    style: str = typer.Argument(..., help="The sound you want: genre, instruments, mood, tempo"),
    lyrics: str = typer.Option(None, "--lyrics", "-l", help="Words to sing, or a path to a text file of them"),
    seconds: float = typer.Option(30.0, "--seconds", "-d", help="Length in seconds (up to 240)"),
    instrumental: bool = typer.Option(False, "--instrumental", help="No vocals"),
    wait: bool = typer.Option(False, "--wait", "-w", help="Wait for the song, then play it"),
    no_play: bool = typer.Option(False, "--no-play", help="With --wait: do not play it"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Generate a song (ACE-Step in Audio Foundry)."""
    import time
    from pathlib import Path

    from llx.job_status import TERMINAL, read_job

    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    if lyrics and len(lyrics) < 4096 and Path(lyrics).expanduser().is_file():
        lyrics = Path(lyrics).expanduser().read_text(encoding="utf-8")
    body = {"style_prompt": style, "duration_s": seconds, "instrumental_only": instrumental, "async": True}
    if lyrics and not instrumental:
        body["lyrics"] = lyrics
    try:
        client = _client(server)
        result = _unwrap(client.post("/api/audio-foundry/generate/music", json=body))
        job_id = result.get("job_id") if isinstance(result, dict) else None
        if not wait or not job_id:
            if json_out or output.is_pipe():
                output.print_json({"status": "success", "data": result})
                return
            if job_id:
                output.print_success("Music generation started")
                console.print(f"[llx.dim]Job: {job_id}  →  guaardvark jobs watch {job_id}[/llx.dim]")
            else:
                name = Path(str((result or {}).get("path", "song"))).name
                output.print_success(f"Song ready: {name}")
            return

        with console.status("[llx.brand]Writing the song…[/llx.brand]", spinner="dots"):
            info = read_job(client, job_id)
            while info["status"] not in TERMINAL:
                time.sleep(2)
                info = read_job(client, job_id)
        failed = info["status"] != "completed" or not info.get("files")
        if json_out or output.is_pipe():
            data = {k: v for k, v in info.items() if k != "raw"}
            if failed:
                from llx.commands.jobs import job_failure_json
                output.print_json(job_failure_json(data))
                raise typer.Exit(output.EXIT_JOB_FAILED)
            output.print_json({"status": "success", "data": data})
            return
        if failed:
            output.print_error(str(info.get("error") or f"Song {info['status']}"), code="JOB_FAILED")
            raise typer.Exit(output.EXIT_JOB_FAILED)
        path = info["files"][0]
        output.print_success(f"Song ready: {Path(path).name}")
        player = play_audio(path, no_play=no_play)
        if player:
            console.print(f"[llx.dim]Playing with {player}[/llx.dim]")
    except LlxError as e:
        raise output.fail(e)


@audio_app.command("sfx")
def audio_sfx(
    prompt: str = typer.Argument(..., help="SFX / ambience description"),
    seconds: float = typer.Option(10.0, "--seconds", "-d", help="Length in seconds (Stable Audio Open makes up to 47)"),
    wait: bool = typer.Option(False, "--wait", "-w", help="Wait for the sound, then play it"),
    no_play: bool = typer.Option(False, "--no-play", help="Make the file without playing it"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Generate a sound effect (Stable Audio in Audio Foundry).

    Audio Foundry answers a short sound with the finished file ({path,
    duration_s, ...}) and a longer one with a queued job ({mode: async,
    job_id, ...}); both are handled.
    """
    import time
    from contextlib import nullcontext
    from pathlib import Path

    from llx.job_status import TERMINAL, read_job

    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    body = {"prompt": prompt, "duration_s": seconds, "async": True}
    try:
        client = _client(server)
        result = _unwrap(client.post("/api/audio-foundry/generate/fx", json=body,
                                     timeout=long_request_timeout("generate_audio")))
        result = result if isinstance(result, dict) else {}
        job_id = result.get("job_id")
        quiet = json_out or output.is_pipe()
        if job_id and wait:
            spinner = nullcontext() if quiet else console.status(
                "[llx.brand]Making the sound…[/llx.brand]", spinner="dots")
            with spinner:
                info = read_job(client, job_id)
                while info["status"] not in TERMINAL:
                    time.sleep(1)
                    info = read_job(client, job_id)
            if info["status"] != "completed" or not info.get("files"):
                if quiet:
                    from llx.commands.jobs import job_failure_json
                    output.print_json(job_failure_json({k: v for k, v in info.items() if k != "raw"}))
                else:
                    output.print_error(str(info.get("error") or f"Sound {info['status']}"), code="JOB_FAILED")
                raise typer.Exit(output.EXIT_JOB_FAILED)
            # The finished job carries the same {path, duration_s, ...} as an inline answer.
            result = {**((info.get("raw") or {}).get("result") or {}), "job_id": job_id}
            result.setdefault("path", info["files"][0])
            job_id = None

        path = None if job_id else extract_media_path(result, client.server_url)
        if not job_id and not path:
            output.print_error("Audio Foundry answered without a file or a job id.", code="UNEXPECTED_RESPONSE")
            raise typer.Exit(1)
        if quiet:
            output.print_json({"status": "success", "data": result})
            return
        if job_id:
            output.print_success("Sound effect queued")
            console.print(f"[llx.dim]Job: {job_id}  →  guaardvark jobs watch {job_id}[/llx.dim]")
            return
        output.print_success(f"Sound ready: {Path(str(path)).name}")
        if result.get("registration_error"):
            output.print_warning(result["registration_error"])
        if not str(path).startswith("http"):
            player = play_audio(path, no_play=no_play)
            if player:
                console.print(f"[llx.dim]Playing with {player}[/llx.dim]")
        console.print(f"[llx.dim]{path}[/llx.dim]")
    except LlxError as e:
        raise output.fail(e)


@audio_app.command("play")
def audio_play(
    path: str = typer.Argument(..., help="Local wav/mp3 path"),
):
    """Play a local audio file through the first available player."""
    player = play_audio(path)
    if player:
        output.print_success(f"Playing with {player}")
    else:
        output.print_error("No audio player found (ffplay, paplay, afplay, aplay, mpv)")
        raise typer.Exit(1)
