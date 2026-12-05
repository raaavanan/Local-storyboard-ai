# storyboard — script → panels → PDF board

Local, free storyboarding: an LLM breaks your script into shots, ComfyUI draws
each panel on the GPU, and Chromium lays them out as a printable board.

```
sb init myfilm --script path/to/script.md
sb cast myfilm          # character design sheets first (recommended)
sb break myfilm         # script.md -> shots.json + shotlist.md
sb prompts myfilm       # review every panel prompt without using the GPU
sb draw myfilm          # panels -> projects/myfilm/panels/
sb sheet myfilm         # -> projects/myfilm/out/board.pdf
```

One-shot: `sb run myfilm`. Health check: `sb doctor`.

## Requirements

- `~/Tools/ComfyUI` with a ROCm venv (`setup-comfy.sh` does this)
- Models in `~/Tools/ComfyUI/models/`: SDXL base, Lightning LoRA, style LoRA
- A text model: Token Harbor (default) or LM Studio for `--draft`

## Layout

```
projects/<name>/
├── script.md          # your script (plain prose)
├── style.md           # visual style description, injected into prompts
├── characters/*.md    # per-character appearance + optional seed
├── project.toml       # optional overrides
├── shots.json         # generated breakdown
├── panels/<scene>/    # rendered PNGs + .json sidecars (prompt, seed)
└── out/board.html|pdf
```

## Useful flags

- `sb break myfilm --draft` — use the local LM Studio model instead of cloud
- `sb draw myfilm --only s01_sh003,s01_sh004 --redo` — re-roll specific panels
- `sb draw myfilm --variants 2` — two options per shot
- `sb draw myfilm --stop` — shut ComfyUI down afterwards (frees VRAM)
- `sb serve status|start|stop` — manage the ComfyUI server
- `sb status myfilm` — progress

## Notes

- ComfyUI and LM Studio can't both hold VRAM (16 GB card), so `--draft` /
  `--stop` keep them from fighting.
- Local drafting is slow: the 18 GB Inkling-2-Mini is bigger than the 16 GB card,
  so it spills to CPU (~5 tok/s). Fine for a short scene, not for a feature
  script. Cloud breakdown (`sb break`) takes ~30 s for a full scene.
- Every panel has a sidecar JSON: prompt, seed, model, steps. Re-rendering with
  the same seed and prompt reproduces the image.
- LoRAs can be swapped in `config.toml` (`render.style_lora`) — try
  `storyboard_sketch.safetensors` for pencil-style boards.
- Panels whose description is a black frame / fade to black are composited as
  black cards instead of being generated.

## Engine notes (AMD RX 9070 XT, gfx1201)

- Engine: ComfyUI 0.47 in `~/Tools/ComfyUI`, Python 3.12 venv,
  `torch 2.14.1+rocm7.2` from `download.pytorch.org/whl/rocm7.2`.
- Install order matters: ComfyUI's requirements pull a CUDA torch, so the ROCm
  wheel is installed **last** with `--no-deps` (see `setup-comfy.sh`).
- The pytorch index stalls on some IPv6 routes; `setup-comfy.sh` fingerprints
  the wheels with parallel ranged requests (`/tmp/pdl.py`) instead of relying on
  uv's resolver.
- ComfyUI runs with `--disable-pinned-memory --disable-async-offload
  --cache-classic`; the default pinned-memory/async-offload path segfaults the
  HIP context on this card. Override via `[comfy] args` in `config.toml`.
- Throughput: ~4-5 s per 1344x768 panel (6-step Lightning), SDXL loads in ~5 s,
  first-ever run compiles MIOpen kernels (slow once).
