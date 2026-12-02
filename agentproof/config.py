import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    database_url: str
    storage: Path
    token: str
    asr_python: str
    max_upload_bytes: int = 25 * 1024 * 1024
    max_duration: float = 180

    @classmethod
    def load(cls):
        url = os.environ.get("DATABASE_URL", "")
        token = os.environ.get("APP_TOKEN", "")
        if not url:
            raise ValueError("DATABASE_URL is required; see .env.example.")
        if len(token) < 24:
            raise ValueError("APP_TOKEN must contain at least 24 characters.")
        return cls(url, Path(os.environ.get("STORAGE_DIR", ROOT / "storage")).resolve(), token,
                   os.environ.get("ASR_PYTHON", os.sys.executable))
