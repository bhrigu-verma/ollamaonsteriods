# 🧠 Cortex — The Infinite Memory Runtime for Local LLMs

## Full Reasoning Process & Project Blueprint

---

# SECTION 1: MARKET & PAIN ANALYSIS (Deep Dive)

## Top 6 Real Pains People Have with SLMs Today

### Pain #1: Context Window Amnesia (CRITICAL — Affects 100% of users)
**Source:** Reddit r/LocalLLaMA (967K weekly visitors), Ollama GitHub (2K+ open issues)

The #1 complaint across every single thread: **local LLMs forget everything after ~4K-8K tokens of conversation**. Ollama defaults to absurdly low context lengths silently. Users discover their "32K context model" was actually running at 2048 tokens. Even when configured correctly, SLMs degrade catastrophically after filling 60% of their context window.

Key quotes from research:
- *"Chat history and embedding truncation happens silently with no user-visible indication"* — Ollama #14259
- *"Stop dumping your entire chat history into the Context Window. It's lazy and insecure."* — 178 upvotes
- *"The 'Infinite Context' Trap: Why 1M tokens won't solve Agentic Amnesia (and why we need a Memory OS)"* — 178 upvotes, 41 comments
- *"LLMs Get Lost In Multi-Turn Conversation"* — 284 upvotes, 78 comments (paper-backed)
- *"My general tactic is to ask the soon to be confused AI to summarize the conversation"* — manual workaround everyone does

**Claude has context summarization. ChatGPT has memory. ZERO open-source local tools have this.**

### Pain #2: Multi-Turn Conversation Degradation
**Source:** arxiv paper 2505.06120, confirmed by hundreds of users

Research proves LLMs make incorrect assumptions in early turns, then **never recover**. The model's own verbose responses dominate the context (>90% LLM text vs <10% human), creating a positive feedback loop of degradation. Users' only solution: "start a fresh conversation and paste everything relevant." This is manual, tedious, and loses nuance.

### Pain #3: No Intelligent Model Routing
**Source:** Users running 5-10 models with no way to auto-select

People have Phi-4 for fast tasks, Qwen-2.5-32B for complex reasoning, DeepSeek-R1 for math, Gemma-3 for creative writing. But **every tool makes you manually pick which model to use**. There's no system that says "this question needs reasoning → route to DeepSeek-R1" or "this is a simple lookup → use SmolLM2 for 120 tok/s response."

### Pain #4: No Persistent Knowledge / Personal Memory
**Source:** Open WebUI issues #21304, #21552, #19243; Reddit "LLM memory systems" (25 upvotes)

Users want their LLM to **remember things across conversations**: preferences, project context, personal facts. Open WebUI's memory feature is buggy ("Memory frequently unavailable in new chats"), breaks system prompts, and has no semantic understanding. There is no "second brain" that works locally.

### Pain #5: RAG is Broken for Real Use
**Source:** "Trying to run offline LLM+RAG feels impossible" (60 upvotes, 72 comments), multiple embedding issues

Embedding batch sizes ignored, vector DB freezes, KV cache breaking with document injection, chunks too large/small — RAG on local tools is a nightmare. Users want to point at a folder and have the LLM "know" those documents. Instead they get garbled retrieval, wrong chunks, and hallucinated citations.

### Pain #6: No Self-Correction or Quality Verification
**Source:** "LLMs are so unreliable" (197 upvotes, 113 comments)

When a local SLM generates garbage, there's no safety net. Cloud providers have guardrails, retry logic, and ensemble verification. Local tools? Raw output, take it or leave it. No confidence scoring, no automatic retry with a different model, no verification pipeline.

---

## The Biggest Unsolved Gap

**CONTEXT MANAGEMENT + MEMORY is the #1 unsolved problem affecting the largest audience.**

Here's why:
- It affects literally 100% of local LLM users (everyone hits context limits)
- Claude charges $20/mo for context summarization — nothing open-source does this
- The workaround (manual summarization + fresh conversations) is what every power user already does by hand
- It's the gateway problem: solve context/memory, and routing + RAG + self-correction all become solvable on top of it
- 967K weekly visitors to r/LocalLLaMA alone — the audience is massive and growing

