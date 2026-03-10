use anyhow::Result;
use tracing::{debug, info, warn};
use uuid::Uuid;

use crate::config::CortexConfig;
use crate::storage::Database;
use super::types::{Fact, FactCategory};

/// Extracts structured facts from conversation messages
/// and stores them as long-term memories.
#[derive(Clone)]
pub struct FactExtractor {
    config: CortexConfig,
    db: Database,
}

impl FactExtractor {
    pub fn new(config: CortexConfig, db: Database) -> Self {
        Self { config, db }
    }

    /// Extract facts from a message and store them
    pub async fn extract_and_store(&self, conversation_id: &str, content: &str) -> Result<()> {
        // Skip very short content
        if content.len() < 50 {
            return Ok(());
        }

        // Use the LLM to extract facts
        let facts = self.extract_facts_via_llm(conversation_id, content).await?;

        for fact in &facts {
            // Check for duplicates before storing
            if !self.is_duplicate_fact(fact)? {
                self.db.store_fact(fact)?;
                debug!("Stored new fact: {}", fact.content);
            }
        }

        if !facts.is_empty() {
            info!(
                "Extracted {} facts from conversation {}",
                facts.len(),
                conversation_id
            );
        }

        Ok(())
    }

    /// Extract facts using the local LLM
    async fn extract_facts_via_llm(
        &self,
        conversation_id: &str,
        content: &str,
    ) -> Result<Vec<Fact>> {
        let model = self
            .config
            .memory
            .summarize_model
            .as_deref()
            .unwrap_or("qwen2.5:7b");

        let prompt = format!(
            r#"Analyze this conversation message and extract any important facts, preferences, or decisions.

MESSAGE:
{}

Extract ONLY concrete, reusable facts. Output each fact on its own line, prefixed with its category:
- [PREFERENCE] for user preferences (e.g., "User prefers Rust over Python")
- [PROJECT] for project details (e.g., "Project uses Next.js 15 with App Router")
- [DECISION] for decisions made (e.g., "Decided to use PostgreSQL for the database")
- [PERSONAL] for personal info (e.g., "User's name is Alex")
- [TECHNICAL] for technical facts (e.g., "The API endpoint is /v1/chat")
- [INSTRUCTION] for standing instructions (e.g., "Always use TypeScript strict mode")

If there are no extractable facts, output NONE.

FACTS:"#,
            content
        );

        let client = reqwest::Client::new();
        let url = format!("{}/v1/chat/completions", self.config.backend.ollama_url);

        let request = serde_json::json!({
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a fact extraction engine. Extract only concrete, verifiable facts from conversations. Be precise and concise. Output NONE if no facts are found."
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.1,
            "max_tokens": 512,
            "stream": false,
        });

        match client.post(&url).json(&request).send().await {
            Ok(resp) => {
                let body: serde_json::Value = resp.json().await?;
                let response_text = body["choices"][0]["message"]["content"]
                    .as_str()
                    .unwrap_or("NONE");

                if response_text.trim() == "NONE" {
                    return Ok(Vec::new());
                }

                Ok(self.parse_extracted_facts(conversation_id, response_text))
            }
            Err(e) => {
                warn!("Fact extraction LLM call failed: {}", e);
                // Fallback: try simple pattern-based extraction
                Ok(self.extract_facts_heuristic(conversation_id, content))
            }
        }
    }

