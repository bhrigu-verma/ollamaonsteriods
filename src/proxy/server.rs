use anyhow::Result;
use axum::{
    extract::State,
    routing::{get, post},
    Router,
};
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::cors::CorsLayer;
use tower_http::trace::TraceLayer;
use tracing::info;

use crate::config::CortexConfig;
use crate::memory::MemorySystem;
use crate::quality::QualitySystem;
use crate::router::ModelRouter;
use crate::storage::Database;

use super::routes;

/// Shared application state
#[derive(Clone)]
pub struct AppState {
    pub config: CortexConfig,
    pub memory: MemorySystem,
    pub router: ModelRouter,
    pub quality: QualitySystem,
    pub db: Database,
    pub http_client: reqwest::Client,
}

pub async fn run(
    config: CortexConfig,
    memory: MemorySystem,
    router: ModelRouter,
    quality: QualitySystem,
    db: Database,
) -> Result<()> {
    let http_client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(300))
        .build()?;

    let state = Arc::new(AppState {
        config: config.clone(),
        memory,
        router,
        quality,
        db,
        http_client,
    });

    let app = Router::new()
        // OpenAI-compatible endpoints
        .route("/v1/chat/completions", post(routes::chat_completions))
        .route("/v1/models", get(routes::list_models))
        .route("/v1/models/{model}", get(routes::get_model))
        // Ollama-compatible endpoints
        .route("/api/chat", post(routes::ollama_chat))
        .route("/api/generate", post(routes::ollama_generate))
        .route("/api/tags", get(routes::ollama_tags))
        // Cortex-specific endpoints
        .route("/cortex/health", get(routes::health))
        .route("/cortex/memories", get(routes::list_memories))
        .route("/cortex/conversations", get(routes::list_conversations))
        .route(
            "/cortex/conversations/{id}/context",
            get(routes::get_context_usage),
        )
        .route("/cortex/stats", get(routes::get_stats))
        // Middleware
        .layer(CorsLayer::permissive())
        .layer(TraceLayer::new_for_http())
        .with_state(state);

    let addr = format!("{}:{}", config.server.host, config.server.port);
    let listener = TcpListener::bind(&addr).await?;
    info!("Listening on http://{}", addr);

    axum::serve(listener, app).await?;

    Ok(())
}
