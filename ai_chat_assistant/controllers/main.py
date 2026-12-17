# -*- coding: utf-8 -*-
import base64
import binascii
import json
import logging
import re

from odoo import fields, http
from odoo.http import request
from odoo.http.stream import content_disposition

from odoo.addons.ai_chat_assistant.services import file_service, media_service
from odoo.addons.ai_chat_assistant.services.ai_service import (
    AiChatError,
    AiChatService,
    VISION_IMAGE_MIMETYPES,
)

_logger = logging.getLogger(__name__)

COMPRESS_RE = re.compile(
    r'\b(kompres|kompresi|compress|zipkan|arsipkan|archive|jadikan\s+(satu\s+)?zip|buat(kan)?\s+(file\s+)?zip|jadi(kan)?\s+zip)\b',
    re.IGNORECASE,
)
EXTRACT_RE = re.compile(
    r'\b(ekstrak|extract|unzip|unzipkan|bongkar|buka\s+arsip|pecah\s+arsip)\b',
    re.IGNORECASE,
)


class AiChatController(http.Controller):

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _check_access(self, session_id):
        """Return the session if it exists and belongs to the current user."""
        session = request.env['ai.chat.session'].search([
            ('id', '=', int(session_id)),
            ('user_id', '=', request.env.user.id),
        ], limit=1)
        if not session:
            raise AiChatError('Sesi chat tidak ditemukan atau bukan milik Anda.')
        return session

    def _serialize_session(self, session):
        return {
            'id': session.id,
            'name': session.name or '',
            'last_activity': fields.Datetime.to_string(session.last_activity) if session.last_activity else '',
            'message_count': len(session.message_ids),
        }

    def _serialize_file(self, file_record):
        category = file_record.category or file_service.get_category(
            file_record.name, file_record.mimetype
        )
        mimetype = (file_record.mimetype or '').lower()
        is_image = category == 'image' and mimetype in VISION_IMAGE_MIMETYPES
        is_video = category == 'video' or mimetype.startswith('video/')
        is_audio = category == 'audio' or mimetype.startswith('audio/')
        file_id = file_record.id
        return {
            'id': file_id,
            'name': file_record.name or 'file',
            'mimetype': file_record.mimetype or 'application/octet-stream',
            'size': file_record.size or 0,
            'category': category,
            'direction': file_record.direction or 'upload',
            'is_image': is_image,
            'is_video': is_video,
            'is_audio': is_audio,
            'url': f'/ai_chat_assistant/file/{file_id}?download=1',
            'preview_url': (
                f'/ai_chat_assistant/file/{file_id}'
                if (is_image or is_video or is_audio) else ''
            ),
            'extracted_info': file_record.extracted_info or '',
        }

    def _serialize_message(self, message):
        attachment = message.attachment_id
        attachment_info = None
        files = [self._serialize_file(f) for f in message.file_ids]
        if attachment:
            attachment_info = {
                'id': attachment.id,
                'name': attachment.name or 'image',
                'mimetype': attachment.mimetype or 'image/png',
                'size': attachment.file_size or 0,
                'category': 'image',
                'direction': 'upload',
                'is_image': True,
                'url': f'/web/image/{attachment.id}?unique={attachment.checksum or attachment.id}',
                'preview_url': f'/web/image/{attachment.id}?unique={attachment.checksum or attachment.id}',
                'extracted_info': '',
            }
            if not files:
                files = [{
                    **attachment_info,
                    'id': f'legacy-{attachment.id}',
                }]
        return {
            'id': message.id,
            'session_id': message.session_id.id,
            'role': message.role,
            'content': message.content or '',
            'status': message.status,
            'error_message': message.error_message or '',
            'model_name': message.model_name or '',
            'prompt_tokens': message.prompt_tokens or 0,
            'completion_tokens': message.completion_tokens or 0,
            'total_tokens': message.total_tokens or 0,
            'attachment': attachment_info,
            'files': files,
        }

    def _extract_attachment_payload(self, attachment, config):
        """Validate and decode one uploaded file payload from the client."""
        if not isinstance(attachment, dict):
            raise AiChatError('Format lampiran tidak valid.')
        name = file_service.sanitize_filename(attachment.get('name') or 'file', default='file')
        mimetype = (attachment.get('mimetype') or '').lower().strip()
        data = attachment.get('data') or ''
        if isinstance(data, str) and data.startswith('data:'):
            header, _, data = data.partition(',')
            if ';' in header:
                data_mime = header[5:].split(';')[0].strip().lower()
                if data_mime and (not mimetype or mimetype == 'application/octet-stream'):
                    mimetype = data_mime
        if not isinstance(data, str) or not data.strip():
            raise AiChatError(f'Data file "{name}" kosong atau tidak valid.')
        data = ''.join(data.split())
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise AiChatError(f'Data file "{name}" tidak valid (base64 rusak).')
        if not raw:
            raise AiChatError(f'Data file "{name}" kosong atau tidak valid.')

        mimetype = file_service.guess_mimetype(name, mimetype)
        category = file_service.get_category(name, mimetype)
        if mimetype.startswith('image/') and category != 'image':
            category = 'image'
        is_image = category == 'image' and mimetype in VISION_IMAGE_MIMETYPES
        if category == 'video':
            limit_mb = config.get('max_video_mb') or 100.0
            kind = 'video'
        elif is_image:
            limit_mb = config.get('max_image_mb') or 5.0
            kind = 'gambar'
        else:
            limit_mb = config.get('max_file_mb') or 20.0
            kind = 'file'
        max_bytes = int(limit_mb * 1024 * 1024)
        if len(raw) > max_bytes:

            raise AiChatError(
                f'Ukuran {kind} "{name}" terlalu besar ({len(raw) / (1024 * 1024):.2f} MB). '
                f'Maksimum {limit_mb:g} MB.'
            )
        return {
            'name': name,
            'mimetype': mimetype,
            'category': category,
            'raw': raw,
            'size': len(raw),
        }

    def _extract_attachments(self, attachments, legacy_attachment, config):
        raw_items = []
        if legacy_attachment:
            raw_items.append(legacy_attachment)
        if attachments:
            if not isinstance(attachments, list):
                raise AiChatError('Format daftar lampiran tidak valid.')
            raw_items.extend(attachments)
        if not raw_items:
            return []
        max_files = int(config.get('max_files') or 8)
        if len(raw_items) > max_files:
            raise AiChatError(f'Maksimum {max_files} file dalam satu pesan.')
        return [self._extract_attachment_payload(item, config) for item in raw_items]

    def _extract_upload(self, payload):
        try:
            extraction = file_service.extract_content(
                payload['raw'], payload['name'], payload.get('mimetype')
            )
        except Exception as exc:  # noqa: BLE001
            _logger.warning('File extraction failed for %s: %s', payload.get('name'), exc)
            extraction = {
                'category': payload.get('category') or 'other',
                'mimetype': payload.get('mimetype'),
                'text': '',
                'info': f'Gagal mengekstrak file: {exc}',
                'entries': [],
                'error': str(exc),
            }
        return extraction

    def _save_file_records(self, message, items, direction='upload'):
        """items entries have name, mimetype, category, raw (bytes), optional extraction."""
        created = request.env['ai.chat.file'].sudo()
        for item in items:
            raw = item.get('raw') or b''
            vals = {
                'message_id': message.id,
                'name': item.get('name') or 'file',
                'mimetype': item.get('mimetype') or 'application/octet-stream',
                'size': len(raw),
                'direction': direction,
                'category': item.get('category') or file_service.get_category(
                    item.get('name') or '', item.get('mimetype') or ''
                ),
                'data': base64.b64encode(raw).decode('ascii'),
            }
            extraction = item.get('extraction')
            if extraction:
                vals['extracted_text'] = extraction.get('text') or ''
                vals['extracted_info'] = extraction.get('info') or ''
            created |= request.env['ai.chat.file'].sudo().create(vals)
        return created

    def _session_upload_files(self, session):
        return request.env['ai.chat.file'].sudo().search([
            ('message_id.session_id', '=', session.id),
            ('direction', '=', 'upload'),
        ], order='id desc')

    def _plan_file_tools(self, content, upload_payloads, session):
        """Handle explicit compress/extract requests server-side.

        Returns (generated_items, extra_context).
        """
        text = content or ''
        wants_extract = bool(EXTRACT_RE.search(text))
        wants_compress = bool(COMPRESS_RE.search(text))
        generated = []
        notes = []

        if wants_extract:
            archive_payloads = [
                p for p in upload_payloads if p.get('category') == 'archive'
            ]
            if not archive_payloads and session:
                for record in self._session_upload_files(session):
                    if (record.category or '') == 'archive':
                        archive_payloads.append({
                            'name': record.name,
                            'mimetype': record.mimetype or 'application/zip',
                            'category': 'archive',
                            'raw': b'',
                            '_record': record,
                        })
                        break
            for payload in archive_payloads:
                raw = payload.get('raw')
                if payload.get('_record') is not None:
                    data_value = payload['_record'].data
                    raw = data_value.content if hasattr(data_value, 'content') else b''
                if not raw:
                    continue
                try:
                    extracted_files = file_service.extract_archive_files(
                        raw, payload['name'], payload.get('mimetype')
                    )
                except Exception as exc:  # noqa: BLE001
                    notes.append(
                        f'Gagal mengekstrak arsip "{payload["name"]}": {exc}'
                    )
                    continue
                names = []
                for item in extracted_files:
                    generated.append({
                        'name': item['name'],
                        'mimetype': item.get('mimetype') or file_service.guess_mimetype(item['name']),
                        'category': file_service.get_category(item['name'], item.get('mimetype') or ''),
                        'raw': item['data'],
                    })
                    names.append(item['name'])
                notes.append(
                    f'File arsip "{payload["name"]}" sudah diekstrak oleh sistem menjadi {len(names)} file: '
                    + ', '.join(names)
                )

        if wants_compress and not wants_extract:
            source_payloads = list(upload_payloads)
            if not source_payloads and session:
                for record in self._session_upload_files(session):
                    if (record.category or '') == 'archive':
                        continue
                    data_value = record.data
                    raw = data_value.content if hasattr(data_value, 'content') else b''
                    if raw:
                        source_payloads.append({
                            'name': record.name,
                            'mimetype': record.mimetype or '',
                            'category': record.category or '',
                            'raw': raw,
                        })
            zip_sources = [
                {'name': payload['name'], 'data': payload['raw']}
                for payload in source_payloads
                if payload.get('raw')
            ]
            if len(zip_sources) >= 1:
                try:
                    zip_data = file_service.create_zip(zip_sources)
                    zip_name = file_service.make_zip_filename(zip_sources)
                    generated.append({
                        'name': zip_name,
                        'mimetype': 'application/zip',
                        'category': 'archive',
                        'raw': zip_data,
                    })
                    notes.append(
                        f'Sistem sudah membuat arsip ZIP "{zip_name}" berisi {len(zip_sources)} file: '
                        + ', '.join(item['name'] for item in zip_sources)
                    )
                except Exception as exc:  # noqa: BLE001
                    notes.append(f'Gagal membuat arsip ZIP: {exc}')

        return generated, '\n'.join(notes)

    def _file_raw(self, file_record):
        value = file_record.data
        if not value:
            return b''
        if hasattr(value, 'content'):
            return value.content or b''
        if isinstance(value, bytes):
            try:
                return base64.b64decode(value, validate=True)
            except (binascii.Error, ValueError):
                return value
        return b''

    def _find_media_source(self, upload_payloads, session, category, file_id=None):
        """Find an uploaded/generated media file belonging to this chat session."""
        if file_id not in (None, '', False):
            try:
                file_id = int(file_id)
            except (TypeError, ValueError):
                return None
            record = request.env['ai.chat.file'].sudo().search([
                ('id', '=', file_id),
                ('user_id', '=', request.env.user.id),
                ('message_id.session_id', '=', session.id),
            ], limit=1)
            if record:
                raw = self._file_raw(record)
                if raw:
                    return {
                        'name': record.name,
                        'mimetype': record.mimetype or '',
                        'category': record.category or category,
                        'raw': raw,
                    }
        for payload in reversed(upload_payloads or []):
            if payload.get('category') == category and payload.get('raw'):
                return payload

        records = request.env['ai.chat.file'].sudo().search([
            ('message_id.session_id', '=', session.id),
            ('user_id', '=', request.env.user.id),
        ], order='id desc')
        for record in records:
            record_category = record.category or file_service.get_category(
                record.name or '', record.mimetype or ''
            )
            if record_category != category:
                continue
            raw = self._file_raw(record)
            if raw:
                return {
                    'name': record.name,
                    'mimetype': record.mimetype or '',
                    'category': record_category,
                    'raw': raw,
                }
        return None

    def _run_media_tool(self, name, raw_args, upload_payloads, session, generated):
        """Execute a media tool and append its output to the generated file list."""
        try:
            args = json.loads(raw_args or '{}')
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'Argumen tool media bukan JSON yang valid.'}
        if not isinstance(args, dict):
            return {'ok': False, 'error': 'Argumen tool media harus berupa objek JSON.'}

        try:
            if name == 'generate_image':
                prompt = (args.get('prompt') or '').strip()
                if not prompt:
                    return {'ok': False, 'error': 'Prompt gambar tidak boleh kosong.'}
                result = media_service.generate_image(
                    prompt,
                    width=args.get('width'),
                    height=args.get('height'),
                    filename=args.get('filename'),
                )
            elif name in ('edit_image', 'edit_video'):
                category = 'image' if name == 'edit_image' else 'video'
                source = self._find_media_source(
                    upload_payloads, session, category, file_id=args.get('file_id')
                )
                if not source:
                    label = 'gambar' if category == 'image' else 'video'
                    return {
                        'ok': False,
                        'error': f'Tidak ada file {label} yang dapat diedit. Minta pengguna melampirkan {label} terlebih dahulu.',
                    }
                operations = args.get('operations') or []
                if not isinstance(operations, list) or not operations:
                    return {'ok': False, 'error': 'Daftar operasi media tidak boleh kosong.'}
                if name == 'edit_image':
                    result = media_service.edit_image(
                        source['raw'],
                        filename=source['name'],
                        operations=operations,
                        output_format=args.get('output_format'),
                        quality=args.get('quality'),
                    )
                else:
                    result = media_service.edit_video(
                        source['raw'],
                        filename=source['name'],
                        operations=operations,
                        output_format=args.get('output_format'),
                        quality=args.get('quality'),
                        mimetype=source.get('mimetype') or '',
                    )
            else:
                return {'ok': False, 'error': f'Tool media "{name}" tidak dikenal.'}
        except Exception as exc:  # noqa: BLE001
            _logger.warning('Media tool %s failed: %s', name, exc)
            return {'ok': False, 'error': str(exc) or 'Pemrosesan media gagal.'}

        raw = result.get('data') or b''
        if not raw:
            return {'ok': False, 'error': 'Tool media tidak menghasilkan file.'}
        item = {
            'name': result.get('name') or 'media',
            'mimetype': result.get('mimetype') or 'application/octet-stream',
            'category': result.get('category') or 'other',
            'raw': raw,
            'extraction': {
                'text': '',
                'info': result.get('info') or '',
            },
        }
        generated.append(item)
        return {
            'ok': True,
            'filename': item['name'],
            'mimetype': item['mimetype'],
            'category': item['category'],
            'size': len(raw),
            'info': item['extraction']['info'],
            'message': f'File "{item["name"]}" berhasil dibuat dan otomatis dilampirkan ke jawaban.',
        }

    def _maybe_autotitle(self, session, content, upload_payloads=None):
        if session.name and session.name != 'New Chat':
            return
        title = (content or '').strip().splitlines()[0] if (content or '').strip() else ''
        if not title and upload_payloads:
            title = upload_payloads[0].get('name') or ''
        title = title[:60]
        if not title:
            title = 'Analisis File'
        session.sudo().write({'name': title})

    # ------------------------------------------------------------------
    # HTTP file download / preview
    # ------------------------------------------------------------------
    @http.route('/ai_chat_assistant/file/<int:file_id>', type='http', auth='user')
    def download_file(self, file_id, download=None, **kwargs):
        file_record = request.env['ai.chat.file'].sudo().search([
            ('id', '=', file_id),
            ('user_id', '=', request.env.user.id),
        ], limit=1)
        if not file_record:
            raise request.not_found()
        data_value = file_record.data
        if data_value and hasattr(data_value, 'content'):
            raw = data_value.content
        else:
            raw = b''
        mimetype = file_record.mimetype or 'application/octet-stream'
        lowered = mimetype.lower()
        category = file_record.category or 'other'
        is_media = (
            category in ('image', 'video', 'audio')
            or lowered.startswith(('video/', 'audio/'))
        )
        inline = bool(is_media and str(download or '').lower() not in ('1', 'true', 'yes'))
        headers = [
            ('Content-Type', mimetype),
            ('Content-Disposition', content_disposition(file_record.name or 'file', 'inline' if inline else 'attachment')),
            ('X-Content-Type-Options', 'nosniff'),
            ('Cache-Control', 'private, max-age=3600'),
            ('Accept-Ranges', 'bytes'),
        ]
        range_header = request.httprequest.headers.get('Range') or ''
        match = re.match(r'bytes=(\d*)-(\d*)$', range_header.strip())
        if inline and match:
            total = len(raw)
            start_text, end_text = match.groups()
            if start_text:
                start = int(start_text)
                end = int(end_text) if end_text else total - 1
            else:
                suffix = int(end_text or 0)
                start = max(0, total - suffix)
                end = total - 1
            end = min(end, total - 1)
            if start <= end and start < total:
                chunk = raw[start:end + 1]
                headers.extend([
                    ('Content-Range', f'bytes {start}-{end}/{total}'),
                    ('Content-Length', str(len(chunk))),
                ])
                return request.make_response(chunk, headers=headers, status=206)
        headers.append(('Content-Length', str(len(raw))))
        return request.make_response(raw, headers=headers)

    # ------------------------------------------------------------------
    # RPC endpoints
    # ------------------------------------------------------------------
    @http.route('/ai_chat_assistant/config', type='jsonrpc', auth='user')
    def config(self):
        config = AiChatService(request.env).get_config()
        return {
            'max_file_mb': config.get('max_file_mb') or 20.0,
            'max_image_mb': config.get('max_image_mb') or 5.0,
            'max_video_mb': config.get('max_video_mb') or 100.0,
            'max_files': config.get('max_files') or 8,
        }

    @http.route('/ai_chat_assistant/sessions', type='jsonrpc', auth='user')
    def sessions(self):
        sessions = request.env['ai.chat.session'].search(
            [('user_id', '=', request.env.user.id)], order='last_activity desc, id desc'
        )
        return [self._serialize_session(s) for s in sessions]

    @http.route('/ai_chat_assistant/session/create', type='jsonrpc', auth='user')
    def session_create(self, name=None):
        session = request.env['ai.chat.session'].create({
            'name': (name or '').strip() or 'New Chat',
        })
        return self._serialize_session(session)

    @http.route('/ai_chat_assistant/session/delete', type='jsonrpc', auth='user')
    def session_delete(self, session_id):
        session = self._check_access(session_id)
        session.unlink()
        return {'ok': True}

    @http.route('/ai_chat_assistant/session/rename', type='jsonrpc', auth='user')
    def session_rename(self, session_id, name):
        session = self._check_access(session_id)
        name = (name or '').strip()[:120] or 'New Chat'
        session.write({'name': name})
        return self._serialize_session(session)

    @http.route('/ai_chat_assistant/messages', type='jsonrpc', auth='user')
    def messages(self, session_id):
        session = self._check_access(session_id)
        messages = request.env['ai.chat.message'].search(
            [('session_id', '=', session.id), ('user_id', '=', request.env.user.id)],
            order='id asc',
        )
        return {
            'session': self._serialize_session(session),
            'messages': [self._serialize_message(m) for m in messages],
        }

    @http.route('/ai_chat_assistant/send', type='jsonrpc', auth='user')
    def send(self, session_id=None, content='', attachment=None, attachments=None):
        content = (content or '').strip()
        service = AiChatService(request.env)
        config = service.get_config()
        try:
            upload_payloads = self._extract_attachments(attachments, attachment, config)
        except AiChatError as exc:
            return {'ok': False, 'error': exc.message, 'validation_error': True}

        if not content and not upload_payloads:
            return {
                'ok': False,
                'error': 'Tulis pesan atau lampirkan file terlebih dahulu.',
                'validation_error': True,
            }

        session = None
        try:
            if session_id:
                session = self._check_access(session_id)
            else:
                session = request.env['ai.chat.session'].create({})

            upload_items = []
            for payload in upload_payloads:
                extraction = self._extract_upload(payload)
                upload_items.append({
                    'name': payload['name'],
                    'mimetype': payload['mimetype'],
                    'category': payload['category'],
                    'raw': payload['raw'],
                    'extraction': extraction,
                })

            generated_items, tool_context = self._plan_file_tools(content, upload_payloads, session)
            media_generated = []

            def media_executor(tool_name, raw_tool_args):
                return self._run_media_tool(
                    tool_name, raw_tool_args, upload_payloads, session, media_generated
                )

            self._maybe_autotitle(session, content, upload_payloads)
            session.sudo().write({'last_activity': fields.Datetime.now()})

            user_message = request.env['ai.chat.message'].create({
                'session_id': session.id,
                'role': 'user',
                'content': content,
                'status': 'done',
            })
            if upload_items:
                self._save_file_records(user_message, upload_items, direction='upload')
                user_message.invalidate_recordset()

            result = None
            error = None
            try:
                result = service.chat_completion(
                    session,
                    extra_context=tool_context,
                    tool_executor=media_executor,
                )
            except AiChatError as exc:
                error = exc.message
            except Exception as exc:  # noqa: BLE001
                _logger.exception('Unexpected AI chat error: %s', exc)
                error = f'Terjadi kesalahan internal saat menghubungi AI: {exc}'

            generated_to_save = list(generated_items) + list(media_generated)
            assistant_content = ''
            if result is not None:
                parsed = file_service.parse_and_build_artifacts(result.get('content') or '')
                assistant_content = parsed['clean_text'] or (result.get('content') or '')
                for warning in parsed.get('warnings') or []:
                    assistant_content += f'\n\nCatatan file: {warning}'
                for generated in parsed.get('files') or []:
                    generated_to_save.append({
                        'name': generated['name'],
                        'mimetype': generated['mimetype'],
                        'category': generated['category'],
                        'raw': generated['data'],
                    })
                assistant_message = request.env['ai.chat.message'].create({
                    'session_id': session.id,
                    'role': 'assistant',
                    'content': assistant_content,
                    'status': 'done',
                    'model_name': result.get('model_name') or '',
                    'prompt_tokens': result.get('prompt_tokens') or 0,
                    'completion_tokens': result.get('completion_tokens') or 0,
                    'total_tokens': result.get('total_tokens') or 0,
                })
            else:
                assistant_message = request.env['ai.chat.message'].create({
                    'session_id': session.id,
                    'role': 'assistant',
                    'content': '',
                    'status': 'error',
                    'error_message': error or 'Terjadi kesalahan yang tidak diketahui.',
                })
            if generated_to_save:
                self._save_file_records(assistant_message, generated_to_save, direction='generated')

            session.sudo().write({'last_activity': fields.Datetime.now()})
            session.invalidate_recordset()
            user_message.invalidate_recordset()
            assistant_message.invalidate_recordset()
            return {
                'ok': result is not None,
                'error': error,
                'session': self._serialize_session(session),
                'user_message': self._serialize_message(user_message),
                'assistant_message': self._serialize_message(assistant_message),
            }
        except AiChatError as exc:
            return {'ok': False, 'error': exc.message}
