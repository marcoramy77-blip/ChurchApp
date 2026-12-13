import datetime
import hashlib

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import ExtractDay
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .access import get_khadem, is_amin_like, is_top_admin
from .audit import audit
from .push import send_push_for_notification
from .models import (
    Attendance, ExamResult, FinancialRecord, LessonPrep, Makhdoum, Notification,
    PromotionLog, ROLE_AMIN, Stage, UserRequest, Khadem,
)
from .cards import khadem_cards, makhdoum_cards

GENERIC_ERROR = "الكود أو الرقم السري غير صحيح."


# ====================================================== 1. بوابة استعلام الأهالي
def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        # آخر عنوان هو اللي ضافه بروكسي الاستضافة (الأول ممكن العميل يزوّره عشان يهرب من حد المحاولات)
        return xff.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR', '')


def _key(prefix, value):
    return f"portal:{prefix}:" + hashlib.sha1(value.encode('utf-8')).hexdigest()


def _fails(key):
    return cache.get(key, 0)


def _add_fail(key):
    if cache.add(key, 1, settings.PORTAL_LOCK_SECONDS):
        return
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, settings.PORTAL_LOCK_SECONDS)


def attendance_stats(makhdoum):
    """نسبة الحضور = أيام حضوره ÷ عدد أيام مدارس الأحد اللي اتسجلت لمرحلته (الغياب غير المسجل بيتحسب غياب)."""
    sessions = (
        Attendance.objects.filter(makhdoum__stage=makhdoum.stage, activity__isnull=True)
        .values('date').distinct().count()
    )
    present = Attendance.objects.filter(makhdoum=makhdoum, activity__isnull=True, status='حضور').count()
    percentage = min(100, round(present * 100 / sessions)) if sessions else 0
    return {
        'attendance_percentage': percentage,
        'present_days': present,
        'total_days': sessions,
        'absent_days': max(sessions - present, 0),
    }


@never_cache
def makhdoum_report_by_code(request):
    code = (request.POST.get('code') or request.GET.get('code') or '').strip().upper()[:20]
    pin = (request.POST.get('pin') or '').strip()[:10]
    context = {'code': code}

    if code:
        ip_key = _key('ip', _client_ip(request))
        code_key = _key('code', code)
        if _fails(ip_key) >= settings.PORTAL_MAX_FAILS_PER_IP or _fails(code_key) >= settings.PORTAL_MAX_FAILS_PER_CODE:
            context['error_message'] = "محاولات كتير. حاول تاني بعد شوية."
            response = render(request, 'makhdoum_report.html', context, status=429)
            response['X-Robots-Tag'] = 'noindex'
            return response

        makhdoum = Makhdoum.objects.filter(code=code, is_active=True).select_related('stage').first()
        allowed = False
        if makhdoum:
            if makhdoum.portal_pin:
                allowed = bool(pin) and constant_time_compare(pin, makhdoum.portal_pin)
            else:
                allowed = not settings.PORTAL_REQUIRE_PIN

        if allowed:
            exam_results = ExamResult.objects.filter(makhdoum=makhdoum).select_related('exam').order_by('exam__title')
            context.update(attendance_stats(makhdoum))
            context.update({
                'makhdoum': makhdoum,
                'recent_records': Attendance.objects.filter(makhdoum=makhdoum, activity__isnull=True).order_by('-date')[:12],
                'activity_records': Attendance.objects.filter(makhdoum=makhdoum, activity__isnull=False).select_related('activity').order_by('-date')[:20],
                'exam_results': exam_results,
            })
        else:
            _add_fail(ip_key)
            _add_fail(code_key)
            if request.method == 'POST':
                context['error_message'] = GENERIC_ERROR
            else:
                context['hint'] = "اكتب الكود و الرقم السري (لو معاك) للاستعلام."

    response = render(request, 'makhdoum_report.html', context)
    response['X-Robots-Tag'] = 'noindex'
    return response


# ====================================================== 2. لوحة التحكم
@login_required
def main_dashboard(request):
    if not is_top_admin(request.user):
        return HttpResponseForbidden("عذراً، هذه اللوحة مخصصة للإدارة العليا وأبونا فقط.")

    stages = Stage.objects.all()
    fin_rows = {
        r['stage_id']: r
        for r in FinancialRecord.objects.values('stage_id').annotate(
            inc=Sum('amount', filter=Q(record_type='إيراد')),
            exp=Sum('amount', filter=Q(record_type='مصروف')),
        )
    }
    stage_finances = []
    net_finance = 0
    for stage in stages:
        row = fin_rows.get(stage.id, {})
        net = (row.get('inc') or 0) - (row.get('exp') or 0)
        net_finance += net
        stage_finances.append({'stage': stage, 'net': net})

    from .backup import backup_status
    context = {
        'backup_days': backup_status() if request.user.is_superuser else None,
        'stages': stages,
        'total_makhdoumin': Makhdoum.objects.filter(is_active=True).count(),
        'total_khaddamein': Khadem.objects.filter(is_active=True).count(),
        'net_finance': net_finance,
        'stage_finances': stage_finances,
        'latest_notifications': Notification.objects.select_related('sender').order_by('-created_at')[:8],
        'latest_preps': LessonPrep.objects.select_related('khadem', 'stage').order_by('-id')[:8],
        'pending_preps': LessonPrep.objects.filter(status='submitted').count(),
        'open_requests': UserRequest.objects.filter(is_resolved=False).count(),
        'promotion_logs': PromotionLog.objects.select_related('target_stage')[:5],
    }
    month_qs = (
        Makhdoum.objects.filter(is_active=True, birth_date__month=datetime.date.today().month)
        .select_related('stage').annotate(bday=ExtractDay('birth_date')).order_by('bday', 'name')
    )
    context['birthdays_count'] = month_qs.count()
    context['birthdays'] = list(month_qs[:15])
    return render(request, 'dashboard.html', context)


