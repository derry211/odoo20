import io
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .media_common import (
    MediaProcessingError, clamp, find_font, int_param, parse_color,
    sanitize_name, stem, timestamp,
)

_logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 100 * 1024 * 1024
POLLINATIONS_URL = 'https://image.pollinations.ai/prompt/'
HF_KONTEXT_SPACE = 'black-forest-labs/FLUX.1-Kontext-Dev'
HF_COOLDOWN_SECONDS = 1800
LOCAL_SD_MODEL_DIR = os.environ.get('AI_CHAT_SD_MODEL_DIR') or os.path.join(
    os.path.expanduser('~'), '.cache', 'ai_chat_assistant', 'sd-turbo'
)
LOCAL_SD_STEPS = 4
LOCAL_SD_STRENGTH = 0.7
LOCAL_SD_MAX_DIM = 256
_GENERATIVE_LOCK = threading.Lock()
_hf_failure_until = 0.0

IMAGE_OPS = (
    'resize', 'crop', 'rotate', 'flip', 'grayscale', 'sepia', 'invert',
    'adjust', 'gamma', 'blur', 'sharpen', 'filter', 'border', 'rounded',
    'watermark', 'text', 'remove_background', 'replace_background',
    'convert', 'compress', 'generative_edit',
)


def open_image(raw, filename='image'):
    if not raw:
        raise MediaProcessingError('File gambar kosong.')
    if len(raw) > MAX_IMAGE_BYTES:
        raise MediaProcessingError('Ukuran gambar terlalu besar untuk diedit (maksimal 100 MB).')
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
        img = ImageOps.exif_transpose(img)
        return img
    except Exception as exc:
        raise MediaProcessingError(f'Gambar "{filename}" tidak dapat dibaca: {exc}')


def describe_image(raw, filename='image'):
    img = open_image(raw, filename)
    return {
        'width': img.width,
        'height': img.height,
        'format': (img.format or '').lower(),
        'mode': img.mode,
        'bytes': len(raw or b''),
    }


def _to_rgb(img, background='#ffffff'):
    if img.mode in ('RGB', 'L'):
        return img.convert('RGB')
    if img.mode == 'RGBA':
        bg = Image.new('RGB', img.size, parse_color(background))
        bg.paste(img, mask=img.getchannel('A'))
        return bg
    return img.convert('RGB')


