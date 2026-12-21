"""Local-only image inputs. No desktop capture or temporary files."""
import base64
from io import BytesIO

from PIL import Image, ImageOps


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def image_part(image, limit=1536):
    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    rgba = image.convert("RGBA")
    rgb = Image.new("RGB", image.size, "black")
    rgb.paste(rgba, mask=rgba.getchannel("A"))
    output = BytesIO()
    rgb.save(output, format="PNG")
    data = base64.b64encode(output.getvalue()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}


def reference(path):
    with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as image:
        if image.width * image.height > 40000000:
            raise ValueError("Choose a reference image under 40 megapixels.")
        return image_part(ImageOps.exif_transpose(image))


def frame_part(desk, row=None, *, detail=False):
    from .render import render_still
    preview = desk.live.get("preview", {})
    if row is None:
        if not preview.get("available"):
            raise ValueError("Wait for the crawl preview or choose a specific credit row.")
        frame = preview["frame"]
    else:
        y = desk.build.layout.row_positions.get(int(row))
        if y is None:
            raise ValueError("Choose a visible row with rendered credits.")
        frame = round(desk.p.timing.head_hold + (y + desk.p.look.height / 2) / desk.build.solution.speed)
    # Keep one encoded frame on the immutable preview build. Rebuilds invalidate it.
    # Give dense frames and explicit close inspection a larger image budget.
    limit = 1536 if detail or row is not None or len(preview.get("visible", [])) > 16 else 1024
    key = (frame, desk.p.timing.head_hold, desk.build.solution.speed, limit)
    cached = getattr(desk.build, "_assistant_frame", None)
    if cached and cached[0] == key:
        return cached[1]
    top = (frame - desk.p.timing.head_hold) * desk.build.solution.speed - desk.p.look.height
    alignment = {"m":"center", "r":"right", "l":"left"}
    lines = []
    for line in desk.build.layout.lines:
        if top <= line.y < top + desk.p.look.height:
            align = alignment.get(line.anchor[0], line.anchor)
            lines.append(f"Row {line.row} {line.style} ({align}-aligned at x={line.x}): {line.text}")
    description = (f"Crawl frame {frame}, black background, width {desk.p.look.width}px. "
                   "Authoritative rendered text, horizontal alignment and anchor positions in pixels: "
                   + " | ".join(lines)[:1900])
    image = render_still(desk.build.layout, desk.p.look, frame,
                         desk.p.timing.head_hold, desk.build.solution.speed)
    result = [image_part(image, limit), {"type": "text", "text": description}]
    desk.build._assistant_frame = (key, result)
    return result
