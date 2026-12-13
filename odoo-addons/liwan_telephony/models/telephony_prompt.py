# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Immutable company-owned audio. No ir.attachment/public download path exists."""
import base64
import binascii
import io
import os
import subprocess
import tempfile
import wave

from odoo import api, fields, models

from .telephony_ivr import guard_ivr_reference
from odoo.addons.liwan_api.controllers.common import ApiError

UPLOAD_BYTES = 5 * 1024 * 1024
NORMALIZED_BYTES = 1920100
_PROMPT_UPLOAD_TOKEN = object()


def _invalid_audio():
    message = 'The recording exceeds audio limits.'
    raise ValueError(message)


def normalize_prompt(env, filename, encoded):
    if not isinstance(filename, str) or len(filename) > 255 or not filename.lower().endswith(('.wav', '.mp3')):
        raise ApiError(422, 'invalid', env._('Choose a WAV or MP3 recording.'), field='filename')
    if not isinstance(encoded, str) or len(encoded) > 4 * ((UPLOAD_BYTES + 2) // 3):
        raise ApiError(422, 'invalid', env._('Recordings must be at most 5 MiB.'), field='contentBase64')
    try:
        source = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ApiError(422, 'invalid', env._('The recording is not valid base64.'), field='contentBase64') from error
    if not source or len(source) > UPLOAD_BYTES:
        raise ApiError(422, 'invalid', env._('Recordings must be at most 5 MiB.'), field='contentBase64')
    if source[:4] == b'RIFF' and source[8:12] == b'WAVE':
        media_format = 'wav'
    elif source[:3] == b'ID3' or (len(source) > 1 and source[0] == 255 and source[1] & 224 == 224):
        media_format = 'mp3'
    else:
        raise ApiError(422, 'invalid', env._('The recording must contain WAV or MP3 audio.'), field='contentBase64')
    try:
        with tempfile.TemporaryDirectory(prefix='liwan-ivr-') as directory:
            input_path, output_path = os.path.join(directory, 'source'), os.path.join(directory, 'prompt.wav')
            with open(input_path, 'wb') as handle:
                handle.write(source)
            subprocess.run([
                'ffmpeg', '-max_alloc', '67108864', '-threads', '1', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
                '-protocol_whitelist', 'file,pipe', '-f', media_format, '-i', input_path,
                '-map', '0:a:0', '-map_metadata', '-1', '-fflags', '+bitexact', '-vn', '-ac', '1', '-ar', '8000', '-c:a', 'pcm_s16le',
                '-t', '120.001', '-fs', str(NORMALIZED_BYTES), '-f', 'wav', output_path,
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            if os.path.getsize(output_path) > NORMALIZED_BYTES:
                _invalid_audio()
            with open(output_path, 'rb') as handle:
                normalized = handle.read(NORMALIZED_BYTES + 1)
        with wave.open(io.BytesIO(normalized), 'rb') as audio:
            frames = audio.getnframes()
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (1, 2, 8000, 'NONE') or not 0 < frames <= 960000:
                _invalid_audio()
            # Rewrite the WAV without ffmpeg metadata and with an exact canonical PCM header.
            pcm = audio.readframes(frames)
        output = io.BytesIO()
        with wave.open(output, 'wb') as audio:
            audio.setparams((1, 2, 8000, frames, 'NONE', 'not compressed'))
            audio.writeframes(pcm)
        return base64.b64encode(output.getvalue()), max(1, (frames * 1000 + 7999) // 8000)
    except FileNotFoundError as error:
        raise ApiError(503, 'unavailable', env._('Audio conversion is unavailable. Contact your administrator.')) from error
    except (OSError, subprocess.SubprocessError, ValueError, wave.Error, EOFError) as error:
        raise ApiError(422, 'invalid', env._('Choose a valid recording lasting at most 120 seconds.'), field='contentBase64') from error


class LiwanOSTelephonyPrompt(models.Model):
    _name = 'liwan.telephony.prompt'
    _description = 'Company IVR recording'
    _liwan_scope = 'company'
    _order = 'name, id'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    content = fields.Binary(required=True, attachment=False, groups='liwan_telephony.group_cap_telephony_manage')
    duration_ms = fields.Integer(required=True)
    _duration = models.Constraint('CHECK(duration_ms BETWEEN 1 AND 120000)', 'A recording lasts at most 120 seconds.')

    @api.model
    def _liwan_upload(self, name, filename, encoded):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ApiError(422, 'invalid', self.env._('Name must contain 1 to 80 characters.'), field='name')
        content, duration = normalize_prompt(self.env, filename, encoded)
        return self.with_context(_liwan_prompt_upload=_PROMPT_UPLOAD_TOKEN).create({'name': name.strip(), 'content': content, 'duration_ms': duration})

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('_liwan_prompt_upload') is not _PROMPT_UPLOAD_TOKEN:
            raise ApiError(403, 'forbidden', self.env._('Use the recording upload to create a recording.'))
        return super().create(vals_list)

    def write(self, vals):
        raise ApiError(422, 'invalid', self.env._('Recordings are immutable. Upload a replacement.'))

    def unlink(self):
        if self.env['liwan.telephony.queue'].with_context(active_test=False).search_count([('callback_prompt_id', 'in', self.ids)]):
            raise ApiError(422, 'invalid', self.env._('A queue callback uses this recording. Change it first.'))
        guard_ivr_reference(self, 'prompt')
        return super().unlink()
