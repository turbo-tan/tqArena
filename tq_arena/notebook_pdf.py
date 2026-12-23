"""Notebook -> PDF: markdown, text outputs, charts and pictures laid out with fpdf2.

No web-framework imports: the server's Export PDF route and the kernel's pdf() helper both use this module.
Fonts are matplotlib's bundled DejaVu (Unicode), so model text with any character renders instead of failing.
"""
import base64
import html
import io
import os
import re

TEXT_LIMIT = 20_000   # characters of one text output kept in the PDF
MAX_BLOCKS = 2_000


def _fonts():
    import matplotlib

    root = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    return {("dejavu", ""): "DejaVuSans.ttf", ("dejavu", "B"): "DejaVuSans-Bold.ttf",
            ("dejavu", "I"): "DejaVuSans-Oblique.ttf", ("dejavu", "BI"): "DejaVuSans-BoldOblique.ttf",
            ("dejavumono", ""): "DejaVuSansMono.ttf", ("dejavumono", "B"): "DejaVuSansMono-Bold.ttf",
            ("dejavumono", "I"): "DejaVuSansMono-Oblique.ttf", ("dejavumono", "BI"): "DejaVuSansMono-BoldOblique.ttf"}, root


# Markdown subset -> HTML for fpdf2's write_html: headings, lists, fences, quotes, rules, paragraphs; inline code,
# bold, italic and links (link text only). Anything else stays as escaped text.

def _inline(text):
    parts = re.split(r"(`[^`]+`)", text)
    out = []
    for part in parts:
        if part.startswith("`") and part.endswith("`") and len(part) > 1:
            out.append("<code>" + html.escape(part[1:-1]) + "</code>")
            continue
        s = html.escape(part, quote=False)
        s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: "<b>" + (m.group(1) or m.group(2)) + "</b>", s)
        s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)|(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?!\w)",
                   lambda m: "<i>" + (m.group(1) or m.group(2)) + "</i>", s)
        out.append(s)
    return "".join(out)


def markdown_html(text):
    lines = (text or "").replace("\r\n", "\n").split("\n")
    out, para, lst, i = [], [], None, 0

    def flush():
        nonlocal lst
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()
        if lst:
            out.append(f"</{lst}>")
            lst = None

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            out.append("<pre>" + html.escape("\n".join(block)) + "</pre>")
        elif not stripped:
            flush()
        elif m := re.match(r"(#{1,6})\s+(.*)", stripped):
            flush()
            level = len(m.group(1))
            out.append(f"<h{level}>" + _inline(m.group(2).rstrip("#").strip()) + f"</h{level}>")
        elif re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            flush()
            out.append("<hr>")
        elif m := re.match(r"([-*+]|\d+[.)])\s+(.*)", stripped):
            kind = "ol" if m.group(1)[0].isdigit() else "ul"
            if para:
                out.append("<p>" + _inline(" ".join(para)) + "</p>")
                para.clear()
            if lst != kind:
                if lst:
                    out.append(f"</{lst}>")
                out.append(f"<{kind}>")
                lst = kind
            out.append("<li>" + _inline(m.group(2)) + "</li>")
        elif stripped.startswith(">"):
            flush()
            out.append("<blockquote>" + _inline(stripped.lstrip("> ")) + "</blockquote>")
        else:
            if lst:
                out.append(f"</{lst}>")
                lst = None
            para.append(stripped)
        i += 1
    flush()
    return "\n".join(out)


# Blocks: {"kind": "markdown"|"text"|"code"|"note", "text": str} or {"kind": "image", "data": bytes}

def _image_data(data):
    for mime in ("image/png", "image/jpeg"):
        if data.get(mime):
            try:
                return base64.b64decode(data[mime])
            except ValueError:
                return None
    return None