# ====================================================== 3. الترحيل (معاينة ثم تأكيد + سجل للتراجع)
@login_required
@require_POST
def bulk_migrate_stage(request):
    """ترحيل بالحرف. لو اخترت "مرحلة البنات" بيتقسموا: الأولاد لمرحلة والبنات لمرحلة (لازم يكون النوع متحدد)."""
    if not is_top_admin(request.user):
        return JsonResponse({'status': 'error', 'message': 'غير مسموح لك.'}, status=403)

    letter = request.POST.get('batch_letter', '').strip().upper()
    mode = request.POST.get('mode', 'preview')
    clear_activities = request.POST.get('clear_activities', '1') == '1'

    if not letter or not request.POST.get('target_stage_id'):
        return JsonResponse({'status': 'error', 'message': 'بيانات الترحيل غير مكتملة.'})
    try:
        target_stage = Stage.objects.get(pk=int(request.POST['target_stage_id']))
    except (ValueError, Stage.DoesNotExist):
        return JsonResponse({'status': 'error', 'message': 'المرحلة الجديدة غير موجودة.'})
    girls_stage = None
    raw_girls = request.POST.get('girls_stage_id', '')
    if raw_girls:
        girls_stage = Stage.objects.filter(pk=raw_girls).first() if raw_girls.isdigit() else None
        if girls_stage is None:
            return JsonResponse({'status': 'error', 'message': 'مرحلة البنات غير موجودة.'})

    base = Makhdoum.objects.filter(batch_letter=letter, is_active=True)
    if girls_stage is not None:
        unknown = base.filter(gender='')
        if unknown.exists():
            names = '، '.join(unknown.values_list('name', flat=True)[:8])
            return JsonResponse({'status': 'error', 'message': f'{unknown.count()} مخدوم من الدفعة دي ملهمش نوع (ولد/بنت): {names}. حدد النوع الأول من الأدمن ← المخدومين.'})
        plan = [(base.filter(gender='M').exclude(stage=target_stage), target_stage), (base.filter(gender='F').exclude(stage=girls_stage), girls_stage)]
    else:
        plan = [(base.exclude(stage=target_stage), target_stage)]

    count = sum(qs.count() for qs, _ in plan)
    if count == 0:
        return JsonResponse({'status': 'error', 'message': f'لا يوجد مخدومين بحرف ({letter}) محتاجين ترحيل.'})

    if mode != 'confirm':
        breakdown = []
        for qs, target in plan:
            for row in qs.values('stage__name').annotate(n=Count('id')).order_by('stage__name'):
                breakdown.append({'stage': row['stage__name'], 'count': row['n'], 'to': target.name})
        return JsonResponse({
            'status': 'preview', 'count': count, 'target': target_stage.name if girls_stage is None else f'{target_stage.name} (أولاد) / {girls_stage.name} (بنات)',
            'breakdown': breakdown, 'clear_activities': clear_activities,
        })

    with transaction.atomic():
        snapshot, moved = [], 0
        for qs, target in plan:
            for m in list(qs.prefetch_related('activities')):
                snapshot.append({'id': m.id, 'stage_id': m.stage_id, 'activities': [a.id for a in m.activities.all()]})
                m.stage = target
                m.save(update_fields=['stage'])
                if clear_activities:
                    m.activities.clear()
                moved += 1
        PromotionLog.objects.create(
            performed_by=request.user, batch_letter=letter, target_stage=target_stage, girls_stage=girls_stage,
            cleared_activities=clear_activities, snapshot=snapshot,
        )
    where = target_stage.name if girls_stage is None else f'{target_stage.name} (أولاد) و{girls_stage.name} (بنات)'
    audit(request.user, 'promotion', f'ترحيل {moved} مخدوم (حرف {letter}) إلى {where}', target_stage)
    return JsonResponse({'status': 'success', 'message': f'تم ترحيل {moved} مخدوم إلى {where}. (يمكن التراجع من الأدمن: سجل الترحيل)'})


