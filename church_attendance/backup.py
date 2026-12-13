"""نسخة احتياطية من قاعدة البيانات (SQLite) بطريقة آمنة حتى لو الموقع شغال."""
import datetime
import os
import sqlite3
import tempfile
from pathlib import Path

from django.conf import settings
from django.db import connection

PREFIX = 'db_'
SUFFIX = '.sqlite3'


def default_dir():
    return Path(getattr(settings, 'BACKUP_DIR', '') or (Path.home() / 'backups'))


def _is_memory_db():
    name = str(connection.settings_dict.get('NAME', ''))
    return not name or name == ':memory:' or 'mode=memory' in name


def make_backup(dest_path):
    """بينسخ القاعدة الحالية لملف dest_path.
    - قاعدة عادية (الموقع الحقيقي): اتصال منفصل للقراءة + الـ backup API بتاع SQLite (نسخة متسقة والموقع شغال).
    - قاعدة في الذاكرة (الاختبارات بس): بنفرّغها كأوامر SQL (من غير ما نستنى أقفال)."""
    dest = sqlite3.connect(str(dest_path))
    try:
        if _is_memory_db():
            connection.ensure_connection()
            dest.executescript('\n'.join(connection.connection.iterdump()))
        else:
            source_uri = Path(str(connection.settings_dict['NAME'])).resolve().as_uri() + '?mode=ro'
            source = sqlite3.connect(source_uri, uri=True, timeout=30)
            try:
                source.backup(dest)
            finally:
                source.close()
        dest.commit()
    finally:
        dest.close()
    return Path(dest_path)


def backup_to_dir(directory=None, stamp=None):
    directory = Path(directory or default_dir())
    directory.mkdir(parents=True, exist_ok=True)
    stamp = stamp or datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')
    return make_backup(directory / f'{PREFIX}{stamp}{SUFFIX}')


def rotate(directory, keep=7):
    """بيسيب آخر keep نسخ بس و بيمسح الأقدم. بيرجّع عدد الملفات اللي اتمسحت."""
    files = sorted(Path(directory).glob(f'{PREFIX}*{SUFFIX}'))
    old = files[:-keep] if keep > 0 else files
    for f in old:
        try:
            f.unlink()
        except OSError:
            pass
    return len(old)


def temp_backup_file():
    """نسخة مؤقتة للتنزيل من المتصفح. المتصل مسؤول عن مسحها."""
    fd, path = tempfile.mkstemp(suffix=SUFFIX)
    os.close(fd)
    return make_backup(path)


def backup_status():
    """بيرجّع عدد الأيام من آخر نسخة احتياطية (ملف في فولدر النسخ أو تنزيل من لوحة التحكم). None = مفيش نسخة أبداً."""
    import time

    from .models import AuditLog
    stamps = []
    directory = default_dir()
    if directory.exists():
        stamps += [f.stat().st_mtime for f in directory.glob(f'{PREFIX}*{SUFFIX}')]
    last = AuditLog.objects.filter(action='backup_download').order_by('-created_at').values_list('created_at', flat=True).first()
    if last:
        stamps.append(last.timestamp())
    if not stamps:
        return None
    return int((time.time() - max(stamps)) // 86400)
