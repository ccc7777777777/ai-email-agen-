from __future__ import annotations

import base64
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from email import policy
from email.parser import BytesParser
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from email_assistant.app import AppServer, EmailAssistant
from email_assistant.ai import content_key
from email_assistant.auth import AuthError, OAuth
from email_assistant.providers import Gmail, Outlook, ProviderError
from email_assistant.rules import classify
from email_assistant.security import clean_email_text
from email_assistant.storage import Store


class SecurityAndRulesTests(unittest.TestCase):
    def test_email_cleanup_removes_markup_signatures_and_quoted_replies(self):
        source = "<p>Please send the report by Friday.</p><script>steal()</script>\n"
        source += "-- \nCompany signature\nOn Monday, A wrote:\nold reply"
        cleaned = clean_email_text(source)
        self.assertIn("Please send the report by Friday.", cleaned)
        self.assertNotIn("steal()", cleaned)
        self.assertNotIn("Company signature", cleaned)
        self.assertNotIn("old reply", cleaned)

    def test_rules_identify_priority_action_and_deadline(self):
        result = classify({
            "subject": "Action required: review",
            "body": "Please review the proposal by Friday.",
            "unread": True, "important": False,
        })
        self.assertTrue(result["actionable"])
        self.assertEqual(result["priority"], "high")
        self.assertEqual(result["deadline"], "Friday")

    def test_rules_do_not_require_ai(self):
        result = classify({"subject": "Hello", "body": "Just saying hi", "unread": False})
        self.assertEqual(result["priority"], "low")
        self.assertFalse(result["actionable"])


class OAuthTests(unittest.TestCase):
    def test_distribution_client_id_overrides_empty_saved_value(self):
        from email_assistant import app
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({"gmail": {"client_id": ""}}))
            with patch.object(app, "GMAIL_CLIENT_ID", "configured-client"):
                config = app._read_config(path)
            self.assertEqual(config["gmail"]["client_id"], "configured-client")

    def test_missing_public_client_id_is_distribution_configuration_error(self):
        auth = OAuth({
            "gmail": {"client_id": ""},
            "outlook": {"client_id": ""},
        })
        with self.assertRaisesRegex(AuthError, "developer"):
            auth.begin("gmail", "http://127.0.0.1:8765/oauth/callback")

    def test_pkce_state_and_token_exchange(self):
        auth = OAuth({"gmail": {"client_id": "test-client"}})
        url = auth.begin("gmail", "http://127.0.0.1:8765/oauth/callback")
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["code_challenge_method"], ["S256"])
        state = params["state"][0]
        with patch("email_assistant.auth._post_form",
                   return_value={"access_token": "access", "refresh_token": "refresh"}):
            provider, token = auth.finish(state, "auth-code")
        self.assertEqual(provider, "gmail")
        self.assertEqual(token["access_token"], "access")

    def test_oauth_state_cannot_be_reused(self):
        auth = OAuth({"gmail": {"client_id": "test-client"}})
        params = parse_qs(urlsplit(auth.begin("gmail", "http://localhost/cb")).query)
        state = params["state"][0]
        with patch("email_assistant.auth._post_form",
                   return_value={"access_token": "access", "refresh_token": "refresh"}):
            auth.finish(state, "auth-code")
            with self.assertRaises(AuthError):
                auth.finish(state, "auth-code")

    def test_outlook_authorization_uses_registered_loopback_origin(self):
        auth = OAuth({"outlook": {"client_id": "test-client"}})
        url = auth.begin("outlook", "http://localhost:8765")
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["redirect_uri"], ["http://localhost:8765"])
        self.assertIn("Mail.Send", params["scope"][0])

    def test_connected_account_token_is_kept_out_of_sqlite(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "mail.sqlite3")
            assistant = EmailAssistant(store, Path(temp) / "settings.json")
            credentials = {}
            class FakeKeyring:
                def set_password(self, service, key, value):
                    credentials[key] = json.loads(value)
                def get_password(self, service, key):
                    return json.dumps(credentials[key])
            assistant.keyring = FakeKeyring()
            assistant.oauth.finish = lambda state, code: ("gmail", {
                "access_token": "access-secret", "refresh_token": "refresh-secret",
                "expires_in": 3600,
            })
            with patch("email_assistant.app.Gmail.profile",
                       return_value={"emailAddress": "me@example.com"}):
                email = assistant.connect_finish("state", "code")
            self.assertEqual(email, "me@example.com")
            self.assertEqual(len(credentials), 1)
            self.assertEqual(store.account_list()[0]["email"], email)
            self.assertNotIn(b"refresh-secret", (Path(temp) / "mail.sqlite3").read_bytes())
            store.close()


