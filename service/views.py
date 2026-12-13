import calendar  # noqa: F401
import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.db.models.functions import ExtractDay
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.generics import CreateAPIView, ListAPIView
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from church_attendance import reports
from church_attendance.access import get_khadem, is_amin_like, is_top_admin, is_viewer
from church_attendance.audit import audit
from church_attendance.push import endpoint_allowed, notify_khadem_streaks, push_enabled, push_status, send_push_for_notification, send_test_push
from church_attendance.models import (
    TaskAssignment, ROLE_AMIN, ROLE_KHADEM, Activity, Attendance, Curriculum, EftikadRecord, Exam, ExamResult, FinancialRecord, Khadem,
    KhademAttendance, LessonPlan, LessonPrep, LessonPrepImage, Makhdoum, Notification, PushSubscription, Stage,
)

from .permissions import IsActiveServant, IsAmin, can_manage_activity, makhdoumin_in_scope
from .serializers import (
    AttendanceInputSerializer, AttendanceSerializer, EftikadInputSerializer,
    CurriculumSerializer, FinancialRecordSerializer, can_delete_finance, LessonPrepSerializer, MakhdoumSerializer,
    NotificationSerializer, UserRequestSerializer,
)

MAX_BATCH = 500
MAX_IMAGES = 15
MAX_IMAGE_BYTES = 8 * 1024 * 1024


# ------------------------------------------------------------------ أدوات مساعدة
current_week_start = reports.current_week_start


def records_from(data):
    """يقبل سجل واحد أو قايمة أو {"records": [...]} (للمزامنة الجماعية)."""
    if hasattr(data, 'dict'):
        data = data.dict()
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get('records'), list):
        return data['records']
    return [data]


def parse_date(value, default=None):
    if not value:
        return default
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        return default


def activities_for(user):
    khadem = get_khadem(user)
    if is_top_admin(user):
        return Activity.objects.select_related('stage')
    if is_amin_like(user, khadem):
        return Activity.objects.filter(stage_id=khadem.stage_id).select_related('stage')
    return khadem.assigned_activities.select_related('stage')


def build_me(user):
    khadem = get_khadem(user)
    stage = khadem.stage if khadem else None
    return {
        'user_id': user.pk,
        'username': user.username,
        'is_superuser': user.is_superuser,
        'khadem': {
            'id': khadem.id, 'full_name': khadem.full_name, 'code': khadem.code,
            'role': khadem.role, 'role_label': khadem.get_role_display() + (' (قراءة فقط)' if is_viewer(user) else ''), 'is_viewer': is_viewer(user),
        } if khadem else None,
        'stage': {'id': stage.id, 'name': stage.name, 'meeting_day': stage.meeting_day} if stage else None,
        'activities': [{'id': a.id, 'name': a.name, 'stage_id': a.stage_id} for a in activities_for(user)],
        'stages': [{'id': st.id, 'name': st.name} for st in Stage.objects.order_by('name')] if is_top_admin(user) else [],
    }


# ------------------------------------------------------------------ تسجيل الدخول
class CustomAuthToken(ObtainAuthToken):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'login'

    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data['user']
        khadem = get_khadem(user)
        if not user.is_superuser and not (khadem and khadem.is_active):
            return Response({'error': 'هذا الحساب غير مرتبط بخادم نشط.'}, status=status.HTTP_403_FORBIDDEN)
        token, _ = Token.objects.get_or_create(user=user)
        data = build_me(user)
        data['token'] = token.key
        return Response(data)


class LogoutView(APIView):
    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response({'status': 'success'})


class MeView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        return Response(build_me(request.user))


# ------------------------------------------------------------------ المخدومين
class MakhdoomListView(ListAPIView):
    serializer_class = MakhdoumSerializer
    permission_classes = [IsActiveServant]

    def get_queryset(self):
        qs = makhdoumin_in_scope(self.request.user).select_related('stage').prefetch_related('activities')
        activity_id = self.request.query_params.get('activity_id')
        if activity_id and activity_id.isdigit():
            activity = Activity.objects.filter(pk=activity_id).first()
            if activity is None or not can_manage_activity(self.request.user, activity):
                return qs.none()
            # أعضاء النشاط (مش بس اللي مسؤول عنهم الخادم)
            qs = activity.members.filter(is_active=True).select_related('stage').prefetch_related('activities')
        return qs.order_by('name')


# ------------------------------------------------------------------ أعياد الميلاد
class BirthdaysView(APIView):
    """أعياد ميلاد شهر معين (الافتراضي الشهر الحالي). لأمين الخدمة و أبونا بس."""
    permission_classes = [IsAmin]

    def get(self, request):
        today = datetime.date.today()
        raw = request.query_params.get('month') or today.month
        try:
            month = int(raw)
        except (TypeError, ValueError):
            month = 0
        if not 1 <= month <= 12:
            return Response({'error': 'الشهر لازم يكون من 1 لـ 12.'}, status=status.HTTP_400_BAD_REQUEST)

        qs = (
            makhdoumin_in_scope(request.user)
            .filter(birth_date__month=month)
            .select_related('stage')
            .annotate(bday=ExtractDay('birth_date'))
            .order_by('bday', 'name')
        )
        records = []
        for m in qs:
            records.append({
                'id': m.id, 'code': m.code, 'name': m.name, 'stage_name': m.stage.name,
                'birth_date': m.birth_date, 'day': m.bday,
                'turning_age': today.year - m.birth_date.year,
                'parent_phone': m.parent_phone,
                'is_today': (m.birth_date.month, m.birth_date.day) == (today.month, today.day),
            })
        return Response({'month': month, 'count': len(records), 'records': records})


