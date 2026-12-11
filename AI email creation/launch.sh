#!/bin/sh
set -eu
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "Run ./setup.sh first."
  exit 1
fi

if [ -z "${LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_ID:-}" ] && [ -z "${LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_FILE:-}" ]; then
  for gmail_oauth_file in "$HOME"/Downloads/client_secret_6298120777*.json; do
    if [ -f "$gmail_oauth_file" ]; then
      LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_FILE=$gmail_oauth_file
      export LOCAL_EMAIL_ASSISTANT_GMAIL_CLIENT_FILE
      break
    fi
  done
fi
exec .venv/bin/python -m email_assistant.app "$@"
