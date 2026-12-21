FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 e2fsprogs ca-certificates qemu-system-misc \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work
