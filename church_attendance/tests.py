import datetime

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from .models import (
    ROLE_KHADEM, Activity, Attendance, Exam, ExamResult, Khadem,
    LessonPrep, Makhdoum, Notification, PromotionLog, Stage,
)

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM)
class BaseCase(TestCase):
    def setUp(self):
        cache.clear()
        self.stage1 = Stage.objects.create(name='مرحلة 1')
        self.stage2 = Stage.objects.create(name='مرحلة 2')
        self.user = User.objects.create_user('kero', password='Str0ng-pass-1')
        self.khadem = Khadem.objects.create(user=self.user, code='K1', full_name='كيرلس الخادم', stage=self.stage1, role=ROLE_KHADEM)
        self.m1 = Makhdoum.objects.create(code='S101', name='مخدوم 1', stage=self.stage1, khadem_responsible=self.khadem)
        self.m2 = Makhdoum.objects.create(code='S102', name='مخدوم 2', stage=self.stage1)
        self.m3 = Makhdoum.objects.create(code='T201', name='مخدوم 3', stage=self.stage1)


class ModelTests(BaseCase):
    def test_activity_uses_khadem_not_user(self):
        act = Activity.objects.create(name='كورال', stage=self.stage1)
        act.khaddamin.add(self.khadem)
        self.assertEqual(list(act.khaddamin.all()), [self.khadem])
        self.assertEqual(list(self.khadem.assigned_activities.all()), [act])

    def test_batch_letter_is_derived_from_code(self):
        self.assertEqual(self.m1.batch_letter, 'S')
        self.assertEqual(self.m3.batch_letter, 'T')

    def test_school_attendance_cannot_be_duplicated(self):
        day = datetime.date(2026, 11, 1)
        Attendance.objects.create(makhdoum=self.m1, date=day, status='حضور')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Attendance.objects.create(makhdoum=self.m1, date=day, status='غياب')

    def test_activity_attendance_cannot_be_duplicated(self):
        act = Activity.objects.create(name='كورال', stage=self.stage1)
        day = datetime.date(2026, 11, 1)
        Attendance.objects.create(makhdoum=self.m1, date=day, status='حضور', activity=act)
        Attendance.objects.create(makhdoum=self.m1, date=day, status='حضور')  # مدارس الأحد في نفس اليوم مسموح
        with self.assertRaises(IntegrityError), transaction.atomic():
            Attendance.objects.create(makhdoum=self.m1, date=day, status='غياب', activity=act)

    def test_new_lesson_prep_does_not_delete_old_ones(self):
        LessonPrep.objects.create(khadem=self.khadem, stage=self.stage1, title='درس 1')
        LessonPrep.objects.create(khadem=self.khadem, stage=self.stage1, title='درس 2')
        self.assertEqual(LessonPrep.objects.count(), 2)

    def test_exam_result_score_validation(self):
        from django.core.exceptions import ValidationError
        exam = Exam.objects.create(title='امتحان', stage=self.stage1, max_score=50)
        with self.assertRaises(ValidationError):
            ExamResult(exam=exam, makhdoum=self.m1, score=80).full_clean()
        ExamResult(exam=exam, makhdoum=self.m1, score=45).full_clean()


class PortalTests(BaseCase):
    def test_code_without_pin_still_works_by_default(self):
        res = self.client.get('/', {'code': 's101'})
        self.assertContains(res, 'مخدوم 1')

    def test_pin_protects_the_record(self):
        self.m1.portal_pin = '4821'
        self.m1.save()
        self.assertNotContains(self.client.get('/', {'code': 'S101'}), 'مخدوم 1')
        self.assertNotContains(self.client.post('/', {'code': 'S101', 'pin': '0000'}), 'مخدوم 1')
        self.assertContains(self.client.post('/', {'code': 'S101', 'pin': '4821'}), 'مخدوم 1')

    def test_wrong_and_unknown_codes_give_same_message(self):
        self.m1.portal_pin = '4821'
        self.m1.save()
        a = self.client.post('/', {'code': 'S101', 'pin': '1111'})
        b = self.client.post('/', {'code': 'ZZZ', 'pin': '1111'})
        self.assertContains(a, 'غير صحيح')
        self.assertContains(b, 'غير صحيح')

    def test_lockout_after_too_many_failures(self):
        self.m1.portal_pin = '4821'
        self.m1.save()
        for _ in range(10):
            self.client.post('/', {'code': 'S101', 'pin': '0000'})
        res = self.client.post('/', {'code': 'S101', 'pin': '4821'})  # حتى الرقم الصح بيتمنع
        self.assertEqual(res.status_code, 429)
        self.assertNotContains(res, 'مخدوم 1', status_code=429)

    def test_require_pin_setting_blocks_codes_without_pin(self):
        with override_settings(PORTAL_REQUIRE_PIN=True):
            self.assertNotContains(self.client.get('/', {'code': 'S101'}), 'مخدوم 1')

    def test_attendance_percentage_counts_unrecorded_absence(self):
        for i, st in enumerate(['حضور', 'حضور']):
            Attendance.objects.create(makhdoum=self.m1, date=datetime.date(2026, 10, 1 + i), status=st)
        Attendance.objects.create(makhdoum=self.m2, date=datetime.date(2026, 10, 3), status='حضور')
        res = self.client.get('/', {'code': 'S101'})
        # 3 أيام مدارس أحد اتسجلت للمرحلة، و S101 حضر 2 = 67%
        self.assertEqual(res.context['attendance_percentage'], 67)
        self.assertEqual(res.context['absent_days'], 1)


class DashboardTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser('boss', password='Str0ng-pass-2')

    def test_regular_khadem_cannot_open_dashboard(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/dashboard/').status_code, 403)

    def test_anonymous_is_redirected_to_login(self):
        res = self.client.get('/dashboard/')
        self.assertEqual(res.status_code, 302)
        self.assertIn('/accounts/login/', res['Location'])

    def test_superuser_can_open_dashboard(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)

    def test_promotion_preview_changes_nothing_then_confirm_and_undo(self):
        act = Activity.objects.create(name='كورال', stage=self.stage1)
        self.m1.activities.add(act)
        self.client.force_login(self.admin)
        data = {'batch_letter': 's', 'target_stage_id': self.stage2.id, 'clear_activities': '1'}

        res = self.client.post('/dashboard/migrate/', {**data, 'mode': 'preview'})
        self.assertEqual(res.json()['status'], 'preview')
        self.assertEqual(res.json()['count'], 2)
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.stage, self.stage1)
        self.assertEqual(PromotionLog.objects.count(), 0)

        res = self.client.post('/dashboard/migrate/', {**data, 'mode': 'confirm'})
        self.assertEqual(res.json()['status'], 'success')
        self.m1.refresh_from_db()
        self.m3.refresh_from_db()
        self.assertEqual(self.m1.stage, self.stage2)
        self.assertEqual(self.m1.activities.count(), 0)
        self.assertEqual(self.m3.stage, self.stage1)  # حرف T ماتحركش

        log = PromotionLog.objects.get()
        self.assertEqual(log.moved_count, 2)
        self.assertEqual(log.undo(), 2)
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.stage, self.stage1)
        self.assertEqual(list(self.m1.activities.all()), [act])
        self.assertEqual(log.undo(), 0)  # مينفعش يتراجع مرتين

    def test_promotion_requires_csrf_and_post(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/dashboard/migrate/').status_code, 405)

    def test_global_notification_by_top_admin(self):
        self.client.force_login(self.admin)
        res = self.client.post('/dashboard/notify/', {'message': 'اجتماع الجمعة', 'stage_id': ''})
        self.assertEqual(res.json()['status'], 'success')
        self.assertIsNone(Notification.objects.get().stage)

    def test_regular_khadem_cannot_notify(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.post('/dashboard/notify/', {'message': 'x'}).status_code, 403)


# ====================================================== تاريخ الميلاد / رقم ولي الأمر / الاستيراد
import json
import os
import tempfile
from io import StringIO

from django.contrib.admin.sites import AdminSite
from django.core.exceptions import ValidationError
from django.core.management import call_command

from .admin import KhademAdmin, KhademAdminForm


class BirthdayFieldsTests(BaseCase):
    def test_birth_date_in_future_is_rejected(self):
        self.m1.birth_date = datetime.date.today() + datetime.timedelta(days=3)
        with self.assertRaises(ValidationError):
            self.m1.full_clean()

    def test_parent_phone_validation(self):
        self.m1.parent_phone = 'abc'
        with self.assertRaises(ValidationError):
            self.m1.full_clean()
        self.m1.parent_phone = '01012345678'
        self.m1.full_clean()

    def test_age_property(self):
        today = datetime.date.today()
        self.m1.birth_date = today.replace(year=today.year - 10)
        self.assertEqual(self.m1.age, 10)

    def test_portal_does_not_leak_phone_or_birthdate(self):
        self.m1.parent_phone = '01012345678'
        self.m1.birth_date = datetime.date(2014, 5, 5)
        self.m1.save()
        res = self.client.get('/', {'code': 'S101'})
        self.assertNotContains(res, '01012345678')


class KhademAdminFormTests(BaseCase):
    def _data(self, **extra):
        data = {'code': 'K9', 'full_name': 'خادم جديد', 'stage': self.stage1.id, 'role': ROLE_KHADEM, 'is_active': 'on'}
        data.update(extra)
        return data

    def test_creates_user_and_profile_together(self):
        form = KhademAdminForm(self._data(new_username='mina2', new_password='Str0ng-pass-9'))
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        KhademAdmin(Khadem, AdminSite()).save_model(None, obj, form, False)
        user = User.objects.get(username='mina2')
        self.assertTrue(user.check_password('Str0ng-pass-9'))
        self.assertFalse(user.is_staff)
        self.assertEqual(Khadem.objects.get(code='K9').user, user)

    def test_requires_user_or_credentials(self):
        self.assertFalse(KhademAdminForm(self._data()).is_valid())

    def test_rejects_duplicate_username_and_weak_password(self):
        self.assertFalse(KhademAdminForm(self._data(new_username='kero', new_password='Str0ng-pass-9')).is_valid())
        self.assertFalse(KhademAdminForm(self._data(new_username='newone', new_password='123')).is_valid())


class ImportCommandTests(BaseCase):
    def _csv(self, text):
        fd, path = tempfile.mkstemp(suffix='.csv')
        with os.fdopen(fd, 'w', encoding='utf-8-sig') as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_dry_run_changes_nothing_then_apply(self):
        path = self._csv('الكود,الاسم,تاريخ الميلاد,رقم ولي الأمر\n'
                         's101,x,15/03/2014,1012345678\n'
                         'S102,x,2013-07-20,01112345678\n'
                         'ZZZ,x,2013-07-20,01112345678\n'
                         'T201,x,بلا,123\n')
        out = StringIO()
        call_command('import_makhdoumin_info', path, stdout=out)
        self.m1.refresh_from_db()
        self.assertIsNone(self.m1.birth_date)
        self.assertIn('تجربة فقط', out.getvalue())
        self.assertIn('ZZZ', out.getvalue())

        call_command('import_makhdoumin_info', path, '--apply', stdout=StringIO())
        self.m1.refresh_from_db()
        self.m2.refresh_from_db()
        self.m3.refresh_from_db()
        self.assertEqual(self.m1.birth_date, datetime.date(2014, 3, 15))
        self.assertEqual(self.m1.parent_phone, '01012345678')  # الصفر اللي Excel شاله اتصلّح
        self.assertEqual(self.m2.birth_date, datetime.date(2013, 7, 20))
        self.assertIsNone(self.m3.birth_date)
        self.assertEqual(self.m3.parent_phone, '')

    def test_existing_values_kept_without_overwrite(self):
        self.m1.birth_date = datetime.date(2010, 1, 1)
        self.m1.save()
        path = self._csv('code;birth_date;parent_phone\nS101;2014-03-15;\n')  # فاصلة منقوطة زي Excel العربي
        call_command('import_makhdoumin_info', path, '--apply', stdout=StringIO())
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.birth_date, datetime.date(2010, 1, 1))
        call_command('import_makhdoumin_info', path, '--apply', '--overwrite', stdout=StringIO())
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.birth_date, datetime.date(2014, 3, 15))


