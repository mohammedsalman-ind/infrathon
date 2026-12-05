"""Run the ExitGuard demo from any terminal without activating a virtualenv."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from scripts import workflow


VENV = workflow.ROOT / ".venv"
VENV_PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def installed_version(program: str | None) -> str | None:
    if not program:
        return None
    result = subprocess.run([program, "--version"], capture_output=True, text=True, check=False, timeout=10)
    return result.stdout.strip() if result.returncode == 0 else None


def node_ready() -> tuple[bool, str]:
    version = installed_version(shutil.which("node")) or "missing"
    major = re.match(r"v?(\d+)", version)
    return bool(major and int(major[1]) >= 20), version


def setup() -> int:
    node_ok, node = node_ready()
    synapse = installed_version(workflow.synapse_command())
    print(f"Python {sys.version.split()[0]} · Node {node} · Synapse {synapse or 'missing'}", flush=True)
    if not VENV_PYTHON.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True, cwd=workflow.ROOT)
    subprocess.run([str(VENV_PYTHON), "-m", "pip", "install", "-r", "requirements.txt"], check=True, cwd=workflow.ROOT)
    env_file = workflow.ROOT / ".env"
    if not env_file.exists():
        shutil.copyfile(workflow.ROOT / ".env.example", env_file)
        print("Created .env. Configure your tool-calling model there.")
    if not node_ok:
        print("Install Node.js 20 or newer.")
    if not synapse:
        print("Install Synapse with npm install -g @2ndbrainlabs-ai/synapse-cli.")
    return 0 if node_ok and synapse else 1


def doctor() -> int:
    from systems.common import data_dir, database_path

    available = []

    def report(label: str, ok: bool, detail: str = "", *, required: bool = True) -> None:
        print(f"{'OK' if ok else 'CHECK':<6} {label}{' · ' + detail if detail else ''}")
        if required:
            available.append(ok)

    report("Python 3.11+", sys.version_info >= (3, 11), sys.version.split()[0])
    report("Project virtualenv", VENV_PYTHON.is_file(), str(VENV_PYTHON.relative_to(workflow.ROOT)))
    report("Node.js 20+", *node_ready())
    synapse = installed_version(workflow.synapse_command())
    report("Synapse CLI", bool(synapse), synapse or "npm install -g @2ndbrainlabs-ai/synapse-cli")
    for port, name in ((8000, "Agent"), (8001, "HRMS"), (8002, "IT Desk")):
        used = workflow.port_open(port)
        report(f"{name} localhost port {port}", not used, "in use" if used else "free", required=False)
    for key in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        present = bool((os.getenv(key) or "").strip())
        report(key, present, "configured" if present else "add to .env")
    for name in workflow.PROJECTS:
        report(f"{name.upper()} database", database_path(name).is_file(), str(database_path(name)))
        report(f"{name.upper()} generated MCP", workflow.server_path(name).is_file(), str(workflow.server_path(name)))
    report("Seed case index", (data_dir() / "seed_cases.json").is_file())
    return 0 if all(available) else 1


def seed() -> None:
    from systems.common import data_dir
    from systems.seed import seed_all

    seed_all()
    print(f"Seeded HRMS, IT Desk, and seed_cases.json in {data_dir()}.")


def reset() -> None:
    workflow.change_live_update(False, reset=True)
    seed()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create the virtualenv and install Python dependencies")
    commands.add_parser("doctor", help="check local dependencies, configuration and ports")
    commands.add_parser("seed", help="replace both databases with deterministic demo data")
    commands.add_parser("services", help="run HRMS and IT Desk with reload")
    build = commands.add_parser("build-mcp", help="generate both MCP servers with Synapse")
    build.add_argument("--discover", action="store_true", help="rescan both API surfaces")
    build.add_argument("--smoke", action="store_true", help="verify generated tools against the running services")
    commands.add_parser("agent", help="run the offboarding chat at http://127.0.0.1:8000")
    evaluation = commands.add_parser("eval", help="run the SQLite-oracle evaluation")
    evaluation.add_argument("--full", action="store_true", help="reset, exercise v1 and v2, and test approvals")
    live = commands.add_parser("live-update", help="apply or revert the access-grants API and MCP tool")
    live.add_argument("action", choices=("apply", "revert"))
    commands.add_parser("reset", help="revert the live update and reseed both databases")
    return parser.parse_args(argv)


def dispatch(args: argparse.Namespace) -> int:
    if args.command == "doctor":
        return doctor()
    if args.command == "seed":
        seed()
    elif args.command == "services":
        return workflow.serve()
    elif args.command == "build-mcp":
        workflow.build("hrms", discover=args.discover)
        live = workflow.START in workflow.IT_MAIN.read_bytes()
        workflow.build("itdesk", discover=args.discover or live, live=live)
        if args.smoke:
            import asyncio
            from scripts.smoke import smoke

            asyncio.run(smoke(live))
    elif args.command == "agent":
        import uvicorn

        uvicorn.run("agent.server:app", host="127.0.0.1", port=8000)
    elif args.command == "eval":
        from eval.run import run_evaluation

        return run_evaluation(full=args.full, reset=reset, apply_update=lambda: workflow.change_live_update(True))
    elif args.command == "live-update":
        workflow.change_live_update(args.action == "apply")
    elif args.command == "reset":
        reset()
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    args = parse_args(arguments)
    if sys.version_info < (3, 11):
        print("ExitGuard needs Python 3.11 or newer.", file=sys.stderr)
        return 1
    try:
        if args.command == "setup":
            return setup()
        if not VENV_PYTHON.is_file() and args.command != "doctor":
            raise RuntimeError("Run python exitguard.py setup to create the project virtualenv first.")
        if VENV_PYTHON.is_file() and Path(sys.prefix).resolve() != VENV.resolve():
            command = [str(VENV_PYTHON), str(workflow.ROOT / "exitguard.py"), *arguments]
            if os.name != "nt":
                os.execv(command[0], command)
            return subprocess.run(command, cwd=workflow.ROOT, check=False).returncode
        try:
            from dotenv import load_dotenv
        except ImportError:
            if args.command != "doctor":
                raise RuntimeError("Complete python exitguard.py setup to install the project dependencies.") from None
        else:
            load_dotenv(workflow.ROOT / ".env")
        return dispatch(args)
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"ExitGuard: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    raise SystemExit(main())