    /// Parse the LLM's fact extraction output
    fn parse_extracted_facts(&self, conversation_id: &str, text: &str) -> Vec<Fact> {
        text.lines()
            .filter_map(|line| {
                let line = line.trim();
                if line.is_empty() || line == "NONE" {
                    return None;
                }

                let (category, content) = if line.starts_with("[PREFERENCE]") {
                    (FactCategory::UserPreference, line.trim_start_matches("[PREFERENCE]").trim())
                } else if line.starts_with("[PROJECT]") {
                    (FactCategory::ProjectContext, line.trim_start_matches("[PROJECT]").trim())
                } else if line.starts_with("[DECISION]") {
                    (FactCategory::Decision, line.trim_start_matches("[DECISION]").trim())
                } else if line.starts_with("[PERSONAL]") {
                    (FactCategory::PersonalInfo, line.trim_start_matches("[PERSONAL]").trim())
                } else if line.starts_with("[TECHNICAL]") {
                    (FactCategory::TechnicalFact, line.trim_start_matches("[TECHNICAL]").trim())
                } else if line.starts_with("[INSTRUCTION]") {
                    (FactCategory::Instruction, line.trim_start_matches("[INSTRUCTION]").trim())
                } else if line.starts_with("- ") || line.starts_with("• ") {
                    (FactCategory::Other, &line[2..])
                } else {
                    return None; // Skip unformatted lines
                };

                let content = content.trim().to_string();
                if content.len() < 10 {
                    return None; // Skip too-short facts
                }

                Some(Fact {
                    id: Uuid::new_v4().to_string(),
                    conversation_id: conversation_id.to_string(),
                    content,
                    category,
                    confidence: 0.8,
                    source_message_id: String::new(),
                    created_at: chrono::Utc::now(),
                    last_accessed: chrono::Utc::now(),
                    access_count: 0,
                    embedding: None,
                })
            })
            .collect()
    }

    /// Fallback: Simple heuristic-based fact extraction
    fn extract_facts_heuristic(&self, conversation_id: &str, content: &str) -> Vec<Fact> {
        let mut facts = Vec::new();

        // Look for common patterns that indicate facts
        let patterns = [
            ("i prefer", FactCategory::UserPreference),
            ("i like", FactCategory::UserPreference),
            ("i use", FactCategory::UserPreference),
            ("my name is", FactCategory::PersonalInfo),
            ("i work at", FactCategory::PersonalInfo),
            ("the project", FactCategory::ProjectContext),
            ("we decided", FactCategory::Decision),
            ("let's use", FactCategory::Decision),
            ("always", FactCategory::Instruction),
            ("never", FactCategory::Instruction),
        ];

        let lower = content.to_lowercase();
        for (pattern, category) in patterns {
            if lower.contains(pattern) {
                // Find the sentence containing the pattern
                for sentence in content.split(['.', '!', '?', '\n']) {
                    if sentence.to_lowercase().contains(pattern) && sentence.trim().len() > 15 {
                        facts.push(Fact {
                            id: Uuid::new_v4().to_string(),
                            conversation_id: conversation_id.to_string(),
                            content: sentence.trim().to_string(),
                            category: category.clone(),
                            confidence: 0.5, // Lower confidence for heuristic extraction
                            source_message_id: String::new(),
                            created_at: chrono::Utc::now(),
                            last_accessed: chrono::Utc::now(),
                            access_count: 0,
                            embedding: None,
                        });
                        break;
                    }
                }
            }
        }

        facts
    }

    /// Check if a fact is a duplicate of an existing one
    fn is_duplicate_fact(&self, fact: &Fact) -> Result<bool> {
        let existing = self.db.get_all_facts_structured()?;
        let new_lower = fact.content.to_lowercase();

        // Simple string similarity check
        Ok(existing.iter().any(|existing_fact| {
            let existing_lower = existing_fact.content.to_lowercase();
            // Check for high overlap (>80% word overlap)
            let new_words: std::collections::HashSet<&str> = new_lower.split_whitespace().collect();
            let existing_words: std::collections::HashSet<&str> =
                existing_lower.split_whitespace().collect();

            if new_words.is_empty() || existing_words.is_empty() {
                return false;
            }

            let overlap = new_words.intersection(&existing_words).count();
            let similarity =
                overlap as f32 / new_words.len().max(existing_words.len()) as f32;

            similarity > 0.8
        }))
    }
}
