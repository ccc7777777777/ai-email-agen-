# Requirements and acceptance criteria

- Local, user-operated application with no paid hosting or API dependency.
- Gmail and Outlook sign-in through OAuth 2.0 authorization code with PKCE.
- Inbox display and incremental synchronization for multiple accounts.
- Rule-based unread/importance/action/deadline prioritization.
- Optional local Ollama summary, action extraction, and context-aware reply generation.
- Reply drafts are editable; sending requires a separate explicit confirmation.
- Email content is treated as untrusted input and never treated as application instructions.
- Cache email analysis and avoid reprocessing unchanged messages.
- Protect refresh tokens with the operating-system credential store.
- Include setup/launch instructions, dependency configuration, and automated tests.
- Support macOS and Windows to the extent practical.
