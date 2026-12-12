from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


load_dotenv()
_SESSION_AUTHOR_SALT = secrets.token_hex(32)


class ConfigurationError(RuntimeError):
    """Raised when required runtime configuration is missing."""


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    reddit_client_id: str
    reddit_client_secret: str
    reddit_user_agent: str
    database_path: Path
    author_hash_salt: str
    store_author_names: bool = False
    max_workers: int = 1

    @property
    def reddit_configured(self) -> bool:
        return bool(
            self.reddit_client_id
            and self.reddit_client_id.lower() != "replace-me"
            and self.reddit_client_secret
            and self.reddit_client_secret.lower() != "replace-me"
            and self.reddit_user_agent
            and "your_reddit_name" not in self.reddit_user_agent.lower()
        )

    @classmethod
    def from_env(cls, *, require_reddit: bool = True) -> "Settings":
        client_id = os.getenv("REDDIT_CLIENT_ID", "").strip()
        client_secret = os.getenv("REDDIT_CLIENT_SECRET", "").strip()
        user_agent = os.getenv("REDDIT_USER_AGENT", "").strip()
        database_path = Path(
            os.getenv("REDDIT_DATABASE_PATH", "data/reddit_collector.db")
        ).expanduser()
        max_workers = max(1, min(int(os.getenv("REDDIT_MAX_WORKERS", "1")), 4))
        author_salt = os.getenv("AUTHOR_HASH_SALT", "").strip()
        settings = cls(
            reddit_client_id=client_id,
            reddit_client_secret=client_secret,
            reddit_user_agent=user_agent,
            database_path=database_path,
            author_hash_salt=(
                author_salt if author_salt and author_salt != "replace-with-a-long-random-secret"
                else _SESSION_AUTHOR_SALT
            ),
            store_author_names=_as_bool(os.getenv("STORE_AUTHOR_NAMES")),
            max_workers=max_workers,
        )
        if require_reddit and not settings.reddit_configured:
            raise ConfigurationError(
                "请配置已获 Reddit 批准的 OAuth 凭据：REDDIT_CLIENT_ID、"
                "REDDIT_CLIENT_SECRET 和 REDDIT_USER_AGENT。"
            )
        return settings
