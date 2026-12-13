"""
استيراد تواريخ الميلاد و أرقام أولياء الأمور من ملف CSV (يتعمل من Excel).

الأعمدة (بالعربي أو الإنجليزي):  الكود | تاريخ الميلاد | رقم ولي الأمر | النوع (ولد/بنت)
أي أعمدة تانية (زي الاسم) بتتتجاهل.

تجربة من غير حفظ:   python manage.py import_makhdoumin_info ملف.csv
حفظ فعلي:            python manage.py import_makhdoumin_info ملف.csv --apply
كتابة فوق الموجود:   --overwrite
"""
import csv
import datetime
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from church_attendance.models import Makhdoum

CODE_KEYS = ('code', 'الكود', 'كود المخدوم')
DATE_KEYS = ('birth_date', 'تاريخ الميلاد')
PHONE_KEYS = ('parent_phone', 'رقم ولي الأمر', 'تليفون ولي الأمر', 'رقم التليفون')
GENDER_KEYS = ('gender', 'النوع')
GENDER_VALUES = {'ولد': 'M', 'ذكر': 'M', 'ذ': 'M', 'm': 'M', 'male': 'M', 'boy': 'M', 'بنت': 'F', 'انثى': 'F', 'أنثى': 'F', 'انثي': 'F', 'f': 'F', 'female': 'F', 'girl': 'F'}
DATE_FORMATS = ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%Y/%m/%d', '%d.%m.%Y')
ARABIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


def pick(row, keys):
    for k in keys:
        if k in row and row[k] is not None:
            return row[k].strip()
    return ''


def parse_date(text):
    text = text.translate(ARABIC_DIGITS).strip()
    for fmt in DATE_FORMATS:
        try:
            value = datetime.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        return value if datetime.date(1990, 1, 1) <= value <= datetime.date.today() else None
    return None


def parse_gender(text):
    return GENDER_VALUES.get(text.strip().lower(), '')


def clean_phone(text):
    text = text.translate(ARABIC_DIGITS)
    text = re.sub(r'[\s\-().]', '', text)
    if re.fullmatch(r'1[0-9]{9}', text):   # Excel بيشيل الصفر من أول الرقم
        text = '0' + text
    return text if re.fullmatch(r'\+?[0-9]{7,19}', text) else None


class Command(BaseCommand):
    help = 'استيراد تاريخ الميلاد و رقم ولي الأمر من CSV'

    def add_arguments(self, parser):
        parser.add_argument('csv_path')
        parser.add_argument('--apply', action='store_true', help='احفظ فعلاً (من غيرها هيعمل تجربة بس)')
        parser.add_argument('--overwrite', action='store_true', help='اكتب فوق القيم الموجودة')

    def handle(self, *args, **opts):
        try:
            with open(opts['csv_path'], encoding='utf-8-sig', newline='') as fh:
                head = fh.readline()
                fh.seek(0)
                delimiter = ';' if head.count(';') > head.count(',') else ','
                rows = list(csv.DictReader(fh, delimiter=delimiter))
        except OSError as exc:
            raise CommandError(f'مش قادر أفتح الملف: {exc}')
        if not rows:
            raise CommandError('الملف فاضي.')

        stats = {'updated': 0, 'unchanged': 0, 'not_found': [], 'bad_date': [], 'bad_phone': [], 'bad_gender': [], 'skipped_existing': 0}
        with transaction.atomic():
            for row in rows:
                code = pick(row, CODE_KEYS).upper()
                if not code:
                    continue
                m = Makhdoum.objects.filter(code=code).first()
                if m is None:
                    stats['not_found'].append(code)
                    continue

                changed = []
                raw_date, raw_phone = pick(row, DATE_KEYS), pick(row, PHONE_KEYS)
                if raw_date:
                    d = parse_date(raw_date)
                    if d is None:
                        stats['bad_date'].append(code)
                    elif m.birth_date and not opts['overwrite']:
                        stats['skipped_existing'] += 1
                    elif m.birth_date != d:
                        m.birth_date = d
                        changed.append('birth_date')
                if raw_phone:
                    ph = clean_phone(raw_phone)
                    if ph is None:
                        stats['bad_phone'].append(code)
                    elif m.parent_phone and not opts['overwrite']:
                        stats['skipped_existing'] += 1
                    elif m.parent_phone != ph:
                        m.parent_phone = ph
                        changed.append('parent_phone')

                raw_gender = pick(row, GENDER_KEYS)
                if raw_gender:
                    g = parse_gender(raw_gender)
                    if not g:
                        stats['bad_gender'].append(code)
                    elif m.gender and not opts['overwrite']:
                        stats['skipped_existing'] += 1
                    elif m.gender != g:
                        m.gender = g
                        changed.append('gender')

                if changed:
                    stats['updated'] += 1
                    if opts['apply']:
                        m.save(update_fields=changed)
                else:
                    stats['unchanged'] += 1

        mode = 'تم الحفظ' if opts['apply'] else 'تجربة فقط - لم يتم حفظ أي شيء (استخدم --apply للحفظ)'
        self.stdout.write(f"{mode}")
        self.stdout.write(f"سجلات هتتحدث/اتحدثت: {stats['updated']} | من غير تغيير: {stats['unchanged']} | موجود قبل كده وتجاهلناه: {stats['skipped_existing']}")
        for label, key in (('كود مش موجود', 'not_found'), ('تاريخ غلط', 'bad_date'), ('رقم تليفون غلط', 'bad_phone'), ('نوع غلط', 'bad_gender')):
            if stats[key]:
                self.stdout.write(f"{label} ({len(stats[key])}): " + ', '.join(stats[key][:15]) + (' ...' if len(stats[key]) > 15 else ''))
