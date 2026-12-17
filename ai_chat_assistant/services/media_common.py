import io
import math
import os
import re
from datetime import datetime


class MediaProcessingError(Exception):
    """User-facing error for media processing."""


COLOR_NAMES = {
    'white': '#ffffff', 'black': '#000000', 'red': '#ff0000',
    'green': '#008000', 'blue': '#0000ff', 'yellow': '#ffff00',
    'orange': '#ffa500', 'purple': '#800080', 'pink': '#ffc0cb',
    'gray': '#808080', 'grey': '#808080', 'cyan': '#00ffff',
    'magenta': '#ff00ff', 'navy': '#000080', 'gold': '#ffd700',
}


def sanitize_name(name, default='media'):
    raw = str(name or '').replace('\\', '/').strip()
    raw = raw.rsplit('/', 1)[-1] if '/' in raw else raw
    raw = re.sub(r'[\x00-\x1f\x7f<>:"|?*]+', '_', raw).strip(' .')
    return raw[:160] or default


def stem(name, default='media'):
    base = sanitize_name(name, default)
    root, _ext = os.path.splitext(base)
    return root or default


def clamp(value, low, high, default=None):
    try:
        val = float(value)
    except (TypeError, ValueError):
        if default is None:
            return float(low)
        val = float(default)
    if math.isnan(val):
        val = float(default) if default is not None else float(low)
    return max(float(low), min(float(high), val))


def int_param(value, default=0, low=-100000, high=100000):
    try:
        val = int(float(value))
    except (TypeError, ValueError):
        val = int(default)
    return max(int(low), min(int(high), val))


def parse_color(value, default='#ffffff'):
    raw = str(value or default).strip()
    raw = COLOR_NAMES.get(raw.lower(), raw)
    if raw.startswith('#'):
        raw = raw[1:]
    if re.match(r'^[0-9a-fA-F]{3}$', raw):
        raw = ''.join(ch * 2 for ch in raw)
    if not re.match(r'^[0-9a-fA-F]{6}$', raw):
        raw = str(default or '#ffffff').lstrip('#')
        if not re.match(r'^[0-9a-fA-F]{6}$', raw):
            raw = 'ffffff'
    return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))


def find_font(size, bold=False):
    from PIL import ImageFont
    size = max(8, min(400, int(size or 24)))
    candidates = []
    if bold:
        candidates += [
            'C:/Windows/Fonts/arialbd.ttf',
            'C:/Windows/Fonts/segoeuib.ttf',
            'C:/Windows/Fonts/calibrib.ttf',
        ]
    candidates += [
        'C:/Windows/Fonts/arial.ttf',
        'C:/Windows/Fonts/segoeui.ttf',
        'C:/Windows/Fonts/calibri.ttf',
    ]
    for path in candidates:
        try:
            if os.path.exists(path):
                return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def timestamp():
    return datetime.now().strftime('%Y%m%d_%H%M%S')
