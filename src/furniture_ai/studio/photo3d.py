"""Product 3D files: generated locally from a photo, or supplied by the seller."""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from furniture_ai.studio.contracts import PRODUCT_ID, Photo3DStatus

MAX_MODEL_BYTES = 40 * 1024 * 1024
WORKER = Path(__file__).with_name("photo3d_worker.py")


class Photo3DSettings(BaseSettings):
    local_3d_dir: Path = Path.home() / ".furniture-ai" / "local3d"
    local_3d_timeout_seconds: float = Field(default=900, gt=0, le=7200)

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    @property
    def python(self) -> Path:
        scripts = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")
        return self.local_3d_dir.joinpath("venv", *scripts)

    @property
    def configured(self) -> bool:
        return (
            self.python.is_file()
            and (self.local_3d_dir / "TripoSR" / "tsr").is_dir()
            and (self.local_3d_dir / "weights" / "model.ckpt").is_file()
        )


@lru_cache(maxsize=1)
def get_photo3d_settings() -> Photo3DSettings:
    return Photo3DSettings()


class ModelFileError(ValueError):
    """The 3D file is not a self-contained GLB."""


def validate_glb(data: bytes) -> None:
    if len(data) > MAX_MODEL_BYTES:
        raise ModelFileError("The 3D file is larger than 40 MB")
    if len(data) < 20 or data[:4] != b"glTF":
        raise ModelFileError("The 3D file must be a GLB")
    version, total = struct.unpack_from("<II", data, 4)
    length, kind = struct.unpack_from("<I4s", data, 12)
    if version != 2 or total != len(data) or kind != b"JSON" or 20 + length > len(data):
        raise ModelFileError("The 3D file must be a complete GLB version 2")
    try:
        document = json.loads(data[20 : 20 + length])
        linked = [
            entry["uri"]
            for key in ("buffers", "images")
            for entry in document.get(key, [])
            if "uri" in entry
        ]
        meshes = document.get("meshes")
    except (ValueError, TypeError, AttributeError) as exc:
        raise ModelFileError("The 3D file is damaged") from exc
    if any(not str(uri).startswith("data:") for uri in linked):
        raise ModelFileError("The 3D file must not refer to other files")
    if not meshes:
        raise ModelFileError("The 3D file has no shape in it")


class ModelFiles:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, product_id: str) -> Path:
        if not re.fullmatch(PRODUCT_ID, product_id):
            raise ValueError("Unknown product")
        return self.root / f"{product_id}.glb"

    def save(self, product_id: str, data: bytes) -> None:
        validate_glb(data)
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.path(product_id)
        temporary = target.with_suffix(".part")
        temporary.write_bytes(data)
        temporary.replace(target)

    def delete(self, product_id: str) -> None:
        self.path(product_id).unlink(missing_ok=True)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def download_listing_photo(url: str, limit: int) -> tuple[bytes, str]:
    """Fetch the one photo the marketplace result already points to."""
    host = (urlsplit(url).hostname or "").lower()
    if urlsplit(url).scheme != "https" or not (
        host == "cdn.shopify.com" or host.endswith(".alicdn.com")
    ):
        raise ValueError("The product has no usable listing photo")
    try:
        with build_opener(_NoRedirect).open(url, timeout=30) as response:
            data = response.read(limit + 1)
            media_type = response.headers.get_content_type()
    except (URLError, TimeoutError, OSError) as exc:
        raise ValueError("The listing photo could not be downloaded") from exc
    if len(data) > limit:
        raise ValueError("The listing photo is too large")
    return data, media_type


class Photo3DJobs:
    """One conversion at a time: each needs most of the machine."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._work = threading.Lock()
        self._states: dict[str, Photo3DStatus] = {}

    def status(self, product_id: str) -> Photo3DStatus:
        with self._lock:
            return self._states.get(product_id, Photo3DStatus(state="none"))

    def _set(self, product_id: str, state: Photo3DStatus) -> None:
        with self._lock:
            self._states[product_id] = state

    def start(self, product_id: str, photo_png: bytes, settings: Photo3DSettings, done) -> bool:  # type: ignore[no-untyped-def]
        with self._lock:
            current = self._states.get(product_id)
            if current and current.state == "running":
                return False
            self._states[product_id] = Photo3DStatus(state="running")
        threading.Thread(
            target=self._run, args=(product_id, photo_png, settings, done), daemon=True
        ).start()
        return True

    def _run(self, product_id: str, photo_png: bytes, settings: Photo3DSettings, done) -> None:  # type: ignore[no-untyped-def]
        try:
            with self._work, tempfile.TemporaryDirectory() as folder:
                photo, output = Path(folder, "photo.png"), Path(folder, "model.glb")
                photo.write_bytes(photo_png)
                root = settings.local_3d_dir
                result = subprocess.run(
                    [
                        str(settings.python), str(WORKER), str(root / "TripoSR"),
                        str(root / "weights"), str(photo), str(output),
                    ],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=settings.local_3d_timeout_seconds,
                    check=False,
                )
                if result.returncode or not output.is_file():
                    no_product = "No single product" in result.stderr
                    self._set(product_id, Photo3DStatus(
                        state="failed", message="no_product" if no_product else "failed"
                    ))
                    return
                done(output.read_bytes())
            self._set(product_id, Photo3DStatus(state="done"))
        except subprocess.TimeoutExpired:
            self._set(product_id, Photo3DStatus(state="failed", message="timeout"))
        except Exception:  # noqa: BLE001 - a background job must always leave a final state
            self._set(product_id, Photo3DStatus(state="failed", message="failed"))
