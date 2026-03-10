# Atlas — Internal Developer Copilot

## System Architecture

> Atlas is an org-wide engineering knowledge system that unifies repos, PRs, tickets,
> Slack threads, and documentation into a single queryable intelligence layer.
> It answers questions grounded in *how your company actually works* — not generic docs.

---

## Three Core Differentiators

| # | Differentiator | Why It Matters |
|---|---------------|---------------|
| 1 | **Org-wide context** | Repos + PRs + tickets + Slack + docs, all unified and cross-linked |
| 2 | **Temporal awareness** | Knows that a 2-year-old decision may be superseded; scores staleness |
| 3 | **Full-document reasoning** | Loads complete PRs/threads/docs into 200K context — not 500-token snippets |

---

## High-Level Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                     INGESTION LAYER                         │
│                                                             │
│  GitHub ─┐                                                  │
│  Jira ───┤                                                  │
│  Slack ──┼──▶ Source Adapters ──▶ Normalizer ──▶ Event Queue │
│  Conf. ──┤                       (unified     (Redis Streams │
│  Notion ─┘                        schema)      or Kafka)     │
└────────────────────────┬────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────┐
│                    PROCESSING LAYER                         │
│                                                             │
│  ┌───────────┐  ┌──────────────┐  ┌───────────────────────┐ │
│  │ Semantic   │  │ Entity       │  │ Temporal Tagger       │ │
│  │ Chunker    │──▶ Linker       │──▶ (staleness scoring)   │ │
│  └───────────┘  └──────────────┘  └───────────┬───────────┘ │
│                                                │             │
│  ┌───────────┐  ┌──────────────┐               │             │
│  │ Embedder  │◀─┤ Metadata     │◀──────────────┘             │
│  │ (Voyage)  │  │ Extractor    │                             │
│  └─────┬─────┘  └──────────────┘                             │
│        │                                                     │
│        ▼                                                     │
│  ┌───────────┐  ┌──────────────┐                             │
│  │ Qdrant    │  │ Neo4j        │                             │
│  │ (vectors) │  │ (knowledge   │                             │
│  └───────────┘  │  graph)      │                             │
│                 └──────────────┘                             │
└────────────────────────┬────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────┐
│                CONTEXT ASSEMBLY ENGINE                      │
│                                                             │
│  Query ──▶ Query Analyzer ──▶ Retrieval Planner             │
│                                    │                        │
│             ┌──────────────────────┼──────────────┐         │
│             │                      │              │         │
│             ▼                      ▼              ▼         │
│         Vector Search      Graph Traversal   Keyword Search │
│             │                      │              │         │
│             └──────────────────────┼──────────────┘         │
│                                    ▼                        │
│                        Full-Document Expander               │
│                                    │                        │
│                                    ▼                        │
│                        Token Budget Manager                 │
│                          (150K target)                      │
└────────────────────────┬────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────┐
│                    REASONING LAYER                          │
│                                                             │
│  ┌───────────────┐  ┌──────────────┐  ┌──────────────────┐ │
│  │ LLM Router    │  │ Response     │  │ Confidence       │ │
│  │ (Opus/Sonnet) │──▶ Formatter    │──▶ Scorer           │ │
│  └───────────────┘  └──────────────┘  └──────────────────┘ │
│                                                             │
│  ┌───────────────┐  ┌──────────────────────────────────┐   │
│  │ Streaming     │  │ Source Citation Builder           │   │
│  │ Response      │  │ (PR #, ticket ID, Slack thread)  │   │
│  └───────────────┘  └──────────────────────────────────┘   │
└────────────────────────┬────────────────────────────────────┘
                         │
                         ▼
┌─────────────────────────────────────────────────────────────┐
│                    INTERFACE LAYER                          │
│                                                             │
│  ┌──────────┐  ┌──────────────┐  ┌────────┐  ┌──────────┐ │
│  │ Slack Bot │  │ VS Code Ext. │  │ Web UI │  │ REST API │ │
│  └──────────┘  └──────────────┘  └────────┘  └──────────┘ │
└─────────────────────────────────────────────────────────────┘
```

---

## Data Model

### Source Document (Normalized)

Every piece of ingested content becomes a `SourceDocument`:

```
SourceDocument:
  id:              UUID
  tenant_id:       UUID              # data isolation
  source_type:     SourceType        # github_pr, jira_ticket, slack_thread, ...
  source_id:       str               # PR-1847, ENG-402, etc.
  source_url:      str
  title:           str
  content:         str               # full text
  author:          str
  created_at:      datetime
  updated_at:      datetime
  metadata:        dict              # source-specific fields
  permissions:     list[Permission]  # who can see this
  linked_entities: list[EntityRef]   # cross-references
```

### Chunk

```
Chunk:
  id:              UUID
  document_id:     UUID → SourceDocument
  tenant_id:       UUID
  content:         str
  chunk_type:      ChunkType          # function, pr_description, thread, section, ticket
  embedding:       vector[1024]
  metadata:        ChunkMetadata
    source_type:   SourceType
    source_id:     str
    author:        str
    timestamp:     datetime
    age_days:      int
    repo:          str | None
    tags:          list[str]
    staleness:     StalenessScore
    linked_entities: list[EntityRef]
```

### Knowledge Graph Nodes

```
Person       ──authored──▶   PR
Person       ──reviewed──▶   PR
Person       ──created──▶    Ticket
PR           ──closes──▶     Ticket
PR           ──modifies──▶   Service
Ticket       ──blocks──▶     Ticket
SlackThread  ──references──▶ PR | Ticket | Service
Decision     ──supersedes──▶ Decision
Incident     ──caused_by──▶  Service
Incident     ──resolved_by──▶ PR
Service      ──depends_on──▶ Service
Document     ──describes──▶  Service
```

---

## Security Architecture

### Data Isolation (Multi-Tenant)

```
Tenant A:
  Qdrant collection: tenant_a_vectors
  Neo4j database:    tenant_a
  PostgreSQL schema: tenant_a
  Redis namespace:   tenant_a:*

Tenant B:
  (completely separate — zero data mixing)
```

### Permission Enforcement

Every query goes through:
1. **Authenticate** — verify JWT / API key
2. **Resolve permissions** — call GitHub/Jira APIs to get user's actual access
3. **Filter at retrieval** — Qdrant metadata filter: `source_permissions CONTAINS user_id`
4. **Post-filter** — double-check no unauthorized chunks leaked through
5. **Audit log** — record query, user, retrieved doc IDs, response hash

### Encryption

- At rest: AES-256 for all stored data
- In transit: TLS 1.3 everywhere
- API keys: hashed with bcrypt, never stored plain
- Customer data: never leaves their VPC in on-prem mode

---

## Deployment Modes

### Cloud (Multi-Tenant SaaS)
- Kubernetes on AWS/GCP
- Shared infrastructure, isolated data
- Atlas manages everything

### On-Prem / VPC (Enterprise)
- Helm chart or Docker Compose
- Customer provides compute
- Only outbound call: Anthropic API (can be proxied)
- All data stays in customer's network

---

## Cost Model

| Component | Per-Query Cost | Monthly (1000 queries/day) |
|-----------|---------------|---------------------------|
| Opus (complex) | ~$0.15 | $2,250 |
| Sonnet (simple) | ~$0.01 | $150 |
| Embeddings | ~$0.001 | $15 |
| Qdrant | fixed | $200 |
| Neo4j | fixed | $300 |
| Total blended | ~$0.05 | ~$1,500 |
| Revenue (50 seats × $50) | | $2,500 |
| **Gross margin** | | **~40%** |

Route 70% of queries to Sonnet → margin improves to ~55%.

---

## MVP Roadmap

See `docs/ROADMAP.md` for the detailed week-by-week plan.
