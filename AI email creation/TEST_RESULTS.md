# Test results

## Environment

- macOS
- Python 3.13.9
- Installed `keyring` 25.7.0 and dependencies using the documented `./setup.sh`

## Automated tests

Command:

```text
./.venv/bin/python -m unittest discover -s tests -v
```

Result: **19 tests passed** (rerun 2026-12-11 after the summary-button fix).

Coverage includes mocked OAuth PKCE and state replay rejection; credential placement outside SQLite; Gmail initial/history sync and thread reply headers; Outlook delta updates/deletions and untrusted cursor rejection; message cleanup and rule-based classification; unchanged-email and reply cache behavior; and API-level refusal to send without explicit confirmation or a valid local request token.

Syntax verification with `python -m compileall -q email_assistant tests`: passed.
Dependency consistency with `python -m pip check`: passed (`No broken requirements found`).

## Installation and startup

- `./setup.sh`: passed; created the virtual environment and installed requirements.
- `./launch.sh --port 8765 --no-browser`: started successfully.
- `GET /api/health`: `{"status":"ok","version":"1.0"}`.
- `GET /api/accounts`: returned an empty account list as expected for this test environment.
- `GET /`: returned the app UI.
- Browser inspection showed the expected account, inbox, settings, email detail, AI, and send-confirmation controls.
- Server was stopped after verification.

The source ZIP was extracted to a temporary directory and its included unittest suite passed; archive integrity check passed.

## Not live-tested

No user-owned Google/Microsoft OAuth client IDs or accounts were available, so real consent, token refresh, provider inbox data and actual mail delivery were not attempted. No Ollama installation/model was available, so real local-model output was not tested. Those paths are covered only by offline/mocked tests where noted; Windows setup was not executed in this macOS environment.
