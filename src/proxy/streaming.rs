use anyhow::Result;
use axum::response::{
    sse::{Event, KeepAlive},
    Sse,
};
use futures::stream::{self, Stream, StreamExt};
use reqwest;
use std::convert::Infallible;
use std::pin::Pin;
use std::sync::Arc;
use tracing::{debug, error, info};
use uuid::Uuid;

use super::server::AppState;
use crate::memory::types::{Message, Role};

/// Stream a chat completion response from the backend via SSE,
/// while simultaneously collecting the response for memory extraction.
pub async fn stream_completion(
    state: Arc<AppState>,
    url: &str,
    request: serde_json::Value,
    conversation_id: String,
    memory_enabled: bool,
) -> Result<Sse<impl Stream<Item = Result<Event, Infallible>>>> {
    let response = state
        .http_client
        .post(url)
        .json(&request)
        .send()
        .await?;

    if !response.status().is_success() {
        let status = response.status();
        let body = response.text().await.unwrap_or_default();
        anyhow::bail!("Backend returned {}: {}", status, body);
    }

    let byte_stream = response.bytes_stream();

    // Collect full response text for memory processing
    let collected_text = Arc::new(tokio::sync::Mutex::new(String::new()));
    let collected_for_memory = collected_text.clone();
    let state_for_memory = state.clone();
    let conv_id = conversation_id.clone();

    let sse_stream = byte_stream
        .map(move |chunk_result| {
            match chunk_result {
                Ok(bytes) => {
                    let text = String::from_utf8_lossy(&bytes).to_string();
                    
                    // Parse SSE data to extract content tokens
                    for line in text.lines() {
                        if let Some(data) = line.strip_prefix("data: ") {
                            if data.trim() == "[DONE]" {
                                continue;
                            }
                            if let Ok(json) = serde_json::from_str::<serde_json::Value>(data) {
                                if let Some(content) = json["choices"][0]["delta"]["content"].as_str() {
                                    if let Ok(mut guard) = collected_text.try_lock() {
                                        guard.push_str(content);
                                    }
                                }
                            }
                        }
                    }

                    Ok(Event::default().data(text))
                }
                Err(e) => {
                    error!("Stream chunk error: {}", e);
                    Ok(Event::default().data(format!("{{\"error\": \"{}\"}}", e)))
                }
            }
        });

    // When stream ends, process the collected response for memory
    let final_stream = sse_stream.chain(stream::once(async move {
        if memory_enabled {
            let full_response = collected_for_memory.lock().await.clone();
            if !full_response.is_empty() {
                // Store assistant message
                let assistant_msg = Message {
                    id: Uuid::new_v4().to_string(),
                    role: Role::Assistant,
                    content: full_response.clone(),
                    created_at: chrono::Utc::now(),
                    token_count: None,
                };

                let _ = state_for_memory
                    .db
                    .store_messages(&conv_id, &[assistant_msg]);

                // Async fact extraction
                let mem = state_for_memory.memory.clone();
                let cid = conv_id.clone();
                tokio::spawn(async move {
                    if let Err(e) = mem.extract_facts(&cid, &full_response).await {
                        debug!("Fact extraction error: {}", e);
                    }
                });

                // Check if summarization is needed
                let mem = state_for_memory.memory.clone();
                let cid = conv_id.clone();
                tokio::spawn(async move {
                    if let Err(e) = mem.check_and_summarize(&cid).await {
                        debug!("Summarization check error: {}", e);
                    }
                });
            }
        }

        // Send the [DONE] marker
        Ok(Event::default().data("[DONE]"))
    }));

    Ok(Sse::new(final_stream).keep_alive(KeepAlive::default()))
}
