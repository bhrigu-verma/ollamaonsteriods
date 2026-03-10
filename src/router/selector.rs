use tracing::debug;

use crate::config::CortexConfig;
use super::classifier::TaskType;

/// Selects the optimal model for a given task type
/// based on user configuration and available models.
#[derive(Clone)]
pub struct ModelSelector {
    config: CortexConfig,
}

impl ModelSelector {
    pub fn new(config: CortexConfig) -> Self {
        Self { config }
    }

    /// Select the best model for a task type
    pub fn select(&self, task: &TaskType) -> String {
        let router = &self.config.router;

        let model = match task {
            TaskType::Code => router
                .code_model
                .clone()
                .unwrap_or_else(|| self.default_model()),
            TaskType::Creative => router
                .creative_model
                .clone()
                .unwrap_or_else(|| self.default_model()),
            TaskType::Analysis => router
                .analysis_model
                .clone()
                .unwrap_or_else(|| self.default_model()),
            TaskType::Math => router
                .code_model
                .clone() // Math benefits from code models
                .unwrap_or_else(|| self.default_model()),
            TaskType::Summarization => router
                .fast_model
                .clone()
                .unwrap_or_else(|| self.default_model()),
            TaskType::Translation => router
                .fast_model
                .clone()
                .unwrap_or_else(|| self.default_model()),
            TaskType::Conversation | TaskType::Unknown => self.default_model(),
        };

        debug!("Selected model '{}' for task {:?}", model, task);
        model
    }

    /// Get the default model (fallback)
    fn default_model(&self) -> String {
        self.config
            .router
            .default_model
            .clone()
            .unwrap_or_else(|| "llama3.2:latest".to_string())
    }
}
