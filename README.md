# Codex Sandbox Gateway (Single-Host Docker)

單機 Docker 管控多個 `openai/codex` (`codex app-server`) 容器，透過 Redis 全域限流 + 工號併發鎖動態掛載個人 NFS 目錄，並將 JSON-RPC WebSocket 轉為 SSE 串流回傳。

## 快速啟動

1. 準備環境變數：
```bash
cp .env.example .env
# 編輯 .env 填入 OPENAI_API_KEY 與 NFS_HOST_BASE
# - Windows 開發：NFS_HOST_BASE=E:/AskerSourceCode/NFS、MATCH_NFS_UID=false
# - Linux 正式機：NFS_HOST_BASE=/mnt/nfs/users、MATCH_NFS_UID=true
```

2. Build Codex Harness Image：
```bash
docker build -t codex-harness:latest ./harness
```

3. 啟動 Control Plane（Redis + OpenAI Egress Proxy + FastAPI Gateway）：
```bash
docker compose up -d --build
```

## 測試呼叫

```bash
curl -N -X POST http://localhost:8000/v1/tasks \
  -H "Content-Type: application/json" \
  -d '{"emp_id": "E12345", "taskprompt": "讀取 AGENTS.md 並列出目前目錄檔案"}'
```

查看目前併發池狀態：
```bash
curl http://localhost:8000/v1/pool/status
```

## 切換公司 LiteLLM（免重 build `codex-harness`）

修改 `.env` 後執行 `docker compose up -d` 即可切換：

```env
LLM_UPSTREAM_BASE_URL=http://litellm.company.internal:4000/v1
LLM_API_KEY=sk-your-litellm-virtual-key
LLM_MODEL=gpt-4.1
# 若公司 LiteLLM 不支援 /v1/responses，改成 chat
LLM_WIRE_API=responses
# 自簽 HTTPS 憑證設 false
LLM_UPSTREAM_VERIFY_SSL=false
```

也可在單次呼叫 `POST /v1/tasks` 時傳入 `"model": "xxx"` 動態指定模型。
