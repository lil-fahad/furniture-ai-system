"""Draw a designed room as a photograph, on this machine.

FLUX.2 [klein] 4B (Apache-2.0) edits the app's own 3D view of the room, with the photos of the
chosen products as reference, through stable-diffusion.cpp (MIT). The picture is an
impression: the plan and the shops' pages stay the source for sizes and details.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Sequence
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from furniture_ai.studio.contracts import Photo3DStatus
from furniture_ai.studio.programs import STYLES

MODEL_FILES = {
    "model_path": "flux-2-klein-4b-Q4_0.gguf",
    "text_path": "Qwen3-4B-Q4_K_M.gguf",
    "vae_path": "flux2-vae.safetensors",
}
SIZE = (640, 480)
# Drawing time grows with every pixel of the references, so the products get fewer.
SHEET = (512, 384)
_KEPT_PICTURES = 12
_ROOM_NAMES = {
    "living_room": "living room", "majlis": "majlis sitting room", "bedroom": "bedroom",
    "kids_room": "children's bedroom", "dining_room": "dining room", "office": "home office",
    "kitchen": "kitchen", "bathroom": "bathroom", "entrance": "entrance hall",
    "storage": "storage room",
}


# The FLUX.2 [klein] editing steps in stable-diffusion.cpp's own script language. Its plain
# command line enlarges every reference to the output size, which nearly doubles the time.
_SCRIPT = """\
var {
    model_path = ""
    text_path = ""
    vae_path = ""
    reference_paths = [""]
    output_path = ""
    prompt = ""
    width = 640
    height = 480
}

fn load_reference(path) {
    return image::to_f32(image::load(path), channels = 3)
}

fn encode_reference(pixels, vae, rng) {
    return vae_to_dit_latents(vae, vae_encode(vae, pixels, rng = rng))
}

