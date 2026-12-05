"""Build panel prompts from shot data and render them through ComfyUI."""

from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image

from . import breakdown, comfy, config

SIZE_WORDS = {
    "WS": "wide establishing shot",
    "MS": "medium shot",
    "MCU": "medium close-up",
    "CU": "close-up",
    "ECU": "extreme close-up",
    "OTS": "over-the-shoulder shot",
    "POV": "point-of-view shot",
    "TWO": "two-shot",
}
ANGLE_WORDS = {
    "eye": "eye-level",
    "low": "low-angle",
    "high": "high-angle",
    "dutch": "dutch-angle",
    "top": "overhead",
    "worm": "worm's-eye",
}


def build_prompt(shot: dict, chars: dict[str, dict], cfg: dict) -> str:
    bits = [
        SIZE_WORDS.get(shot["size"], "medium shot"),
        f"{ANGLE_WORDS.get(shot['angle'], 'eye-level')} camera",
        f"{shot['lens']} lens",
    ]
    if shot.get("movement") and shot["movement"] != "static":
        bits.append(f"framing suggests {shot['movement']}")
    desc = shot["description"]
    for cid, c in chars.items():
        desc = re.sub(rf"\b{re.escape(cid)}\b", c.get("name", cid.title()), desc, flags=re.I)
    parts = [", ".join(bits) + ". " + desc.rstrip(" .") + "."]
    setting = ", ".join(str(x) for x in (shot.get("location"), shot.get("time")) if x)
    if setting:
        parts.append(f"Setting: {setting}.")
    people = []
    for cid in shot.get("characters", []):
        c = chars.get(cid)
        if c and c.get("appearance"):
            people.append(f"{c.get('name', cid)} — {c['appearance']}")
    if people:
        parts.append("Characters: " + "; ".join(people) + ".")
        if len(people) == 1 and shot.get("size") in ("CU", "MCU", "ECU"):
            parts.append("Single subject in frame, clear focus.")
    parts.append("Style: " + cfg["render"]["style"]["positive"].strip())
    return " ".join(parts).replace("_", " ")


BLACK_WORDS = ("black frame", "fade to black", "cut to black", "black screen", "end card")


def is_black_card(shot: dict) -> bool:
    d = shot["description"].lower().strip()
    return len(d) < 140 and any(w in d for w in BLACK_WORDS)


def panel_path(pdir: Path, shot: dict, variant: int) -> Path:
    scene = shot["id"].split("_sh")[0]
    suffix = "" if variant == 1 else f"_v{variant}"
    return pdir / "panels" / scene / f"{shot['id']}{suffix}.png"


def write_prompts(project: str, cfg: dict) -> Path:
    """Dump every panel prompt to prompts.md for review before rendering."""
    pdir = config.project_dir(project)
    data = breakdown.load_shots(project)
    chars = breakdown.parse_characters(pdir)
    lines = [f"# {data.get('title') or project} — panel prompts\n"]
    for sc in data["scenes"]:
        lines.append(f"\n## {sc['id']} — {sc['slug']}\n")
        for s in sc["shots"]:
            lines.append(f"### {s['id']} ({s['duration_s']}s · {s['size']} · "
                         f"{s['angle']} · {s['lens']})\n")
            lines.append("```\n" + build_prompt(s, chars, cfg) + "\n```\n")
    out = pdir / "prompts.md"
    out.write_text("\n".join(lines))
    print(f"prompts: {out.relative_to(config.ROOT)}")
    return out


def draw(project: str, cfg: dict, only: list[str] | None = None,
         variants: int | None = None, redo: bool = False,
         stop_after: bool = False) -> list[Path]:
    pdir = config.project_dir(project)
    data = breakdown.load_shots(project)
    chars = breakdown.parse_characters(pdir)
    shots = [s for sc in data["scenes"] for s in sc["shots"]]
    if only:
        wanted = set(only)
        shots = [s for s in shots if s["id"] in wanted]
        missing = wanted - {s["id"] for s in shots}
        if missing:
            raise SystemExit(f"unknown shot id(s): {', '.join(sorted(missing))}")
    if not shots:
        raise SystemExit("no shots to render")

    r = cfg["render"]
    variants = variants or int(r.get("variants", 1))
    made: list[Path] = []

    comfy.start(cfg)
    try:
        for shot in shots:
            for v in range(1, variants + 1):
                out = panel_path(pdir, shot, v)
                if out.exists() and not redo:
                    print(f"skip {shot['id']}{f' v{v}' if v > 1 else ''} (exists)")
                    made.append(out)
                    continue
                seed = int(r.get("seed") or 0) or breakdown.random_seed()
                if is_black_card(shot):
                    out.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (int(r["width"]), int(r["height"])),
                              (6, 6, 7)).save(out)
                    out.with_suffix(".json").write_text(json.dumps({
                        "shot": shot, "prompt": "(black card, composited)",
                        "width": r["width"], "height": r["height"],
                    }, indent=2))
                    made.append(out)
                    print(f"  -> {out.relative_to(config.ROOT)} (black card)")
                    continue
                prompt = build_prompt(shot, chars, cfg)
                params = {
                    "checkpoint": r["checkpoint"],
                    "style_lora": r.get("style_lora", ""),
                    "style_lora_strength": r.get("style_lora_strength", 0.85),
                    "lightning": bool(r.get("lightning", True)),
                    "lightning_lora": r.get("lightning_lora", ""),
                    "prompt": prompt,
                    "negative": r["style"]["negative"],
                    "width": r["width"],
                    "height": r["height"],
                    "seed": seed,
                    "steps": r["steps"],
                    "cfg": r["cfg"],
                    "sampler": r["sampler"],
                    "scheduler": r["scheduler"],
                }
                print(f"draw {shot['id']}{f' v{v}' if v > 1 else ''} seed={seed} ...", flush=True)
                comfy.generate(cfg, params, out, timeout=float(r.get("timeout", 600)))
                out.with_suffix(".json").write_text(json.dumps({
                    "shot": shot,
                    "prompt": prompt,
                    "seed": seed,
                    "model": r["checkpoint"],
                    "style_lora": r.get("style_lora"),
                    **{k: params[k] for k in ("width", "height", "steps", "cfg",
                                              "sampler", "scheduler")},
                }, indent=2))
                made.append(out)
                print(f"  -> {out.relative_to(config.ROOT)}")
    finally:
        if stop_after:
            comfy.stop(cfg)
    return made
