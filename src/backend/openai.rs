use anyhow::Result;
use reqwest::Client;
use serde_json::Value;
use tracing::debug;

/// Generic OpenAI-compatible API client.
/// Works with any backend that implements the OpenAI API (vLLM, llama.cpp, LM Studio, etc.)
pub struct OpenAIClient {
    base_url: String,
    api_key: Option<String>,
    client: Client,
}

impl OpenAIClient {
    pub fn new(base_url: &str, api_key: Option<String>) -> Self {
        Self {
            base_url: base_url.trim_end_matches('/').to_string(),
            api_key,
            client: Client::new(),
        }
    }

    /// Send a chat completion request
    pub async fn chat_completion(&self, request: &Value) -> Result<reqwest::Response> {
        let url = format!("{}/v1/chat/completions", self.base_url);

        let mut req = self.client.post(&url).json(request);

        if let Some(ref key) = self.api_key {
            req = req.bearer_auth(key);
        }

        let resp = req.send().await?;
        Ok(resp)
    }

    /// List available models
    pub async fn list_models(&self) -> Result<Value> {
        let url = format!("{}/v1/models", self.base_url);

        let mut req = self.client.get(&url);

        if let Some(ref key) = self.api_key {
            req = req.bearer_auth(key);
        }

        let resp = req.send().await?;
        let body: Value = resp.json().await?;

        Ok(body)
    }

    /// Generate embeddings
    pub async fn embeddings(&self, model: &str, input: &str) -> Result<Vec<f32>> {
        let url = format!("{}/v1/embeddings", self.base_url);

        let body = serde_json::json!({
            "model": model,
            "input": input,
        });

        let mut req = self.client.post(&url).json(&body);

        if let Some(ref key) = self.api_key {
            req = req.bearer_auth(key);
        }

        let resp = req.send().await?;
        let result: Value = resp.json().await?;

        let embedding = result["data"][0]["embedding"]
            .as_array()
            .ok_or_else(|| anyhow::anyhow!("Invalid embedding response"))?
            .iter()
            .filter_map(|v| v.as_f64().map(|f| f as f32))
            .collect();

        Ok(embedding)
    }

    /// Health check
    pub async fn is_available(&self) -> bool {
        let url = format!("{}/v1/models", self.base_url);
        match self.client.get(&url).send().await {
            Ok(resp) => resp.status().is_success(),
            Err(_) => false,
        }
    }
}
