import io
import math
import os
import re
import shutil
import subprocess
import tempfile

from .media_common import (
    MediaProcessingError, clamp, int_param, parse_color, sanitize_name,
    stem, timestamp,
)

MAX_VIDEO_BYTES = 500 * 1024 * 1024
MAX_OPERATIONS = 25

VIDEO_OPS = (
    'trim', 'crop', 'resize', 'rotate', 'flip', 'grayscale', 'sepia',
    'adjust', 'gamma', 'blur', 'sharpen', 'filter', 'watermark', 'text',
    'speed', 'mute', 'volume', 'fade', 'extract_frame', 'extract_audio',
    'compress', 'reverse', 'to_gif', 'convert',
)

MIME_BY_EXT = {
    'mp4': 'video/mp4', 'm4v': 'video/mp4', 'mov': 'video/quicktime',
    'webm': 'video/webm', 'mkv': 'video/x-matroska', 'avi': 'video/x-msvideo',
    'mpg': 'video/mpeg', 'mpeg': 'video/mpeg', 'wmv': 'video/x-ms-wmv',
    'flv': 'video/x-flv', '3gp': 'video/3gpp', 'ts': 'video/mp2t',
    'gif': 'image/gif', 'mp3': 'audio/mpeg',
}


def _ffmpeg_exe():
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    exe = shutil.which('ffmpeg')
    if exe:
        return exe
    raise MediaProcessingError(
        'FFmpeg tidak ditemukan. Pasang paket Python imageio-ffmpeg: pip install imageio-ffmpeg'
    )


def _run_ffmpeg(args, cwd, timeout=300):
    exe = _ffmpeg_exe()
    cmd = [exe, '-hide_banner', '-loglevel', 'error', '-y'] + args
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise MediaProcessingError('Proses edit video melebihi batas waktu (terlalu lama atau file terlalu besar).')
    except Exception as exc:
        raise MediaProcessingError(f'Gagal menjalankan FFmpeg: {exc}')
    if proc.returncode != 0:
        err = (proc.stderr or b'').decode('utf-8', errors='replace').strip()
        err = ' | '.join(line.strip() for line in err.splitlines()[-4:])[:700]
        raise MediaProcessingError(f'FFmpeg gagal memproses video: {err or "unknown error"}')
    return proc


def _input_ext(filename, mimetype=''):
    ext = os.path.splitext(str(filename or ''))[1].lower().lstrip('.')
    if ext in ('mp4', 'm4v', 'mov', 'webm', 'mkv', 'avi', 'mpg', 'mpeg', 'wmv', 'flv', '3gp', 'ts'):
        return ext
    mime_map = {
        'video/mp4': 'mp4', 'video/quicktime': 'mov', 'video/webm': 'webm',
        'video/x-matroska': 'mkv', 'video/x-msvideo': 'avi', 'video/mpeg': 'mpg',
        'video/x-ms-wmv': 'wmv', 'video/x-flv': 'flv', 'video/3gpp': '3gp',
    }
    return mime_map.get(str(mimetype or '').lower(), 'mp4')