# ------------------------------------------------------------------ الحضور
class AttendanceView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        day = parse_date(request.query_params.get('date'), datetime.date.today())
        activity_id = request.query_params.get('activity_id')
        qs = Attendance.objects.filter(date=day)
        if activity_id:
            activity = get_object_or_404(Activity, pk=activity_id)
            if not can_manage_activity(request.user, activity):
                return Response({'error': 'مش مسؤول عن النشاط ده.'}, status=status.HTTP_403_FORBIDDEN)
            qs = qs.filter(activity=activity)
        else:
            qs = qs.filter(activity__isnull=True, makhdoum__in=makhdoumin_in_scope(request.user))
        return Response(AttendanceSerializer(qs, many=True).data)

    def post(self, request):
        records = records_from(request.data)
        if not records or len(records) > MAX_BATCH:
            return Response({'error': f'ابعت من 1 إلى {MAX_BATCH} سجل.'}, status=status.HTTP_400_BAD_REQUEST)

        school_ids = set(makhdoumin_in_scope(request.user).values_list('id', flat=True))
        activity_cache = {}
        saved, errors = 0, []
        today = datetime.date.today()

        with transaction.atomic():
            for index, rec in enumerate(records):
                ser = AttendanceInputSerializer(data=rec)
                if not ser.is_valid():
                    errors.append({'index': index, 'error': 'بيانات غير صحيحة', 'details': ser.errors})
                    continue
                v = ser.validated_data
                day = v.get('date') or today
                if day > today:
                    errors.append({'index': index, 'error': 'التاريخ في المستقبل'})
                    continue

                activity_id = v['activity_id']
                if activity_id is None:
                    if v['makhdoum_id'] not in school_ids:
                        errors.append({'index': index, 'error': 'المخدوم ده مش من مخدوميك'})
                        continue
                else:
                    if activity_id not in activity_cache:
                        activity_cache[activity_id] = Activity.objects.filter(pk=activity_id).first()
                    activity = activity_cache[activity_id]
                    if activity is None or not can_manage_activity(request.user, activity):
                        errors.append({'index': index, 'error': 'مش مسؤول عن النشاط ده'})
                        continue
                    if not activity.members.filter(pk=v['makhdoum_id'], is_active=True).exists():
                        errors.append({'index': index, 'error': 'المخدوم مش مشترك في النشاط ده'})
                        continue

                Attendance.objects.update_or_create(
                    makhdoum_id=v['makhdoum_id'], date=day, activity_id=activity_id,
                    defaults={'status': v['status']},
                )
                saved += 1

        code = status.HTTP_400_BAD_REQUEST if (errors and saved == 0) else status.HTTP_200_OK
        return Response({'saved': saved, 'errors': errors}, status=code)


class FinalizeAttendanceView(APIView):
    """إنهاء الكشف: كل مخدوم ملوش تسجيل في اليوم ده يتسجل غياب تلقائي (من غير ما يلمس اللي اتسجل)."""
    permission_classes = [IsActiveServant]

    def post(self, request):
        today = datetime.date.today()
        day = parse_date(request.data.get('date'), today)
        if day > today:
            return Response({'error': 'التاريخ في المستقبل.'}, status=status.HTTP_400_BAD_REQUEST)

        raw = str(request.data.get('activity_id') or '')
        activity = None
        if raw and raw != '0':
            activity = Activity.objects.filter(pk=raw).first() if raw.isdigit() else None
            if activity is None:
                return Response({'error': 'النشاط غير موجود.'}, status=status.HTTP_400_BAD_REQUEST)
            if not can_manage_activity(request.user, activity):
                return Response({'error': 'مش مسؤول عن النشاط ده.'}, status=status.HTTP_403_FORBIDDEN)
            people = activity.members.filter(is_active=True)
        else:
            people = makhdoumin_in_scope(request.user)

        already = set(Attendance.objects.filter(date=day, activity=activity).values_list('makhdoum_id', flat=True))
        rows = [
            Attendance(makhdoum_id=pk, date=day, status='غياب', activity=activity)
            for pk in people.values_list('id', flat=True) if pk not in already
        ]
        Attendance.objects.bulk_create(rows, ignore_conflicts=True)
        audit(request.user, 'attendance_finalize', f'إنهاء كشف {day} ({activity.name if activity else "مدارس الأحد"}): غياب {len(rows)}', activity.stage if activity else getattr(get_khadem(request.user), 'stage', None))
        return Response({'absent_marked': len(rows)})


