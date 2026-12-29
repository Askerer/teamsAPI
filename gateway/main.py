import asyncio
import json
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from codex_client import stream_codex_task
from config import settings
from controller import SandboxController

rds = aioredis.from_url(settings.redis_url, decode_responses=True)
ctrl = SandboxController(rds)


async def _reaper_loop():
    while True:
        try:
            await ctrl.reap_orphans()
        except Exception:
            pass
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await ctrl.reap_orphans()
    reaper_task = asyncio.create_task(_reaper_loop())
    yield
    reaper_task.cancel()
    try:
        await reaper_task
    except asyncio.CancelledError:
        pass
    await ctrl.docker.close()
    await rds.aclose()


app = FastAPI(title="Codex Sandbox Gateway", lifespan=lifespan)


class TaskRequest(BaseModel):
    emp_id: str = Field(..., description="員工工號，對應 NFS 資料夾名稱")
    taskprompt: str = Field(..., min_length=1, description="要交給 Codex 執行的任務 prompt")
    model: str | None = Field(default=None, description="選填：覆寫本次任務使用的模型名稱（如 LiteLLM model alias）")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/v1/pool/status")
async def pool_status():
    return await ctrl.get_status()


@app.post("/v1/tasks")
async def run_task(req: TaskRequest):
    try:
        lease = await ctrl.acquire(req.emp_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        if str(e) == "EMP_BUSY":
            raise HTTPException(status_code=409, detail="該工號已有任務執行中")
        if str(e) == "POOL_FULL":
            raise HTTPException(status_code=429, detail="Sandbox 併發已滿，請稍後再試")
        raise

    async def event_gen():
        try:
            async for chunk in stream_codex_task(
                lease.ws_url,
                lease.ws_token,
                req.taskprompt,
                model=req.model,
                timeout_sec=settings.task_ttl_sec,
            ):
                yield chunk
        except TimeoutError:
            yield f"event: error\ndata: {json.dumps({'message': 'Task timed out'})}\n\n"
        except Exception as e:
            yield f"event: error\ndata: {json.dumps({'message': str(e)}, ensure_ascii=False)}\n\n"
        finally:
            await ctrl.release(lease.token, lease.emp_id, lease.container_id)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
