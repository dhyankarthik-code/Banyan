# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.1.1] - 2026-12-08

### Fixed
- Closing Banyan now also stops its background service. Before, it kept running and held port 8765, so the app didn't work when reopened until you restarted the computer or ended `cf-sidecar` in Task Manager. The service now exits when the app does, including after a crash.
- A fresh clone now builds for development. `npm run tauri dev` and `cargo test` failed with "resource path `binaries/cf-sidecar-…` doesn't exist", because the bundled sidecar is only produced during a release. Dev builds now create an empty stand-in, and release builds fail early if the real sidecar is missing or empty.
- The README's setup uses `python3.11` (`py -3.11` on Windows), since plain `python` is often missing from PATH or points at a different version.

## [0.1.0] - 2026-12-07

### Added
- First public source release, under the Functional Source License 1.1 with Apache 2.0 future license (`FSL-1.1-ALv2`).
- Installers for Windows and macOS (Apple silicon, macOS 14 or later). They aren't signed with a paid certificate yet, so your OS asks you to confirm once before the first launch. The README's Install section shows how.
- Choose the answer model. Onboarding has a new Answers step and Settings a new Answers section: pick OpenAI, Anthropic, Gemini, Groq, OpenRouter, Mistral, DeepSeek, xAI, Ollama, LM Studio, or any OpenAI-compatible server. The app lists the models your key can use, recommends one, accepts any model id you type, and runs a speed test (time to first token). The post-call summary can use a second model.

### Changed
- The app is now called Banyan: the window, installer, onboarding, nav rail and docs use the new name. The bundle identifier, keychain service and data folder are unchanged, so existing settings and keys carry over.
- Each provider keeps its own keychain slot, so switching provider doesn't lose the other keys.
- Installs set up before the picker move from OpenAI `gpt-4.1-nano` (retired) and `gpt-4.1-mini` (shuts down 2027-01-14) to `gpt-6-luna`, OpenAI's named successor, still on your existing OpenAI key.
- Answer errors are typed (rejected key, retired model, no credits, rate limited, unreachable) and say what to fix.
- Settings: the "API Keys" section is now "Keys".
- Answer requests drop `temperature` and retry when a model refuses it (newer Claude models reject values below 1).

### Fixed
- Changing a setting right after onboarding no longer re-sends the vault path, which dropped the loaded index mid-session.

### Removed
- The Intel Mac build. PyTorch publishes no x86_64 macOS wheels, so it could not be built. The macOS build now needs Apple silicon and macOS 14 or later.

### Security
- Upgraded the sidecar's ML stack: torch 2.5.1 to 2.15.0 and sentence-transformers 3.3.1 to 5.7.0 (transformers 4.57 to 5.26). This closes the critical and high Dependabot alerts on both packages. Retrieval answers and abstains exactly as before on the benchmark set.
