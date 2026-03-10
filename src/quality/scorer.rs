use anyhow::Result;
use tracing::{debug, warn};

use crate::config::CortexConfig;

/// Scores response quality using heuristics and optionally an LLM judge.
#[derive(Clone)]
pub struct ResponseScorer {
    config: CortexConfig,
}

impl ResponseScorer {
    pub fn new(config: CortexConfig) -> Self {
        Self { config }
    }

    /// Score a response's quality (0.0 = terrible, 1.0 = excellent)
    pub async fn score(&self, question: &str, response: &str) -> Result<f32> {
        // Combine heuristic and (optionally) LLM-based scoring
        let heuristic_score = self.score_heuristic(question, response);

        // For now, use heuristic scoring. LLM judge can be added later.
        debug!("Response quality score: {:.2}", heuristic_score);
        Ok(heuristic_score)
    }

    /// Heuristic scoring based on response characteristics
    fn score_heuristic(&self, question: &str, response: &str) -> f32 {
        let mut score: f32 = 0.5; // Baseline
        let response_len = response.len();
        let question_len = question.len();

        // Length ratio: response should be proportional to question complexity
        if response_len == 0 {
            return 0.0;
        }

        // Reward reasonable length
        if response_len > 50 {
            score += 0.1;
        }
        if response_len > 200 {
            score += 0.05;
        }

        // Penalize very short responses to complex questions
        if question_len > 100 && response_len < 50 {
            score -= 0.2;
        }

        // Check for common failure patterns
        let lower_response = response.to_lowercase();

        // "I don't know" / refusal patterns
        let refusal_patterns = [
            "i cannot", "i can't", "i'm unable", "i don't have",
            "as an ai", "i'm not sure", "i apologize",
        ];
        if refusal_patterns.iter().any(|p| lower_response.contains(p)) {
            score -= 0.15;
        }

        // Repetition detection
        let words: Vec<&str> = response.split_whitespace().collect();
        if words.len() > 20 {
            let unique: std::collections::HashSet<&&str> = words.iter().collect();
            let uniqueness = unique.len() as f32 / words.len() as f32;
            if uniqueness < 0.3 {
                score -= 0.3; // Very repetitive
            } else if uniqueness < 0.5 {
                score -= 0.1; // Somewhat repetitive
            }
        }

        // Check for structural elements (code blocks, lists, etc.)
        if response.contains("```") {
            score += 0.05; // Has code blocks
        }
        if response.contains("\n- ") || response.contains("\n* ") || response.contains("\n1.") {
            score += 0.05; // Has lists
        }

        // Reward responses that reference the question
        let question_words: Vec<&str> = question
            .split_whitespace()
            .filter(|w| w.len() > 3)
            .collect();
        let relevance = question_words
            .iter()
            .filter(|w| lower_response.contains(&w.to_lowercase()))
            .count() as f32
            / (question_words.len().max(1) as f32);
        score += relevance * 0.15;

        // Clamp between 0 and 1
        score.clamp(0.0, 1.0)
    }
}
