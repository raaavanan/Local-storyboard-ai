"""ComfyUI process management and the HTTP /prompt API client."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
import uuid
from pathlib import Path

import httpx

from . import config

CLIENT_ID = str(uuid.uuid4())


def base_url(cfg: dict) -> str:
    c = cfg["comfy"]
    return f"http://{c['host']}:{c['port']}"


def is_up(cfg: dict) -> bool:
    try:
        r = httpx.get(f"{base_url(cfg)}/system_stats", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


def _pidfile() -> Path:
    config.LOGS.mkdir(exist_ok=True)
    return config.LOGS / "comfy.pid"


def start(cfg: dict) -> None:
    if is_up(cfg):
        print("comfyui: already running")
        return
    comfy_dir = config.expand(cfg["comfy"]["dir"])
    py = comfy_dir / ".venv" / "bin" / "python"
    if not py.exists():
        raise SystemExit(f"comfy venv not found at {py} — run the installer first")
    config.LOGS.mkdir(exist_ok=True)
    log = open(config.LOGS / "comfy.log", "a")
    env = os.environ.copy()
    env.setdefault("MIOPEN_FIND_MODE", "FAST")          # faster first convs on ROCm
    for k, v in cfg["comfy"].get("env", {}).items():
        env[k] = str(v)
    extra = cfg["comfy"].get("args", [
        "--disable-pinned-memory", "--disable-async-offload", "--cache-classic",
    ])
    cmd = [
        str(py), "main.py",
        "--listen", cfg["comfy"]["host"],
        "--port", str(cfg["comfy"]["port"]),
        "--disable-auto-launch",
        "--preview-method", "none",
        *extra,
    ]
    proc = subprocess.Popen(
        cmd, cwd=comfy_dir, env=env, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    _pidfile().write_text(str(proc.pid))
    deadline = time.time() + float(cfg["comfy"].get("start_timeout", 300))
    print(f"comfyui: starting (pid {proc.pid}), waiting for {base_url(cfg)} ...")
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"comfyui died on startup — see {config.LOGS / 'comfy.log'}")
        if is_up(cfg):
            print("comfyui: ready")
            return
        time.sleep(2)
    raise SystemExit("comfyui: timed out waiting for startup")


def stop(cfg: dict, quiet: bool = False) -> None:
    pid = None
    try:
        pid = int(_pidfile().read_text().strip())
    except Exception:
        pass
    if pid:
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
        for _ in range(30):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.5)
        else:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        _pidfile().unlink(missing_ok=True)
    if not quiet:
        print("comfyui: stopped")


def generate(cfg: dict, params: dict, out_path: Path, timeout: float = 600) -> Path:
    """Run one image through the workflow template and save the PNG."""
    wf = json.loads((Path(__file__).parent / "workflows" / "sdxl_lineart.json").read_text())
    nodes = wf

    nodes["4"]["inputs"]["ckpt_name"] = params["checkpoint"]
    if params.get("style_lora"):
        nodes["21"]["inputs"]["lora_name"] = params["style_lora"]
        nodes["21"]["inputs"]["strength_model"] = params["style_lora_strength"]
        nodes["21"]["inputs"]["strength_clip"] = params["style_lora_strength"]

    if params.get("lightning"):
        nodes["20"]["inputs"]["lora_name"] = params["lightning_lora"]
    else:
        # bypass lightning by rewiring 21 to load from the checkpoint
        nodes["21"]["inputs"]["model"] = ["4", 0]
        nodes["21"]["inputs"]["clip"] = ["4", 1]

    nodes["6"]["inputs"]["text"] = params["prompt"]
    nodes["7"]["inputs"]["text"] = params["negative"]
    nodes["5"]["inputs"]["width"] = int(params["width"])
    nodes["5"]["inputs"]["height"] = int(params["height"])
    nodes["3"]["inputs"].update({
        "seed": int(params["seed"]),
        "steps": int(params["steps"]),
        "cfg": float(params["cfg"]),
        "sampler_name": params["sampler"],
        "scheduler": params["scheduler"],
    })
    nodes["9"]["inputs"]["filename_prefix"] = out_path.stem

    payload = {"prompt": nodes, "client_id": CLIENT_ID}
    with httpx.Client(timeout=30) as c:
        r = c.post(f"{base_url(cfg)}/prompt", json=payload)
        if r.status_code >= 400:
            raise SystemExit(f"comfy /prompt error {r.status_code}: {r.text[:800]}")
        prompt_id = r.json()["prompt_id"]

        deadline = time.time() + timeout
        hist = None
        while time.time() < deadline:
            h = c.get(f"{base_url(cfg)}/history/{prompt_id}")
            if h.status_code == 200:
                data = h.json()
                if prompt_id in data:
                    hist = data[prompt_id]
                    break
            time.sleep(0.5)
        if hist is None:
            raise SystemExit("comfy: generation timed out")

        outputs = hist.get("outputs", {})
        imgs = [i for node in outputs.values() for i in node.get("images", [])]
        if not imgs:
            raise SystemExit(f"comfy: no image returned ({json.dumps(hist)[:400]})")
        img = imgs[0]
        v = c.get(
            f"{base_url(cfg)}/view",
            params={"filename": img["filename"], "subfolder": img.get("subfolder", ""),
                    "type": img.get("type", "output")},
        )
        v.raise_for_status()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(v.content)
    return out_path
