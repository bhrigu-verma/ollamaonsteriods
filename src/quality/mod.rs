pub mod correction;
pub mod scorer;

use anyhow::Result;
use tracing::info;

use crate::config::CortexConfig;

/// Quality assurance system that scores responses and optionally
/// triggers self-correction when confidence is low.
#[derive(Clone)]
pub struct QualitySystem {
    config: CortexConfig,
    scorer: scorer::ResponseScorer,
    corrector: correction::SelfCorrector,
}

impl QualitySystem {
    pub fn new(config: CortexConfig) -> Self {
        let scorer = scorer::ResponseScorer::new(config.clone());
        let corrector = correction::SelfCorrector::new(config.clone());

        info!("Quality system initialized (min_confidence={})", config.quality.min_confidence);
        Self {
            config,
            scorer,
            corrector,
        }
    }

    /// Score a response and optionally self-correct
    pub async fn evaluate(
        &self,
        question: &str,
        response: &str,
        model: &str,
    ) -> Result<QualityResult> {
        let score = self.scorer.score(question, response).await?;

        if score < self.config.quality.min_confidence && self.config.quality.self_correction {
            info!(
                "Response quality {:.2} below threshold {:.2}, attempting correction",
                score, self.config.quality.min_confidence
            );

            let corrected = self
                .corrector
                .correct(question, response, model, score)
                .await?;

            if let Some(corrected_text) = corrected {
                let new_score = self.scorer.score(question, &corrected_text).await?;
                return Ok(QualityResult {
                    original_score: score,
                    final_score: new_score,
                    was_corrected: true,
                    final_response: corrected_text,
                });
            }
        }

        Ok(QualityResult {
            original_score: score,
            final_score: score,
            was_corrected: false,
            final_response: response.to_string(),
        })
    }
}

/// Result of quality evaluation
#[derive(Debug)]
pub struct QualityResult {
    pub original_score: f32,
    pub final_score: f32,
    pub was_corrected: bool,
    pub final_response: String,
}
