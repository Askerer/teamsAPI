import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    redis_url: str = os.getenv("REDIS_URL", "redis://redis:6379/0")
    # 傳給 Docker Daemon bind mount 用的 Host 真實路徑 (Windows 可為 E:/AskerSourceCode/NFS，Linux 為 /mnt/nfs/users)
    nfs_host_base: str = os.getenv("NFS_HOST_BASE", "/mnt/nfs/users")
    # 掛進 gateway 容器內用來驗證工號目錄存在與否的固定 Linux 路徑
    nfs_container_base: Path = Path(os.getenv("NFS_CONTAINER_BASE", "/nfs")).resolve()
    harness_image: str = os.getenv("HARNESS_IMAGE", "codex-harness:latest")
    sandbox_network: str = os.getenv("SANDBOX_NETWORK", "codex-sandbox-net")
    openai_proxy_url: str = os.getenv("OPENAI_PROXY_URL", "http://openai-proxy:8000/v1")
    llm_model: str = os.getenv("LLM_MODEL", "").strip()
    llm_wire_api: str = os.getenv("LLM_WIRE_API", "responses").strip() or "responses"
    max_containers: int = int(os.getenv("MAX_CONTAINERS", "10"))
    task_ttl_sec: int = int(os.getenv("TASK_TTL_SEC", "600"))
    container_mem_bytes: int = int(os.getenv("CONTAINER_MEM_BYTES", str(2 * 1024 * 1024 * 1024)))
    container_nano_cpus: int = int(os.getenv("CONTAINER_NANO_CPUS", "1000000000"))
    container_pids_limit: int = int(os.getenv("CONTAINER_PIDS_LIMIT", "128"))
    match_nfs_uid: bool = os.getenv("MATCH_NFS_UID", "true").lower() in ("1", "true", "yes")


settings = Settings()
