from __future__ import annotations

import html
import math
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
DRAWIO_DIR = ROOT / "drawio"
OUT_DIR = ROOT / "generated"
OUT_DIR.mkdir(parents=True, exist_ok=True)

SCALE = 2


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = []
    if bold:
        candidates.extend(
            [
                "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                "/System/Library/Fonts/Supplemental/Helvetica Bold.ttf",
                "/System/Library/Fonts/SFNS.ttf",
            ]
        )
    else:
        candidates.extend(
            [
                "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/System/Library/Fonts/Supplemental/Helvetica.ttf",
                "/System/Library/Fonts/SFNS.ttf",
            ]
        )
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def parse_style(style: str | None) -> dict[str, str]:
    parts: dict[str, str] = {}
    for item in (style or "").split(";"):
        if "=" in item:
            key, value = item.split("=", 1)
            parts[key] = value
    return parts


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    text = html.unescape(value)
    text = text.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n")
    text = text.replace("&#xa;", "\n")
    return text


def get_geom(cell: ET.Element) -> dict[str, float]:
    geom = cell.find("mxGeometry")
    return {
        "x": float(geom.attrib.get("x", 0)) if geom is not None else 0.0,
        "y": float(geom.attrib.get("y", 0)) if geom is not None else 0.0,
        "w": float(geom.attrib.get("width", 0)) if geom is not None else 0.0,
        "h": float(geom.attrib.get("height", 0)) if geom is not None else 0.0,
    }


def to_xywh(geom: dict[str, float]) -> tuple[float, float, float, float]:
    return geom["x"], geom["y"], geom["x"] + geom["w"], geom["y"] + geom["h"]


def draw_wrapped_text(draw: ImageDraw.ImageDraw, bbox: tuple[float, float, float, float], text: str, style: dict[str, str]) -> None:
    x1, y1, x2, y2 = bbox
    font_size = int(float(style.get("fontSize", "16")) * SCALE)
    bold = style.get("fontStyle") == "1"
    font = load_font(font_size, bold=bold)
    fill = style.get("fontColor", "#1f2937")
    lines = text.splitlines() or [text]
    line_heights: list[int] = []
    max_width = 0
    for line in lines:
        lbox = draw.textbbox((0, 0), line, font=font)
        line_heights.append(lbox[3] - lbox[1])
        max_width = max(max_width, lbox[2] - lbox[0])
    total_height = sum(line_heights) + max(0, len(line_heights) - 1) * int(font_size * 0.25)

    align = style.get("align", "left")
    valign = style.get("verticalAlign", "middle")
    if valign == "middle":
        y = y1 + (y2 - y1 - total_height) / 2
    else:
        y = y1 + 14 * SCALE

    for idx, line in enumerate(lines):
        lbox = draw.textbbox((0, 0), line, font=font)
        line_width = lbox[2] - lbox[0]
        if align == "center":
            x = x1 + (x2 - x1 - line_width) / 2
        else:
            x = x1 + 16 * SCALE
        draw.text((x, y), line, font=font, fill=fill)
        y += line_heights[idx] + int(font_size * 0.25)


def arrow_points(start: tuple[float, float], end: tuple[float, float], size: float = 14) -> list[tuple[float, float]]:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    angle = math.atan2(dy, dx)
    left = (
        end[0] - size * math.cos(angle) + size * 0.55 * math.sin(angle),
        end[1] - size * math.sin(angle) - size * 0.55 * math.cos(angle),
    )
    right = (
        end[0] - size * math.cos(angle) - size * 0.55 * math.sin(angle),
        end[1] - size * math.sin(angle) + size * 0.55 * math.cos(angle),
    )
    return [end, left, right]