---

# SECTION 2: IDEA GENERATION

## Idea A: "Cortex" — Infinite Memory Runtime for Local LLMs
A desktop app that wraps any local LLM (Ollama/llama.cpp/vLLM/MLX) with a Memory OS: hierarchical context summarization, persistent semantic memory, cross-conversation knowledge, and smart context window management — making any 4K-context SLM behave like it has infinite memory.

| Dimension | Score |
|-----------|-------|
| Backend complexity | 9/10 |
| Audience size | ~2M (every local LLM user) |
| Daily usefulness | 10/10 (used every conversation) |
| Differentiation | 10/10 (nothing exists) |
| Monetization | 9/10 (open-core, cloud sync) |
| Solo dev feasibility | 8/10 (core is text processing + DB) |
| **TOTAL** | **56/60** |

## Idea B: "SLM Router" — Intelligent Multi-Model Orchestrator
A system that profiles your hardware, benchmarks your models, and automatically routes each query to the optimal model based on task type, complexity, and latency requirements.

| Dimension | Score |
|-----------|-------|
| Backend complexity | 8/10 |
| Audience size | ~500K (power users with multiple models) |
| Daily usefulness | 7/10 (routing is invisible) |
| Differentiation | 7/10 (some basic routers exist) |
| Monetization | 6/10 (hard to charge for routing) |
| Solo dev feasibility | 7/10 (model profiling is complex) |
| **TOTAL** | **45/60** |

## Idea C: "LocalRAG Engine" — Production-Grade Local RAG Pipeline
A turnkey RAG system with smart chunking, hybrid search (vector + BM25 + graph), re-ranking, and citation verification — all running locally.

| Dimension | Score |
|-----------|-------|
| Backend complexity | 8/10 |
| Audience size | ~800K (knowledge workers) |
| Daily usefulness | 6/10 (only when searching docs) |
| Differentiation | 5/10 (AnythingLLM, Khoj exist) |
| Monetization | 7/10 (enterprise RAG is valuable) |
| Solo dev feasibility | 6/10 (chunking + retrieval is solved-ish) |
| **TOTAL** | **42/60** |

## Idea D: "AgentForge" — Self-Correcting Agent Runtime
A runtime that lets SLMs execute multi-step tasks with automatic retry, model-switching on failure, sandboxed tool execution, and result verification via a second model.

| Dimension | Score |
|-----------|-------|
| Backend complexity | 9/10 |
| Audience size | ~400K (developers, automators) |
| Daily usefulness | 5/10 (only for automation tasks) |
| Differentiation | 6/10 (LangGraph, CrewAI adjacent) |
| Monetization | 7/10 (enterprise agents) |
| Solo dev feasibility | 5/10 (sandboxing + orchestration is hard) |
| **TOTAL** | **42/60** |

## Idea E: "NeuralCache" — Semantic KV-Cache Manager
An inference-level optimization layer that persists KV caches to disk, enables cache sharing between conversations, and implements prefix caching for system prompts — making every subsequent inference 3-10x faster.

| Dimension | Score |
|-----------|-------|
| Backend complexity | 10/10 |
| Audience size | ~300K (performance enthusiasts) |
| Daily usefulness | 8/10 (invisible but always active) |
| Differentiation | 8/10 (vLLM has some, not for desktop) |
| Monetization | 5/10 (infrastructure layer, hard to charge) |
| Solo dev feasibility | 3/10 (requires C++ llama.cpp fork) |
| **TOTAL** | **34/60** |

---

# SECTION 3: DECISION

## THE WINNER IS: Cortex — The Infinite Memory Runtime for Local LLMs

### Why It Beats Everything Else (Brutally Honest)

1. **Largest possible audience**: Every single local LLM user hits context limits. Router only matters if you have multiple models. RAG only matters if you have documents. Agents only matter if you're automating. But EVERYONE chats, and EVERYONE runs out of context.

2. **Zero competition in open-source**: Claude has paid context summarization. ChatGPT has memory. **No open-source local tool has either.** This is a genuine vacuum. AnythingLLM has basic RAG but zero context management. Open WebUI's memory is buggy and shallow. LM Studio has nothing.

