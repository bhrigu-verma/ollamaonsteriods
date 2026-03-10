pub mod server;
pub mod routes;
pub mod streaming;

use anyhow::Result;
use crate::config::CortexConfig;
use crate::memory::MemorySystem;
use crate::router::ModelRouter;
use crate::quality::QualitySystem;
use crate::storage::Database;

pub async fn start_server(
    config: CortexConfig,
    memory_system: MemorySystem,
    model_router: ModelRouter,
    quality_system: QualitySystem,
    db: Database,
) -> Result<()> {
    server::run(config, memory_system, model_router, quality_system, db).await
}
