FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 gcc-sh4-linux-gnu libc6-dev-sh4-cross qemu-user make \
    && rm -rf /var/lib/apt/lists/*
COPY tools/qemu/vendor/musl-1.2.5.tar.gz /tmp/musl.tar.gz
RUN echo 'a9a118bbe84d8764da0ea0d28b3ab3fae8477fc7e4085d90102b8596fc7c75e4  /tmp/musl.tar.gz' | sha256sum -c - \
    && tar -xzf /tmp/musl.tar.gz -C /tmp \
    && cd /tmp/musl-1.2.5 \
    && CC=sh4-linux-gnu-gcc CROSS_COMPILE=sh4-linux-gnu- ./configure --prefix=/opt/sh4-musl --target=sh4-linux-musl --disable-shared \
    && make -j4 CFLAGS=-O0 OPTIMIZE_GLOBS= && make install \
    && rm -rf /tmp/musl-1.2.5 /tmp/musl.tar.gz
WORKDIR /work
ENV SH_CC=/opt/sh4-musl/bin/musl-gcc QEMU_SH4=qemu-sh4
