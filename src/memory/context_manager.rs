use crate::config::CortexConfig;
use crate::memory::types::Message;
use tracing::debug;

/// Manages context window sizing, token counting, and threshold detection.
#[derive(Clone)]
pub struct ContextManager {
    config: CortexConfig,
}

impl ContextManager {
    pub fn new(config: CortexConfig) -> Self {
        Self { config }
    }

    /// Get the effective context size for a model.
    /// TODO: Query Ollama /api/show for actual num_ctx, cache results.
    pub async fn get_model_context_size(&self, model: &str) -> usize {
        // Default context sizes for known models (conservative estimates)
        // In production, this queries the backend API for actual values
        let default = match model {
            m if m.contains("phi4") || m.contains("phi-4") => 16384,
            m if m.contains("qwen2.5") => 32768,
            m if m.contains("gemma") => 8192,
            m if m.contains("llama") => 8192,
            m if m.contains("deepseek") => 16384,
            m if m.contains("mistral") || m.contains("ministral") => 32768,
            m if m.contains("smollm") => 8192,
            _ => 8192, // Conservative default
        };

        debug!("Context size for model '{}': {} tokens", model, default);
        default
    }

    /// Estimate token count for a string using a fast approximation.
    /// ~4 characters per token for English text (conservative).
    /// In production, use tiktoken-rs for exact counting.
    pub fn estimate_tokens(&self, text: &str) -> usize {
        // Fast approximation: split on whitespace and punctuation
        // Average English token is ~4 characters
        let char_count = text.len();
        (char_count as f64 / 3.5).ceil() as usize // Slightly conservative
    }

    /// Estimate total tokens for a list of messages (including role overhead)
    pub fn estimate_tokens_for_messages(&self, messages: &[Message]) -> usize {
        messages
            .iter()
            .map(|m| {
                let content_tokens = m.token_count.unwrap_or_else(|| self.estimate_tokens(&m.content));
                // Add overhead for role formatting (~4 tokens per message)
                content_tokens + 4
            })
            .sum()
    }

    /// Determine if summarization should be triggered
    pub fn should_summarize(&self, current_tokens: usize, max_tokens: usize) -> bool {
        let ratio = current_tokens as f32 / max_tokens as f32;
        ratio >= self.config.memory.summarize_at
    }

    /// Calculate how many tokens are available for each memory tier
    pub fn calculate_tier_budgets(&self, max_tokens: usize) -> TierBudgets {
        let config = &self.config.memory.tiers;

        // Reserve tokens for system prompt (~500) and response (~1000)
        let reserved = 1500;
        let available = max_tokens.saturating_sub(reserved);

        // Allocate proportionally
        let working = config.working_memory_tokens.min(available / 2);
        let remaining = available.saturating_sub(working);
        let short_term = config.short_term_tokens.min(remaining / 2);
        let remaining = remaining.saturating_sub(short_term);
        let session = config.session_summary_tokens.min(remaining / 2);
        let facts = remaining.saturating_sub(session);

        TierBudgets {
            working_memory: working,
            short_term: short_term,
            session_summary: session,
            facts: facts,
            reserved,
        }
    }
}

/// Token budgets allocated to each memory tier
#[derive(Debug, Clone)]
pub struct TierBudgets {
    pub working_memory: usize,
    pub short_term: usize,
    pub session_summary: usize,
    pub facts: usize,
    pub reserved: usize,
}
