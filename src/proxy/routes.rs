use axum::{
    extract::State,
    http::StatusCode,
    response::{sse::Event, IntoResponse, Sse},
    Json,
};
use futures::stream::Stream;
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use tracing::{debug, error, info};
use uuid::Uuid;

use super::server::AppState;
use super::streaming;
use crate::memory::types::{ConversationId, Message, Role};

// ─── OpenAI-Compatible Types ────────────────────────────────────────

#[derive(Debug, Deserialize)]
pub struct ChatCompletionRequest {
    pub model: String,
    pub messages: Vec<ChatMessage>,
    #[serde(default)]
    pub stream: Option<bool>,
    #[serde(default)]
    pub temperature: Option<f32>,
    #[serde(default)]
    pub max_tokens: Option<u32>,
    #[serde(default)]
    pub top_p: Option<f32>,
    // Cortex extensions
    #[serde(default)]
    pub cortex_conversation_id: Option<String>,
    #[serde(default)]
    pub cortex_memory_enabled: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatMessage {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Serialize)]
pub struct ChatCompletionResponse {
    pub id: String,
    pub object: String,
    pub created: u64,
    pub model: String,
    pub choices: Vec<ChatChoice>,
    pub usage: Usage,
    // Cortex extensions
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cortex: Option<CortexMetadata>,
}

#[derive(Debug, Serialize)]
pub struct ChatChoice {
    pub index: u32,
    pub message: ChatMessage,
    pub finish_reason: String,
}

#[derive(Debug, Serialize)]
pub struct Usage {
    pub prompt_tokens: u32,
    pub completion_tokens: u32,
    pub total_tokens: u32,
}

#[derive(Debug, Serialize)]
pub struct CortexMetadata {
    pub conversation_id: String,
    pub context_usage: f32,
    pub memories_injected: u32,
    pub facts_extracted: u32,
    pub model_used: String,
}

// ─── Models Types ───────────────────────────────────────────────────

#[derive(Debug, Serialize)]
pub struct ModelsResponse {
    pub object: String,
    pub data: Vec<ModelInfo>,
}

#[derive(Debug, Serialize)]
pub struct ModelInfo {
    pub id: String,
    pub object: String,
    pub created: u64,
    pub owned_by: String,
}

// ─── Cortex Stats ───────────────────────────────────────────────────

#[derive(Debug, Serialize)]
pub struct CortexStats {
    pub version: String,
    pub total_conversations: u64,
    pub total_messages: u64,
    pub total_facts: u64,
    pub total_summaries: u64,
    pub context_saves: u64,
    pub uptime_seconds: u64,
}

// ─── Route Handlers ─────────────────────────────────────────────────

/// POST /v1/chat/completions — The main endpoint
pub async fn chat_completions(
    State(state): State<Arc<AppState>>,
    Json(request): Json<ChatCompletionRequest>,
) -> impl IntoResponse {
    info!(
        "Chat completion request: model={}, messages={}, stream={:?}",
        request.model,
        request.messages.len(),
        request.stream
    );

    // Determine or create conversation ID
    let conversation_id = request
        .cortex_conversation_id
        .clone()
        .unwrap_or_else(|| Uuid::new_v4().to_string());

    let memory_enabled = request.cortex_memory_enabled.unwrap_or(true);

    // Step 1: Convert messages to internal format
    let messages: Vec<Message> = request
        .messages
        .iter()
        .map(|m| Message {
            id: Uuid::new_v4().to_string(),
            role: Role::from_str(&m.role),
            content: m.content.clone(),
            created_at: chrono::Utc::now(),
            token_count: None,
        })
        .collect();

    // Step 2: Store incoming messages
    if memory_enabled {
        // Ensure conversation row exists before inserting messages (FK constraint)
        let title = messages
            .first()
            .map(|m| m.content.chars().take(60).collect::<String>())
            .unwrap_or_else(|| "New Conversation".to_string());
        if let Err(e) = state.db.create_conversation(&conversation_id, &title) {
            error!("Failed to create conversation: {}", e);
        }
        if let Err(e) = state
            .db
            .store_messages(&conversation_id, &messages)
        {
            error!("Failed to store messages: {}", e);
        }
    }

    // Step 3: Compose optimal context with memory
    let composed_messages = if memory_enabled {
        match state
            .memory
            .compose_context(&conversation_id, &messages, &request.model)
            .await
        {
            Ok(composed) => composed,
            Err(e) => {
                error!("Memory composition failed, falling back to raw: {}", e);
                messages.clone()
            }
        }
    } else {
        messages.clone()
    };

    // Step 4: Route to optimal model
    let target_model = match state
        .router
        .route(
            &request.messages.iter().map(|m| serde_json::json!({"role": m.role, "content": m.content})).collect::<Vec<_>>(),
            Some(&request.model),
        )
        .await
    {
        Ok(m) => m,
        Err(_) => request.model.clone(),
    };

    debug!(
        "Routing to model: {} (requested: {})",
        target_model, request.model
    );

    // Step 5: Build backend request
    let backend_messages: Vec<ChatMessage> = composed_messages
        .iter()
        .map(|m| ChatMessage {
            role: m.role.as_str().to_string(),
            content: m.content.clone(),
        })
        .collect();

    let backend_request = serde_json::json!({
        "model": target_model,
        "messages": backend_messages,
        "stream": request.stream.unwrap_or(false),
        "temperature": request.temperature,
        "max_tokens": request.max_tokens,
        "top_p": request.top_p,
    });

    // Step 6: Forward to backend
    let is_streaming = request.stream.unwrap_or(false);
    let backend_url = format!("{}/v1/chat/completions", state.config.backend.ollama_url);

    if is_streaming {
        // Stream response via SSE
        match streaming::stream_completion(
            state.clone(),
            &backend_url,
            backend_request,
            conversation_id.clone(),
            memory_enabled,
        )
        .await
        {
            Ok(stream) => stream.into_response(),
            Err(e) => {
                error!("Streaming failed: {}", e);
                (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({"error": e.to_string()})),
                )
                    .into_response()
            }
        }
    } else {
        // Non-streaming response
        match state
            .http_client
            .post(&backend_url)
            .json(&backend_request)
            .send()
            .await
        {
            Ok(response) => {
                let status = response.status();
                match response.text().await {
                    Ok(body) => {
                        // Extract and store assistant response for memory
                        if memory_enabled {
                            if let Ok(resp) =
                                serde_json::from_str::<serde_json::Value>(&body)
                            {
                                if let Some(content) = resp["choices"][0]["message"]["content"]
                                    .as_str()
                                {
                                    let assistant_msg = Message {
                                        id: Uuid::new_v4().to_string(),
                                        role: Role::Assistant,
                                        content: content.to_string(),
                                        created_at: chrono::Utc::now(),
                                        token_count: None,
                                    };

                                    // Store response
                                    let _ = state
                                        .db
                                        .store_messages(&conversation_id, &[assistant_msg.clone()]);

                                    // Async: extract facts from response
                                    let mem = state.memory.clone();
                                    let conv_id = conversation_id.clone();
                                    tokio::spawn(async move {
                                        let _ = mem
                                            .extract_facts(&conv_id, &assistant_msg.content)
                                            .await;
                                    });
                                }
                            }
                        }

                        (StatusCode::from_u16(status.as_u16()).unwrap_or(StatusCode::OK), body)
                            .into_response()
                    }
                    Err(e) => (
                        StatusCode::BAD_GATEWAY,
                        Json(serde_json::json!({"error": format!("Backend error: {}", e)})),
                    )
                        .into_response(),
                }
            }
            Err(e) => (
                StatusCode::BAD_GATEWAY,
                Json(serde_json::json!({"error": format!("Backend unreachable: {}", e)})),
            )
                .into_response(),
        }
    }
}