def notebook_blocks(nb, include_code=False):
    """A stored notebook (cells with nbformat outputs) as PDF blocks, in order."""
    blocks = []
    for cell in nb.get("cells", []):
        if cell.get("kind") == "markdown":
            if cell.get("source", "").strip():
                blocks.append({"kind": "markdown", "text": cell["source"]})
            continue
        if include_code and cell.get("source", "").strip():
            blocks.append({"kind": "code", "text": cell["source"]})
        for out in cell.get("outputs") or []:
            kind = out.get("output_type")
            if kind == "stream":
                if out.get("name") != "stderr" and out.get("text", "").strip():
                    blocks.append({"kind": "text", "text": out["text"]})
            elif kind == "error":
                blocks.append({"kind": "note", "text": f"Error: {out.get('ename', '')}: {out.get('evalue', '')}"})
            elif kind in ("execute_result", "display_data"):
                data = out.get("data") or {}
                png = _image_data(data)
                if png:
                    blocks.append({"kind": "image", "data": png})
                elif data.get("text/markdown"):
                    blocks.append({"kind": "markdown", "text": data["text/markdown"]})
                elif data.get("text/plain") and not data["text/plain"].startswith("<"):
                    blocks.append({"kind": "text", "text": data["text/plain"]})
                elif "image/svg+xml" in data or "application/vnd.plotly.v1+json" in data:
                    blocks.append({"kind": "note", "text": "[interactive or SVG chart: not included in the PDF]"})
    return blocks[:MAX_BLOCKS]


def _place_image(pdf, data):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            w_px, h_px = img.size
            if img.mode not in ("RGB", "L"):
                buf = io.BytesIO()
                img.convert("RGB").save(buf, "PNG")
                data = buf.getvalue()
    except Exception:
        _write_note(pdf, "[an image that could not be read]")
        return
    max_w = pdf.epw
    max_h = pdf.eph
    w = min(max_w, w_px * 0.2646 * 0.75)  # 96 dpi pixels -> mm, a little smaller than screen size
    w = max(w, min(max_w, 40))
    h = w * h_px / w_px
    if h > max_h:
        h, w = max_h, max_h * w_px / h_px
    if pdf.get_y() + h > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.image(io.BytesIO(data), x=pdf.l_margin + (max_w - w) / 2, w=w, h=h)
    pdf.ln(3)


def _write_note(pdf, text):
    pdf.set_font("dejavu", "I", 9)
    pdf.set_text_color(110, 110, 110)
    pdf.multi_cell(0, 5, text[:TEXT_LIMIT], new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(2)


def _tag_styles():
    """fpdf2's defaults with dark headings and quotes instead of red; code in the Unicode mono font."""
    from dataclasses import replace

    from fpdf.drawing_primitives import DeviceRGB
    from fpdf.html import DEFAULT_TAG_STYLES

    dark = DeviceRGB(0.12, 0.16, 0.22)
    styles = {tag: style.replace(color=dark) for tag, style in DEFAULT_TAG_STYLES.items()
              if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "blockquote")}
    styles["code"] = replace(DEFAULT_TAG_STYLES["code"], family="dejavumono")
    styles["pre"] = DEFAULT_TAG_STYLES["pre"].replace(font_family="dejavumono")
    return styles


def render(blocks, title=None):
    """PDF bytes for the blocks; title (optional) is the document title and the first heading."""
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, margin=15)
    fonts, root = _fonts()
    for (family, style), name in fonts.items():
        pdf.add_font(family, style, os.path.join(root, name))
    pdf.set_title(title or "tqArena notebook")
    pdf.set_creator("tqArena Notebook")
    pdf.add_page()
    if title:
        pdf.set_font("dejavu", "B", 20)
        pdf.multi_cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
    for block in blocks:
        kind = block.get("kind")
        if kind == "image":
            _place_image(pdf, block["data"])
        elif kind == "markdown":
            pdf.set_font("dejavu", "", 11)
            pdf.write_html(markdown_html(block["text"][:TEXT_LIMIT]), font_family="dejavu",
                           li_prefix_color=(60, 60, 60), tag_styles=_tag_styles(), warn_on_tags_not_matching=False)
            pdf.ln(2)
        elif kind in ("text", "code"):
            pdf.set_font("dejavumono", "", 8.5)
            if kind == "code":
                pdf.set_fill_color(240, 240, 240)
            pdf.multi_cell(0, 4.2, block["text"][:TEXT_LIMIT].rstrip("\n"), fill=kind == "code",
                           new_x="LMARGIN", new_y="NEXT")
            pdf.ln(3)
        elif kind == "note":
            _write_note(pdf, block["text"])
    return bytes(pdf.output())
