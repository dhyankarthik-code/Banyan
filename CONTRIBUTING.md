# Contributing to CF Software

Thanks for helping. This is a small project, so a short guide is enough.

## Before you start

- **Bugs:** open an issue. Include your OS, the steps to reproduce it, and the sidecar log output if you have it.
- **Features or larger changes:** open an issue first so we can agree on the approach before you write code. This matters most for anything that touches the live answer path (see "Latency" below), adds a dependency, or changes the WebSocket protocol.
- **Small fixes** (typos, docs, obvious bugs): just send a pull request.

## Development setup

Follow **Getting started** in the [README](README.md). [CLAUDE.md](CLAUDE.md) is the detailed architecture reference. It is written for AI coding assistants, but humans will find it the fastest way to learn how the code fits together.

## Before you open a pull request

Run whichever checks your change touches:

```bash
cd sidecar && pytest tests/ -v      # Python sidecar
npm run build                       # TypeScript type-check + build (repo root)
cd src-tauri && cargo clippy -- -D warnings && cargo fmt --check   # Rust
```

If you changed `sidecar/retrieval.py` or the confidence thresholds in `sidecar/rag_engine.py`, also run `python benchmark_retrieval.py` from `sidecar/` and paste its output into the PR.

## Ground rules

- **The WebSocket protocol is a contract.** Message types are defined in `sidecar/main.py`, mirrored in `src/hooks/useWebSocket.ts`, and guarded by `sidecar/tests/test_websocket_protocol.py`. A change to one side needs all three updated.
- **Latency.** The target from end of question to first answer token is 800 ms. PRs that add latency to the live path should include measurements.
- **Secrets.** API keys live in the OS keychain. Never put them in config files, logs, test fixtures, or commits.
- **Fail loudly.** Errors should reach the UI as a typed `error` event, not disappear into a log.
- **Tests.** New behaviour comes with a test. Unit tests must not need the network, audio hardware, or API keys; mock them the way the existing tests do.
- **Fixtures are fictional.** Anything you add under `sidecar/tests/fixtures/` must be invented content, never your real notes.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`, `perf:`, `ci:`.

## License

By contributing, you agree that your contributions are licensed under the same terms as the project: the [Functional Source License 1.1, Apache 2.0 Future License](LICENSE) (`FSL-1.1-ALv2`).
