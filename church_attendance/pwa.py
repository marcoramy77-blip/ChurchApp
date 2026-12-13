"""تقديم ملفات تطبيق الموبايل (PWA) من نفس الدومين: /app/

الملفات بتتقرا وتتضغط (gzip) مرة واحدة وتتحفظ في الذاكرة، والمتصفح بيخزّنها عنده
(الروابط فيها ?v=بصمة المحتوى، فأي تعديل في الملفات بيجبر التحديث تلقائي).
ده بيقلل استهلاك المعالج في الاستضافة المجانية جداً."""
import gzip
import hashlib
from pathlib import Path

from django.http import Http404, HttpResponse, HttpResponseNotModified

PWA_DIR = Path(__file__).resolve().parent / 'pwa'
ASSETS = {
    'app.js': 'application/javascript; charset=utf-8',
    'style.css': 'text/css; charset=utf-8',
    'manifest.webmanifest': 'application/manifest+json; charset=utf-8',
}
ICONS = ('icon-192.png', 'icon-512.png', 'apple-touch-icon.png')
_cache = {}


def _version():
    """بصمة لمحتوى الملفات: لما الملفات تتغير الـ service worker بيحدّث نفسه لوحده."""
    if 'v' not in _cache:
        digest = hashlib.md5()
        for path in sorted(PWA_DIR.rglob('*')):
            if path.is_file():
                digest.update(path.read_bytes())
        _cache['v'] = digest.hexdigest()[:10]
    return _cache['v']


def _entry(key, loader, content_type, compress):
    """(bytes, gzip_bytes|None, etag) محفوظين في الذاكرة."""
    if key not in _cache:
        body = loader()
        packed = gzip.compress(body, 6, mtime=0) if compress and len(body) > 600 else None
        _cache[key] = (body, packed, '"' + hashlib.md5(body).hexdigest()[:16] + '"', content_type)
    return _cache[key]


def _respond(request, entry, immutable=False):
    body, packed, etag, content_type = entry
    if request.META.get('HTTP_IF_NONE_MATCH') == etag:
        response = HttpResponseNotModified()
    else:
        use_gzip = packed is not None and 'gzip' in request.META.get('HTTP_ACCEPT_ENCODING', '')
        response = HttpResponse(packed if use_gzip else body, content_type=content_type)
        if use_gzip:
            response['Content-Encoding'] = 'gzip'
    response['ETag'] = etag
    response['Vary'] = 'Accept-Encoding'
    response['Cache-Control'] = 'public, max-age=31536000, immutable' if immutable else 'no-cache'
    response['X-Robots-Tag'] = 'noindex'
    return response


def _text_entry(name, content_type):
    def load():
        return (PWA_DIR / name).read_text(encoding='utf-8').replace('__V__', _version()).encode('utf-8')
    return _entry('page:' + name, load, content_type, True)


def index(request):
    return _respond(request, _text_entry('index.html', 'text/html; charset=utf-8'))


def service_worker(request):
    return _respond(request, _text_entry('sw.js', 'application/javascript; charset=utf-8'))


def asset(request, name):
    if name not in ASSETS:
        raise Http404
    entry = _entry('asset:' + name, lambda: (PWA_DIR / name).read_bytes(), ASSETS[name], True)
    return _respond(request, entry, immutable=bool(request.GET.get('v')))


def icon(request, name):
    if name not in ICONS:
        raise Http404
    entry = _entry('icon:' + name, lambda: (PWA_DIR / 'icons' / name).read_bytes(), 'image/png', False)
    return _respond(request, entry, immutable=False)
