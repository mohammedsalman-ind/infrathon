"""Local process, Synapse, and live-update orchestration."""

import ast
import difflib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
PROJECTS = {name: ROOT / "systems" / name for name in ("hrms", "itdesk")}
PORTS = {"hrms": 8001, "itdesk": 8002}
ENDPOINTS = {
    "hrms": {
        "GET /employees": "list_employees",
        "GET /employees/{employee_id}": "get_employee",
        "GET /exits": "list_exits",
    },
    "itdesk": {
        "GET /assets": "list_assets",
        "GET /tickets": "list_tickets",
        "POST /tickets": "create_ticket",
    },
}
LIVE_ROUTE = "GET /access-grants"
MARKER = b"# <<LIVE_UPDATE_ROUTES>>"
START = b"# BEGIN EXITGUARD LIVE UPDATE"
END = b"# END EXITGUARD LIVE UPDATE"
IT_MAIN = PROJECTS["itdesk"] / "main.py"
SNIPPET = ROOT / "systems" / "live_snippets" / "access_grants_route.py.txt"


def service_url(name: str) -> str:
    return os.getenv(f"{name.upper()}_URL") or f"http://127.0.0.1:{PORTS[name]}"


def generated_path(name: str) -> Path:
    return ROOT / "mcp" / "generated" / f"{name}.py"


def server_path(name: str) -> Path:
    override = os.getenv(f"{name.upper()}_SERVER_PATH")
    return ROOT / override if override else generated_path(name)


def synapse_command() -> str | None:
    if os.name == "nt":
        return shutil.which("synapse.cmd") or shutil.which("synapse.exe")
    return shutil.which("synapse")


def port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.4)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def replace_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def expected_tools(project: str, live: bool = False) -> dict[str, str]:
    endpoints = ENDPOINTS[project].copy()
    if project == "itdesk" and live:
        endpoints[LIVE_ROUTE] = "list_access_grants"
    return endpoints


