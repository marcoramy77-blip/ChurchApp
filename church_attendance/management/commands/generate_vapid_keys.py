"""يولّد مفاتيح الإشعارات (VAPID) يدوي. مش ضروري: السيرفر بيولّدهم لوحده في .vapid_keys.json لو مش موجودين في .env"""
from django.core.management.base import BaseCommand

from church_attendance.vapid import generate_keys


class Command(BaseCommand):
    help = 'توليد VAPID_PUBLIC_KEY و VAPID_PRIVATE_KEY'

    def handle(self, *args, **options):
        public, private = generate_keys()
        self.stdout.write('الصق السطور دي في ملف .env (و متبعتهاش لحد):\n')
        self.stdout.write(f'VAPID_PUBLIC_KEY={public}')
        self.stdout.write(f'VAPID_PRIVATE_KEY={private}')