def _probe_file(path):
    exe = _ffmpeg_exe()
    try:
        proc = subprocess.run(
            [exe, '-hide_banner', '-i', path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
    except Exception as exc:
        raise MediaProcessingError(f'Gagal membaca metadata video: {exc}')
    info = (proc.stderr or b'').decode('utf-8', errors='replace')
    duration = 0.0
    m = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', info)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    width = height = 0
    fps = 0.0
    codec = ''
    video_line = ''
    for line in info.splitlines():
        if 'Video:' in line and not video_line:
            video_line = line
            cm = re.search(r'Video:\s*([A-Za-z0-9_\-]+)', line)
            if cm:
                codec = cm.group(1)
            sm = re.search(r'(\d{2,5})x(\d{2,5})', line)
            if sm:
                width, height = int(sm.group(1)), int(sm.group(2))
            fm = re.search(r'(\d+(?:\.\d+)?)\s*fps', line)
            if fm:
                fps = float(fm.group(1))
    has_audio = bool(re.search(r'Stream #.*Audio:', info))
    if not video_line and not has_audio:
        raise MediaProcessingError('File bukan video yang valid atau codec tidak didukung.')
    return {
        'duration': round(duration, 3),
        'width': width,
        'height': height,
        'fps': round(fps, 2),
        'video_codec': codec,
        'has_audio': has_audio,
        'bytes': os.path.getsize(path) if os.path.exists(path) else 0,
    }


def describe_video(raw, filename='video.mp4', mimetype=''):
    if not raw:
        raise MediaProcessingError('File video kosong.')
    if len(raw) > MAX_VIDEO_BYTES:
        raise MediaProcessingError('Ukuran video terlalu besar untuk diedit (maksimal 500 MB).')
    ext = _input_ext(filename, mimetype)
    with tempfile.TemporaryDirectory(prefix='odoo_ai_vprobe_') as tmp:
        path = os.path.join(tmp, 'input.' + ext)
        with open(path, 'wb') as fh:
            fh.write(raw)
        meta = _probe_file(path)
    meta['bytes'] = len(raw)
    return meta


def _normalize_output_format(value):
    fmt = str(value or '').strip().lower().lstrip('.')
    aliases = {'mpeg4': 'mp4', 'm4v': 'mp4', 'quicktime': 'mov', 'matroska': 'mkv', 'avi': 'mp4'}
    return aliases.get(fmt, fmt)


def _video_filter_preset(name):
    presets = {
        'grayscale': 'hue=s=0',
        'greyscale': 'hue=s=0',
        'bw': 'hue=s=0',
        'noir': 'hue=s=0,eq=contrast=1.3',
        'sepia': 'colorchannelmixer=rr=.393:rg=.769:rb=.189:gr=.349:gg=.686:gb=.168:br=.272:bg=.534:bb=.131',
        'vintage': 'curves=preset=vintage',
        'warm': 'colorbalance=rs=.1:gs=.03:bs=-.08,eq=saturation=1.08',
        'cool': 'colorbalance=rs=-.08:gs=.02:bs=.1',
        'dramatic': 'eq=contrast=1.32:saturation=1.12',
        'bright': 'eq=brightness=0.08:contrast=1.04',
        'soft': 'gblur=sigma=1.2',
        'fade': 'eq=contrast=0.82:brightness=0.04',
        'vivid': 'eq=saturation=1.45:contrast=1.1',
        'sharpen': 'unsharp=5:5:1.5:5:5:0.0',
    }
    return presets.get(name)


def _font_file():
    for path in (
        'C:/Windows/Fonts/arial.ttf',
        'C:/Windows/Fonts/segoeui.ttf',
        'C:/Windows/Fonts/calibri.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf',
    ):
        if os.path.exists(path):
            return path
    return ''


def _drawtext_filter(op, tmp, meta, counter):
    text = str(op.get('text') or op.get('content') or '').strip()
    if not text:
        raise MediaProcessingError('Operasi teks/watermark video membutuhkan teks.')
    text_name = f'overlay_{counter}.txt'
    with open(os.path.join(tmp, text_name), 'w', encoding='utf-8') as fh:
        fh.write(text)
    font_src = _font_file()
    font_ref = ''
    if font_src:
        shutil.copyfile(font_src, os.path.join(tmp, 'font.ttf'))
        font_ref = 'fontfile=font.ttf:'
    w = meta.get('width') or 1280
    h = meta.get('height') or 720
    font_size = int_param(op.get('font_size', op.get('size')), max(20, round(min(w, h) * 0.045)), 8, 400)
    margin = int_param(op.get('margin'), max(12, round(min(w, h) * 0.035)), 0, 3000)
    opacity = clamp(op.get('opacity', 0.75), 0, 1, 0.75)
    color = parse_color(op.get('color'), '#ffffff')
    color_hex = '0x%02x%02x%02x@%.2f' % (color[0], color[1], color[2], opacity)
    stroke = int_param(op.get('stroke'), 0, 0, 30)
    position = str(op.get('position') or 'bottom-right').lower()
    pos_map = {
        'top-left': f'{margin},{margin}',
        'top-center': f'(w-tw)/2,{margin}',
        'top-right': f'w-tw-{margin},{margin}',
        'center': 'w/2-tw/2,h/2-th/2',
        'bottom-left': f'{margin},h-th-{margin}',
        'bottom-center': f'(w-tw)/2,h-th-{margin}',
        'bottom-right': f'w-tw-{margin},h-th-{margin}',
    }
    x_expr, y_expr = pos_map.get(position, pos_map['bottom-right']).split(',', 1)
    if op.get('x') not in (None, '') and op.get('y') not in (None, ''):
        x_val, y_val = op.get('x'), op.get('y')
        if str(op.get('unit') or 'percent').lower() in ('pixel', 'px'):
            x_expr, y_expr = str(float(x_val)), str(float(y_val))
        else:
            x_expr, y_expr = f'w*{float(x_val) / 100.0:.6f}', f'h*{float(y_val) / 100.0:.6f}'
    return (
        f"drawtext={font_ref}textfile={text_name}:fontsize={font_size}:fontcolor={color_hex}"
        f":x={x_expr}:y={y_expr}:borderw={stroke}:bordercolor=black@0.65"
    )


def _atempo_chain(factor):
    parts = []
    remaining = float(factor)
    while remaining > 2.0:
        parts.append('atempo=2.0')
        remaining /= 2.0
    while remaining < 0.5:
        parts.append('atempo=0.5')
        remaining /= 0.5
    parts.append(f'atempo={remaining:.5f}')
    return parts


def _extract_frame(raw, filename, ops, tmp, input_ext):
    op = next((x for x in ops if str(x.get('type') or x.get('op') or x.get('operation') or '').lower() == 'extract_frame'), {})
    in_path = os.path.join(tmp, 'input.' + input_ext)
    meta = _probe_file(in_path)
    ts = clamp(op.get('timestamp', op.get('time', 0)), 0, max(0.0, meta['duration'] - 0.02), 0)
    fmt = 'png' if str(op.get('format') or '').lower() == 'png' else 'jpg'
    out_path = os.path.join(tmp, 'frame.' + fmt)
    _run_ffmpeg(['-ss', f'{ts:.3f}', '-i', in_path, '-frames:v', '1', '-q:v', '2', out_path], cwd=tmp, timeout=120)
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise MediaProcessingError('Gagal mengambil frame pada waktu tersebut.')
    data = open(out_path, 'rb').read()
    return {
        'data': data,
        'name': f'{stem(filename, "video")}_frame_{int(round(ts * 1000))}.{fmt}',
        'mimetype': 'image/png' if fmt == 'png' else 'image/jpeg',
        'category': 'image',
        'info': f'Frame video diambil pada {ts:.2f} detik ({meta["width"]}x{meta["height"]}).',
    }


def _extract_audio(raw, filename, ops, tmp, input_ext):
    in_path = os.path.join(tmp, 'input.' + input_ext)
    meta = _probe_file(in_path)
    if not meta['has_audio']:
        raise MediaProcessingError('Video ini tidak memiliki trek audio.')
    af = []
    duration = meta['duration']
    start = 0.0
    end = duration
    for op in ops:
        kind = str(op.get('type') or op.get('op') or op.get('operation') or '').lower()
        if kind == 'trim':
            start = max(start, clamp(op.get('start', 0), 0, max(0, duration), 0))
            if op.get('end') not in (None, ''):
                end = min(duration, clamp(op.get('end'), 0, duration, duration))
            elif op.get('duration') not in (None, ''):
                end = min(duration, start + clamp(op.get('duration'), 0.05, duration, duration))
        elif kind == 'speed':
            factor = clamp(op.get('factor', op.get('speed', 1.0)), 0.25, 4.0, 1.0)
            af.extend(_atempo_chain(factor))
        elif kind == 'volume':
            af.append(f'volume={clamp(op.get("factor", op.get("level", 1.0)), 0, 5, 1.0):.3f}')
    args = []
    if start > 0:
        args += ['-ss', f'{start:.3f}']
    args += ['-i', in_path]
    if end < duration:
        args += ['-t', f'{max(0.05, end - start):.3f}']
    if af:
        args += ['-af', ','.join(af)]
    out_path = os.path.join(tmp, 'audio.mp3')
    args += ['-vn', '-c:a', 'libmp3lame', '-q:a', '2', out_path]
    _run_ffmpeg(args, cwd=tmp, timeout=180)
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise MediaProcessingError('Gagal mengekstrak audio dari video.')
    data = open(out_path, 'rb').read()
    return {
        'data': data,
        'name': f'{stem(filename, "video")}_audio.mp3',
        'mimetype': 'audio/mpeg',
        'category': 'audio',
        'info': f'Audio diekstrak dari video menjadi MP3 ({len(data):,} bytes).',
    }


def edit_video(raw, filename='video.mp4', operations=None, output_format=None, quality=None, mimetype=''):
    if not raw:
        raise MediaProcessingError('File video kosong.')
    if len(raw) > MAX_VIDEO_BYTES:
        raise MediaProcessingError('Ukuran video terlalu besar untuk diedit (maksimal 500 MB).')
    ops = operations or []
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        raise MediaProcessingError('Minimal satu operasi edit video harus diberikan.')
    if len(ops) > MAX_OPERATIONS:
        raise MediaProcessingError(f'Terlalu banyak operasi edit (maksimal {MAX_OPERATIONS}).')
    norm_ops = []
    for op in ops:
        if not isinstance(op, dict):
            raise MediaProcessingError('Setiap operasi edit harus berupa objek.')
        kind = str(op.get('type') or op.get('op') or op.get('operation') or '').strip().lower()
        if kind not in VIDEO_OPS:
            raise MediaProcessingError(
                f'Operasi video "{kind}" tidak dikenal. Operasi tersedia: {", ".join(VIDEO_OPS)}.'
            )
        item = dict(op)
        item['__kind'] = kind
        norm_ops.append(item)
    request_fmt = _normalize_output_format(output_format)
    if request_fmt not in ('', 'mp4', 'webm', 'mov', 'mkv', 'gif', 'mp3'):
        raise MediaProcessingError('Format output video tidak didukung. Gunakan mp4, webm, mov, mkv, gif, atau mp3.')
    ext = _input_ext(filename, mimetype)
    with tempfile.TemporaryDirectory(prefix='odoo_ai_video_') as tmp:
        in_path = os.path.join(tmp, 'input.' + ext)
        with open(in_path, 'wb') as fh:
            fh.write(raw)
        meta = _probe_file(in_path)
        if meta['duration'] <= 0:
            raise MediaProcessingError('Durasi video tidak dapat dibaca.')
        if request_fmt == 'mp3' or any(op['__kind'] == 'extract_audio' for op in norm_ops):
            return _extract_audio(raw, filename, norm_ops, tmp, ext)
        if any(op['__kind'] == 'extract_frame' for op in norm_ops):
            return _extract_frame(raw, filename, norm_ops, tmp, ext)
        vf = []
        af = []
        width = meta['width']
        height = meta['height']
        duration = meta['duration']
        fps = meta['fps']
        has_audio = bool(meta['has_audio'])
        fmt = request_fmt
        crf = 24
        preset = 'veryfast'
        max_dim = 0
        muted = False
        text_counter = 0
        gif_fps = 12
        gif_width = 480
        op_labels = []
        for op in norm_ops:
            kind = op['__kind']
            if kind not in op_labels:
                op_labels.append(kind)
            if kind == 'trim':
                start = clamp(op.get('start', 0), 0, duration, 0)
                end = duration
                if op.get('end') not in (None, ''):
                    end = clamp(op.get('end'), 0, duration, duration)
                elif op.get('duration') not in (None, ''):
                    end = min(duration, start + clamp(op.get('duration'), 0.05, duration, duration))
                if end <= start:
                    raise MediaProcessingError('Waktu trim tidak valid (end harus lebih besar dari start).')
                vf.append(f'trim=start={start:.3f}:end={end:.3f}')
                vf.append('setpts=PTS-STARTPTS')
                if has_audio:
                    af.append(f'atrim=start={start:.3f}:end={end:.3f}')
                    af.append('asetpts=PTS-STARTPTS')
                duration = end - start
            elif kind == 'crop':
                if op.get('aspect_ratio'):
                    raw_ratio = str(op.get('aspect_ratio')).lower().replace('x', ':').replace('/', ':')
                    parts = raw_ratio.split(':')
                    try:
                        ratio = float(parts[0]) / float(parts[1])
                        if ratio <= 0:
                            raise ValueError
                    except Exception:
                        raise MediaProcessingError('aspect_ratio crop video harus seperti "1:1", "4:3", atau "16:9".')
                    vf.append(
                        f'crop=w=min(iw\\,ih*{ratio:.6f}):h=min(ih\\,iw/{ratio:.6f}):x=(iw-ow)/2:y=(ih-oh)/2'
                    )
                else:
                    unit = str(op.get('unit') or 'percent').lower()
                    if unit in ('pixel', 'px', 'pixels'):
                        cw = int_param(op.get('width', width), width, 2, width)
                        ch = int_param(op.get('height', height), height, 2, height)
                        if op.get('x') not in (None, ''):
                            x_expr = str(int_param(op.get('x', 0), 0, 0, max(0, width - cw)))
                        else:
                            x_expr = '(iw-ow)/2'
                        if op.get('y') not in (None, ''):
                            y_expr = str(int_param(op.get('y', 0), 0, 0, max(0, height - ch)))
                        else:
                            y_expr = '(ih-oh)/2'
                        vf.append(f'crop=w={cw}:h={ch}:x={x_expr}:y={y_expr}')
                    else:
                        wp = clamp(op.get('width', 100), 1, 100, 100) / 100.0
                        hp = clamp(op.get('height', 100), 1, 100, 100) / 100.0
                        xp = clamp(op.get('x', (100 - wp * 100) / 2), 0, 100, 0) / 100.0
                        yp = clamp(op.get('y', (100 - hp * 100) / 2), 0, 100, 0) / 100.0
                        vf.append(
                            f'crop=w=iw*{wp:.6f}:h=ih*{hp:.6f}:x=iw*{xp:.6f}:y=ih*{yp:.6f}'
                        )
            elif kind == 'resize':
                if op.get('percent') not in (None, '') or op.get('scale') not in (None, ''):
                    pct = clamp(op.get('percent', op.get('scale')), 1, 400, 100) / 100.0
                    vf.append(f'scale=iw*{pct:.6f}:ih*{pct:.6f}:flags=lanczos')
                else:
                    w_param, h_param = op.get('width'), op.get('height')
                    if w_param in (None, '') and h_param in (None, ''):
                        raise MediaProcessingError('Operasi resize video membutuhkan width, height, atau percent.')
                    keep = str(op.get('keep_aspect', True)).lower() not in ('false', '0', 'no', 'tidak')
                    if w_param not in (None, '') and h_param not in (None, ''):
                        nw = int_param(w_param, width, 2, 7680) // 2 * 2
                        nh = int_param(h_param, height, 2, 4320) // 2 * 2
                        if keep:
                            vf.append(
                                f'scale={nw}:{nh}:force_original_aspect_ratio=decrease:flags=lanczos,'
                                f'pad={nw}:{nh}:(ow-iw)/2:(oh-ih)/2:color=black'
                            )
                        else:
                            vf.append(f'scale={nw}:{nh}:flags=lanczos')
                    elif w_param not in (None, ''):
                        nw = int_param(w_param, width, 2, 7680) // 2 * 2
                        vf.append(f'scale={nw}:-2:flags=lanczos')
                    else:
                        nh = int_param(h_param, height, 2, 4320) // 2 * 2
                        vf.append(f'scale=-2:{nh}:flags=lanczos')
            elif kind == 'rotate':
                deg = clamp(op.get('degrees', op.get('angle', 90)), -360, 360, 90)
                if deg in (90, -270):
                    vf.append('transpose=1')
                elif deg in (180, -180):
                    vf.append('hflip')
                    vf.append('vflip')
                elif deg in (270, -90):
                    vf.append('transpose=2')
                elif deg != 0:
                    vf.append(f'rotate={deg * math.pi / 180.0:.6f}:fillcolor=black')
            elif kind == 'flip':
                direction = str(op.get('direction') or 'horizontal').lower()
                vf.append('vflip' if direction in ('vertical', 'v', 'top-bottom', 'top_bottom') else 'hflip')
            elif kind == 'grayscale':
                vf.append('hue=s=0')
            elif kind == 'sepia':
                vf.append(_video_filter_preset('sepia'))
            elif kind == 'filter':
                preset_name = str(op.get('preset') or op.get('filter') or op.get('name') or '').strip().lower()
                if not preset_name:
                    raise MediaProcessingError('Operasi filter video membutuhkan preset.')
                preset_filter = _video_filter_preset(preset_name)
                if not preset_filter:
                    raise MediaProcessingError(
                        f'Filter video "{preset_name}" tidak dikenal. Pilihan: grayscale/bw, noir, sepia, '
                        'vintage, warm, cool, dramatic, bright, soft, fade, vivid, sharpen.'
                    )
                vf.append(preset_filter)
            elif kind == 'adjust':
                eq_parts = []
                if op.get('brightness') not in (None, ''):
                    eq_parts.append(f'brightness={clamp(op.get("brightness"), -1, 1, 0):.3f}')
                if op.get('contrast') not in (None, ''):
                    eq_parts.append(f'contrast={clamp(op.get("contrast"), 0, 3, 1):.3f}')
                if op.get('saturation') not in (None, '') or op.get('color') not in (None, ''):
                    sat = op.get('saturation', op.get('color'))
                    eq_parts.append(f'saturation={clamp(sat, 0, 4, 1):.3f}')
                if op.get('gamma') not in (None, ''):
                    eq_parts.append(f'gamma={clamp(op.get("gamma"), 0.1, 5, 1):.3f}')
                if not eq_parts:
                    raise MediaProcessingError('Operasi adjust video membutuhkan brightness, contrast, saturation, atau gamma.')
                vf.append('eq=' + ':'.join(eq_parts))
            elif kind == 'gamma':
                vf.append(f'eq=gamma={clamp(op.get("gamma", op.get("value", 1.0)), 0.1, 5, 1):.3f}')
            elif kind == 'blur':
                sigma = clamp(op.get('sigma', op.get('radius', 2)), 0, 40, 2)
                if sigma > 0:
                    vf.append(f'gblur=sigma={sigma:.2f}')
            elif kind == 'sharpen':
                amount = clamp(op.get('amount', 1.5), 0, 5, 1.5)
                vf.append(f'unsharp=5:5:{amount:.2f}:5:5:0.0')
            elif kind in ('watermark', 'text'):
                text_counter += 1
                vf.append(_drawtext_filter(op, tmp, {'width': width, 'height': height}, text_counter))
            elif kind == 'speed':
                factor = clamp(op.get('factor', op.get('speed', 1.0)), 0.25, 4.0, 1.0)
                if factor != 1.0:
                    vf.append(f'setpts=PTS/{factor:.6f}')
                    if has_audio:
                        af.extend(_atempo_chain(factor))
                    duration = max(0.05, duration / factor)
            elif kind == 'mute':
                muted = True
            elif kind == 'volume':
                if not meta['has_audio']:
                    raise MediaProcessingError('Video ini tidak memiliki trek audio untuk diatur volumenya.')
                af.append(f'volume={clamp(op.get("factor", op.get("level", 1.0)), 0, 5, 1.0):.3f}')
            elif kind == 'fade':
                fade_in = clamp(op.get('in', op.get('fade_in', 0)), 0, duration, 0)
                fade_out = clamp(op.get('out', op.get('fade_out', 0)), 0, duration, 0)
                if fade_in > 0:
                    vf.append(f'fade=t=in:st=0:d={fade_in:.3f}')
                    if has_audio:
                        af.append(f'afade=t=in:st=0:d={fade_in:.3f}')
                if fade_out > 0:
                    st = max(0.0, duration - fade_out)
                    vf.append(f'fade=t=out:st={st:.3f}:d={fade_out:.3f}')
                    if has_audio:
                        af.append(f'afade=t=out:st={st:.3f}:d={fade_out:.3f}')
            elif kind == 'reverse':
                vf.append('reverse')
                if has_audio:
                    af.append('areverse')
            elif kind == 'compress':
                preset = str(op.get('preset') or preset).lower()
                if preset not in ('ultrafast', 'superfast', 'veryfast', 'faster', 'fast', 'medium', 'slow', 'slower', 'veryslow'):
                    preset = 'veryfast'
                q = op.get('quality', quality)
                if q not in (None, ''):
                    q = clamp(q, 1, 100, 70)
                    crf = int(round(max(16, min(40, 40 - q * 0.28))))
                elif op.get('crf') not in (None, ''):
                    crf = int_param(op.get('crf'), 26, 16, 45)
                else:
                    crf = 26
                if op.get('max_dimension') not in (None, '') or op.get('max_width') not in (None, ''):
                    max_dim = int_param(op.get('max_dimension', op.get('max_width')), 1280, 144, 7680)
                    max_dim = max_dim // 2 * 2
                if op.get('fps') not in (None, ''):
                    gif_fps = int_param(op.get('fps'), gif_fps, 5, 30)
                if op.get('gif_width') not in (None, ''):
                    gif_width = int_param(op.get('gif_width', op.get('width', gif_width)), gif_width, 120, 1280) // 2 * 2
            elif kind == 'convert':
                new_fmt = _normalize_output_format(op.get('format'))
                if new_fmt in ('mp4', 'webm', 'mov', 'mkv', 'gif'):
                    fmt = new_fmt
            elif kind == 'to_gif':
                fmt = 'gif'
                if op.get('fps') not in (None, ''):
                    gif_fps = int_param(op.get('fps'), 12, 5, 30)
                if op.get('width') not in (None, ''):
                    gif_width = int_param(op.get('width'), 480, 120, 1280) // 2 * 2
            elif kind in ('extract_frame', 'extract_audio'):
                continue
        if fmt == 'gif':
            chain = list(vf) if vf else ['null']
            if max_dim:
                chain.append(f'scale=w=min(iw\\,{max_dim}):h=min(ih\\,{max_dim}):force_original_aspect_ratio=decrease:flags=lanczos')
            chain.append(f'fps={gif_fps}')
            chain.append(f'scale={gif_width}:-1:flags=lanczos')
            graph = (
                '[0:v]' + ','.join(chain) + ',split[s0][s1];'
                '[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3[outv]'
            )
            out_path = os.path.join(tmp, 'out.gif')
            _run_ffmpeg(['-i', in_path, '-filter_complex', graph, '-map', '[outv]', '-loop', '0', '-an', out_path], cwd=tmp, timeout=300)
            out_fmt = 'gif'
        else:
            if fmt not in ('mp4', 'webm', 'mov', 'mkv'):
                fmt = 'mp4'
            out_path = os.path.join(tmp, 'out.' + fmt)
            final_vf = list(vf)
            if max_dim:
                final_vf.append(
                    f'scale=w=min(iw\\,{max_dim}):h=min(ih\\,{max_dim}):force_original_aspect_ratio=decrease:flags=lanczos'
                )
            args = ['-i', in_path]
            if final_vf:
                args += ['-vf', ','.join(final_vf)]
            audio_active = has_audio and not muted
            if audio_active and af:
                args += ['-af', ','.join(af)]
            args += ['-map', '0:v:0']
            if audio_active:
                args += ['-map', '0:a:0?']
            if fmt in ('mp4', 'mov', 'mkv'):
                args += ['-c:v', 'libx264', '-preset', preset, '-crf', str(crf), '-pix_fmt', 'yuv420p']
                if audio_active:
                    args += ['-c:a', 'aac', '-b:a', '160k']
                else:
                    args += ['-an']
                if fmt in ('mp4', 'mov'):
                    args += ['-movflags', '+faststart']
            else:
                args += ['-c:v', 'libvpx-vp9', '-crf', str(crf), '-b:v', '0', '-row-mt', '1', '-deadline', 'good', '-cpu-used', '4', '-pix_fmt', 'yuv420p']
                if audio_active:
                    args += ['-c:a', 'libopus', '-b:a', '128k']
                else:
                    args += ['-an']
            args += [out_path]
            _run_ffmpeg(args, cwd=tmp, timeout=300)
            out_fmt = fmt
        if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
            raise MediaProcessingError('FFmpeg tidak menghasilkan file output video.')
        data = open(out_path, 'rb').read()
        if out_fmt in ('mp4', 'mov', 'mkv', 'webm', 'gif'):
            final_meta = _probe_file(out_path)
            width = final_meta.get('width') or width
            height = final_meta.get('height') or height
            duration = final_meta.get('duration') or duration
            fps = final_meta.get('fps') or fps
        mime = MIME_BY_EXT.get(out_fmt, 'video/mp4')
        if out_fmt == 'gif':
            mime = 'image/gif'
        name = f'{stem(filename, "video")}_edit_{timestamp()}.{out_fmt}'
        labels = ', '.join(op_labels)
        info = (
            f'Video diedit ({labels}): {width}x{height}, {duration:.2f} detik, '
            f'{fps:g} fps, format {out_fmt.upper()}, {len(data):,} bytes.'
        )
        return {
            'data': data,
            'name': name,
            'mimetype': mime,
            'category': 'image' if out_fmt == 'gif' else 'video',
            'info': info,
        }
