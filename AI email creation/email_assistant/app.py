from __future__ import annotations

import argparse
import html
import json
import logging
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .ai import AIError, Ollama, content_key
from .auth import AuthError, OAuth
from .providers import Gmail, Outlook, ProviderError
from .rules import classify
from .storage import Store, data_directory
from .oauth_config import GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, OUTLOOK_CLIENT_ID

APP_ROOT = Path(__file__).parent
SERVICE_NAME = "LocalEmailAssistant"


def _read_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        config = {}
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Cannot read app settings at {path}: {error}") from error
    gmail = config.setdefault("gmail", {})
    outlook = config.setdefault("outlook", {})
    if GMAIL_CLIENT_ID:
        gmail["client_id"] = GMAIL_CLIENT_ID
    else:
        gmail.setdefault("client_id", "")
    if GMAIL_CLIENT_SECRET:
        gmail["client_secret"] = GMAIL_CLIENT_SECRET
    if OUTLOOK_CLIENT_ID:
        outlook["client_id"] = OUTLOOK_CLIENT_ID
    else:
        outlook.setdefault("client_id", "")
    config.setdefault("ollama", {}).setdefault("model", "qwen2.5:3b")
    config.setdefault("ollama", {}).setdefault("endpoint", "http://127.0.0.1:11434")
    return config


def _write_config(path: Path, config: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(config, indent=2), encoding="utf-8")
    if os.name != "nt":
        os.chmod(temporary, 0o600)
    temporary.replace(path)


