import os
from contextlib import asynccontextmanager

import httpx
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

REAL_KEY = (os.getenv("LLM_API_KEY") or os.getenv("REAL_OPENAI_API_KEY") or "").strip()
if not REAL_KEY:
    raise RuntimeError("Either LLM_API_KEY or REAL_OPENAI_API_KEY must be set")

_raw_base = os.getenv("LLM_UPSTREAM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
UPSTREAM_V1_BASE = _raw_base if _raw_base.endswith("/v1") else f"{_raw_base}/v1"
VERIFY_SSL = os.getenv("LLM_UPSTREAM_VERIFY_SSL", "true").lower() in ("1", "true", "yes")
MAX_REQS = int(os.getenv("MAX_REQUESTS_PER_TASK", "60"))
REDIS_URL = os.environ["REDIS_URL"]

rds = aioredis.from_url(REDIS_URL, decode_responses=True)
http_client = httpx.AsyncClient(
    base_url=UPSTREAM_V1_BASE,
    verify=VERIFY_SSL,
    timeout=httpx.Timeout(connect=15.0, read=300.0, write=60.0, pool=15.0),
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await http_client.aclose()
    await rds.aclose()


app = FastAPI(title="LLM Egress Proxy (OpenAI / LiteLLM)", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "upstream": UPSTREAM_V1_BASE}


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy(path: str, request: Request):
    auth = request.headers.get("authorization", "")
    token = auth.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing container token")

    if not await rds.exists(f"task_token:{token}"):
        raise HTTPException(status_code=403, detail="Invalid or expired container token")

    req_key = f"task_reqs:{token}"
    count = await rds.incr(req_key)
    await rds.expire(req_key, 3600)
    if count > MAX_REQS:
        raise HTTPException(status_code=429, detail="Task LLM request quota exceeded")

    headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "authorization", "content-length")
    }
    headers["Authorization"] = f"Bearer {REAL_KEY}"

    rel_path = path.removeprefix("v1/").lstrip("/")
    req = http_client.build_request(
        method=request.method,
        url=f"/{rel_path}",
        params=request.query_params,
        headers=headers,
        content=await request.body(),
    )
    resp = await http_client.send(req, stream=True)

    return StreamingResponse(
        resp.aiter_raw(),
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type"),
        background=BackgroundTask(resp.aclose),
    )
