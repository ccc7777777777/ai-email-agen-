from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any

from .security import clean_email_text, safe_header


class ProviderError(RuntimeError):
    pass


def request_json(url: str, token: str, method: str = "GET",
                 payload: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read(8_000_000)
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        detail = error.read(2000).decode("utf-8", "replace")
        raise ProviderError(f"Email provider returned HTTP {error.code}: {detail}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise ProviderError(f"Could not reach email provider: {error}") from error


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _gmail_body(payload: dict[str, Any]) -> str:
    plain = []
    html_bodies = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime in ("text/plain", "text/html"):
            text = _b64url_decode(data).decode("utf-8", "replace")
            (plain if mime == "text/plain" else html_bodies).append(text)
        for child in part.get("parts", []):
            walk(child)

    walk(payload)
    return clean_email_text("\n".join(plain or html_bodies))


def gmail_message(token: str, message_id: str) -> dict[str, Any]:
    url = "https://gmail.googleapis.com/gmail/v1/users/me/messages/" + urllib.parse.quote(message_id)
    raw = request_json(url + "?format=full", token)
    headers = {h["name"].lower(): h["value"] for h in raw.get("payload", {}).get("headers", [])}
    labels = raw.get("labelIds", [])
    received_at = raw.get("internalDate", "")
    if str(received_at).isdigit():
        received_at = datetime.fromtimestamp(int(received_at) / 1000, timezone.utc).isoformat()
    return {
        "id": raw["id"], "thread_id": raw.get("threadId", ""),
        "sender": headers.get("from", ""), "to_line": headers.get("to", ""),
        "subject": headers.get("subject", "(no subject)"),
        "body": _gmail_body(raw.get("payload", {})),
        "received_at": received_at,
        "unread": "UNREAD" in labels, "important": "IMPORTANT" in labels,
        "labels": labels, "etag": raw.get("historyId", "") + ":" + raw.get("internalDate", ""),
        "message_id_header": headers.get("message-id", ""),
        "references_header": headers.get("references", ""),
    }


class Gmail:
    base = "https://gmail.googleapis.com/gmail/v1/users/me"

    def profile(self, token: str) -> dict[str, Any]:
        return request_json(self.base + "/profile", token)

    def sync(self, token: str, cursor: str) -> tuple[list[dict[str, Any]], str, list[str]]:
        changed: set[str] = set()
        deleted: list[str] = []
        if cursor:
            try:
                history_query = urllib.parse.urlencode({
                    "startHistoryId": cursor,
                    "historyTypes": ["messageAdded", "messageDeleted", "labelAdded", "labelRemoved"],
                }, doseq=True)
                page = request_json(self.base + "/history?" + history_query, token)
                while True:
                    for entry in page.get("history", []):
                        for item in entry.get("messagesDeleted", []):
                            deleted.append(item.get("message", item)["id"])
                        for key in ("messagesAdded", "labelsAdded", "labelsRemoved"):
                            for item in entry.get(key, []):
                                msg = item.get("message", item)
                                changed.add(msg["id"])
                    if not page.get("nextPageToken"):
                        break
                    query = history_query + "&pageToken=" + urllib.parse.quote(page["nextPageToken"])
                    page = request_json(self.base + "/history?" + query, token)
                latest = page.get("historyId", cursor)
                messages = []
                for message_id in changed:
                    try:
                        message = gmail_message(token, message_id)
                        if "INBOX" in message["labels"]:
                            messages.append(message)
                        else:
                            deleted.append(message_id)
                    except ProviderError as error:
                        if "HTTP 404" in str(error):
                            deleted.append(message_id)
                        else:
                            raise
                return messages, latest, deleted
            except ProviderError as error:
                if "HTTP 404" not in str(error):
                    raise
        latest = self.profile(token).get("historyId", "")
        page_token = ""
        messages = []
        for _ in range(1):
            query = urllib.parse.urlencode({"labelIds": "INBOX", "maxResults": 25,
                                            **({"pageToken": page_token} if page_token else {})})
            page = request_json(self.base + "/messages?" + query, token)
            messages.extend(gmail_message(token, item["id"]) for item in page.get("messages", []))
            page_token = page.get("nextPageToken", "")
            if not page_token:
                break
        return messages, latest, deleted

    def thread(self, token: str, thread_id: str) -> list[dict[str, Any]]:
        encoded = urllib.parse.quote(thread_id, safe="")
        thread = request_json(self.base + "/threads/" + encoded + "?format=full", token)
        messages = thread.get("messages", [])[-6:]
        return [gmail_message(token, item["id"]) for item in messages]

    def send_reply(self, token: str, original: dict[str, Any], reply: str) -> None:
        mail = EmailMessage()
        recipient = parseaddr(original["sender"])[1]
        if not recipient or "\r" in recipient or "\n" in recipient:
            raise ProviderError("The sender address is invalid; refusing to send.")
        mail["To"] = recipient
        subject = safe_header(original.get("subject", "(no subject)"))
        mail["Subject"] = subject if subject.lower().startswith("re:") else "Re: " + subject
        message_id = safe_header(original.get("message_id_header", ""))
        references = safe_header(original.get("references_header", ""))
        if message_id:
            mail["In-Reply-To"] = message_id
            mail["References"] = (references + " " + message_id).strip()
        mail.set_content(reply)
        raw = base64.urlsafe_b64encode(mail.as_bytes()).decode().rstrip("=")
        request_json(self.base + "/messages/send", token, "POST",
                     {"raw": raw, "threadId": original["thread_id"]})


class Outlook:
    base = "https://graph.microsoft.com/v1.0"

    def profile(self, token: str) -> dict[str, Any]:
        return request_json(self.base + "/me?$select=id,displayName,mail,userPrincipalName", token)

    def sync(self, token: str, cursor: str) -> tuple[list[dict[str, Any]], str, list[str]]:
        url = cursor or (
            self.base + "/me/mailFolders/inbox/messages/delta?$select=id,conversationId,from,toRecipients,"
            "subject,body,receivedDateTime,isRead,importance,lastModifiedDateTime,internetMessageId"
        )
        messages: list[dict[str, Any]] = []
        deleted: list[str] = []
        next_cursor = ""
        while url:
            parts = urllib.parse.urlsplit(url)
            if (parts.scheme != "https" or parts.hostname != "graph.microsoft.com"
                    or parts.port not in (None, 443) or parts.username or parts.password):
                raise ProviderError("Refusing an unexpected Microsoft Graph continuation URL.")
            page = request_json(url, token)
            for item in page.get("value", []):
                if "@removed" in item:
                    deleted.append(item["id"])
                    continue
                sender = item.get("from", {}).get("emailAddress", {})
                to = item.get("toRecipients", [])
                body = item.get("body", {}).get("content", "")
                messages.append({
                    "id": item["id"], "thread_id": item.get("conversationId", ""),
                    "sender": f"{sender.get('name', '')} <{sender.get('address', '')}>",
                    "to_line": ", ".join(t.get("emailAddress", {}).get("address", "") for t in to),
                    "subject": item.get("subject") or "(no subject)",
                    "body": clean_email_text(body),
                    "received_at": item.get("receivedDateTime", ""),
                    "unread": not item.get("isRead", True),
                    "important": item.get("importance") == "high",
                    "labels": [], "etag": item.get("lastModifiedDateTime", ""),
                    "message_id_header": item.get("internetMessageId", ""),
                })
            url = page.get("@odata.nextLink", "")
            next_cursor = page.get("@odata.deltaLink", next_cursor)
        return messages, next_cursor or cursor, deleted

    def thread(self, token: str, conversation_id: str) -> list[dict[str, Any]]:
        escaped_id = conversation_id.replace("'", "''")
        query = urllib.parse.urlencode({"$filter": f"conversationId eq '{escaped_id}'",
                                        "$select": "id,from,toRecipients,subject,body,receivedDateTime",
                                        "$top": "6"})
        page = request_json(self.base + "/me/messages?" + query, token)
        result = []
        for item in page.get("value", []):
            sender = item.get("from", {}).get("emailAddress", {})
            result.append({
                "sender": f"{sender.get('name', '')} <{sender.get('address', '')}>",
                "subject": item.get("subject", ""),
                "body": clean_email_text(item.get("body", {}).get("content", ""), 4000),
                "received_at": item.get("receivedDateTime", ""),
            })
        return result

    def send_reply(self, token: str, original: dict[str, Any], reply: str) -> None:
        url = self.base + "/me/messages/" + urllib.parse.quote(original["id"], safe="") + "/reply"
        request_json(url, token, "POST", {"comment": reply})
