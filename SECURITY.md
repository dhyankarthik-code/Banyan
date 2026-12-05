# Security Policy

CF Software handles sensitive material: call audio, transcripts, private notes, and API keys. Security reports are taken seriously.

## Reporting a vulnerability

**Please do not open a public issue.** Report privately through GitHub: go to this repository's **Security** tab and choose **Report a vulnerability**.

Include what you found, how to reproduce it, and the impact you expect. You'll get an acknowledgement within a few days. Once a fix ships, we're happy to credit you unless you'd rather stay anonymous.

## Scope

These areas matter most:

- **The local sidecar WebSocket** (`127.0.0.1:8765`). It must refuse connections that lack the per-launch token or come from a browser origin outside the allowlist. `ws_probe.py` is an adversarial self-test for this.
- **Vault access.** The sidecar must not read files outside the configured vault folder.
- **Secret handling.** API keys must stay in the OS keychain and must never be logged or written to disk in plain text.
- **The update channel.** Update manifests are signature-checked against the public key in `src-tauri/tauri.conf.json`.

Out of scope: problems in third-party services (Deepgram, the answer-model provider you choose), and attacks that need an attacker who already controls your user account.
