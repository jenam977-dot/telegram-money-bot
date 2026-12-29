from __future__ import annotations

import os
from dataclasses import dataclass, field


def _ids(raw: str) -> set[int]:
    out: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                out.add(int(part))
            except ValueError:
                pass
    return out


@dataclass
class Config:
    # Secrets come ONLY from the environment. Never hard-code a token.
    bot_token: str = ""
    db_path: str = "bot.db"
    admin_ids: set[int] = field(default_factory=set)

    # Optional AI gateway (OpenAI-compatible). Empty URL = AI disabled.
    ai_gateway_url: str = ""          # e.g. https://llm.example.cv/v1
    ai_gateway_key: str = ""
    ai_model: str = "auto"

    # Premium: one-time 30 days, NO auto-renew. Invoice sending is
    # gated by ENABLE_STARS_INVOICE=1 in the environment.
    enable_stars_invoice: bool = False
    premium_stars: int = 100          # Telegram Stars per 30 days
    premium_days: int = 30
    premium_label: str = "Premium (30 days)"

    # Free-plan limits
    free_link_limit: int = 20
    free_reminder_limit: int = 5
    free_ai_per_day: int = 5

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
            db_path=os.environ.get("BOT_DB_PATH", "bot.db"),
            admin_ids=_ids(os.environ.get("BOT_ADMIN_IDS", "")),
            ai_gateway_url=os.environ.get("AI_GATEWAY_URL", "").strip().rstrip("/"),
            ai_gateway_key=os.environ.get("AI_GATEWAY_KEY", "").strip(),
            ai_model=os.environ.get("AI_MODEL", "auto").strip() or "auto",
            enable_stars_invoice=os.environ.get("ENABLE_STARS_INVOICE", "0") == "1",
            premium_stars=int(os.environ.get("PREMIUM_STARS", "100")),
        )
