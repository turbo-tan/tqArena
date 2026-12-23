"""Helpers defined in every notebook kernel: image() draws a picture on the local image engine, pdf() writes a PDF.

This module runs inside the kernel process (same interpreter as Arena). The kernel cannot see Arena's config or test
mode, so the server vets the image engine (image_gen.pick_engine: local tqLLM engines only) and hands the result in
through configure() before every cell run. Files are written to the kernel's working directory, which is the
notebook's file folder (DATA/notebooks/<notebook id>/), served by the owner-only /api/notebooks/<id>/files routes.
"""
import base64
import io
import json
import re
from html import escape
from pathlib import Path
from urllib.parse import quote

PREVIEW_B64 = 1_900_000  # shown inline below the notebook's per-image cap; the full PNG stays in the file
_engine = {"error": "The image engine is set when a cell runs from the notebook page"}


def configure(value):
    """Called by the server (silently) before each run: {"base_url", "model"} or {"error": message}."""
    global _engine
    _engine = json.loads(value) if isinstance(value, str) else dict(value)


def _safe_name(name, suffix):
    stem = re.sub(r"[^\w.-]+", "-", str(name or "")).strip(".-")[:80] or "file"
    if not stem.lower().endswith(suffix):
        stem += suffix
    return stem


def _unique(name):
    path = Path.cwd() / name
    stem, suffix, n = path.stem, path.suffix, 2
    while path.exists():
        path = path.with_name(f"{stem}-{n}{suffix}")
        n += 1
    return path


def _file_url(name):
    return f"/api/notebooks/{Path.cwd().name}/files/{quote(name)}"


class GeneratedImage:
    """A picture made by image(): .path (PNG in the notebook's files), .png (bytes), .prompt, .size."""

    def __init__(self, path, png, prompt, size):
        self.path, self.png, self.prompt, self.size = Path(path), png, prompt, size

    def __repr__(self):
        return f"<image {self.path.name} {self.size}>"


def _preview(png):
    """The PNG as a display bundle; a large picture is shown as a smaller JPEG so the notebook keeps it."""
    if len(png) * 4 // 3 <= PREVIEW_B64:
        return {"image/png": base64.b64encode(png).decode()}
    from PIL import Image

    with Image.open(io.BytesIO(png)) as img:
        img = img.convert("RGB")
        img.thumbnail((1024, 1024))
        for quality in (88, 75, 60):
            out = io.BytesIO()
            img.save(out, "JPEG", quality=quality)
            if len(out.getvalue()) * 4 // 3 <= PREVIEW_B64:
                break
            img.thumbnail((img.width * 3 // 4, img.height * 3 // 4))
    return {"image/jpeg": base64.b64encode(out.getvalue()).decode()}


def image(prompt, size="1024x1024", filename=None, show=True):
    """Generate a picture on the notebook's local image engine, save it as a PNG file and show it in the cell."""
    from IPython.display import display

    from . import image_gen

    prompt, size = image_gen.check_args({"prompt": prompt, "size": size})
    if _engine.get("error"):
        raise RuntimeError(_engine["error"])
    png = image_gen.fetch_png(_engine, prompt, size)
    path = _unique(_safe_name(filename or "image-" + "-".join(re.findall(r"\w+", prompt.lower())[:5]), ".png"))
    path.write_bytes(png)
    if show:
        display(_preview(png), raw=True)
    return GeneratedImage(path, png, prompt, size)


def _as_block(item):
    if isinstance(item, str):
        return {"kind": "markdown", "text": item}
    if isinstance(item, GeneratedImage):
        return {"kind": "image", "data": item.png}
    if isinstance(item, (bytes, bytearray)):
        return {"kind": "image", "data": bytes(item)}
    if isinstance(item, Path):
        return {"kind": "image", "data": (Path.cwd() / item).read_bytes()}
    if hasattr(item, "savefig"):  # a matplotlib Figure
        out = io.BytesIO()
        item.savefig(out, format="png", dpi=150, bbox_inches="tight")
        return {"kind": "image", "data": out.getvalue()}
    if hasattr(item, "to_string") and hasattr(item, "columns"):  # a pandas DataFrame
        return {"kind": "text", "text": item.to_string(max_rows=60, max_cols=12)}
    raise TypeError(f"pdf() takes markdown text, image() results, image paths, PNG bytes, figures or DataFrames, not {type(item).__name__}")


def pdf(*content, title=None, filename="report.pdf"):
    """Write a PDF from the given items in order and show a download link. Items: markdown text, image() results,
    pathlib.Path image files, PNG bytes, matplotlib figures, pandas DataFrames."""
    from IPython.display import display

    from .notebook_pdf import render

    if not content and not title:
        raise ValueError("pdf() needs something to put in it, e.g. pdf(cover, '# Title\\n\\ntext', title='Report')")
    data = render([_as_block(item) for item in content], title=title)
    path = Path.cwd() / _safe_name(filename, ".pdf")
    path.write_bytes(data)
    url = _file_url(path.name)
    display({"text/plain": f"PDF saved: {path.name} ({len(data):,} bytes)",
             "text/html": f'<a href="{escape(url)}" download="{escape(path.name)}">Download {escape(path.name)}</a> '
                          f"({len(data):,} bytes)"}, raw=True)
    return path


image.__tqa_helper__ = pdf.__tqa_helper__ = True
__all__ = ["image", "pdf", "GeneratedImage", "configure"]
