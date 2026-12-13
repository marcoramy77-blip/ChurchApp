"""فحص جاهزية الإشعارات: المفاتيح، المكتبة، و هل السيرفر يقدر يوصل لخدمات الإشعارات."""
import urllib.error
import urllib.request

from django.conf import settings
from django.core.management.base import BaseCommand

from church_attendance.models import PushSubscription
from church_attendance.push import push_enabled

HOSTS = [
    ('أندرويد / Chrome', 'https://fcm.googleapis.com/'),
    ('Firefox', 'https://updates.push.services.mozilla.com/'),
    ('آيفون / Safari', 'https://web.push.apple.com/'),
]


class Command(BaseCommand):
    help = 'فحص جاهزية الإشعارات'

    def handle(self, *args, **options):
        self.stdout.write(f"المفاتيح موجودة: {'نعم' if settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY else 'لا'}")
        try:
            import pywebpush  # noqa: F401
            self.stdout.write('مكتبة pywebpush: متسطبة')
        except ImportError:
            self.stdout.write('مكتبة pywebpush: مش متسطبة  (pip install pywebpush)')
        self.stdout.write(f"الإشعارات شغالة: {'نعم' if push_enabled() else 'لا'}")
        self.stdout.write(f'عدد الأجهزة المشتركة: {PushSubscription.objects.count()}')
        for label, url in HOSTS:
            try:
                urllib.request.urlopen(url, timeout=8)
                self.stdout.write(f'{label}: ✅ الوصول شغال')
            except urllib.error.HTTPError as exc:
                self.stdout.write(f'{label}: ✅ الوصول شغال (رد السيرفر {exc.code})')
            except Exception as exc:  # noqa: BLE001
                self.stdout.write(f'{label}: ❌ مش قادر يوصل ({type(exc).__name__}) - غالباً الحساب المجاني بيمنعه')
