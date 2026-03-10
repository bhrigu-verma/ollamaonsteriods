<p align="center">
  <img src="assets/cortex-logo.svg" alt="Cortex Logo" width="120" />
</p>

<h1 align="center">🧠 Cortex</h1>
<p align="center"><strong>Your LLM never forgets. Infinite memory for any local model.</strong></p>

<p align="center">
  <a href="#features">Features</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#how-it-works">How It Works</a> •
  <a href="#architecture">Architecture</a> •
  <a href="#configuration">Configuration</a> •
  <a href="#contributing">Contributing</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" />
  <img src="https://img.shields.io/badge/rust-1.79+-orange.svg" alt="Rust 1.79+" />
  <img src="https://img.shields.io/badge/python-3.11+-blue.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/platform-macOS%20|%20Windows%20|%20Linux-lightgrey.svg" alt="Platform" />
</p>

---

## The Problem

Every local LLM forgets everything after filling its context window. You're mid-conversation, the model starts repeating itself, contradicting earlier statements, or simply losing track of what you discussed. Your only option? Manually summarize and start fresh.

**Claude has context summarization. ChatGPT has persistent memory. The open-source local LLM ecosystem has... nothing.**

## The Solution

**Cortex** is a desktop app that gives any local LLM infinite memory. It sits as a transparent proxy between you (or any OpenAI-compatible app) and your inference backend. Zero changes to your existing setup.

## Features

### 🧠 Hierarchical Memory System
- **Working Memory**: Last ~2K tokens, raw and uncompressed
- **Short-Term Memory**: Recent context compressed via intelligent summarization
- **Session Memory**: Entire conversation distilled to key points
- **Long-Term Memory**: Persistent facts and knowledge across all conversations

### 📌 Automatic Fact Extraction
Cortex silently extracts preferences, decisions, project context, and personal facts from every conversation and remembers them permanently.

### 🔋 Context Battery
Visual indicator showing real-time context window usage. Smart eviction kicks in before you hit the wall — no more silent truncation.

### 🔀 Smart Model Routing
Automatically routes coding questions to your code model, reasoning to your reasoning model, quick lookups to your fastest model.

### ♻️ Self-Correction Loop
Detects low-confidence responses and automatically retries with a different model or rephrased context.

### 🔍 Cross-Conversation Memory
Facts from one conversation are available in all others. Your LLM builds a persistent understanding of you and your projects.

### 🏠 100% Local & Private
All memory stored in local SQLite. Nothing leaves your machine. Ever. No telemetry, no cloud dependency.

### 🔌 Universal Compatibility
Works with any OpenAI-compatible client:
- Open WebUI
- Continue.dev
- Cursor / VS Code extensions
- Any OpenAI SDK application
- cURL

## Quick Start

### Prerequisites
- **Ollama** (or any OpenAI-compatible inference server) running locally
- **Python 3.11+** (for AI logic modules)
- **Rust 1.79+** (for building from source)

### Install

```bash
# Clone the repository
git clone https://github.com/cortex-ai/cortex.git
cd cortex

# Install Python dependencies
cd cortex-python && pip install -e . && cd ..

# Build and run (development)
cargo run --release

# The proxy starts on http://localhost:11435
# Point your apps to this instead of Ollama (localhost:11434)
```

### Docker (Headless Mode)

```bash
docker compose up -d
```

### Usage

```bash
# Instead of pointing to Ollama directly:
# OLD: OLLAMA_HOST=http://localhost:11434
# NEW: OLLAMA_HOST=http://localhost:11435  (Cortex proxy)

# Or use with any OpenAI client:
curl http://localhost:11435/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen2.5:7b",
    "messages": [{"role": "user", "content": "Hello!"}],
    "stream": true
  }'
```

## How It Works

```
You (or any app)
    │
    ▼
┌─────────────────────────┐
│   Cortex Proxy (:11435) │
│                         │
│  1. Receive message     │
│  2. Check context usage │
│  3. If >70%: summarize  │
│  4. Search long-term    │
│     memory for relevant │
│     facts               │
│  5. Compose optimal     │
│     context window:     │
│     [system prompt]     │
│     [relevant memories] │
│     [compressed history]│
│     [recent messages]   │
│     [new message]       │
│  6. Route to best model │
│  7. Stream response     │
│  8. Extract facts async │
└─────────────┬───────────┘
              │
              ▼
     Ollama / llama.cpp / MLX
```

## Architecture