# ------------------------------------------------------------------ الافتقاد
class EftikadView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        week = parse_date(request.query_params.get('week_start_date'), current_week_start())
        makhdoumin = list(makhdoumin_in_scope(request.user).order_by('name'))
        done = {r.makhdoum_id: r for r in EftikadRecord.objects.filter(week_start_date=week, makhdoum__in=makhdoumin).select_related('khadem')}
        flags = reports.risk_flags(makhdoumin)
        rows = []
        for m in makhdoumin:
            rec = done.get(m.id)
            rows.append({
                'at_risk': m.id in flags,
                'risk_reasons': flags[m.id]['reasons'] if m.id in flags else [],
                'makhdoum_id': m.id, 'code': m.code, 'name': m.name,
                'parent_phone': m.parent_phone,
                'is_done': bool(rec and rec.is_done),
                'done_by': rec.khadem.full_name if rec and rec.is_done else None,
                'eftikad_type': rec.eftikad_type if rec else None,
                'date_done': rec.date_done if rec else None,
            })
        rows.sort(key=lambda r: not r['at_risk'])  # المحتاجين افتقاد فوق (الترتيب بالاسم محفوظ جوه كل مجموعة)
        return Response({'week_start_date': week, 'at_risk_count': len(flags), 'records': rows})

    def post(self, request):
        khadem = get_khadem(request.user)
        if khadem is None:
            return Response({'error': 'لازم حسابك يكون مربوط بخادم.'}, status=status.HTTP_403_FORBIDDEN)
        records = records_from(request.data)
        if not records or len(records) > MAX_BATCH:
            return Response({'error': f'ابعت من 1 إلى {MAX_BATCH} سجل.'}, status=status.HTTP_400_BAD_REQUEST)

        allowed = set(makhdoumin_in_scope(request.user).values_list('id', flat=True))
        saved, errors = 0, []
        with transaction.atomic():
            for index, rec in enumerate(records):
                ser = EftikadInputSerializer(data=rec)
                if not ser.is_valid():
                    errors.append({'index': index, 'error': 'بيانات غير صحيحة', 'details': ser.errors})
                    continue
                v = ser.validated_data
                if v['makhdoum_id'] not in allowed:
                    errors.append({'index': index, 'error': 'المخدوم ده مش من مخدوميك'})
                    continue
                EftikadRecord.objects.update_or_create(
                    makhdoum_id=v['makhdoum_id'],
                    week_start_date=v.get('week_start_date') or current_week_start(),
                    defaults={
                        'khadem': khadem,
                        'is_done': v['is_done'],
                        'eftikad_type': v.get('eftikad_type'),
                        'date_done': datetime.date.today() if v['is_done'] else None,
                    },
                )
                saved += 1
        code = status.HTTP_400_BAD_REQUEST if (errors and saved == 0) else status.HTTP_200_OK
        return Response({'saved': saved, 'errors': errors}, status=code)


