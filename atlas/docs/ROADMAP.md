# Atlas — MVP Roadmap

## Phase 0: Foundation (Week 1)

### Goals
- Monorepo structure, CI/CD, dev environment
- Core data models and configuration
- Database schemas and migrations

### Deliverables
- [ ] Project scaffolding with Poetry/pyproject.toml
- [ ] Docker Compose for local dev (Postgres, Qdrant, Redis, Neo4j)
- [ ] Core models: SourceDocument, Chunk, Tenant, User
- [ ] Configuration management (env-based, secrets via Vault/env vars)
- [ ] Database migrations (Alembic)
- [ ] Logging, error handling, health checks
- [ ] CI pipeline (lint, type-check, test)

---

## Phase 1: Ingestion Pipeline (Weeks 2-3)

### Goals
- Ingest GitHub data (repos, PRs, comments, commits)
- Event queue for decoupled processing
- Bulk historical import + real-time webhook updates

### Week 2
- [ ] GitHub OAuth integration
- [ ] GitHub REST API client (repos, PRs, PR comments, commits)
- [ ] GitHub webhook receiver (push, pull_request, issue_comment)
- [ ] Source document normalizer
- [ ] Redis Streams event queue (producer + consumer)
- [ ] Bulk import CLI tool

### Week 3
- [ ] Jira integration (tickets, comments, epics, sprints)
- [ ] Jira webhook receiver
- [ ] Slack integration (channels, threads, reactions)
- [ ] Slack Events API handler
- [ ] Channel selection logic (#engineering, #architecture, #incidents)
- [ ] Rate limiting + retry logic for all APIs
- [ ] Integration tests for each ingester

### Stretch
- [ ] Confluence/Notion doc ingester
- [ ] Google Docs integration

---

## Phase 2: Processing Layer (Weeks 4-5)

### Goals
- Semantic chunking per content type
- Rich metadata extraction
- Embedding pipeline with Qdrant
- Basic knowledge graph in Neo4j

### Week 4
- [ ] Chunking strategies:
  - Code: by function/class (using tree-sitter)
  - PRs: title+description as one chunk, each review thread separate
  - Slack: full thread as one chunk
  - Docs: by H2/H3 section
  - Tickets: whole ticket as one chunk
- [ ] Metadata extractor (author, timestamp, repo, tags, linked entities)
- [ ] Embedding pipeline (Voyage AI / OpenAI text-embedding-3-large)
- [ ] Qdrant collection setup with metadata indexing
- [ ] Batch embedding processor

### Week 5
- [ ] Entity linker (PR ↔ ticket ↔ Slack thread resolution)
  - Regex-based: "PR #1234", "ENG-402", "@username"
  - Fuzzy matching: "the auth refactor" → find matching PRs
  - Embedding similarity for ambiguous references
- [ ] Temporal tagger
  - Staleness score based on age + file churn + superseding content
  - "is_likely_outdated" flag computation
- [ ] Neo4j graph builder
  - Nodes: Person, Repository, Service, Decision, Incident, Ticket, PR, Document
  - Edges: authored, reviewed, closes, modifies, references, supersedes, depends_on
- [ ] Processing pipeline integration tests

---

## Phase 3: Context Assembly Engine (Weeks 6-7)

### Goals
- Query classification and decomposition
- Multi-source retrieval planning
- Full-document expansion
- Token budget management

### Week 6
- [ ] Query analyzer / classifier:
  - "why" → decisions + history
  - "how" → code + docs + examples
  - "who" → graph traversal (expertise finder)
  - "what broke" → incidents + postmortems
  - "where is" → code navigation
- [ ] Retrieval planner (generates a plan of what to fetch)
- [ ] Vector search executor (Qdrant with metadata filtering)
- [ ] Graph search executor (Neo4j Cypher queries)
- [ ] Keyword search executor (PostgreSQL full-text)

### Week 7
- [ ] Multi-source result ranker (relevance × recency × entity overlap)
- [ ] Full-document expander
  - If a PR chunk matches, load the entire PR (title + description + key comments)
  - If a Slack message matches, load the entire thread
- [ ] Token budget manager
  - Target: 150K tokens (of 200K window)
  - Priority: recency, relevance score, entity overlap
  - Graceful degradation when budget exceeded
- [ ] Context caching (Redis, keyed on query embedding similarity)
- [ ] Assembly integration tests with mock data

---

## Phase 4: Reasoning Layer (Week 8)

### Goals
- LLM integration with streaming
- Query routing (Opus vs Sonnet)
- Citation builder and confidence scoring

### Deliverables
- [ ] Claude API client (Anthropic SDK, async)
- [ ] Model router:
  - Complexity classifier (query length, type, expected reasoning depth)
  - Opus for: architecture questions, debugging, cross-service analysis
  - Sonnet for: factual lookups, code location, simple "who" queries
- [ ] System prompt builder (company-aware, date-aware)
- [ ] Streaming response handler (SSE)
- [ ] Source citation extractor
  - Parse model output for PR numbers, ticket IDs, doc names
  - Build clickable source links
- [ ] Confidence scorer
  - High: multiple corroborating sources, recent data
  - Medium: single source or older data
  - Low: no good sources found, model is inferring
- [ ] Response formatting (Markdown with collapsible sources)

---

## Phase 5: Slack Bot + API (Week 9)

### Goals
- Production Slack bot with /ask command
- REST + streaming API
- First internal deployment

### Deliverables
- [ ] Slack app manifest + bot setup
- [ ] `/ask` slash command handler
- [ ] Threaded response with streaming updates
- [ ] Citation formatting for Slack (mrkdwn)
- [ ] FastAPI REST endpoints:
  - POST /api/v1/query (sync + streaming)
  - GET /api/v1/sources/{query_id}
  - POST /api/v1/feedback
- [ ] API key authentication
- [ ] Rate limiting per user/tenant
- [ ] Deploy to internal team, dogfood for 1 week

---

## Phase 6: Security + Multi-Tenancy (Weeks 10-11)

### Goals
- Full permission model
- Multi-tenant data isolation
- Audit logging
- Admin onboarding UI

### Week 10
- [ ] Permission resolver
  - GitHub: check user's repo access via API
  - Jira: check user's project access
  - Slack: check channel membership
- [ ] Retrieval-time permission filtering
  - Every chunk carries permission metadata
  - Filter before context assembly
- [ ] Tenant isolation
  - Separate Qdrant collections per tenant
  - Separate Neo4j databases per tenant
  - PostgreSQL row-level security or schema isolation

### Week 11
- [ ] Audit log system
  - Every query logged with: user, timestamp, retrieved docs, response hash
  - Queryable via admin API
- [ ] Admin onboarding flow:
  - Connect GitHub org → select repos
  - Connect Jira project → select boards
  - Connect Slack workspace → select channels
  - Trigger initial ingestion
- [ ] Data retention policies
- [ ] API key management (create, rotate, revoke)

---

## Phase 7: Production Hardening (Weeks 12-14)

### Goals
- On-prem deployment package
- Monitoring and alerting
- Performance optimization
- SOC 2 preparation

### Deliverables
- [ ] Helm chart for Kubernetes deployment
- [ ] Docker Compose for on-prem (single-machine)
- [ ] Prometheus metrics:
  - Query latency (p50, p95, p99)
  - Ingestion lag
  - Embedding queue depth
  - Cache hit rate
  - LLM token usage + cost
- [ ] Grafana dashboards
- [ ] Alerting rules (PagerDuty/OpsGenie)
- [ ] Load testing (target: 100 concurrent queries)
- [ ] Query result caching optimization
- [ ] Embedding batch processing optimization
- [ ] SOC 2 Type I checklist:
  - [ ] Access controls documented
  - [ ] Encryption at rest + in transit
  - [ ] Audit logs
  - [ ] Incident response plan
  - [ ] Data retention policy

---

## Phase 8: First Customer (Weeks 15-16)

### Goals
- Deploy to first paying customer
- 10-minute onboarding experience
- The jaw-dropping demo

### The Demo Script
1. Connect customer's GitHub org (2 min)
2. Connect their Jira project (2 min)
3. Connect Slack workspace, select 3 channels (3 min)
4. Wait for initial ingestion (~3 min for small org)
5. Ask: "Why does the payments service have its own user table?"
6. Watch their jaw drop when Atlas returns the answer with PR #, ticket ID, and Slack thread date

### Pricing
- $50/seat/month
- Minimum 20 seats ($1,000/mo minimum)
- Enterprise tier: on-prem + SSO + SLA → custom pricing
