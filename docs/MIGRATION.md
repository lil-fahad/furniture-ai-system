# Consolidation and deduplication

The former repository collection was not copied verbatim. Functionality was reviewed and reimplemented into one coherent package.

## Kept and strengthened

- Typed contracts and FastAPI control plane.
- Secure upload limits, CORS restrictions, and server-side secret handling.
- OpenCV floor-plan extraction as a deterministic baseline.
- Shapely constraint-based furniture placement.
- Safe PyTorch checkpoint loading with `weights_only=True`.
- Room-classifier and floor-plan-segmenter training paths.
- Catalog, consultation booking, Docker, Streamlit, and CI.

## Removed as duplicate or unsuitable

- Multiple FastAPI and Streamlit entrypoints.
- Node backends duplicating catalog, authentication, and booking functions.
- Random furniture placement and random inference state.
- Simulated marketplace responses presented as real integrations.
- Face-generation GAN weights unrelated to furniture design.
- A DQN checkpoint whose architecture and four-dimensional state did not match the room-mask planner.
- Demo credentials, environment files, Git histories, and submodule references.
- The quarantined legacy monolith with contaminated history.

The repository now contains one implementation per capability and one dependency definition.

## Home studio (`src/furniture_ai/studio/`)

One Arabic web app at `/` now covers what the separate interfaces tried to do. The code was
rewritten here; no files were copied.

| Former repository | What it contributed | What was left out |
| --- | --- | --- |
| `-furniture-ai` | Plan, furniture, then 3D view in one flow | Its "real" Alibaba and IKEA lists: hand-typed entries with consecutive product ids |
| `furniture_ai_suite` | Searching Alibaba per furniture type | `alibaba_scraper.py`, which returns random generated products |
| `floorplan_furnisher_pro`, `furniture_designer_ai` | Plan image to rooms to layout | Duplicate detectors and layout code |
| `furniture-ai-demo` | Arabic plan drawing in the browser | A static canvas with one hard-coded sofa |
| `Furnishings.app`, `Furnishings.s`, `home_furnishing_app` | Designer appointment request | Node backends, user accounts, placeholder products |

See `HOME_STUDIO_AR.md` for running it.
