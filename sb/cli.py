"""storyboard CLI."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import breakdown, comfy, config, render, sheet


def cmd_init(args) -> None:
    pdir = config.PROJECTS / args.name
    if pdir.exists() and not args.force:
        raise SystemExit(f"{pdir} exists (use --force to overwrite script/style)")
    for sub in ("characters", "panels", "out"):
        (pdir / sub).mkdir(parents=True, exist_ok=True)

    if args.script:
        src = Path(args.script).expanduser()
        if src.suffix.lower() == ".pdf":
            raise SystemExit("PDF not supported yet — paste the text into script.md")
        shutil.copy(src, pdir / "script.md")
    elif not (pdir / "script.md").exists():
        (pdir / "script.md").write_text(
            "# Scene 1\n\nINT. SOMEWHERE - DAY\n\n"
            "Describe what happens here in plain prose. Dialogue lines can be\n"
            "written as NAME: line.\n"
        )

    if not (pdir / "style.md").exists():
        (pdir / "style.md").write_text(
            "Graphic-novel line art. Bold ink outlines, flat muted color fills,\n"
            "halftone shading. Cinematic staging, 16:9. No lettering in panels.\n"
        )
    if not (pdir / "project.toml").exists():
        (pdir / "project.toml").write_text(
            "# Per-project overrides (same keys as repo config.toml)\n"
            "# [render]\n"
            "# width = 1344\n"
            "# height = 768\n"
        )
    print(f"project: {pdir}")
    print(f"next: edit {pdir/'script.md'}, then: sb break {args.name}")


def cmd_break(args) -> None:
    cfg = config.load(args.project)
    breakdown.break_down(args.project, cfg, draft=args.draft, model=args.model)


def cmd_draw(args) -> None:
    cfg = config.load(args.project)
    only = [x for x in (args.only or "").replace(" ", "").split(",") if x]
    render.draw(args.project, cfg, only=only, variants=args.variants,
                redo=args.redo, stop_after=args.stop)


def cmd_cast(args) -> None:
    cfg = config.load(args.project)
    pdir = config.project_dir(args.project)
    chars = breakdown.parse_characters(pdir)
    if not chars:
        raise SystemExit("no characters/*.md found")
    comfy.start(cfg)
    made = []
    try:
        for cid, c in chars.items():
            shot = {
                "id": f"cast_{cid}", "size": "MS", "angle": "eye", "lens": "50mm",
                "movement": "static",
                "description": "character design sheet, full body, three-quarter view, "
                               "neutral light background, clean line art",
                "characters": [cid], "location": "neutral background", "time": "",
                "duration_s": 0,
            }
            out = pdir / "panels" / "cast" / f"{cid}.png"
            if out.exists() and not args.redo:
                print(f"skip cast/{cid} (exists)")
                continue
            prompt = render.build_prompt(shot, chars, cfg)
            r = cfg["render"]
            seed = int(r.get("seed") or 0) or breakdown.random_seed()
            print(f"cast {cid} seed={seed} ...")
            comfy.generate(cfg, {
                "checkpoint": r["checkpoint"],
                "style_lora": r.get("style_lora", ""),
                "style_lora_strength": r.get("style_lora_strength", 0.85),
                "lightning": bool(r.get("lightning", True)),
                "lightning_lora": r.get("lightning_lora", ""),
                "prompt": prompt,
                "negative": r["style"]["negative"],
                "width": r["width"], "height": r["height"], "seed": seed,
                "steps": r["steps"], "cfg": r["cfg"],
                "sampler": r["sampler"], "scheduler": r["scheduler"],
            }, out, timeout=float(r.get("timeout", 600)))
            made.append(out)
            print(f"  -> {out.relative_to(config.ROOT)}")
    finally:
        if args.stop:
            comfy.stop(cfg)


def cmd_sheet(args) -> None:
    cfg = config.load(args.project)
    sheet.sheet(args.project, cfg)


def cmd_run(args) -> None:
    cfg = config.load(args.project)
    pdir = config.project_dir(args.project)
    if not (pdir / "shots.json").exists() or args.rebreak:
        breakdown.break_down(args.project, cfg, draft=args.draft)
    render.draw(args.project, cfg, variants=args.variants, stop_after=True)
    sheet.sheet(args.project, cfg)


def cmd_serve(args) -> None:
    cfg = config.load(args.project)
    if args.action == "start":
        comfy.start(cfg)
    elif args.action == "stop":
        comfy.stop(cfg)
    else:
        up = comfy.is_up(cfg)
        print(f"comfyui: {'up' if up else 'down'} ({comfy.base_url(cfg)})")


def cmd_status(args) -> None:
    cfg = config.load(args.project)
    pdir = config.project_dir(args.project)
    sp = pdir / "shots.json"
    if not sp.exists():
        print(f"{args.project}: no breakdown yet")
        return
    data = breakdown.load_shots(args.project)
    shots = [s for sc in data["scenes"] for s in sc["shots"]]
    done = sum(1 for s in shots if render.panel_path(pdir, s, 1).exists())
    print(f"{args.project}: {done}/{len(shots)} panels rendered")
    print(f"  comfyui: {'up' if comfy.is_up(cfg) else 'down'}")


def cmd_prompts(args) -> None:
    cfg = config.load(args.project)
    render.write_prompts(args.project, cfg)


def cmd_doctor(args) -> None:
    cfg = config.load(args.project)
    comfy_dir = config.expand(cfg["comfy"]["dir"])
    ok = True

    def line(name: str, good: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"  {'ok  ' if good else 'FAIL'}  {name}{(' — ' + detail) if detail else ''}")

    print("storyboard doctor")
    line("comfy dir", (comfy_dir / "main.py").exists(), str(comfy_dir))
    line("comfy venv", (comfy_dir / ".venv/bin/python").exists())
    up = comfy.is_up(cfg)
    print(f"  {'ok  ' if up else 'off '}  comfy server — {comfy.base_url(cfg)}"
          + ("" if up else "  (sb serve start)"))
    r = cfg["render"]
    for kind, name in (("checkpoints", r["checkpoint"]),
                       ("loras", r.get("style_lora") or ""),
                       ("loras", r.get("lightning_lora") or "")):
        if not name:
            continue
        p = comfy_dir / "models" / kind / name
        line(f"{kind[:-1]} {name}", p.exists(),
             f"{p.stat().st_size / 1e9:.1f} GB" if p.exists() else "missing")
    try:
        from .llm import find_key
        env = cfg["llm"][cfg["llm"]["provider"]].get("api_key_env")
        line("llm key", True if not env else bool(find_key(env)), env or "none needed")
    except SystemExit:
        line("llm key", False, "not found")
    line("chromium", bool(shutil.which("chromium") or shutil.which("google-chrome")))
    line("ffmpeg", bool(shutil.which("ffmpeg")))
    print("  ready" if ok else "  some checks failed — see README")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser("sb", description="script -> storyboard panels -> PDF board")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("init", help="create a project")
    i.add_argument("name")
    i.add_argument("--script", help="path to a .md/.txt script to import")
    i.add_argument("--force", action="store_true")
    i.set_defaults(func=cmd_init)

    b = sub.add_parser("break", help="break the script into shots.json")
    b.add_argument("project")
    b.add_argument("--draft", action="store_true", help="use local LM Studio model")
    b.add_argument("--model", help="override model id")
    b.set_defaults(func=cmd_break)

    c = sub.add_parser("cast", help="render character design sheets")
    c.add_argument("project")
    c.add_argument("--redo", action="store_true")
    c.add_argument("--stop", action="store_true")
    c.set_defaults(func=cmd_cast)

    d = sub.add_parser("draw", help="render panels")
    d.add_argument("project")
    d.add_argument("--only", help="comma-separated shot ids")
    d.add_argument("--variants", type=int)
    d.add_argument("--redo", action="store_true")
    d.add_argument("--stop", action="store_true", help="stop comfyui when done")
    d.set_defaults(func=cmd_draw)

    s = sub.add_parser("sheet", help="build board.html + board.pdf")
    s.add_argument("project")
    s.set_defaults(func=cmd_sheet)

    r = sub.add_parser("run", help="break (if needed) -> draw -> sheet")
    r.add_argument("project")
    r.add_argument("--variants", type=int)
    r.add_argument("--draft", action="store_true")
    r.add_argument("--rebreak", action="store_true")
    r.set_defaults(func=cmd_run)

    v = sub.add_parser("serve", help="manage the ComfyUI server")
    v.add_argument("action", choices=["start", "stop", "status"])
    v.add_argument("--project")
    v.set_defaults(func=cmd_serve)

    st = sub.add_parser("status", help="project progress")
    st.add_argument("project")
    st.set_defaults(func=cmd_status)

    pr = sub.add_parser("prompts", help="write prompts.md for review (no GPU)")
    pr.add_argument("project")
    pr.set_defaults(func=cmd_prompts)

    dr = sub.add_parser("doctor", help="check engine, models, keys")
    dr.add_argument("--project")
    dr.set_defaults(func=cmd_doctor)

    args = p.parse_args(argv)
    # serve/status take an optional project; default to a valid config path
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
