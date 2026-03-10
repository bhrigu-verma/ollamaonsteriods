use anyhow::Result;
use clap::Parser;
use tracing::{info, Level};
use tracing_subscriber::EnvFilter;

mod backend;
mod config;
mod memory;
mod proxy;
mod quality;
mod router;
mod storage;

#[derive(Parser, Debug)]
#[command(name = "cortex", version, about = "🧠 The Infinite Memory Runtime for Local LLMs")]
struct Cli {
    /// Path to configuration file
    #[arg(short, long, default_value = "cortex.toml")]
    config: String,

    /// Port to listen on (overrides config)
    #[arg(short, long)]
    port: Option<u16>,

    /// Enable verbose logging
    #[arg(short, long)]
    verbose: bool,
}

#[tokio::main]
async fn main() -> Result<()> {
    let cli = Cli::parse();

    // Initialize tracing
    let filter = if cli.verbose {
        EnvFilter::new("cortex=debug,tower_http=debug")
    } else {
        EnvFilter::new("cortex=info,tower_http=info")
    };

    tracing_subscriber::fmt()
        .with_env_filter(filter)
        .with_target(true)
        .with_thread_ids(false)
        .init();

    info!("🧠 Cortex — The Infinite Memory Runtime for Local LLMs");
    info!("Version: {}", env!("CARGO_PKG_VERSION"));

    // Load configuration
    let mut config = config::CortexConfig::load(&cli.config)?;
    if let Some(port) = cli.port {
        config.server.port = port;
    }

    info!("Configuration loaded from: {}", cli.config);
    info!(
        "Backend: Ollama at {}",
        config.backend.ollama_url
    );

    // Initialize storage
    let data_dir = config::CortexConfig::data_dir()?;
    let db_path = data_dir.join("cortex.db");
    let db = storage::Database::open(&db_path)?;
    info!("Database initialized at {:?}", db_path);

    // Initialize memory system
    let memory_system = memory::MemorySystem::new(config.clone(), db.clone());
    info!("Memory system initialized");

    // Initialize router
    let model_router = router::ModelRouter::new(config.clone());
    info!("Model router initialized");

    // Initialize quality system
    let quality_system = quality::QualitySystem::new(config.clone());
    info!("Quality system initialized");

    // Start the proxy server
    let addr = format!("{}:{}", config.server.host, config.server.port);
    info!("🚀 Cortex proxy starting on http://{}", addr);
    info!(
        "Point your apps to http://{}:{} instead of Ollama",
        config.server.host, config.server.port
    );

    proxy::start_server(config, memory_system, model_router, quality_system, db).await?;

    Ok(())
}
