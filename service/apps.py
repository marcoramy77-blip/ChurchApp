from django.apps import AppConfig
from django.db.backends.signals import connection_created


def _tune_sqlite(sender, connection, **kwargs):
    """إعدادات خفيفة تسرّع SQLite من غير ما تأثر على أمان البيانات."""
    if connection.vendor == 'sqlite':
        cursor = connection.cursor()
        cursor.execute('PRAGMA cache_size = -8000')      # 8MB كاش للصفحات
        cursor.execute('PRAGMA temp_store = MEMORY')
        cursor.execute('PRAGMA busy_timeout = 20000')    # لو الداتابيز مشغولة يستنى بدل ما يضرب خطأ locked


class ServiceConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'service'

    def ready(self):
        connection_created.connect(_tune_sqlite)
