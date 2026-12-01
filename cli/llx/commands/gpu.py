"""GPU orchestrator — status and lock release."""

import typer

from llx import output
from llx.client import LlxError, get_client
from llx.global_opts import get_global_json, get_global_server

gpu_app = typer.Typer(help="GPU status and owner lock", no_args_is_help=True)


def _client(server):
    return get_client(server or get_global_server())


def _unwrap(data):
    return data.get("data", data) if isinstance(data, dict) else data


@gpu_app.command("status")
def gpu_status(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show GPU availability, VRAM, and current owner lock."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        data = _unwrap(_client(server).get("/api/gpu/status"))
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
            return
        if not isinstance(data, dict):
            output.print_json(data)
            return
        # The lock lives at /api/gpu/status; memory and load come from the metrics route.
        try:
            metrics = _client(server).get("/api/meta/metrics")
        except LlxError:
            metrics = {}
        used, total = metrics.get("gpu_mem_used_gb"), metrics.get("gpu_mem_total_gb")
        lock = data.get("lock_info") or {}
        pairs = {
            "Available": "yes" if data.get("available") else "no",
            "Owner": data.get("owner") or "none",
        }
        if isinstance(lock, dict) and lock.get("reason"):
            pairs["Lock reason"] = lock["reason"]
        if used is not None and total:
            pairs["VRAM"] = f"{used:.1f} of {total:.1f} GB ({used / total * 100:.0f}%)"
        if metrics.get("gpu_percent") is not None:
            pairs["Load"] = f"{metrics['gpu_percent']:.0f}%"
        if metrics.get("gpu_temp") is not None:
            pairs["Temperature"] = f"{metrics['gpu_temp']:.0f} °C"
        if "ollama_running" in data:
            pairs["Ollama"] = "running" if data["ollama_running"] else "stopped"
        output.print_kv(pairs, title="GPU")
    except LlxError as e:
        raise output.fail(e)


@gpu_app.command("release")
def gpu_release(
    force: bool = typer.Option(False, "--force", help="Force-release the lock"),
    restart_ollama: bool = typer.Option(False, "--restart-ollama", help="Restart Ollama after releasing the lock"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Release the GPU owner lock (Ollama / ComfyUI)."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    path = "/api/gpu/lock/force-release" if force else "/api/gpu/lock/release"
    try:
        data = _client(server).post(path, json={"restart_ollama": restart_ollama})
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": _unwrap(data)})
            return
        output.print_success(data.get("message", "GPU lock released"))
    except LlxError as e:
        raise output.fail(e)
