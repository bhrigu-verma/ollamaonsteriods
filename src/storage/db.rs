use anyhow::Result;
use chrono::Utc;
use rusqlite::{params, Connection};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tracing::{debug, info};

use crate::memory::types::{
    Conversation, Fact, FactCategory, MemorySummary, MemoryTier, Message, Role,
};

use super::migrations;

/// Thread-safe SQLite database wrapper.
#[derive(Clone)]
pub struct Database {
    conn: Arc<Mutex<Connection>>,
}

impl Database {
    /// Open or create the Cortex database
    pub fn open(path: &PathBuf) -> Result<Self> {
        // Ensure parent directory exists
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }

        let conn = Connection::open(path)?;

        // Performance pragmas
        conn.execute_batch(
            "PRAGMA journal_mode = WAL;
             PRAGMA synchronous = NORMAL;
             PRAGMA foreign_keys = ON;
             PRAGMA busy_timeout = 5000;",
        )?;

        let db = Self {
            conn: Arc::new(Mutex::new(conn)),
        };

        // Run migrations
        migrations::run_migrations(&db)?;

        info!("Database opened at {:?}", path);
        Ok(db)
    }

    /// Open an in-memory database (for testing)
    pub fn open_in_memory() -> Result<Self> {
        let conn = Connection::open_in_memory()?;
        conn.execute_batch("PRAGMA foreign_keys = ON;")?;

        let db = Self {
            conn: Arc::new(Mutex::new(conn)),
        };

        migrations::run_migrations(&db)?;
        Ok(db)
    }

    /// Execute a closure with database connection access
    pub fn with_conn<F, T>(&self, f: F) -> Result<T>
    where
        F: FnOnce(&Connection) -> Result<T>,
    {
        let conn = self
            .conn
            .lock()
            .map_err(|e| anyhow::anyhow!("Database lock poisoned: {}", e))?;
        f(&conn)
    }

    // ─── Conversations ──────────────────────────────────────────────

    /// Create a new conversation
    pub fn create_conversation(&self, id: &str, title: &str) -> Result<()> {
        self.with_conn(|conn| {
            conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at, message_count) 
                 VALUES (?1, ?2, ?3, ?3, 0)
                 ON CONFLICT(id) DO UPDATE SET updated_at = ?3",
                params![id, title, Utc::now().to_rfc3339()],
            )?;
            Ok(())
        })
    }

    /// Get all conversations, most recent first
    pub fn get_conversations(&self) -> Result<Vec<Conversation>> {
        self.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, title, created_at, updated_at, message_count 
                 FROM conversations 
                 ORDER BY updated_at DESC",
            )?;

            let conversations = stmt
                .query_map([], |row| {
                    Ok(Conversation {
                        id: row.get(0)?,
                        title: row.get(1)?,
                        created_at: row.get::<_, String>(2).unwrap_or_default(),
                        updated_at: row.get::<_, String>(3).unwrap_or_default(),
                        message_count: row.get(4)?,
                    })
                })?
                .filter_map(|r| r.ok())
                .collect();

            Ok(conversations)
        })
    }

    // ─── Messages ───────────────────────────────────────────────────

    /// Store a batch of messages for a conversation
    pub fn store_messages(&self, conversation_id: &str, messages: &[Message]) -> Result<()> {
        self.with_conn(|conn| {
            let tx = conn.unchecked_transaction()?;

            for msg in messages {
                tx.execute(
                    "INSERT INTO messages (id, conversation_id, role, content, created_at, token_count) 
                     VALUES (?1, ?2, ?3, ?4, ?5, ?6)
                     ON CONFLICT(id) DO NOTHING",
                    params![
                        msg.id,
                        conversation_id,
                        role_to_str(&msg.role),
                        msg.content,
                        msg.created_at.to_rfc3339(),
                        msg.token_count.unwrap_or(0) as i64,
                    ],
                )?;
            }

            // Update conversation message count and timestamp
            tx.execute(
                "UPDATE conversations 
                 SET message_count = (SELECT COUNT(*) FROM messages WHERE conversation_id = ?1),
                     updated_at = ?2
                 WHERE id = ?1",
                params![conversation_id, Utc::now().to_rfc3339()],
            )?;

            tx.commit()?;
            debug!(
                "Stored {} messages for conversation {}",
                messages.len(),
                conversation_id
            );
            Ok(())
        })
    }

    /// Get all messages for a conversation, ordered by creation time
    pub fn get_conversation_messages(&self, conversation_id: &str) -> Result<Vec<Message>> {
        self.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, role, content, created_at, token_count 
                 FROM messages 
                 WHERE conversation_id = ?1 
                 ORDER BY created_at ASC",
            )?;

            let messages = stmt
                .query_map(params![conversation_id], |row| {
                    Ok(Message {
                        id: row.get(0)?,
                        role: str_to_role(&row.get::<_, String>(1)?),
                        content: row.get(2)?,
                        created_at: chrono::DateTime::parse_from_rfc3339(
                            &row.get::<_, String>(3).unwrap_or_default(),
                        )
                        .unwrap_or_default()
                        .with_timezone(&Utc),
                        token_count: row.get(4)?,
                    })
                })?
                .filter_map(|r| r.ok())
                .collect();

            Ok(messages)
        })
    }

    /// Get the last N messages for a conversation
    pub fn get_recent_messages(
        &self,
        conversation_id: &str,
        limit: usize,
    ) -> Result<Vec<Message>> {
        self.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, role, content, created_at, token_count 
                 FROM messages 
                 WHERE conversation_id = ?1 
                 ORDER BY created_at DESC 
                 LIMIT ?2",
            )?;

            let mut messages: Vec<Message> = stmt
                .query_map(params![conversation_id, limit as i64], |row| {
                    Ok(Message {
                        id: row.get(0)?,
                        role: str_to_role(&row.get::<_, String>(1)?),
                        content: row.get(2)?,
                        created_at: chrono::DateTime::parse_from_rfc3339(
                            &row.get::<_, String>(3).unwrap_or_default(),
                        )
                        .unwrap_or_default()
                        .with_timezone(&Utc),
                        token_count: row.get(4)?,
                    })
                })?
                .filter_map(|r| r.ok())
                .collect();

            messages.reverse(); // Return in chronological order
            Ok(messages)
        })
    }

    // ─── Summaries ──────────────────────────────────────────────────

    /// Store a memory summary
    pub fn store_summary(&self, summary: &MemorySummary) -> Result<()> {
        self.with_conn(|conn| {
            conn.execute(
                "INSERT INTO summaries (id, conversation_id, tier, content, messages_covered, token_count, created_at) 
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                params![
                    summary.id,
                    summary.conversation_id,
                    tier_to_str(&summary.tier),
                    summary.content,
                    summary.messages_covered as i64,
                    summary.token_count as i64,
                    summary.created_at.to_rfc3339(),
                ],
            )?;
            debug!("Stored {:?} summary for {}", summary.tier, summary.conversation_id);
            Ok(())
        })
    }

    /// Get summaries for a conversation, filtered by tier
    pub fn get_summaries(
        &self,
        conversation_id: &str,
        tier: Option<&MemoryTier>,
    ) -> Result<Vec<MemorySummary>> {
        self.with_conn(|conn| {
            let (sql, tier_filter) = match tier {
                Some(t) => (
                    "SELECT id, conversation_id, tier, content, messages_covered, token_count, created_at 
                     FROM summaries 
                     WHERE conversation_id = ?1 AND tier = ?2 
                     ORDER BY created_at DESC",
                    Some(tier_to_str(t)),
                ),
                None => (
                    "SELECT id, conversation_id, tier, content, messages_covered, token_count, created_at 
                     FROM summaries 
                     WHERE conversation_id = ?1 
                     ORDER BY created_at DESC",
                    None,
                ),
            };

            let mut stmt = conn.prepare(sql)?;

            let summaries = if let Some(tf) = tier_filter {
                stmt.query_map(params![conversation_id, tf], row_to_summary)?
                    .filter_map(|r| r.ok())
                    .collect()
            } else {
                stmt.query_map(params![conversation_id], row_to_summary)?
                    .filter_map(|r| r.ok())
                    .collect()
            };

            Ok(summaries)
        })
    }

    // ─── Facts ──────────────────────────────────────────────────────

    /// Store a fact
    pub fn store_fact(&self, fact: &Fact) -> Result<()> {
        self.with_conn(|conn| {
            conn.execute(
                "INSERT INTO facts (id, conversation_id, content, category, confidence, source_message_id, created_at, last_accessed, access_count) 
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                params![
                    fact.id,
                    fact.conversation_id,
                    fact.content,
                    category_to_str(&fact.category),
                    fact.confidence,
                    fact.source_message_id,
                    fact.created_at.to_rfc3339(),
                    fact.last_accessed.to_rfc3339(),
                    fact.access_count,
                ],
            )?;
            Ok(())
        })
    }

    /// Get all facts as formatted strings (for context injection)
    pub fn get_all_facts(&self) -> Result<Vec<String>> {
        self.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT content, category FROM facts ORDER BY access_count DESC, confidence DESC",
            )?;

            let facts = stmt
                .query_map([], |row| {
                    let content: String = row.get(0)?;
                    let category: String = row.get(1)?;
                    Ok(format!("[{}] {}", category, content))
                })?
                .filter_map(|r| r.ok())
                .collect();

            Ok(facts)
        })
    }

    /// Get all facts as structured Fact objects
    pub fn get_all_facts_structured(&self) -> Result<Vec<Fact>> {
        self.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, conversation_id, content, category, confidence, source_message_id, created_at, last_accessed, access_count 
                 FROM facts 
                 ORDER BY access_count DESC, confidence DESC",
            )?;

            let facts = stmt
                .query_map([], |row| {
                    Ok(Fact {
                        id: row.get(0)?,
                        conversation_id: row.get(1)?,
                        content: row.get(2)?,
                        category: str_to_category(&row.get::<_, String>(3)?),
                        confidence: row.get(4)?,
                        source_message_id: row.get(5)?,
                        created_at: chrono::DateTime::parse_from_rfc3339(
                            &row.get::<_, String>(6).unwrap_or_default(),
                        )
                        .unwrap_or_default()
                        .with_timezone(&Utc),
                        last_accessed: chrono::DateTime::parse_from_rfc3339(
                            &row.get::<_, String>(7).unwrap_or_default(),
                        )
                        .unwrap_or_default()
                        .with_timezone(&Utc),
                        access_count: row.get(8)?,
                        embedding: None,
                    })
                })?
                .filter_map(|r| r.ok())
                .collect();

            Ok(facts)
        })
    }

    /// Get facts for a specific conversation
    pub fn get_conversation_facts(&self, conversation_id: &str) -> Result<Vec<Fact>> {
        self.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, conversation_id, content, category, confidence, source_message_id, created_at, last_accessed, access_count 
                 FROM facts 
                 WHERE conversation_id = ?1
                 ORDER BY confidence DESC",
            )?;

            let facts = stmt
                .query_map(params![conversation_id], |row| {
                    Ok(Fact {
                        id: row.get(0)?,
                        conversation_id: row.get(1)?,
                        content: row.get(2)?,
                        category: str_to_category(&row.get::<_, String>(3)?),
                        confidence: row.get(4)?,
                        source_message_id: row.get(5)?,
                        created_at: chrono::DateTime::parse_from_rfc3339(
                            &row.get::<_, String>(6).unwrap_or_default(),
                        )
                        .unwrap_or_default()
                        .with_timezone(&Utc),
                        last_accessed: chrono::DateTime::parse_from_rfc3339(
                            &row.get::<_, String>(7).unwrap_or_default(),
                        )
                        .unwrap_or_default()
                        .with_timezone(&Utc),
                        access_count: row.get(8)?,
                        embedding: None,
                    })
                })?
                .filter_map(|r| r.ok())
                .collect();

            Ok(facts)
        })
    }

    /// Count facts for a conversation
    pub fn count_facts_for_conversation(&self, conversation_id: &str) -> Result<usize> {
        self.with_conn(|conn| {
            let count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM facts WHERE conversation_id = ?1",
                params![conversation_id],
                |row| row.get(0),
            )?;
            Ok(count as usize)
        })
    }

    /// Increment access count for facts (when they're used in context)
    pub fn touch_facts(&self, fact_ids: &[String]) -> Result<()> {
        self.with_conn(|conn| {
            let tx = conn.unchecked_transaction()?;
            for id in fact_ids {
                tx.execute(
                    "UPDATE facts SET access_count = access_count + 1, last_accessed = ?1 WHERE id = ?2",
                    params![Utc::now().to_rfc3339(), id],
                )?;
            }
            tx.commit()?;
            Ok(())
        })
    }

    // ─── Stats ──────────────────────────────────────────────────────

    /// Get overall database statistics
    pub fn get_stats(&self) -> Result<serde_json::Value> {
        self.with_conn(|conn| {
            let conversation_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM conversations",
                [],
                |row| row.get(0),
            )?;

            let message_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM messages",
                [],
                |row| row.get(0),
            )?;

            let fact_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM facts",
                [],
                |row| row.get(0),
            )?;

            let summary_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM summaries",
                [],
                |row| row.get(0),
            )?;

            Ok(serde_json::json!({
                "conversations": conversation_count,
                "messages": message_count,
                "facts": fact_count,
                "summaries": summary_count,
            }))
        })
    }
}

