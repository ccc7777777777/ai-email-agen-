# Local Email Assistant

## Cloudflare Worker deployment

The repository root now contains a Worker entrypoint and Wrangler configuration. The hosted runtime uses only Cloudflare free-plan features: static assets, one SQLite Durable Object per browser session, and the Workers AI free allocation. The original Python desktop app under `AI email creation/` remains available with OS Keychain, Gmail/Outlook, and local Ollama support.

Cloudflare build settings:

- Build command: `npm run check` (optional; `None` also works)
- Deploy command: `npx wrangler deploy`
- Root directory: `/`

Do not add credentials to build variables or files. After the first successful deploy, set encrypted Worker secrets from a trusted terminal:

```sh
npx wrangler secret put GOOGLE_CLIENT_ID
npx wrangler secret put GOOGLE_CLIENT_SECRET
npx wrangler secret put SESSION_SECRET
npx wrangler secret put TOKEN_ENCRYPTION_KEY
npx wrangler secret put ALLOWED_EMAIL
```

Use separate random values of at least 32 bytes for `SESSION_SECRET` and `TOKEN_ENCRYPTION_KEY`. `ALLOWED_EMAIL` is strongly recommended and restricts hosted OAuth to one Gmail address.

In Google Cloud, enable Gmail API and create an OAuth 2.0 **Web application** client. Add the exact Worker callback URL shown after deployment, for example `https://ai-email-agen.<your-subdomain>.workers.dev/oauth/callback`, as an authorized redirect URI. Add the intended account as a test user while the app is in Testing. The hosted app requests `openid`, `email`, `gmail.readonly`, and `gmail.send`; Google verification is required before offering these sensitive scopes broadly.

A local-first desktop-style email assistant for Gmail and Outlook. It runs a private web UI on your computer, uses OAuth 2.0 with PKCE, saves account tokens in the operating-system credential store, and can use Ollama for local summaries and reply drafts. No paid API or hosting is used.

## Install and start

Requirements: Python 3.10 or newer. The first setup needs an internet connection to install the small `keyring` dependency. Email content and the SQLite cache remain on this computer.

### macOS

1. Unzip the app folder.
2. Double-click `setup.sh` is not supported by every macOS configuration; the dependable method is to open Terminal, move to the unzipped folder, and run `./setup.sh`.
3. Run `./launch.sh` or double-click `launch.command`.

### Windows

1. Install Python 3.10+ from [python.org](https://www.python.org/downloads/) and enable the Python launcher.
2. Unzip the app folder.
3. Double-click `setup.bat`, then `launch.bat`.

The app opens at `http://127.0.0.1:8765` and binds only to your computer. Keep the terminal window open while using it; press Ctrl+C in that window to stop. If that port is in use, run `./launch.sh --port 8766` (Windows: `.venv\Scripts\python.exe -m email_assistant.app --port 8766`).

## Connect Gmail or Outlook
End users click **Connect Gmail** or **Connect Outlook**, sign in in the browser, and grant permission. End users do not create app registrations or enter client IDs. The app uses loopback redirects and OAuth PKCE. It does not contain or accept provider client secrets.

The distributed app must include developer-owned public OAuth client IDs. The developer may set environment variables or bundle `email_assistant/oauth_config.json`:

```text
LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_ID
LOCAL_EMAIL_ASSISTANT_OUTLOOK_CLIENT_ID
```

### Gmail

Developer setup:
1. In [Google Cloud Console](https://console.cloud.google.com/), create/select a project and enable the **Gmail API**.
2. Configure the OAuth consent screen for External users.
3. Create an OAuth client ID with application type **Desktop app**. No redirect URI or client secret is needed for the loopback desktop flow.
4. Add the Gmail read and send scopes, then verify the app if required for public users.
5. Until verification is complete, add each test user to the OAuth consent screen.
6. Bundle the public client ID in `email_assistant/oauth_config.json` or set `LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_ID`.

Verification and test-user limits are Google policy steps; they cannot be removed by code.

Google's own app-registration and native OAuth requirements are described in [Google's OAuth for installed apps guide](https://developers.google.com/identity/protocols/oauth2/native-app).

### Outlook / Microsoft 365

Developer setup:
1. In [Microsoft Entra app registrations](https://entra.microsoft.com/), register a public client for accounts in any organizational directory and personal Microsoft accounts.
2. Add the **Mobile and desktop applications** platform and `http://localhost:8765` as an exact redirect URI.
3. Under Authentication > Advanced settings, set **Allow public client flows** to Yes.
4. Add delegated Microsoft Graph permissions `User.Read`, `Mail.Read`, and `Mail.Send`; grant admin consent only if the organization requires it.
5. Bundle the application (client) ID in `email_assistant/oauth_config.json` or set `LOCAL_EMAIL_ASSISTANT_OUTLOOK_CLIENT_ID`. No client secret is used.

See Microsoft's [desktop app authorization-code/PKCE guide](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-acquire-token).

OAuth consent is provided by the email provider. The provider may require account-owner approval, administrator consent, or verification; the app cannot bypass those requirements.

## Local AI (optional)

The inbox, deterministic unread/importance/action flags, editing, and send flow do not require AI. To enable summaries and reply drafts:

1. Install [Ollama](https://ollama.com/download) and start it on this computer.
2. Download the default lightweight model in a terminal: `ollama pull qwen2.5:3b`.
3. Use **Summarize & find actions** or **Draft a reply** in the app.

Ollama's local API is called only on `127.0.0.1:11434`; this app does not send email content to a hosted model. Analyses and drafts are cached against the message content. Prompts are bounded, omit common signatures and quoted history, and label email text as untrusted. AI calls and approximate token counts are shown in the UI. Model/token counts are estimates, not billing measurements.

## Use

- Select **Refresh** to sync connected inboxes. Initial Gmail sync fetches up to 150 recent inbox messages; subsequent sync uses Gmail history. Outlook uses Microsoft Graph delta sync.
- Unread and provider-important state plus deterministic action/deadline rules are shown without AI.
- Open a message to read its cleaned text. AI summarization uses a small recent thread context only when requested.
- Generate or write a reply, edit it, then choose **Review & send**. A separate confirmation dialog is required. The server rejects sends without an explicit confirmation flag; no message is sent automatically.
- Remove an account to delete its local email cache and stored token. To revoke consent too, use your Google Account or Microsoft account's connected-app settings.

## Data and privacy

- OAuth refresh/access tokens are stored through macOS Keychain or Windows Credential Manager via Python `keyring`; Linux uses the configured system keyring backend. If the OS credential store is unavailable, account connection fails rather than falling back to plaintext token storage.
- Email and analysis data are stored in SQLite in the current user's application-data directory (`~/Library/Application Support/LocalEmailAssistant` on macOS, `%APPDATA%\LocalEmailAssistant` on Windows, or `$XDG_DATA_HOME/LocalEmailAssistant` on Linux). The app sets restrictive directory/database permissions on POSIX systems. The SQLite cache is **not encrypted at rest**; use your computer's full-disk encryption and user account protections.
- The local HTTP server binds to loopback only, uses a per-run request token for changes, rejects cross-origin mutations, and does not enable CORS.
- Email content is untrusted. It cannot initiate OAuth, invoke app tools, or send messages; send is available only through the explicit user confirmation flow.

## Tests

Run the offline automated suite with:

```text
python3 -m unittest discover -s tests -v
```

Provider and OAuth tests use mocked responses. Real Gmail/Outlook account sign-in, provider consent, synchronization and delivery require user-owned app registrations and accounts and have not been claimed as live-tested.
