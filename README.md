# Banyan

**Your Obsidian vault, live on every call.**

Banyan is a desktop app that listens to your calls (Zoom, Meet, Teams, or anything else that plays audio), notices when someone asks a question, and puts an answer from *your own notes* on screen within about a second. Answers come from your vault, with the source notes cited, not from a model's general knowledge. If your notes don't cover the question, it says so instead of making something up.

> **Status: beta.** It is used daily on Windows. The macOS build is untested and needs Apple silicon with macOS 14 or later. Expect rough edges, and please open issues for them.

## How it works

```
Tauri 2 (Rust shell) ──spawns──▶ Python sidecar (FastAPI)
        │                           audio → speech-to-text → retrieval → answer
        ▼                                  │            │              │
React 18 UI  ◀── WebSocket (127.0.0.1) ──┘     Deepgram      your vault   the model you pick
```

1. **Audio.** The app captures system audio (the other person) and your microphone together. It uses WASAPI loopback on Windows and BlackHole on macOS.
2. **Speech-to-text.** Audio streams to Deepgram Flux. Its end-of-turn detection decides when a question is finished.
3. **Retrieval.** Your vault is indexed locally (MiniLM embeddings plus BM25). Each question goes through hybrid search, rank fusion, and a local cross-encoder reranker. Weak matches make it abstain.
4. **Answer.** The best-matching chunks go to the answer model you choose, and the answer streams into the overlay. After the call, the same model (or a second one you pick) writes a summary. Any OpenAI-compatible provider works: OpenAI, Anthropic, Gemini, Groq, OpenRouter, Mistral, DeepSeek and xAI in the cloud, Ollama or LM Studio on your own machine, or any custom server.

The full architecture, the WebSocket protocol, and the latency budget are in [CLAUDE.md](CLAUDE.md).

## Privacy: what leaves your machine

Banyan is local-first, **not** fully offline. Be clear about this before you use it:

| Data | Where it goes |
|---|---|
| Your vault files and the search index | Stay on your machine. |
| Call audio (both sides) | Streamed to **Deepgram** for transcription. |
| The detected question and the few most relevant note excerpts | Sent to **the answer model you choose** to write the answer. |
| The full call transcript, at the end of the session | Sent to **the answer model you choose** to write the summary. |
| Session history | Stored locally in SQLite. |
| API keys | Stored in your OS keychain, never in plain-text config. |
| Model downloads | On first use, the embedding and reranker models are downloaded from Hugging Face. |
| Update checks | Release builds ask GitHub Releases for a signed update manifest. |

If you pick Ollama or LM Studio, questions, excerpts and transcripts stay on your machine too; only the audio still goes to Deepgram.

No data goes to the Banyan authors. There is no telemetry.

### Use it responsibly

This app records and transcribes **other people's** voices. Many jurisdictions require every party's consent before a call is recorded or transcribed. Some US states, much of the EU under GDPR, and others are among them. Your employer or your clients may have rules too. **You are responsible for getting consent and following the law where you and the other participants are.** The overlay can be hidden from screen sharing. That exists so your screen share stays clean. It is not a way to hide that you are using an assistant.

## Install

Download the installer for your platform from [Releases](https://github.com/dhyankarthik-code/Banyan/releases). Onboarding asks for your vault folder, a [Deepgram](https://console.deepgram.com) key, an answer model (a cloud API key, or Ollama or LM Studio running locally), and an audio device. On macOS, install [BlackHole](https://github.com/ExistentialAudio/BlackHole) first so Banyan can hear the call.

The builds are not yet signed with a paid Apple or Windows certificate, so your OS asks you to confirm once before the first launch:

- *Windows:* if SmartScreen says "Windows protected your PC", click **More info**, then **Run anyway**.
- *macOS (Apple silicon, macOS 14 or later):* drag Banyan from the disk image into Applications and open it. macOS blocks it the first time. Close the warning, open **System Settings → Privacy & Security**, and click **Open Anyway** under Security. Confirm with your password or Touch ID, and Banyan opens.

## Getting started (development)

### Prerequisites

- **Node.js 20+**
- **Python 3.11**
- **Rust (stable)** and the [Tauri 2 prerequisites](https://tauri.app/start/prerequisites/) for your OS. On Windows that means the Visual Studio 2022 Build Tools with the "Desktop development with C++" workload.
- A **Deepgram** API key ([console.deepgram.com](https://console.deepgram.com)).
- An **answer model**: an API key for any supported cloud provider, or [Ollama](https://ollama.com/download) / [LM Studio](https://lmstudio.ai) running locally. Onboarding lists the models your key can use and times how fast the one you pick answers.
- **System-audio capture:**
  - *Windows:* works through WASAPI loopback. If capture fails, enable **Stereo Mix**: Sound settings → More sound settings → Recording → right-click → Show Disabled Devices.
  - *macOS:* install [BlackHole](https://github.com/ExistentialAudio/BlackHole) and route call audio through it.
- An **Obsidian vault**. Any folder of `.md` files works.

### Setup

```bash
git clone https://github.com/dhyankarthik-code/Banyan.git && cd Banyan

# Python sidecar. The venv MUST live at the repo root: in dev, the Rust shell launches
# the sidecar with ./.venv's Python.
python3.11 -m venv .venv          # Windows: py -3.11 -m venv .venv
# Activate it. Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu   # CPU-only build, much smaller
pip install -r sidecar/requirements-dev.txt

# Frontend and Tauri
npm install
```

### Run

```bash
npm run tauri dev           # full app: Vite + Rust shell + sidecar
# Windows, if the build can't find MSVC's linker:
.\scripts\dev.ps1
```

On first launch, onboarding asks for your vault folder, your Deepgram key, your answer model, and an audio device. The first index build downloads the embedding model (~80 MB). The sidecar takes 20–30 s to start the first time because torch is slow to import.

### Tests

```bash
cd sidecar
pytest tests/ -v                  # full suite; no network, audio, or API keys needed
pytest tests/ -v -m unit          # fast subset
python benchmark_retrieval.py     # retrieval regression check on the bundled fixture vault
npm run build                     # (repo root) TypeScript type-check + production build
cd src-tauri && cargo test        # Rust
```

## Project layout

```
src/            React UI (overlay, live session, app shell, onboarding)
src-tauri/      Rust shell: windows, keychain, sidecar lifecycle, updater
sidecar/        Python: audio, Deepgram streaming, indexing, retrieval, answers, session store
  tests/        pytest suite, plus a small fictional vault in tests/fixtures/fake_vault
scripts/        dev and release helper scripts (PowerShell)
.github/        release workflow (signed builds for Windows and macOS)
```

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security issue, follow [SECURITY.md](SECURITY.md); please don't open a public issue for it.

## License

Banyan is **source-available** under the [Functional Source License, Version 1.1, Apache 2.0 Future License](LICENSE) (`FSL-1.1-ALv2`), a [Fair Source](https://fair.io) license.

In plain terms:

- ✅ **Free to use** for yourself, or inside your company or organization.
- ✅ **Free to read, modify, and share** your changes, and to contribute back.
- ❌ **Not allowed:** selling it, offering it as a paid product or service, or building a competing commercial product from it.
- ⏳ **Each release becomes fully open source** (Apache 2.0) two years after it is published.

The [LICENSE](LICENSE) text is the binding version; this summary isn't legal advice. To use it commercially in a way the license doesn't allow, contact Buteforce about a commercial license.

The bundled fonts (Inter, JetBrains Mono, Instrument Serif) are under the SIL Open Font License; see [`src/assets/fonts/licenses/`](src/assets/fonts/licenses/).

Built by Buteforce.
