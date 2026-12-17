import base64
import csv
import gzip
import io
import json
import mimetypes
import os
import re
import tarfile
import zipfile
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

import chardet
from lxml import etree
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

MAX_EXTRACT_CHARS = 16000
MAX_ARCHIVE_ENTRIES = 200
MAX_ARCHIVE_TOTAL_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 30 * 1024 * 1024
MAX_EXTRACTED_FILES = 60
MAX_EXTRACTED_TOTAL_BYTES = 50 * 1024 * 1024
MAX_GENERATED_ROWS = 5000
MAX_GENERATED_COLS = 100

EXTRA_MIMETYPES = {
    '.txt': 'text/plain',
    '.md': 'text/markdown',
    '.markdown': 'text/markdown',
    '.csv': 'text/csv',
    '.tsv': 'text/tab-separated-values',
    '.json': 'application/json',
    '.xml': 'application/xml',
    '.yaml': 'application/yaml',
    '.yml': 'application/yaml',
    '.html': 'text/html',
    '.htm': 'text/html',
    '.log': 'text/plain',
    '.ini': 'text/plain',
    '.conf': 'text/plain',
    '.py': 'text/x-python',
    '.js': 'text/javascript',
    '.mjs': 'text/javascript',
    '.ts': 'text/x-typescript',
    '.css': 'text/css',
    '.sql': 'application/sql',
    '.php': 'text/x-php',
    '.java': 'text/x-java',
    '.c': 'text/x-c',
    '.cpp': 'text/x-c++',
    '.h': 'text/x-c',
    '.sh': 'text/x-shellscript',
    '.bat': 'text/plain',
    '.rtf': 'application/rtf',
    '.pdf': 'application/pdf',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.zip': 'application/zip',
    '.tar': 'application/x-tar',
    '.tgz': 'application/gzip',
    '.gz': 'application/gzip',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.bmp': 'image/bmp',
    '.svg': 'image/svg+xml',
    '.mp4': 'video/mp4',
    '.m4v': 'video/mp4',
    '.mov': 'video/quicktime',
    '.webm': 'video/webm',
    '.mkv': 'video/x-matroska',
    '.avi': 'video/x-msvideo',
    '.mpg': 'video/mpeg',
    '.mpeg': 'video/mpeg',
    '.wmv': 'video/x-ms-wmv',
    '.flv': 'video/x-flv',
    '.3gp': 'video/3gpp',
    '.ogv': 'video/ogg',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
    '.m4a': 'audio/mp4',
    '.aac': 'audio/aac',
    '.ogg': 'audio/ogg',
    '.oga': 'audio/ogg',
    '.opus': 'audio/opus',
    '.flac': 'audio/flac',
}

IMAGE_MIMETYPES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp'}
IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
VIDEO_MIMETYPES = {
    'video/mp4', 'video/quicktime', 'video/webm', 'video/x-matroska',
    'video/x-msvideo', 'video/mpeg', 'video/x-ms-wmv', 'video/x-flv',
    'video/3gpp', 'video/mp2t', 'video/ogg',
}
VIDEO_EXTENSIONS = (
    '.mp4', '.m4v', '.mov', '.webm', '.mkv', '.avi', '.mpg', '.mpeg',
    '.wmv', '.flv', '.3gp', '.ogv',
)
AUDIO_MIMETYPES = {
    'audio/mpeg', 'audio/wav', 'audio/x-wav', 'audio/mp4', 'audio/aac',
    'audio/ogg', 'audio/opus', 'audio/flac', 'audio/webm',
}
AUDIO_EXTENSIONS = ('.mp3', '.wav', '.m4a', '.aac', '.ogg', '.oga', '.opus', '.flac')

TEXT_EXTENSIONS = {
    '.txt', '.md', '.markdown', '.csv', '.tsv', '.json', '.xml', '.yaml', '.yml',
    '.html', '.htm', '.log', '.ini', '.conf', '.cfg', '.env', '.py', '.js', '.mjs',
    '.ts', '.jsx', '.tsx', '.css', '.scss', '.sql', '.php', '.java', '.c', '.cpp',
    '.h', '.cs', '.go', '.rb', '.sh', '.bat', '.ps1', '.rtf', '.toml', '.rst', '.tex',
    '.srt', '.vtt', '.properties', '.gitignore',
}
DATA_EXTENSIONS = {'.csv', '.tsv', '.json', '.xml', '.yaml', '.yml'}
CODE_EXTENSIONS = {'.py', '.js', '.mjs', '.ts', '.jsx', '.tsx', '.css', '.scss', '.sql',
                   '.php', '.java', '.c', '.cpp', '.h', '.cs', '.go', '.rb', '.sh',
                   '.bat', '.ps1', '.html', '.htm', '.xml', '.json', '.yaml', '.yml'}

OFFICE_EXTENSIONS = ('.docx', '.xlsx', '.pptx')
ARCHIVE_EXTENSIONS = ('.zip', '.tar', '.tgz', '.tar.gz', '.gz')


class FileProcessingError(Exception):
    """Raised when an uploaded/generated file cannot be processed safely."""


def sanitize_filename(name, default='file'):
    """Return a safe base filename (no path traversal, no control characters)."""
    name = str(name or '').replace('\\', '/').strip()
    name = name.rsplit('/', 1)[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]+', '_', name).strip(' .')
    name = name[:180]
    return name or default


def safe_member_name(name):
    name = str(name or '').replace('\\', '/').strip()
    if not name or name.startswith('/') or re.match(r'^[A-Za-z]:', name):
        return None
    parts = [part for part in name.split('/') if part not in ('', '.')]
    if not parts or any(part == '..' for part in parts):
        return None
    return '/'.join(parts)


def guess_mimetype(filename, provided=''):
    ext = '.' + filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if ext in EXTRA_MIMETYPES:
        return EXTRA_MIMETYPES[ext]
    provided = (provided or '').split(';')[0].strip().lower()
    if provided and provided != 'application/octet-stream':
        return provided
    guessed, _encoding = mimetypes.guess_type(filename)
    return guessed or 'application/octet-stream'


