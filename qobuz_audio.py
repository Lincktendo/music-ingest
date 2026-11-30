"""Authenticated Qobuz audio. Account tokens remain in the library credential vault."""
import base64
import hashlib
import json
import os
import re
import threading
import time
from functools import lru_cache
from urllib.parse import unquote, urljoin, urlsplit, urlencode, parse_qs

import requests
from core import UserError
from qobuz_store import QID, allowed, response_for, FILE_LIMIT

API = 'https://www.qobuz.com/api.json/0.2/'
CONNECT = 'Estas cookies no incluyen la sesión de audio. En Fuentes → Qobuz, abrí «Exportar sesión de audio sin contraseña» y cargá el archivo generado.'


@lru_cache(maxsize=2)
def player_config(day):
    try:
        page = requests.get('https://play.qobuz.com/login', timeout=(5, 15))
        page.raise_for_status()
        script = re.search(r'src="(/resources/[^"]+/bundle\.js)"', page.text)
        if not script:
            raise ValueError()
        bundle = requests.get(urljoin(page.url, script[1]), timeout=(5, 20))
        bundle.raise_for_status()
        text = bundle.text
        config = re.search(r'production:\{api:\{appId:"(\d+)"', text)
        if not config:
            raise ValueError()
        candidates = []
        for seed, zone in re.findall(r'initialSeed\("([\w=]+)",window\.utimezone\.([a-z]+)\)', text):
            parts = re.search(r'name:"[^"]+/' + re.escape(zone.capitalize()) + r'",info:"([\w=]+)",extras:"([\w=]+)"', text)
            if parts:
                decoded = base64.b64decode((seed + parts[1] + parts[2])[:-44]).decode()
                if re.fullmatch(r'[a-fA-F0-9]{32}', decoded):
                    candidates.append(decoded)
        if not candidates:
            raise ValueError()
        oauth = re.search(r'authenticate\(\{privateKey:"([^"\s]{1,128})",code:', text)
        return config[1], list(dict.fromkeys(candidates)), oauth[1] if oauth else None
    except (requests.RequestException, ValueError, UnicodeError):
        raise UserError('Qobuz cambió la conexión de su reproductor. No se pudo iniciar el audio.') from None


def application(day):
    app_id, secret = os.getenv('QOBUZ_APP_ID'), os.getenv('QOBUZ_APP_SECRET')
    if app_id and secret:
        return app_id, [secret]
    app_id, secrets, _ = player_config(day)
    return app_id, secrets


def cookie_token(rows):
    for row in rows:
        name = row[4].lower()
        if (row[3] and row[3] <= time.time()) or name not in ('user_auth_token', 'x-user-auth-token', 'localuser', 'qobuz_user'):
            continue
        value = unquote(row[5])
        try:
            data = json.loads(value)
        except ValueError:
            data = {}
        token = (data.get('user_auth_token') or data.get('token')) if isinstance(data, dict) else None
        token = token or (value if name in ('user_auth_token', 'x-user-auth-token') else '')
        if isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9_.-]{20,2048}', token):
            return token
    return None


def cookie_authorization(rows, app_id, private_key):
    """Follow Qobuz's own SSO redirects using only the imported site cookies."""
    if not private_key:
        raise UserError('No se pudo preparar la autorización web de Qobuz.')
    url = 'https://www.qobuz.com/signin/oauth?' + urlencode({
        'ext_app_id': app_id, 'redirect_url': 'https://play.qobuz.com/discover'})
    code = None
    try:
        with requests.Session() as web:
            for domain, subs, path, expires, name, value in rows:
                if not expires or expires > time.time():
                    web.cookies.set(name, value, domain=('.' if subs else '') + domain, path=path,
                                    secure=True, expires=expires or None)
            for _ in range(8):
                parsed = urlsplit(url)
                if (parsed.scheme != 'https' or parsed.hostname not in ('www.qobuz.com', 'qobuz.com', 'play.qobuz.com')
                        or parsed.port not in (None,443) or parsed.username or parsed.password):
                    raise UserError('Qobuz devolvió una autorización fuera de su sitio.')
                if parsed.hostname == 'play.qobuz.com':
                    code = parse_qs(parsed.query).get('code_autorisation', [None])[0]
                    break
                with web.get(url, timeout=(5,15), allow_redirects=False, stream=True) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get('Location', ''))
                        continue
                    # Login/CAPTCHA pages require renewal on Qobuz itself. Never submit passwords.
                    break
            if not code or len(code) > 4096:
                raise UserError('Estas cookies no autorizaron el audio. Usá «Exportar sesión de audio sin contraseña» en Fuentes → Qobuz para incluir la sesión del reproductor.')
            with web.get(API + 'oauth/callback', params={'code': code, 'private_key': private_key},
                         headers={'X-App-Id':app_id}, timeout=(5,20), allow_redirects=False) as response:
                result = response.json() if response.status_code == 200 else {}
                token = result.get('token') if isinstance(result, dict) else None
                if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{20,2048}',token):
                    raise UserError('Qobuz no aceptó la autorización de estas cookies. Volvé a exportarlas desde su web.')
                return token
    except (requests.RequestException, ValueError):
        raise UserError('No se pudo validar la sesión de Qobuz. Volvé a intentar con cookies recientes.') from None