See [BLUEPRINT.md](BLUEPRINT.md) for the full technical architecture, including:
- Detailed system diagrams (Mermaid)
- Module-by-module breakdown
- Data flow documentation
- Tech stack rationale
- MVP roadmap

## Configuration

```toml
# cortex.toml (auto-created on first run)

[server]
host = "127.0.0.1"
port = 11435

[backend]
# Auto-discovered, or specify manually
ollama_url = "http://localhost:11434"
# llama_cpp_url = "http://localhost:8080"
# mlx_url = "http://localhost:5001"

[memory]
# Summarization threshold (% of context window)
summarize_at = 0.70
# Model to use for summarization (uses current model by default)
# summarize_model = "qwen2.5:7b"
# Maximum facts to inject per request
max_facts_per_request = 10
# Memory decay rate (0.0 = never forget, 1.0 = forget fast)
decay_rate = 0.05

[memory.tiers]
working_memory_tokens = 2048
short_term_tokens = 4096
session_summary_tokens = 2048
max_long_term_facts = 10000

[router]
enabled = true
# Model preferences by task type
[router.models]
code = "qwen2.5-coder:7b"
reasoning = "deepseek-r1:7b"
creative = "gemma3:9b"
fast = "phi4-mini:3.8b"
default = "qwen2.5:7b"

[quality]
# Enable self-correction loop
self_correction = true
# Minimum confidence threshold (0.0-1.0)
min_confidence = 0.6
# Max retries with different models
max_retries = 2
```

## Project Structure

```
cortex/
├── Cargo.toml                  # Rust workspace
├── cortex.toml                 # Default configuration
├── docker-compose.yml          # Docker deployment
├── src/                        # Rust core
│   ├── main.rs                 # Entry point
│   ├── config.rs               # Configuration loading
│   ├── proxy/                  # OpenAI-compatible proxy server
│   │   ├── mod.rs
│   │   ├── server.rs           # HTTP server (axum)
│   │   ├── routes.rs           # API route handlers
│   │   └── streaming.rs        # SSE streaming handler
│   ├── memory/                 # Memory OS (core)
│   │   ├── mod.rs
│   │   ├── context_manager.rs  # Context window tracking
│   │   ├── summarizer.rs       # Hierarchical summarization
│   │   ├── composer.rs         # Working memory composition
│   │   ├── facts.rs            # Fact extraction & storage
│   │   └── types.rs            # Memory data types
│   ├── router/                 # Smart model routing
│   │   ├── mod.rs
│   │   ├── classifier.rs       # Intent classification
│   │   └── selector.rs         # Model selection
│   ├── quality/                # Quality & self-correction
│   │   ├── mod.rs
│   │   ├── scorer.rs           # Confidence scoring
│   │   └── correction.rs       # Self-correction loop
│   ├── storage/                # Database layer
│   │   ├── mod.rs
│   │   ├── db.rs               # SQLite operations
│   │   ├── vectors.rs          # Vector embeddings (sqlite-vec)
│   │   └── migrations.rs       # Schema migrations
│   └── backend/                # Inference backend clients
│       ├── mod.rs
│       ├── ollama.rs           # Ollama API client
│       └── openai.rs           # Generic OpenAI-compatible client
├── cortex-python/              # Python AI modules
│   ├── pyproject.toml
│   └── cortex_ai/
│       ├── __init__.py
│       ├── summarizer.py       # Summarization prompts & logic
│       ├── fact_extractor.py   # Entity/fact extraction
│       ├── embeddings.py       # Embedding generation
│       └── classifier.py       # Intent classification
├── ui/                         # Desktop UI (Tauri + React)
│   ├── package.json
│   └── src/
│       ├── App.tsx
│       ├── components/
│       │   ├── Chat.tsx
│       │   ├── ContextBattery.tsx
│       │   ├── MemoryExplorer.tsx
│       │   └── Settings.tsx
│       └── lib/
│           └── api.ts
└── assets/
    └── cortex-logo.svg
```

## Contributing

We welcome contributions! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

### Development Setup

```bash
# Install Rust
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh

# Install Python dependencies
cd cortex-python && pip install -e ".[dev]" && cd ..

# Run in development mode
cargo run

# Run tests
cargo test
cd cortex-python && pytest && cd ..
```

## License

MIT License — see [LICENSE](LICENSE) for details.

Free to use, modify, and distribute. Forever.

---

<p align="center">
  <strong>Your LLM never forgets again.</strong>
  <br />
  Built with 🧠 by the Cortex team
</p>
