"""Settings shared by the web server and the evaluation runner."""

from dataclasses import dataclass
from datetime import date
import os
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TODAY = "2026-12-05"


@dataclass(frozen=True)
class Backend:
    system: str
    url: str
    server_path: Path
    surface_path: Path


def _path(value: str) -> Path:
    return (ROOT / value).resolve()


@dataclass(frozen=True)
class Settings:
    today: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    backends: tuple[Backend, ...]
    logs_dir: Path = ROOT / "logs"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(ROOT / ".env")
        today = date.fromisoformat(os.getenv("DEMO_TODAY", DEFAULT_TODAY)).isoformat()
        return cls(
            today=today,
            llm_base_url=os.getenv("LLM_BASE_URL", "").strip(),
            llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
            llm_model=os.getenv("LLM_MODEL", "").strip(),
            backends=(
                Backend(
                    "hr", os.getenv("HRMS_URL", "http://127.0.0.1:8001").rstrip("/"),
                    _path(os.getenv("HRMS_SERVER_PATH", "mcp/generated/hrms.py")),
                    ROOT / "systems/hrms/.synapse/surface_cache.json",
                ),
                Backend(
                    "it", os.getenv("ITDESK_URL", "http://127.0.0.1:8002").rstrip("/"),
                    _path(os.getenv("ITDESK_SERVER_PATH", "mcp/generated/itdesk.py")),
                    ROOT / "systems/itdesk/.synapse/surface_cache.json",
                ),
            ),
        )

    def missing_llm_settings(self) -> list[str]:
        values = {
            "LLM_BASE_URL": self.llm_base_url,
            "LLM_API_KEY": self.llm_api_key,
            "LLM_MODEL": self.llm_model,
        }
        return [key for key, value in values.items() if not value]
