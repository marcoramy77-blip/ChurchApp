import io
import tempfile

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from church_attendance.models import (
    ROLE_ADMIN, ROLE_AMIN, ROLE_KHADEM, Activity, Attendance, EftikadRecord,
    FinancialRecord, Khadem, LessonPrep, Makhdoum, Stage,
)

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


def png(name='a.png'):
    buf = io.BytesIO()
    Image.new('RGB', (10, 10), 'red').save(buf, 'PNG')
    return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')


def make_khadem(username, stage, role=ROLE_KHADEM, code=None, active=True):
    user = User.objects.create_user(username, password='Str0ng-pass-1')
    return Khadem.objects.create(user=user, code=code or username.upper(), full_name=username, stage=stage, role=role, is_active=active)


@override_settings(CACHES=LOCMEM, MEDIA_ROOT=tempfile.mkdtemp())
class ApiBase(TestCase):
    def setUp(self):
        cache.clear()
        self.stage1 = Stage.objects.create(name='مرحلة 1')
        self.stage2 = Stage.objects.create(name='مرحلة 2')
        self.k1 = make_khadem('kero', self.stage1)
        self.k2 = make_khadem('mina', self.stage1)
        self.amin = make_khadem('amin', self.stage1, role=ROLE_AMIN)
        self.amin2 = make_khadem('amin2', self.stage2, role=ROLE_AMIN)
        self.abouna = make_khadem('abouna', self.stage1, role=ROLE_ADMIN)
        self.m1 = Makhdoum.objects.create(code='S101', name='مخدوم 1', stage=self.stage1, khadem_responsible=self.k1)
        self.m2 = Makhdoum.objects.create(code='S102', name='مخدوم 2', stage=self.stage1, khadem_responsible=self.k2)
        self.m_other = Makhdoum.objects.create(code='X900', name='مخدوم مرحلة تانية', stage=self.stage2)
        self.act = Activity.objects.create(name='كورال', stage=self.stage1)
        self.act.khaddamin.add(self.k1)
        self.act.members.add(self.m1, self.m2)
        self.api = APIClient()

    def as_(self, khadem):
        self.api.force_authenticate(user=khadem.user)
        return self.api