class EmailAssistant:
    def __init__(self, store: Store | None = None, config_path: Path | None = None):
        self.store = store or Store()
        self.config_path = config_path or data_directory() / "settings.json"
        self.config = _read_config(self.config_path)
        self.oauth = OAuth(self.config)
        self.lock = threading.RLock()
        self.app_token = secrets.token_urlsafe(32)
        self.keyring = None
        try:
            import keyring
            self.keyring = keyring
        except ImportError:
            logging.warning("keyring dependency is not installed; account connection is disabled.")

    def save_config(self, value: dict[str, Any]) -> None:
        updated = {
            "gmail": {"client_id": GMAIL_CLIENT_ID or self.config["gmail"].get("client_id", "")},
            "outlook": {"client_id": OUTLOOK_CLIENT_ID or self.config["outlook"].get("client_id", "")},
            "ollama": {
                "model": str(value.get("model", "qwen2.5:3b")).strip()[:100] or "qwen2.5:3b",
                "endpoint": "http://127.0.0.1:11434",
            },
        }
        _write_config(self.config_path, updated)
        if GMAIL_CLIENT_SECRET:
            updated["gmail"]["client_secret"] = GMAIL_CLIENT_SECRET
        self.config = updated
        self.oauth = OAuth(self.config)

    def _credential(self, account: dict[str, Any]) -> dict[str, Any]:
        if not self.keyring:
            raise RuntimeError("Install the app dependencies to enable the operating-system credential store.")
        stored = self.keyring.get_password(SERVICE_NAME, account["token_key"])
        if not stored:
            raise RuntimeError("This account's secure token is unavailable. Remove and reconnect it.")
        token = json.loads(stored)
        if token.get("expires_at", 0) <= time.time() + 60:
            if not token.get("refresh_token"):
                raise RuntimeError("The session expired. Remove and reconnect this account.")
            refreshed = self.oauth.refresh(account["provider"], token["refresh_token"])
            token.update(refreshed)
            token["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
            self.keyring.set_password(SERVICE_NAME, account["token_key"], json.dumps(token))
        return token

    def connect_start(self, provider: str, redirect_uri: str) -> str:
        return self.oauth.begin(provider, redirect_uri)

    def connect_finish(self, state: str, code: str) -> str:
        provider, token = self.oauth.finish(state, code)
        client = Gmail() if provider == "gmail" else Outlook()
        profile = client.profile(token["access_token"])
        email = (profile.get("email") or profile.get("emailAddress")) if provider == "gmail" else (
            profile.get("mail") or profile.get("userPrincipalName")
        )
        if not email:
            raise AuthError("The provider did not return an email address for this account.")
        if not token.get("refresh_token"):
            raise AuthError("No refresh token was returned. Revoke app access and connect again.")
        account_id = secrets.token_urlsafe(16)
        token_key = secrets.token_urlsafe(24)
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
        if not self.keyring:
            raise AuthError("Install dependencies first; no secure credential store is available.")
        self.keyring.set_password(SERVICE_NAME, token_key, json.dumps(token))
        try:
            self.store.add_account(account_id, provider, email, token_key)
        except Exception:
            self.keyring.delete_password(SERVICE_NAME, token_key)
            raise
        return email

    def remove_account(self, account_id: str) -> None:
        account = self.store.get_account(account_id)
        if account:
            if self.keyring:
                try:
                    self.keyring.delete_password(SERVICE_NAME, account["token_key"])
                except self.keyring.errors.PasswordDeleteError:
                    pass
            self.store.remove_account(account_id)

    def sync(self, account_id: str) -> int:
        account = self.store.get_account(account_id)
        if not account:
            raise RuntimeError("Account not found.")
        token = self._credential(account)
        provider = Gmail() if account["provider"] == "gmail" else Outlook()
        messages, cursor, deleted = provider.sync(token["access_token"], account["sync_cursor"])
        self.store.upsert_messages(account_id, messages)
        for message_id in deleted:
            self.store.delete_message(account_id, message_id)
        self.store.save_cursor(account_id, cursor, time.time())
        return len(messages)

    def thread(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        account = self.store.get_account(message["account_id"])
        if not account:
            raise RuntimeError("Account not found.")
        token = self._credential(account)
        client = Gmail() if account["provider"] == "gmail" else Outlook()
        return client.thread(token["access_token"], message["thread_id"])

    def analyze(self, message: dict[str, Any]) -> dict[str, Any]:
        key = content_key(message)
        analysis_cache = message.get("analysis") or {}
        cache_is_current = message.get("analysis_key") == key
        if cache_is_current and isinstance(analysis_cache.get("summary"), str):
            return message["analysis"]
        rule_result = classify(message)
        thread = self.thread(message)
        ai = Ollama(self.store, self.config["ollama"]["model"])
        analysis = ai.analyze(message, thread)
        analysis["priority"] = max(
            (analysis.get("priority", "low"), rule_result["priority"]),
            key=("low", "medium", "high").index,
        )
        analysis["actions"] = list(dict.fromkeys(rule_result["actions"] + analysis["actions"]))[:5]
        analysis["deadline"] = analysis.get("deadline") or rule_result["deadline"]
        analysis["rule_flags"] = rule_result
        if cache_is_current and analysis_cache.get("reply"):
            analysis["reply"] = analysis_cache["reply"]
        self.store.set_analysis(message["account_id"], message["id"], analysis, key)
        return analysis

    def draft_reply(self, message: dict[str, Any]) -> str:
        key = content_key(message)
        analysis = message.get("analysis") or {}
        if message.get("analysis_key") == key and analysis.get("reply"):
            return analysis["reply"]
        ai = Ollama(self.store, self.config["ollama"]["model"])
        reply = ai.reply(message, self.thread(message))
        analysis["reply"] = reply
        self.store.set_analysis(message["account_id"], message["id"], analysis, key)
        return reply

    def send_reply(self, message: dict[str, Any], reply: str) -> None:
        if len(reply.strip()) == 0 or len(reply) > 6000:
            raise ValueError("Reply must contain 1-6,000 characters.")
        account = self.store.get_account(message["account_id"])
        if not account:
            raise RuntimeError("Account not found.")
        token = self._credential(account)
        client = Gmail() if account["provider"] == "gmail" else Outlook()
        client.send_reply(token["access_token"], message, reply.strip())


class Handler(BaseHTTPRequestHandler):
    server: "AppServer"

    def log_message(self, fmt: str, *args: Any) -> None:
        logging.info("%s - %s", self.address_string(), fmt % args)

    def _headers(self, status: int = 200, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
                         "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                         "base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()

    def _json(self, data: Any, status: int = 200) -> None:
        self._headers(status)
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode())

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise ValueError("Request body is too large.")
        return json.loads(self.rfile.read(length) or b"{}")

    def _authorize_local_post(self) -> bool:
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        allowed_origin = f"http://{host}"
        if origin and origin != allowed_origin:
            self._json({"error": "Cross-origin requests are not allowed."}, 403)
            return False
        if not secrets.compare_digest(self.headers.get("X-App-Token", ""),
                                      self.server.assistant.app_token):
            self._json({"error": "Request authorization failed; reload the app."}, 403)
            return False
        return True

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if path == "/":
            if any(key in query for key in ("state", "code", "error")):
                self._oauth_callback()
                return
            content = (APP_ROOT / "static" / "index.html").read_text(encoding="utf-8")
            content = content.replace("__APP_TOKEN__", self.server.assistant.app_token)
            self._headers(200, "text/html; charset=utf-8")
            self.wfile.write(content.encode())
            return
        if path == "/oauth/callback":
            self._oauth_callback()
            return
        if path == "/api/accounts":
            accounts = self.server.assistant.store.account_list()
            self._json({"accounts": accounts})
            return
        if path == "/api/messages":
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            account_id = query.get("account", [""])[0] or None
            messages = self.server.assistant.store.get_messages(account_id)
            for message in messages:
                message["rule_flags"] = classify(message)
            self._json({"messages": messages})
            return
        if path == "/api/config":
            config = self.server.assistant.config
            self._json({
                "model": config["ollama"].get("model", "qwen2.5:3b"),
                "metrics": self.server.assistant.store.metrics(),
            })
            return
        if path == "/api/health":
            self._json({"status": "ok", "version": "1.0"})
            return
        self._json({"error": "Not found."}, 404)

    def _oauth_callback(self) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        connected = False
        try:
            if query.get("error"):
                raise AuthError(query.get("error_description", query["error"])[0])
            email = self.server.assistant.connect_finish(
                query.get("state", [""])[0], query.get("code", [""])[0]
            )
            connected = True
            result = f"Account connected: {html.escape(email)}. You can close this tab."
        except (AuthError, ProviderError, RuntimeError, ValueError) as error:
            result = "Could not connect account: " + html.escape(str(error))
        self._headers(200, "text/html; charset=utf-8")
        self.wfile.write(
            ("<!doctype html><meta charset=utf-8><title>Email Assistant</title>"
             "<main style='font:16px system-ui;margin:3rem'>" + result +
             f"<p><a href='http://127.0.0.1:{self.server.server_port}/'>Return to the app</a></p></main>"
             + (f"<script>if(window.opener){{window.opener.postMessage({{connected:true}},"
                f"'http://127.0.0.1:{self.server.server_port}');window.close()}}</script>"
                if connected else "")).encode()
        )

    def do_POST(self) -> None:
        if not self._authorize_local_post():
            return
        path = urllib.parse.urlsplit(self.path).path
        try:
            data = self._body()
            assistant = self.server.assistant
            if path == "/api/config":
                assistant.save_config(data)
                self._json({"saved": True})
            elif path == "/api/connect":
                provider = str(data.get("provider", ""))
                if provider == "outlook":
                    redirect_uri = f"http://localhost:{self.server.server_port}"
                else:
                    redirect_uri = f"http://127.0.0.1:{self.server.server_port}/oauth/callback"
                url = assistant.connect_start(provider, redirect_uri)
                self._json({"url": url})
            elif path == "/api/sync":
                account_id = str(data.get("account_id", ""))
                self._json({"count": assistant.sync(account_id)})
            elif path == "/api/remove-account":
                assistant.remove_account(str(data.get("account_id", "")))
                self._json({"removed": True})
            elif path in ("/api/analyze", "/api/reply", "/api/send"):
                account_id = str(data.get("account_id", ""))
                message_id = str(data.get("message_id", ""))
                message = assistant.store.get_message(account_id, message_id)
                if not message:
                    raise ValueError("Email not found; synchronize the inbox and try again.")
                if path == "/api/analyze":
                    self._json({"analysis": assistant.analyze(message)})
                elif path == "/api/reply":
                    self._json({"reply": assistant.draft_reply(message)})
                else:
                    if data.get("confirm") is not True:
                        raise ValueError("Explicit send confirmation is required.")
                    assistant.send_reply(message, str(data.get("reply", "")))
                    self._json({"sent": True})
            else:
                self._json({"error": "Not found."}, 404)
        except (ValueError, json.JSONDecodeError) as error:
            self._json({"error": str(error)}, 400)
        except (ProviderError, AIError, AuthError, RuntimeError, OSError) as error:
            logging.warning("Request failed: %s", error)
            self._json({"error": str(error)}, 502)
        except Exception:
            logging.exception("Unexpected request failure")
            self._json({"error": "An unexpected error occurred. Check the local app log."}, 500)


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], assistant: EmailAssistant):
        self.assistant = assistant
        super().__init__(address, Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local AI email assistant.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    assistant = EmailAssistant()
    server = AppServer(("127.0.0.1", args.port), assistant)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Local Email Assistant is running at {url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        server.server_close()
        assistant.store.close()


if __name__ == "__main__":
    main()