def _gradient(size, color1, color2):
    width, height = size
    c1 = parse_color(color1, '#1e3a8a')
    c2 = parse_color(color2, '#7c3aed')
    grad = Image.new('RGB', (1, max(1, height)))
    px = grad.load()
    for y in range(max(1, height)):
        t = y / max(1, height - 1)
        px[0, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    return grad.resize((width, height))


def _cover_resize(img, target_w, target_h):
    img = img.convert('RGB')
    scale = max(target_w / img.width, target_h / img.height)
    new_w, new_h = max(target_w, round(img.width * scale)), max(target_h, round(img.height * scale))
    img = img.resize((new_w, new_h), Image.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return img.crop((left, top, left + target_w, top + target_h))


def _pollinations_raw(prompt, width, height, seed=None):
    prompt = str(prompt or '').strip()
    if not prompt:
        raise MediaProcessingError('Prompt gambar kosong.')
    width = int_param(width, 1024, 128, 2048)
    height = int_param(height, 1024, 128, 2048)
    params = {'width': width, 'height': height, 'nologo': 'true', 'model': 'flux'}
    if seed is not None and str(seed).strip() != '':
        params['seed'] = int_param(seed, 0, 0, 2147483647)
    url = POLLINATIONS_URL + urllib.parse.quote(prompt, safe='')
    last_error = ''
    headers = {'User-Agent': 'Odoo-AI-Chat-Assistant/1.2'}
    for attempt in range(2):
        try:
            response = requests.get(url, params=params, timeout=(10, 120), headers=headers)
            if response.status_code != 200:
                last_error = f'HTTP {response.status_code}'
            else:
                raw = response.content
                try:
                    check = Image.open(io.BytesIO(raw))
                    check.verify()
                    return raw, width, height
                except Exception:
                    last_error = 'respons bukan gambar valid'
        except requests.exceptions.Timeout:
            last_error = 'timeout'
        except requests.exceptions.RequestException as exc:
            last_error = str(exc)
        if attempt == 0:
            import time
            time.sleep(1.5)
    raise MediaProcessingError(
        f'Layanan gambar AI (Pollinations) gagal dihubungi ({last_error or "unknown"}). '
        'Periksa koneksi internet atau coba lagi beberapa saat.'
    )


def generate_image(prompt, width=1024, height=1024, seed=None, filename=None):
    raw, width, height = _pollinations_raw(prompt, width, height, seed=seed)
    try:
        img = Image.open(io.BytesIO(raw)).convert('RGB')
        width, height = img.size
        out = io.BytesIO()
        img.save(out, 'JPEG', quality=92, optimize=True)
        raw = out.getvalue()
    except Exception:
        pass
    name = sanitize_name(filename, f'gambar_ai_{timestamp()}.jpg')
    # Output generator selalu JPEG; paksa ekstensi agar cocok dengan mimetype.
    name = os.path.splitext(name)[0] + '.jpg'
    return {
        'data': raw,
        'name': name,
        'mimetype': 'image/jpeg',
        'category': 'image',
        'info': f'Gambar dibuat AI: {width}x{height}, {len(raw):,} bytes.',
    }


def _op_resize(img, op):
    if op.get('percent') not in (None, ''):
        pct = clamp(op.get('percent'), 1, 800, 100)
        size = (max(1, round(img.width * pct / 100)), max(1, round(img.height * pct / 100)))
        return img.resize(size, Image.LANCZOS)
    width = op.get('width')
    height = op.get('height')
    if width in (None, '') and height in (None, ''):
        raise MediaProcessingError('Operasi resize membutuhkan width, height, atau percent.')
    keep = str(op.get('keep_aspect', True)).lower() not in ('false', '0', 'no', 'tidak')
    if width not in (None, '') and height not in (None, ''):
        width = int_param(width, img.width, 1, 12000)
        height = int_param(height, img.height, 1, 12000)
        if keep:
            ratio = min(width / img.width, height / img.height)
            return img.resize((max(1, round(img.width * ratio)), max(1, round(img.height * ratio))), Image.LANCZOS)
        return img.resize((width, height), Image.LANCZOS)
    if width not in (None, ''):
        width = int_param(width, img.width, 1, 12000)
        height = max(1, round(img.height * width / img.width))
    else:
        height = int_param(height, img.height, 1, 12000)
        width = max(1, round(img.width * height / img.height))
    return img.resize((width, height), Image.LANCZOS)


def _op_crop(img, op):
    w, h = img.size
    if op.get('aspect_ratio'):
        raw = str(op.get('aspect_ratio')).lower().replace('x', ':').replace('/', ':')
        parts = raw.split(':')
        try:
            ratio = float(parts[0]) / float(parts[1])
            if ratio <= 0:
                raise ValueError
        except Exception:
            raise MediaProcessingError('aspect_ratio harus berbentuk seperti "1:1", "4:3", atau "16:9".')
        if w / h > ratio:
            nw, nh = round(h * ratio), h
        else:
            nw, nh = w, round(w / ratio)
        x, y = (w - nw) // 2, (h - nh) // 2
        return img.crop((x, y, x + nw, y + nh))
    unit = str(op.get('unit') or 'percent').lower()
    if unit in ('pixel', 'px', 'pixels'):
        x = int_param(op.get('x', 0), 0, 0, w - 1)
        y = int_param(op.get('y', 0), 0, 0, h - 1)
        cw = int_param(op.get('width', w - x), w - x, 1, w - x)
        ch = int_param(op.get('height', h - y), h - y, 1, h - y)
        return img.crop((x, y, x + cw, y + ch))
    if op.get('width') not in (None, '') or op.get('height') not in (None, ''):
        wp = clamp(op.get('width', 100), 1, 100, 100)
        hp = clamp(op.get('height', 100), 1, 100, 100)
        xp = clamp(op.get('x', 0), 0, 100 - wp, 0)
        yp = clamp(op.get('y', 0), 0, 100 - hp, 0)
        x, y = round(w * xp / 100), round(h * yp / 100)
        cw, ch = max(1, round(w * wp / 100)), max(1, round(h * hp / 100))
        return img.crop((x, y, min(w, x + cw), min(h, y + ch)))
    left = clamp(op.get('left', 0), 0, 49, 0)
    top = clamp(op.get('top', 0), 0, 49, 0)
    right = clamp(op.get('right', 0), 0, 49, 0)
    bottom = clamp(op.get('bottom', 0), 0, 49, 0)
    x1, y1 = round(w * left / 100), round(h * top / 100)
    x2 = max(x1 + 1, round(w * (100 - right) / 100))
    y2 = max(y1 + 1, round(h * (100 - bottom) / 100))
    return img.crop((x1, y1, min(w, x2), min(h, y2)))


def _op_rotate(img, op):
    deg = clamp(op.get('degrees', op.get('angle', 90)), -360, 360, 90)
    if deg == 0:
        return img
    if img.mode == 'RGBA':
        return img.rotate(-deg, resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
    if img.mode == 'P':
        img = img.convert('RGBA')
        return img.rotate(-deg, resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
    return img.rotate(-deg, resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255))


def _op_filter(img, op):
    name = str(op.get('preset') or op.get('filter') or op.get('name') or '').strip().lower()
    if not name:
        raise MediaProcessingError('Operasi filter membutuhkan preset.')
    if name in ('grayscale', 'greyscale', 'bw', 'noir'):
        result = ImageOps.grayscale(_to_rgb(img)).convert('RGB')
        return ImageEnhance.Contrast(result).enhance(1.25) if name == 'noir' else result
    if name == 'sepia':
        gray = ImageOps.grayscale(_to_rgb(img))
        rgb = Image.merge('RGB', (gray, gray, gray))
        return Image.blend(rgb, Image.new('RGB', img.size, (112, 66, 20)), 0.35)
    if name == 'vintage':
        rgb = _to_rgb(img)
        rgb = ImageEnhance.Contrast(rgb).enhance(0.9)
        rgb = ImageEnhance.Color(rgb).enhance(0.8)
        rgb = Image.blend(rgb, Image.new('RGB', rgb.size, (120, 80, 30)), 0.14)
        return ImageEnhance.Brightness(rgb).enhance(0.98)
    if name == 'warm':
        rgb = _to_rgb(img)
        return Image.blend(rgb, Image.new('RGB', rgb.size, (255, 140, 40)), 0.1)
    if name == 'cool':
        rgb = _to_rgb(img)
        return Image.blend(rgb, Image.new('RGB', rgb.size, (50, 140, 255)), 0.1)
    if name == 'dramatic':
        rgb = ImageEnhance.Contrast(_to_rgb(img)).enhance(1.35)
        rgb = ImageEnhance.Color(rgb).enhance(1.15)
        return ImageEnhance.Sharpness(rgb).enhance(1.35)
    if name == 'bright':
        rgb = ImageEnhance.Brightness(_to_rgb(img)).enhance(1.15)
        return ImageEnhance.Contrast(rgb).enhance(1.05)
    if name == 'soft':
        rgb = ImageEnhance.Brightness(_to_rgb(img)).enhance(1.03)
        rgb = rgb.filter(ImageFilter.GaussianBlur(radius=1.2))
        return Image.blend(rgb, Image.new('RGB', rgb.size, (255, 235, 220)), 0.06)
    if name == 'fade':
        rgb = ImageEnhance.Contrast(_to_rgb(img)).enhance(0.82)
        return Image.blend(rgb, Image.new('RGB', rgb.size, (245, 240, 230)), 0.12)
    if name == 'vivid':
        rgb = ImageEnhance.Color(_to_rgb(img)).enhance(1.4)
        return ImageEnhance.Contrast(rgb).enhance(1.12)
    if name in ('sharpen', 'sharp'):
        return ImageEnhance.Sharpness(_to_rgb(img)).enhance(2.0)
    raise MediaProcessingError(
        f'Filter "{name}" tidak dikenal. Pilihan: grayscale/bw, noir, sepia, vintage, '
        'warm, cool, dramatic, bright, soft, fade, vivid, sharpen.'
    )


def _op_adjust(img, op):
    result = img
    mapping = (
        ('brightness', ImageEnhance.Brightness),
        ('contrast', ImageEnhance.Contrast),
        ('color', ImageEnhance.Color),
        ('saturation', ImageEnhance.Color),
        ('sharpness', ImageEnhance.Sharpness),
    )
    touched = False
    for key, enhancer in mapping:
        val = op.get(key)
        if val in (None, ''):
            continue
        factor = clamp(val, 0, 5, 1.0)
        result = enhancer(result).enhance(factor)
        touched = True
    if not touched:
        raise MediaProcessingError('Operasi adjust membutuhkan brightness, contrast, saturation/color, atau sharpness.')
    return result


def _op_gamma(img, op):
    value = clamp(op.get('gamma', op.get('value', 1.0)), 0.1, 5.0, 1.0)
    lut = [min(255, max(0, round(((i / 255) ** (1.0 / value)) * 255))) for i in range(256)]
    if img.mode == 'RGBA':
        bands = img.split()
        bands = [bands[0].point(lut), bands[1].point(lut), bands[2].point(lut), bands[3]]
        return Image.merge('RGBA', bands)
    if img.mode == 'L':
        return img.point(lut)
    rgb = img.convert('RGB')
    return Image.merge('RGB', [rgb.getchannel(ch).point(lut) for ch in 'RGB'])


def _draw_text_overlay(img, op):
    text = str(op.get('text') or op.get('content') or '').strip()
    if not text:
        raise MediaProcessingError('Operasi teks/watermark membutuhkan teks.')
    base = img.convert('RGBA')
    w, h = base.size
    font_size = int_param(op.get('font_size', op.get('size')), max(16, round(min(w, h) * 0.045)), 8, 400)
    bold = str(op.get('bold', False)).lower() in ('true', '1', 'yes')
    font = find_font(font_size, bold=bold)
    opacity = clamp(op.get('opacity', 0.75), 0, 1, 0.75)
    margin = int_param(op.get('margin'), max(12, round(min(w, h) * 0.035)), 0, 5000)
    stroke = int_param(op.get('stroke'), 0, 0, 30)
    layer = Image.new('RGBA', base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    spacing = max(2, round(font_size * 0.25))
    bbox = draw.multiline_textbbox((0, 0), text, font=font, spacing=spacing, align=str(op.get('align') or 'center'))
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    position = str(op.get('position') or 'bottom-right').lower()
    positions = {
        'top-left': (margin, margin),
        'top-center': ((w - tw) / 2, margin),
        'top-right': (w - tw - margin, margin),
        'center': ((w - tw) / 2, (h - th) / 2),
        'bottom-left': (margin, h - th - margin),
        'bottom-center': ((w - tw) / 2, h - th - margin),
        'bottom-right': (w - tw - margin, h - th - margin),
    }
    x, y = positions.get(position, positions['bottom-right'])
    if op.get('x') not in (None, '') and op.get('y') not in (None, ''):
        xv = str(op.get('unit') or 'percent').lower()
        x_raw, y_raw = op.get('x'), op.get('y')
        if xv in ('pixel', 'px'):
            x, y = float(x_raw), float(y_raw)
        else:
            x, y = w * float(x_raw) / 100.0, h * float(y_raw) / 100.0
    if op.get('angle') not in (None, '') and clamp(op.get('angle'), -180, 180, 0) != 0:
        layer_txt = Image.new('RGBA', base.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer_txt).multiline_text(
            (x, y), text, font=font, fill=(*parse_color(op.get('color'), '#ffffff'), round(opacity * 255)),
            spacing=spacing, align='left', stroke_width=stroke,
            stroke_fill=(*parse_color(op.get('stroke_color'), '#000000'), round(opacity * 255)),
        )
        layer = layer_txt.rotate(clamp(op.get('angle'), -180, 180, 0), resample=Image.BICUBIC, center=(x, y))
        return Image.alpha_composite(base, layer)
    draw.multiline_text(
        (x, y), text, font=font, fill=(*parse_color(op.get('color'), '#ffffff'), round(opacity * 255)),
        spacing=spacing, align='left', stroke_width=stroke,
        stroke_fill=(*parse_color(op.get('stroke_color'), '#000000'), round(opacity * 255)),
    )
    return Image.alpha_composite(base, layer)


def remove_background_image(img, model=None):
    if img.mode != 'RGBA' and img.mode != 'RGB':
        img = img.convert('RGBA')
    elif img.mode == 'RGB':
        img = img.convert('RGBA')
    try:
        from rembg import new_session, remove as rembg_remove
    except Exception as exc:
        raise MediaProcessingError(f'Paket rembg belum tersedia: {exc}')
    try:
        session = new_session(model) if model else None
        out = rembg_remove(img, session=session) if session is not None else rembg_remove(img)
        if isinstance(out, (bytes, bytearray)):
            out = Image.open(io.BytesIO(out))
        if not isinstance(out, Image.Image):
            raise RuntimeError('rembg tidak mengembalikan gambar')
        return out.convert('RGBA')
    except MediaProcessingError:
        raise
    except Exception as exc:
        raise MediaProcessingError(f'Gagal menghapus background: {exc}')


def _replace_background(img, op):
    width, height = img.size
    cutout = remove_background_image(img, model=op.get('model'))
    prompt = str(op.get('prompt') or '').strip()
    if prompt:
        raw, _gw, _gh = _pollinations_raw(prompt, width, height, seed=op.get('seed'))
        bg = Image.open(io.BytesIO(raw)).convert('RGB')
        bg = _cover_resize(bg, width, height)
    elif op.get('color1') or op.get('color2'):
        bg = _gradient((width, height), op.get('color1', '#1e3a8a'), op.get('color2', '#7c3aed'))
    else:
        bg = Image.new('RGB', (width, height), parse_color(op.get('color'), '#ffffff'))
    result = Image.alpha_composite(bg.convert('RGBA'), cutout)
    return result


def _apply_op(img, op):
    if not isinstance(op, dict):
        raise MediaProcessingError('Setiap operasi edit harus berupa objek.')
    name = str(op.get('type') or op.get('op') or op.get('operation') or '').strip().lower()
    if name not in IMAGE_OPS:
        raise MediaProcessingError(
            f'Operasi gambar "{name}" tidak dikenal. Operasi tersedia: {", ".join(IMAGE_OPS)}.'
        )
    if name == 'resize':
        return _op_resize(img, op)
    if name == 'crop':
        return _op_crop(img, op)
    if name == 'rotate':
        return _op_rotate(img, op)
    if name == 'rotate_clockwise':
        return _op_rotate(img, {'degrees': op.get('degrees', 90)})
    if name == 'flip':
        direction = str(op.get('direction') or 'horizontal').lower()
        if direction in ('vertical', 'v', 'top-bottom', 'top_bottom'):
            return img.transpose(Image.FLIP_TOP_BOTTOM)
        return img.transpose(Image.FLIP_LEFT_RIGHT)
    if name in ('grayscale', 'sepia', 'invert'):
        return _op_filter(img, {'preset': name}) if name != 'invert' else ImageOps.invert(_to_rgb(img))
    if name == 'adjust':
        return _op_adjust(img, op)
    if name == 'gamma':
        return _op_gamma(img, op)
    if name == 'blur':
        radius = clamp(op.get('radius', op.get('sigma', 2)), 0, 60, 2)
        if radius <= 0:
            return img
        if img.mode == 'RGBA':
            bands = img.split()
            rgb = Image.merge('RGB', bands[:3]).filter(ImageFilter.GaussianBlur(radius=radius))
            r, g, b = rgb.split()
            return Image.merge('RGBA', (r, g, b, bands[3]))
        return img.filter(ImageFilter.GaussianBlur(radius=radius))
    if name == 'sharpen':
        factor = clamp(op.get('amount', op.get('factor', 1.5)), 0, 10, 1.5)
        return ImageEnhance.Sharpness(img).enhance(factor)
    if name == 'filter':
        return _op_filter(img, op)
    if name == 'border':
        width = int_param(op.get('width', 20), 20, 0, 500)
        if width <= 0:
            return img
        color = parse_color(op.get('color'), '#ffffff')
        fill = (*color, 255) if img.mode == 'RGBA' else color
        return ImageOps.expand(img, border=width, fill=fill)
    if name == 'rounded':
        radius = int_param(op.get('radius', 24), 24, 0, 500)
        if radius <= 0:
            return img
        base = img.convert('RGBA')
        mask = Image.new('L', base.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, base.width - 1, base.height - 1), radius=min(radius, base.width // 2, base.height // 2), fill=255)
        alpha = base.getchannel('A')
        from PIL import ImageChops
        alpha = ImageChops.multiply(alpha, mask)
        base.putalpha(alpha)
        return base
    if name in ('watermark', 'text'):
        return _draw_text_overlay(img, op)
    if name == 'remove_background':
        return remove_background_image(img, model=op.get('model'))
    if name == 'replace_background':
        return _replace_background(img, op)
    if name == 'convert' or name == 'compress':
        return img
    raise MediaProcessingError(f'Operasi gambar "{name}" belum didukung.')


def _encode_image(img, fmt, quality=92, background='#ffffff'):
    fmt = fmt.lower()
    if fmt in ('jpg', 'jpeg'):
        out = io.BytesIO()
        _to_rgb(img, background).save(out, 'JPEG', quality=quality, optimize=True)
        return out.getvalue()
    if fmt == 'webp':
        out = io.BytesIO()
        img.save(out, 'WEBP', quality=quality, method=4)
        return out.getvalue()
    out = io.BytesIO()
    img.save(out, 'PNG', optimize=True)
    return out.getvalue()


def _generative_prompt(op):
    if not isinstance(op, dict):
        raise MediaProcessingError('Operasi edit AI generatif tidak valid.')
    for key in ('prompt', 'instruction', 'text', 'description'):
        value = op.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()[:1200]
    raise MediaProcessingError('Operasi generative_edit membutuhkan prompt/instruction.')


def _find_result_file(value):
    if isinstance(value, str):
        if os.path.isfile(value):
            return value
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _find_result_file(item)
            if found:
                return found
    if isinstance(value, dict):
        for key in ('path', 'name', 'image', 'url', 'data'):
            if key in value:
                found = _find_result_file(value.get(key))
                if found:
                    return found
        for item in value.values():
            found = _find_result_file(item)
            if found:
                return found
    return None


def _hf_kontext_edit(raw, filename, prompt, seed=42, steps=20, guidance=2.5):
    from gradio_client import Client, handle_file
    ext = os.path.splitext(str(filename or ''))[1].lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        ext = '.png'
    with tempfile.TemporaryDirectory(prefix='ai_chat_hf_') as tmp:
        src = os.path.join(tmp, 'input' + ext)
        with open(src, 'wb') as fh:
            fh.write(raw)
        client = Client(HF_KONTEXT_SPACE, verbose=False, httpx_kwargs={'timeout': 180})
        try:
            result = client.predict(
                input_image=handle_file(src),
                prompt=prompt,
                seed=int(seed),
                randomize_seed=False,
                guidance_scale=float(guidance),
                steps=int(steps),
                api_name='/infer',
            )
        finally:
            try:
                client.close()
            except Exception:
                pass
        out_path = _find_result_file(result)
        if not out_path:
            raise MediaProcessingError('Layanan edit AI tidak mengembalikan file gambar.')
        with open(out_path, 'rb') as fh:
            out_raw = fh.read()
        return _to_rgb(open_image(out_raw, 'hasil_kontext.png'))


def _local_sd_edit(raw, filename, prompt, seed=42):
    worker = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'media_ai_worker.py')
    model_dir = LOCAL_SD_MODEL_DIR
    if not os.path.isfile(os.path.join(model_dir, 'model_index.json')):
        raise MediaProcessingError('Model edit AI lokal belum tersedia.')
    env = os.environ.copy()
    env.setdefault('USE_HUB_KERNELS', '0')
    env.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')
    env.setdefault('TOKENIZERS_PARALLELISM', 'false')
    env['PYTHONIOENCODING'] = 'utf-8'
    with tempfile.TemporaryDirectory(prefix='ai_chat_sd_') as tmp:
        inp = os.path.join(tmp, 'input.png')
        outp = os.path.join(tmp, 'output.png')
        with open(inp, 'wb') as fh:
            fh.write(raw)
        cmd = [
            sys.executable, worker, '--input', inp, '--output', outp,
            '--prompt', prompt, '--model-dir', model_dir,
            '--steps', str(LOCAL_SD_STEPS), '--strength', str(LOCAL_SD_STRENGTH),
            '--seed', str(int(seed)), '--max-dim', str(LOCAL_SD_MAX_DIM),
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=300, env=env,
                cwd=os.path.dirname(worker), encoding='utf-8', errors='replace',
            )
        except subprocess.TimeoutExpired as exc:
            raise MediaProcessingError('Model edit AI lokal melebihi batas waktu 5 menit.') from exc
        if proc.returncode != 0 or not os.path.isfile(outp):
            tail = (proc.stderr or proc.stdout or '').strip().splitlines()[-4:]
            detail = ' | '.join(tail)[-500:] or 'proses model lokal gagal'
            raise MediaProcessingError(detail)
        with open(outp, 'rb') as fh:
            out_raw = fh.read()
        return _to_rgb(open_image(out_raw, 'hasil_lokal.png'))


def _generative_edit_pil(img, prompt, filename='image.png', seed=42, steps=None, strength=None, guidance=None):
    global _hf_failure_until
    raw_buf = io.BytesIO()
    img.convert('RGB').save(raw_buf, 'PNG')
    raw = raw_buf.getvalue()
    seed = int_param(seed, 42, 0, 2147483647)
    hf_steps = max(4, min(30, int(steps))) if steps not in (None, '') else 20
    hf_guidance = max(0.5, min(10.0, float(guidance))) if guidance not in (None, '') else 2.5
    hf_prompt = f'{prompt}. Preserve the original subject identity, pose and composition unless the instruction requires changing them.'
    local_prompt = f'{prompt}, high quality, detailed, sharp focus, coherent'
    with _GENERATIVE_LOCK:
        hf_error = ''
        if time.time() >= _hf_failure_until:
            try:
                edited = _hf_kontext_edit(raw, filename, hf_prompt, seed=seed, steps=hf_steps, guidance=hf_guidance)
                return edited, 'FLUX.1 Kontext (Hugging Face)'
            except Exception as exc:
                hf_error = str(exc)
                low = hf_error.lower()
                if any(key in low for key in ('quota', 'zerogpu', 'exceeded', 'rate limit', 'too many requests')):
                    _hf_failure_until = time.time() + HF_COOLDOWN_SECONDS
                _logger.warning('AI Chat Kontext edit failed, falling back to local model: %s', hf_error)
        try:
            edited = _local_sd_edit(raw, filename, local_prompt, seed=seed)
            return edited, 'SD-Turbo lokal'
        except Exception as exc:
            api_msg = 'layanan AI eksternal sedang tidak tersedia' if not hf_error else f'layanan AI eksternal gagal ({hf_error[:160]})'
            raise MediaProcessingError(f'Edit AI generatif gagal: {api_msg}; model lokal juga gagal ({exc})') from exc


def generative_edit_image(raw, filename='image.png', prompt='', output_format=None, quality=None, seed=42, steps=None, strength=None, guidance=None):
    text = str(prompt or '').strip()
    if not text:
        raise MediaProcessingError('Prompt edit AI wajib diisi.')
    img = open_image(raw, filename)
    edited, engine = _generative_edit_pil(
        img, text, filename=filename, seed=seed, steps=steps, strength=strength, guidance=guidance,
    )
    fmt = str(output_format or '').strip().lower().lstrip('.')
    fmt_aliases = {'jpeg': 'jpg', 'jpe': 'jpg'}
    fmt = fmt_aliases.get(fmt, fmt)
    if fmt not in ('jpg', 'png', 'webp'):
        orig = os.path.splitext(str(filename or ''))[1].lower().lstrip('.')
        fmt = fmt_aliases.get(orig, orig)
    if fmt not in ('jpg', 'png', 'webp'):
        fmt = 'png'
    out_quality = int_param(quality, 92, 1, 100)
    data = _encode_image(edited, fmt, quality=out_quality)
    ext = 'jpg' if fmt == 'jpg' else fmt
    name = f'{stem(filename, "gambar_ai")}_{timestamp()}.{ext}'
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}[fmt]
    return {
        'data': data,
        'name': name,
        'mimetype': mime,
        'category': 'image',
        'info': f'Gambar diedit dengan AI generatif ({engine}): {edited.width}x{edited.height}, format {ext.upper()}, {len(data):,} bytes.',
    }


def edit_image(raw, filename='image.png', operations=None, output_format=None, quality=None):
    img = open_image(raw, filename)
    ops = operations or []
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        raise MediaProcessingError('Minimal satu operasi edit gambar harus diberikan.')
    if len(ops) > 25:
        raise MediaProcessingError('Terlalu banyak operasi edit (maksimal 25).')
    requested_fmt = str(output_format or '').strip().lower().lstrip('.')
    fmt_aliases = {'jpeg': 'jpg', 'jpe': 'jpg'}
    requested_fmt = fmt_aliases.get(requested_fmt, requested_fmt)
    out_quality = int_param(quality, 92, 1, 100)
    has_alpha_op = str(img.mode).upper() == 'RGBA'
    generative_engine = ''
    for op in ops:
        if not isinstance(op, dict):
            raise MediaProcessingError('Operasi edit gambar tidak valid.')
        name = str(op.get('type') or op.get('op') or op.get('operation') or '').lower()
        if name in ('generative_edit', 'ai_edit'):
            prompt = _generative_prompt(op)
            edited, engine = _generative_edit_pil(
                img, prompt, filename=filename, seed=op.get('seed', 42),
                steps=op.get('steps'), strength=op.get('strength'), guidance=op.get('guidance'),
            )
            img = edited
            has_alpha_op = False
            generative_engine = engine
            continue
        img = _apply_op(img, op)
        if name in ('remove_background', 'rounded', 'replace_background'):
            has_alpha_op = name == 'remove_background'
        if name == 'convert' and op.get('format'):
            requested_fmt = fmt_aliases.get(str(op.get('format')).lower().lstrip('.'), str(op.get('format')).lower().lstrip('.'))
        if name == 'compress':
            if op.get('quality') not in (None, ''):
                out_quality = int_param(op.get('quality'), out_quality, 1, 100)
            if op.get('format'):
                requested_fmt = fmt_aliases.get(str(op.get('format')).lower().lstrip('.'), str(op.get('format')).lower().lstrip('.'))
            if op.get('max_width') or op.get('max_dimension'):
                max_dim = int_param(op.get('max_dimension', op.get('max_width')), max(img.size), 16, 12000)
                if max(img.size) > max_dim:
                    ratio = max_dim / max(img.size)
                    img = img.resize((max(1, round(img.width * ratio)), max(1, round(img.height * ratio))), Image.LANCZOS)
    original_fmt = fmt_aliases.get(os.path.splitext(str(filename or ''))[1].lower().lstrip('.'), os.path.splitext(str(filename or ''))[1].lower().lstrip('.'))
    if requested_fmt not in ('jpg', 'png', 'webp'):
        requested_fmt = original_fmt if original_fmt in ('jpg', 'png', 'webp') else 'png'
    if requested_fmt == 'jpg':
        if img.mode not in ('RGB', 'L'):
            img = _to_rgb(img)
    elif requested_fmt == 'webp' and img.mode not in ('RGB', 'RGBA'):
        img = img.convert('RGBA' if str(img.mode).upper() == 'RGBA' else 'RGB')
    data = _encode_image(img, requested_fmt, quality=out_quality)
    ext = 'jpg' if requested_fmt == 'jpg' else requested_fmt
    name = f'{stem(filename, "gambar_edit")}_{timestamp()}.{ext}'
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}[requested_fmt]
    return {
        'data': data,
        'name': name,
        'mimetype': mime,
        'category': 'image',
        'info': f'Gambar diedit dengan Pillow: {img.width}x{img.height}, format {ext.upper()}, {len(data):,} bytes.'
                + (f' AI generatif: {generative_engine}.' if generative_engine else ''),
    }