fn main() {
    model = load_dit(model_path, family = "flux2_klein", params_backend = "cpu")
    text = load_text_encoder(text_path, family = "flux2_klein", params_backend = "cpu")
    vae = load_vae(vae_path, family = "flux2_klein", params_backend = "cpu")
    rng = make_rng("cpu", seed = 42)
    base = tensor::zeros(latent_shape(vae, width = width, height = height))
    references = map(map(reference_paths, process = load_reference),
                     process = encode_reference, vae = vae, rng = rng)
    condition = encode_prompt(text, prompt, width = width, height = height)
    predict = predictor(model, condition, ref_latents = references, ref_index_mode = "increase")
    sigmas = make_sigmas(predict, latent = base, steps = 4, scheduler = "flux2")
    start = add_noise(predict, base, tensor::randn_like(base, rng = rng), sigma = sigmas[0])
    latent = sample(start, sigmas, predict = predict, method = "euler", rng = rng)
    saved = image::save(output_path, vae_decode(vae, dit_to_vae_latents(vae, latent)))
    return {output_path = saved}
}
"""


class RoomPhotoSettings(BaseSettings):
    room_photo_dir: Path = Path.home() / ".furniture-ai" / "roomphoto"
    room_photo_timeout_seconds: float = Field(default=2400, gt=0, le=14400)

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    @property
    def program(self) -> Path:
        return self.room_photo_dir / ("sd-cli.exe" if os.name == "nt" else "sd-cli")

    @property
    def configured(self) -> bool:
        return self.program.is_file() and all(
            (self.room_photo_dir / name).is_file() for name in MODEL_FILES.values()
        )


@lru_cache(maxsize=1)
def get_room_photo_settings() -> RoomPhotoSettings:
    return RoomPhotoSettings()


def product_sheet(photos: list[Image.Image]) -> Image.Image:
    """All product photos in one picture: every extra reference image slows the drawing."""
    columns = 2 if len(photos) <= 4 else 3
    rows = -(-len(photos) // columns)
    width, height = SHEET[0] // columns, SHEET[1] // rows
    sheet = Image.new("RGB", (width * columns, height * rows), "white")
    for index, photo in enumerate(photos):
        fitted = ImageOps.contain(photo.convert("RGB"), (width - 8, height - 8))
        left = (index % columns) * width + (width - fitted.width) // 2
        top = (index // columns) * height + (height - fitted.height) // 2
        sheet.paste(fitted, (left, top))
    return sheet


def describe(
    room_type: str, style: str, pieces: list[tuple[str, int]], exact: Sequence[str] = ()
) -> str:
    """The instruction for the model. Only fixed words: listing titles stay out of it."""
    prompt = (
        f"Turn image 1, a plain 3D layout of a {_ROOM_NAMES.get(room_type, 'room')}, into a "
        "photorealistic interior photograph. Keep the same camera angle, wooden floor and plain "
        "walls. A wall that is blank in image 1 stays blank: add no windows, doors, pictures or "
        "extra furniture. Keep every piece of furniture separate, in its exact position, size "
        "and direction. "
    )
    if exact:
        # Drawn from the shops' own 3D files, so here the layout is the better reference.
        real = ", ".join(piece.replace("_", " ") for piece in exact)
        prompt += (
            f"These pieces in image 1 are accurate models of the real products: {real}. Keep "
            "each one exactly as it is in image 1: the same shape, proportions, cushions, legs, "
            "colour and pattern. Only make their fabric, wood and metal look real. "
        )
        if not pieces:
            return f"{prompt}Soft natural daylight, realistic shadows."
    if not pieces:
        look = STYLES[style].look if style in STYLES else "warm modern interior, soft daylight"
        return f"{prompt}Style: {look}. Realistic shadows."
    names = "; ".join(
        f"photo {number}: the {piece.replace('_', ' ')}"
        + (f" ({count} identical pieces in the room)" if count > 1 else "")
        for number, (piece, count) in enumerate(pieces, start=1)
    )
    # The style's own colours are left out here, because they repainted the products.
    return (
        f"{prompt}Image 2 is a sheet of product photos, numbered left to right, top to bottom. "
        f"{names}. Replace each of these simple shapes with its product from the sheet and "
        "copy that product exactly: its shape, front, legs, colour and material. "
        "Soft natural daylight, realistic shadows."
    )


Draw = Callable[[bytes, Image.Image | None, str, RoomPhotoSettings], bytes]


def draw(
    layout: bytes, sheet: Image.Image | None, prompt: str, settings: RoomPhotoSettings
) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        view, products, output = (Path(folder, name) for name in ("v.png", "p.png", "out.png"))
        view.write_bytes(layout)
        references = [str(view)]
        if sheet is not None:
            sheet.save(products)
            references.append(str(products))
        script = Path(folder, "draw.dgl")
        script.write_text(_SCRIPT, encoding="utf-8")
        values = {name: str(settings.room_photo_dir / file) for name, file in MODEL_FILES.items()}
        values |= {
            "reference_paths": json.dumps(references),
            "output_path": str(output),
            "prompt": prompt,
            "width": str(SIZE[0]),
            "height": str(SIZE[1]),
        }
        arguments = [
            part for name, value in values.items() for part in ("--dgl-arg", f"{name}={value}")
        ]
        subprocess.run(
            [str(settings.program), "-M", "dgl", "--script", str(script), *arguments],
            capture_output=True,
            timeout=settings.room_photo_timeout_seconds,
            check=True,
        )
        with Image.open(output) as picture:
            result = BytesIO()
            picture.convert("RGB").save(result, "JPEG", quality=90)
        return result.getvalue()


class RoomPhotoJobs:
    """One drawing at a time; the newest pictures are kept in memory only."""

    def __init__(self, drawer: Draw = draw) -> None:
        self._draw = drawer
        self._lock = threading.Lock()
        self._work = threading.Lock()
        self._jobs: OrderedDict[str, tuple[Photo3DStatus, bytes | None]] = OrderedDict()

    def _set(self, key: str, status: Photo3DStatus, picture: bytes | None = None) -> None:
        with self._lock:
            self._jobs[key] = (status, picture)
            while len(self._jobs) > _KEPT_PICTURES:
                self._jobs.popitem(last=False)

    def status(self, key: str) -> Photo3DStatus:
        with self._lock:
            job = self._jobs.get(key)
        return job[0] if job else Photo3DStatus(state="none")

    def picture(self, key: str) -> bytes | None:
        with self._lock:
            job = self._jobs.get(key)
        return job[1] if job else None

    def start(
        self, layout: bytes, sheet: Image.Image | None, prompt: str, settings: RoomPhotoSettings
    ) -> str:
        key = uuid.uuid4().hex
        self._set(key, Photo3DStatus(state="running"))

        def run() -> None:
            try:
                with self._work:
                    picture = self._draw(layout, sheet, prompt, settings)
                self._set(key, Photo3DStatus(state="done"), picture)
            except subprocess.TimeoutExpired:
                self._set(key, Photo3DStatus(state="failed", message="timeout"))
            except Exception:  # noqa: BLE001 - a background job must always leave a final state
                self._set(key, Photo3DStatus(state="failed", message="failed"))

        threading.Thread(target=run, daemon=True).start()
        return key
