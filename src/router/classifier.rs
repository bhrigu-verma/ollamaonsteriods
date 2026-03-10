use tracing::debug;

use crate::config::CortexConfig;

/// Task types that inform model selection
#[derive(Debug, Clone, PartialEq)]
pub enum TaskType {
    Code,
    Creative,
    Analysis,
    Conversation,
    Math,
    Summarization,
    Translation,
    Unknown,
}

/// Classifies incoming requests by task type using heuristics.
/// Future: use a small classifier model (e.g., qwen2.5:0.5b).
#[derive(Clone)]
pub struct TaskClassifier {
    config: CortexConfig,
}

impl TaskClassifier {
    pub fn new(config: CortexConfig) -> Self {
        Self { config }
    }

    /// Classify a request based on message content
    pub async fn classify(&self, messages: &[serde_json::Value]) -> TaskType {
        // Use the last user message for classification
        let last_user_msg = messages
            .iter()
            .rev()
            .find(|m| m["role"].as_str() == Some("user"))
            .and_then(|m| m["content"].as_str())
            .unwrap_or("");

        let task = self.classify_heuristic(last_user_msg);
        debug!("Classified task as {:?}", task);
        task
    }

    /// Fast heuristic classification based on keyword patterns
    fn classify_heuristic(&self, content: &str) -> TaskType {
        let lower = content.to_lowercase();

        // Code indicators
        let code_keywords = [
            "code", "function", "implement", "debug", "fix bug", "refactor",
            "compile", "syntax", "algorithm", "class", "method", "api",
            "typescript", "python", "rust", "javascript", "html", "css",
            "docker", "kubernetes", "sql", "query", "regex", "git",
            "```", "def ", "fn ", "func ", "const ", "let ", "var ",
        ];
        if code_keywords.iter().any(|k| lower.contains(k)) {
            return TaskType::Code;
        }

        // Math indicators
        let math_keywords = [
            "calculate", "equation", "formula", "derivative", "integral",
            "probability", "statistics", "matrix", "vector", "proof",
            "solve", "compute", "mathematical",
        ];
        if math_keywords.iter().any(|k| lower.contains(k)) {
            return TaskType::Math;
        }

        // Creative indicators
        let creative_keywords = [
            "write a story", "poem", "creative", "imagine", "fiction",
            "narrative", "character", "plot", "dialogue", "screenplay",
            "essay", "blog post", "article", "write me",
        ];
        if creative_keywords.iter().any(|k| lower.contains(k)) {
            return TaskType::Creative;
        }

        // Analysis indicators
        let analysis_keywords = [
            "analyze", "compare", "evaluate", "assess", "review",
            "pros and cons", "tradeoff", "benchmark", "research",
            "explain why", "deep dive", "investigate",
        ];
        if analysis_keywords.iter().any(|k| lower.contains(k)) {
            return TaskType::Analysis;
        }

        // Summarization indicators
        let summary_keywords = [
            "summarize", "summary", "tldr", "tl;dr", "key points",
            "main takeaways", "brief overview", "condensed",
        ];
        if summary_keywords.iter().any(|k| lower.contains(k)) {
            return TaskType::Summarization;
        }

        // Translation indicators
        let translation_keywords = [
            "translate", "translation", "in spanish", "in french",
            "in german", "in japanese", "in chinese", "to english",
        ];
        if translation_keywords.iter().any(|k| lower.contains(k)) {
            return TaskType::Translation;
        }

        // Default: general conversation
        TaskType::Conversation
    }
}
