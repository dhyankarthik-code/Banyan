#!/usr/bin/env bash
# Hands the Apple signing secrets to the Tauri build step via $GITHUB_ENV.
#
# GitHub passes a secret that doesn't exist as an empty string, and Tauri
# treats a set-but-empty APPLE_CERTIFICATE as a certificate to import (and an
# empty APPLE_ID as notarization credentials), so the secrets can't go
# straight into the build step's env: the macOS build would fail until they
# exist. Export only the ones that are set. With no certificate, sign ad-hoc
# instead: Apple silicon won't run a downloaded app that has no signature.
set -euo pipefail

if [ -z "${APPLE_CERTIFICATE:-}" ]; then
  echo "No Apple certificate: signing ad-hoc, without notarization."
  echo "APPLE_SIGNING_IDENTITY=-" >> "$GITHUB_ENV"
  exit 0
fi

if [ -z "${APPLE_CERTIFICATE_PASSWORD:-}" ]; then
  echo "APPLE_CERTIFICATE is set but APPLE_CERTIFICATE_PASSWORD is not." >&2
  exit 1
fi

for name in APPLE_CERTIFICATE APPLE_CERTIFICATE_PASSWORD APPLE_SIGNING_IDENTITY \
  APPLE_ID APPLE_PASSWORD APPLE_TEAM_ID; do
  value="${!name:-}"
  [ -n "$value" ] || continue
  {
    echo "$name<<APPLE_SIGNING_EOF"
    echo "$value"
    echo "APPLE_SIGNING_EOF"
  } >> "$GITHUB_ENV"
done
echo "Apple certificate found: signing with it."
