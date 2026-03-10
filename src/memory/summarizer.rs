use anyhow::Result;
use tracing::{debug, info, warn};
use uuid::Uuid;

use crate::config::CortexConfig;
use crate::storage::Database;
use super::types::{MemorySummary, MemoryTier, Message, Role};

/// The Hierarchical Memory Summarizer.
/// Compresses conversation history into tiered summaries,
/// preserving key entities, decisions, and context.
#[derive(Clone)]
pub struct Summarizer {
    config: CortexConfig,
    db: Database,
}

impl Summarizer {
    pub fn new(config: CortexConfig, db: Database) -> Self {
        Self { config, db }
    }

    /// Summarize a conversation's older messages into compressed memory.
    /// This is triggered when context usage exceeds the threshold.
    pub async fn summarize_conversation(&self, conversation_id: &str) -> Result<()> {
        info!("Summarizing conversation: {}", conversation_id);

        let messages = self.db.get_conversation_messages(conversation_id)?;
        if messages.len() < 6 {
            debug!("Too few messages to summarize ({}), skipping", messages.len());
            return Ok(());
        }

        // Keep the most recent messages as working memory
        let working_memory_count = 4; // Keep last 4 messages raw
        let split_point = messages.len().saturating_sub(working_memory_count);
        let to_summarize = &messages[..split_point];

        if to_summarize.is_empty() {
            return Ok(());
        }

        // Build summarization prompt
        let summary = self.generate_summary(to_summarize, MemoryTier::ShortTerm).await?;

        // Store the summary
        let memory_summary = MemorySummary {
            id: Uuid::new_v4().to_string(),
            conversation_id: conversation_id.to_string(),
            tier: MemoryTier::ShortTerm,
            content: summary.clone(),
            messages_covered: to_summarize.len(),
            token_count: summary.len() / 4, // Approximate
            created_at: chrono::Utc::now(),
        };

        self.db.store_summary(&memory_summary)?;

        info!(
            "Created short-term summary for conversation {} ({} messages → ~{} tokens)",
            conversation_id,
            to_summarize.len(),
            memory_summary.token_count
        );

        // Check if we need a session-level summary (tier 2)
        let existing_summaries = self.db.get_summaries(conversation_id, Some(&MemoryTier::ShortTerm))?;
        if existing_summaries.len() >= 3 {
            self.create_session_summary(conversation_id, &existing_summaries).await?;
        }

        Ok(())
    }

    /// Generate a summary using the local LLM
    async fn generate_summary(&self, messages: &[Message], tier: MemoryTier) -> Result<String> {
        let prompt = self.build_summarization_prompt(messages, &tier);

        // Use the configured summarization model or fall back to self-summarization
        let model = self
            .config
            .memory
            .summarize_model
            .as_deref()
            .unwrap_or("qwen2.5:7b");

        let client = reqwest::Client::new();
        let url = format!("{}/v1/chat/completions", self.config.backend.ollama_url);

        let request = serde_json::json!({
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a precise conversation summarizer. Extract and preserve ALL key information: decisions, facts, preferences, code snippets, technical details, and action items. Be concise but never lose important details."
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.3,
            "max_tokens": 1024,
            "stream": false,
        });

        match client.post(&url).json(&request).send().await {
            Ok(resp) => {
                let body: serde_json::Value = resp.json().await?;
                let content = body["choices"][0]["message"]["content"]
                    .as_str()
                    .unwrap_or("Summary generation failed.")
                    .to_string();
                Ok(content)
            }
            Err(e) => {
                warn!("Summarization LLM call failed: {}, using fallback", e);
                // Fallback: simple truncation-based summary
                Ok(self.fallback_summary(messages))
            }
        }
    }

