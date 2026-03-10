use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

/// Unique conversation identifier
pub type ConversationId = String;

/// Message role in a conversation
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub enum Role {
    System,
    User,
    Assistant,
    /// Cortex-specific: injected memory context
    Memory,
}

impl Role {
    pub fn from_str(s: &str) -> Self {
        match s.to_lowercase().as_str() {
            "system" => Role::System,
            "user" => Role::User,
            "assistant" => Role::Assistant,
            "memory" => Role::Memory,
            _ => Role::User,
        }
    }

    pub fn as_str(&self) -> &str {
        match self {
            Role::System => "system",
            Role::User => "user",
            Role::Assistant => "assistant",
            Role::Memory => "system", // Memory is injected as system messages
        }
    }
}

/// A single message in a conversation
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Message {
    pub id: String,
    pub role: Role,
    pub content: String,
    pub created_at: DateTime<Utc>,
    pub token_count: Option<usize>,
}

/// A memory tier summary
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemorySummary {
    pub id: String,
    pub conversation_id: String,
    pub tier: MemoryTier,
    pub content: String,
    pub messages_covered: usize,
    pub token_count: usize,
    pub created_at: DateTime<Utc>,
}

/// Memory tier levels
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub enum MemoryTier {
    /// Tier 1: Short-term compressed memory
    ShortTerm,
    /// Tier 2: Session-level summary
    Session,
    /// Tier 3: Long-term persistent memory
    LongTerm,
}

/// An extracted fact from conversations
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Fact {
    pub id: String,
    pub conversation_id: String,
    pub content: String,
    pub category: FactCategory,
    pub confidence: f32,
    pub source_message_id: String,
    pub created_at: DateTime<Utc>,
    pub last_accessed: DateTime<Utc>,
    pub access_count: u32,
    /// Embedding vector for semantic search
    pub embedding: Option<Vec<f32>>,
}

/// Categories of extracted facts
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub enum FactCategory {
    UserPreference,
    ProjectContext,
    Decision,
    PersonalInfo,
    TechnicalFact,
    Instruction,
    Other,
}

impl FactCategory {
    pub fn as_str(&self) -> &str {
        match self {
            FactCategory::UserPreference => "preference",
            FactCategory::ProjectContext => "project",
            FactCategory::Decision => "decision",
            FactCategory::PersonalInfo => "personal",
            FactCategory::TechnicalFact => "technical",
            FactCategory::Instruction => "instruction",
            FactCategory::Other => "other",
        }
    }
}

/// Context window usage information
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ContextUsage {
    pub conversation_id: String,
    pub current_tokens: usize,
    pub max_tokens: usize,
    pub usage_ratio: f32,
    pub tier_breakdown: TierBreakdown,
    pub summarization_triggered: bool,
}

/// Breakdown of token usage by memory tier
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TierBreakdown {
    pub working_memory_tokens: usize,
    pub short_term_tokens: usize,
    pub session_summary_tokens: usize,
    pub long_term_facts: usize,
}

/// Conversation metadata
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Conversation {
    pub id: String,
    pub title: String,
    pub created_at: String,
    pub updated_at: String,
    pub message_count: u32,
}