class GmailSyncTests(unittest.TestCase):
    @staticmethod
    def _raw(message_id: str, labels: list[str], subject: str = "Hello") -> dict:
        body = base64.urlsafe_b64encode(b"Please review this.").decode().rstrip("=")
        return {
            "id": message_id, "threadId": "thread-1", "historyId": "h2",
            "internalDate": "1700000000000", "labelIds": labels,
            "payload": {
                "headers": [
                    {"name": "From", "value": "A Person <a@example.com>"},
                    {"name": "To", "value": "me@example.com"},
                    {"name": "Subject", "value": subject},
                ],
                "mimeType": "text/plain", "body": {"data": body},
            },
        }

    def test_initial_inbox_and_incremental_history_sync(self):
        requests = []

        def fake_request(url, token, method="GET", payload=None):
            requests.append(url)
            if "/messages?" in url:
                return {"messages": [{"id": "m1"}]}
            if "/messages/m1?" in url:
                return self._raw("m1", ["INBOX", "UNREAD"])
            if "/profile" in url:
                return {"historyId": "h1"}
            if "/history?" in url:
                return {"historyId": "h2", "history": [{"messagesAdded": [
                    {"message": {"id": "m2"}}
                ]}]}
            if "/messages/m2?" in url:
                return self._raw("m2", ["INBOX"], "Updated subject")
            self.fail(f"Unexpected provider request: {url}")

        with patch("email_assistant.providers.request_json", side_effect=fake_request):
            provider = Gmail()
            initial, cursor, deleted = provider.sync("token", "")
            delta, next_cursor, _ = provider.sync("token", cursor)
        self.assertEqual([m["id"] for m in initial], ["m1"])
        self.assertEqual(cursor, "h1")
        self.assertEqual(deleted, [])
        self.assertEqual([m["id"] for m in delta], ["m2"])
        self.assertEqual(next_cursor, "h2")
        self.assertTrue(initial[0]["received_at"].startswith("2023-"))
        self.assertIn("/profile", requests[0])

    def test_incremental_sync_removes_archived_messages(self):
        def fake_request(url, token, method="GET", payload=None):
            if "/history?" in url:
                return {"historyId": "h3", "history": [{"labelsRemoved": [
                    {"message": {"id": "m1"}}
                ]}]}
            if "/messages/m1?" in url:
                return self._raw("m1", ["UNREAD"])
            self.fail(f"Unexpected provider request: {url}")

        with patch("email_assistant.providers.request_json", side_effect=fake_request):
            messages, cursor, deleted = Gmail().sync("token", "h2")
        self.assertEqual(messages, [])
        self.assertEqual(deleted, ["m1"])
        self.assertEqual(cursor, "h3")

    def test_gmail_reply_preserves_thread_headers(self):
        captured = {}
        def fake_request(url, token, method="GET", payload=None):
            captured["payload"] = payload
            return {}

        with patch("email_assistant.providers.request_json", side_effect=fake_request):
            Gmail().send_reply("token", {
                "sender": "Sender <sender@example.com>", "subject": "Original",
                "thread_id": "thread-1", "message_id_header": "<parent@example.com>",
                "references_header": "<older@example.com>",
            }, "Thanks.")
        raw = base64.urlsafe_b64decode(captured["payload"]["raw"] + "===")
        reply = BytesParser(policy=policy.default).parsebytes(raw)
        self.assertEqual(reply["In-Reply-To"], "<parent@example.com>")
        self.assertEqual(reply["References"], "<older@example.com> <parent@example.com>")
        self.assertEqual(captured["payload"]["threadId"], "thread-1")


