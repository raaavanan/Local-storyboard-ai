#!/usr/bin/env bash
# Install ComfyUI + ROCm torch + SDXL storyboard models on an AMD (gfx1201) card.
# Idempotent: re-running resumes downloads and skips finished steps.
#
# Notes learned the hard way:
#  - uv resolving the pytorch index stalls on some IPv6 paths; wheels are fetched
#    with curl -4 in parallel instead.
#  - installing ComfyUI requirements pulls a CUDA torch; the ROCm torch wheel is
#    therefore reinstalled *last*, with --no-deps.
set -euo pipefail

COMFY="${COMFY:-$HOME/Tools/ComfyUI}"
WHEELS="${WHEELS:-/tmp/wheels}"
TORCH_V="2.14.1"
VISION_V="0.29.1"
BASE="https://download.pytorch.org/whl/rocm7.2"
PY=".venv/bin/python"

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

if [ ! -d "$COMFY/.git" ]; then
  say "cloning ComfyUI"
  mkdir -p "$(dirname "$COMFY")"
  git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git "$COMFY"
fi
cd "$COMFY"

[ -x "$PY" ] || { say "creating venv (python 3.12)"; uv venv --python 3.12 .venv; }

say "ComfyUI requirements (torch lines filtered out)"
grep -v -E '^(torch|torchvision|torchaudio)$|^(torch|torchvision|torchaudio)[=<>~ ]' \
  requirements.txt > /tmp/sb-req.txt
uv pip install --python "$PY" --no-deps -r /tmp/sb-req.txt
uv pip install --python "$PY" --no-deps torchsde trampoline boltons

mkdir -p "$WHEELS"
dl() { # dl <file> <url>
  local f="$WHEELS/$1" u="$2"
  if [ -s "$f" ] && python3 - "$f" "$u" <<'PY'
import sys, httpx
f, u = sys.argv[1], sys.argv[2]
try:
    h = httpx.head(u, follow_redirects=True, timeout=30)
    sys.exit(0 if h.headers.get("content-length") and int(h.headers["content-length"]) == __import__("os").path.getsize(f) else 1)
except Exception:
    sys.exit(1)
PY
  then echo "have $1"; return; fi
  say "downloading $1"
  ~/Work/storyboard/.venv/bin/python ~/Work/storyboard/tools/pdl.py "$u" "$f" 8 || curl -4 -fL --retry 5 -C - -o "$f" "$u"
}

dl "torch-${TORCH_V}+rocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl" \
   "$BASE/torch-${TORCH_V}%2Brocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl"
dl "torchvision-${VISION_V}+rocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl" \
   "$BASE/torchvision-${VISION_V}%2Brocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl"

say "installing ROCm torch + torchvision"
uv pip install --python "$PY" --no-deps --reinstall \
  "$WHEELS/torch-${TORCH_V}+rocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl" \
  "$WHEELS/torchvision-${VISION_V}+rocm7.2-cp312-cp312-manylinux_2_28_x86_64.whl"

say "checking GPU"
"$PY" - <<'PY'
import torch
print("torch", torch.__version__, "hip", torch.version.hip, "available", torch.cuda.is_available())
if not torch.cuda.is_available():
    raise SystemExit("ROCm device not visible to torch")
print("device:", torch.cuda.get_device_name(0))
a = torch.randn(512, 512, device="cuda"); b = a @ a
print("matmul ok", torch.isfinite(b).all().item())
PY

mkdir -p models/{checkpoints,loras,vae}
HF=https://huggingface.co
mget() { # mget <dest> <url>
  [ -s "$1" ] && { echo "have $(basename "$1")"; return; }
  say "downloading $(basename "$1")"
  curl -fL --retry 3 -C - -o "$1" "$2"
}
mget models/checkpoints/sd_xl_base_1.0_0.9vae.safetensors \
  "$HF/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0_0.9vae.safetensors"
mget models/loras/sdxl_lightning_4step_lora.safetensors \
  "$HF/ByteDance/SDXL-Lightning/resolve/main/sdxl_lightning_4step_lora.safetensors"
mget models/loras/lineart_LineAniRedmondV2.safetensors \
  "$HF/artificialguybr/LineAniRedmond-LinearMangaSDXL-V2/resolve/main/LineAniRedmondV2-Lineart-LineAniAF.safetensors"
mget models/loras/storyboard_sketch.safetensors \
  "$HF/blink7630/storyboard-sketch/resolve/main/Storyboard_sketch.safetensors"
mget models/vae/sdxl-vae-fp16-fix.safetensors \
  "$HF/madebyollin/sdxl-vae-fp16-fix/resolve/main/diffusion_pytorch_model.safetensors"

say "done"
du -sh models/checkpoints/*.safetensors models/loras/*.safetensors
echo "verify: ~/bin/sb doctor && ~/bin/sb serve start"
