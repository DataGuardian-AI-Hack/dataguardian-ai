"""Opt-in live smoke checks for Groq JSON output and Hindsight Cloud memory."""

import json
import os
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv


DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
DEFAULT_HINDSIGHT_BASE_URL = "https://api.hindsight.ai"

_GROQ_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "purpose": {"type": "string"},
    },
    "required": ["ok", "purpose"],
    "additionalProperties": False,
}


def run_groq_json_check(client: Any, model: str) -> dict[str, Any]:
    """Request and validate a small JSON Schema-constrained response."""
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "Return only the requested JSON object. Set ok to true and "
                    "purpose to provider-smoke-test."
                ),
            },
            {"role": "user", "content": "Return the smoke-test confirmation."},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "provider_smoke_check",
                "strict": True,
                "schema": _GROQ_RESPONSE_SCHEMA,
            },
        },
        temperature=0,
    )
    try:
        content = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError) as error:
        raise RuntimeError("Groq returned no chat-completion message") from error
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Groq returned an empty JSON response")

    result = json.loads(content)
    if result.get("ok") is not True or result.get("purpose") != "provider-smoke-test":
        raise RuntimeError("Groq JSON response did not match the smoke-test values")
    return result


def run_hindsight_retain_recall_check(client: Any) -> str:
    """Create a fresh test bank, retain a unique marker, and recall that marker."""
    bank_id = f"dataguardian-smoke-{uuid4().hex}"
    marker = f"dg-memory-smoke-marker-{uuid4().hex}"
    client.create_bank(
        bank_id=bank_id,
        name=f"DataGuardian isolated smoke test {bank_id}",
    )
    client.retain(
        bank_id=bank_id,
        content=f"DataGuardian API smoke test marker: {marker}",
    )
    result = client.recall(
        bank_id=bank_id,
        query=f"What is the exact DataGuardian API smoke test marker {marker}?",
    )
    memories = getattr(result, "results", None)
    if not memories or not any(marker in getattr(item, "text", "") for item in memories):
        raise RuntimeError("Hindsight recall did not return the retained test marker")
    return bank_id


def main() -> int:
    """Run live checks if credentials are configured; never print credential values."""
    load_dotenv()
    groq_api_key = os.getenv("GROQ_API_KEY")
    hindsight_api_key = os.getenv("HINDSIGHT_API_KEY")
    missing = [
        name
        for name, value in (
            ("GROQ_API_KEY", groq_api_key),
            ("HINDSIGHT_API_KEY", hindsight_api_key),
        )
        if not value
    ]
    if missing:
        print(f"Missing required environment variables: {', '.join(missing)}")
        print("Set them in a local .env file. Credential values are never displayed.")
        return 2

    try:
        from groq import Groq
        from hindsight_client import Hindsight
    except ImportError:
        print("Install the optional SDKs with: python -m pip install groq hindsight-client")
        return 2

    model = os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL
    base_url = os.getenv("HINDSIGHT_BASE_URL") or DEFAULT_HINDSIGHT_BASE_URL
    hindsight_client = None
    try:
        groq_client = Groq(api_key=groq_api_key)
        run_groq_json_check(groq_client, model)
        print(f"Groq strict JSON check passed (model: {model}).")

        hindsight_client = Hindsight(base_url=base_url, api_key=hindsight_api_key)
        bank_id = run_hindsight_retain_recall_check(hindsight_client)
        print(f"Hindsight retain/recall check passed (isolated bank: {bank_id}).")
        print("The uniquely named test bank is left for inspection or manual cleanup.")
    except Exception as error:
        print(f"Live AI smoke check failed ({type(error).__name__}).")
        return 1
    finally:
        if hindsight_client is not None:
            try:
                hindsight_client.close()
            except Exception:
                print("Hindsight client cleanup failed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())