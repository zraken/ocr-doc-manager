from __future__ import annotations

from pathlib import Path

import httpx
import yaml

from ..config import get_settings

DOCKER_SOCKET = "/var/run/docker.sock"


class EngineUnavailable(RuntimeError):
    pass


class DockerControl:
    """Minimal Docker Engine API client over the unix socket.

    Used only for starting/stopping/inspecting the engine containers that
    Compose already created. Nothing is created or removed here.
    """

    def __init__(self, socket_path: str = DOCKER_SOCKET) -> None:
        self.available = Path(socket_path).exists()
        transport = httpx.HTTPTransport(uds=socket_path) if self.available else None
        self.client = httpx.Client(transport=transport, base_url="http://docker", timeout=30)

    def inspect(self, container: str) -> dict | None:
        if not self.available:
            return None
        response = self.client.get(f"/containers/{container}/json")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def running(self, container: str) -> bool:
        info = self.inspect(container)
        return bool(info and info.get("State", {}).get("Running"))

    def start(self, container: str) -> None:
        if not self.available:
            return
        if self.inspect(container) is None:
            raise EngineUnavailable(
                f"container {container} does not exist; run `docker compose --profile engines create`"
            )
        response = self.client.post(f"/containers/{container}/start")
        if response.status_code not in (204, 304):
            raise EngineUnavailable(f"failed to start {container}: {response.text}")

    def stop(self, container: str, timeout: int = 20) -> None:
        if not self.available:
            return
        if self.inspect(container) is None:
            return
        self.client.post(f"/containers/{container}/stop", params={"t": timeout}, timeout=timeout + 30)

    def health(self, container: str) -> str | None:
        info = self.inspect(container)
        if not info:
            return None
        return (info.get("State", {}).get("Health") or {}).get("Status")

class EngineRegistry:
    def __init__(self) -> None:
        settings = get_settings()
        path = settings.config_dir / "engines.yaml"
        self.engines: dict[str, dict] = {}
        if path.is_file():
            payload = yaml.safe_load(path.read_text()) or {}
            self.engines = payload.get("engines", {})
        for name, spec in self.engines.items():
            spec.setdefault("service", f"engine-{name}")
            spec.setdefault("container", f"ocrbench-{spec['service']}")
            spec["name"] = name

    def get(self, name: str) -> dict:
        if name not in self.engines:
            raise KeyError(f"unknown engine: {name}")
        return self.engines[name]

class EngineClient:
    def __init__(self, spec: dict, timeout: float = 900) -> None:
        self.spec = spec
        self.base_url = f"http://{spec['service']}:8000"
        self.client = httpx.Client(base_url=self.base_url, timeout=timeout)

    def health(self) -> dict | None:
        try:
            response = self.client.get("/health", timeout=5)
            if response.status_code == 200:
                return response.json()
        except Exception:  # noqa: BLE001
            return None
        return None

    def ocr(self, image_path: str, options: dict | None = None) -> dict:
        response = self.client.post("/ocr", json={"image": image_path, "options": options or {}})
        if response.status_code != 200:
            raise RuntimeError(f"{self.spec['name']} returned {response.status_code}: {response.text[:500]}")
        return response.json()


