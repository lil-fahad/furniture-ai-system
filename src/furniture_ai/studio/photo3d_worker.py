"""Turn one product photo into a GLB with TripoSR. Runs in its own environment.

    python photo3d_worker.py <TripoSR checkout> <weights dir> <photo> <output.glb>

This file imports nothing from ``furniture_ai`` so the heavy 3D dependencies can
live in a separate virtual environment from the web app.
"""

from __future__ import annotations

import math
import os
import sys
import types
from pathlib import Path

RESOLUTION = 160


def _use_portable_marching_cubes() -> None:
    """TripoSR wants torchmcubes, which must be compiled; PyMCubes has wheels."""
    import mcubes
    import numpy as np
    import torch

    def marching_cubes(level, threshold):  # type: ignore[no-untyped-def]
        vertices, faces = mcubes.marching_cubes(level.cpu().numpy(), threshold)
        # torchmcubes returns x, y, z reversed relative to the grid axes.
        return (
            torch.from_numpy(vertices[:, ::-1].astype(np.float32).copy()),
            torch.from_numpy(faces.astype(np.int64)),
        )

    module = types.ModuleType("torchmcubes")
    module.marching_cubes = marching_cubes  # type: ignore[attr-defined]
    sys.modules["torchmcubes"] = module


def _square_yaw(points):  # type: ignore[no-untyped-def]
    """Smallest turn that lines the object's footprint up with the axes."""
    import numpy as np
    from scipy.spatial import ConvexHull

    hull = points[ConvexHull(points).vertices]
    best = (math.inf, 0.0)
    for degrees in np.arange(-45, 45, 0.5):
        c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
        size = np.ptp(hull @ np.array([[c, s], [-s, c]]), axis=0)
        best = min(best, (float(size[0] * size[1]), float(degrees)))
    return best[1]


def convert(checkout: Path, weights: Path, photo: Path, output: Path) -> None:
    sys.path.insert(0, str(checkout))
    _use_portable_marching_cubes()
    import numpy as np
    import rembg
    import torch
    import trimesh
    from PIL import Image
    from tsr.system import TSR
    from tsr.utils import remove_background, resize_foreground

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = TSR.from_pretrained(str(weights), "config.yaml", "model.ckpt")
    model.renderer.set_chunk_size(131072 if device == "cuda" else 65536)
    model.to(device)

    # Apache-2.0 weights; the rembg default is licensed for non-commercial use only.
    session = rembg.new_session("isnet-general-use")
    image = Image.open(photo).convert("RGBA")
    image.thumbnail((1024, 1024))
    cut = resize_foreground(remove_background(image, session), 0.85)
    pixels = np.asarray(cut).astype(np.float32) / 255
    if not 0.02 < float(pixels[..., 3].mean()) < 0.98:
        raise SystemExit("No single product stands out from the background")
    pixels = pixels[..., :3] * pixels[..., 3:4] + 0.5 * (1 - pixels[..., 3:4])
    flat = Image.fromarray((pixels * 255).astype(np.uint8))

    with torch.no_grad():
        codes = model([flat], device=device)
        mesh = model.extract_mesh(codes, True, resolution=RESOLUTION)[0]

    # Stray specks would distort the bounding box that is later fitted to size.
    parts = mesh.split(only_watertight=False)
    if len(parts) > 1:
        largest = max(len(part.faces) for part in parts)
        mesh = trimesh.util.concatenate([p for p in parts if len(p.faces) > 0.02 * largest])
    # TripoSR is z-up with the camera on +x; GLB viewers expect y-up facing +z.
    x, y, z = np.asarray(mesh.vertices).T
    points = np.stack([y, z, x], axis=1)
    yaw = math.radians(_square_yaw(points[:, [0, 2]]))
    c, s = math.cos(yaw), math.sin(yaw)
    points[:, [0, 2]] = points[:, [0, 2]] @ np.array([[c, s], [-s, c]])
    low, high = points.min(axis=0), points.max(axis=0)
    points -= [(low[0] + high[0]) / 2, low[1], (low[2] + high[2]) / 2]
    result = trimesh.Trimesh(
        vertices=points,
        faces=mesh.faces,
        vertex_colors=mesh.visual.vertex_colors,
        process=False,
    )
    temporary = output.with_suffix(".tmp")
    temporary.write_bytes(result.export(file_type="glb"))
    os.replace(temporary, output)


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    convert(*(Path(argument).resolve() for argument in sys.argv[1:]))
