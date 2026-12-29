"""Install the local photo-to-3D model: ``python -m furniture_ai.studio.install_3d``."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import time
import urllib.request
import venv
from pathlib import Path
from urllib.error import HTTPError

from furniture_ai.studio.photo3d import get_photo3d_settings

CODE_URL = "https://github.com/VAST-AI-Research/TripoSR"
CODE_COMMIT = "107cefdc244c39106fa830359024f6a2f1c78871"
WEIGHTS_URL = (
    "https://huggingface.co/stabilityai/TripoSR/resolve/5b521936b01fbe1890f6f9baed0254ab6351c04a"
)
WEIGHTS_SHA256 = "429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee"
PACKAGES = (
    "torch>=2.6,<2.16", "transformers>=4.57,<5", "omegaconf>=2.3,<3", "einops>=0.8,<1",
    "trimesh>=4,<5", "PyMCubes>=0.1.6,<1", "pillow>=13,<14", "rembg>=2,<3", "onnxruntime>=1.20,<2",
    "scipy>=1.13,<2", "huggingface_hub>=0.30,<2", "imageio>=2.30,<3",
)


def download(url: str, target: Path) -> str:
    """Save a file and return its SHA-256. The hub sometimes asks callers to slow down."""
    part = target.with_suffix(".part")
    for wait in (15, 60, 120, None):
        digest = hashlib.sha256()
        try:
            with urllib.request.urlopen(url, timeout=60) as source, part.open("wb") as output:  # noqa: S310
                while chunk := source.read(1 << 20):
                    digest.update(chunk)
                    output.write(chunk)
        except HTTPError as exc:
            if exc.code != 429 or wait is None:
                raise
            print(f"The download server is busy; trying again in {wait} seconds")
            time.sleep(wait)
            continue
        break
    part.replace(target)
    return digest.hexdigest()


def main() -> None:
    settings = get_photo3d_settings()
    root = settings.local_3d_dir
    code, weights = root / "TripoSR", root / "weights"
    weights.mkdir(parents=True, exist_ok=True)
    print(f"Installing in {root} (about 8 GB)")
    if not settings.python.is_file():
        venv.create(root / "venv", with_pip=True)
    subprocess.run([str(settings.python), "-m", "pip", "install", "-q", *PACKAGES], check=True)
    if not (code / ".git").is_dir():
        subprocess.run(["git", "init", "-q", str(code)], check=True)
    git = ["git", "-C", str(code)]
    subprocess.run([*git, "fetch", "-q", "--depth", "1", CODE_URL, CODE_COMMIT], check=True)
    subprocess.run([*git, "checkout", "-q", "--detach", CODE_COMMIT], check=True)
    download(f"{WEIGHTS_URL}/config.yaml", weights / "config.yaml")
    checkpoint = weights / "model.ckpt"
    if not checkpoint.is_file():
        unverified = weights / "unverified.ckpt"
        if download(f"{WEIGHTS_URL}/model.ckpt", unverified) != WEIGHTS_SHA256:
            unverified.unlink()
            sys.exit("The downloaded model does not match its expected checksum")
        unverified.replace(checkpoint)
    print("Ready. Restart the app to turn on photo-to-3D.")


if __name__ == "__main__":
    main()