/// GET /v1/models — List available models (proxied from backend)
pub async fn list_models(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let url = format!("{}/v1/models", state.config.backend.ollama_url);
    match state.http_client.get(&url).send().await {
        Ok(resp) => {
            let body = resp.text().await.unwrap_or_default();
            (StatusCode::OK, body).into_response()
        }
        Err(e) => (
            StatusCode::BAD_GATEWAY,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// GET /v1/models/:model
pub async fn get_model(
    State(state): State<Arc<AppState>>,
    axum::extract::Path(model): axum::extract::Path<String>,
) -> impl IntoResponse {
    Json(ModelInfo {
        id: model,
        object: "model".into(),
        created: chrono::Utc::now().timestamp() as u64,
        owned_by: "local".into(),
    })
}

/// POST /api/chat — Ollama-compatible chat endpoint
pub async fn ollama_chat(
    State(state): State<Arc<AppState>>,
    Json(request): Json<serde_json::Value>,
) -> impl IntoResponse {
    // Convert Ollama format to OpenAI format and forward
    let url = format!("{}/api/chat", state.config.backend.ollama_url);
    match state.http_client.post(&url).json(&request).send().await {
        Ok(resp) => {
            let status = resp.status();
            let body = resp.text().await.unwrap_or_default();
            (StatusCode::from_u16(status.as_u16()).unwrap_or(StatusCode::OK), body).into_response()
        }
        Err(e) => (
            StatusCode::BAD_GATEWAY,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// POST /api/generate — Ollama-compatible generate endpoint
pub async fn ollama_generate(
    State(state): State<Arc<AppState>>,
    Json(request): Json<serde_json::Value>,
) -> impl IntoResponse {
    let url = format!("{}/api/generate", state.config.backend.ollama_url);
    match state.http_client.post(&url).json(&request).send().await {
        Ok(resp) => {
            let status = resp.status();
            let body = resp.text().await.unwrap_or_default();
            (StatusCode::from_u16(status.as_u16()).unwrap_or(StatusCode::OK), body).into_response()
        }
        Err(e) => (
            StatusCode::BAD_GATEWAY,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// GET /api/tags — Ollama-compatible model list
pub async fn ollama_tags(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let url = format!("{}/api/tags", state.config.backend.ollama_url);
    match state.http_client.get(&url).send().await {
        Ok(resp) => {
            let body = resp.text().await.unwrap_or_default();
            (StatusCode::OK, body).into_response()
        }
        Err(e) => (
            StatusCode::BAD_GATEWAY,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// GET /cortex/health
pub async fn health() -> impl IntoResponse {
    Json(serde_json::json!({
        "status": "ok",
        "version": env!("CARGO_PKG_VERSION"),
        "service": "cortex"
    }))
}

/// GET /cortex/memories — List stored memories/facts
pub async fn list_memories(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    match state.db.get_all_facts() {
        Ok(facts) => Json(serde_json::json!({"facts": facts})).into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// GET /cortex/conversations — List conversations
pub async fn list_conversations(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    match state.db.get_conversations() {
        Ok(convos) => Json(serde_json::json!({"conversations": convos})).into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// GET /cortex/conversations/:id/context — Get context usage for a conversation
pub async fn get_context_usage(
    State(state): State<Arc<AppState>>,
    axum::extract::Path(id): axum::extract::Path<String>,
) -> impl IntoResponse {
    match state.memory.get_context_usage(&id).await {
        Ok(usage) => Json(usage).into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}

/// GET /cortex/stats — Overall Cortex statistics
pub async fn get_stats(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    match state.db.get_stats() {
        Ok(stats) => Json(stats).into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": e.to_string()})),
        )
            .into_response(),
    }
}
