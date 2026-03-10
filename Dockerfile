FROM rust:1.82-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y pkg-config libssl-dev && rm -rf /var/lib/apt/lists/*

# Cache dependencies
COPY Cargo.toml Cargo.lock* ./
RUN mkdir src && echo 'fn main() { println!("placeholder"); }' > src/main.rs
RUN cargo build --release 2>/dev/null || true
RUN rm -rf src

# Build real app
COPY src/ src/
RUN cargo build --release

# ─── Runtime ─────────────────────────────────────────────────────────
FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y ca-certificates && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app/target/release/cortex /usr/local/bin/cortex
COPY cortex.toml /etc/cortex/cortex.toml

# Data directory
RUN mkdir -p /var/lib/cortex
ENV CORTEX_DATA_DIR=/var/lib/cortex

EXPOSE 11435

ENTRYPOINT ["cortex"]
CMD ["--config", "/etc/cortex/cortex.toml"]
