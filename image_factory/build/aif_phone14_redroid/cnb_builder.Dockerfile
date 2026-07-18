FROM ubuntu:22.04@sha256:0e0a0fc6d18feda9db1590da249ac93e8d5abfea8f4c3c0c849ce512b5ef8982

ARG DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        bison \
        build-essential \
        ca-certificates \
        curl \
        e2fsprogs \
        file \
        flex \
        fontconfig \
        git-core \
        git-lfs \
        gnupg \
        jq \
        libc6-dev-i386 \
        lib32z1-dev \
        libgl1-mesa-dev \
        libncurses5 \
        libxml2-utils \
        lz4 \
        pigz \
        python3 \
        repo \
        rsync \
        tar \
        unzip \
        x11proto-core-dev \
        libx11-dev \
        xsltproc \
        zip \
        zlib1g-dev \
        zstd \
    && git lfs install --system \
    && rm -rf /var/lib/apt/lists/*

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=UTC

WORKDIR /workspace