class OutlookSyncTests(unittest.TestCase):
    def test_delta_sync_updates_and_removes_messages(self):
        entry = {
            "id": "m2", "conversationId": "c1", "subject": "Updated",
            "from": {"emailAddress": {"name": "Sender", "address": "sender@example.com"}},
            "toRecipients": [], "body": {"contentType": "text", "content": "Hello"},
            "receivedDateTime": "2025-01-01T10:00:00Z", "isRead": False,
            "importance": "high", "lastModifiedDateTime": "2025-01-02T10:00:00Z",
        }
        def fake_request(url, token, method="GET", payload=None):
            if "deltaLink" not in url and "nextLink" not in url:
                return {"value": [entry, {"id": "gone", "@removed": {"reason": "deleted"}}],
                        "@odata.deltaLink": "https://graph.microsoft.com/v1.0/delta?token=next"}
            self.fail(f"Unexpected provider request: {url}")

        with patch("email_assistant.providers.request_json", side_effect=fake_request):
            messages, cursor, deleted = Outlook().sync("token", "")
        self.assertEqual(messages[0]["id"], "m2")
        self.assertTrue(messages[0]["unread"])
        self.assertTrue(messages[0]["important"])
        self.assertEqual(cursor, "https://graph.microsoft.com/v1.0/delta?token=next")
        self.assertEqual(deleted, ["gone"])

    def test_delta_cursor_rejects_untrusted_host(self):
        with patch("email_assistant.providers.request_json") as request:
            with self.assertRaises(ProviderError):
                Outlook().sync("token", "https://example.invalid/steal-token")
        request.assert_not_called()


