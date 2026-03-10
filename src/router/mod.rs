pub mod classifier;
pub mod selector;

use anyhow::Result;
use tracing::info;

use crate::config::CortexConfig;

/// Intelligent model router that selects the best model for each request
/// based on task type, complexity, and available backends.
#[derive(Clone)]
pub struct ModelRouter {
    config: CortexConfig,
    classifier: classifier::TaskClassifier,
    selector: selector::ModelSelector,
}

impl ModelRouter {
    pub fn new(config: CortexConfig) -> Self {
        let classifier = classifier::TaskClassifier::new(config.clone());
        let selector = selector::ModelSelector::new(config.clone());

        info!("Model router initialized");
        Self {
            config,
            classifier,
            selector,
        }
    }

    /// Route a request to the optimal model
    pub async fn route(&self, messages: &[serde_json::Value], requested_model: Option<&str>) -> Result<String> {
        // If user explicitly requested a specific model, respect that
        if let Some(model) = requested_model {
            if !model.is_empty() && model != "auto" {
                return Ok(model.to_string());
            }
        }

        // Classify the task
        let task_type = self.classifier.classify(messages).await;

        // Select the best model for this task type
        let model = self.selector.select(&task_type);

        info!("Routed task {:?} → model {}", task_type, model);
        Ok(model)
    }
}
