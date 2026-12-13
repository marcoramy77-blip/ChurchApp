"""نسخة احتياطية للقاعدة في فولدر backups (و بيسيب آخر عدد معين بس).

   python manage.py backup              ← نسخة جديدة + بيسيب آخر 7
   python manage.py backup --keep 14
   python manage.py backup --dir /مسار/تاني
"""
from django.core.management.base import BaseCommand

from church_attendance.backup import backup_to_dir, default_dir, rotate


class Command(BaseCommand):
    help = 'نسخة احتياطية من قاعدة البيانات'

    def add_arguments(self, parser):
        parser.add_argument('--dir', default='', help='فولدر النسخ (الافتراضي ~/backups)')
        parser.add_argument('--keep', type=int, default=7, help='عدد النسخ اللي تفضل (الافتراضي 7)')

    def handle(self, *args, **opts):
        directory = opts['dir'] or default_dir()
        path = backup_to_dir(directory)
        removed = rotate(directory, opts['keep'])
        size_kb = path.stat().st_size // 1024
        self.stdout.write(f'تم عمل نسخة احتياطية: {path} ({size_kb} KB)')
        if removed:
            self.stdout.write(f'اتمسح {removed} نسخة قديمة (بيفضل آخر {opts["keep"]}).')
        self.stdout.write('نزّل النسخة على جهازك من تاب Files (أيقونة التحميل).')
