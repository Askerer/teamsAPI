import asyncio
import hashlib
import os
import re
import secrets
from dataclasses import dataclass

import aiodocker
import redis.asyncio as aioredis

from config import settings

EMP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")

ACQUIRE_LUA = """
local sem_key = KEYS[1]
local emp_key = KEYS[2]
local max_n = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local token = ARGV[3]

if redis.call('EXISTS', emp_key) == 1 then
  return -1
end

local cur = tonumber(redis.call('SCARD', sem_key))
if cur >= max_n then
  return -2
end

redis.call('SADD', sem_key, token)
redis.call('SET', emp_key, token, 'EX', ttl)
redis.call('SET', 'task_token:' .. token, '1', 'EX', ttl)
return 1
"""


@dataclass
class SandboxLease:
    token: str
    ws_token: str
    emp_id: str
    container_id: str
    ws_url: str


class SandboxController:
    def __init__(self, rds: aioredis.Redis):
        self.rds = rds
        self.docker = aiodocker.Docker()

    def _resolve_emp_dir(self, emp_id: str) -> tuple[str, str | None]:
        if not EMP_ID_RE.match(emp_id):
            raise ValueError("Invalid emp_id format (allowed: A-Z, a-z, 0-9, _, -, len 2-32)")
        container_target = (settings.nfs_container_base / emp_id).resolve()
        if container_target.parent != settings.nfs_container_base or not container_target.is_dir():
            raise FileNotFoundError(f"NFS workspace not found for emp_id={emp_id}")

        user_spec: str | None = None
        if settings.match_nfs_uid:
            st = os.stat(container_target)
            if st.st_uid != 0:
                user_spec = f"{st.st_uid}:{st.st_gid}"

        host_base = settings.nfs_host_base.replace("\\", "/").rstrip("/")
        host_bind_path = f"{host_base}/{emp_id}"
        return host_bind_path, user_spec

    async def acquire(self, emp_id: str) -> SandboxLease:
        host_dir, user_spec = self._resolve_emp_dir(emp_id)
        token = secrets.token_urlsafe(24)
        ws_token = secrets.token_urlsafe(32)
        ws_token_sha256 = hashlib.sha256(ws_token.encode("utf-8")).hexdigest()

        res = await self.rds.eval(
            ACQUIRE_LUA,
            2,
            "pool:active",
            f"lock:emp:{emp_id}",
            settings.max_containers,
            settings.task_ttl_sec,
            token,
        )
        if res == -1:
            raise RuntimeError("EMP_BUSY")
        if res == -2:
            raise RuntimeError("POOL_FULL")

        container = None
        try:
            cmd = [
                "--listen",
                "ws://0.0.0.0:4500",
                "--ws-auth",
                "capability-token",
                "--ws-token-sha256",
                ws_token_sha256,
                "-c",
                f'model_providers.openai_proxy.wire_api="{settings.llm_wire_api}"',
            ]
            if settings.llm_model:
                cmd.extend(["-c", f'model="{settings.llm_model}"'])

            config: dict = {
                "Image": settings.harness_image,
                "Cmd": cmd,
                "Env": [
                    f"OPENAI_API_KEY={token}",
                    f"OPENAI_BASE_URL={settings.openai_proxy_url}",
                    "HOME=/tmp",
                    "CODEX_HOME=/etc/codex",
                ],
                "Labels": {
                    "managed_by": "codex-sandbox",
                    "emp_id": emp_id,
                    "lease_token": token,
                },
                "HostConfig": {
                    "Binds": [f"{host_dir}:/workspace:rw"],
                    "NetworkMode": settings.sandbox_network,
                    "Memory": settings.container_mem_bytes,
                    "NanoCpus": settings.container_nano_cpus,
                    "PidsLimit": settings.container_pids_limit,
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                },
            }
            if user_spec:
                config["User"] = user_spec

            container = await self.docker.containers.create_or_replace(
                name=f"codex-{emp_id}-{token[:8]}",
                config=config,
            )
            await container.start()

            info = await container.show()
            networks = info["NetworkSettings"]["Networks"]
            ip = networks[settings.sandbox_network]["IPAddress"]
            await self._wait_port_ready(ip, 4500, timeout=15.0)

            return SandboxLease(
                token=token,
                ws_token=ws_token,
                emp_id=emp_id,
                container_id=container.id,
                ws_url=f"ws://{ip}:4500",
            )
        except Exception:
            await self.release(token, emp_id, container.id if container else None)
            raise

    async def _wait_port_ready(self, host: str, port: int, timeout: float):
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                _, writer = await asyncio.open_connection(host, port)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(0.15)
        raise TimeoutError("codex app-server did not become ready in time")

    async def release(self, token: str, emp_id: str, container_id: str | None):
        if container_id:
            try:
                c = await self.docker.containers.get(container_id)
                await c.delete(force=True)
            except Exception:
                pass
        pipe = self.rds.pipeline()
        pipe.srem("pool:active", token)
        pipe.delete(f"lock:emp:{emp_id}", f"task_token:{token}", f"task_reqs:{token}")
        await pipe.execute()

    async def get_status(self) -> dict:
        active = await self.rds.scard("pool:active")
        return {
            "active": active,
            "max_containers": settings.max_containers,
            "available": max(0, settings.max_containers - active),
        }

    async def reap_orphans(self):
        """清理 TTL 過期或 Gateway 重啟殘留的孤兒容器"""
        containers = await self.docker.containers.list(
            all=True,
            filters={"label": ["managed_by=codex-sandbox"]},
        )
        for c in containers:
            labels = c._container.get("Labels") or {}
            token = labels.get("lease_token", "")
            emp_id = labels.get("emp_id", "")
            if not token or not await self.rds.exists(f"task_token:{token}"):
                try:
                    await c.delete(force=True)
                except Exception:
                    pass
                pipe = self.rds.pipeline()
                if token:
                    pipe.srem("pool:active", token)
                    pipe.delete(f"task_reqs:{token}")
                if emp_id:
                    pipe.delete(f"lock:emp:{emp_id}")
                await pipe.execute()