def get_category(filename, mimetype=''):
    lower = (filename or '').lower()
    mt = (mimetype or '').lower()
    ext = '.' + lower.rsplit('.', 1)[-1] if '.' in lower else ''
    if mt in IMAGE_MIMETYPES or ext in IMAGE_EXTENSIONS:
        return 'image'
    if mt in VIDEO_MIMETYPES or mt.startswith('video/') or ext in VIDEO_EXTENSIONS:
        return 'video'
    if mt in AUDIO_MIMETYPES or mt.startswith('audio/') or ext in AUDIO_EXTENSIONS:
        return 'audio'
    if ext in ('.zip', '.tar', '.tgz', '.gz') or lower.endswith('.tar.gz') or mt in (
        'application/zip', 'application/x-tar', 'application/gzip', 'application/x-gzip',
    ):
        return 'archive'
    if ext == '.pdf' or mt == 'application/pdf':
        return 'pdf'
    if ext in ('.doc', '.docx', '.odt', '.rtf') or 'word' in mt or 'opendocument.text' in mt:
        return 'document'
    if ext in ('.xls', '.xlsx', '.ods') or 'spreadsheet' in mt or 'excel' in mt:
        return 'spreadsheet'
    if ext in ('.ppt', '.pptx', '.odp') or 'presentation' in mt or 'powerpoint' in mt:
        return 'presentation'
    if ext in DATA_EXTENSIONS:
        return 'data'
    if ext in CODE_EXTENSIONS:
        return 'code'
    if ext in TEXT_EXTENSIONS or mt.startswith('text/'):
        return 'text'
    return 'other'


def decode_text(raw):
    if not raw:
        return ''
    if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
        try:
            return raw.decode('utf-16', errors='replace')
        except Exception:
            pass
    for enc in ('utf-8-sig', 'utf-8', 'utf-16'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    try:
        detected = chardet.detect(raw[:20000]).get('encoding')
    except Exception:
        detected = None
    if detected:
        try:
            return raw.decode(detected, errors='replace')
        except Exception:
            pass
    return raw.decode('utf-8', errors='replace')


def truncate_text(text, limit=MAX_EXTRACT_CHARS):
    text = text or ''
    if len(text) <= limit:
        return text
    return text[:limit] + f'\n... [teks dipotong; total {len(text)} karakter]'


def _clean_extracted_text(text):
    text = (text or '').replace('\x00', '').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _extract_docx(raw):
    ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        if 'word/document.xml' not in zf.namelist():
            raise FileProcessingError('Struktur DOCX tidak valid.')
        root = etree.fromstring(zf.read('word/document.xml'))
    body = root.find('w:body', ns)
    if body is None:
        return ''
    lines = []

    def para_text(el):
        return ''.join(el.xpath('.//w:t/text()', namespaces=ns)).strip()

    for child in body:
        tag = etree.QName(child).localname
        if tag == 'p':
            txt = para_text(child)
            if txt:
                lines.append(txt)
        elif tag == 'tbl':
            for tr in child.xpath('./w:tr', namespaces=ns):
                cells = []
                for tc in tr.xpath('./w:tc', namespaces=ns):
                    cells.append(' '.join(para_text(p) for p in tc.xpath('./w:p', namespaces=ns)).strip())
                if any(cells):
                    lines.append(' | '.join(cells))
    return '\n'.join(lines)


def _extract_xlsx(raw):
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    lines = []
    sheet_info = []
    try:
        for ws in wb.worksheets:
            lines.append(f'# Sheet: {ws.title}')
            row_count = 0
            col_count = 0
            for row in ws.iter_rows(values_only=True):
                values = ['' if v is None else str(v) for v in row]
                while values and values[-1] == '':
                    values.pop()
                row_count += 1
                if row_count > 500:
                    lines.append('... [baris tambahan tidak ditampilkan]')
                    break
                if values:
                    col_count = max(col_count, len(values))
                    lines.append('\t'.join(values).replace('\n', ' '))
            sheet_info.append(f'{ws.title} ({row_count} baris, {col_count} kolom)')
    finally:
        wb.close()
    lines.insert(0, 'Sheet: ' + ', '.join(sheet_info))
    return '\n'.join(lines)


def _extract_pptx(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
        slides = []
        for name in names:
            m = re.match(r'^ppt/slides/slide(\d+)\.xml$', name)
            if m:
                slides.append((int(m.group(1)), name))
        slides.sort()
        lines = []
        for idx, (num, name) in enumerate(slides, 1):
            root = etree.fromstring(zf.read(name))
            texts = []
            for p in root.iter():
                if etree.QName(p).localname == 'p':
                    parts = [t for t in p.xpath('.//*[local-name()="t"]/text()') if t]
                    if parts:
                        texts.append(''.join(parts).strip())
            if texts:
                lines.append(f'# Slide {num}')
                lines.extend(texts)
        return '\n'.join(lines)


def _extract_pdf(raw):
    import PyPDF2

    reader = PyPDF2.PdfReader(io.BytesIO(raw), strict=False)
    if reader.is_encrypted:
        try:
            reader.decrypt('')
        except Exception:
            raise FileProcessingError('PDF terenkripsi dan tidak dapat dibaca.')
    lines = []
    total_pages = len(reader.pages)
    for idx, page in enumerate(reader.pages[:100], 1):
        try:
            text = page.extract_text() or ''
        except Exception:
            text = ''
        if text.strip():
            if total_pages > 1:
                lines.append(f'--- Halaman {idx} ---')
            lines.append(text.strip())
    if total_pages > 100:
        lines.append('... [halaman selebihnya tidak ditampilkan]')
    return '\n'.join(lines)


def _extract_zip_inner(raw, depth, budget):
    lines = []
    entries = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise FileProcessingError('File ZIP tidak valid atau rusak.')
    with zf:
        infos = zf.infolist()
        files = [info for info in infos if not info.is_dir()]
        if len(files) > MAX_ARCHIVE_ENTRIES:
            raise FileProcessingError(f'Arsip berisi terlalu banyak file (maksimum {MAX_ARCHIVE_ENTRIES}).')
        total = sum(info.file_size for info in files)
        if total > MAX_ARCHIVE_TOTAL_BYTES:
            raise FileProcessingError('Ukuran hasil ekstraksi arsip terlalu besar.')
        lines.append(f'Arsip ZIP berisi {len(files)} file:')
        remaining = budget
        for info in files:
            safe = safe_member_name(info.filename)
            entry_name = safe or info.filename
            entries.append({'name': safe, 'size': info.file_size})
            lines.append(f'- {entry_name} ({info.file_size} bytes)')
            if not safe or remaining <= 0 or depth >= 1:
                continue
            inner_name = os.path.basename(safe)
            inner_mt = guess_mimetype(inner_name)
            inner_cat = get_category(inner_name, inner_mt)
            if inner_cat not in ('text', 'data', 'code', 'pdf', 'document', 'spreadsheet', 'presentation'):
                continue
            if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                lines.append(f'  [File {entry_name} terlalu besar untuk diekstrak tampilannya]')
                continue
            try:
                with zf.open(info) as fp:
                    inner_raw = fp.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
                if len(inner_raw) > MAX_ARCHIVE_MEMBER_BYTES:
                    continue
                result = extract_content(inner_raw, inner_name, inner_mt, depth=depth + 1, budget=remaining)
                text = result.get('text') or ''
                if text.strip():
                    snippet = text[:remaining]
                    lines.append(f'  --- Isi {entry_name} ---')
                    lines.append(snippet)
                    remaining -= len(snippet)
            except Exception as exc:  # noqa: BLE001
                lines.append(f'  [Gagal membaca {entry_name}: {exc}]')
    return '\n'.join(lines), entries


def _extract_tar_inner(raw, depth, budget):
    lines = []
    entries = []
    try:
        tf = tarfile.open(fileobj=io.BytesIO(raw), mode='r:*')
    except tarfile.TarError:
        raise FileProcessingError('File TAR tidak valid atau rusak.')
    with tf:
        members = [m for m in tf.getmembers() if m.isfile()]
        if len(members) > MAX_ARCHIVE_ENTRIES:
            raise FileProcessingError(f'Arsip berisi terlalu banyak file (maksimum {MAX_ARCHIVE_ENTRIES}).')
        total = sum(m.size for m in members)
        if total > MAX_ARCHIVE_TOTAL_BYTES:
            raise FileProcessingError('Ukuran hasil ekstraksi arsip terlalu besar.')
        lines.append(f'Arsip TAR berisi {len(members)} file:')
        remaining = budget
        for member in members:
            safe = safe_member_name(member.name)
            entries.append({'name': safe, 'size': member.size})
            lines.append(f'- {member.name} ({member.size} bytes)')
            if not safe or remaining <= 0 or depth >= 1:
                continue
            inner_name = os.path.basename(safe)
            inner_mt = guess_mimetype(inner_name)
            inner_cat = get_category(inner_name, inner_mt)
            if inner_cat not in ('text', 'data', 'code', 'pdf', 'document', 'spreadsheet', 'presentation'):
                continue
            if member.size > MAX_ARCHIVE_MEMBER_BYTES:
                continue
            try:
                fp = tf.extractfile(member)
                if not fp:
                    continue
                inner_raw = fp.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
                if len(inner_raw) > MAX_ARCHIVE_MEMBER_BYTES:
                    continue
                result = extract_content(inner_raw, inner_name, inner_mt, depth=depth + 1, budget=remaining)
                text = result.get('text') or ''
                if text.strip():
                    snippet = text[:remaining]
                    lines.append(f'  --- Isi {member.name} ---')
                    lines.append(snippet)
                    remaining -= len(snippet)
            except Exception as exc:  # noqa: BLE001
                lines.append(f'  [Gagal membaca {member.name}: {exc}]')
    return '\n'.join(lines), entries


def _extract_gz_inner(raw, filename, depth, budget):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw), mode='rb') as gz:
            inner_raw = gz.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
    except OSError:
        raise FileProcessingError('File GZIP tidak valid atau rusak.')
    if len(inner_raw) > MAX_ARCHIVE_MEMBER_BYTES:
        raise FileProcessingError('Ukuran hasil dekompresi terlalu besar.')
    inner_name = filename[:-3] if filename.lower().endswith('.gz') else 'decompressed'
    inner_mt = guess_mimetype(inner_name)
    result = extract_content(inner_raw, inner_name, inner_mt, depth=depth + 1, budget=budget)
    lines = [f'Arsip GZIP berisi file: {inner_name} ({len(inner_raw)} bytes)']
    if result.get('text'):
        lines.append(f'--- Isi {inner_name} ---')
        lines.append(result['text'][:budget])
    return '\n'.join(lines), [{'name': inner_name, 'size': len(inner_raw)}]


