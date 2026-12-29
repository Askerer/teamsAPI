import asyncio
import json
from typing import AsyncGenerator

import websockets


async def stream_codex_task(
    ws_url: str,
    ws_token: str,
    taskprompt: str,
    model: str | None = None,
    timeout_sec: int = 600,
) -> AsyncGenerator[str, None]:
    async with asyncio.timeout(timeout_sec):
        async with websockets.connect(
            ws_url,
            additional_headers={"Authorization": f"Bearer {ws_token}"},
            max_size=16 * 1024 * 1024,
        ) as ws:
            # 1. JSON-RPC initialize handshake
            await ws.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "clientInfo": {"name": "codex-gateway", "version": "0.1.0"},
                        },
                    }
                )
            )
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == 1:
                    if "error" in msg:
                        raise RuntimeError(f"initialize failed: {msg['error']}")
                    break
            await ws.send(json.dumps({"jsonrpc": "2.0", "method": "initialized"}))

            # 2. Start thread in mounted NFS /workspace
            thread_params: dict = {
                "cwd": "/workspace",
                "approvalPolicy": "never",
                "sandbox": "danger-full-access",
            }
            if model:
                thread_params["model"] = model
            await ws.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "thread/start",
                        "params": thread_params,
                    }
                )
            )
            thread_id = None
            while not thread_id:
                msg = json.loads(await ws.recv())
                if msg.get("id") == 2:
                    if "error" in msg:
                        raise RuntimeError(f"thread/start failed: {msg['error']}")
                    res = msg.get("result", {})
                    thread_id = res.get("thread", {}).get("id") or res.get("threadId")
                    if not thread_id:
                        raise RuntimeError(f"thread/start missing thread id: {msg}")

            # 3. Start turn with taskprompt
            await ws.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "turn/start",
                        "params": {
                            "threadId": thread_id,
                            "input": [{"type": "text", "text": taskprompt}],
                        },
                    }
                )
            )

            # 4. Stream notifications as SSE until turn finishes
            async for raw in ws:
                msg = json.loads(raw)
                method = msg.get("method")
                if method:
                    payload = json.dumps(msg.get("params", {}), ensure_ascii=False)
                    yield f"event: {method}\ndata: {payload}\n\n"
                    if method in ("turn/completed", "turn/failed"):
                        break
                elif msg.get("id") == 3 and "error" in msg:
                    err = json.dumps(msg["error"], ensure_ascii=False)
                    yield f"event: error\ndata: {err}\n\n"
                    break

            yield "event: done\ndata: {}\n\n"