# ------------------------------------------------------------------ التحضير
class LessonPrepView(APIView):
    permission_classes = [IsActiveServant]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        khadem = get_khadem(request.user)
        qs = LessonPrep.objects.select_related('khadem', 'stage').prefetch_related('images')
        if is_top_admin(request.user):
            pass
        elif is_amin_like(request.user, khadem):
            qs = qs.filter(stage_id=khadem.stage_id)
        else:
            qs = qs.filter(khadem=khadem)
        wanted = request.query_params.get('status')
        if wanted:
            qs = qs.filter(status=wanted)
        data = LessonPrepSerializer(qs.order_by('-id')[:200], many=True, context={'request': request}).data
        return Response(data)

    def post(self, request):
        khadem = get_khadem(request.user)
        if khadem is None or khadem.stage is None:
            return Response({'error': 'لازم تكون معيّن على مرحلة.'}, status=status.HTTP_400_BAD_REQUEST)

        title = (request.data.get('title') or '').strip()[:200]
        content = (request.data.get('content') or '').strip()
        files = request.FILES.getlist('images')
        if not title:
            return Response({'error': 'اكتب عنوان الدرس.'}, status=status.HTTP_400_BAD_REQUEST)
        if not files and not content:
            return Response({'error': 'ارفع صورة أو اكتب نص التحضير.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(files) > MAX_IMAGES:
            return Response({'error': f'الحد الأقصى {MAX_IMAGES} صورة.'}, status=status.HTTP_400_BAD_REQUEST)

        image_checker = serializers.ImageField()
        checked = []
        for f in files:
            if f.size > MAX_IMAGE_BYTES:
                return Response({'error': 'حجم الصورة أكبر من 8 ميجا.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                checked.append(image_checker.run_validation(f))
            except (serializers.ValidationError, DjangoValidationError):
                return Response({'error': 'أحد الملفات مش صورة صحيحة.'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            plan = None
            raw_plan = str(request.data.get('plan') or '')
            if raw_plan.isdigit():
                plan = LessonPlan.objects.filter(pk=raw_plan, stage=khadem.stage).first()
            if plan is None:
                plan = LessonPlan.objects.filter(stage=khadem.stage, week_start=current_week_start()).first()
            prep = LessonPrep.objects.create(khadem=khadem, stage=khadem.stage, title=title, content=content, plan=plan)
            for f in checked:
                LessonPrepImage.objects.create(lesson_prep=prep, image=f)
            LessonPrep.purge_reviewed(khadem, keep=prep)  # توفير مساحة: بنمسح تحضيراته القديمة اللي اتراجعت
        return Response(LessonPrepSerializer(prep, context={'request': request}).data, status=status.HTTP_201_CREATED)


class LessonPrepReviewView(APIView):
    permission_classes = [IsAmin]

    def post(self, request, pk):
        prep = get_object_or_404(LessonPrep, pk=pk)
        khadem = get_khadem(request.user)
        if not is_top_admin(request.user) and khadem.stage_id != prep.stage_id:
            return Response({'error': 'التحضير ده مش من مرحلتك.'}, status=status.HTTP_403_FORBIDDEN)

        new_status = request.data.get('status')
        note = (request.data.get('note') or '').strip()
        if new_status not in ('approved', 'needs_revision'):
            return Response({'error': 'الحالة لازم تكون approved أو needs_revision.'}, status=status.HTTP_400_BAD_REQUEST)
        if new_status == 'needs_revision' and not note:
            return Response({'error': 'اكتب ملاحظة التعديل المطلوب.'}, status=status.HTTP_400_BAD_REQUEST)

        prep.status = new_status
        prep.review_note = note
        prep.reviewed_by = request.user
        prep.reviewed_at = timezone.now()
        prep.save(update_fields=['status', 'review_note', 'reviewed_by', 'reviewed_at'])
        audit(request.user, 'lesson_review', f'{"اعتماد" if new_status == "approved" else "طلب تعديل"}: {prep.title} ({prep.khadem.full_name})', prep.stage)
        return Response(LessonPrepSerializer(prep, context={'request': request}).data)


def resolve_stage(request, raw=None):
    """أمين: مرحلته. أبونا: من ?stage= أو أول مرحلة."""
    if is_top_admin(request.user):
        raw = raw or request.query_params.get('stage')
        qs = Stage.objects.order_by('name')
        return qs.filter(pk=raw).first() if raw and str(raw).isdigit() else qs.first()
    return get_khadem(request.user).stage


# ------------------------------------------------------------------ التقارير (أمين الخدمة و أبونا)
class AttendanceReportView(APIView):
    permission_classes = [IsAmin]

    def _report(self, request):
        ym = reports.parse_month(request.query_params.get('month'))
        if ym is None:
            return None, Response({'error': 'الشهر لازم يكون بالشكل 2026-11.'}, status=status.HTTP_400_BAD_REQUEST)
        stage = resolve_stage(request)
        if stage is None:
            return None, Response({'error': 'مفيش مرحلة.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            gift_min = max(1, int(request.query_params.get('min', reports.GIFT_MIN_ATTENDANCE)))
        except ValueError:
            gift_min = reports.GIFT_MIN_ATTENDANCE
        return reports.attendance_report(stage, *ym, gift_min=gift_min), None

    def get(self, request):
        report, error = self._report(request)
        return error or Response(report)


class AttendanceReportCsvView(AttendanceReportView):
    def get(self, request):
        report, error = self._report(request)
        if error:
            return error
        response = HttpResponse(reports.attendance_csv(report), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="attendance_{report["stage"]["id"]}_{report["month"]}.csv"'
        return response


class StageSummaryView(APIView):
    """ملخص "مرحلتي": الأمين بيشوف مرحلته، وأبونا كل المراحل."""
    permission_classes = [IsAmin]

    def get(self, request):
        if is_top_admin(request.user):
            stages = Stage.objects.order_by('name')
            raw = request.query_params.get('stage')
            if raw and str(raw).isdigit():
                stages = stages.filter(pk=raw)
        else:
            own = get_khadem(request.user).stage
            stages = [own] if own else []
        return Response({'stages': [reports.stage_summary(st) for st in stages]})


# ------------------------------------------------------------------ الخزنة (أمين الخدمة و أبونا فقط)
def finance_scope(request):
    qs = FinancialRecord.objects.select_related('stage', 'created_by')
    if is_top_admin(request.user):
        raw = request.query_params.get('stage')
        return qs.filter(stage_id=raw) if raw and str(raw).isdigit() else qs
    return qs.filter(stage_id=get_khadem(request.user).stage_id)


class FinancialRecordView(APIView):
    permission_classes = [IsAmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        ym = reports.parse_month(request.query_params.get('month'))
        if ym is None:
            return Response({'error': 'الشهر لازم يكون بالشكل 2026-11.'}, status=status.HTTP_400_BAD_REQUEST)
        scope = finance_scope(request)
        month_qs = scope.filter(date__year=ym[0], date__month=ym[1])

        def total(qs, kind):
            return qs.filter(record_type=kind).aggregate(t=Sum('amount'))['t'] or 0

        income, expense = total(month_qs, 'إيراد'), total(month_qs, 'مصروف')
        balance = total(scope, 'إيراد') - total(scope, 'مصروف')
        rows = FinancialRecordSerializer(month_qs.order_by('-id')[:300], many=True, context={'request': request}).data
        return Response({'month': f'{ym[0]}-{ym[1]:02d}', 'income': income, 'expense': expense, 'net': income - expense, 'balance': balance, 'records': rows})

    def post(self, request):
        ser = FinancialRecordSerializer(data=request.data, context={'request': request})
        ser.is_valid(raise_exception=True)

        client_uuid = ser.validated_data.get('client_uuid')
        if client_uuid:
            existing = FinancialRecord.objects.filter(client_uuid=client_uuid).first()
            if existing:  # الموبايل بعت قبل كده (إعادة محاولة) - منكررش السجل
                return Response(FinancialRecordSerializer(existing, context={'request': request}).data)

        if is_top_admin(request.user):
            raw = str(request.data.get('stage', ''))
            stage = Stage.objects.filter(pk=raw).first() if raw.isdigit() else None
            if stage is None:
                return Response({'error': 'حدد المرحلة (stage).'}, status=status.HTTP_400_BAD_REQUEST)
        else:
            stage = get_khadem(request.user).stage
            if stage is None:
                return Response({'error': 'أنت غير معيّن على مرحلة.'}, status=status.HTTP_400_BAD_REQUEST)

        receipt = None
        upload = request.FILES.get('receipt')
        if upload is not None:
            if upload.size > MAX_IMAGE_BYTES:
                return Response({'error': 'حجم صورة الفاتورة أكبر من 8 ميجا.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                receipt = serializers.ImageField().run_validation(upload)
            except (serializers.ValidationError, DjangoValidationError):
                return Response({'error': 'ملف الفاتورة مش صورة صحيحة.'}, status=status.HTTP_400_BAD_REQUEST)

        record = ser.save(stage=stage, created_by=request.user, receipt=receipt)
        audit(request.user, 'finance_add', f'{record.record_type} {record.amount} - {record.description[:80]}', stage)
        return Response(FinancialRecordSerializer(record, context={'request': request}).data, status=status.HTTP_201_CREATED)


class FinancialRecordDetailView(APIView):
    permission_classes = [IsAmin]

    def delete(self, request, pk):
        record = get_object_or_404(FinancialRecord, pk=pk)
        if not is_top_admin(request.user) and get_khadem(request.user).stage_id != record.stage_id:
            return Response({'error': 'المعاملة دي مش من مرحلتك.'}, status=status.HTTP_403_FORBIDDEN)
        if not can_delete_finance(request.user, record):
            return Response({'error': 'تقدر تحذف معاملتك أنت خلال 24 ساعة بس. للتعديل بعد كده كلّم أبونا.'}, status=status.HTTP_403_FORBIDDEN)
        audit(request.user, 'finance_delete', f'{record.record_type} {record.amount} - {record.description[:80]}', record.stage)
        record.delete()
        return Response({'status': 'deleted'})


class FinanceCsvView(APIView):
    permission_classes = [IsAmin]

    def get(self, request):
        ym = reports.parse_month(request.query_params.get('month'))
        if ym is None:
            return Response({'error': 'الشهر لازم يكون بالشكل 2026-11.'}, status=status.HTTP_400_BAD_REQUEST)
        import csv
        import io
        out = io.StringIO()
        out.write('\ufeff')
        writer = csv.writer(out)
        writer.writerow(['التاريخ', 'المرحلة', 'النوع', 'المبلغ', 'البيان', 'سجّله', 'صورة الفاتورة'])
        for r in finance_scope(request).filter(date__year=ym[0], date__month=ym[1]).order_by('date', 'id'):
            writer.writerow([r.date.isoformat(), r.stage.name, r.record_type, r.amount, r.description,
                             r.created_by.username if r.created_by else '', request.build_absolute_uri(r.receipt.url) if r.receipt else ''])
        response = HttpResponse(out.getvalue(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="finance_{ym[0]}-{ym[1]:02d}.csv"'
        return response


# ------------------------------------------------------------------ الامتحانات و الدرجات
# أمين الخدمة و أبونا بينشئوا الامتحان. أي خادم يرصد درجات مرحلته بس.
def parse_decimal(raw):
    text = str(raw if raw is not None else '').strip().replace(',', '.')
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value.quantize(Decimal('0.01')) if value.is_finite() else None


def num(value):
    return float(value) if value is not None else None


def exam_for(request, pk):
    exam = get_object_or_404(Exam.objects.select_related('stage'), pk=pk)
    if not is_top_admin(request.user) and get_khadem(request.user).stage_id != exam.stage_id:
        return None
    return exam


def exam_payload(exam):
    return {'id': exam.id, 'title': exam.title, 'max_score': num(exam.max_score), 'pass_score': num(exam.pass_score),
            'stage': {'id': exam.stage_id, 'name': exam.stage.name}}


class ExamListView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        qs = Exam.objects.select_related('stage').annotate(results_count=Count('results'))
        if not is_top_admin(request.user):
            qs = qs.filter(stage_id=get_khadem(request.user).stage_id)
        return Response([{**exam_payload(e), 'results_count': e.results_count} for e in qs.order_by('stage__name', '-id')])

    def post(self, request):
        if not IsAmin().has_permission(request, self):
            return Response({'error': 'إنشاء الامتحانات لأمين الخدمة وأبونا بس.'}, status=status.HTTP_403_FORBIDDEN)
        title = str(request.data.get('title') or '').strip()[:150]
        max_score = parse_decimal(request.data.get('max_score', 100))
        if not title or max_score is None or not 0 < max_score <= 1000:
            return Response({'error': 'اكتب اسم الامتحان ودرجة نهائية من 1 لـ 1000.'}, status=status.HTTP_400_BAD_REQUEST)
        pass_raw = request.data.get('pass_score')
        pass_score = parse_decimal(pass_raw)
        if pass_raw not in (None, '') and (pass_score is None or not 0 <= pass_score <= max_score):
            return Response({'error': 'درجة الصعود لازم تكون من 0 لحد الدرجة النهائية.'}, status=status.HTTP_400_BAD_REQUEST)
        if is_top_admin(request.user):
            raw = str(request.data.get('stage') or '')
            stage = Stage.objects.filter(pk=raw).first() if raw.isdigit() else None
        else:
            stage = get_khadem(request.user).stage
        if stage is None:
            return Response({'error': 'حدد المرحلة.'}, status=status.HTTP_400_BAD_REQUEST)
        exam = Exam.objects.create(title=title, stage=stage, max_score=max_score, pass_score=pass_score)
        audit(request.user, 'exam_create', f'{exam.title} ({num(exam.max_score):g}) - {stage.name}', stage)
        return Response(exam_payload(exam), status=status.HTTP_201_CREATED)


class ExamResultsView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request, pk):
        exam = exam_for(request, pk)
        if exam is None:
            return Response({'error': 'الامتحان ده مش من مرحلتك.'}, status=status.HTTP_403_FORBIDDEN)
        scores = dict(ExamResult.objects.filter(exam=exam).values_list('makhdoum_id', 'score'))
        people = Makhdoum.objects.filter(stage=exam.stage, is_active=True).order_by('name')
        return Response({
            'exam': exam_payload(exam),
            'rows': [{'makhdoum_id': m.id, 'code': m.code, 'name': m.name, 'score': num(scores.get(m.id))} for m in people],
        })

    def post(self, request, pk):
        exam = exam_for(request, pk)
        if exam is None:
            return Response({'error': 'الامتحان ده مش من مرحلتك.'}, status=status.HTTP_403_FORBIDDEN)
        records = records_from(request.data)
        if not records or len(records) > MAX_BATCH:
            return Response({'error': f'ابعت من 1 إلى {MAX_BATCH} سجل.'}, status=status.HTTP_400_BAD_REQUEST)
        allowed = set(Makhdoum.objects.filter(stage=exam.stage, is_active=True).values_list('id', flat=True))
        saved, errors = 0, []
        with transaction.atomic():
            for index, rec in enumerate(records):
                try:
                    mid = int(rec.get('makhdoum_id'))
                    raw = rec.get('score')
                except (AttributeError, TypeError, ValueError):
                    errors.append({'index': index, 'error': 'بيانات غير صحيحة'})
                    continue
                if raw is None or str(raw).strip() == '':
                    continue  # فاضي = مبنغيرش حاجة
                score = parse_decimal(raw)
                if score is None:
                    errors.append({'index': index, 'error': 'الدرجة لازم تكون رقم'})
                    continue
                if mid not in allowed:
                    errors.append({'index': index, 'error': 'المخدوم مش من مرحلة الامتحان'})
                    continue
                if not 0 <= score <= exam.max_score:
                    errors.append({'index': index, 'error': f'الدرجة لازم تكون من 0 لـ {num(exam.max_score):g}'})
                    continue
                ExamResult.objects.update_or_create(exam=exam, makhdoum_id=mid, defaults={'score': score})
                saved += 1
        if saved:
            audit(request.user, 'exam_scores', f'{exam.title}: رصد {saved} درجة', exam.stage)
        code = status.HTTP_400_BAD_REQUEST if (errors and saved == 0) else status.HTTP_200_OK
        return Response({'saved': saved, 'errors': errors}, status=code)


# ------------------------------------------------------------------ حضور الخدام (أمين الخدمة و أبونا)
def _khadem_payload(request):
    data = request.data
    if hasattr(data, 'dict'):
        data = data.dict()
    return data if isinstance(data, dict) else {}


class KhademAttendanceView(APIView):
    permission_classes = [IsAmin]

    def roster(self, request, raw_activity, raw_stage):
        """(الخدام المتاحين، النشاط، رد الخطأ). مدارس الأحد: خدام المرحلة. نشاط: خدام النشاط."""
        if raw_activity and str(raw_activity) != '0':
            activity = Activity.objects.filter(pk=raw_activity).first() if str(raw_activity).isdigit() else None
            if activity is None:
                return None, None, Response({'error': 'النشاط غير موجود.'}, status=status.HTTP_400_BAD_REQUEST)
            if not can_manage_activity(request.user, activity):
                return None, None, Response({'error': 'مش مسؤول عن النشاط ده.'}, status=status.HTTP_403_FORBIDDEN)
            return activity.khaddamin.filter(is_active=True), activity, None
        stage = resolve_stage(request, raw_stage)
        if stage is None:
            return None, None, Response({'error': 'مفيش مرحلة.'}, status=status.HTTP_400_BAD_REQUEST)
        return Khadem.objects.filter(stage=stage, is_active=True, role__in=[ROLE_KHADEM, ROLE_AMIN]), None, None

    def get(self, request):
        day = parse_date(request.query_params.get('date'), datetime.date.today())
        people, activity, error = self.roster(request, request.query_params.get('activity_id'), request.query_params.get('stage'))
        if error:
            return error
        marks = dict(KhademAttendance.objects.filter(date=day, activity=activity, khadem__in=people).values_list('khadem_id', 'is_present'))
        return Response({
            'date': day, 'activity_id': activity.id if activity else None,
            'people': [{'id': k.id, 'code': k.code, 'name': k.full_name, 'role_label': k.get_role_display(), 'is_present': marks.get(k.id)}
                       for k in people.order_by('full_name')],
        })

    def post(self, request):
        data = _khadem_payload(request)
        today = datetime.date.today()
        day = parse_date(data.get('date'), today)
        if day > today:
            return Response({'error': 'التاريخ في المستقبل.'}, status=status.HTTP_400_BAD_REQUEST)
        people, activity, error = self.roster(request, data.get('activity_id'), data.get('stage') or request.query_params.get('stage'))
        if error:
            return error
        allowed = set(people.values_list('id', flat=True))
        records = data.get('records') if isinstance(data.get('records'), list) else [data]
        if not records or len(records) > MAX_BATCH:
            return Response({'error': f'ابعت من 1 إلى {MAX_BATCH} سجل.'}, status=status.HTTP_400_BAD_REQUEST)
        saved, errors = 0, []
        with transaction.atomic():
            for index, rec in enumerate(records):
                try:
                    kid = int(rec.get('khadem_id'))
                except (AttributeError, TypeError, ValueError):
                    errors.append({'index': index, 'error': 'بيانات غير صحيحة'})
                    continue
                if kid not in allowed:
                    errors.append({'index': index, 'error': 'الخادم ده مش من المتاحين'})
                    continue
                present = rec.get('is_present', True)
                present = present if isinstance(present, bool) else str(present).lower() in ('1', 'true', 'yes')
                KhademAttendance.objects.update_or_create(khadem_id=kid, date=day, activity=activity, defaults={'is_present': present})
                saved += 1
        code = status.HTTP_400_BAD_REQUEST if (errors and saved == 0) else status.HTTP_200_OK
        return Response({'saved': saved, 'errors': errors}, status=code)


class KhademAttendanceFinalizeView(KhademAttendanceView):
    """إنهاء كشف الخدام: اللي ملوش تسجيل في اليوم ده يتسجل غياب."""

    def post(self, request):
        data = _khadem_payload(request)
        today = datetime.date.today()
        day = parse_date(data.get('date'), today)
        if day > today:
            return Response({'error': 'التاريخ في المستقبل.'}, status=status.HTTP_400_BAD_REQUEST)
        people, activity, error = self.roster(request, data.get('activity_id'), data.get('stage') or request.query_params.get('stage'))
        if error:
            return error
        already = set(KhademAttendance.objects.filter(date=day, activity=activity).values_list('khadem_id', flat=True))
        rows = [KhademAttendance(khadem_id=pk, date=day, is_present=False, activity=activity) for pk in people.values_list('id', flat=True) if pk not in already]
        KhademAttendance.objects.bulk_create(rows, ignore_conflicts=True)
        stage = activity.stage if activity else resolve_stage(request, data.get('stage'))
        audit(request.user, 'attendance_finalize', f'إنهاء كشف الخدام {day}: غياب {len(rows)}', stage)
        if stage is not None and activity is None:
            notify_khadem_streaks(stage)   # تنبيه لأمين المرحلة وأبونا لو في خدام غابوا مرتين ورا بعض
        return Response({'absent_marked': len(rows), 'alerts': reports.khadem_streaks(stage) if stage else []})


class KhademWeekReportView(APIView):
    permission_classes = [IsAmin]

    def _report(self, request):
        start = reports.week_start_from(request.query_params.get('week'))
        if start is None:
            return None, Response({'error': 'التاريخ غلط.'}, status=status.HTTP_400_BAD_REQUEST)
        stage = resolve_stage(request)
        if stage is None:
            return None, Response({'error': 'مفيش مرحلة.'}, status=status.HTTP_400_BAD_REQUEST)
        return reports.khadem_week_report(stage, start), None

    def get(self, request):
        report, error = self._report(request)
        return error or Response(report)


class KhademWeekCsvView(KhademWeekReportView):
    def get(self, request):
        report, error = self._report(request)
        if error:
            return error
        response = HttpResponse(reports.khadem_week_csv(report), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="khadem_week_{report["week_start"]}.csv"'
        return response


# ------------------------------------------------------------------ المنهج (كتب PDF)
class CurriculumView(APIView):
    """كتب المنهج: الخادم بيشوف كتب مرحلته + كتب "كل المراحل". أبونا بيشوف الكل."""
    permission_classes = [IsActiveServant]

    def get(self, request):
        qs = Curriculum.objects.filter(is_active=True).select_related('stage')
        if not is_top_admin(request.user):
            khadem = get_khadem(request.user)
            stage_q = Q(stage__isnull=True)
            if khadem.stage_id:
                stage_q |= Q(stage_id=khadem.stage_id)
            qs = qs.filter(stage_q)
        return Response(CurriculumSerializer(qs.order_by('stage__name', 'title'), many=True, context={'request': request}).data)


# ------------------------------------------------------------------ التنبيهات
def visible_notifications(user):
    """تنبيهات المرحلة/الكل: لخدام المرحلة. تنبيهات النشاط: لخدام النشاط + أمين المرحلة + أبونا بس."""
    qs = Notification.objects.select_related('sender', 'activity')
    if is_top_admin(user):
        return qs
    khadem = get_khadem(user)
    stage_q = Q(stage__isnull=True)
    if khadem.stage_id:
        stage_q |= Q(stage_id=khadem.stage_id)
    q = (Q(activity__isnull=True) & stage_q) | Q(activity__in=khadem.assigned_activities.all())
    if is_amin_like(user, khadem) and khadem.stage_id:
        q |= Q(activity__stage_id=khadem.stage_id)
    return qs.filter(q)


class NotificationView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        rows = visible_notifications(request.user).order_by('-created_at')[:50]
        return Response(NotificationSerializer(rows, many=True).data)

    def post(self, request):
        ser = NotificationSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        activity = None
        raw_act = str(request.data.get('activity') or '')
        if raw_act:
            # تنبيه نشاط: أي خادم في النشاط (أو أمين مرحلته أو أبونا) - و بيروح لخدام النشاط بس
            activity = Activity.objects.filter(pk=raw_act).first() if raw_act.isdigit() else None
            if activity is None:
                return Response({'error': 'النشاط غير صحيح.'}, status=status.HTTP_400_BAD_REQUEST)
            if not can_manage_activity(request.user, activity):
                return Response({'error': 'مش مسؤول عن النشاط ده.'}, status=status.HTTP_403_FORBIDDEN)
            stage = activity.stage
        else:
            # تنبيه المرحلة/الكل: أمين الخدمة و أبونا بس
            if not IsAmin().has_permission(request, self):
                return Response({'error': IsAmin.message}, status=status.HTTP_403_FORBIDDEN)
            if is_top_admin(request.user):
                raw = str(request.data.get('stage') or '')
                stage = None
                if raw:
                    stage = Stage.objects.filter(pk=raw).first() if raw.isdigit() else None
                    if stage is None:
                        return Response({'error': 'المرحلة غير موجودة.'}, status=status.HTTP_400_BAD_REQUEST)
            else:
                stage = get_khadem(request.user).stage
                if stage is None:
                    return Response({'error': 'أنت غير معيّن على مرحلة.'}, status=status.HTTP_400_BAD_REQUEST)

        note = ser.save(stage=stage, activity=activity, sender=request.user)
        audit(request.user, 'notification', f'{"نشاط " + activity.name if activity else (stage.name if stage else "كل المراحل")}: {note.message[:80]}', stage)
        push = send_push_for_notification(note)
        data = NotificationSerializer(note).data
        data['push'] = {'sent': push['sent'], 'failed': push['failed']}
        return Response(data, status=status.HTTP_201_CREATED)


class SummaryView(APIView):
    """أرقام صغيرة للشارات و التنبيهات في التطبيق."""
    permission_classes = [IsActiveServant]

    def get(self, request):
        from church_attendance.backup import backup_status
        pending = 0
        alerts = []
        if IsAmin().has_permission(request, self):
            qs = LessonPrep.objects.filter(status='submitted')
            stages = Stage.objects.all()
            if not is_top_admin(request.user):
                own = get_khadem(request.user).stage_id
                qs = qs.filter(stage_id=own)
                stages = stages.filter(pk=own)
            pending = qs.count()
            for st in stages:
                alerts += [{**a, 'stage': st.name} for a in reports.khadem_streaks(st)]
        me = get_khadem(request.user)
        tasks = TaskAssignment.objects.filter(khadem=me, done_at__isnull=True).count() if me else 0
        data = {'pending_preps': pending, 'at_risk_pending': reports.at_risk_pending(makhdoumin_in_scope(request.user)),
                'tasks_pending': tasks, 'khadem_alerts': alerts}
        if request.user.is_superuser:
            data['backup_days'] = backup_status()
        return Response(data)


# ------------------------------------------------------------------ إشعارات الموبايل
class PushKeyView(APIView):
    permission_classes = [IsActiveServant]
    viewer_can_write = True

    def get(self, request):
        reason = push_status()
        enabled = reason == 'ok'
        return Response({'enabled': enabled, 'reason': reason, 'public_key': settings.VAPID_PUBLIC_KEY if enabled else ''})


class PushTestView(APIView):
    """زرار \"جرّب الإشعارات\": بيبعت إشعار لأجهزتك إنت وبيقولك لو في مشكلة."""
    permission_classes = [IsActiveServant]
    viewer_can_write = True
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'push_test'

    def post(self, request):
        return Response(send_test_push(request.user))


class PushSubscribeView(APIView):
    permission_classes = [IsActiveServant]
    viewer_can_write = True
    MAX_DEVICES = 5

    def post(self, request):
        endpoint = str(request.data.get('endpoint') or '')
        keys = request.data.get('keys') or {}
        p256dh = str(keys.get('p256dh') or '') if isinstance(keys, dict) else ''
        auth = str(keys.get('auth') or '') if isinstance(keys, dict) else ''
        if not endpoint or not p256dh or not auth or len(endpoint) > 700:
            return Response({'error': 'بيانات الاشتراك ناقصة.'}, status=status.HTTP_400_BAD_REQUEST)
        if not endpoint_allowed(endpoint):
            return Response({'error': 'خدمة الإشعارات دي غير مسموحة.'}, status=status.HTTP_400_BAD_REQUEST)
        PushSubscription.objects.update_or_create(
            endpoint=endpoint,
            defaults={'user': request.user, 'p256dh': p256dh[:200], 'auth': auth[:100],
                      'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200]},
        )
        extra = PushSubscription.objects.filter(user=request.user).order_by('-id').values_list('id', flat=True)[self.MAX_DEVICES:]
        PushSubscription.objects.filter(pk__in=list(extra)).delete()
        return Response({'status': 'subscribed'})


class PushUnsubscribeView(APIView):
    permission_classes = [IsActiveServant]
    viewer_can_write = True

    def post(self, request):
        PushSubscription.objects.filter(user=request.user, endpoint=str(request.data.get('endpoint') or '')).delete()
        return Response({'status': 'unsubscribed'})


# ------------------------------------------------------------------ صندوق الطلبات (عام، بحد للإرسال)
class UserRequestCreateView(CreateAPIView):
    serializer_class = UserRequestSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'public_request'
