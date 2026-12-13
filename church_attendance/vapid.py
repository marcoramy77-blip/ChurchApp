"""مفاتيح الإشعارات (VAPID): بتتولّد لوحدها أول مرة وتتحفظ في ملف جنب manage.py، فمفيش حاجة تتعمل يدوي.
لو حطيت VAPID_PUBLIC_KEY و VAPID_PRIVATE_KEY في .env بيتستخدموا هم بدل الملف."""
import base64
import json
import os


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


def generate_keys():
    """بيرجّع (public, private) بصيغة base64url اللي pywebpush والمتصفح بيفهموها."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    private = _b64(key.private_numbers().private_value.to_bytes(32, 'big'))
    public = _b64(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    return public, private


def _read(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('public') and data.get('private'):
            return data['public'], data['private']
    except (OSError, ValueError, AttributeError):
        pass
    return None


def load_or_create(path):
    """بيقرا المفاتيح من الملف، ولو مش موجود بيولّدهم ويحفظهم. أي فشل بيرجّع ('', '') من غير ما يوقع الموقع."""
    found = _read(path)
    if found:
        return found
    try:
        public, private = generate_keys()
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # EXCL: لو عملية تانية سبقتنا مبنكتبش فوقها
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump({'public': public, 'private': private}, fh)
        return public, private
    except FileExistsError:
        return _read(path) or ('', '')
    except Exception:  # noqa: BLE001 - مكتبة cryptography ناقصة أو الفولدر للقراءة بس
        return '', ''