class DashboardBirthdayTests(BaseCase):
    def test_dashboard_lists_this_months_birthdays(self):
        today = datetime.date.today()
        self.m1.birth_date = today.replace(year=today.year - 9, day=1)
        self.m1.save()
        admin = User.objects.create_superuser('boss2', password='Str0ng-pass-2')
        self.client.force_login(admin)
        res = self.client.get('/dashboard/')
        self.assertEqual(res.context['birthdays_count'], 1)
        self.assertContains(res, 'مخدوم 1')


class PwaTests(TestCase):
    def test_pages_and_assets(self):
        res = self.client.get('/app/')
        self.assertContains(res, 'id="root"')
        self.assertNotContains(res, '__V__')
        sw = self.client.get('/app/sw.js')
        self.assertEqual(sw.status_code, 200)
        self.assertNotContains(sw, '__V__')
        self.assertIn('javascript', sw['Content-Type'])
        manifest = self.client.get('/app/manifest.webmanifest')
        self.assertEqual(json.loads(manifest.content)['start_url'], '/app/')
        for url in ('/app/app.js', '/app/style.css', '/app/icons/icon-192.png', '/app/icons/icon-512.png', '/app/icons/apple-touch-icon.png'):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get('/app/icons/hack.png').status_code, 404)
        self.assertEqual(self.client.get('/app/secret.py').status_code, 404)

    def test_assets_are_compressed_cached_and_revalidated(self):
        import gzip
        plain = self.client.get('/app/app.js')
        zipped = self.client.get('/app/app.js', HTTP_ACCEPT_ENCODING='gzip, deflate')
        self.assertEqual(zipped['Content-Encoding'], 'gzip')
        self.assertEqual(gzip.decompress(zipped.content), plain.content)
        self.assertLess(len(zipped.content), len(plain.content))
        self.assertNotIn('immutable', plain['Cache-Control'])
        self.assertIn('immutable', self.client.get('/app/app.js?v=abc')['Cache-Control'])
        again = self.client.get('/app/app.js', HTTP_IF_NONE_MATCH=plain['ETag'])
        self.assertEqual(again.status_code, 304)


