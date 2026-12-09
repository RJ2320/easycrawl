"""Bounded, worker-owned preview tile cache. Final exports never use it."""
import os
import math
from fractions import Fraction
from PIL import Image
from .. import render, export

TILE_HEIGHT = 2048
MAX_BYTES = 32 * 1024 * 1024


def render_cached(layout, look, scale, previous=None, cancel=None):
    previous = previous or {}
    colour = export.needs_colour(look, layout)
    styles = repr(look.styles())
    stamps = {}
    for item in layout.logos:
        if item.path and item.path not in stamps:
            try:
                stat = os.stat(item.path)
                stamps[item.path] = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                stamps[item.path] = None
    result = Image.new('RGB', (max(1, round(look.width*scale)), max(1, round(layout.target_height*scale))))
    artwork_cache = dict(previous.get("artwork", {}))
    cache = {"artwork": artwork_cache}
    used = 0
    # Render past each tile edge so antialiasing is identical at the seams.
    denominator = Fraction(scale).limit_denominator(100000).denominator
    padding = math.ceil(max(16, 8/scale)/denominator)*denominator
    tile_height = math.ceil(TILE_HEIGHT/denominator)*denominator
    # A fractional final pixel makes Pillow resample the whole strip with a
    # slightly different ratio. Keep that case whole to preserve exact output.
    if abs(layout.target_height*scale-round(layout.target_height*scale)) > 1e-7:
        tile_height = max(1,layout.target_height)
    margin = 2 * max([style.size for style in look.styles().values()] +
                     [line.text_style.size for line in layout.lines if line.text_style])
    for top in range(0, layout.target_height, tile_height):
        if cancel and cancel():
            raise InterruptedError("Preview superseded")
        bottom = min(layout.target_height, top+tile_height)
        start, end = max(0, top-padding), min(layout.target_height, bottom+padding)
        lines = layout.lines_in(start, end, margin)
        logos = layout.logos_in(start, end)
        key = (look.width, scale, colour, styles, start, end,
               tuple(repr(line) for line in lines),
               tuple((repr(item), stamps.get(item.path)) for item in logos))
        tile = previous.get(key)
        if tile is None:
            tile = render.render_panel(layout, look, start, end, scale, 2, colour, logo_cache=artwork_cache).convert('RGB')
        y0, y1 = round(top*scale), round(bottom*scale)
        offset = round(start*scale)
        result.paste(tile.crop((0, y0-offset, tile.width, y1-offset)), (0,y0))
        size = tile.width*tile.height*3
        if used+size <= MAX_BYTES:
            cache[key] = tile
            used += size
    return result, cache
