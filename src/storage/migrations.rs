use anyhow::Result;
use tracing::info;

use super::Database;

/// Run all database migrations in order.
pub fn run_migrations(db: &Database) -> Result<()> {
    db.with_conn(|conn| {
        // Create migration tracking table
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS _migrations (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );",
        )?;

        let applied: Vec<String> = {
            let mut stmt = conn.prepare("SELECT name FROM _migrations ORDER BY id")?;
            let rows: Vec<String> = stmt.query_map([], |row| row.get(0))?
                .filter_map(|r| r.ok())
                .collect();
            rows
        };

        let migrations: Vec<(&str, &str)> = vec![
            ("001_initial_schema", MIGRATION_001),
            ("002_add_embeddings", MIGRATION_002),
        ];

        for (name, sql) in migrations {
            if !applied.contains(&name.to_string()) {
                info!("Running migration: {}", name);
                conn.execute_batch(sql)?;
                conn.execute(
                    "INSERT INTO _migrations (name, applied_at) VALUES (?1, datetime('now'))",
                    rusqlite::params![name],
                )?;
            }
        }

        Ok(())
    })
}

const MIGRATION_001: &str = r#"
-- Conversations table
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'Untitled',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0
);

-- Messages table
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('system', 'user', 'assistant', 'memory')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    token_count INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, created_at);

-- Memory summaries table
CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    tier TEXT NOT NULL CHECK(tier IN ('short_term', 'session', 'long_term')),
    content TEXT NOT NULL,
    messages_covered INTEGER NOT NULL DEFAULT 0,
    token_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_summaries_conversation_tier ON summaries(conversation_id, tier);

-- Facts table (extracted knowledge)
CREATE TABLE IF NOT EXISTS facts (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    content TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('preference', 'project', 'decision', 'personal', 'technical', 'instruction', 'other')),
    confidence REAL NOT NULL DEFAULT 0.5,
    source_message_id TEXT,
    created_at TEXT NOT NULL,
    last_accessed TEXT NOT NULL,
    access_count INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_facts_conversation ON facts(conversation_id);
CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category);
CREATE INDEX IF NOT EXISTS idx_facts_access ON facts(access_count DESC, confidence DESC);
"#;

const MIGRATION_002: &str = r#"
-- Embeddings table for vector search (future: replace with sqlite-vec)
CREATE TABLE IF NOT EXISTS embeddings (
    id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL CHECK(source_type IN ('message', 'fact', 'summary')),
    source_id TEXT NOT NULL,
    embedding BLOB,
    dimensions INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT 'nomic-embed-text',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_embeddings_source ON embeddings(source_type, source_id);
"#;