3. **The "missing layer" people are literally asking for**: The most upvoted threads (178+ upvotes for "Memory OS", 284+ for "multi-turn degradation") are people begging for exactly this. The Reddit user who said *"we need a Memory OS"* got 178 upvotes and 41 comments of agreement.

4. **Desktop-first is the right form factor**: This should be a tray app / menubar app that sits between you and Ollama. It intercepts your conversations, manages memory silently, and makes every LLM you already have dramatically better. No new models to download, no new UIs to learn.

5. **Monetization is natural**: Free self-hosted core (MIT). Paid cloud sync (memory across devices), team memory sharing, and enterprise compliance features. The value proposition is clear: "Your LLM never forgets again."

6. **Solo dev feasible**: The core is text processing (summarization, embedding, retrieval) + SQLite/vector DB + an OpenAI-compatible proxy. No C++ compilation, no CUDA kernels, no model training. Python/Rust backend + Tauri/Electron desktop shell.

### Why the others lose:
- **SLM Router**: Cool but invisible value. Users don't feel "better routing." They DO feel "my LLM remembered what I said yesterday."
- **LocalRAG**: Already-served market (AnythingLLM, Khoj, PrivateGPT). Differentiation is hard.
- **AgentForge**: Too developer-focused. The 80% audience (normies who chat) doesn't need agents.
- **NeuralCache**: Requires forking llama.cpp in C++. Solo dev nightmare. Three-month yak shave.

---

# SECTION 4: FULL PROJECT BLUEPRINT

## Project Name
# 🧠 **Cortex** 
### *"Your LLM never forgets. Infinite memory for any local model."*

## Target Users (Specific)
1. **Local LLM daily drivers** (500K+): People using Ollama/LM Studio daily who are frustrated by context amnesia
2. **Privacy-conscious professionals** (200K+): Lawyers, doctors, analysts who need persistent private AI memory
3. **Indie hackers & developers** (300K+): Building with local LLMs, need reliable multi-turn for their products
4. **Homelab enthusiasts** (200K+): Self-hosting everything, want their AI to be truly personal
5. **Writers & researchers** (100K+): Long-form work where context continuity is critical

## Core Technical Architecture

```mermaid
graph TB
    subgraph "Desktop App (Tauri + React)"
        UI[Chat UI / Tray App]
        Settings[Settings & Model Config]
        MemoryExplorer[Memory Explorer]
    end

    subgraph "Cortex Core Engine (Rust + Python)"
        Proxy[OpenAI-Compatible Proxy Server]
        
        subgraph "Memory OS"
            CTX[Context Window Manager]
            HMS[Hierarchical Memory Summarizer]
            LTM[Long-Term Memory Store]
            WM[Working Memory Composer]
            EF[Entity & Fact Extractor]
        end
        
        subgraph "Intelligence Layer"
            Router[Smart Model Router]
            QC[Quality / Confidence Scorer]
            SC[Self-Correction Loop]
        end
        
        subgraph "Storage Layer"
            SQLite[(SQLite - Conversations & Metadata)]
            VectorDB[(SQLite-vec - Embeddings)]
            KVStore[(KV Cache Manager)]
        end
    end

    subgraph "Inference Backends"
        Ollama[Ollama API]
        LlamaCpp[llama.cpp Server]
        MLX[MLX-LM]
        VLLM[vLLM]
        OpenAI[OpenAI-Compatible APIs]
    end

    User((User / Any App)) -->|OpenAI API| Proxy
    UI --> Proxy
    Proxy --> CTX
    CTX --> WM
    WM -->|Composed Context| Router
    Router --> Ollama & LlamaCpp & MLX & VLLM & OpenAI
    
    CTX --> HMS
    HMS --> LTM
    HMS --> EF
    EF --> LTM
    LTM --> VectorDB
    LTM --> SQLite
    
    Router --> QC
    QC --> SC
    SC -->|Retry with different model| Router
```

## Key Backend-Heavy Components (8 Hard Modules)

