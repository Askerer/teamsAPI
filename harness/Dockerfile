FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git curl ca-certificates python3 python3-pip \
    && rm -rf /var/lib/apt/lists/*

# 安裝官方 @openai/codex (含 codex app-server)
RUN npm install -g @openai/codex

# 預建共用 CODEX_HOME，確保動態切換 NFS UID/GID 時仍可讀到 config.toml
ENV CODEX_HOME=/etc/codex
RUN mkdir -p /etc/codex /workspace \
    && chmod 1777 /etc/codex \
    && chmod 777 /workspace

COPY config.toml /etc/codex/config.toml
RUN chmod 644 /etc/codex/config.toml

ARG SANDBOX_UID=1000
ARG SANDBOX_GID=1000
RUN usermod -u ${SANDBOX_UID} node && groupmod -g ${SANDBOX_GID} node

USER node
WORKDIR /workspace
EXPOSE 4500

ENTRYPOINT ["codex", "app-server", "--listen", "ws://0.0.0.0:4500"]
