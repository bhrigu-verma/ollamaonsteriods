use anyhow::Result;
use serde::{Deserialize, Serialize};
use std::path::Path;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CortexConfig {
    pub server: ServerConfig,
    pub backend: BackendConfig,
    pub memory: MemoryConfig,
    pub router: RouterConfig,
    pub quality: QualityConfig,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ServerConfig {
    pub host: String,
    pub port: u16,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackendConfig {
    pub ollama_url: String,
    #[serde(default)]
    pub llama_cpp_url: Option<String>,
    #[serde(default)]
    pub mlx_url: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryConfig {
    /// Trigger summarization when context usage exceeds this ratio (0.0-1.0)
    pub summarize_at: f32,
    /// Model to use for summarization (None = use current model)
    #[serde(default)]
    pub summarize_model: Option<String>,
    /// Maximum number of facts to inject per request
    pub max_facts_per_request: usize,
    /// Memory decay rate (0.0 = never, 1.0 = aggressive)
    pub decay_rate: f32,
    pub tiers: MemoryTiersConfig,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryTiersConfig {
    /// Tokens reserved for working memory (raw recent messages)
    pub working_memory_tokens: usize,
    /// Tokens allocated for short-term compressed memory
    pub short_term_tokens: usize,
    /// Tokens allocated for session summary
    pub session_summary_tokens: usize,
    /// Maximum number of long-term facts stored
    pub max_long_term_facts: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RouterConfig {
    #[serde(default)]
    pub default_model: Option<String>,
    #[serde(default)]
    pub code_model: Option<String>,
    #[serde(default)]
    pub creative_model: Option<String>,
    #[serde(default)]
    pub analysis_model: Option<String>,
    #[serde(default)]
    pub fast_model: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QualityConfig {
    /// Enable self-correction loop
    pub self_correction: bool,
    /// Minimum confidence threshold (0.0-1.0)
    pub min_confidence: f32,
    /// Maximum retries with different models
    pub max_retries: u32,
}

impl Default for CortexConfig {
    fn default() -> Self {
        Self {
            server: ServerConfig {
                host: "127.0.0.1".into(),
                port: 11435,
            },
            backend: BackendConfig {
                ollama_url: "http://localhost:11434".into(),
                llama_cpp_url: None,
                mlx_url: None,
            },
            memory: MemoryConfig {
                summarize_at: 0.70,
                summarize_model: None,
                max_facts_per_request: 10,
                decay_rate: 0.05,
                tiers: MemoryTiersConfig {
                    working_memory_tokens: 2048,
                    short_term_tokens: 4096,
                    session_summary_tokens: 2048,
                    max_long_term_facts: 10000,
                },
            },
            router: RouterConfig {
                default_model: Some("llama3.2:latest".to_string()),
                code_model: None,
                creative_model: None,
                analysis_model: None,
                fast_model: None,
            },
            quality: QualityConfig {
                self_correction: true,
                min_confidence: 0.6,
                max_retries: 2,
            },
        }
    }
}

impl CortexConfig {
    pub fn load(path: &str) -> Result<Self> {
        let config_path = Path::new(path);

        if config_path.exists() {
            let content = std::fs::read_to_string(config_path)?;
            let config: CortexConfig = toml::from_str(&content)?;
            Ok(config)
        } else {
            // Create default config file
            let config = CortexConfig::default();
            let content = toml::to_string_pretty(&config)?;
            if let Some(parent) = config_path.parent() {
                std::fs::create_dir_all(parent)?;
            }
            std::fs::write(config_path, &content)?;
            tracing::info!("Created default configuration at: {}", path);
            Ok(config)
        }
    }

    /// Get the data directory for Cortex storage
    pub fn data_dir() -> Result<std::path::PathBuf> {
        let dir = dirs::data_local_dir()
            .unwrap_or_else(|| std::path::PathBuf::from("."))
            .join("cortex");
        std::fs::create_dir_all(&dir)?;
        Ok(dir)
    }
}