def build(project: str, *, discover: bool = False, live: bool = False) -> None:
    executable = synapse_command()
    if not executable:
        raise RuntimeError("Synapse CLI missing. Install it with npm install -g @2ndbrainlabs-ai/synapse-cli.")
    folder = PROJECTS[project]
    endpoints = expected_tools(project, live)
    output = folder / "synapse_auto_server.py"
    if output.exists():
        output.unlink()
    env = {**os.environ, "SYNAPSE_TELEMETRY": "0", "NO_COLOR": "1"}
    args = [executable, "build", "--local", "--auto"]
    provider = os.getenv("SYNAPSE_PROVIDER")
    if provider == "groq" and not env.get("GROQ_API_KEY") and env.get("LLM_API_KEY"):
        if urlsplit(env.get("LLM_BASE_URL", "")).hostname == "api.groq.com":
            env["GROQ_API_KEY"] = env["LLM_API_KEY"]
    if provider:
        if not provider.isascii() or not provider.isalpha():
            raise RuntimeError("SYNAPSE_PROVIDER must be a provider name, such as groq.")
        args.extend(["--provider", provider])
    if discover:
        args.append("--discover")
    args += ["--endpoints", ",".join(endpoints), "--base-url", f"http://127.0.0.1:{PORTS[project]}"]
    print(f"\n{project.upper()}  {folder.relative_to(ROOT)}", flush=True)
    print(subprocess.list2cmdline(["synapse", *args[1:]]), flush=True)
    result = subprocess.run(args, cwd=folder, env=env, check=False, timeout=120,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    output_text = result.stdout + result.stderr
    for key, secret in env.items():
        if key.endswith("_API_KEY") and secret:
            output_text = output_text.replace(secret, "[redacted]")
    if output_text.strip():
        print(output_text.rstrip(), flush=True)
    if result.returncode:
        raise RuntimeError(f"Synapse build failed for {project} (exit {result.returncode}). See its diagnostic above.")
    if not output.is_file():
        raise RuntimeError(f"Synapse exited successfully without creating {output.name} in {project}.")
    from scripts.postbuild_fix import prepare_generated

    try:
        prepared = prepare_generated(output.read_text(encoding="utf-8"), project, endpoints)
        ast.parse(prepared, filename=str(output))
        replace_file(generated_path(project), prepared.encode("utf-8"))
    except ValueError as error:
        raise RuntimeError(f"Synapse output for {project} failed contract validation: {error}") from error
    finally:
        output.unlink()
    for endpoint, tool in endpoints.items():
        print(f"  {endpoint:<33} {tool}")


def updated_source(source: bytes, enabled: bool) -> bytes:
    if source.count(MARKER) != 1:
        raise RuntimeError("IT Desk must contain exactly one live-update marker.")
    newline = b"\r\n" if b"\r\n" in source else b"\n"
    current = START in source or END in source
    if current:
        if source.count(START) != 1 or source.count(END) != 1:
            raise RuntimeError("IT Desk has an incomplete live-update block.")
        start = source.index(START)
        end = source.index(END) + len(END)
        if start < source.index(MARKER) or not source[end:].startswith(newline):
            raise RuntimeError("The live-update block has unexpected boundaries.")
        if enabled:
            return source
        return source[:start - len(newline) * 2] + source[end:]
    if not enabled:
        return source
    snippet = newline.join(SNIPPET.read_bytes().rstrip().splitlines())
    block = newline.join((MARKER, b"", START, snippet, END))
    return source.replace(MARKER, block, 1)


def openapi_paths(name: str) -> set[str] | None:
    try:
        with urlopen(f"{service_url(name).rstrip('/')}/openapi.json", timeout=1.5) as response:
            return set(json.load(response)["paths"])
    except (URLError, OSError, ValueError, KeyError):
        return None


def wait_for_route(enabled: bool, timeout: float = 16.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        paths = openapi_paths("itdesk")
        if paths is not None and (("/access-grants" in paths) == enabled):
            return
        time.sleep(0.25)
    state = "publish" if enabled else "remove"
    raise RuntimeError(f"IT Desk did not {state} /access-grants after reload.")


def generated_has_live_route() -> bool:
    path = generated_path("itdesk")
    return path.exists() and "/access-grants" in path.read_text(encoding="utf-8")


def change_live_update(enabled: bool, *, reset: bool = False) -> None:
    started = time.monotonic()
    previous = IT_MAIN.read_bytes()
    revised = updated_source(previous, enabled)
    running = openapi_paths("itdesk") is not None
    if enabled and not running:
        raise RuntimeError("Start the two services before applying the live update.")
    if reset and previous == revised and not generated_has_live_route():
        if running:
            wait_for_route(False)
        return

    old_count = len(expected_tools("itdesk", generated_has_live_route()))
    cache = PROJECTS["itdesk"] / ".synapse" / "surface_cache.json"
    previous_cache = cache.read_bytes() if cache.is_file() else None
    if previous != revised:
        diff = difflib.unified_diff(
            previous.decode("utf-8").splitlines(), revised.decode("utf-8").splitlines(),
            fromfile="a/systems/itdesk/main.py", tofile="b/systems/itdesk/main.py", lineterm="",
        )
        print("\n".join(diff), flush=True)
        replace_file(IT_MAIN, revised)
    try:
        if running:
            wait_for_route(enabled)
        build("itdesk", discover=True, live=enabled)
    except (Exception, KeyboardInterrupt):
        if previous != revised:
            replace_file(IT_MAIN, previous)
        if previous_cache is None:
            cache.unlink(missing_ok=True)
        else:
            replace_file(cache, previous_cache)
        raise
    new_count = len(expected_tools("itdesk", enabled))
    print(f"IT tools: {old_count} -> {new_count} in {time.monotonic() - started:.2f}s", flush=True)


def _print_output(label: str, stream) -> None:
    with stream:
        for line in stream:
            print(f"[{label}] {line.rstrip()}", flush=True)


def _stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(process.pid, signal.SIGINT)
        process.wait(timeout=7)
    except (OSError, subprocess.TimeoutExpired):
        if os.name == "nt" and shutil.which("taskkill"):
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
        elif os.name != "nt":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            process.kill()
        process.wait(timeout=5)


def serve() -> int:
    from systems.common import database_path

    for name, port in PORTS.items():
        if not database_path(name).is_file():
            raise RuntimeError("Seed both SQLite databases with python exitguard.py seed first.")
        if port_open(port):
            raise RuntimeError(f"Port {port} is already in use.")
    launcher = "scripts.uvicorn_reload" if os.name == "nt" else "uvicorn"
    processes = []
    try:
        for name, port in PORTS.items():
            process = subprocess.Popen(
                [sys.executable, "-m", launcher, f"systems.{name}.main:app", "--reload",
                 "--reload-dir", str(PROJECTS[name]), "--reload-exclude", "synapse_auto_server*.py",
                 "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"},
                start_new_session=os.name != "nt",
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
            processes.append(process)
            threading.Thread(target=_print_output, args=(name.upper(), process.stdout), daemon=True).start()
        while all(process.poll() is None for process in processes):
            time.sleep(0.25)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            _stop_process(process)