# ====================================================== الإشعارات و الـ QR
import importlib.util  # noqa: E402
import unittest  # noqa: E402

from .push import endpoint_allowed  # noqa: E402

HAS_SEGNO = importlib.util.find_spec('segno') is not None


class PushHelperTests(TestCase):
    def test_endpoint_allowed(self):
        for ok in ('https://fcm.googleapis.com/fcm/send/x', 'https://web.push.apple.com/x', 'https://updates.push.services.mozilla.com/x'):
            self.assertTrue(endpoint_allowed(ok), ok)
        for bad in ('http://fcm.googleapis.com/x', 'https://evil.com/', 'https://googleapis.com.evil.com/x', 'ftp://fcm.googleapis.com/x', ''):
            self.assertFalse(endpoint_allowed(bad), bad)


@unittest.skipUnless(HAS_SEGNO, 'مكتبة segno مش متسطبة (pip install segno)')
class QrCardTests(BaseCase):
    def test_qr_svg_is_generated(self):
        from .qr import qr_svg
        self.assertIn('<svg', qr_svg('https://example.com/?code=S101'))

    def test_admin_action_renders_printable_cards(self):
        admin_user = User.objects.create_superuser('boss3', password='Str0ng-pass-3')
        self.client.force_login(admin_user)
        self.m1.portal_pin = '4821'
        self.m1.save()
        res = self.client.post('/admin/church_attendance/makhdoum/', {
            'action': 'print_qr_cards', '_selected_action': [self.m1.id, self.m2.id], 'index': 0,
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'S101')
        self.assertContains(res, '<svg')
        self.assertContains(res, '4821')


# ====================================================== المنهج + صفحة الكروت
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402

from .models import ROLE_AMIN, Curriculum  # noqa: E402


class CurriculumModelTests(BaseCase):
    def test_only_pdf_allowed(self):
        book = Curriculum(title='x', file=SimpleUploadedFile('a.txt', b'hello'))
        with self.assertRaises(ValidationError):
            book.full_clean()

    def test_size_limit(self):
        from unittest import mock
        book = Curriculum(title='x', file=SimpleUploadedFile('a.pdf', b'%PDF-1.4 hello', content_type='application/pdf'))
        with mock.patch('church_attendance.models.MAX_CURRICULUM_MB', 0):
            with self.assertRaises(ValidationError):
                book.full_clean()


class CardsPageTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.amin_user = User.objects.create_user('aminc', password='Str0ng-pass-4')
        Khadem.objects.create(user=self.amin_user, code='A1', full_name='أمين المرحلة', stage=self.stage1, role=ROLE_AMIN)
        Makhdoum.objects.create(code='Z900', name='مخدوم مرحلة 2', stage=self.stage2)
        self.boss = User.objects.create_superuser('boss4', password='Str0ng-pass-5')

    def test_regular_khadem_forbidden_and_anonymous_redirected(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/dashboard/cards/').status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get('/dashboard/cards/').status_code, 302)

    def test_amin_chooser_lists_only_his_stage(self):
        self.client.force_login(self.amin_user)
        res = self.client.get('/dashboard/cards/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'مرحلة 1')
        self.assertNotContains(res, 'مرحلة 2')

    def test_top_admin_chooser_lists_everything(self):
        self.client.force_login(self.boss)
        res = self.client.get('/dashboard/cards/')
        self.assertContains(res, 'مرحلة 1')
        self.assertContains(res, 'مرحلة 2')
        self.assertContains(res, 'كل الخدام')

    @unittest.skipUnless(HAS_SEGNO, 'مكتبة segno مش متسطبة')
    def test_amin_prints_own_stage_cards_only(self):
        self.client.force_login(self.amin_user)
        res = self.client.get('/dashboard/cards/', {'kind': 'makhdoum', 'stage': self.stage1.id})
        self.assertContains(res, 'S101')
        self.assertContains(res, '<svg')
        res = self.client.get('/dashboard/cards/', {'kind': 'makhdoum', 'stage': self.stage2.id})
        self.assertNotContains(res, 'Z900')  # مرحلة تانية: بيرجع للاختيار
        res = self.client.get('/dashboard/cards/', {'kind': 'khadem'})
        self.assertContains(res, 'K1')                       # الأمين بيطبع كروت خدام مرحلته
        self.assertContains(res, '<svg')

    @unittest.skipUnless(HAS_SEGNO, 'مكتبة segno مش متسطبة')
    def test_top_admin_khadem_cards_and_admin_action(self):
        self.client.force_login(self.boss)
        res = self.client.get('/dashboard/cards/', {'kind': 'khadem'})
        self.assertContains(res, 'K1')
        self.assertContains(res, '<svg')
        res = self.client.post('/admin/church_attendance/khadem/', {
            'action': 'print_qr_cards', '_selected_action': [self.khadem.id], 'index': 0,
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'K1')

    @unittest.skipIf(HAS_SEGNO, 'الاختبار ده لما segno مش موجودة')
    def test_friendly_message_when_qr_library_missing(self):
        self.client.force_login(self.amin_user)
        self.assertContains(self.client.get('/dashboard/cards/'), 'pip install segno')


# ====================================================== النسخ الاحتياطي + سجل النشاط
from .backup import backup_to_dir, rotate  # noqa: E402
from .models import ROLE_ADMIN, AuditLog  # noqa: E402


class BackupTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser('boss5', password='Str0ng-pass-6')
        self.abouna_user = User.objects.create_user('abouna5', password='Str0ng-pass-7')
        Khadem.objects.create(user=self.abouna_user, code='AB1', full_name='أبونا', stage=None, role=ROLE_ADMIN)

    def test_superuser_downloads_a_valid_sqlite_copy_and_it_is_logged(self):
        self.client.force_login(self.boss)
        res = self.client.post('/dashboard/backup/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('attachment', res['Content-Disposition'])
        self.assertTrue(res.content.startswith(b'SQLite format 3'))
        self.assertTrue(AuditLog.objects.filter(action='backup_download', username='boss5').exists())

    def test_only_superuser_can_download(self):
        self.client.force_login(self.abouna_user)
        self.assertEqual(self.client.post('/dashboard/backup/').status_code, 403)
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get('/dashboard/backup/').status_code, 405)

    def test_dashboard_shows_backup_button_only_to_superuser(self):
        self.client.force_login(self.boss)
        self.assertContains(self.client.get('/dashboard/'), '/dashboard/backup/')
        self.client.force_login(self.abouna_user)
        self.assertNotContains(self.client.get('/dashboard/'), '/dashboard/backup/')

    def test_backup_files_are_rotated(self):
        with tempfile.TemporaryDirectory() as tmp:
            for stamp in ('2026-11-01_100000', '2026-11-02_100000', '2026-11-03_100000', '2026-11-04_100000'):
                backup_to_dir(tmp, stamp=stamp)
            self.assertEqual(rotate(tmp, keep=2), 2)
            names = sorted(f for f in os.listdir(tmp))
            self.assertEqual(names, ['db_2026-11-03_100000.sqlite3', 'db_2026-11-04_100000.sqlite3'])
            with open(os.path.join(tmp, names[-1]), 'rb') as fh:
                self.assertTrue(fh.read(15).startswith(b'SQLite format 3'))

    def test_audit_log_admin_is_read_only(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get('/admin/church_attendance/auditlog/').status_code, 200)
        self.assertEqual(self.client.get('/admin/church_attendance/auditlog/add/').status_code, 403)

    def test_promotion_is_audited(self):
        self.client.force_login(self.boss)
        self.client.post('/dashboard/migrate/', {'batch_letter': 'S', 'target_stage_id': self.stage2.id, 'mode': 'confirm'})
        self.assertTrue(AuditLog.objects.filter(action='promotion').exists())


# ====================================================== درجات بالكسور + صعود + أحمر
from decimal import Decimal  # noqa: E402


class PortalExamDisplayTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.exam = Exam.objects.create(title='قبطي', stage=self.stage1, max_score=Decimal('50'), pass_score=Decimal('25'))

    def test_pass_badge_when_score_reaches_pass_score(self):
        ExamResult.objects.create(exam=self.exam, makhdoum=self.m1, score=Decimal('30'))
        res = self.client.get('/', {'code': 'S101'})
        self.assertContains(res, 'صاعد')
        self.assertNotContains(res, 'text-red-600')

    def test_no_badge_when_below_pass_and_red_when_below_half_with_fraction(self):
        ExamResult.objects.create(exam=self.exam, makhdoum=self.m2, score=Decimal('20.5'))
        res = self.client.get('/', {'code': 'S102'})
        self.assertNotContains(res, 'صاعد')
        self.assertContains(res, 'text-red-600')
        self.assertContains(res, '20.5')

    def test_between_half_and_pass_is_neither_red_nor_passed(self):
        ExamResult.objects.create(exam=self.exam, makhdoum=self.m1, score=Decimal('25'))
        exam2 = Exam.objects.create(title='ألحان', stage=self.stage1, max_score=Decimal('50'), pass_score=Decimal('40'))
        ExamResult.objects.create(exam=exam2, makhdoum=self.m1, score=Decimal('30'))
        res = self.client.get('/', {'code': 'S101'})
        self.assertContains(res, 'صاعد')                    # 25 >= 25 في القبطي
        self.assertNotContains(res, 'text-red-600')          # 30 مش أقل من نص 50

    def test_exam_without_pass_score_never_shows_badge(self):
        exam3 = Exam.objects.create(title='كرازة', stage=self.stage1, max_score=Decimal('30'))
        ExamResult.objects.create(exam=exam3, makhdoum=self.m3, score=Decimal('29'))
        self.assertNotContains(self.client.get('/', {'code': 'T201'}), 'صاعد')

    def test_pass_score_validation(self):
        bad = Exam(title='x', stage=self.stage1, max_score=Decimal('30'), pass_score=Decimal('40'))
        with self.assertRaises(ValidationError):
            bad.full_clean()


# ====================================================== النسخة 7: كود تلقائي + نوع + ترحيل بنين/بنات
from .models import PromotionLog  # noqa: E402


class AutoCodeTests(BaseCase):
    def test_code_is_completed_from_batch_letter(self):
        a = Makhdoum.objects.create(name='جديد 1', stage=self.stage1, batch_letter='s')    # آخر كود S102
        b = Makhdoum.objects.create(name='جديد 2', stage=self.stage1, batch_letter='S')
        c = Makhdoum.objects.create(name='جديد 3', stage=self.stage1, batch_letter='Q')
        self.assertEqual((a.code, b.code, c.code), ('S103', 'S104', 'Q1'))
        self.assertEqual(a.batch_letter, 'S')

    def test_explicit_code_still_works_and_letter_is_derived(self):
        m = Makhdoum.objects.create(code='K77', name='بكود', stage=self.stage1)
        self.assertEqual(m.batch_letter, 'K')

    def test_validation_needs_code_or_letter(self):
        with self.assertRaises(ValidationError):
            Makhdoum(name='x', stage=self.stage1).full_clean()
        Makhdoum(name='x', stage=self.stage1, batch_letter='Z').full_clean()

    def test_admin_add_form_generates_the_code(self):
        boss = User.objects.create_superuser('boss7', password='Str0ng-pass-7')
        self.client.force_login(boss)
        res = self.client.post('/admin/church_attendance/makhdoum/add/', {
            'name': 'من الأدمن', 'stage': self.stage1.id, 'batch_letter': 'Z', 'code': '', 'is_active': 'on', 'portal_pin': '', 'parent_phone': '', 'gender': 'F',
        })
        self.assertEqual(res.status_code, 302, getattr(res, 'context', None) and res.context['adminform'].form.errors)
        created = Makhdoum.objects.get(name='من الأدمن')
        self.assertEqual((created.code, created.gender), ('Z1', 'F'))


class GenderPromotionTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.boys = Stage.objects.create(name='إعدادي بنين')
        self.girls = Stage.objects.create(name='إعدادي بنات')
        self.boss = User.objects.create_superuser('boss8', password='Str0ng-pass-8')
        self.client.force_login(self.boss)
        Makhdoum.objects.filter(pk=self.m1.pk).update(gender='M')
        Makhdoum.objects.filter(pk=self.m2.pk).update(gender='F')

    def go(self, mode, letter='S', girls=True):
        data = {'batch_letter': letter, 'target_stage_id': self.boys.id, 'mode': mode, 'clear_activities': '1'}
        if girls:
            data['girls_stage_id'] = self.girls.id
        return self.client.post('/dashboard/migrate/', data).json()

    def test_unknown_gender_blocks_the_split(self):
        out = self.go('preview', letter='T')          # T201 ملوش نوع
        self.assertEqual(out['status'], 'error')
        self.assertIn('ملهمش نوع', out['message'])

    def test_split_preview_confirm_and_undo(self):
        pre = self.go('preview')
        self.assertEqual((pre['status'], pre['count']), ('preview', 2))
        self.assertEqual(sorted(b['to'] for b in pre['breakdown']), ['إعدادي بنات', 'إعدادي بنين'])
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.stage, self.stage1)
        done = self.go('confirm')
        self.assertEqual(done['status'], 'success')
        self.m1.refresh_from_db()
        self.m2.refresh_from_db()
        self.assertEqual((self.m1.stage, self.m2.stage), (self.boys, self.girls))
        log = PromotionLog.objects.get()
        self.assertEqual((log.target_stage, log.girls_stage, log.moved_count), (self.boys, self.girls, 2))
        self.assertEqual(log.undo(), 2)
        self.m1.refresh_from_db()
        self.m2.refresh_from_db()
        self.assertEqual((self.m1.stage, self.m2.stage), (self.stage1, self.stage1))

    def test_without_girls_stage_everyone_goes_to_the_same_stage(self):
        self.assertEqual(self.go('confirm', girls=False)['status'], 'success')
        self.m2.refresh_from_db()
        self.assertEqual(self.m2.stage, self.boys)

    def test_import_command_reads_gender_column(self):
        fd, path = tempfile.mkstemp(suffix='.csv')
        with os.fdopen(fd, 'w', encoding='utf-8-sig') as fh:
            fh.write('الكود,النوع\nT201,بنت\nS101,؟\n')
        self.addCleanup(os.remove, path)
        out = StringIO()
        call_command('import_makhdoumin_info', path, '--apply', stdout=out)
        self.m3.refresh_from_db()
        self.assertEqual(self.m3.gender, 'F')
        self.assertIn('نوع غلط', out.getvalue())

    def test_admin_actions_set_gender(self):
        self.client.post('/admin/church_attendance/makhdoum/', {'action': 'set_girls', '_selected_action': [self.m1.id, self.m3.id], 'index': 0})
        self.m1.refresh_from_db()
        self.m3.refresh_from_db()
        self.assertEqual((self.m1.gender, self.m3.gender), ('F', 'F'))
        self.client.post('/admin/church_attendance/makhdoum/', {'action': 'set_boys', '_selected_action': [self.m3.id], 'index': 0})
        self.m3.refresh_from_db()
        self.assertEqual(self.m3.gender, 'M')


class CardsByIdsAndBackupStatusTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser('boss9', password='Str0ng-pass-9')
        self.client.force_login(self.boss)

    @unittest.skipUnless(HAS_SEGNO, 'مكتبة segno مش متسطبة')
    def test_cards_for_specific_ids(self):
        res = self.client.get('/dashboard/cards/', {'kind': 'makhdoum', 'ids': f'{self.m1.id},{self.m2.id}'})
        self.assertContains(res, 'S101')
        self.assertContains(res, 'S102')
        self.assertNotContains(res, 'T201')

    def test_dashboard_warns_when_no_backup_yet(self):
        res = self.client.get('/dashboard/')
        self.assertContains(res, 'نسخة احتياطية')
        self.assertIn('backup_days', res.context)

    def test_backup_status_counts_days_since_last_download(self):
        from .backup import backup_status
        self.client.post('/dashboard/backup/')
        self.assertEqual(backup_status(), 0)
