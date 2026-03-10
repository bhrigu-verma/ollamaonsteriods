# Atlas — Internal Developer Copilot

An org-wide engineering knowledge system that unifies repos, PRs, tickets, Slack threads, and documentation into a single queryable intelligence layer.

## Quick Start

```bash
# 1. Install dependencies
poetry install

# 2. Start infrastructure
docker compose up -d

# 3. Configure environment
cp config/.env.example .env
# Edit .env with your API keys

# 4. Run database migrations
poetry run alembic upgrade head

# 5. Start the server
poetry run uvicorn src.interfaces.api.main:app --reload --port 8000

# 6. Start the Slack bot (separate process)
poetry run python -m src.interfaces.slack_bot.app
```

## Architecture

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full system design.

## Roadmap

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for the week-by-week plan.

## Project Structure

```
atlas/
├── src/
│   ├── core/               # Shared models, config, database, logging
│   ├── ingestion/          # Data source connectors
│   │   ├── github/         # GitHub repos, PRs, commits
│   │   ├── jira/           # Tickets, epics, sprints
│   │   ├── slack/          # Channels, threads
│   │   ├── confluence/     # Wiki pages
│   │   └── queue/          # Event queue (Redis Streams)
│   ├── processing/         # Data processing pipeline
│   │   ├── chunking/       # Semantic chunking strategies
│   │   ├── embedding/      # Vector embedding pipeline
│   │   ├── entity_linking/ # Cross-reference resolution
│   │   ├── temporal/       # Staleness scoring
│   │   └── graph/          # Knowledge graph builder
│   ├── context_assembly/   # Query → context pipeline
│   ├── reasoning/          # LLM integration layer
│   ├── interfaces/         # External interfaces
│   │   ├── api/            # FastAPI REST + streaming
│   │   ├── slack_bot/      # Slack bot
│   │   └── web/            # Admin UI (Next.js)
│   └── security/           # Auth, permissions, audit
├── tests/
├── infrastructure/
│   ├── docker/             # Dockerfiles
│   ├── kubernetes/         # Helm charts
│   └── monitoring/         # Prometheus, Grafana
├── config/                 # Environment configs
├── scripts/                # CLI tools, migrations
└── docs/                   # Architecture, runbooks
```

## License

Proprietary — All rights reserved.
