"""Load DataGuardian settings from the process environment and optional .env file."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    groq_api_key: str | None
    groq_model: str | None
    hindsight_api_key: str | None
    hindsight_base_url: str | None
    hindsight_bank_id: str | None


def load_config() -> Settings:
    """Read the documented provider settings without initializing any SDK clients."""
    load_dotenv()
    return Settings(
        groq_api_key=os.getenv("GROQ_API_KEY") or None,
        groq_model=os.getenv("GROQ_MODEL") or None,
        hindsight_api_key=os.getenv("HINDSIGHT_API_KEY") or None,
        hindsight_base_url=os.getenv("HINDSIGHT_BASE_URL") or None,
        hindsight_bank_id=os.getenv("HINDSIGHT_BANK_ID") or None,
    )