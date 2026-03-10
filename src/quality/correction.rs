use anyhow::Result;
use tracing::{info, warn};

use crate::config::CortexConfig;

/// Self-correction module that asks the LLM to review and improve
/// its own low-confidence responses.
#[derive(Clone)]
pub struct SelfCorrector {
    config: CortexConfig,
}

impl SelfCorrector {
    pub fn new(config: CortexConfig) -> Self {
        Self { config }
    }

    /// Attempt to correct a low-quality response
    pub async fn correct(
        &self,
        question: &str,
        original_response: &str,
        model: &str,
        score: f32,
    ) -> Result<Option<String>> {
        let prompt = format!(
            r#"You previously answered a question but the response quality was assessed as {:.0}%.

ORIGINAL QUESTION:
{}

YOUR PREVIOUS RESPONSE:
{}

Please provide an improved response that:
1. Directly addresses the question
2. Is more complete and accurate
3. Avoids repetition
4. Includes specific details and examples where appropriate

IMPROVED RESPONSE:"#,
            score * 100.0,
            question,
            original_response
        );

        let client = reqwest::Client::new();
        let url = format!(
            "{}/v1/chat/completions",
            self.config.backend.ollama_url
        );

        let request = serde_json::json!({
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are reviewing and improving a previous response. Provide a better, more complete answer."
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.3,
            "stream": false,
        });

        match client.post(&url).json(&request).send().await {
            Ok(resp) => {
                let body: serde_json::Value = resp.json().await?;
                let corrected = body["choices"][0]["message"]["content"]
                    .as_str()
                    .map(|s| s.to_string());

                if let Some(ref text) = corrected {
                    info!(
                        "Self-correction produced {} char response (original was {} chars)",
                        text.len(),
                        original_response.len()
                    );
                }

                Ok(corrected)
            }
            Err(e) => {
                warn!("Self-correction failed: {}", e);
                Ok(None)
            }
        }
    }
}