    /// Build the summarization prompt based on tier
    fn build_summarization_prompt(&self, messages: &[Message], tier: &MemoryTier) -> String {
        let conversation_text: String = messages
            .iter()
            .filter(|m| m.role != Role::System)
            .map(|m| format!("{}: {}", m.role.as_str().to_uppercase(), m.content))
            .collect::<Vec<_>>()
            .join("\n\n");

        match tier {
            MemoryTier::ShortTerm => format!(
                r#"Summarize the following conversation segment. Your summary MUST preserve:
1. All decisions made
2. Key facts mentioned (names, dates, numbers, technical specs)
3. User preferences expressed
4. Code snippets or technical solutions discussed
5. Any action items or todos mentioned
6. The emotional tone and intent of the conversation

Be concise but thorough. Use bullet points for clarity.

CONVERSATION:
{}

SUMMARY:"#,
                conversation_text
            ),
            MemoryTier::Session => format!(
                r#"Create a high-level session summary from these conversation summaries. 
Distill to the most essential information:
1. Main topics discussed
2. Key decisions and outcomes
3. User's current goals/projects
4. Important facts and preferences
5. Unresolved questions or next steps

SUMMARIES:
{}

SESSION SUMMARY:"#,
                conversation_text
            ),
            MemoryTier::LongTerm => format!(
                r#"Extract permanent facts and knowledge from this session:
1. User preferences (tools, languages, style)
2. Project details (name, stack, architecture)
3. Personal information the user shared
4. Recurring patterns or workflows

Output as a list of standalone facts, each on its own line.

SESSION:
{}

FACTS:"#,
                conversation_text
            ),
        }
    }

    /// Create a session-level summary from multiple short-term summaries
    async fn create_session_summary(
        &self,
        conversation_id: &str,
        short_term_summaries: &[MemorySummary],
    ) -> Result<()> {
        info!(
            "Creating session summary for conversation {} from {} short-term summaries",
            conversation_id,
            short_term_summaries.len()
        );

        let combined_messages: Vec<Message> = short_term_summaries
            .iter()
            .map(|s| Message {
                id: s.id.clone(),
                role: Role::Memory,
                content: s.content.clone(),
                created_at: s.created_at,
                token_count: Some(s.token_count),
            })
            .collect();

        let summary = self
            .generate_summary(&combined_messages, MemoryTier::Session)
            .await?;

        let session_summary = MemorySummary {
            id: Uuid::new_v4().to_string(),
            conversation_id: conversation_id.to_string(),
            tier: MemoryTier::Session,
            content: summary.clone(),
            messages_covered: short_term_summaries.len(),
            token_count: summary.len() / 4,
            created_at: chrono::Utc::now(),
        };

        self.db.store_summary(&session_summary)?;

        info!(
            "Created session summary: ~{} tokens",
            session_summary.token_count
        );

        Ok(())
    }

    /// Simple entity extraction from summary text (keywords, names, etc.)
    fn extract_entities_from_summary(&self, summary: &str) -> Vec<String> {
        // Simple heuristic: words that start with uppercase (likely names/entities)
        // In production, use the LLM or a NER model for this
        summary
            .split_whitespace()
            .filter(|w| {
                w.len() > 2
                    && w.chars().next().map(|c| c.is_uppercase()).unwrap_or(false)
                    && !["The", "This", "That", "When", "What", "How", "Why", "And", "But", "For"]
                        .contains(w)
            })
            .map(|w| w.trim_matches(|c: char| !c.is_alphanumeric()).to_string())
            .collect::<std::collections::HashSet<_>>()
            .into_iter()
            .take(20)
            .collect()
    }

    /// Fallback summary when LLM is unavailable
    fn fallback_summary(&self, messages: &[Message]) -> String {
        let mut summary = String::from("Previous conversation covered:\n");
        for msg in messages.iter().filter(|m| m.role == Role::User).take(5) {
            let truncated = if msg.content.len() > 200 {
                format!("{}...", &msg.content[..200])
            } else {
                msg.content.clone()
            };
            summary.push_str(&format!("- User asked: {}\n", truncated));
        }
        summary
    }
}