# ====================================================== 4. التنبيهات
@login_required
@require_POST
def post_notification(request):
    khadem = get_khadem(request.user)
    top = is_top_admin(request.user)
    if not top and not (khadem and khadem.is_active and khadem.role == ROLE_AMIN):
        return JsonResponse({'status': 'error', 'message': 'غير مسموح لك بإرسال تعميمات.'}, status=403)

    msg = request.POST.get('message', '').strip()
    if not msg:
        return JsonResponse({'status': 'error', 'message': 'التنبيه فارغ.'})
    if len(msg) > 2000:
        return JsonResponse({'status': 'error', 'message': 'التنبيه طويل جداً.'})

    if top:
        stage_id = request.POST.get('stage_id', '')
        stage = None
        if stage_id:
            stage = Stage.objects.filter(pk=stage_id).first() if stage_id.isdigit() else None
            if stage is None:
                return JsonResponse({'status': 'error', 'message': 'المرحلة غير موجودة.'})
    else:
        stage = khadem.stage
        if stage is None:
            return JsonResponse({'status': 'error', 'message': 'أنت غير معيّن على مرحلة.'})

    note = Notification.objects.create(stage=stage, sender=request.user, message=msg)
    send_push_for_notification(note)
    return JsonResponse({'status': 'success', 'message': 'تم نشر التنبيه بنجاح.'})


# ====================================================== 5. صفحة طباعة كروت QR (أمين الخدمة لمرحلته، أبونا للكل)
@login_required
def cards_page(request):
    khadem = get_khadem(request.user)
    top = is_top_admin(request.user)
    amin = bool(khadem and khadem.is_active and is_amin_like(request.user, khadem))
    if not (top or amin):
        return HttpResponseForbidden("الصفحة دي لأمين الخدمة وأبونا فقط.")

    stages = Stage.objects.annotate(makhdoumin_count=Count('makhdoumin', filter=Q(makhdoumin__is_active=True))).order_by('name')
    if not top:
        if khadem.stage_id is None:
            return HttpResponseForbidden("أنت غير معيّن على مرحلة.")
        stages = stages.filter(pk=khadem.stage_id)

    try:
        from .qr import qr_svg
    except ImportError:
        return render(request, 'cards_choose.html', {'stages': stages, 'can_all': top, 'missing_lib': True})

    kind = request.GET.get('kind', '')
    raw_stage = request.GET.get('stage', '')
    stage = stages.filter(pk=raw_stage).first() if raw_stage.isdigit() else None
    per_page = 300
    try:
        page = max(1, int(request.GET.get('page', '1')))
    except ValueError:
        page = 1

    raw_ids = request.GET.get('ids', '')
    if kind == 'makhdoum' and raw_ids:
        ids = [int(x) for x in raw_ids.split(',') if x.strip().isdigit()][:per_page]
        qs = Makhdoum.objects.filter(pk__in=ids, is_active=True).select_related('stage').order_by('name')
        if not top:
            qs = qs.filter(stage_id=khadem.stage_id)
        return render(request, 'qr_cards.html', {'cards': makhdoum_cards(list(qs), qr_svg), 'note': 'الدفعة اللي اتضافت'})
    if kind == 'makhdoum' and stage is not None:
        qs = Makhdoum.objects.filter(is_active=True, stage=stage).select_related('stage').order_by('name')
        total = qs.count()
        people = list(qs[(page - 1) * per_page: page * per_page])
        note = stage.name + (f' (الصفحة {page} من {-(-total // per_page)})' if total > per_page else '')
        return render(request, 'qr_cards.html', {'cards': makhdoum_cards(people, qr_svg), 'note': note})
    if kind == 'khadem':
        qs = Khadem.objects.filter(is_active=True).select_related('stage').order_by('stage__name', 'full_name')
        if not top:
            qs = qs.filter(stage_id=khadem.stage_id)      # الأمين بيطبع كروت خدام مرحلته بس
        elif stage is not None:
            qs = qs.filter(stage=stage)
        people = list(qs[(page - 1) * per_page: page * per_page])
        return render(request, 'qr_cards.html', {'cards': khadem_cards(people, qr_svg), 'note': 'الخدام'})
    return render(request, 'cards_choose.html', {'stages': stages, 'can_all': top, 'missing_lib': False})


# ====================================================== 6. تنزيل نسخة احتياطية (السوبر أدمن بس)
@login_required
@require_POST
def backup_download(request):
    if not request.user.is_superuser:
        return HttpResponseForbidden("النسخة الاحتياطية للسوبر أدمن فقط.")
    from .backup import temp_backup_file
    path = temp_backup_file()
    try:
        data = path.read_bytes()
    finally:
        path.unlink()
    audit(request.user, 'backup_download', 'تنزيل نسخة احتياطية من لوحة التحكم')
    response = HttpResponse(data, content_type='application/octet-stream')
    response['Content-Disposition'] = f'attachment; filename="church_backup_{datetime.date.today()}.sqlite3"'
    response['Cache-Control'] = 'no-store'
    return response
