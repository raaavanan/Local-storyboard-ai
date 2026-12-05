"""Script -> shot breakdown via an LLM, with validation and repair."""

from __future__ import annotations

import json
import random
from pathlib import Path

from . import config
from .llm import LLM, extract_json

SIZES = {"WS", "MS", "MCU", "CU", "ECU", "OTS", "POV", "TWO"}
ANGLES = {"eye", "low", "high", "dutch", "top", "worm"}

SYSTEM = """You are a storyboard artist breaking a script into panels.

Rules:
- One panel per distinct visual beat. Aim for {target}s of screen time per panel.
- Preserve story order and every line of dialogue (attach each line to the panel
  where it is spoken).
- Choose camera language deliberately: shot size (WS, MS, MCU, CU, ECU, OTS,
  POV, TWO), angle (eye, low, high, dutch, top, worm), lens (e.g. 24mm, 50mm,
  85mm), and movement (static, push in, pull out, pan, tilt, handheld, crane).
- Panel descriptions must be visual and concrete: who, where, what action,
  what we see. No interior monologue, no camera-agnostic abstractions.
- Keep character ids stable and lowercase (maya, barista, dog).
- Never exceed {max_shots} panels total.

Reply with JSON only, exactly this shape:
{{
  "title": "string",
  "scenes": [
    {{
      "id": "s01",
      "slug": "INT. COFFEE SHOP - DAY",
      "shots": [
        {{
          "id": "s01_sh001",
          "duration_s": 4.0,
          "size": "MS",
          "angle": "eye",
          "lens": "50mm",
          "movement": "static",
          "description": "visual description of the panel",
          "dialogue": "MAYA: line (or empty string)",
          "characters": ["maya"],
          "location": "coffee_shop",
          "time": "day"
        }}
      ]
    }}
  ]
}}"""


def parse_characters(pdir: Path) -> dict[str, dict]:
    """Read characters/*.md files: first line '# name', then 'key: value' lines."""
    chars: dict[str, dict] = {}
    for f in sorted((pdir / "characters").glob("*.md")):
        cid = f.stem.lower().replace(" ", "_")
        data: dict = {"id": cid, "name": f.stem.replace("_", " ").title()}
        for line in f.read_text().splitlines():
            if ":" in line and not line.strip().startswith("#"):
                k, v = line.split(":", 1)
                data[k.strip().lower()] = v.strip()
        chars[cid] = data
    return chars


def validate(data: dict, cfg: dict) -> dict:
    max_shots = int(cfg["project"]["max_shots"])
    if "scenes" not in data or not isinstance(data["scenes"], list):
        raise ValueError("missing 'scenes'")
    seen = set()
    total = 0
    out_scenes = []
    for si, scene in enumerate(data["scenes"], 1):
        sid = str(scene.get("id") or f"s{si:02d}")
        shots = []
        for shot in scene.get("shots", []):
            total += 1
            if total > max_shots:
                break
            key = str(shot.get("id") or "")
            if not key or key in seen:
                key = f"{sid}_sh{len(shots) + 1:03d}"
            seen.add(key)
            size = str(shot.get("size", "MS")).upper()
            if size not in SIZES:
                size = "MS"
            angle = str(shot.get("angle", "eye")).lower()
            if angle not in ANGLES:
                angle = "eye"
            shots.append({
                "id": key,
                "duration_s": float(shot.get("duration_s") or cfg["project"]["target_shot_seconds"]),
                "size": size,
                "angle": angle,
                "lens": str(shot.get("lens", "50mm")),
                "movement": str(shot.get("movement", "static")),
                "description": str(shot.get("description", "")).strip(),
                "dialogue": str(shot.get("dialogue", "")).strip(),
                "characters": [str(c).lower().strip() for c in shot.get("characters", [])],
                "location": str(shot.get("location", "")),
                "time": str(shot.get("time", "")),
            })
        if shots:
            out_scenes.append({"id": sid, "slug": str(scene.get("slug", "")), "shots": shots})
    if not out_scenes:
        raise ValueError("no shots produced")
    return {"title": str(data.get("title", "")), "scenes": out_scenes}


def break_down(project: str, cfg: dict, draft: bool = False, model: str | None = None) -> Path:
    pdir = config.project_dir(project)
    script = (pdir / "script.md").read_text()
    chars = parse_characters(pdir)
    style = (pdir / "style.md").read_text() if (pdir / "style.md").exists() else ""

    provider = "lmstudio" if draft else None
    llm = LLM(cfg, provider=provider, model=model)
    print(f"llm: {llm.provider}/{llm.model}")

    system = SYSTEM.format(
        target=cfg["project"]["target_shot_seconds"],
        max_shots=cfg["project"]["max_shots"],
    )
    user = f"""PROJECT: {project}
VISUAL STYLE: {style.strip() or 'unspecified'}

CHARACTERS (use these ids and keep their appearance consistent):
{json.dumps({k: v.get('appearance', '') for k, v in chars.items()}, indent=1)}

SCRIPT:
{script}
"""
    reply = llm.chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        json_mode=True,
    )
    try:
        data = extract_json(reply)
        data = validate(data, cfg)
    except Exception as e:
        print(f"breakdown: first pass invalid ({e}); repairing...")
        fix = llm.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": reply},
            {"role": "user", "content": f"That reply failed validation: {e}. "
                                       "Return corrected JSON only, matching the schema exactly."},
        ], json_mode=True)
        data = validate(extract_json(fix), cfg)

    data["project"] = project
    data["aspect"] = f"{cfg['render']['width']}x{cfg['render']['height']}"
    path = pdir / "shots.json"
    path.write_text(json.dumps(data, indent=2))

    shots = [s for sc in data["scenes"] for s in sc["shots"]]
    lines = [f"# {data.get('title') or project} — shot list\n",
             f"Total: {len(shots)} panels, "
             f"{sum(s['duration_s'] for s in shots):.1f}s\n"]
    for sc in data["scenes"]:
        lines.append(f"\n## {sc['id']} — {sc['slug']}\n")
        for s in sc["shots"]:
            lines.append(
                f"- **{s['id']}** ({s['duration_s']}s) {s['size']} / {s['angle']} / "
                f"{s['lens']} / {s['movement']} — {s['description']}"
                + (f"\n  > {s['dialogue']}" if s["dialogue"] else "")
            )
    (pdir / "shotlist.md").write_text("\n".join(lines) + "\n")
    print(f"breakdown: {len(shots)} panels -> {path}")
    return path


def load_shots(project: str) -> dict:
    pdir = config.project_dir(project)
    p = pdir / "shots.json"
    if not p.exists():
        raise SystemExit(f"{p} missing — run: sb break {project}")
    return json.loads(p.read_text())


def random_seed() -> int:
    return random.randint(1, 2**31 - 1)