class StoreTests(unittest.TestCase):
    def test_upsert_only_replaces_changed_email(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "mail.sqlite3")
            store.add_account("a", "gmail", "me@example.com", "credential")
            base = {
                "id": "m1", "thread_id": "t1", "sender": "a@example.com",
                "to_line": "", "subject": "First", "body": "body",
                "received_at": "2025-01-01", "unread": True, "important": False,
                "labels": ["INBOX"], "etag": "1",
            }
            store.upsert_messages("a", [base])
            store.upsert_messages("a", [{**base, "subject": "Ignored", "etag": "1"}])
            self.assertEqual(store.get_message("a", "m1")["subject"], "First")
            store.upsert_messages("a", [{**base, "subject": "Changed", "etag": "2"}])
            self.assertEqual(store.get_message("a", "m1")["subject"], "Changed")
            store.close()

    def test_analysis_is_reused_for_unchanged_email(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "mail.sqlite3")
            store.add_account("a", "gmail", "me@example.com", "credential")
            store.upsert_messages("a", [{
                "id": "m1", "thread_id": "t1", "sender": "a@example.com",
                "to_line": "", "subject": "Hello", "body": "Just hello.",
                "received_at": "2025-01-01", "unread": False, "important": False,
                "labels": ["INBOX"], "etag": "1",
            }])
            assistant = EmailAssistant(store, Path(temp) / "settings.json")
            assistant.thread = lambda message: [{"body": message["body"]}]
            analysis = {"summary": "A greeting.", "actions": [], "priority": "low"}
            with patch("email_assistant.app.Ollama") as ollama:
                ollama.return_value.analyze.return_value = analysis
                first = assistant.analyze(store.get_message("a", "m1"))
                second = assistant.analyze(store.get_message("a", "m1"))
            self.assertEqual(first["summary"], "A greeting.")
            self.assertEqual(second["summary"], "A greeting.")
            ollama.return_value.analyze.assert_called_once()
            store.close()

    def test_reply_only_cache_does_not_skip_summary_analysis(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "mail.sqlite3")
            store.add_account("a", "gmail", "me@example.com", "credential")
            store.upsert_messages("a", [{
                "id": "m1", "thread_id": "t1", "sender": "a@example.com",
                "to_line": "", "subject": "Hello", "body": "Just hello.",
                "received_at": "2025-01-01", "unread": False, "important": False,
                "labels": ["INBOX"], "etag": "1",
            }])
            assistant = EmailAssistant(store, Path(temp) / "settings.json")
            assistant.thread = lambda message: [{"body": message["body"]}]
            message = store.get_message("a", "m1")
            store.set_analysis("a", "m1", {"reply": "Cached draft."}, content_key(message))
            with patch("email_assistant.app.Ollama") as ollama:
                ollama.return_value.analyze.return_value = {
                    "summary": "A greeting.", "actions": [], "priority": "low",
                }
                result = assistant.analyze(store.get_message("a", "m1"))
            self.assertEqual(result["summary"], "A greeting.")
            self.assertEqual(result["reply"], "Cached draft.")
            store.close()

    def test_stale_reply_cache_is_not_reused_after_email_change(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "mail.sqlite3")
            store.add_account("a", "gmail", "me@example.com", "credential")
            store.upsert_messages("a", [{
                "id": "m1", "thread_id": "t1", "sender": "a@example.com",
                "to_line": "", "subject": "Hello", "body": "Updated message.",
                "received_at": "2025-01-01", "unread": False, "important": False,
                "labels": ["INBOX"], "etag": "2",
            }])
            assistant = EmailAssistant(store, Path(temp) / "settings.json")
            assistant.thread = lambda message: [{"body": message["body"]}]
            store.set_analysis("a", "m1", {"reply": "Old draft."}, "previous-content-key")
            with patch("email_assistant.app.Ollama") as ollama:
                ollama.return_value.reply.return_value = "Fresh draft."
                result = assistant.draft_reply(store.get_message("a", "m1"))
            self.assertEqual(result, "Fresh draft.")
            ollama.return_value.reply.assert_called_once()
            store.close()


class SendApprovalTests(unittest.TestCase):
    def test_send_requires_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "mail.sqlite3")
            store.add_account("account", "gmail", "me@example.com", "token")
            store.upsert_messages("account", [{
                "id": "message", "thread_id": "thread", "sender": "sender@example.com",
                "to_line": "me@example.com", "subject": "Topic", "body": "Hello",
                "received_at": "2025-01-01", "unread": True, "important": False,
                "labels": ["INBOX"], "etag": "1",
            }])
            assistant = EmailAssistant(store, Path(temp) / "settings.json")
            sent = []
            assistant.send_reply = lambda message, reply: sent.append((message["id"], reply))
            server = AppServer(("127.0.0.1", 0), assistant)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def post(payload, token=assistant.app_token):
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
                body = json.dumps(payload)
                connection.request("POST", "/api/send", body=body, headers={
                    "Content-Type": "application/json",
                    "X-App-Token": token,
                })
                response = connection.getresponse()
                result = json.loads(response.read())
                status = response.status
                connection.close()
                return status, result

            base = {"account_id": "account", "message_id": "message", "reply": "Thank you."}
            try:
                status, result = post(base)
                self.assertEqual(status, 400)
                self.assertFalse(sent)
                status, _ = post({**base, "confirm": True}, token="wrong-token")
                self.assertEqual(status, 403)
                self.assertFalse(sent)
                status, result = post({**base, "confirm": True})
                self.assertEqual(status, 200)
                self.assertEqual(sent, [("message", "Thank you.")])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
                store.close()


if __name__ == "__main__":
    unittest.main()