def _extract_archive(raw, filename, mimetype, depth, budget):
    lower = filename.lower()
    ext = guess_mimetype(filename, mimetype)
    if lower.endswith('.zip') or (not lower.endswith(OFFICE_EXTENSIONS) and zipfile.is_zipfile(io.BytesIO(raw))):
        return _extract_zip_inner(raw, depth, budget)
    if lower.endswith(('.tar', '.tar.gz', '.tgz')) or 'tar' in ext:
        return _extract_tar_inner(raw, depth, budget)
    if lower.endswith('.gz') or 'gzip' in ext:
        return _extract_gz_inner(raw, filename, depth, budget)
    raise FileProcessingError('Format arsip belum didukung. Gunakan ZIP, TAR, atau GZ.')


def extract_content(raw, filename, mimetype=None, depth=0, budget=MAX_EXTRACT_CHARS):
    """Extract readable text and metadata from a file safely.

    Returns a dict with category, mimetype, text, info, entries and error.
    """
    filename = sanitize_filename(filename)
    mimetype = guess_mimetype(filename, mimetype)
    category = get_category(filename, mimetype)
    lower = filename.lower()
    result = {
        'category': category,
        'mimetype': mimetype,
        'text': '',
        'info': '',
        'entries': [],
        'error': '',
    }
    if category == 'image':
        result['info'] = 'Gambar dapat dianalisis menggunakan model vision.'
        return result
    if category == 'video':
        try:
            from .media_service import describe_video
            metadata = describe_video(raw, filename, mimetype)
            result['info'] = metadata.get('info') or f'Video ({len(raw)} bytes).'
            result['mimetype'] = metadata.get('mimetype') or mimetype
        except Exception as exc:
            result['error'] = str(exc) or 'Video tidak dapat dibaca.'
        return result
    if category == 'audio':
        result['info'] = f'File audio ({len(raw)} bytes).'
        return result
    try:
        if category == 'pdf':
            text = _extract_pdf(raw)
            result['info'] = f'Dokumen PDF ({len(raw)} bytes).'
        elif lower.endswith('.docx'):
            text = _extract_docx(raw)
            result['info'] = f'Dokumen Word DOCX ({len(raw)} bytes).'
        elif lower.endswith('.xlsx'):
            text = _extract_xlsx(raw)
            result['info'] = f'Workbook Excel XLSX ({len(raw)} bytes).'
        elif lower.endswith('.pptx'):
            text = _extract_pptx(raw)
            result['info'] = f'Presentasi PowerPoint PPTX ({len(raw)} bytes).'
        elif category == 'archive':
            if depth >= 1:
                text = ''
                result['info'] = 'Arsip bersarang tidak diekstrak lebih dalam.'
            else:
                text, entries = _extract_archive(raw, filename, mimetype, depth, budget)
                result['entries'] = entries
                result['info'] = 'Arsip berhasil dibaca.'
        elif category in ('text', 'data', 'code'):
            text = decode_text(raw)
            if lower.endswith(('.csv', '.tsv')):
                try:
                    delimiter = '\t' if lower.endswith('.tsv') else (',' if ',' in text[:2000] else ';')
                    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
                    result['info'] = f'Data tabel: {len(rows)} baris.'
                except Exception:
                    result['info'] = 'File teks tabel.'
            else:
                result['info'] = f'File teks ({len(text)} karakter).'
        else:
            text = ''
            result['info'] = (
                f'Format file {mimetype} belum dapat diekstrak teksnya otomatis. '
                'File tetap tersimpan dan dapat diunduh.'
            )
        result['text'] = truncate_text(_clean_extracted_text(text), budget if budget else MAX_EXTRACT_CHARS)
    except FileProcessingError as exc:
        result['error'] = str(exc)
        result['info'] = f'Gagal mengekstrak file: {exc}'
    except Exception as exc:  # noqa: BLE001
        result['error'] = str(exc)
        result['info'] = f'Gagal mengekstrak file: {exc}'
    return result


