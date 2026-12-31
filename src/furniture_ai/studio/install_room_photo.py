"""Install the local room-picture model: ``python -m furniture_ai.studio.install_room_photo``."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from furniture_ai.studio.install_3d import download
from furniture_ai.studio.room_photo import get_room_photo_settings

CODE_URL = "https://github.com/leejet/stable-diffusion.cpp"
CODE_COMMIT = "400a53052b71177602590abfb33f8a39829d7d0a"
_HUB = "https://huggingface.co"
FILES = {
    "flux-2-klein-4b-Q4_0.gguf": (
        f"{_HUB}/leejet/FLUX.2-klein-4B-GGUF/resolve/3b1f5a9dc3abb32238b053aeb3d823c30afdacbd/"
        "flux-2-klein-4b-Q4_0.gguf",
        "d1023499ef3f2f82ff7c50e6778495195c1b6cc34835741778868428111f9ff4",
    ),
    "Qwen3-4B-Q4_K_M.gguf": (
        f"{_HUB}/unsloth/Qwen3-4B-GGUF/resolve/22c9fc8a8c7700b76a1789366280a6a5a1ad1120/"
        "Qwen3-4B-Q4_K_M.gguf",
        "f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a",
    ),
    "flux2-vae.safetensors": (
        f"{_HUB}/Comfy-Org/Flux-2-Klein-4B/resolve/5b3abca5c0dc1ecd4eaf3340868d09063fc1c965/"
        "split_files/vae/flux2-vae.safetensors",
        "868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3",
    ),
}


def main(backend: tuple[str, ...] = ()) -> None:
    """``backend`` holds extra CMake options, such as ``-DSD_CUDA=ON`` for an NVIDIA card."""
    settings = get_room_photo_settings()
    root = settings.room_photo_dir
    root.mkdir(parents=True, exist_ok=True)
    print(f"Installing in {root} (about 6 GB)")
    for name, (url, expected) in FILES.items():
        if (root / name).is_file():
            continue
        unverified = root / f"unverified-{name}"
        if download(url, unverified) != expected:
            unverified.unlink()
            sys.exit(f"{name} does not match its expected checksum")
        unverified.replace(root / name)
    if not settings.program.is_file():
        if not (shutil.which("cmake") and shutil.which("git")):
            sys.exit("Building the picture program needs git, cmake and a C++ compiler")
        code = root / "stable-diffusion.cpp"
        git = ["git", "-C", str(code)]
        subprocess.run(["git", "init", "-q", str(code)], check=True)
        subprocess.run([*git, "fetch", "-q", "--depth", "1", CODE_URL, CODE_COMMIT], check=True)
        subprocess.run([*git, "checkout", "-q", "--detach", CODE_COMMIT], check=True)
        subprocess.run([*git, "submodule", "update", "-q", "--init", "--recursive"], check=True)
        build = code / "build"
        subprocess.run(
            ["cmake", "-S", str(code), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
             "-DSD_BUILD_SERVER=OFF", "-DGGML_LLAMAFILE=ON", *backend],
            check=True,
        )
        subprocess.run(
            ["cmake", "--build", str(build), "--config", "Release", "--target", "sd-cli",
             "--parallel", str(os.cpu_count() or 1)],
            check=True,
        )
        built = next(path for path in build.rglob(settings.program.name) if path.is_file())
        shutil.copy2(built, settings.program)
    print("Ready. Restart the app to turn on room pictures.")


if __name__ == "__main__":
    main(tuple(sys.argv[1:]))
