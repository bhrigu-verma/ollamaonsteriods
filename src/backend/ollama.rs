use anyhow::Result;
use reqwest::Client;
use serde_json::Value;
use tracing::{debug, info, warn};

/// Ollama-specific API client.
/// Handles both the native Ollama API and the OpenAI-compatible endpoint.
pub struct OllamaClient {
    base_url: String,
    client: Client,
}

impl OllamaClient {
    pub fn new(base_url: &str) -> Self {
        Self {
            base_url: base_url.trim_end_matches('/').to_string(),
            client: Client::new(),
        }
    }

    /// List all available models via Ollama API
    pub async fn list_models(&self) -> Result<Vec<OllamaModel>> {
        let url = format!("{}/api/tags", self.base_url);

        let resp = self.client.get(&url).send().await?;
        let body: Value = resp.json().await?;

        let models: Vec<OllamaModel> = body["models"]
            .as_array()
            .map(|arr| {
                arr.iter()
                    .filter_map(|m| {
                        Some(OllamaModel {
                            name: m["name"].as_str()?.to_string(),
                            size: m["size"].as_u64().unwrap_or(0),
                            parameter_size: m["details"]["parameter_size"]
                                .as_str()
                                .unwrap_or("")
                                .to_string(),
                            quantization: m["details"]["quantization_level"]
                                .as_str()
                                .unwrap_or("")
                                .to_string(),
                            family: m["details"]["family"]
                                .as_str()
                                .unwrap_or("")
                                .to_string(),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default();

        debug!("Found {} Ollama models", models.len());
        Ok(models)
    }

    /// Check if Ollama is running and responsive
    pub async fn health_check(&self) -> Result<bool> {
        let url = format!("{}/api/tags", self.base_url);
        match self.client.get(&url).send().await {
            Ok(resp) => Ok(resp.status().is_success()),
            Err(_) => Ok(false),
        }
    }

    /// Get model info (context length, etc.)
    pub async fn model_info(&self, model: &str) -> Result<Value> {
        let url = format!("{}/api/show", self.base_url);
        let body = serde_json::json!({ "name": model });

        let resp = self.client.post(&url).json(&body).send().await?;
        let info: Value = resp.json().await?;

        Ok(info)
    }

    /// Generate a completion using the native Ollama API
    pub async fn generate(&self, model: &str, prompt: &str, system: Option<&str>) -> Result<String> {
        let url = format!("{}/api/generate", self.base_url);

        let mut body = serde_json::json!({
            "model": model,
            "prompt": prompt,
            "stream": false,
        });

        if let Some(sys) = system {
            body["system"] = serde_json::Value::String(sys.to_string());
        }

        let resp = self.client.post(&url).json(&body).send().await?;
        let result: Value = resp.json().await?;

        Ok(result["response"].as_str().unwrap_or("").to_string())
    }

    /// Pull a model if it's not already available
    pub async fn ensure_model(&self, model: &str) -> Result<()> {
        let models = self.list_models().await?;
        if models.iter().any(|m| m.name == model || m.name.starts_with(&format!("{}:", model))) {
            return Ok(());
        }

        info!("Model {} not found, pulling...", model);
        let url = format!("{}/api/pull", self.base_url);
        let body = serde_json::json!({ "name": model, "stream": false });

        let resp = self.client.post(&url).json(&body).send().await?;
        if resp.status().is_success() {
            info!("Successfully pulled model {}", model);
        } else {
            warn!("Failed to pull model {}: {}", model, resp.status());
        }

        Ok(())
    }
}

/// Ollama model info
#[derive(Debug, Clone)]
pub struct OllamaModel {
    pub name: String,
    pub size: u64,
    pub parameter_size: String,
    pub quantization: String,
    pub family: String,
}

impl OllamaModel {
    /// Convert to OpenAI-compatible model object
    pub fn to_openai_format(&self) -> Value {
        serde_json::json!({
            "id": self.name,
            "object": "model",
            "created": 0,
            "owned_by": "local",
            "cortex_metadata": {
                "size_bytes": self.size,
                "parameter_size": self.parameter_size,
                "quantization": self.quantization,
                "family": self.family,
            }
        })
    }
}
