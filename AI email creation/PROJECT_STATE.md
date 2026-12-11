# Project state

## Status
Gmail is securely configured and live-tested. Inbox retrieval, local AI summaries, reply generation, and the mandatory human-confirmation send gate are working. No test email was sent.

## Completed
- Milestone 1 (2026-12-11): Located the supplied Google OAuth JSON in `~/Downloads` and verified it is a valid installed/Desktop client with the expected Google authorization/token endpoints and a compatible loopback redirect, without exposing its values.
- Added local launch-time loading of the Gmail public client ID from the supplied Desktop OAuth file; the client secret is neither copied nor used. Added credential/config filename exclusions to `.gitignore`.
- Milestone 2 (2026-12-11): Removed the verified duplicate OAuth JSON from the project, restricted the original file to owner-only access (`0600`), and verified the application resolves the Gmail client ID from it without persisting or displaying credential values.
- Milestone 3 (2026-12-11): Fixed launch argument preservation and configuration precedence so the supplied Gmail client ID overrides an older empty saved setting. Added regression coverage; the full suite passed before live authorization.
- Milestone 4 (2026-12-11): Live Google authorization reached the callback and exposed a Desktop-client token-exchange 400. Updated OAuth to load the generated Desktop client secret only in memory from the owner-only source JSON and use it only for Google token exchange/refresh; it is never written to app settings, logs, SQLite, or source control.
- Milestone 5 (2026-12-11): Gmail authorization completed with read/send scopes and the account was stored with tokens in the OS credential store. Live inbox sync exposed Gmail per-user query-cost throttling; reduced initial retrieval from 150 to the newest 25 full messages, with existing history-based incremental sync retained.
- Milestone 6 (2026-12-11): Live inbox retrieval succeeded for 25 messages after the quota fix. Installed and started local Ollama, pulled `qwen2.5:3b`, and successfully generated a live summary, action/priority analysis, and reply draft.
- Milestone 7 (2026-12-11): Live-tested the send endpoint without confirmation; it returned HTTP 400 and sent nothing. Confirmed the OAuth JSON is absent from the workspace, its filename is ignored, no client secret is persisted in app settings, and all 19 automated tests pass.
- Milestone 8 (2026-12-11): Fixed summary-button UX: concurrent duplicate clicks are blocked, the button shows an analyzing state, the refreshed message replaces stale UI state, success is visible, and summary/actions/deadline/priority render explicitly. All 19 automated tests still pass.
- Inspected the workspace; no existing source, configuration, or tests were present.
- Implemented the loopback web application, settings flow, OAuth PKCE, secure keyring-backed tokens, provider adapters, SQLite cache, deterministic priority rules, local Ollama integration, and review-before-send UI.
- Added initial provider sync, Graph delta sync, Gmail history sync, content sanitization, and local AI call/token metrics.
- Added macOS/Windows setup and launch scripts, user setup/security documentation, and mocked/offline tests for OAuth, sync, rules, cache reuse, and send confirmation.
- Removed end-user OAuth client-ID fields. End users now use only Connect and provider sign-in.
- Added build/distribution OAuth configuration for public, secretless Gmail and Microsoft desktop clients through environment variables or `email_assistant/oauth_config.json`.
- Preserved PKCE, loopback redirects, keyring-backed tokens, provider sync, review-before-send, and local Ollama behavior.
- Added explicit developer configuration errors when a distribution lacks a provider client ID.
- Verified setup, Python syntax, all 17 automated tests, dependency consistency, local health/accounts/UI routes, and created a source distribution ZIP.

## Remaining
- Actual sending remains a human-only action: select an email, review/edit the draft, click **Review & send**, and personally approve the confirmation dialog.
- Outlook and Windows installation were not part of this Gmail test.

## Blockers and boundaries
- None for Gmail retrieval or local AI features.
- The Google Desktop client secret is loaded only in memory from the owner-only JSON because Google requires it during token exchange; it is not treated as a remotely secure secret and is never committed or persisted by the app.

## Exact next steps
1. Refresh the browser to display the synchronized inbox.
2. Use summaries and draft replies normally.
3. Send only after personally reviewing the recipient, subject, and reply in the final confirmation dialog.