def request(method, app_id, token='', params=None):
    headers = {'X-App-Id': app_id}
    if token:
        headers['X-User-Auth-Token'] = token
    try:
        get = method == 'user/get'
        with requests.request('GET' if get else 'POST', API + method,
                              **({'params':params or {}} if get else {'data':params or {}}),
                              headers=headers, timeout=(5,20), allow_redirects=False) as response:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError()
            return response.status_code, data
    except (requests.RequestException, ValueError):
        raise UserError('No se pudo conectar con Qobuz. Intentá de nuevo.') from None


class QobuzAudio:
    def __init__(self, sources):
        self.sources, self.store = sources, sources.store
        self.lock = threading.RLock()
        self.urls = {}
        self.auth_error = None
        with self.store.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS qobuz_audio(id TEXT PRIMARY KEY, revision TEXT, metadata TEXT)')

    def authenticate(self, rows):
        token = cookie_token(rows)
        if not token and not any(r[4] == 'qobuz-session' and (not r[3] or r[3] > time.time()) for r in rows):
            raise UserError(CONNECT)
        app_id, _ = application(int(time.time() // 86400))
        if not token:
            _, _, key = player_config(int(time.time() // 86400))
            token = cookie_authorization(rows, app_id, key)
        code, user = request('user/get', app_id, token)
        if code != 200 or not user.get('id'):
            raise UserError('Qobuz rechazó la sesión de estas cookies. Exportá cookies nuevas desde tu sesión abierta de Qobuz.')
        session = {'token':token, 'method':'cookies'}
        return session

    def session(self):
        with self.lock:
            with self.store.lock:
                if 'qobuz' not in self.sources.index.active():
                    raise UserError('Qobuz está desactivado.')
                revision = self.sources.option('qobuz_revision', '')
                session = self.sources.vault.read('qobuz_audio_session')
                if session and session.get('method') == 'cookies':
                    return session
                rows = self.sources.vault.read('qobuz') or []
            if not rows:
                raise UserError(CONNECT)
            if self.auth_error and self.auth_error[0] == revision and self.auth_error[1] > time.monotonic():
                raise UserError(self.auth_error[2])
            try:
                session = self.authenticate(rows)
                with self.store.lock, self.store.db() as db:
                    if revision != self.sources.option('qobuz_revision', '') or 'qobuz' not in self.sources.index.active():
                        raise UserError('Las cookies de Qobuz cambiaron durante la conexión. Volvé a abrir la pista.')
                    db.execute('INSERT OR REPLACE INTO source_secrets VALUES(?,?)',
                               ('qobuz_audio_session', self.sources.vault.seal('qobuz_audio_session', session)))
                self.auth_error = None
                return session
            except UserError as error:
                self.auth_error = (revision, time.monotonic()+30, str(error))
                raise

    def file(self, ident):
        if not QID.fullmatch(ident):
            raise UserError('Pista de Qobuz inválida.')
        session = self.session()
        with self.store.lock:
            revision = self.sources.option('qobuz_revision', '')
            if session != self.sources.vault.read('qobuz_audio_session'):
                raise UserError('Las cookies de Qobuz cambiaron. Volvé a abrir la pista.')
        key = (revision, ident)
        with self.lock:
            cached = self.urls.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1], revision
        app_id, secrets = application(int(time.time() // 86400))
        for fmt in (27, 7, 6, 5):
            for secret in secrets:
                timestamp = str(time.time())
                args = {'track_id': ident[3:], 'format_id': fmt, 'intent': 'stream', 'request_ts': timestamp}
                signing = 'trackgetFileUrlformat_id' + str(fmt) + 'intentstreamtrack_id' + ident[3:] + timestamp + secret
                args['request_sig'] = hashlib.md5(signing.encode()).hexdigest()
                code, result = request('track/getFileUrl', app_id, session['token'], args)
                if code == 401:
                    import uuid
                    message = 'La sesión de audio de Qobuz venció. ' + CONNECT
                    with self.store.lock, self.store.db() as db:
                        if revision == self.sources.option('qobuz_revision', '') and session == self.sources.vault.read('qobuz_audio_session'):
                            revision = uuid.uuid4().hex
                            db.execute("DELETE FROM source_secrets WHERE name='qobuz_audio_session'")
                            db.execute('DELETE FROM qobuz_audio')
                            db.execute("INSERT OR REPLACE INTO library_options VALUES('qobuz_revision',?)", (json.dumps(revision),))
                    with self.lock:
                        self.auth_error = (revision, time.monotonic()+30, message)
                    raise UserError(message)
                if code != 200:
                    continue
                if result.get('sample') or result.get('file_type') in ('sample', 'preview'):
                    raise UserError('Qobuz solo autorizó una muestra para esta pista.')
                url = result.get('url')
                if not url:
                    if result.get('url_template') or result.get('key'):
                        raise UserError('Qobuz entregó un flujo protegido que este reproductor no puede abrir.')
                    continue
                if not allowed(url, media=True):
                    raise UserError('Qobuz devolvió una dirección de audio no reconocida.')
                mime = result.get('mime_type', '').split(';')[0]
                native = 'FLAC' if mime in ('audio/flac', 'audio/x-flac') else 'MP3' if mime in ('audio/mpeg', 'audio/mp3') else None
                if not native:
                    raise UserError('Qobuz devolvió un formato de audio no compatible.')
                result = {**result, 'native_format': native}
                with self.lock:
                    if len(self.urls) > 250:
                        self.urls.clear()
                    self.urls[key] = (time.monotonic() + 120, result)
                return result, revision
        raise UserError('Qobuz no autorizó el audio completo de esta pista para tu cuenta.')

    def get(self, ident):
        from qobuz_catalog import detail
        audio, revision = self.file(ident)
        with self.store.db() as db:
            row = db.execute('SELECT metadata FROM qobuz_audio WHERE id=? AND revision=?', (ident, json.dumps(revision))).fetchone()
        if row:
            cached = json.loads(row[0])
            if cached.get('native_format') == audio['native_format']:
                return cached
        meta = detail(self.store.catalog, 'song', ident[3:])
        if not meta:
            raise UserError('No se pudieron cargar los datos de esta pista de Qobuz.')
        duration = float(audio.get('duration') or 0)
        if duration and duration + 5 < float(meta.get('duration') or 0):
            raise UserError('Qobuz entregó una muestra en lugar de la pista completa.')
        track = {**meta, 'id': ident, 'reference': False, 'native_format': audio['native_format'],
                 'qobuz_audio': True, 'bit_depth': audio.get('bit_depth'),
                 'sample_rate': round(float(audio.get('sampling_rate') or 0) * (1000 if float(audio.get('sampling_rate') or 0) < 1000 else 1))}
        with self.store.lock, self.store.db() as db:
            if revision != self.sources.option('qobuz_revision', ''):
                raise UserError('La sesión de Qobuz cambió. Volvé a abrir la pista.')
            db.execute('INSERT OR REPLACE INTO qobuz_audio VALUES(?,?,?)', (ident, json.dumps(revision), json.dumps(track)))
        return track

    def download(self, ident, path, progress):
        audio, revision = self.file(ident)
        expected = audio['native_format'].lower()
        if path.suffix != '.' + expected:
            raise UserError('Cambió el formato que ofrece Qobuz. Volvé a abrir la pista.')
        received = 0
        with response_for(audio['url'], [], media=True) as response, path.open('xb') as out:
            length = int(response.headers.get('Content-Length') or 0)
            started = time.monotonic()
            if length > FILE_LIMIT:
                raise UserError('Esta pista supera el límite de 300 MB.')
            for chunk in response.iter_content(262144):
                received += len(chunk)
                if received > FILE_LIMIT or time.monotonic() - started > 600 or self.store.stop_event.is_set():
                    raise UserError('La descarga de Qobuz se interrumpió. Podés reintentarla.')
                out.write(chunk)
                if length:
                    progress(min(95, received * 95 / length))
            if length and length != received:
                raise UserError('Qobuz entregó un archivo incompleto.')
        if revision != self.sources.option('qobuz_revision', ''):
            path.unlink(missing_ok=True)
            raise UserError('La sesión de Qobuz cambió durante la descarga.')
