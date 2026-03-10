use anyhow::Result;
use tracing::{debug, info};

use crate::config::CortexConfig;
use crate::storage::Database;
use super::context_manager::ContextManager;
use super::types::{Fact, MemorySummary, MemoryTier, Message, Role};

/// The Working Memory Composer.
/// Assembles the optimal context window from all memory tiers
/// before each LLM call.
#[derive(Clone)]
pub struct MemoryComposer {
    config: CortexConfig,
    db: Database,
    context_manager: ContextManager,
}

impl MemoryComposer {
    pub fn new(config: CortexConfig, db: Database) -> Self {
        let context_manager = ContextManager::new(config.clone());
        Self {
            config,
            db,
            context_manager,
        }
    }

    /// Compose the optimal context for a conversation.
    /// Assembles messages from all memory tiers within the token budget.
    ///
    /// The composition order (top of context → bottom):
    /// 1. System prompt (always first, protected)
    /// 2. Relevant long-term facts (semantic search)
    /// 3. Session summary (if exists)
    /// 4. Short-term memory summaries
    /// 5. Recent raw messages (working memory)
    /// 6. New user message (always last)
    pub async fn compose(
        &self,
        conversation_id: &str,
        new_messages: &[Message],
        max_tokens: usize,
        _model: &str,
    ) -> Result<Vec<Message>> {
        let budgets = self.context_manager.calculate_tier_budgets(max_tokens);
        let mut composed: Vec<Message> = Vec::new();
        let mut tokens_used: usize = 0;

        // Step 1: Extract system prompt from new messages (always preserved)
        let system_messages: Vec<&Message> = new_messages
            .iter()
            .filter(|m| m.role == Role::System)
            .collect();

        for sys_msg in &system_messages {
            let tokens = self.context_manager.estimate_tokens(&sys_msg.content) + 4;
            composed.push((*sys_msg).clone());
            tokens_used += tokens;
        }

        // Step 2: Inject relevant long-term facts
        let user_query = new_messages
            .iter()
            .rev()
            .find(|m| m.role == Role::User)
            .map(|m| m.content.as_str())
            .unwrap_or("");

        if !user_query.is_empty() {
            let relevant_facts = self.get_relevant_facts(conversation_id, user_query)?;
            if !relevant_facts.is_empty() {
                let facts_text = self.format_facts(&relevant_facts);
                let facts_tokens = self.context_manager.estimate_tokens(&facts_text) + 4;

                if tokens_used + facts_tokens < budgets.facts + budgets.reserved {
                    composed.push(Message {
                        id: format!("cortex-facts-{}", conversation_id),
                        role: Role::System,
                        content: facts_text,
                        created_at: chrono::Utc::now(),
                        token_count: Some(facts_tokens),
                    });
                    tokens_used += facts_tokens;
                    debug!("Injected {} relevant facts ({} tokens)", relevant_facts.len(), facts_tokens);
                }
            }
        }

        // Step 3: Inject session summary (if exists)
        let session_summaries = self.db.get_summaries(conversation_id, Some(&MemoryTier::Session))?;
        if let Some(session) = session_summaries.last() {
            let session_tokens = self.context_manager.estimate_tokens(&session.content) + 4;
            if tokens_used + session_tokens <= max_tokens - budgets.working_memory {
                composed.push(Message {
                    id: format!("cortex-session-{}", session.id),
                    role: Role::System,
                    content: format!(
                        "[Cortex Memory — Session Summary]\n{}",
                        session.content
                    ),
                    created_at: session.created_at,
                    token_count: Some(session_tokens),
                });
                tokens_used += session_tokens;
                debug!("Injected session summary ({} tokens)", session_tokens);
            }
        }

        // Step 4: Inject short-term summaries
        let short_term = self.db.get_summaries(conversation_id, Some(&MemoryTier::ShortTerm))?;
        for summary in short_term.iter().rev().take(3) {
            let st_tokens = self.context_manager.estimate_tokens(&summary.content) + 4;
            if tokens_used + st_tokens <= max_tokens - budgets.working_memory {
                composed.push(Message {
                    id: format!("cortex-shortterm-{}", summary.id),
                    role: Role::System,
                    content: format!(
                        "[Cortex Memory — Recent Context]\n{}",
                        summary.content
                    ),
                    created_at: summary.created_at,
                    token_count: Some(st_tokens),
                });
                tokens_used += st_tokens;
            }
        }

        // Step 5: Add recent raw messages (working memory)
        let all_messages = self.db.get_conversation_messages(conversation_id)?;
        let non_system_new: Vec<&Message> = new_messages
            .iter()
            .filter(|m| m.role != Role::System)
            .collect();

        // Combine stored messages with new messages (dedup by checking if already stored)
        let mut working_messages: Vec<Message> = all_messages
            .into_iter()
            .filter(|m| m.role != Role::System)
            .collect();

        // Add new messages that aren't already in storage
        for new_msg in &non_system_new {
            if !working_messages.iter().any(|m| m.id == new_msg.id) {
                working_messages.push((*new_msg).clone());
            }
        }

        // Take as many recent messages as fit in the working memory budget
        let mut working_tokens = 0;
        let mut working_to_include: Vec<Message> = Vec::new();

        for msg in working_messages.iter().rev() {
            let msg_tokens = self.context_manager.estimate_tokens(&msg.content) + 4;
            if working_tokens + msg_tokens > budgets.working_memory {
                break;
            }
            working_to_include.push(msg.clone());
            working_tokens += msg_tokens;
        }

        // Reverse to maintain chronological order
        working_to_include.reverse();
        tokens_used += working_tokens;
        composed.extend(working_to_include);

        debug!(
            "Final composed context: {} messages, ~{} tokens (budget: {})",
            composed.len(),
            tokens_used,
            max_tokens
        );

        Ok(composed)
    }

    /// Get relevant facts for the current query using keyword matching
    /// (In production: use vector similarity search)
    fn get_relevant_facts(&self, _conversation_id: &str, query: &str) -> Result<Vec<Fact>> {
        // Get all facts and score by keyword overlap
        // TODO: Replace with proper vector similarity search using sqlite-vec
        let all_facts = self.db.get_all_facts_structured()?;

        let query_lower = query.to_lowercase();
        let query_words: std::collections::HashSet<&str> = query_lower
            .split_whitespace()
            .filter(|w| w.len() > 3)
            .collect();

        let mut scored_facts: Vec<(f32, Fact)> = all_facts
            .into_iter()
            .map(|fact| {
                let fact_words: std::collections::HashSet<String> = fact
                    .content
                    .to_lowercase()
                    .split_whitespace()
                    .filter(|w| w.len() > 3)
                    .map(|s| s.to_string())
                    .collect();

                let overlap = query_words
                    .iter()
                    .filter(|w| fact_words.contains(&w.to_string()))
                    .count();

                let score = overlap as f32 / (query_words.len().max(1) as f32);
                (score, fact)
            })
            .filter(|(score, _)| *score > 0.1)
            .collect();

        scored_facts.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));

        Ok(scored_facts
            .into_iter()
            .take(self.config.memory.max_facts_per_request)
            .map(|(_, fact)| fact)
            .collect())
    }

    /// Format facts for injection into context
    fn format_facts(&self, facts: &[Fact]) -> String {
        let mut output = String::from(
            "[Cortex Memory — Things I remember about you and your projects]\n",
        );
        for fact in facts {
            output.push_str(&format!("• {}\n", fact.content));
        }
        output
    }
}
