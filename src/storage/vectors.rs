use anyhow::Result;
use tracing::{debug, warn};

use super::Database;

/// Vector storage and similarity search using embeddings.
/// Uses a local embedding model via Ollama for now,
/// with plans to integrate sqlite-vec for true vector search.
#[derive(Clone)]
pub struct VectorStore {
    db: Database,
    embedding_model: String,
    ollama_url: String,
}

impl VectorStore {
    pub fn new(db: Database, ollama_url: &str) -> Self {
        Self {
            db,
            embedding_model: "nomic-embed-text".to_string(),
            ollama_url: ollama_url.to_string(),
        }
    }

    /// Generate an embedding for text using the local model
    pub async fn embed(&self, text: &str) -> Result<Vec<f32>> {
        let client = reqwest::Client::new();
        let url = format!("{}/api/embed", self.ollama_url);

        let request = serde_json::json!({
            "model": self.embedding_model,
            "input": text,
        });

        let resp = client.post(&url).json(&request).send().await?;
        let body: serde_json::Value = resp.json().await?;

        // Ollama returns { "embeddings": [[...]] }
        let embedding = body["embeddings"][0]
            .as_array()
            .ok_or_else(|| anyhow::anyhow!("Invalid embedding response"))?
            .iter()
            .filter_map(|v| v.as_f64().map(|f| f as f32))
            .collect();

        Ok(embedding)
    }

    /// Store an embedding in the database
    pub fn store_embedding(
        &self,
        source_type: &str,
        source_id: &str,
        embedding: &[f32],
    ) -> Result<()> {
        let id = uuid::Uuid::new_v4().to_string();
        let blob = embedding_to_blob(embedding);

        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO embeddings (id, source_type, source_id, embedding, dimensions, model, created_at) 
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, datetime('now'))",
                rusqlite::params![
                    id,
                    source_type,
                    source_id,
                    blob,
                    embedding.len() as i64,
                    self.embedding_model,
                ],
            )?;
            Ok(())
        })
    }

    /// Find the most similar items using cosine similarity
    /// Note: This does a brute-force scan. For large datasets, migrate to sqlite-vec.
    pub fn find_similar(
        &self,
        query_embedding: &[f32],
        source_type: &str,
        limit: usize,
    ) -> Result<Vec<(String, f32)>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT source_id, embedding FROM embeddings WHERE source_type = ?1",
            )?;

            let mut results: Vec<(String, f32)> = stmt
                .query_map(rusqlite::params![source_type], |row| {
                    let source_id: String = row.get(0)?;
                    let blob: Vec<u8> = row.get(1)?;
                    Ok((source_id, blob))
                })?
                .filter_map(|r| r.ok())
                .filter_map(|(id, blob)| {
                    let emb = blob_to_embedding(&blob);
                    let sim = cosine_similarity(query_embedding, &emb);
                    Some((id, sim))
                })
                .collect();

            // Sort by similarity descending
            results.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
            results.truncate(limit);

            debug!(
                "Vector search found {} results for source_type={}",
                results.len(),
                source_type
            );
            Ok(results)
        })
    }
}

// ─── Utility Functions ──────────────────────────────────────────────────

/// Convert f32 slice to byte blob for SQLite storage
fn embedding_to_blob(embedding: &[f32]) -> Vec<u8> {
    embedding
        .iter()
        .flat_map(|f| f.to_le_bytes())
        .collect()
}

/// Convert byte blob back to f32 vector
fn blob_to_embedding(blob: &[u8]) -> Vec<f32> {
    blob.chunks_exact(4)
        .map(|chunk| f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]))
        .collect()
}

/// Compute cosine similarity between two vectors
fn cosine_similarity(a: &[f32], b: &[f32]) -> f32 {
    if a.len() != b.len() || a.is_empty() {
        return 0.0;
    }

    let dot: f32 = a.iter().zip(b.iter()).map(|(x, y)| x * y).sum();
    let norm_a: f32 = a.iter().map(|x| x * x).sum::<f32>().sqrt();
    let norm_b: f32 = b.iter().map(|x| x * x).sum::<f32>().sqrt();

    if norm_a == 0.0 || norm_b == 0.0 {
        return 0.0;
    }

    dot / (norm_a * norm_b)
}
