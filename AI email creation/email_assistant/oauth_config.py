import os
import json
from pathlib import Path


def _google_desktop_client() -> tuple[str, str]:
    configured = os.environ.get("LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_FILE", "").strip()
    if not configured:
        return "", ""
    try:
        data = json.loads(Path(configured).expanduser().read_text(encoding="utf-8"))
        installed = data.get("installed", {})
        client_id = installed.get("client_id", "")
        client_secret = installed.get("client_secret", "")
        return (
            str(client_id).strip() if isinstance(client_id, str) else "",
            str(client_secret).strip() if isinstance(client_secret, str) else "",
        )
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return "", ""


def _configured_id(environment_name: str, key: str) -> str:
    environment_value = os.environ.get(environment_name, "").strip()
    if environment_value:
        return environment_value
    path = Path(__file__).with_name("oauth_config.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        value = data.get(key, "")
        return str(value).strip() if isinstance(value, str) else ""
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return ""


_DESKTOP_GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET = _google_desktop_client()
GMAIL_CLIENT_ID = _configured_id(
    "LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_ID",
    "gmail_client_id",
) or _DESKTOP_GMAIL_CLIENT_ID
OUTLOOK_CLIENT_ID = _configured_id(
    "LOCAL_EMAIL_ASSISTANT_OUTLOOK_CLIENT_ID",
    "outlook_client_id",
)
