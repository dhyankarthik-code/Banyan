# Releasing

Signed installers are built by `.github/workflows/release.yml` whenever a `v*.*.*` tag is pushed. The workflow:

1. Installs the dependencies and runs the sidecar test suite as a gate.
2. Bundles the Python sidecar with PyInstaller and smoke-tests the binary.
3. Builds the Tauri app for macOS (arm64 and x86_64) and Windows.
4. Signs the update bundles, and signs and notarizes the macOS builds when certificates are configured.
5. Publishes a **draft** GitHub Release with the installers and `latest.json`.

## Auto-updater signing key

Release builds check `plugins.updater.endpoints` in `src-tauri/tauri.conf.json` for updates. They only accept bundles signed by the private key that matches `plugins.updater.pubkey`.

**If you fork this project and ship your own builds**, generate your own key pair. Do not reuse the upstream public key:

```bash
npx tauri signer generate -w ~/.cf-software-updater.key
```

Then:

1. Put the new public key in `plugins.updater.pubkey`.
2. Point `plugins.updater.endpoints` at your own repository's `releases/latest/download/latest.json`.
3. Add these repository secrets:
   - `TAURI_SIGNING_PRIVATE_KEY`: the contents of the private key file.
   - `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`: its password.

Keep the private key and its password in a password manager. If you lose them, installed copies can't verify new updates, and every user has to reinstall by hand.

## Code signing (optional)

Unsigned builds work, but Windows SmartScreen and macOS Gatekeeper will warn users.

| Secret | Purpose |
|---|---|
| `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD` | base64-encoded Developer ID `.p12` file and its password |
| `APPLE_SIGNING_IDENTITY` | e.g. `Developer ID Application: Your Name (TEAMID)` |
| `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID` | notarization (`APPLE_PASSWORD` is an app-specific password) |
| `WINDOWS_CERTIFICATE`, `WINDOWS_CERTIFICATE_PASSWORD` | Windows code signing; uncomment these in the workflow and set `bundle.windows.certificateThumbprint` |

## Cutting a release

1. Update `CHANGELOG.md` and bump the version in `package.json`, `src-tauri/Cargo.toml`, and `src-tauri/tauri.conf.json`.
2. Tag and push the release: `git tag v0.2.0 && git push origin v0.2.0`.
3. Wait for the workflow to finish, check the draft release, then publish it.

For a local Windows build, `scripts/build-release.ps1` runs the same chain without CI.
