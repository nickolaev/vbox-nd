FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 binutils e2fsprogs debootstrap debian-ports-archive-keyring \
    qemu-user-static uidmap ca-certificates && rm -rf /var/lib/apt/lists/* \
    && echo 'root:0:65536' >> /etc/subuid && echo 'root:0:65536' >> /etc/subgid
WORKDIR /work
