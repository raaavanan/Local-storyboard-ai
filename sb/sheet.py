"""HTML contact sheet -> PDF via headless Chromium."""

from __future__ import annotations

import html
import shutil
import subprocess
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image

from . import breakdown, config, render

TEMPLATES = Path(__file__).parent / "templates"


def _find_chromium() -> str:
    for name in ("chromium", "google-chrome-stable", "google-chrome",
                 "chrome", "brave", "microsoft-edge-stable"):
        p = shutil.which(name)
        if p:
            return p
    raise SystemExit("no chromium/chrome binary found for PDF export")


def read_timecode(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}:{s:02d}"


def sheet(project: str, cfg: dict) -> tuple[Path, Path]:
    pdir = config.project_dir(project)
    data = breakdown.load_shots(project)
    shots = [s for sc in data["scenes"] for s in sc["shots"]]

    rows = []
    t = 0.0
    for sc in data["scenes"]:
        for s in sc["shots"]:
            path = render.panel_path(pdir, s, 1)
            if not path.exists():
                alt = sorted(path.parent.glob(f"{s['id']}_v*.png"))
                if alt:
                    path = alt[0]
            img = path.as_uri() if path.exists() else None
            w = h = None
            if img:
                with Image.open(path) as im:
                    w, h = im.size
            rows.append({
                "id": s["id"],
                "scene": sc["slug"],
                "img": img,
                "w": w, "h": h,
                "duration": s["duration_s"],
                "timecode": read_timecode(t),
                "size": s["size"], "angle": s["angle"],
                "lens": s["lens"], "movement": s["movement"],
                "description": s["description"],
                "dialogue": s["dialogue"],
            })
            t += s["duration_s"]

    per_page = int(cfg["sheet"].get("panels_per_page", 4))
    pages = [rows[i:i + per_page] for i in range(0, len(rows), per_page)]
    total = sum(r["duration"] for r in rows)

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        autoescape=select_autoescape(["html"]),
    )
    tmpl = env.get_template("board.html.j2")
    out_dir = pdir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "board.html"
    html_path.write_text(tmpl.render(
        title=html.unescape(data.get("title") or project),
        project=project,
        pages=pages,
        per_page=per_page,
        count=len(rows),
        runtime=read_timecode(total),
        runtime_s=round(total, 1),
        style_css=(TEMPLATES / "board.css").read_text(),
    ))

    pdf_path = out_dir / "board.pdf"
    chrom = _find_chromium()
    subprocess.run([
        chrom, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
        "--allow-file-access-from-files", "--virtual-time-budget=5000",
        f"--print-to-pdf={pdf_path}", html_path.as_uri(),
    ], check=True, capture_output=True)
    print(f"sheet: {html_path.relative_to(config.ROOT)}")
    print(f"sheet: {pdf_path.relative_to(config.ROOT)}")
    return html_path, pdf_path