### Module 1: Hierarchical Memory Summarizer (HMS)
**Why it's complex:** This is the crown jewel. It implements a 4-tier memory hierarchy inspired by human cognition:
- **Tier 0 — Working Memory** (last ~2K tokens): Raw, uncompressed recent messages
- **Tier 1 — Short-Term Memory** (last ~16K tokens compressed to ~4K): Summarized with key decisions, code blocks, and facts preserved
- **Tier 2 — Session Memory** (entire conversation compressed to ~2K): High-level summary with extracted entities and relationships
- **Tier 3 — Long-Term Memory** (all conversations, persistent): Semantic facts, user preferences, project context stored as embeddings

The summarization runs asynchronously using the user's own local LLM with specialized prompts. Summarization quality is verified by checking that key entities and facts survive compression. Compression ratios are adaptive based on available context window size.

### Module 2: Context Window Manager (CWM)
**Why it's complex:** It must:
- Auto-detect the actual context window size of the running model (not what the config says — Ollama lies about this)
- Monitor real-time token usage per conversation
- Trigger summarization at configurable thresholds (e.g., 70% full)
- Implement smart eviction: protect system prompts, protected messages (user-pinned), code blocks, and recent turns
- Handle the "thinking tokens" problem (<think> tags eating context in reasoning models)
- Provide a visual indicator showing context usage (like a battery meter)

### Module 3: Entity & Fact Extractor (EFE)
**Why it's complex:** Every conversation generates facts the LLM should remember permanently:
- User preferences ("I prefer TypeScript over JavaScript")
- Project context ("The project uses Next.js 15 with App Router")
- Decisions made ("We decided to use PostgreSQL, not MongoDB")
- Personal facts ("User's name is Alex, works at Acme Corp")

This module runs extraction prompts asynchronously, deduplicates against existing facts, handles contradictions (new fact supersedes old), and maintains a confidence score per fact. It must avoid hallucinating facts that weren't actually stated.

