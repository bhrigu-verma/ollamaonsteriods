pub mod composer;
pub mod context_manager;
pub mod facts;
pub mod summarizer;
pub mod types;

use anyhow::Result;
use std::sync::Arc;
use tokio::sync::RwLock;
use tracing::{debug, info};

use crate::config::CortexConfig;
use crate::storage::Database;
use types::{ContextUsage, Message};

/// The Memory System — Cortex's brain.
/// Manages hierarchical memory, context composition, and fact extraction.
#[derive(Clone)]
pub struct MemorySystem {
    config: CortexConfig,
    db: Database,
    context_manager: context_manager::ContextManager,
    summarizer: summarizer::Summarizer,
    fact_extractor: facts::FactExtractor,
    composer: composer::MemoryComposer,
}

impl MemorySystem {
    pub fn new(config: CortexConfig, db: Database) -> Self {
        let context_manager = context_manager::ContextManager::new(config.clone());
        let summarizer = summarizer::Summarizer::new(config.clone(), db.clone());
        let fact_extractor = facts::FactExtractor::new(config.clone(), db.clone());
        let composer = composer::MemoryComposer::new(config.clone(), db.clone());

        Self {
            config,
            db,
            context_manager,
            summarizer,
            fact_extractor,
            composer,
        }
    }

    /// Compose the optimal context window for a conversation.
    /// This is the CORE of Cortex — assembles memories, summaries, facts, and recent messages
    /// into a coherent context that fits within the model's window.
    pub async fn compose_context(
        &self,
        conversation_id: &str,
        new_messages: &[Message],
        model: &str,
    ) -> Result<Vec<Message>> {
        info!(
            "Composing context for conversation: {}, model: {}",
            conversation_id, model
        );

        // Get model's context window size
        let max_tokens = self.context_manager.get_model_context_size(model).await;

        // Compose from all memory tiers
        let composed = self
            .composer
            .compose(conversation_id, new_messages, max_tokens, model)
            .await?;

        debug!(
            "Composed context: {} messages, ~{} tokens",
            composed.len(),
            self.context_manager.estimate_tokens_for_messages(&composed)
        );

        Ok(composed)
    }

    /// Extract facts from a response asynchronously
    pub async fn extract_facts(&self, conversation_id: &str, content: &str) -> Result<()> {
        self.fact_extractor
            .extract_and_store(conversation_id, content)
            .await
    }

    /// Check if context needs summarization and trigger it if so
    pub async fn check_and_summarize(&self, conversation_id: &str) -> Result<()> {
        let messages = self.db.get_conversation_messages(conversation_id)?;
        let total_tokens = self.context_manager.estimate_tokens_for_messages(&messages);

        // Get a reasonable default context size
        let max_tokens = 8192; // Conservative default; will be model-specific
        let usage_ratio = total_tokens as f32 / max_tokens as f32;

        if usage_ratio >= self.config.memory.summarize_at {
            info!(
                "Context usage at {:.0}% for conversation {}, triggering summarization",
                usage_ratio * 100.0,
                conversation_id
            );
            self.summarizer
                .summarize_conversation(conversation_id)
                .await?;
        }

        Ok(())
    }

    /// Get current context usage for a conversation
    pub async fn get_context_usage(&self, conversation_id: &str) -> Result<ContextUsage> {
        let messages = self.db.get_conversation_messages(conversation_id)?;
        let total_tokens = self.context_manager.estimate_tokens_for_messages(&messages);
        let max_tokens = 8192; // Will be dynamic per model

        Ok(ContextUsage {
            conversation_id: conversation_id.to_string(),
            current_tokens: total_tokens,
            max_tokens,
            usage_ratio: total_tokens as f32 / max_tokens as f32,
            tier_breakdown: types::TierBreakdown {
                working_memory_tokens: total_tokens.min(self.config.memory.tiers.working_memory_tokens),
                short_term_tokens: 0, // Populated after summarization
                session_summary_tokens: 0,
                long_term_facts: self.db.count_facts_for_conversation(conversation_id).unwrap_or(0),
            },
            summarization_triggered: total_tokens as f32 / max_tokens as f32
                >= self.config.memory.summarize_at,
        })
    }
}