def extract_upload(raw, filename, mimetype=None):
    """Extract an uploaded file and include its sanitized metadata."""
    filename = sanitize_filename(filename)
    mimetype = guess_mimetype(filename, mimetype)
    data = extract_content(raw, filename, mimetype)
    data['name'] = filename
    data['size'] = len(raw)
    return data


def _unique_zip_names(files):
    used = set()
    result = []
    for item in files:
        name = sanitize_filename(item.get('name') or 'file')
        if not name:
            name = 'file'
        base, ext = os.path.splitext(name)
        candidate = name
        counter = 1
        while candidate.lower() in used:
            candidate = f'{base} ({counter}){ext}'
            counter += 1
        used.add(candidate.lower())
        result.append((candidate, item.get('data') or b''))
    return result


def create_zip(files):
    """Compress a list of {'name', 'data'} into a ZIP archive."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name, data in _unique_zip_names(files):
            zf.writestr(name, data)
    return out.getvalue()


def make_zip_filename(files, prefix='arsip'):
    if len(files) == 1:
        stem = os.path.splitext(sanitize_filename(files[0].get('name') or 'file'))[0] or 'file'
        return sanitize_filename(f'{stem}.zip')
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'{prefix}_{stamp}.zip'


def extract_archive_files(raw, filename, mimetype=None):
    """Safely unpack an archive to a list of downloadable files (with limits)."""
    filename = sanitize_filename(filename)
    lower = filename.lower()
    mt = guess_mimetype(filename, mimetype)
    out = []
    total = 0

    def add_file(name, data):
        nonlocal total
        if len(out) >= MAX_EXTRACTED_FILES:
            raise FileProcessingError(
                f'Isi arsip melebihi batas {MAX_EXTRACTED_FILES} file yang dapat diekstrak.'
            )
        total += len(data)
        if total > MAX_EXTRACTED_TOTAL_BYTES:
            raise FileProcessingError('Total ukuran hasil ekstraksi arsip terlalu besar.')
        name = sanitize_filename(name.replace('/', '_').replace('\\', '_'))
        if not name:
            name = f'file_{len(out) + 1}'
        out.append({
            'name': name,
            'data': data,
            'mimetype': guess_mimetype(name),
            'size': len(data),
        })

    if lower.endswith('.zip') or (not lower.endswith(OFFICE_EXTENSIONS) and zipfile.is_zipfile(io.BytesIO(raw))):
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise FileProcessingError('File ZIP tidak valid atau rusak.')
        with zf:
            files = [info for info in zf.infolist() if not info.is_dir()]
            if len(files) > MAX_ARCHIVE_ENTRIES:
                raise FileProcessingError(f'Arsip berisi terlalu banyak file (maksimum {MAX_ARCHIVE_ENTRIES}).')
            total_declared = sum(info.file_size for info in files)
            if total_declared > MAX_ARCHIVE_TOTAL_BYTES:
                raise FileProcessingError('Ukuran hasil ekstraksi arsip terlalu besar.')
            for info in files:
                safe = safe_member_name(info.filename)
                if not safe:
                    continue
                if info.file_size > MAX_EXTRACTED_TOTAL_BYTES:
                    continue
                with zf.open(info) as fp:
                    data = fp.read(MAX_EXTRACTED_TOTAL_BYTES + 1)
                if len(data) > MAX_EXTRACTED_TOTAL_BYTES:
                    continue
                add_file(safe, data)
        return out

    if lower.endswith(('.tar', '.tgz', '.tar.gz')) or 'tar' in mt:
        try:
            tf = tarfile.open(fileobj=io.BytesIO(raw), mode='r:*')
        except tarfile.TarError:
            raise FileProcessingError('File TAR tidak valid atau rusak.')
        with tf:
            members = [m for m in tf.getmembers() if m.isfile()]
            if len(members) > MAX_ARCHIVE_ENTRIES:
                raise FileProcessingError(f'Arsip berisi terlalu banyak file (maksimum {MAX_ARCHIVE_ENTRIES}).')
            if sum(m.size for m in members) > MAX_ARCHIVE_TOTAL_BYTES:
                raise FileProcessingError('Ukuran hasil ekstraksi arsip terlalu besar.')
            for member in members:
                safe = safe_member_name(member.name)
                if not safe or member.size > MAX_EXTRACTED_TOTAL_BYTES:
                    continue
                fp = tf.extractfile(member)
                if not fp:
                    continue
                data = fp.read(MAX_EXTRACTED_TOTAL_BYTES + 1)
                if len(data) > MAX_EXTRACTED_TOTAL_BYTES:
                    continue
                add_file(safe, data)
        return out

    if lower.endswith('.gz') or 'gzip' in mt:
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw), mode='rb') as gz:
                data = gz.read(MAX_EXTRACTED_TOTAL_BYTES + 1)
        except OSError:
            raise FileProcessingError('File GZIP tidak valid atau rusak.')
        if len(data) > MAX_EXTRACTED_TOTAL_BYTES:
            raise FileProcessingError('Ukuran hasil dekompresi terlalu besar.')
        add_file(filename[:-3] if filename.lower().endswith('.gz') else 'decompressed', data)
        return out

    raise FileProcessingError('Format arsip belum didukung. Gunakan ZIP, TAR, atau GZ.')


# ----------------------------------------------------------------------
# AI artifact directives ([FILE: name]) parsing & document generation
# ----------------------------------------------------------------------
_OPEN_RE = re.compile(r'\[(FILE|ZIP)\s*:\s*([^\]\r\n]+)\]', re.IGNORECASE)


def _close_re(tag):
    return re.compile(r'\[/' + tag + r'\]', re.IGNORECASE)


def _strip_code_fence(text):
    text = (text or '').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'^\s*```[\w+-]*\s*\n', '', text)
    text = re.sub(r'\n```\s*$', '', text)
    return text


def _parse_artifacts_scope(text, inherited_zip=None):
    visible = []
    declarations = []
    pos = 0
    length = len(text)
    while pos < length:
        match = _OPEN_RE.search(text, pos)
        if not match:
            visible.append(text[pos:])
            break
        tag = match.group(1).upper()
        name = sanitize_filename(match.group(2).strip())
        close_match = _close_re(tag).search(text, match.end())
        if not close_match:
            visible.append(text[pos:match.end()])
            pos = match.end()
            continue
        visible.append(text[pos:match.start()])
        inner = text[match.end():close_match.start()]
        pos = close_match.end()
        if tag == 'ZIP':
            if inherited_zip:
                continue
            zip_name = name if name.lower().endswith('.zip') else name + '.zip'
            _inner_visible, inner_decls = _parse_artifacts_scope(inner, inherited_zip=zip_name)
            for decl in inner_decls:
                decl['zip'] = zip_name
                declarations.append(decl)
        else:
            declarations.append({
                'name': name,
                'content': inner,
                'zip': inherited_zip,
            })
    return ''.join(visible), declarations


def _parse_markdown_table(text):
    lines = [line.strip() for line in text.splitlines() if '|' in line]
    if len(lines) < 2:
        return None
    rows = []
    separator_idx = None
    for idx, line in enumerate(lines):
        if re.match(r'^\s*\|?[\s:|-]+\|?\s*$', line) and '-' in line:
            if separator_idx is None:
                separator_idx = idx
            continue
        stripped = line.strip()
        if stripped.startswith('|'):
            stripped = stripped[1:]
        if stripped.endswith('|'):
            stripped = stripped[:-1]
        cells = [cell.strip() for cell in re.split(r'(?<!\\)\|', stripped)]
        cells = [cell.replace('\\|', '|') for cell in cells]
        if cells:
            rows.append(cells)
    if not rows:
        return None
    if separator_idx is not None and len(rows) < 1:
        return None
    return rows


def _parse_table_data(text):
    text = _strip_code_fence(text).strip()
    if not text:
        return [['']]
    # JSON
    if text[0] in '[{':
        try:
            obj = json.loads(text)
            if isinstance(obj, list) and obj and all(isinstance(row, dict) for row in obj):
                headers = []
                for row in obj:
                    for key in row:
                        if key not in headers:
                            headers.append(key)
                rows = [headers]
                for row in obj:
                    rows.append(['' if row.get(h) is None else str(row.get(h)) for h in headers])
                return rows[:MAX_GENERATED_ROWS]
            if isinstance(obj, list) and obj and all(isinstance(row, (list, tuple)) for row in obj):
                return [[str(c) for c in row][:MAX_GENERATED_COLS] for row in obj][:MAX_GENERATED_ROWS]
            if isinstance(obj, dict):
                if all(isinstance(v, list) for v in obj.values()) and obj:
                    # dict of columns -> rows of columns (simple display)
                    rows = [['Key', 'Value']]
                    for key, value in obj.items():
                        rows.append([str(key), json.dumps(value, ensure_ascii=False)])
                    return rows
                rows = [['Key', 'Value']]
                for key, value in obj.items():
                    rows.append([str(key), '' if value is None else str(value)])
                return rows
        except Exception:
            pass
    # Markdown table
    if '|' in text:
        table = _parse_markdown_table(text)
        if table and len(table) >= 1:
            widths = {}
            for row in table:
                for i, cell in enumerate(row):
                    widths[i] = max(widths.get(i, 0), len(cell))
            if len(table) > 1 or (len(table) == 1 and widths.get(0, 0) > 0):
                return [[c for c in row][:MAX_GENERATED_COLS] for row in table][:MAX_GENERATED_ROWS]
    # CSV / TSV
    lines = [line for line in text.splitlines() if line.strip()]
    first = lines[0] if lines else ''
    if '\t' in first:
        delimiter = '\t'
    elif ';' in first and first.count(';') >= first.count(','):
        delimiter = ';'
    elif ',' in first:
        delimiter = ','
    else:
        delimiter = None
    if delimiter:
        try:
            rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
            return [[str(c) for c in row][:MAX_GENERATED_COLS] for row in rows][:MAX_GENERATED_ROWS]
        except Exception:
            pass
    rows = []
    for line in lines[:MAX_GENERATED_ROWS]:
        parts = re.split(r'\s{2,}|\t', line.strip())
        rows.append(parts[:MAX_GENERATED_COLS])
    return rows or [['']]


def _xml_safe_text(value):
    text = str(value or '')
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
    return xml_escape(text)


def _markdown_plain(text):
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', r'\1 (\2)', text)
    text = re.sub(r'`([^`]*)`', r'\1', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    text = re.sub(r'__([^_]+)__', r'\1', text)
    text = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'\1', text)
    text = re.sub(r'^#{1,6}\s+', '', text)
    return text


def build_docx(content):
    content = _strip_code_fence(content)
    paragraphs = []
    in_code = False
    for raw_line in content.split('\n'):
        line = raw_line.rstrip()
        if line.strip().startswith('```'):
            in_code = not in_code
            continue
        if in_code:
            paragraphs.append((line, 'code'))
            continue
        heading = re.match(r'^(#{1,6})\s+(.*)$', line)
        if heading:
            level = min(len(heading.group(1)), 4)
            paragraphs.append((_markdown_plain(heading.group(2)), f'heading{level}'))
            continue
        if not line.strip():
            paragraphs.append(('', 'normal'))
            continue
        if re.match(r'^\s*[-*+]\s+', line):
            paragraphs.append(('• ' + _markdown_plain(re.sub(r'^\s*[-*+]\s+', '', line)), 'bullet'))
            continue
        if re.match(r'^\s*([-*_])\s*\1\s*\1[\s\-*_]*$', line):
            paragraphs.append(('', 'normal'))
            continue
        if '|' in line and re.match(r'^\s*\|?[\s:|-]+\|?\s*$', line) and '-' in line:
            continue
        paragraphs.append((_markdown_plain(line), 'normal'))

    def run_xml(text, bold=False, size=22, font='Calibri', color=None):
        props = [f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>']
        if bold:
            props.append('<w:b/>')
        if size:
            props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
        if color:
            props.append(f'<w:color w:val="{color}"/>')
        return (
            f'<w:r><w:rPr>{"".join(props)}</w:rPr>'
            f'<w:t xml:space="preserve">{_xml_safe_text(text)}</w:t></w:r>'
        )

    body_parts = []
    for text, style in paragraphs:
        if style.startswith('heading'):
            level = int(style.replace('heading', ''))
            size = {1: 36, 2: 30, 3: 26, 4: 24}.get(level, 24)
            paras = f'<w:p><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr>{run_xml(text, True, size, color="2B2140")}</w:p>'
        elif style == 'code':
            paras = f'<w:p><w:pPr><w:shd w:val="clear" w:fill="F3F0F7"/></w:pPr>{run_xml(text or " ", False, 18, "Consolas")}</w:p>'
        elif style == 'bullet':
            paras = f'<w:p><w:pPr><w:ind w:left="360" w:hanging="220"/></w:pPr>{run_xml(text, False, 22)}</w:p>'
        else:
            paras = f'<w:p>{run_xml(text, False, 22) if text else ""}</w:p>'
        body_parts.append(paras)

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>' + ''.join(body_parts) +
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
        '</w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '</Relationships>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types)
        zf.writestr('_rels/.rels', rels)
        zf.writestr('word/document.xml', document)
    return out.getvalue()


def _excel_safe_cell(value):
    if value is None:
        return ''
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    stripped = text.strip()
    if re.fullmatch(r'-?\d+(?:\.\d+)?', stripped):
        try:
            number = float(stripped)
            return int(stripped) if stripped.lstrip('-').isdigit() else number
        except Exception:
            pass
    if text[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + text
    return text


def build_xlsx(content):
    rows = _parse_table_data(content)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Data'
    for r_idx, row in enumerate(rows, 1):
        if r_idx > MAX_GENERATED_ROWS:
            break
        for c_idx, value in enumerate(row[:MAX_GENERATED_COLS], 1):
            cell = ws.cell(row=r_idx, column=c_idx, value=_excel_safe_cell(value))
            if r_idx == 1:
                cell.font = Font(bold=True, color='2B2140')
    ws.freeze_panes = 'A2'
    widths = {}
    for row in rows[:200]:
        for idx, value in enumerate(row, 1):
            widths[idx] = max(widths.get(idx, 0), len(str(value or '')))
    for col_idx, width in widths.items():
        if col_idx <= MAX_GENERATED_COLS:
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(width + 2, 10), 50)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _pptx_group_tree():
    return '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree>'


def _pptx_shape(shape_id, name, text, x, y, cx, cy, size, bold=False, color='2B2140', bullet=False):
    paragraphs = []
    for line in (text or '').split('\n'):
        clean = _markdown_plain(line).strip()
        if not clean and len((text or '').split('\n')) > 1:
            continue
        ppr = ''
        if bullet:
            ppr = '<a:pPr marL="342900" indent="-228600"><a:buChar char="•"/></a:pPr>'
        paragraphs.append(
            f'<a:p>{ppr}<a:r><a:rPr lang="id-ID" sz="{size}"{" b=\"1\"" if bold else ""}>'
            f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'<a:latin typeface="Calibri"/></a:rPr><a:t>{_xml_safe_text(clean)}</a:t></a:r></a:p>'
        )
    if not paragraphs:
        paragraphs.append('<a:p/>')
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{_xml_safe_text(name)}"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>'
        f'<p:txBody><a:bodyPr wrap="square" anchor="{"ctr" if bold else "t"}"/><a:lstStyle/>'
        + ''.join(paragraphs) +
        '</p:txBody></p:sp>'
    )


def _parse_slides(content):
    content = _strip_code_fence(content)
    lines = content.split('\n')
    if any(re.match(r'^\s*---+\s*$', line) for line in lines):
        blocks = re.split(r'^\s*---+\s*$', content, flags=re.MULTILINE)
        blocks = [block.strip() for block in blocks if block.strip()]
    else:
        blocks = []
        current = []
        seen_heading = False
        for line in lines:
            if re.match(r'^#\s+', line) and seen_heading and any(x.strip() for x in current):
                blocks.append('\n'.join(current).strip())
                current = [line]
            else:
                current.append(line)
                if re.match(r'^#\s+', line):
                    seen_heading = True
        if any(x.strip() for x in current):
            blocks.append('\n'.join(current).strip())
        if not blocks:
            blocks = [content.strip() or 'Slide']
    slides = []
    for block in blocks:
        block_lines = [line for line in block.splitlines() if line.strip()]
        if not block_lines:
            continue
        title = _markdown_plain(block_lines[0])
        body_lines = []
        for line in block_lines[1:]:
            if re.match(r'^\s*---+\s*$', line):
                continue
            body_lines.append(line)
        slides.append((title, '\n'.join(body_lines)))
    return slides or [('Presentasi', '')]


def build_pptx(content):
    slides = _parse_slides(content)
    n = len(slides)
    ns = (
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
        content_types = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
            '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
            '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
            '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
        ]
        for i in range(1, n + 1):
            content_types.append(
                f'<Override PartName="/ppt/slides/slide{i}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            )
        content_types.append('</Types>')
        zf.writestr('[Content_Types].xml', ''.join(content_types))

        zf.writestr(
            '_rels/.rels',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="ppt/presentation.xml"/>'
            '</Relationships>',
        )
        pres_rels = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
        ]
        sld_ids = []
        for i in range(1, n + 1):
            pres_rels.append(
                f'<Relationship Id="rId{i + 1}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                f'Target="slides/slide{i}.xml"/>'
            )
            sld_ids.append(f'<p:sldId id="{255 + i}" r:id="rId{i + 1}"/>')
        pres_rels.append('</Relationships>')
        zf.writestr('ppt/_rels/presentation.xml.rels', ''.join(pres_rels))

        zf.writestr(
            'ppt/presentation.xml',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:presentation {ns}>'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            f'<p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst>'
            '<p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>'
            '<p:notesSz cx="6858000" cy="9144000"/>'
            '</p:presentation>',
        )

        zf.writestr(
            'ppt/slideMasters/slideMaster1.xml',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:sldMaster {ns}>'
            f'<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
            'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
            '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles>'
            '</p:sldMaster>',
        )
        zf.writestr(
            'ppt/slideMasters/_rels/slideMaster1.xml.rels',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
            '</Relationships>',
        )
        zf.writestr(
            'ppt/slideLayouts/slideLayout1.xml',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:sldLayout {ns} type="blank" preserve="1">'
            f'<p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
            '</p:sldLayout>',
        )
        zf.writestr(
            'ppt/slideLayouts/_rels/slideLayout1.xml.rels',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
            '</Relationships>',
        )
        zf.writestr(
            'ppt/theme/theme1.xml',
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Office Theme">'
            '<a:themeElements>'
            '<a:clrScheme name="Office">'
            '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
            '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
            '<a:dk2><a:srgbClr val="1F497D"/></a:dk2>'
            '<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
            '<a:accent1><a:srgbClr val="4F81BD"/></a:accent1>'
            '<a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
            '<a:accent3><a:srgbClr val="9BBB59"/></a:accent3>'
            '<a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
            '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5>'
            '<a:accent6><a:srgbClr val="F79646"/></a:accent6>'
            '<a:hlink><a:srgbClr val="0000FF"/></a:hlink>'
            '<a:folHlink><a:srgbClr val="800080"/></a:folHlink>'
            '</a:clrScheme>'
            '<a:fontScheme name="Office">'
            '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
            '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
            '</a:fontScheme>'
            '<a:fmtScheme name="Office">'
            '<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
            '<a:lnStyleLst><a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln><a:ln w="25400" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln><a:ln w="38100" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln></a:lnStyleLst>'
            '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
            '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
            '</a:fmtScheme>'
            '</a:themeElements>'
            '</a:theme>',
        )

        for i, (title, body) in enumerate(slides, 1):
            shape_title = _pptx_shape(2, 'Title', title, 609600, 457200, 10972800, 914400, 2800, bold=True)
            shapes = [shape_title]
            if body.strip():
                body_lines = []
                for line in body.splitlines():
                    stripped = line.strip()
                    if re.match(r'^#{1,6}\s+', stripped):
                        stripped = _markdown_plain(stripped)
                    elif re.match(r'^[-*+]\s+', stripped):
                        stripped = re.sub(r'^[-*+]\s+', '', stripped)
                    if stripped:
                        body_lines.append(stripped)
                body_text = '\n'.join(body_lines)
                shape_body = _pptx_shape(3, 'Content', body_text, 609600, 1600200, 10972800, 4572000, 1800, bullet=True)
                # join lines as separate paragraphs with bullets
                shapes.append(shape_body)
            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<p:sld {ns}>'
                f'<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{"".join(shapes)}</p:spTree></p:cSld>'
                '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
                '</p:sld>'
            )
            zf.writestr(f'ppt/slides/slide{i}.xml', slide_xml)
            zf.writestr(
                f'ppt/slides/_rels/slide{i}.xml.rels',
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                '</Relationships>',
            )
    return out.getvalue()


def _pdf_inline(text):
    text = _xml_safe_text(text)
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', r'<link href="\2" color="#6B4F8A">\1</link>', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'__([^_]+)__', r'<b>\1</b>', text)
    text = re.sub(r'`([^`]+)`', r'<font face="Courier">\1</font>', text)
    return text


def build_pdf(content):
    content = _strip_code_fence(content)
    styles = getSampleStyleSheet()
    heading1 = ParagraphStyle('Heading1AI', parent=styles['Heading1'], fontName='Helvetica-Bold', fontSize=18, leading=22, textColor=colors.HexColor('#2B2140'), spaceAfter=8)
    heading2 = ParagraphStyle('Heading2AI', parent=styles['Heading2'], fontName='Helvetica-Bold', fontSize=14, leading=18, textColor=colors.HexColor('#6B4F8A'), spaceBefore=10, spaceAfter=6)
    heading3 = ParagraphStyle('Heading3AI', parent=styles['Heading3'], fontName='Helvetica-Bold', fontSize=12, leading=16, textColor=colors.HexColor('#2B2140'), spaceBefore=8, spaceAfter=4)
    normal = ParagraphStyle('NormalAI', parent=styles['BodyText'], fontName='Helvetica', fontSize=10, leading=14, spaceAfter=5)
    bullet = ParagraphStyle('BulletAI', parent=normal, leftIndent=14, bulletIndent=4)
    small = ParagraphStyle('SmallAI', parent=normal, fontSize=8, leading=10)
    code_style = ParagraphStyle('CodeAI', parent=normal, fontName='Courier', fontSize=8, leading=10, backColor=colors.HexColor('#F3F0F7'), borderPadding=6)

    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out, pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title='Dokumen', author='AI Chat Assistant',
    )
    story = []
    lines = content.split('\n')
    i = 0
    in_code = False
    code_lines = []

    def flush_code():
        nonlocal code_lines
        if code_lines:
            story.append(Preformatted('\n'.join(code_lines), code_style))
            story.append(Spacer(1, 4))
            code_lines = []

    while i < len(lines):
        line = lines[i].rstrip()
        if line.strip().startswith('```'):
            if in_code:
                flush_code()
                in_code = False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code_lines.append(line)
            i += 1
            continue
        if not line.strip():
            story.append(Spacer(1, 4))
            i += 1
            continue
        # markdown table
        if '|' in line and i + 1 < len(lines) and re.match(r'^\s*\|?[\s:|-]+\|?\s*$', lines[i + 1]) and '-' in lines[i + 1]:
            table_lines = []
            while i < len(lines) and '|' in lines[i]:
                table_lines.append(lines[i])
                i += 1
            rows = _parse_markdown_table('\n'.join(table_lines)) or []
            if rows:
                data = []
                for row in rows[:60]:
                    data.append([Paragraph(_pdf_inline(cell), small) for cell in row[:8]])
                table = Table(data, repeatRows=1)
                table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#EAE4F2')),
                    ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#D6CEE2')),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 4),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ]))
                story.append(table)
                story.append(Spacer(1, 6))
            continue
        heading = re.match(r'^(#{1,6})\s+(.*)$', line)
        if heading:
            level = len(heading.group(1))
            style = heading1 if level == 1 else (heading2 if level == 2 else heading3)
            story.append(Paragraph(_pdf_inline(_markdown_plain(heading.group(2))), style))
            i += 1
            continue
        if re.match(r'^\s*[-*+]\s+', line):
            text = re.sub(r'^\s*[-*+]\s+', '', line)
            story.append(Paragraph(_pdf_inline(_markdown_plain(text)), bullet, bulletText='•'))
            i += 1
            continue
        if re.match(r'^\s*([-*_])\s*\1\s*\1[\s\-*_]*$', line):
            story.append(Spacer(1, 8))
            i += 1
            continue
        story.append(Paragraph(_pdf_inline(_markdown_plain(line)), normal))
        i += 1
    flush_code()
    if not story:
        story.append(Paragraph('Dokumen kosong.', normal))
    doc.build(story)
    return out.getvalue()


def _build_file_bytes(name, content):
    ext = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
    content = (content or '').lstrip('\n')
    if ext == '.docx':
        return build_docx(content)
    if ext == '.xlsx':
        return build_xlsx(content)
    if ext == '.pptx':
        return build_pptx(content)
    if ext == '.pdf':
        return build_pdf(content)
    if ext == '.zip':
        # A plain [FILE: x.zip] block cannot contain binary data; treat as JSON mapping if possible.
        try:
            obj = json.loads(content)
            if isinstance(obj, dict) and obj:
                files = []
                for key, value in obj.items():
                    value_text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
                    files.append({'name': sanitize_filename(str(key)), 'data': value_text.encode('utf-8')})
                return create_zip(files)
        except Exception:
            pass
        return create_zip([{'name': 'catatan.txt', 'data': content.encode('utf-8')}])
    return content.encode('utf-8')


def parse_and_build_artifacts(content):
    """Parse [FILE] / [ZIP] directives and build downloadable files.

    Returns {'clean_text': str, 'files': [dict], 'warnings': [str]}.
    """
    clean_text, declarations = _parse_artifacts_scope(content or '')
    clean_text = clean_text.strip()
    warnings = []
    generated = []
    zip_groups = {}
    direct = []
    for decl in declarations:
        if decl.get('zip'):
            zip_groups.setdefault(decl['zip'], []).append(decl)
        else:
            direct.append(decl)

    def build_one(name, body):
        safe_name = sanitize_filename(name)
        if not safe_name:
            safe_name = 'file.txt'
        try:
            data = _build_file_bytes(safe_name, body)
            mt = guess_mimetype(safe_name)
            return {
                'name': safe_name,
                'mimetype': mt,
                'category': get_category(safe_name, mt),
                'data': data,
                'size': len(data),
            }
        except Exception as exc:  # noqa: BLE001
            warnings.append(f'Gagal membuat file {safe_name}: {exc}')
            return None

    for decl in direct:
        built = build_one(decl['name'], decl['content'])
        if built:
            generated.append(built)

    for zip_name, group in zip_groups.items():
        child_files = []
        for decl in group:
            built = build_one(os.path.basename(decl['name']), decl['content'])
            if built:
                child_files.append({'name': built['name'], 'data': built['data']})
        if child_files:
            try:
                zdata = create_zip(child_files)
                safe_zip = sanitize_filename(zip_name)
                if not safe_zip.lower().endswith('.zip'):
                    safe_zip += '.zip'
                generated.append({
                    'name': safe_zip,
                    'mimetype': 'application/zip',
                    'category': 'archive',
                    'data': zdata,
                    'size': len(zdata),
                })
            except Exception as exc:  # noqa: BLE001
                warnings.append(f'Gagal membuat arsip {zip_name}: {exc}')

    used = set()
    for item in generated:
        base, ext = os.path.splitext(item['name'])
        candidate = item['name']
        idx = 1
        while candidate.lower() in used:
            candidate = f'{base} ({idx}){ext}'
            idx += 1
        used.add(candidate.lower())
        item['name'] = candidate

    if not clean_text and generated:
        names = ', '.join(item['name'] for item in generated)
        clean_text = f'File berhasil dibuat: {names}.'
    return {'clean_text': clean_text, 'files': generated, 'warnings': warnings}


def encode_file_data(raw):
    return base64.b64encode(raw or b'').decode('ascii')