// ─── Helper Functions ───────────────────────────────────────────────────

fn role_to_str(role: &Role) -> &'static str {
    match role {
        Role::System => "system",
        Role::User => "user",
        Role::Assistant => "assistant",
        Role::Memory => "memory",
    }
}

fn str_to_role(s: &str) -> Role {
    match s {
        "system" => Role::System,
        "user" => Role::User,
        "assistant" => Role::Assistant,
        "memory" => Role::Memory,
        _ => Role::User,
    }
}

fn tier_to_str(tier: &MemoryTier) -> &'static str {
    match tier {
        MemoryTier::ShortTerm => "short_term",
        MemoryTier::Session => "session",
        MemoryTier::LongTerm => "long_term",
    }
}

fn str_to_tier(s: &str) -> MemoryTier {
    match s {
        "short_term" => MemoryTier::ShortTerm,
        "session" => MemoryTier::Session,
        "long_term" => MemoryTier::LongTerm,
        _ => MemoryTier::ShortTerm,
    }
}

fn category_to_str(category: &FactCategory) -> &'static str {
    match category {
        FactCategory::UserPreference => "preference",
        FactCategory::ProjectContext => "project",
        FactCategory::Decision => "decision",
        FactCategory::PersonalInfo => "personal",
        FactCategory::TechnicalFact => "technical",
        FactCategory::Instruction => "instruction",
        FactCategory::Other => "other",
    }
}

fn str_to_category(s: &str) -> FactCategory {
    match s {
        "preference" => FactCategory::UserPreference,
        "project" => FactCategory::ProjectContext,
        "decision" => FactCategory::Decision,
        "personal" => FactCategory::PersonalInfo,
        "technical" => FactCategory::TechnicalFact,
        "instruction" => FactCategory::Instruction,
        _ => FactCategory::Other,
    }
}

fn row_to_summary(row: &rusqlite::Row) -> rusqlite::Result<MemorySummary> {
    Ok(MemorySummary {
        id: row.get(0)?,
        conversation_id: row.get(1)?,
        tier: str_to_tier(&row.get::<_, String>(2)?),
        content: row.get(3)?,
        messages_covered: row.get::<_, i64>(4)? as usize,
        token_count: row.get::<_, i64>(5)? as usize,
        created_at: chrono::DateTime::parse_from_rfc3339(
            &row.get::<_, String>(6).unwrap_or_default(),
        )
        .unwrap_or_default()
        .with_timezone(&Utc),
    })
}