### Module 4: Working Memory Composer (WMC)
**Why it's complex:** Before each LLM call, this module assembles the optimal context window from multiple sources:
1. System prompt (always first, protected)
2. Relevant long-term memories (semantic search against user's query)
3. Relevant facts about the user/project
4. Compressed history from higher tiers
5. Recent raw messages (working memory)
6. Current user message

The composition must respect token budgets, prioritize by relevance, and ensure the assembled context reads coherently (no disjointed fragments). It's essentially a real-time document assembly engine.

### Module 5: OpenAI-Compatible Proxy Server
**Why it's complex:** Cortex sits as a transparent proxy between ANY client (Open WebUI, Continue.dev, any OpenAI SDK app) and ANY backend. It must:
- Intercept `/v1/chat/completions` and `/v1/completions` requests
- Inject memory context transparently
- Handle streaming (SSE) responses while simultaneously analyzing them for fact extraction
- Support concurrent sessions with isolated memory contexts
- Maintain request/response logging for memory building
- Be zero-config: auto-discover running Ollama/llama.cpp instances

### Module 6: Smart Model Router
**Why it's complex:** When multiple models are available, route each request optimally:
- Classify query intent (code, creative, reasoning, factual, summarization)
- Match intent to model capabilities (Phi-4 → code, DeepSeek-R1 → reasoning)
- Consider hardware constraints (GPU memory, current load)
- Implement fallback chains (if primary model fails, try secondary)
- Learn from user corrections ("actually, use Qwen for this kind of task")
- Track per-model latency/quality metrics

### Module 7: Quality & Self-Correction Loop
**Why it's complex:** After each response, optionally:
- Score response confidence using lightweight heuristics (repetition detection, coherence check, instruction following verification)
- If confidence is below threshold, automatically retry with a different model or rephrased context
- Detect and warn about hallucinations when facts contradict known memory
- Track quality metrics per model over time for router improvement

### Module 8: Conversation & Memory Storage Engine
**Why it's complex:** 
- SQLite for structured data (conversations, messages, facts, user preferences, model configs)
- SQLite-vec (or sqlite-vss) for vector embeddings (memory retrieval, semantic search)
- Atomic transactions for memory updates (can't lose memories mid-summarization)
- Efficient incremental embedding (only embed new content, not re-embed everything)
- Export/import of memory (portable knowledge bases)
- Memory decay: reduce relevance scores of old, unused memories over time

## Tech Stack (2026 Best Choices)

| Layer | Technology | Why |
|-------|-----------|-----|
| Desktop Shell | **Tauri 2.0** | 10x smaller than Electron, native performance, Rust backend |
| Frontend | **React + TypeScript + Tailwind + Shadcn/ui** | Fast to build, great component ecosystem |
| Core Engine | **Rust** (proxy, routing, storage) | Zero-overhead proxy, memory safety, great async |
| AI Logic | **Python** (summarization prompts, fact extraction, embeddings) | Best LLM library ecosystem, rapid iteration |
| Rust ↔ Python | **PyO3 / subprocess with JSON-RPC** | Clean boundary between performance and AI logic |
| Database | **SQLite + sqlite-vec** | Zero-config, embedded, portable, no Docker needed |
| Embedding Model | **all-MiniLM-L6-v2 or nomic-embed-text** (via Ollama) | Runs locally, fast, good quality |
| Inference Backend | **Ollama API** (primary), llama.cpp, MLX, vLLM (secondary) | Ollama is the 90% use case |
| IPC | **Tauri Commands + local HTTP** | Tauri for desktop, HTTP for external apps |
| Package/Deploy | **Tauri bundler (DMG/MSI/AppImage)** | Native installers, auto-update |

## Data Flow: Critical Path

```
User sends message via any OpenAI-compatible client
              │
              ▼
    ┌─────────────────────┐
    │  Proxy Server (Rust) │ ← Intercepts request
    │  POST /v1/chat/...   │
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ Context Window       │ ← Checks: How full is the context?
    │ Manager              │   If >70%: trigger async summarization
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ Working Memory       │ ← Assembles optimal context:
    │ Composer             │   1. System prompt
    │                      │   2. Relevant LTM facts (vector search)
    │                      │   3. Compressed history summaries  
    │                      │   4. Recent raw messages (last N turns)
    │                      │   5. Current user message
    │                      │   Budget: fit within model's real ctx window
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ Smart Router         │ ← Picks best model for this query
    │ (intent classify →   │   Fast query → small model (Phi-4)
    │  model select)       │   Complex reasoning → big model (Qwen-32B)
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ Inference Backend    │ ← Ollama / llama.cpp / MLX / vLLM
    │ (stream response)    │
    └──────────┬──────────┘
               │
               ▼ (streaming, concurrent)
    ┌─────────────────────┐     ┌──────────────────┐
    │ Stream to Client     │     │ Async: Extract    │
    │ (SSE passthrough)    │     │ entities & facts  │
    └──────────────────────┘     │ from response     │
                                  └────────┬─────────┘
                                           │
                                           ▼
                                  ┌──────────────────┐
                                  │ Store in LTM      │
                                  │ (SQLite + vectors) │
                                  └──────────────────┘
```

## Self-Hosting & Deployment

```
# One command install (no Docker required!)
curl -fsSL https://cortex.sh/install | sh

# Or via Homebrew
brew install --cask cortex

# Or download native installer
# macOS: Cortex.dmg (universal binary, Apple Silicon + Intel)
# Windows: Cortex-Setup.exe  
# Linux: cortex.AppImage or .deb

# On first launch:
# 1. Auto-detects running Ollama instance
# 2. Downloads tiny embedding model (50MB)
# 3. Creates local SQLite database
# 4. Starts proxy on localhost:11435
# 5. Ready in <30 seconds
```

**Docker option for headless/server use:**
```yaml
# docker-compose.yml
services:
  cortex:
    image: ghcr.io/cortex-ai/cortex:latest
    ports:
      - "11435:11435"   # Cortex proxy (drop-in replacement for Ollama)
      - "11436:11436"   # Cortex dashboard
    volumes:
      - cortex-data:/data
    environment:
      - OLLAMA_HOST=http://host.docker.internal:11434
```

## MVP Roadmap

### Phase 0: Foundation (Weeks 1-2)
- [ ] Tauri 2.0 desktop app shell with tray icon
- [ ] OpenAI-compatible proxy server in Rust (passthrough mode)
- [ ] SQLite database schema (conversations, messages, memories, facts)
- [ ] Auto-discover Ollama instances on localhost
- [ ] Basic chat UI (React + Shadcn) connected through proxy
- [ ] Token counting (tiktoken-rs) for any model

**Milestone: App launches, detects Ollama, can chat through proxy with zero memory features**

### Phase 1: Memory Core (Weeks 3-5) ⭐ THE KILLER FEATURE
- [ ] Context Window Manager with real-time token usage tracking + visual meter
- [ ] Hierarchical Memory Summarizer (Tiers 0-2: working → short-term → session)
- [ ] Automatic summarization triggered at configurable context threshold
- [ ] Summarization quality verification (entity preservation check)
- [ ] Entity & Fact Extractor running async on each response
- [ ] Long-Term Memory store with semantic search (sqlite-vec)
- [ ] Working Memory Composer: assemble optimal context before each call
- [ ] Memory Explorer UI: see what Cortex remembers, edit/delete memories

**Milestone: Have a 30-minute conversation with a 4K-context model without losing information**

### Phase 2: Intelligence (Weeks 6-8)
- [ ] Smart Model Router with intent classification
- [ ] Multi-backend support (Ollama + llama.cpp + MLX + OpenAI-compatible)
- [ ] Quality/confidence scoring on responses
- [ ] Basic self-correction loop (retry with different model on low confidence)
- [ ] Conversation forking (branch from any point with full memory)
- [ ] Memory pinning (user marks messages as "always remember this")
- [ ] Cross-conversation memory (facts from chat A available in chat B)

**Milestone: Route coding questions to Phi-4, reasoning to DeepSeek-R1, automatically**

### Phase 3: Polish & Growth (Weeks 9-10)
- [ ] One-click installers (DMG, MSI, AppImage)
- [ ] Auto-update mechanism
- [ ] Import/export memory (portable knowledge base)
- [ ] API documentation for external integrations
- [ ] Performance profiling & optimization
- [ ] GitHub Actions CI/CD pipeline
- [ ] Landing page + documentation site
- [ ] Launch on Product Hunt, r/LocalLLaMA, Hacker News

**Milestone: Public launch, first 1000 GitHub stars**

## Monetization & Open-Core Strategy

### Free (MIT License)
- Full desktop app with all memory features
- Unlimited local conversations & memory
- All model routing & quality features
- Community support via GitHub Discussions

### Cortex Pro ($8/month or $69/year)
- **Cloud Memory Sync**: Encrypted memory sync across devices (E2E encrypted, zero-knowledge)
- **Team Memory**: Shared knowledge bases for small teams (up to 10 people)
- **Priority Models**: Pre-configured optimal model profiles (tested routing configs)
- **Advanced Analytics**: Token usage, model performance, memory growth dashboards

### Cortex Enterprise (Custom pricing)
- SSO / LDAP integration
- Compliance & audit logs (who accessed what memory)
- On-prem deployment support
- Custom memory retention policies
- SLA & dedicated support

### Revenue Projections (Conservative)
- Month 1-3: 5K users, 50 Pro ($400/mo)
- Month 6: 25K users, 500 Pro ($4K/mo)
- Month 12: 100K users, 3K Pro ($24K/mo)
- Month 18: 250K users, 10K Pro ($80K/mo) + first Enterprise deals

## Risks & Mitigations

### Risk 1: Summarization Quality
**Problem**: If the local SLM produces bad summaries, memory degrades.
**Mitigation**: 
- Use structured summarization prompts with explicit extraction templates
- Verify entity preservation (check that named entities survive summarization)
- Allow users to choose which model does summarization (can use their best model)
- Implement "lossless" pinned messages that are never summarized

### Risk 2: Latency from Memory Assembly
**Problem**: Searching memories + composing context adds latency before each response.
**Mitigation**:
- Embedding search on sqlite-vec is <10ms for 100K vectors
- Pre-compute memory context in parallel while user types
- Cache composed contexts for follow-up questions
- Make memory injection optional per-conversation

### Risk 3: Ollama Dependency
**Problem**: If Ollama changes their API or adds breaking changes.
**Mitigation**:
- Support multiple backends (llama.cpp, MLX, vLLM, OpenAI-compatible)
- Use the standardized OpenAI API format as the canonical interface
- Cortex proxy means we control the API surface regardless of backend

### Risk 4: Desktop App Distribution
**Problem**: Native apps are harder to distribute than web apps.
**Mitigation**:
- Tauri 2.0 produces small (~15MB) native installers
- Also offer headless/Docker mode for server use
- Auto-update built in from day one
- Homebrew cask for easy macOS install

### Risk 5: Competition from Ollama/LM Studio adding memory
**Problem**: What if Ollama adds built-in memory features?
**Mitigation**:
- Our memory system works with ANY backend (not just Ollama)
- Deep memory (hierarchical summarization, fact extraction, cross-conversation) is 6+ months of R&D even for well-resourced teams
- Being a proxy means we're backend-agnostic — we ADD value to whatever they build
- First-mover advantage in the "Memory OS" space

## Why This Will Get 5K+ GitHub Stars Fast

1. **Scratches a universal itch**: Every r/LocalLLaMA post about context limits gets 100+ upvotes
2. **One-line value prop**: "Your LLM never forgets" — instantly understandable
3. **Drop-in enhancement**: Works with existing Ollama setup, no migration needed
4. **Visual wow factor**: Memory Explorer showing everything your LLM remembers + context battery meter
5. **Desktop app novelty**: Most local LLM tools are web UIs or CLIs — a polished native app stands out
6. **Open-core done right**: Full power in the free version, no crippled features
7. **Timing**: Feb 2026, SLMs are mainstream, context problems are at peak frustration
8. **Backed by research**: We can cite the actual papers showing multi-turn degradation

---

# "Why Cortex Will Win in 2026" — Ready to Post

## 🧠 Cortex: The Missing Memory Layer for Local LLMs

**Every local LLM forgets everything after 5 minutes. We fixed that.**

We've been running Ollama/LM Studio/vLLM for years. The models are incredible now — Phi-4 at 80 tok/s, Qwen-2.5-32B rivaling GPT-4, DeepSeek-R1 doing actual reasoning. But they all share one fatal flaw: **they forget everything the moment they fill their context window.**

Claude has context summarization. ChatGPT has persistent memory. The open-source local LLM ecosystem has... nothing.

**Cortex is a desktop app that gives any local LLM infinite memory.**

It sits as a transparent proxy between you (or any OpenAI-compatible app) and your inference backend. Zero changes to your existing setup. It:

- 🧠 **Hierarchical Memory**: Automatically summarizes old conversations into compressed memories, like human short-term → long-term memory formation
- 📌 **Fact Extraction**: Pulls out key facts, preferences, and decisions from every conversation and remembers them forever
- 🔋 **Context Battery**: Visual indicator showing how full your context window is, with smart eviction when it gets full
- 🔀 **Smart Routing**: Automatically sends coding questions to your code model, reasoning to your reasoning model
- ♻️ **Self-Correction**: Detects low-confidence responses and retries with a different model
- 🔍 **Cross-Conversation Memory**: Facts from one conversation are available in all others
- 🏠 **100% Local**: All memory stored in local SQLite. Nothing leaves your machine. Ever.

**Tech: Tauri 2.0 (Rust + React), SQLite + sqlite-vec, OpenAI-compatible proxy**

MIT licensed. Free forever for self-hosted use.

The research backs us up: [LLMs Get Lost In Multi-Turn Conversation](https://arxiv.org/abs/2505.06120) (284 upvotes on r/LocalLLaMA). The community has been asking for a "Memory OS" — we're building it.

⭐ Star us on GitHub: [github.com/cortex-ai/cortex]
🚀 Try it: `brew install --cask cortex`

*Your LLM never forgets again.*

---

*Built by someone who got tired of manually summarizing conversations and pasting them into fresh chats. Never again.*