def choose_connection(source: dict[str, float], target: dict[str, float]) -> tuple[tuple[float, float], tuple[float, float]]:
    sx, sy, sw, sh = source["x"], source["y"], source["w"], source["h"]
    tx, ty, tw, th = target["x"], target["y"], target["w"], target["h"]
    scx, scy = sx + sw / 2, sy + sh / 2
    tcx, tcy = tx + tw / 2, ty + th / 2

    if tx >= sx + sw:
        return (sx + sw, scy), (tx, tcy)
    if sx >= tx + tw:
        return (sx, scy), (tx + tw, tcy)
    if ty >= sy + sh:
        return (scx, sy + sh), (tcx, ty)
    return (scx, sy), (tcx, ty + th)


def render(drawio_path: Path, output_path: Path) -> None:
    tree = ET.parse(drawio_path)
    model = tree.find(".//mxGraphModel")
    page_w = int(float(model.attrib.get("pageWidth", "1600")))
    page_h = int(float(model.attrib.get("pageHeight", "900")))

    image = Image.new("RGB", (page_w * SCALE, page_h * SCALE), "white")
    draw = ImageDraw.Draw(image)

    cells = tree.findall(".//mxCell")
    vertices: dict[str, tuple[ET.Element, dict[str, float], dict[str, str]]] = {}
    edges: list[ET.Element] = []
    for cell in cells:
        if cell.attrib.get("vertex") == "1":
            geom = get_geom(cell)
            vertices[cell.attrib["id"]] = (cell, geom, parse_style(cell.attrib.get("style")))
        elif cell.attrib.get("edge") == "1":
            edges.append(cell)

    # Draw vertices
    for _, (cell, geom, style) in vertices.items():
        x1, y1, x2, y2 = [v * SCALE for v in to_xywh(geom)]
        fill = style.get("fillColor", "none")
        stroke = style.get("strokeColor", "none")
        if fill != "none":
            if style.get("rounded") == "1":
                draw.rounded_rectangle(
                    (x1, y1, x2, y2),
                    radius=18 * SCALE,
                    fill=ImageColor.getrgb(fill),
                    outline=None if stroke == "none" else ImageColor.getrgb(stroke),
                    width=max(1, int(float(style.get("strokeWidth", "2")) * SCALE / 2)),
                )
            else:
                draw.rectangle(
                    (x1, y1, x2, y2),
                    fill=ImageColor.getrgb(fill),
                    outline=None if stroke == "none" else ImageColor.getrgb(stroke),
                    width=max(1, int(float(style.get("strokeWidth", "2")) * SCALE / 2)),
                )
        text = clean_text(cell.attrib.get("value"))
        if text:
            draw_wrapped_text(draw, (x1, y1, x2, y2), text, style)

    # Draw edges after vertices
    for edge in edges:
        style = parse_style(edge.attrib.get("style"))
        stroke = style.get("strokeColor", "#6b7280")
        width = max(1, int(float(style.get("strokeWidth", "2")) * SCALE / 2))
        source = vertices.get(edge.attrib.get("source", ""))
        target = vertices.get(edge.attrib.get("target", ""))
        if not source or not target:
            continue
        start, end = choose_connection(source[1], target[1])
        start = (start[0] * SCALE, start[1] * SCALE)
        end = (end[0] * SCALE, end[1] * SCALE)
        draw.line([start, end], fill=ImageColor.getrgb(stroke), width=width)
        draw.polygon(arrow_points(start, end, size=16 * SCALE / 2), fill=ImageColor.getrgb(stroke))

    image.save(output_path)


def export_with_drawio(drawio_path: Path, output_path: Path) -> bool:
    drawio_bin = shutil.which("drawio")
    if not drawio_bin:
        return False
    subprocess.run(
        [
            drawio_bin,
            "--export",
            "--format",
            "png",
            "--output",
            str(output_path),
            str(drawio_path),
        ],
        check=True,
    )
    return True


def main() -> None:
    assets = [
        ("system_design_etl_to_rag.drawio", "system_design_etl_to_rag.png"),
        ("image_fraud_pipeline.drawio", "image_fraud_pipeline.png"),
    ]
    for src_name, out_name in assets:
        src = DRAWIO_DIR / src_name
        out = OUT_DIR / out_name
        if not export_with_drawio(src, out):
            render(src, out)
    print(OUT_DIR)


if __name__ == "__main__":
    main()
