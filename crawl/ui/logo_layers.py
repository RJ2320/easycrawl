"""Prepare logo display images in the rebuild worker, away from UI interactions."""
import os
from PySide6.QtGui import QImage
from PIL import Image, ImageChops
from .. import logos


def key(item, scale):
    try:
        stat = os.stat(item.path) if item.path else None
        stamp = (stat.st_mtime_ns, stat.st_size) if stat else None
    except OSError:
        stamp = None
    return (item.path, stamp, item.crop, item.w, item.h, item.invert, item.black, item.white, item.mode, tuple(item.color), scale)


def prepare(item, scale):
    try:
        # Unassigned logo slots are valid while credits are being assembled.
        # Pillow treats None as a file object and raises AttributeError on .read().
        if not item.path:
            raise FileNotFoundError('No artwork assigned to this logo slot')
        with Image.open(item.path) as source:
            image = source.convert('RGBA')
            transparent = image.getchannel('A').getextrema()[0] < 250
        if item.crop:
            image = image.crop(item.crop)
        image = image.resize((max(1, round(item.w * scale)), max(1, round(item.h * scale))), Image.Resampling.LANCZOS)
        if item.invert:
            r, g, b, alpha = image.split()
            image = Image.merge('RGBA', (*ImageChops.invert(Image.merge('RGB', (r, g, b))).split(), alpha))
        image = logos.apply_levels(image, item.black, item.white)
        image = logos.apply_color(image, item.mode, item.color, transparent=transparent)
    except (OSError, TypeError):
        image = Image.new('RGBA', (max(1, round(item.w * scale)), max(1, round(item.h * scale))), '#414141')
    return QImage(image.tobytes(), image.width, image.height, image.width * 4, QImage.Format_RGBA8888).copy()