class AuthTests(ApiBase):
    def test_anonymous_gets_401(self):
        self.assertEqual(APIClient().get('/api/makhdomeen/').status_code, 401)

    def test_login_returns_token_stage_and_activities(self):
        res = APIClient().post('/api-token-auth/', {'username': 'kero', 'password': 'Str0ng-pass-1'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()['token'])
        self.assertEqual(res.json()['stage']['name'], 'مرحلة 1')
        self.assertEqual([a['name'] for a in res.json()['activities']], ['كورال'])

    def test_wrong_password(self):
        res = APIClient().post('/api-token-auth/', {'username': 'kero', 'password': 'bad'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_inactive_khadem_cannot_login(self):
        make_khadem('gone', self.stage1, active=False)
        res = APIClient().post('/api-token-auth/', {'username': 'gone', 'password': 'Str0ng-pass-1'}, format='json')
        self.assertEqual(res.status_code, 403)

    def test_plain_user_without_khadem_profile_is_rejected(self):
        User.objects.create_user('nobody', password='Str0ng-pass-1')
        res = APIClient().post('/api-token-auth/', {'username': 'nobody', 'password': 'Str0ng-pass-1'}, format='json')
        self.assertEqual(res.status_code, 403)

    def test_login_is_throttled(self):
        for _ in range(10):
            APIClient().post('/api-token-auth/', {'username': 'kero', 'password': 'bad'}, format='json')
        res = APIClient().post('/api-token-auth/', {'username': 'kero', 'password': 'Str0ng-pass-1'}, format='json')
        self.assertEqual(res.status_code, 429)


class ScopeTests(ApiBase):
    def test_khadem_sees_whole_stage_not_other_stages_and_no_pin(self):
        self.m1.portal_pin = '1234'
        self.m1.save()
        res = self.as_(self.k1).get('/api/makhdomeen/')
        self.assertEqual(sorted(m['code'] for m in res.json()), ['S101', 'S102'])  # من غير ما نحدد الخادم المسئول
        self.assertNotIn('portal_pin', res.json()[0])
        self.assertEqual(sorted(m['code'] for m in self.as_(self.k2).get('/api/makhdomeen/').json()), ['S101', 'S102'])

    def test_khadem_without_stage_sees_nothing(self):
        lonely = make_khadem('lonely', None)
        self.assertEqual(self.as_(lonely).get('/api/makhdomeen/').json(), [])
    def test_amin_sees_stage_and_abouna_sees_all(self):
        self.assertEqual(len(self.as_(self.amin).get('/api/makhdomeen/').json()), 2)
        self.assertEqual([m['code'] for m in self.as_(self.amin2).get('/api/makhdomeen/').json()], ['X900'])
        self.assertEqual(len(self.as_(self.abouna).get('/api/makhdomeen/').json()), 3)


class AttendanceTests(ApiBase):
    def test_cannot_mark_makhdoum_of_another_stage(self):
        res = self.as_(self.k1).post('/api/attendance/', {'makhdoum_id': self.m_other.id, 'date': '2026-11-01', 'status': 'حضور'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(Attendance.objects.count(), 0)

    def test_khadem_can_mark_any_makhdoum_in_his_stage(self):
        res = self.as_(self.k1).post('/api/attendance/', {'makhdoum_id': self.m2.id, 'date': '2026-11-01', 'status': 'حضور'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Attendance.objects.get().makhdoum, self.m2)
    def test_bulk_post_is_idempotent_and_reports_partial_errors(self):
        payload = {'records': [
            {'makhdoum_id': self.m1.id, 'date': '2026-11-01', 'status': 'حضور'},
            {'makhdoum_id': self.m_other.id, 'date': '2026-11-01', 'status': 'حضور'},
        ]}
        for _ in range(2):
            res = self.as_(self.k1).post('/api/attendance/', payload, format='json')
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()['saved'], 1)
            self.assertEqual(len(res.json()['errors']), 1)
        self.assertEqual(Attendance.objects.count(), 1)
    def test_update_existing_status(self):
        for st in ('حضور', 'غياب'):
            self.as_(self.k1).post('/api/attendance/', {'makhdoum_id': self.m1.id, 'date': '2026-11-01', 'status': st}, format='json')
        self.assertEqual(Attendance.objects.get().status, 'غياب')

    def test_future_date_rejected(self):
        res = self.as_(self.k1).post('/api/attendance/', {'makhdoum_id': self.m1.id, 'date': '2099-01-01', 'status': 'حضور'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_activity_attendance_requires_assignment(self):
        body = {'makhdoum_id': self.m2.id, 'date': '2026-11-01', 'status': 'حضور', 'activity_id': self.act.id}
        self.assertEqual(self.as_(self.k2).post('/api/attendance/', body, format='json').status_code, 400)  # k2 مش خادم النشاط
        self.assertEqual(self.as_(self.k1).post('/api/attendance/', body, format='json').status_code, 200)  # k1 خادم النشاط
        self.assertEqual(Attendance.objects.get().activity, self.act)

    def test_activity_members_list_for_assigned_khadem(self):
        res = self.as_(self.k1).get('/api/makhdomeen/', {'activity_id': self.act.id})
        self.assertEqual(sorted(m['code'] for m in res.json()), ['S101', 'S102'])
        res = self.as_(self.k2).get('/api/makhdomeen/', {'activity_id': self.act.id})
        self.assertEqual(res.json(), [])

    def test_get_attendance_for_day(self):
        self.as_(self.k1).post('/api/attendance/', {'makhdoum_id': self.m1.id, 'date': '2026-11-01', 'status': 'حضور'}, format='json')
        res = self.as_(self.k1).get('/api/attendance/', {'date': '2026-11-01'})
        self.assertEqual(len(res.json()), 1)


class EftikadTests(ApiBase):
    def test_list_and_mark_done(self):
        res = self.as_(self.k1).get('/api/eftikad/', {'week_start_date': '2026-10-31'})
        self.assertEqual([r['code'] for r in res.json()['records']], ['S101', 'S102'])  # كل مخدومين المرحلة
        self.assertFalse(res.json()['records'][0]['is_done'])

        res = self.as_(self.k1).post('/api/eftikad/', {'makhdoum_id': self.m1.id, 'week_start_date': '2026-10-31', 'eftikad_type': 'مكالمة'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(EftikadRecord.objects.get().is_done)
        # خادم تاني في نفس المرحلة بيشوف إن مخدوم اتفتقد و مين افتقده
        res = self.as_(self.k2).get('/api/eftikad/', {'week_start_date': '2026-10-31'})
        first = res.json()['records'][0]
        self.assertTrue(first['is_done'])
        self.assertEqual(first['done_by'], 'kero')
    def test_cannot_mark_makhdoum_of_another_stage(self):
        res = self.as_(self.k1).post('/api/eftikad/', {'makhdoum_id': self.m_other.id, 'week_start_date': '2026-10-31'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(EftikadRecord.objects.count(), 0)


class LessonPrepTests(ApiBase):
    def test_upload_with_images_then_review_flow(self):
        res = self.as_(self.k1).post('/api/lessons/', {'title': 'درس 1', 'images': [png('a.png'), png('b.png')]}, format='multipart')
        self.assertEqual(res.status_code, 201, res.content)
        prep_id = res.json()['id']
        self.assertEqual(len(res.json()['images']), 2)
        self.assertEqual(res.json()['status'], 'submitted')

        # الخادم نفسه ميقدرش يراجع
        res = self.as_(self.k1).post(f'/api/lessons/{prep_id}/review/', {'status': 'approved'}, format='json')
        self.assertEqual(res.status_code, 403)
        # أمين مرحلة تانية ميقدرش
        res = self.as_(self.amin2).post(f'/api/lessons/{prep_id}/review/', {'status': 'approved'}, format='json')
        self.assertEqual(res.status_code, 403)
        # طلب تعديل لازم ملاحظة
        res = self.as_(self.amin).post(f'/api/lessons/{prep_id}/review/', {'status': 'needs_revision'}, format='json')
        self.assertEqual(res.status_code, 400)
        res = self.as_(self.amin).post(f'/api/lessons/{prep_id}/review/', {'status': 'needs_revision', 'note': 'ضيف أسئلة'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['status'], 'needs_revision')
        res = self.as_(self.abouna).post(f'/api/lessons/{prep_id}/review/', {'status': 'approved'}, format='json')
        self.assertEqual(res.json()['status'], 'approved')

    def test_second_upload_keeps_first(self):
        for t in ('درس 1', 'درس 2'):
            self.as_(self.k1).post('/api/lessons/', {'title': t, 'content': 'نص'}, format='multipart')
        self.assertEqual(LessonPrep.objects.count(), 2)

    def test_visibility(self):
        self.as_(self.k1).post('/api/lessons/', {'title': 'درس 1', 'content': 'نص'}, format='multipart')
        self.assertEqual(len(self.as_(self.k1).get('/api/lessons/').json()), 1)
        self.assertEqual(len(self.as_(self.k2).get('/api/lessons/').json()), 0)
        self.assertEqual(len(self.as_(self.amin).get('/api/lessons/').json()), 1)
        self.assertEqual(len(self.as_(self.amin2).get('/api/lessons/').json()), 0)
        self.assertEqual(len(self.as_(self.abouna).get('/api/lessons/').json()), 1)

    def test_rejects_non_image_and_empty(self):
        fake = SimpleUploadedFile('x.png', b'not an image', content_type='image/png')
        res = self.as_(self.k1).post('/api/lessons/', {'title': 'درس', 'images': [fake]}, format='multipart')
        self.assertEqual(res.status_code, 400)
        res = self.as_(self.k1).post('/api/lessons/', {'title': 'درس'}, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(LessonPrep.objects.count(), 0)


class FinanceAndNotificationTests(ApiBase):
    def test_khadem_cannot_touch_finances(self):
        self.assertEqual(self.as_(self.k1).get('/api/finances/').status_code, 403)
        res = self.as_(self.k1).post('/api/finances/', {'record_type': 'إيراد', 'amount': '50', 'description': 'x'}, format='json')
        self.assertEqual(res.status_code, 403)

    def test_amin_adds_for_own_stage_and_sync_is_idempotent(self):
        body = {'record_type': 'إيراد', 'amount': '50.00', 'description': 'عطا', 'client_uuid': '11111111-1111-1111-1111-111111111111', 'stage': self.stage2.id}
        first = self.as_(self.amin).post('/api/finances/', body, format='json')
        again = self.as_(self.amin).post('/api/finances/', body, format='json')
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(FinancialRecord.objects.count(), 1)
        self.assertEqual(FinancialRecord.objects.get().stage, self.stage1)  # تجاهل stage المبعوتة و استخدم مرحلته

    def test_negative_amount_rejected(self):
        res = self.as_(self.amin).post('/api/finances/', {'record_type': 'مصروف', 'amount': '-5', 'description': 'x'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_notifications_scope_and_permissions(self):
        self.assertEqual(self.as_(self.k1).post('/api/notifications/', {'message': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.as_(self.amin).post('/api/notifications/', {'message': 'لمرحلة 1'}, format='json').status_code, 201)
        self.assertEqual(self.as_(self.abouna).post('/api/notifications/', {'message': 'للكل'}, format='json').status_code, 201)
        self.assertEqual(len(self.as_(self.k1).get('/api/notifications/').json()), 2)
        self.assertEqual(len(self.as_(self.amin2).get('/api/notifications/').json()), 1)  # مرحلة 2 بتشوف تنبيه الكل بس

    def test_public_request_box_is_open_but_throttled(self):
        anon = APIClient()
        for i in range(5):
            self.assertEqual(anon.post('/api/requests/', {'sender_name': 'ولي أمر', 'message': f'طلب {i}'}, format='json').status_code, 201)
        self.assertEqual(anon.post('/api/requests/', {'sender_name': 'ولي أمر', 'message': 'زيادة'}, format='json').status_code, 429)


class BirthdayApiTests(ApiBase):
    def setUp(self):
        super().setUp()
        import datetime as dt
        today = dt.date.today()
        self.m1.birth_date = today.replace(year=today.year - 10)
        self.m1.parent_phone = '01012345678'
        self.m1.save()
        other = (today.replace(day=1) + dt.timedelta(days=40)).replace(day=1)
        self.m2.birth_date = other.replace(year=other.year - 11)
        self.m2.save()

    def test_regular_khadem_cannot_see_birthdays(self):
        self.assertEqual(self.as_(self.k1).get('/api/birthdays/').status_code, 403)

    def test_amin_sees_his_stage_birthdays(self):
        res = self.as_(self.amin).get('/api/birthdays/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([r['code'] for r in res.json()['records']], ['S101'])
        rec = res.json()['records'][0]
        self.assertTrue(rec['is_today'])
        self.assertEqual(rec['parent_phone'], '01012345678')
        self.assertEqual(rec['turning_age'], 10)

    def test_other_stage_amin_and_abouna(self):
        self.assertEqual(self.as_(self.amin2).get('/api/birthdays/').json()['count'], 0)
        self.assertEqual(self.as_(self.abouna).get('/api/birthdays/').json()['count'], 1)

    def test_other_month_and_bad_month(self):
        other_month = self.m2.birth_date.month
        res = self.as_(self.amin).get('/api/birthdays/', {'month': other_month})
        self.assertEqual([r['code'] for r in res.json()['records']], ['S102'])
        self.assertEqual(self.as_(self.amin).get('/api/birthdays/', {'month': 13}).status_code, 400)
        self.assertEqual(self.as_(self.amin).get('/api/birthdays/', {'month': 'x'}).status_code, 400)

    def test_anonymous_blocked(self):
        self.assertEqual(APIClient().get('/api/birthdays/').status_code, 401)

    def test_birth_date_hidden_from_khadem_but_phone_kept_for_eftikad(self):
        row = next(r for r in self.as_(self.k1).get('/api/makhdomeen/').json() if r['code'] == 'S101')
        self.assertNotIn('birth_date', row)
        self.assertEqual(row['parent_phone'], '01012345678')
        row = next(r for r in self.as_(self.amin).get('/api/makhdomeen/').json() if r['code'] == 'S101')
        self.assertIn('birth_date', row)
        eft = self.as_(self.k1).get('/api/eftikad/').json()['records']
        self.assertEqual(next(r for r in eft if r['code'] == 'S101')['parent_phone'], '01012345678')


class FinalizeAttendanceTests(ApiBase):
    def test_marks_remaining_absent_without_touching_existing(self):
        self.as_(self.k1).post('/api/attendance/', {'makhdoum_id': self.m1.id, 'date': '2026-11-01', 'status': 'حضور'}, format='json')
        res = self.as_(self.k1).post('/api/attendance/finalize/', {'date': '2026-11-01'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['absent_marked'], 1)
        self.assertEqual({a.makhdoum_id: a.status for a in Attendance.objects.all()}, {self.m1.id: 'حضور', self.m2.id: 'غياب'})
        self.assertEqual(self.as_(self.k1).post('/api/attendance/finalize/', {'date': '2026-11-01'}, format='json').json()['absent_marked'], 0)

    def test_does_not_touch_other_stages(self):
        self.as_(self.k1).post('/api/attendance/finalize/', {'date': '2026-11-01'}, format='json')
        self.assertFalse(Attendance.objects.filter(makhdoum=self.m_other).exists())

    def test_activity_finalize_requires_assignment(self):
        body = {'date': '2026-11-01', 'activity_id': self.act.id}
        self.assertEqual(self.as_(self.k2).post('/api/attendance/finalize/', body, format='json').status_code, 403)
        res = self.as_(self.k1).post('/api/attendance/finalize/', body, format='json')
        self.assertEqual(res.json()['absent_marked'], 2)
        self.assertEqual(Attendance.objects.filter(activity=self.act, status='غياب').count(), 2)
        self.assertEqual(Attendance.objects.filter(activity__isnull=True).count(), 0)

    def test_future_date_and_unknown_activity_rejected(self):
        self.assertEqual(self.as_(self.k1).post('/api/attendance/finalize/', {'date': '2099-01-01'}, format='json').status_code, 400)
        self.assertEqual(self.as_(self.k1).post('/api/attendance/finalize/', {'date': '2026-11-01', 'activity_id': 9999}, format='json').status_code, 400)


class ActivityNotificationTests(ApiBase):
    def test_activity_notification_reaches_only_activity_people(self):
        res = self.as_(self.k1).post('/api/notifications/', {'message': 'بروفة الكورال', 'activity': self.act.id}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['activity_name'], 'كورال')
        seen = {name: len(self.as_(k).get('/api/notifications/').json()) for name, k in
                [('k1', self.k1), ('k2', self.k2), ('amin', self.amin), ('amin2', self.amin2), ('abouna', self.abouna)]}
        self.assertEqual(seen, {'k1': 1, 'k2': 0, 'amin': 1, 'amin2': 0, 'abouna': 1})

    def test_only_activity_khadem_can_send_to_activity(self):
        self.assertEqual(self.as_(self.k2).post('/api/notifications/', {'message': 'x', 'activity': self.act.id}, format='json').status_code, 403)
        self.assertEqual(self.as_(self.amin2).post('/api/notifications/', {'message': 'x', 'activity': self.act.id}, format='json').status_code, 403)
        self.assertEqual(self.as_(self.amin).post('/api/notifications/', {'message': 'x', 'activity': self.act.id}, format='json').status_code, 201)

    def test_regular_khadem_still_cannot_send_general_notifications(self):
        self.assertEqual(self.as_(self.k1).post('/api/notifications/', {'message': 'x'}, format='json').status_code, 403)

    def test_general_notification_visible_to_stage_but_activity_one_is_not(self):
        self.as_(self.amin).post('/api/notifications/', {'message': 'للمرحلة'}, format='json')
        self.as_(self.k1).post('/api/notifications/', {'message': 'للنشاط', 'activity': self.act.id}, format='json')
        self.assertEqual([n['message'] for n in self.as_(self.k2).get('/api/notifications/').json()], ['للمرحلة'])
        self.assertEqual(len(self.as_(self.k1).get('/api/notifications/').json()), 2)


class SummaryTests(ApiBase):
    def test_pending_preps_badge(self):
        self.as_(self.k1).post('/api/lessons/', {'title': 'درس', 'content': 'نص'}, format='multipart')
        self.assertEqual(self.as_(self.amin).get('/api/summary/').json()['pending_preps'], 1)
        self.assertEqual(self.as_(self.amin2).get('/api/summary/').json()['pending_preps'], 0)
        self.assertEqual(self.as_(self.k1).get('/api/summary/').json()['pending_preps'], 0)
        self.as_(self.amin).post(f'/api/lessons/{LessonPrep.objects.get().id}/review/', {'status': 'approved'}, format='json')
        self.assertEqual(self.as_(self.amin).get('/api/summary/').json()['pending_preps'], 0)


from unittest import mock  # noqa: E402

from church_attendance.models import PushSubscription  # noqa: E402


class PushApiTests(ApiBase):
    def _sub(self, khadem, n):
        return PushSubscription.objects.create(user=khadem.user, endpoint=f'https://fcm.googleapis.com/fcm/send/{n}', p256dh='p', auth='a')

    def test_key_endpoint_is_disabled_without_keys(self):
        with override_settings(VAPID_PUBLIC_KEY='', VAPID_PRIVATE_KEY=''):
            res = self.as_(self.k1).get('/api/push/key/')
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()['enabled'])
        self.assertEqual(res.json()['reason'], 'no_keys')

    def test_test_push_reports_problem_instead_of_failing(self):
        with override_settings(VAPID_PUBLIC_KEY='', VAPID_PRIVATE_KEY=''):
            res = self.as_(self.k1).post('/api/push/test/', {}, format='json')
        self.assertEqual((res.status_code, res.json()['status']), (200, 'no_keys'))
        self._sub(self.k1, 9)
        with mock.patch('church_attendance.push.push_status', return_value='ok'), \
                mock.patch('church_attendance.push._send_one', return_value='ok'):
            res = self.as_(self.k1).post('/api/push/test/', {}, format='json')
        self.assertEqual((res.json()['devices'], res.json()['sent']), (1, 1))

    def test_subscribe_validates_host_and_is_idempotent(self):
        good = {'endpoint': 'https://fcm.googleapis.com/fcm/send/abc', 'keys': {'p256dh': 'p', 'auth': 'a'}}
        self.assertEqual(self.as_(self.k1).post('/api/push/subscribe/', good, format='json').status_code, 200)
        self.assertEqual(self.as_(self.k1).post('/api/push/subscribe/', good, format='json').status_code, 200)
        self.assertEqual(PushSubscription.objects.count(), 1)
        evil = {'endpoint': 'https://evil.example.com/x', 'keys': {'p256dh': 'p', 'auth': 'a'}}
        self.assertEqual(self.as_(self.k1).post('/api/push/subscribe/', evil, format='json').status_code, 400)
        self.assertEqual(self.as_(self.k1).post('/api/push/subscribe/', {'endpoint': good['endpoint']}, format='json').status_code, 400)
        self.assertEqual(APIClient().post('/api/push/subscribe/', good, format='json').status_code, 401)

    def test_unsubscribe_only_removes_own_device(self):
        sub = self._sub(self.k1, 1)
        self.as_(self.k2).post('/api/push/unsubscribe/', {'endpoint': sub.endpoint}, format='json')
        self.assertEqual(PushSubscription.objects.count(), 1)
        self.as_(self.k1).post('/api/push/unsubscribe/', {'endpoint': sub.endpoint}, format='json')
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_device_limit_per_user(self):
        for n in range(7):
            self.as_(self.k1).post('/api/push/subscribe/', {'endpoint': f'https://fcm.googleapis.com/fcm/send/{n}', 'keys': {'p256dh': 'p', 'auth': 'a'}}, format='json')
        self.assertEqual(PushSubscription.objects.filter(user=self.k1.user).count(), 5)

    def test_activity_notification_is_pushed_only_to_visible_people(self):
        for i, k in enumerate([self.k1, self.k2, self.amin, self.amin2, self.abouna]):
            self._sub(k, i)
        with mock.patch('church_attendance.push.push_enabled', return_value=True), \
                mock.patch('church_attendance.push._send_one', return_value='ok') as sender:
            res = self.as_(self.k1).post('/api/notifications/', {'message': 'بروفة', 'activity': self.act.id}, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()['push']['sent'], 2)
        self.assertEqual(sorted(c.args[0].user.username for c in sender.call_args_list), ['abouna', 'amin'])

    def test_general_notification_push_and_cleanup_of_dead_devices(self):
        for i, k in enumerate([self.k1, self.k2, self.amin2, self.abouna]):
            self._sub(k, i)
        with mock.patch('church_attendance.push.push_enabled', return_value=True), \
                mock.patch('church_attendance.push._send_one', return_value='gone') as sender:
            self.as_(self.amin).post('/api/notifications/', {'message': 'اجتماع'}, format='json')
        self.assertEqual(sorted(c.args[0].user.username for c in sender.call_args_list), ['abouna', 'kero', 'mina'])
        self.assertEqual(list(PushSubscription.objects.values_list('user__username', flat=True)), ['amin2'])

    def test_push_failure_never_blocks_the_notification(self):
        with mock.patch('church_attendance.push.push_enabled', return_value=True), \
                mock.patch('church_attendance.push.recipient_user_ids', side_effect=RuntimeError('boom')):
            res = self.as_(self.amin).post('/api/notifications/', {'message': 'اجتماع'}, format='json')
        self.assertEqual(res.status_code, 201)



from church_attendance.models import Curriculum  # noqa: E402


class CurriculumApiTests(ApiBase):
    def _book(self, title, stage, active=True):
        return Curriculum.objects.create(
            title=title, stage=stage, is_active=active,
            file=SimpleUploadedFile('book.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        )

    def test_visibility_by_stage_and_active_flag(self):
        self._book('كتاب مرحلة 1', self.stage1)
        self._book('كتاب مرحلة 2', self.stage2)
        self._book('كتاب للكل', None)
        self._book('مخفي', self.stage1, active=False)
        titles = lambda k: sorted(b['title'] for b in self.as_(k).get('/api/curriculum/').json())  # noqa: E731
        self.assertEqual(titles(self.k1), ['كتاب للكل', 'كتاب مرحلة 1'])
        self.assertEqual(titles(self.amin2), ['كتاب للكل', 'كتاب مرحلة 2'])
        self.assertEqual(titles(self.abouna), ['كتاب للكل', 'كتاب مرحلة 1', 'كتاب مرحلة 2'])

    def test_response_has_working_media_url(self):
        self._book('كتاب', self.stage1)
        row = self.as_(self.k1).get('/api/curriculum/').json()[0]
        self.assertIn('/media/curriculum/', row['url'])
        self.assertEqual(row['stage_name'], 'مرحلة 1')
        res = self.client.get(row['url'].split('testserver')[-1])  # fallback بتاع /media/ شغال
        self.assertEqual(res.status_code, 200)
        self.assertTrue(b''.join(res.streaming_content).startswith(b'%PDF'))

    def test_anonymous_blocked(self):
        self.assertEqual(APIClient().get('/api/curriculum/').status_code, 401)


# ====================================================== الدفعة 5: المحتاجين افتقاد / التقارير / الخزنة / الدرجات / سجل النشاط
import datetime as dt  # noqa: E402

from church_attendance import reports  # noqa: E402
from church_attendance.models import AuditLog, Exam, ExamResult, KhademAttendance, Trip, TripBooking, TripHandover, TripPayment  # noqa: E402


def backdate_join(*people):
    Makhdoum.objects.filter(pk__in=[p.pk for p in people]).update(join_date=dt.date(2026, 1, 1))


def mark(person, day, status='حضور'):
    Attendance.objects.create(makhdoum=person, date=day, status=status)


class RiskFlagTests(ApiBase):
    T = dt.date(2026, 11, 27)

    def _people(self):
        backdate_join(self.m1, self.m2)
        return list(Makhdoum.objects.filter(stage=self.stage1))

    def test_two_consecutive_absences_are_flagged(self):
        for d in (dt.date(2026, 11, 13), dt.date(2026, 11, 20)):
            mark(self.m1, d, 'غياب')
            mark(self.m2, d, 'حضور')
        flags = reports.risk_flags(self._people(), today=self.T)
        self.assertEqual(set(flags), {self.m1.id})
        self.assertEqual(flags[self.m1.id]['streak'], 2)
        self.assertIn('متتالية', flags[self.m1.id]['reasons'][0])

    def test_three_absences_in_month_flagged_even_if_not_consecutive(self):
        for d in (dt.date(2026, 11, 6), dt.date(2026, 11, 13), dt.date(2026, 11, 20)):
            mark(self.m1, d, 'غياب')
            mark(self.m2, d, 'حضور')
        mark(self.m1, dt.date(2026, 11, 27), 'حضور')
        mark(self.m2, dt.date(2026, 11, 27), 'حضور')
        flags = reports.risk_flags(self._people(), today=self.T)
        self.assertEqual(flags[self.m1.id]['streak'], 0)
        self.assertEqual(flags[self.m1.id]['month_absent'], 3)
        self.assertIn('هذا الشهر', flags[self.m1.id]['reasons'][0])

    def test_two_scattered_absences_not_flagged(self):
        for d, s1 in ((dt.date(2026, 11, 6), 'حضور'), (dt.date(2026, 11, 13), 'غياب'), (dt.date(2026, 11, 20), 'حضور'), (dt.date(2026, 11, 27), 'غياب')):
            mark(self.m1, d, s1)
            mark(self.m2, d, 'حضور')
        self.assertEqual(reports.risk_flags(self._people(), today=self.T), {})

    def test_sessions_before_joining_are_ignored(self):
        for d in (dt.date(2026, 11, 13), dt.date(2026, 11, 20)):
            mark(self.m1, d, 'غياب')
            mark(self.m2, d, 'حضور')
        people = self._people()
        Makhdoum.objects.filter(pk=self.m1.pk).update(join_date=dt.date(2026, 11, 25))
        people = list(Makhdoum.objects.filter(stage=self.stage1))
        self.assertEqual(reports.risk_flags(people, today=self.T), {})

    def test_missing_record_on_session_day_counts_as_absence(self):
        for d in (dt.date(2026, 11, 13), dt.date(2026, 11, 20)):
            mark(self.m2, d, 'حضور')  # m1 مالوش سجل أصلاً في اليومين دول
        flags = reports.risk_flags(self._people(), today=self.T)
        self.assertEqual(set(flags), {self.m1.id})


class EftikadRiskApiTests(ApiBase):
    def test_at_risk_first_with_reason_and_pending_badge(self):
        backdate_join(self.m1, self.m2)
        today = dt.date.today()
        for d in (today - dt.timedelta(days=14), today - dt.timedelta(days=7)):
            mark(self.m1, d, 'غياب')
            mark(self.m2, d, 'حضور')
        data = self.as_(self.k1).get('/api/eftikad/').json()
        self.assertEqual(data['at_risk_count'], 1)
        first = data['records'][0]
        self.assertEqual(first['code'], 'S101')
        self.assertTrue(first['at_risk'])
        self.assertTrue(first['risk_reasons'])
        self.assertFalse(data['records'][1]['at_risk'])
        self.assertEqual(self.as_(self.k1).get('/api/summary/').json()['at_risk_pending'], 1)
        self.as_(self.k1).post('/api/eftikad/', {'makhdoum_id': self.m1.id, 'eftikad_type': 'مكالمة'}, format='json')
        self.assertEqual(self.as_(self.k1).get('/api/summary/').json()['at_risk_pending'], 0)


class AttendanceReportApiTests(ApiBase):
    def setUp(self):
        super().setUp()
        backdate_join(self.m1, self.m2)
        for d in (dt.date(2026, 10, 2), dt.date(2026, 10, 9)):
            mark(self.m1, d, 'حضور')
        mark(self.m2, dt.date(2026, 10, 2), 'حضور')  # m2 غايب في 9 أكتوبر (مفيش سجل)

    def test_numbers_and_sorting(self):
        res = self.as_(self.amin).get('/api/reports/attendance/', {'month': '2026-10'})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data['stage']['name'], 'مرحلة 1')
        self.assertEqual(len(data['sessions']), 2)
        self.assertEqual(data['average_percent'], 75)
        self.assertEqual([r['code'] for r in data['rows']], ['S102', 'S101'])  # الأكتر غياباً أول
        self.assertEqual({r['code']: r['percent'] for r in data['rows']}, {'S101': 100, 'S102': 50})
        self.assertEqual(data['top_absent'][0]['code'], 'S102')

    def test_permissions_and_scope(self):
        self.assertEqual(self.as_(self.k1).get('/api/reports/attendance/').status_code, 403)
        own = self.as_(self.amin2).get('/api/reports/attendance/', {'month': '2026-10', 'stage': self.stage1.id}).json()
        self.assertEqual(own['stage']['id'], self.stage2.id)  # الأمين بيشوف مرحلته بس مهما بعت
        top = self.as_(self.abouna).get('/api/reports/attendance/', {'month': '2026-10', 'stage': self.stage2.id}).json()
        self.assertEqual(top['stage']['id'], self.stage2.id)
        self.assertEqual(self.as_(self.amin).get('/api/reports/attendance/', {'month': 'x'}).status_code, 400)

    def test_csv_export(self):
        res = self.as_(self.amin).get('/api/reports/attendance.csv', {'month': '2026-10'})
        self.assertEqual(res.status_code, 200)
        self.assertIn('text/csv', res['Content-Type'])
        text = res.content.decode('utf-8-sig')
        self.assertIn('S101', text)
        self.assertIn('2026-10-02', text)
        self.assertEqual(self.as_(self.k1).get('/api/reports/attendance.csv').status_code, 403)


class StageSummaryApiTests(ApiBase):
    def test_summary_content(self):
        backdate_join(self.m1, self.m2)
        today = dt.date.today()
        mark(self.m1, today - dt.timedelta(days=7), 'حضور')
        mark(self.m2, today - dt.timedelta(days=7), 'غياب')
        bd = today + dt.timedelta(days=3)
        Makhdoum.objects.filter(pk=self.m1.pk).update(birth_date=bd.replace(year=bd.year - 10))   # update مش save(): save بيرجّع join_date القديم
        self.as_(self.k1).post('/api/lessons/', {'title': 'درس', 'content': 'نص'}, format='multipart')

        data = self.as_(self.amin).get('/api/stage-summary/').json()
        self.assertEqual(len(data['stages']), 1)
        st = data['stages'][0]
        self.assertEqual(st['stage']['name'], 'مرحلة 1')
        self.assertEqual(st['makhdoumin_count'], 2)
        self.assertEqual((st['last_session']['present'], st['last_session']['total'], st['last_session']['percent']), (1, 2, 50))
        self.assertEqual(st['eftikad'], {'week_start': st['eftikad']['week_start'], 'done': 0, 'total': 2})
        self.assertEqual(st['preps_pending'], 1)
        self.assertEqual(st['khadem_without_prep'], ['mina'])  # kero رفع تحضيره
        self.assertEqual(st['birthdays_this_week'][0]['in_days'], 3)

    def test_permissions(self):
        self.assertEqual(self.as_(self.k1).get('/api/stage-summary/').status_code, 403)
        self.assertEqual(len(self.as_(self.abouna).get('/api/stage-summary/').json()['stages']), 2)


class FinanceAppTests(ApiBase):
    def test_add_with_receipt_list_totals_and_audit(self):
        res = self.as_(self.amin).post('/api/finances/', {'record_type': 'مصروف', 'amount': '120.50', 'description': 'رحلة', 'receipt': png()}, format='multipart')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertIn('/media/receipts/', res.json()['receipt_url'])
        self.assertTrue(res.json()['can_delete'])
        self.as_(self.amin).post('/api/finances/', {'record_type': 'إيراد', 'amount': '300', 'description': 'عطا'}, format='json')
        data = self.as_(self.amin).get('/api/finances/').json()
        self.assertAlmostEqual(data['income'], 300.0)
        self.assertAlmostEqual(data['expense'], 120.5)
        self.assertAlmostEqual(data['net'], 179.5)
        self.assertAlmostEqual(data['balance'], 179.5)
        self.assertEqual(len(data['records']), 2)
        self.assertEqual(AuditLog.objects.filter(action='finance_add').count(), 2)
        self.assertEqual(self.as_(self.amin2).get('/api/finances/').json()['records'], [])  # مرحلة تانية
        self.assertEqual(self.as_(self.amin).get('/api/finances/', {'month': 'zz'}).status_code, 400)

    def test_rejects_fake_receipt(self):
        fake = SimpleUploadedFile('r.jpg', b'not an image', content_type='image/jpeg')
        res = self.as_(self.amin).post('/api/finances/', {'record_type': 'مصروف', 'amount': '10', 'description': 'x', 'receipt': fake}, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(FinancialRecord.objects.count(), 0)

    def test_delete_rules(self):
        amin_b = make_khadem('amin_b', self.stage1, role=ROLE_AMIN)
        rec_id = self.as_(self.amin).post('/api/finances/', {'record_type': 'إيراد', 'amount': '50', 'description': 'x'}, format='json').json()['id']
        self.assertEqual(self.as_(amin_b).delete(f'/api/finances/{rec_id}/').status_code, 403)    # أمين تاني في نفس المرحلة
        self.assertEqual(self.as_(self.amin2).delete(f'/api/finances/{rec_id}/').status_code, 403)  # مرحلة تانية
        self.assertEqual(self.as_(self.k1).delete(f'/api/finances/{rec_id}/').status_code, 403)    # خادم عادي
        FinancialRecord.objects.filter(pk=rec_id).update(created_at=timezone_now() - dt.timedelta(hours=25))
        self.assertEqual(self.as_(self.amin).delete(f'/api/finances/{rec_id}/').status_code, 403)  # بعد 24 ساعة
        self.assertEqual(self.as_(self.abouna).delete(f'/api/finances/{rec_id}/').status_code, 200)
        self.assertEqual(FinancialRecord.objects.count(), 0)
        self.assertEqual(AuditLog.objects.filter(action='finance_delete').count(), 1)

    def test_creator_can_delete_within_24h(self):
        rec_id = self.as_(self.amin).post('/api/finances/', {'record_type': 'إيراد', 'amount': '50', 'description': 'x'}, format='json').json()['id']
        self.assertEqual(self.as_(self.amin).delete(f'/api/finances/{rec_id}/').status_code, 200)

    def test_csv_export(self):
        self.as_(self.amin).post('/api/finances/', {'record_type': 'إيراد', 'amount': '75', 'description': 'عطا الكنيسة'}, format='json')
        res = self.as_(self.amin).get('/api/reports/finance.csv')
        self.assertEqual(res.status_code, 200)
        text = res.content.decode('utf-8-sig')
        self.assertIn('عطا الكنيسة', text)
        self.assertIn('75', text)
        self.assertEqual(self.as_(self.k1).get('/api/reports/finance.csv').status_code, 403)


def timezone_now():
    from django.utils import timezone
    return timezone.now()


class ExamAppTests(ApiBase):
    def test_create_list_and_permissions(self):
        res = self.as_(self.amin).post('/api/exams/', {'title': 'قبطي', 'max_score': 50}, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(Exam.objects.get().stage, self.stage1)
        self.assertEqual(len(self.as_(self.amin).get('/api/exams/').json()), 1)
        self.assertEqual(len(self.as_(self.k1).get('/api/exams/').json()), 1)   # الخادم بيشوف امتحانات مرحلته
        self.assertEqual(self.as_(self.amin2).get('/api/exams/').json(), [])
        self.assertEqual(self.as_(self.k1).post('/api/exams/', {'title': 'x', 'max_score': 10}, format='json').status_code, 403)  # الإنشاء للأمين بس
        self.assertEqual(self.as_(self.amin).post('/api/exams/', {'title': '', 'max_score': 50}, format='json').status_code, 400)
        self.assertEqual(self.as_(self.abouna).post('/api/exams/', {'title': 'ألحان', 'max_score': 30}, format='json').status_code, 400)  # لازم يحدد المرحلة
        self.assertEqual(self.as_(self.abouna).post('/api/exams/', {'title': 'ألحان', 'max_score': 30, 'stage': self.stage2.id}, format='json').status_code, 201)
    def test_enter_scores_with_validation(self):
        exam = Exam.objects.create(title='قبطي', stage=self.stage1, max_score=50)
        rows = self.as_(self.amin).get(f'/api/exams/{exam.id}/results/').json()['rows']
        self.assertEqual([r['code'] for r in rows], ['S101', 'S102'])
        self.assertTrue(all(r['score'] is None for r in rows))

        body = {'records': [
            {'makhdoum_id': self.m1.id, 'score': 45},
            {'makhdoum_id': self.m2.id, 'score': ''},        # فاضي: بيتتجاهل
            {'makhdoum_id': self.m_other.id, 'score': 10},   # مرحلة تانية
            {'makhdoum_id': self.m2.id, 'score': 99},        # أكبر من الدرجة النهائية
        ]}
        res = self.as_(self.amin).post(f'/api/exams/{exam.id}/results/', body, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['saved'], 1)
        self.assertEqual(len(res.json()['errors']), 2)
        self.assertEqual(ExamResult.objects.get().score, 45)

        self.as_(self.amin).post(f'/api/exams/{exam.id}/results/', {'records': [{'makhdoum_id': self.m1.id, 'score': 50}]}, format='json')
        self.assertEqual(ExamResult.objects.get().score, 50)  # تحديث مش تكرار
        self.assertEqual(AuditLog.objects.filter(action='exam_scores').count(), 2)

    def test_other_stage_cannot_touch_exam(self):
        exam = Exam.objects.create(title='قبطي', stage=self.stage1, max_score=50)
        outsider = make_khadem('outsider', self.stage2)
        self.assertEqual(self.as_(self.amin2).get(f'/api/exams/{exam.id}/results/').status_code, 403)
        self.assertEqual(self.as_(self.amin2).post(f'/api/exams/{exam.id}/results/', {'records': [{'makhdoum_id': self.m1.id, 'score': 1}]}, format='json').status_code, 403)
        self.assertEqual(self.as_(outsider).get(f'/api/exams/{exam.id}/results/').status_code, 403)
        self.assertEqual(self.as_(self.k1).get(f'/api/exams/{exam.id}/results/').status_code, 200)  # خادم نفس المرحلة مسموح
    def test_portal_shows_scores_entered_from_app(self):
        exam = Exam.objects.create(title='قبطي', stage=self.stage1, max_score=50)
        self.as_(self.amin).post(f'/api/exams/{exam.id}/results/', {'records': [{'makhdoum_id': self.m1.id, 'score': 44}]}, format='json')
        res = self.client.get('/', {'code': 'S101'})
        self.assertContains(res, '44')


class AuditTests(ApiBase):
    def test_review_notification_and_finalize_are_logged(self):
        prep_id = self.as_(self.k1).post('/api/lessons/', {'title': 'درس 1', 'content': 'نص'}, format='multipart').json()['id']
        self.as_(self.amin).post(f'/api/lessons/{prep_id}/review/', {'status': 'approved'}, format='json')
        self.as_(self.amin).post('/api/notifications/', {'message': 'اجتماع'}, format='json')
        self.as_(self.k1).post('/api/attendance/finalize/', {'date': '2026-11-01'}, format='json')
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertTrue({'lesson_review', 'notification', 'attendance_finalize'} <= actions)
        self.assertEqual(AuditLog.objects.filter(action='lesson_review').first().username, 'amin')


# ====================================================== النسخة 6: درجات للخدام / كسور / تحضير / حضور الخدام / رحلات / مواظبين
class ExamForKhademTests(ApiBase):
    def test_khadem_enters_scores_of_own_stage_only(self):
        e1 = Exam.objects.create(title='امتحان 1', stage=self.stage1, max_score=50)
        e2 = Exam.objects.create(title='امتحان 2', stage=self.stage2, max_score=50)
        self.assertEqual([e['title'] for e in self.as_(self.k1).get('/api/exams/').json()], ['امتحان 1'])
        res = self.as_(self.k1).post(f'/api/exams/{e1.id}/results/', {'records': [{'makhdoum_id': self.m1.id, 'score': 40}]}, format='json')
        self.assertEqual(res.json()['saved'], 1)
        self.assertEqual(self.as_(self.k1).get(f'/api/exams/{e2.id}/results/').status_code, 403)
        self.assertEqual(self.as_(self.k1).post(f'/api/exams/{e2.id}/results/', {'records': [{'makhdoum_id': self.m_other.id, 'score': 1}]}, format='json').status_code, 403)

    def test_decimal_scores_and_pass_score(self):
        res = self.as_(self.amin).post('/api/exams/', {'title': 'قبطي', 'max_score': 30, 'pass_score': 15}, format='json')
        self.assertEqual(res.status_code, 201)
        exam = Exam.objects.get()
        self.assertEqual(float(exam.pass_score), 15.0)
        body = {'records': [
            {'makhdoum_id': self.m1.id, 'score': '20.5'},
            {'makhdoum_id': self.m2.id, 'score': '9,5'},          # فاصلة عربي
            {'makhdoum_id': self.m1.id, 'score': 'abc'},
            {'makhdoum_id': self.m2.id, 'score': '31'},
        ]}
        res = self.as_(self.amin).post(f'/api/exams/{exam.id}/results/', body, format='json')
        self.assertEqual(res.json()['saved'], 2)
        self.assertEqual(len(res.json()['errors']), 2)
        rows = {r['code']: r['score'] for r in self.as_(self.amin).get(f'/api/exams/{exam.id}/results/').json()['rows']}
        self.assertEqual(rows, {'S101': 20.5, 'S102': 9.5})
        r1, r2 = ExamResult.objects.get(makhdoum=self.m1), ExamResult.objects.get(makhdoum=self.m2)
        self.assertTrue(r1.passed and not r1.is_low)
        self.assertTrue(not r2.passed and r2.is_low)

    def test_pass_score_cannot_exceed_max(self):
        res = self.as_(self.amin).post('/api/exams/', {'title': 'x', 'max_score': 30, 'pass_score': 40}, format='json')
        self.assertEqual(res.status_code, 400)


class PrepPurgeTests(ApiBase):
    def _upload(self, who, title):
        res = self.as_(who).post('/api/lessons/', {'title': title, 'images': [png()]}, format='multipart')
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()['id']

    def test_new_prep_removes_reviewed_old_ones_and_their_files(self):
        import os
        p1 = self._upload(self.k1, 'درس 1')
        p2 = self._upload(self.k1, 'درس 2')
        p3 = self._upload(self.k1, 'درس 3')          # لسه مستني مراجعة
        other = self._upload(self.k2, 'درس خادم تاني')
        self.as_(self.amin).post(f'/api/lessons/{p1}/review/', {'status': 'approved'}, format='json')
        self.as_(self.amin).post(f'/api/lessons/{p2}/review/', {'status': 'needs_revision', 'note': 'عدّل'}, format='json')
        self.as_(self.amin).post(f'/api/lessons/{other}/review/', {'status': 'approved'}, format='json')
        old_files = [img.image.path for img in LessonPrep.objects.get(pk=p1).images.all()] + [img.image.path for img in LessonPrep.objects.get(pk=p2).images.all()]
        self.assertTrue(all(os.path.exists(f) for f in old_files))

        p4 = self._upload(self.k1, 'درس 4')
        self.assertEqual(sorted(LessonPrep.objects.filter(khadem=self.k1).values_list('id', flat=True)), sorted([p3, p4]))  # اتراجعوا اتمسحوا
        self.assertTrue(LessonPrep.objects.filter(pk=other).exists())                                                   # خادم تاني متلمسش
        self.assertFalse(any(os.path.exists(f) for f in old_files))                                                     # الصور اتمسحت من القرص

    def test_unreviewed_preps_are_never_deleted(self):
        ids = [self._upload(self.k1, f'درس {i}') for i in range(3)]
        self.assertEqual(LessonPrep.objects.filter(khadem=self.k1).count(), 3)
        self.assertEqual(sorted(LessonPrep.objects.values_list('id', flat=True)), sorted(ids))


class KhademAttendanceApiTests(ApiBase):
    D = '2026-11-06'

    def test_roster_marking_and_permissions(self):
        res = self.as_(self.amin).get('/api/khadem-attendance/', {'date': self.D})
        names = [p['name'] for p in res.json()['people']]
        self.assertEqual(names, ['amin', 'kero', 'mina'])     # خدام المرحلة (من غير أبونا)
        self.assertTrue(all(p['is_present'] is None for p in res.json()['people']))
        body = {'date': self.D, 'records': [{'khadem_id': self.k1.id, 'is_present': True}, {'khadem_id': self.k2.id, 'is_present': False}]}
        self.assertEqual(self.as_(self.amin).post('/api/khadem-attendance/', body, format='json').json()['saved'], 2)
        got = {p['name']: p['is_present'] for p in self.as_(self.amin).get('/api/khadem-attendance/', {'date': self.D}).json()['people']}
        self.assertEqual(got, {'amin': None, 'kero': True, 'mina': False})
        self.assertEqual(self.as_(self.k1).get('/api/khadem-attendance/').status_code, 403)
        bad = {'date': self.D, 'khadem_id': self.amin2.id, 'is_present': True}   # خادم من مرحلة تانية
        self.assertEqual(self.as_(self.amin).post('/api/khadem-attendance/', bad, format='json').status_code, 400)

    def test_single_record_for_qr_scan_is_idempotent(self):
        for _ in range(2):
            self.as_(self.amin).post('/api/khadem-attendance/', {'date': self.D, 'khadem_id': self.k1.id, 'is_present': True}, format='json')
        self.assertEqual(KhademAttendance.objects.filter(khadem=self.k1).count(), 1)

    def test_finalize_marks_the_rest_absent(self):
        self.as_(self.amin).post('/api/khadem-attendance/', {'date': self.D, 'khadem_id': self.k1.id, 'is_present': True}, format='json')
        res = self.as_(self.amin).post('/api/khadem-attendance/finalize/', {'date': self.D}, format='json')
        self.assertEqual(res.json()['absent_marked'], 2)
        self.assertEqual({a.khadem.full_name: a.is_present for a in KhademAttendance.objects.all()}, {'kero': True, 'mina': False, 'amin': False})

    def test_activity_attendance_uses_activity_khadem(self):
        res = self.as_(self.amin).get('/api/khadem-attendance/', {'date': self.D, 'activity_id': self.act.id})
        self.assertEqual([p['name'] for p in res.json()['people']], ['kero'])
        self.as_(self.amin).post('/api/khadem-attendance/', {'date': self.D, 'activity_id': self.act.id, 'khadem_id': self.k1.id, 'is_present': True}, format='json')
        self.assertEqual(KhademAttendance.objects.get().activity, self.act)
        self.assertEqual(self.as_(self.amin2).get('/api/khadem-attendance/', {'date': self.D, 'activity_id': self.act.id}).status_code, 403)

    def test_weekly_table(self):
        start = reports.current_week_start()
        KhademAttendance.objects.create(khadem=self.k1, date=start, is_present=True)
        KhademAttendance.objects.create(khadem=self.k2, date=start, is_present=False)
        KhademAttendance.objects.create(khadem=self.k1, date=start, is_present=True, activity=self.act)
        self.as_(self.k1).post('/api/lessons/', {'title': 'درس', 'content': 'نص'}, format='multipart')
        data = self.as_(self.amin).get('/api/reports/khadem-week/').json()
        self.assertEqual(data['week_start'], start.isoformat())
        self.assertEqual([a['name'] for a in data['activities']], ['كورال'])
        rows = {r['name']: r for r in data['rows']}
        act = str(self.act.id)
        self.assertEqual((rows['kero']['school'], rows['kero']['activities'][act], rows['kero']['prep']), ('present', 'present', True))
        self.assertEqual((rows['mina']['school'], rows['mina']['activities'][act], rows['mina']['prep']), ('absent', 'na', False))
        self.assertIsNone(rows['amin']['school'])
        csv_text = self.as_(self.amin).get('/api/reports/khadem-week.csv').content.decode('utf-8-sig')
        self.assertIn('مدارس الأحد', csv_text)
        self.assertIn('كورال', csv_text)
        self.assertIn('✓', csv_text)
        self.assertEqual(self.as_(self.k1).get('/api/reports/khadem-week/').status_code, 403)
        self.assertEqual(self.as_(self.amin).get('/api/reports/khadem-week/', {'week': 'bad'}).status_code, 400)

    def test_week_start_helper_is_saturday(self):
        self.assertEqual(reports.week_start_from('2026-11-10'), dt.date(2026, 11, 7))
        self.assertEqual(reports.week_start_from('2026-11-07'), dt.date(2026, 11, 7))


class GiftListTests(ApiBase):
    def test_attendance_of_4_or_more_fridays_in_the_month(self):
        backdate_join(self.m1, self.m2)
        days = [dt.date(2026, 10, d) for d in (2, 9, 16, 23, 30)]
        for i, d in enumerate(days):
            mark(self.m1, d, 'حضور' if i != 2 else 'غياب')   # 4 من 5
            if i < 3:
                mark(self.m2, d, 'حضور')                     # 3 بس
        data = self.as_(self.amin).get('/api/reports/attendance/', {'month': '2026-10'}).json()
        self.assertEqual(data['gift_min'], 4)
        self.assertEqual([r['code'] for r in data['gift_list']], ['S101'])
        loose = self.as_(self.amin).get('/api/reports/attendance/', {'month': '2026-10', 'min': 3}).json()
        self.assertEqual([r['code'] for r in loose['gift_list']], ['S101', 'S102'])


# ====================================================== النسخة 7
class TripsV2Tests(ApiBase):
    def setUp(self):
        super().setUp()
        res = self.as_(self.amin).post('/api/trips/', {'name': 'رحلة الصيف', 'price': '250', 'trip_date': '2026-12-20'}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.trip = Trip.objects.get()
        self.tid = self.trip.id

    def pay(self, who, kid, amount, **extra):
        return self.as_(who).post(f'/api/trips/{self.tid}/payments/', {'makhdoum_id': kid.id, 'amount': amount, **extra}, format='json')

    def detail(self, who):
        return self.as_(who).get(f'/api/trips/{self.tid}/').json()

    def post(self, who, path, body):
        return self.as_(who).post(f'/api/trips/{self.tid}/{path}', body, format='json')

    def teams(self, spec):
        res = self.post(self.amin, 'teams/', {'teams': spec})
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_only_amin_and_abouna_create_and_price_is_saved(self):
        self.assertEqual(self.trip.price, Decimal('250'))
        self.assertEqual(self.trip.stage, self.stage1)
        self.assertEqual(self.as_(self.k1).post('/api/trips/', {'name': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.as_(self.abouna).post('/api/trips/', {'name': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.as_(self.abouna).post('/api/trips/', {'name': 'x', 'stage': self.stage2.id, 'price': '10'}, format='json').status_code, 201)
        self.assertEqual(self.as_(self.amin).post('/api/trips/', {'name': 'x', 'price': 'abc'}, format='json').status_code, 400)

    def test_payment_books_the_kid_and_tracks_remaining_and_receiver(self):
        res = self.pay(self.k1, self.m1, '100')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.json()['remaining'], res.json()['booked_now']), (150.0, True))
        self.assertEqual(self.pay(self.k1, self.m1, '200').status_code, 400)          # أكبر من المتبقي
        self.assertEqual(self.pay(self.k2, self.m1, '150').json()['remaining'], 0.0)
        row = self.detail(self.amin)['bookings'][0]
        self.assertEqual((row['paid'], row['remaining']), (250.0, 0.0))
        self.assertEqual({r['name']: r['amount'] for r in row['received_by']}, {'kero': 100.0, 'mina': 150.0})
        self.assertEqual(self.pay(self.k1, self.m1, '0').status_code, 400)
        self.assertEqual(self.pay(self.k1, self.m_other, '10').status_code, 400)       # مخدوم من مرحلة تانية
        self.assertEqual(self.pay(make_khadem('outsider', self.stage2), self.m1, '10').status_code, 404)
        self.assertTrue(AuditLog.objects.filter(action='trip_payment').exists())

    def test_zero_price_trip_still_accepts_payments(self):
        Trip.objects.filter(pk=self.tid).update(price=0)
        self.assertEqual(self.pay(self.k1, self.m1, '50').status_code, 201)

    def test_owing_list_and_custody_and_handover(self):
        self.pay(self.k1, self.m1, '100')
        self.pay(self.k2, self.m2, '250')
        d = self.detail(self.amin)
        self.assertEqual([r['code'] for r in d['owing']], ['S101'])
        self.assertEqual({c['name']: (c['collected'], c['balance']) for c in d['custody']}, {'kero': (100.0, 100.0), 'mina': (250.0, 250.0)})
        self.assertEqual((d['summary']['collected'], d['summary']['remaining'], d['summary']['expected']), (350.0, 150.0, 500.0))
        self.assertEqual(self.detail(self.k1)['my_custody']['balance'], 100.0)
        self.assertEqual(self.post(self.k1, 'handovers/', {'khadem_id': self.k1.id, 'amount': 10}).status_code, 403)
        self.assertEqual(self.post(self.amin, 'handovers/', {'khadem_id': self.k1.id, 'amount': 100}).status_code, 200)
        d = self.detail(self.amin)
        # الفلوس اللي أمين الخدمة استلمها بتتضاف لعهدته (مش بتختفي)
        self.assertEqual({c['name']: c['balance'] for c in d['custody']}, {'kero': 0.0, 'mina': 250.0, 'amin': 100.0})
        self.assertEqual(self.detail(self.amin)['my_custody']['taken'], 100.0)
        self.assertEqual(self.post(self.amin, 'handovers/', {'khadem_id': self.k2.id, 'amount': 999}).status_code, 400)   # أكتر من اللي معاه
        self.assertEqual(self.post(self.amin, 'handovers/', {'khadem_id': self.amin.id, 'amount': 10}).status_code, 400)  # مينفعش من نفسه
        hid = d['handovers'][0]['id']
        self.assertEqual(self.as_(self.amin).delete(f'/api/trips/{self.tid}/handovers/{hid}/').status_code, 200)
        self.assertEqual(self.detail(self.k1)['my_custody']['balance'], 100.0)

    def test_teams_distribution_and_kids_visibility(self):
        self.pay(self.k1, self.m1, '100')
        self.pay(self.k1, self.m2, '100')
        self.assertEqual(self.detail(self.amin)['unassigned_count'], 2)
        self.assertEqual(self.post(self.k1, 'teams/', {'teams': [{'khadem_ids': [self.k1.id]}]}).status_code, 403)
        self.assertEqual(self.post(self.amin, 'teams/', {'teams': [{'khadem_ids': [self.k1.id]}, {'khadem_ids': [self.k1.id]}]}).status_code, 400)  # نفس الخادم في فريقين
        self.assertEqual(self.post(self.amin, 'teams/', {'teams': [{'khadem_ids': [self.amin2.id]}]}).status_code, 400)                           # خادم من مرحلة تانية
        d = self.teams([{'name': 'فريق 1', 'khadem_ids': [self.k1.id]}, {'name': 'فريق 2', 'khadem_ids': [self.k2.id]}])
        self.assertEqual(len(d['going_khadem']), 2)
        self.assertEqual(self.post(self.amin, 'distribute/', {}).status_code, 200)
        k1_kids, k2_kids = self.detail(self.k1)['my_kids'], self.detail(self.k2)['my_kids']
        self.assertEqual((len(k1_kids), len(k2_kids)), (1, 1))
        self.assertNotEqual(k1_kids[0]['code'], k2_kids[0]['code'])
        # نقل مخدوم لفريق تاني
        team1 = self.detail(self.amin)['teams'][0]['id']
        moved = self.post(self.amin, 'assign/', {'records': [{'makhdoum_id': k2_kids[0]['makhdoum_id'], 'team_id': team1}]})
        self.assertEqual(moved.json()['saved'], 1)
        self.assertEqual(len(self.detail(self.k1)['my_kids']), 2)
        # تعديل الفرق مع الاحتفاظ بالـ id بيحافظ على التوزيع
        teams = self.detail(self.amin)['teams']
        self.teams([{'id': teams[0]['id'], 'name': 'الأول', 'khadem_ids': [self.k1.id]}, {'id': teams[1]['id'], 'name': 'التاني', 'khadem_ids': [self.k2.id]}])
        self.assertEqual(len(self.detail(self.k1)['my_kids']), 2)
        self.assertEqual(self.detail(self.k1)['teams'][0]['name'], 'الأول')

    def test_cancel_refund_and_reactivation(self):
        self.pay(self.k1, self.m1, '100')
        self.assertEqual(self.post(self.k2, 'cancel/', {'makhdoum_id': self.m1.id}).status_code, 400)                       # لازم سبب
        res = self.post(self.k2, 'cancel/', {'makhdoum_id': self.m1.id, 'reason': 'سافر'})
        self.assertEqual((res.status_code, res.json()['refund_due']), (200, 100.0))
        d = self.detail(self.amin)
        self.assertEqual((len(d['refunds_due']), d['booked_count'], d['bookings'][0]['status']), (1, 0, 'cancelled'))
        self.assertEqual(self.post(self.k2, 'refund/', {'makhdoum_id': self.m1.id}).status_code, 403)                       # مش اللي استلم
        self.assertEqual(self.post(self.k1, 'refund/', {'makhdoum_id': self.m1.id, 'amount': 500}).status_code, 400)
        self.assertEqual(self.post(self.k1, 'refund/', {'makhdoum_id': self.m1.id}).json()['refunded'], 100.0)
        self.assertEqual(self.detail(self.amin)['refunds_due'], [])
        self.assertEqual(self.detail(self.k1)['my_custody']['balance'], 0.0)                                                  # الفلوس اترجعت
        self.assertEqual(self.pay(self.k2, self.m1, '50').json()['booked_now'], True)                                        # الحجز رجع
        self.assertEqual(self.detail(self.amin)['bookings'][0]['status'], 'booked')
        self.assertEqual(self.post(self.k1, 'cancel/', {'makhdoum_id': 99999, 'reason': 'x'}).status_code, 400)

    def test_refund_by_amin_is_not_hidden_and_handover_balances_it(self):
        # خادم استلم 100، الحجز اتلغى، وأمين الخدمة هو اللي رد الفلوس لولي الأمر
        self.pay(self.k1, self.m1, '100')
        self.post(self.k2, 'cancel/', {'makhdoum_id': self.m1.id, 'reason': 'سافر'})
        self.assertEqual(self.post(self.amin, 'refund/', {'makhdoum_id': self.m1.id}).status_code, 200)
        by = {c['name']: c for c in self.detail(self.amin)['custody']}
        self.assertEqual((by['kero']['collected'], by['kero']['balance']), (100.0, 100.0))
        self.assertEqual((by['amin']['refunded'], by['amin']['balance']), (100.0, -100.0))     # دفع من جيبه
        # الخادم بيسلّم الفلوس للأمين فالسالب بيتصفّر
        self.assertEqual(self.post(self.amin, 'handovers/', {'khadem_id': self.k1.id, 'amount': 100}).status_code, 200)
        by = {c['name']: c['balance'] for c in self.detail(self.amin)['custody']}
        self.assertEqual((by['kero'], by['amin']), (0.0, 0.0))

    def test_plain_khadem_can_cancel_and_refund_money_he_received(self):
        self.pay(self.k1, self.m1, '100')
        mine = self.detail(self.k1)['my_received']
        self.assertEqual([(r['code'], r['my_amount'], r['status']) for r in mine], [(self.m1.code, 100.0, 'booked')])
        self.assertEqual(self.detail(self.k2)['my_received'], [])                         # k2 مااستلمش حاجة
        self.assertEqual(self.post(self.k1, 'cancel/', {'makhdoum_id': self.m1.id, 'reason': 'سافر'}).status_code, 200)
        self.assertEqual(self.detail(self.k1)['my_received'][0]['refund_due'], 100.0)
        res = self.post(self.k1, 'refund/', {'makhdoum_id': self.m1.id})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()['my_custody']['balance'], res.json()['my_custody']['refunded']), (0.0, 100.0))
        self.assertEqual(self.detail(self.k1)['my_received'][0]['refund_due'], 0)

    def test_offline_payment_is_not_duplicated_when_resent(self):
        first = self.pay(self.k1, self.m1, '100', client_ref='abc-123', note='نقدي')
        again = self.pay(self.k1, self.m1, '100', client_ref='abc-123', note='نقدي')
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertTrue(again.json()['duplicate'])
        self.assertEqual(TripPayment.objects.count(), 1)
        self.assertEqual(self.detail(self.k1)['my_custody']['collected'], 100.0)
        self.assertEqual(self.pay(self.k1, self.m1, '50', client_ref='other').status_code, 201)   # مرجع تاني = دفعة تانية

    def test_plain_khadem_payload_has_no_manager_data_but_has_kids_for_search(self):
        self.pay(self.k1, self.m1, '100')
        d = self.detail(self.k1)
        for key in ('bookings', 'owing', 'custody', 'summary'):
            self.assertNotIn(key, d)
        self.assertEqual({k['code'] for k in d['kids']}, {self.m1.code, self.m2.code})
        self.assertEqual([k['booked'] for k in d['kids'] if k['code'] == self.m1.code], [True])

    def test_superuser_without_khadem_profile_can_register_payment(self):
        root = User.objects.create_superuser('root', password='Str0ng-pass-1')
        self.api.force_authenticate(user=root)
        res = self.api.post(f'/api/trips/{self.tid}/payments/', {'makhdoum_id': self.m1.id, 'amount': 50}, format='json')
        self.assertEqual(res.status_code, 201, res.content)

    def test_boarding_rules(self):
        self.pay(self.k1, self.m1, '100')
        self.pay(self.k1, self.m2, '100')
        self.teams([{'khadem_ids': [self.k1.id]}, {'khadem_ids': [self.k2.id]}])
        self.post(self.amin, 'distribute/', {})
        mine = self.detail(self.k1)['my_kids'][0]['makhdoum_id']
        other = self.detail(self.k2)['my_kids'][0]['makhdoum_id']
        self.assertEqual(self.post(self.k1, 'board/', {'records': [{'type': 'kid', 'id': mine, 'direction': 'go', 'value': True}]}).json()['saved'], 1)
        self.assertEqual(self.post(self.k1, 'board/', {'records': [{'type': 'kid', 'id': other, 'direction': 'go', 'value': True}]}).status_code, 400)
        self.assertEqual(self.post(self.k1, 'board/', {'records': [{'type': 'khadem', 'id': self.k1.id, 'direction': 'back', 'value': True}]}).json()['saved'], 1)
        self.assertEqual(self.post(self.k2, 'board/', {'records': [{'type': 'khadem', 'id': self.k1.id, 'direction': 'go', 'value': True}]}).status_code, 400)
        self.assertEqual(self.post(self.amin, 'board/', {'records': [{'type': 'kid', 'id': other, 'direction': 'back', 'value': True}]}).json()['saved'], 1)
        d = self.detail(self.amin)
        flags = {b['makhdoum_id']: (b['boarded_go'], b['boarded_back']) for b in d['bookings']}
        self.assertEqual((flags[mine], flags[other]), ((True, False), (False, True)))
        self.assertEqual([(g['name'], g['boarded_back']) for g in d['going_khadem'] if g['name'] == 'kero'], [('kero', True)])

    def test_payment_delete_rules(self):
        pid = self.pay(self.k1, self.m1, '100').json()['id']
        self.assertEqual(self.as_(self.k2).delete(f'/api/trips/{self.tid}/payments/{pid}/').status_code, 403)
        self.assertEqual(self.as_(self.k1).delete(f'/api/trips/{self.tid}/payments/{pid}/').status_code, 200)
        pid = self.pay(self.k1, self.m1, '100').json()['id']
        TripPayment.objects.filter(pk=pid).update(created_at=timezone_now() - dt.timedelta(hours=25))
        self.assertEqual(self.as_(self.k1).delete(f'/api/trips/{self.tid}/payments/{pid}/').status_code, 403)
        self.assertEqual(self.as_(self.amin).delete(f'/api/trips/{self.tid}/payments/{pid}/').status_code, 200)
        self.assertEqual(TripPayment.objects.count(), 0)

    def test_manual_booking_custom_price_and_edit(self):
        self.assertEqual(self.post(self.k1, 'bookings/', {'makhdoum_id': self.m1.id}).status_code, 403)
        self.assertEqual(self.post(self.amin, 'bookings/', {'makhdoum_id': self.m1.id, 'custom_price': '100'}).status_code, 200)
        self.assertEqual(self.pay(self.k1, self.m1, '100').json()['remaining'], 0.0)
        res = self.as_(self.amin).patch(f'/api/trips/{self.tid}/', {'price': '300', 'name': 'اسم جديد'}, format='json')
        self.assertEqual((res.status_code, res.json()['trip']['price'], res.json()['trip']['name']), (200, 300.0, 'اسم جديد'))
        self.assertEqual(self.as_(self.k1).patch(f'/api/trips/{self.tid}/', {'price': '1'}, format='json').status_code, 403)

    def test_visibility_csv_and_delete(self):
        self.pay(self.k1, self.m1, '100')
        self.assertEqual(self.as_(self.amin2).get(f'/api/trips/{self.tid}/').status_code, 404)
        text = self.as_(self.amin).get(f'/api/trips/{self.tid}/roster.csv').content.decode('utf-8-sig')
        self.assertIn('S101', text)
        self.assertEqual(self.as_(self.k1).get(f'/api/trips/{self.tid}/roster.csv').status_code, 403)
        self.assertEqual(self.as_(self.k1).delete(f'/api/trips/{self.tid}/').status_code, 403)
        Trip.objects.filter(pk=self.tid).update(is_active=False)
        self.assertEqual(self.as_(self.k1).get('/api/trips/').json(), [])
        self.assertEqual(len(self.as_(self.amin).get('/api/trips/').json()), 1)
        self.assertEqual(self.as_(self.amin).delete(f'/api/trips/{self.tid}/').status_code, 200)
        self.assertEqual(TripBooking.objects.count(), 0)

    def test_trip_list_shows_my_team_count(self):
        self.pay(self.k1, self.m1, '100')
        self.teams([{'khadem_ids': [self.k1.id, self.k2.id]}])
        self.post(self.amin, 'distribute/', {})
        row = self.as_(self.k1).get('/api/trips/').json()[0]
        self.assertEqual((row['booked'], row['my_count'], row['going']), (1, 1, True))
        self.assertFalse(self.as_(self.amin).get('/api/trips/').json()[0]['going'])


from decimal import Decimal  # noqa: E402
from unittest import mock as umock  # noqa: E402

from church_attendance.models import MakhdoumNote, Task, TaskAssignment, LessonPlan, EftikadRecord  # noqa: E402


class ProfileAndNotesTests(ApiBase):
    def test_profile_content_and_scope(self):
        self.m1.birth_date = dt.date.today().replace(year=dt.date.today().year - 10)
        self.m1.save()
        exam = Exam.objects.create(title='قبطي', stage=self.stage1, max_score=50, pass_score=25)
        ExamResult.objects.create(exam=exam, makhdoum=self.m1, score=Decimal('20.5'))
        EftikadRecord.objects.create(makhdoum=self.m1, khadem=self.k2, week_start_date=reports.current_week_start(), is_done=True, eftikad_type='زيارة')
        data = self.as_(self.k1).get(f'/api/makhdomeen/{self.m1.id}/profile/').json()
        self.assertEqual(data['info']['code'], 'S101')
        self.assertNotIn('birth_date', data['info'])                       # للأمين وأبونا بس
        self.assertEqual((data['exams'][0]['score'], data['exams'][0]['low'], data['exams'][0]['passed']), (20.5, True, False))
        self.assertEqual(data['eftikad'][0]['by'], 'mina')
        self.assertIn('birth_date', self.as_(self.amin).get(f'/api/makhdomeen/{self.m1.id}/profile/').json()['info'])
        self.assertEqual(self.as_(self.k1).get(f'/api/makhdomeen/{self.m_other.id}/profile/').status_code, 404)
        self.assertEqual(APIClient().get(f'/api/makhdomeen/{self.m1.id}/profile/').status_code, 401)

    def test_private_notes(self):
        url = f'/api/makhdomeen/{self.m1.id}/notes/'
        self.assertEqual(self.as_(self.k1).post(url, {'text': ''}, format='json').status_code, 400)
        self.assertEqual(self.as_(self.k1).post(url, {'text': 'ظروف أسرية'}, format='json').status_code, 201)
        notes = self.as_(self.k2).get(f'/api/makhdomeen/{self.m1.id}/profile/').json()['notes']
        self.assertEqual((notes[0]['text'], notes[0]['author'], notes[0]['can_delete']), ('ظروف أسرية', 'kero', False))
        nid = notes[0]['id']
        self.assertEqual(self.as_(self.k2).delete(f'{url}{nid}/').status_code, 403)
        self.assertEqual(self.as_(self.amin).delete(f'{url}{nid}/').status_code, 200)
        self.assertEqual(MakhdoumNote.objects.count(), 0)
        self.assertEqual(self.as_(self.k1).post(f'/api/makhdomeen/{self.m_other.id}/notes/', {'text': 'x'}, format='json').status_code, 404)
        MakhdoumNote.objects.create(makhdoum=self.m1, text='ظروف أسرية')
        self.assertNotContains(self.client.get('/', {'code': 'S101'}), 'ظروف')   # مبتظهرش للأهالي


class SearchTests(ApiBase):
    def test_arabic_normalization_phone_and_scope(self):
        self.m1.name, self.m1.parent_phone = 'أحمد مينا', '01012345678'
        self.m1.save()
        names = lambda who, q: [r['name'] for r in self.as_(who).get('/api/search/', {'q': q}).json()['results']]  # noqa: E731
        self.assertEqual(names(self.k1, 'احمد'), ['أحمد مينا'])
        self.assertEqual(names(self.k1, 'مينا أحمد'), ['أحمد مينا'])
        self.assertEqual(names(self.k1, '12345'), ['أحمد مينا'])           # من التليفون
        self.assertEqual(names(self.k1, 's101'), ['أحمد مينا'])
        self.assertEqual(names(self.k1, 'مرحلة تانية'), [])                # مخدوم من مرحلة تانية
        self.assertEqual(names(self.abouna, 'مرحلة تانية'), ['مخدوم مرحلة تانية'])
        self.assertEqual(names(self.k1, 'a'), [])
        kinds = {r['type'] for r in self.as_(self.amin).get('/api/search/', {'q': 'kero'}).json()['results']}
        self.assertEqual(kinds, {'khadem'})
        self.assertEqual(self.as_(self.k1).get('/api/search/', {'q': 'kero'}).json()['results'], [])   # الخادم مبيدورش على خدام


class BulkAddTests(ApiBase):
    LINES = 'مينا جرجس\nمريم عادل\tبنت\t01012345678\t2015-03-20\nمخدوم 1\nمينا جرجس\nab'

    def post(self, who, **extra):
        body = {'letter': 'C', 'lines': self.LINES, **extra}
        return self.as_(who).post('/api/makhdoumin/bulk/', body, format='json')

    def test_preview_flags_duplicates_and_invalid(self):
        res = self.post(self.amin, dry_run=True)
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertEqual(data['summary'], {'total': 5, 'new': 2, 'duplicates': 2, 'invalid': 1})
        self.assertEqual([r['code'] for r in data['rows']], ['C1', 'C2', None, None, None])
        self.assertEqual((data['rows'][1]['gender'], data['rows'][1]['phone']), ('F', '01012345678'))
        self.assertEqual(Makhdoum.objects.filter(code__startswith='C').count(), 0)

    def test_confirm_creates_with_sequential_codes_and_continues_numbering(self):
        res = self.post(self.amin)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual([c['code'] for c in res.json()['created']], ['C1', 'C2'])
        girl = Makhdoum.objects.get(code='C2')
        self.assertEqual((girl.gender, girl.parent_phone, girl.birth_date, girl.stage), ('F', '01012345678', dt.date(2015, 3, 20), self.stage1))
        again = self.as_(self.amin).post('/api/makhdoumin/bulk/', {'letter': 'c', 'lines': 'كيرلس سامي', 'default_gender': 'M'}, format='json')
        self.assertEqual((again.json()['created'][0]['code'], Makhdoum.objects.get(code='C3').gender), ('C3', 'M'))
        self.assertTrue(AuditLog.objects.filter(action='bulk_add').exists())

    def test_permissions_and_validation(self):
        self.assertEqual(self.post(self.k1).status_code, 403)
        self.assertEqual(self.as_(self.amin).post('/api/makhdoumin/bulk/', {'letter': '1', 'lines': 'اسم كامل'}, format='json').status_code, 400)
        self.assertEqual(self.as_(self.amin).post('/api/makhdoumin/bulk/', {'letter': 'C', 'lines': ''}, format='json').status_code, 400)
        self.assertEqual(self.post(self.abouna).status_code, 400)                                  # أبونا لازم يحدد المرحلة
        ok = self.post(self.abouna, stage=self.stage2.id)
        self.assertEqual(ok.status_code, 201)
        self.assertEqual(Makhdoum.objects.get(code='C1').stage, self.stage2)


class TaskApiTests(ApiBase):
    def test_create_assign_done_and_scope(self):
        with umock.patch('service.extras.send_push_to_users') as push:
            res = self.as_(self.amin).post('/api/tasks/', {'title': 'تجهيز هدايا', 'due_date': '2026-12-01', 'khadem_ids': [self.k1.id]}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(push.call_args.args[0], {self.k1.user_id})
        tid = res.json()['id']
        self.assertEqual(len(self.as_(self.k1).get('/api/tasks/').json()), 1)
        self.assertEqual(self.as_(self.k2).get('/api/tasks/').json(), [])                    # مش متسجلة عليه
        self.assertEqual(self.as_(self.k2).post(f'/api/tasks/{tid}/', {'done': True}, format='json').status_code, 404)
        self.assertEqual(self.as_(self.k1).post(f'/api/tasks/{tid}/', {'done': True}, format='json').json()['done'], True)
        mine = self.as_(self.k1).get('/api/tasks/').json()[0]
        self.assertEqual((mine['my_done'], mine['overdue']), (True, False))
        manager = self.as_(self.amin).get('/api/tasks/').json()[0]
        self.assertEqual(manager['assignees'], [{'khadem_id': self.k1.id, 'name': 'kero', 'done': True}])
        self.assertEqual(self.as_(self.amin).post(f'/api/tasks/{tid}/', {'done': False, 'khadem_id': self.k1.id}, format='json').json()['done'], False)
        self.assertEqual(self.as_(self.k1).get('/api/summary/').json()['tasks_pending'], 1)

    def test_permissions_all_khadem_and_delete(self):
        self.assertEqual(self.as_(self.k1).post('/api/tasks/', {'title': 'x'}, format='json').status_code, 403)
        res = self.as_(self.amin).post('/api/tasks/', {'title': 'للكل', 'khadem_ids': 'all'}, format='json')
        self.assertEqual(TaskAssignment.objects.count(), Khadem.objects.filter(stage=self.stage1, is_active=True).count())
        tid = res.json()['id']
        self.assertEqual(self.as_(self.k1).delete(f'/api/tasks/{tid}/').status_code, 403)
        self.assertEqual(self.as_(self.amin2).delete(f'/api/tasks/{tid}/').status_code, 403)
        self.assertEqual(self.as_(self.amin).delete(f'/api/tasks/{tid}/').status_code, 200)
        self.assertEqual(Task.objects.count(), 0)
        self.assertEqual(self.as_(self.amin).post('/api/tasks/', {'title': ''}, format='json').status_code, 400)


class LessonPlanApiTests(ApiBase):
    def test_plan_week_normalization_update_and_visibility(self):
        res = self.as_(self.amin).post('/api/plans/', {'week': '2026-11-10', 'title': 'درس الصلاة'}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['week_start'], '2026-11-07')                        # بيرجع للسبت
        self.as_(self.amin).post('/api/plans/', {'week': '2026-11-08', 'title': 'درس معدّل'}, format='json')
        self.assertEqual(LessonPlan.objects.count(), 1)
        self.assertEqual(LessonPlan.objects.get().title, 'درس معدّل')
        self.assertEqual(self.as_(self.k1).post('/api/plans/', {'week': '2026-11-10', 'title': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.as_(self.amin).post('/api/plans/', {'week': '2026-11-10', 'title': ''}, format='json').status_code, 400)

    def test_prep_links_to_current_plan_and_summary_uses_it(self):
        start = reports.current_week_start()
        plan = self.as_(self.amin).post('/api/plans/', {'week': start.isoformat(), 'title': 'درس الأسبوع'}, format='json').json()
        self.assertTrue(plan['is_current'])
        self.assertEqual([p['title'] for p in self.as_(self.k1).get('/api/plans/').json()], ['درس الأسبوع'])
        self.as_(self.k1).post('/api/lessons/', {'title': 'تحضيري', 'content': 'نص'}, format='multipart')
        self.assertEqual(LessonPrep.objects.get().plan_id, plan['id'])
        st = self.as_(self.amin).get('/api/stage-summary/').json()['stages'][0]
        self.assertEqual((st['khadem_without_prep'], st['plan']['title']), (['mina'], 'درس الأسبوع'))
        self.assertEqual(self.as_(self.k1).get('/api/lessons/').json()[0]['plan_title'], 'درس الأسبوع')
        LessonPrep.objects.update(plan=None)    # تحضير مش مربوط بالخطة = مش بيتحسب لما فيه خطة
        st = self.as_(self.amin).get('/api/stage-summary/').json()['stages'][0]
        self.assertEqual(sorted(st['khadem_without_prep']), ['kero', 'mina'])


class PeriodReportApiTests(ApiBase):
    def setUp(self):
        super().setUp()
        backdate_join(self.m1, self.m2)
        for d in (dt.date(2026, 10, 2), dt.date(2026, 10, 9)):
            mark(self.m1, d, 'حضور')
            mark(self.m2, d, 'حضور' if d.day == 2 else 'غياب')
        FinancialRecord.objects.create(stage=self.stage1, record_type='إيراد', amount=Decimal('300'), description='ع')
        FinancialRecord.objects.filter(stage=self.stage1).update(date=dt.date(2026, 10, 5))

    def test_monthly_report(self):
        data = self.as_(self.amin).get('/api/reports/period/', {'scope': 'month', 'month': '2026-10'}).json()
        self.assertEqual((data['attendance']['sessions'], data['attendance']['average_percent']), (2, 75))
        self.assertEqual(data['finance'], {'income': 300.0, 'expense': 0.0, 'net': 300.0})
        self.assertEqual(data['monthly'], [])
        self.assertIn('2026', data['label'])
        self.assertEqual(self.as_(self.k1).get('/api/reports/period/').status_code, 403)
        self.assertEqual(self.as_(self.amin).get('/api/reports/period/', {'scope': 'month', 'month': 'x'}).status_code, 400)

    def test_yearly_report_covers_academic_year(self):
        data = self.as_(self.amin).get('/api/reports/period/', {'scope': 'year', 'year': 2026}).json()
        self.assertEqual((data['from'], data['to']), ('2026-09-01', '2027-08-31'))
        self.assertEqual(len(data['monthly']), 12)
        self.assertEqual({m['month']: m['sessions'] for m in data['monthly']}['2026-10'], 2)
        self.assertEqual(data['finance']['income'], 300.0)

    def test_khadem_month_report_and_alerts(self):
        d1, d2 = dt.date.today() - dt.timedelta(days=14), dt.date.today() - dt.timedelta(days=7)
        for d in (d1, d2):
            KhademAttendance.objects.create(khadem=self.k1, date=d, is_present=True)
            KhademAttendance.objects.create(khadem=self.k2, date=d, is_present=False)
        flagged = reports.khadem_streaks(self.stage1)
        self.assertEqual([(f['name'], f['streak']) for f in flagged], [('mina', 2)])
        alerts = self.as_(self.amin).get('/api/summary/').json()['khadem_alerts']
        self.assertEqual([a['name'] for a in alerts], ['mina'])
        self.assertEqual(self.as_(self.k1).get('/api/summary/').json()['khadem_alerts'], [])
        report = self.as_(self.amin).get('/api/reports/khadem-month/', {'month': d2.strftime('%Y-%m')}).json()
        self.assertIn('mina', [r['name'] for r in report['rows']])
        st = self.as_(self.amin).get('/api/stage-summary/').json()['stages'][0]
        self.assertEqual([k['name'] for k in st['khadem_at_risk']], ['mina'])

    def test_finalize_sends_khadem_absence_alert(self):
        d1, d2 = dt.date.today() - dt.timedelta(days=14), dt.date.today() - dt.timedelta(days=7)
        for d in (d1, d2):
            KhademAttendance.objects.create(khadem=self.k1, date=d, is_present=True)
            KhademAttendance.objects.create(khadem=self.k2, date=d, is_present=False)
            KhademAttendance.objects.create(khadem=self.amin, date=d, is_present=True)
        with umock.patch('service.views.notify_khadem_streaks') as notify:
            res = self.as_(self.amin).post('/api/khadem-attendance/finalize/', {'date': d2.isoformat()}, format='json')
        self.assertEqual(res.status_code, 200)
        notify.assert_called_once()
        self.assertEqual([a['name'] for a in res.json()['alerts']], ['mina'])


class BackupApiTests(ApiBase):
    def test_superuser_only_download_and_status(self):
        boss = make_khadem('boss', self.stage1)
        boss.user.is_superuser = True
        boss.user.save()
        res = self.as_(boss).get('/api/backup/download/')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.content.startswith(b'SQLite format 3'))
        self.assertEqual(self.as_(self.amin).get('/api/backup/download/').status_code, 403)
        self.assertIn('backup_days', self.as_(boss).get('/api/summary/').json())
        self.assertNotIn('backup_days', self.as_(self.amin).get('/api/summary/').json())
        self.assertTrue(AuditLog.objects.filter(action='backup_download').exists())


class ViewerAndDiagnosticsTests(ApiBase):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        from church_attendance.access import VIEWER_GROUP
        self.viewer = make_khadem('viewer', self.stage1)
        self.viewer.user.groups.add(Group.objects.create(name=VIEWER_GROUP))

    def test_viewer_sees_like_amin_but_cannot_change_anything(self):
        me = self.as_(self.viewer).get('/api/me/').json()
        self.assertTrue(me['khadem']['is_viewer'])
        self.assertIn('قراءة فقط', me['khadem']['role_label'])
        self.assertEqual(self.as_(self.viewer).get('/api/summary/').status_code, 200)
        self.assertEqual(self.as_(self.viewer).get('/api/birthdays/').status_code, 200)       # زي الأمين
        self.assertEqual(self.as_(self.k1).get('/api/birthdays/').status_code, 403)           # الخادم العادي لأ
        res = self.as_(self.viewer).post('/api/trips/', {'name': 'x', 'price': '10'}, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('للقراءة فقط', res.json()['detail'])
        self.assertEqual(self.as_(self.k1).post('/api/trips/', {'name': 'x'}, format='json').status_code, 403)   # مش أمين

    def test_viewer_can_still_manage_own_push_and_logout(self):
        res = self.as_(self.viewer).post('/api/push/subscribe/', {'endpoint': 'https://fcm.googleapis.com/x', 'keys': {'p256dh': 'a' * 20, 'auth': 'b' * 10}}, format='json')
        self.assertNotEqual(res.status_code, 403)

    def test_viewer_sees_full_trip_data_in_read_mode(self):
        trip = self.as_(self.amin).post('/api/trips/', {'name': 'رحلة', 'price': '100'}, format='json').json()['trip']['id']
        d = self.as_(self.viewer).get(f'/api/trips/{trip}/').json()
        self.assertTrue(d['can_manage'])
        self.assertEqual(self.as_(self.viewer).post(f'/api/trips/{trip}/teams/', {'teams': []}, format='json').status_code, 403)

    def test_client_error_is_logged_and_only_abouna_reads_log(self):
        import tempfile, pathlib, logging
        from django.test import override_settings
        path = pathlib.Path(tempfile.mkdtemp()) / 'errors.log'
        handler = logging.FileHandler(path, encoding='utf-8')
        logging.getLogger('church.client').addHandler(handler)
        try:
            with override_settings(ERROR_LOG_PATH=path):
                res = self.as_(self.k1).post('/api/client-error/', {'message': 'Cannot read properties of undefined', 'page': 'trips'}, format='json')
                self.assertEqual(res.status_code, 201)
                handler.flush()
                self.assertEqual(self.as_(self.k1).get('/api/admin/errors/').status_code, 403)
                text = self.as_(self.abouna).get('/api/admin/errors/').json()['text']
                self.assertIn('Cannot read properties', text)
                self.assertEqual(self.as_(self.k1).delete('/api/admin/errors/').status_code, 403)
                self.assertEqual(self.as_(self.abouna).delete('/api/admin/errors/').status_code, 200)
                self.assertEqual(self.as_(self.abouna).get('/api/admin/errors/').json()['text'], '')
        finally:
            logging.getLogger('church.client').removeHandler(handler)
            handler.close()
