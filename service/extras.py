"""ملف المخدوم، المهام، خطة المنهج، البحث، إضافة دفعة، تقارير شهري/سنوي، النسخة الاحتياطية."""
import datetime
import re
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from church_attendance import reports
from church_attendance.access import get_khadem, is_amin_like, is_top_admin
from church_attendance.audit import audit
from church_attendance.management.commands.import_makhdoumin_info import clean_phone, parse_date as parse_birth
from church_attendance.models import (
    GENDER_CHOICES, ROLE_AMIN, Attendance, Curriculum, EftikadRecord, ExamResult, Khadem, LessonPlan, LessonPrep,
    Makhdoum, MakhdoumNote, Stage, Task, TaskAssignment, TripBooking, next_code,
)
from church_attendance.push import send_push_to_users

from .permissions import IsActiveServant, IsAmin, can_see_birthdays, makhdoumin_in_scope
from .views import MAX_BATCH, current_week_start, num, parse_date, resolve_stage

_AR = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ى': 'ي', 'ة': 'ه', 'ؤ': 'و', 'ئ': 'ي'})


def normalize_ar(text):
    t = re.sub('[\u064B-\u0652\u0640]', '', str(text or '')).translate(_AR).lower()
    return re.sub(r'\s+', ' ', t).strip()


def body(request):
    data = request.data
    if hasattr(data, 'dict'):
        data = data.dict()
    return data if isinstance(data, dict) else {}


def err(msg, code=status.HTTP_400_BAD_REQUEST):
    return Response({'error': msg}, status=code)


def is_manager(user):
    if is_top_admin(user):
        return True
    k = get_khadem(user)
    return bool(k and k.is_active and is_amin_like(user, k))


# ---------------------------------------------------------------- ملف المخدوم
def scoped_makhdoum(request, pk):
    return makhdoumin_in_scope(request.user).select_related('stage').filter(pk=pk).first()


class MakhdoumProfileView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request, pk):
        m = scoped_makhdoum(request, pk)
        if m is None:
            return err('المخدوم مش من مرحلتك.', status.HTTP_404_NOT_FOUND)
        today = datetime.date.today()
        school = Attendance.objects.filter(makhdoum=m, activity__isnull=True).order_by('-date')
        month = reports.attendance_report(m.stage, today.year, today.month)
        mine = next((r for r in month['rows'] if r['id'] == m.id), None)
        flags = reports.risk_flags([m]).get(m.id)
        acts = []
        for a in Attendance.objects.filter(makhdoum=m, activity__isnull=False).values('activity__name').annotate(total=Count('id'), present=Count('id', filter=Q(status='حضور'))):
            acts.append({'name': a['activity__name'], 'present': a['present'], 'total': a['total']})
        efts = [{'week_start': e.week_start_date, 'is_done': e.is_done, 'type': e.eftikad_type, 'by': e.khadem.full_name}
                for e in EftikadRecord.objects.filter(makhdoum=m).select_related('khadem').order_by('-week_start_date')[:8]]
        exams = [{'title': r.exam.title, 'score': num(r.score), 'max_score': num(r.exam.max_score), 'passed': r.passed, 'low': r.is_low}
                 for r in ExamResult.objects.filter(makhdoum=m).select_related('exam').order_by('-id')]
        trips = []
        for b in TripBooking.objects.filter(makhdoum=m).select_related('trip').order_by('-id')[:6]:
            paid = sum((p.amount for p in b.payments.all()), Decimal('0'))
            trips.append({'name': b.trip.name, 'date': b.trip.trip_date, 'status': b.status, 'price': num(b.price), 'paid': num(paid),
                          'remaining': num(max(b.price - paid, Decimal('0'))) if b.status == 'booked' else 0})
        manager = is_manager(request.user)
        notes = [{'id': n.id, 'text': n.text, 'author': n.author_name, 'created_at': n.created_at,
                  'can_delete': manager or (n.author_id == request.user.id)} for n in m.private_notes.all()[:50]]
        info = {'id': m.id, 'name': m.name, 'code': m.code, 'stage': m.stage.name, 'gender': m.gender, 'parent_phone': m.parent_phone,
                'activities': [a.name for a in m.activities.all()]}
        if can_see_birthdays(request.user):
            info.update({'birth_date': m.birth_date, 'age': m.age})
        return Response({
            'info': info,
            'attendance': {'recent': [{'date': a.date, 'status': a.status} for a in school[:10]], 'month_percent': mine['percent'] if mine else None,
                           'month_present': mine['present'] if mine else 0, 'month_sessions': mine['sessions'] if mine else 0,
                           'risk': flags['reasons'] if flags else [], 'activities': acts},
            'eftikad': efts, 'exams': exams, 'trips': trips, 'notes': notes,
        })


class MakhdoumNotesView(APIView):
    permission_classes = [IsActiveServant]

    def post(self, request, pk):
        m = scoped_makhdoum(request, pk)
        if m is None:
            return err('المخدوم مش من مرحلتك.', status.HTTP_404_NOT_FOUND)
        text = str(body(request).get('text') or '').strip()[:1000]
        if not text:
            return err('اكتب الملاحظة.')
        k = get_khadem(request.user)
        note = MakhdoumNote.objects.create(makhdoum=m, author=request.user, author_name=k.full_name if k else request.user.username, text=text)
        return Response({'id': note.id}, status=status.HTTP_201_CREATED)

    def delete(self, request, pk, note_id):
        m = scoped_makhdoum(request, pk)
        note = m.private_notes.filter(pk=note_id).first() if m else None
        if note is None:
            return err('الملاحظة مش موجودة.', status.HTTP_404_NOT_FOUND)
        if not (is_manager(request.user) or note.author_id == request.user.id):
            return err('تقدر تمسح ملاحظتك أنت بس.', status.HTTP_403_FORBIDDEN)
        note.delete()
        return Response({'status': 'deleted'})


# ---------------------------------------------------------------- البحث الشامل
class SearchView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        raw = str(request.query_params.get('q') or '').strip()
        if len(raw) < 2:
            return Response({'results': []})
        q = normalize_ar(raw)
        tokens = q.split()
        digits = re.sub(r'\D', '', raw)
        results = []
        for m in makhdoumin_in_scope(request.user).values('id', 'name', 'code', 'parent_phone', 'stage__name'):
            name = normalize_ar(m['name'])
            hit = all(t in name for t in tokens) or q in m['code'].lower() or (len(digits) >= 4 and digits in re.sub(r'\D', '', m['parent_phone']))
            if hit:
                results.append({'type': 'makhdoum', 'id': m['id'], 'name': m['name'], 'code': m['code'], 'stage': m['stage__name'], 'phone': m['parent_phone']})
        if is_manager(request.user):
            ks = Khadem.objects.filter(is_active=True).select_related('stage')
            if not is_top_admin(request.user):
                ks = ks.filter(stage_id=get_khadem(request.user).stage_id)
            for k in ks:
                if all(t in normalize_ar(k.full_name) for t in tokens) or q in k.code.lower():
                    results.append({'type': 'khadem', 'id': k.id, 'name': k.full_name, 'code': k.code, 'stage': k.stage.name if k.stage_id else '', 'phone': ''})
        results.sort(key=lambda r: (not normalize_ar(r['name']).startswith(q), r['name']))
        return Response({'results': results[:30]})


# ---------------------------------------------------------------- إضافة دفعة / مخدوم جديد
GENDER_WORDS = {'ولد': 'M', 'ذكر': 'M', 'ذ': 'M', 'm': 'M', 'male': 'M', 'boy': 'M', 'بنت': 'F', 'انثي': 'F', 'انثى': 'F', 'أنثى': 'F', 'ي': 'F', 'f': 'F', 'female': 'F', 'girl': 'F'}


def parse_bulk_line(line):
    for sep in ('\t', '|', '،', ','):
        if sep in line:
            cells = [c.strip() for c in line.split(sep)]
            break
    else:
        cells = [line.strip()]
    name = re.sub(r'\s+', ' ', cells[0]).strip()
    gender, phone, birth = '', '', None
    for cell in cells[1:]:
        if not cell:
            continue
        key = normalize_ar(cell)
        if key in GENDER_WORDS or cell.lower() in GENDER_WORDS:
            gender = GENDER_WORDS.get(key) or GENDER_WORDS.get(cell.lower(), '')
        elif parse_birth(cell):
            birth = parse_birth(cell)
        elif clean_phone(cell):
            phone = clean_phone(cell)
    return name, gender, phone, birth


class BulkAddView(APIView):
    """لصق أسماء (من Excel) ← كود تلقائي من حرف الدفعة. dry_run=true بيعرض المعاينة من غير حفظ."""
    permission_classes = [IsAmin]

    def post(self, request):
        data = body(request)
        letter = str(data.get('letter') or '').strip().upper()
        if not letter or len(letter) > 5 or not letter.isalpha():
            return err('اكتب حرف الدفعة (حروف بس، لحد 5).')
        if is_top_admin(request.user):
            raw = str(data.get('stage') or '')
            stage = Stage.objects.filter(pk=raw).first() if raw.isdigit() else None
        else:
            stage = get_khadem(request.user).stage
        if stage is None:
            return err('حدد المرحلة.')
        dg = str(data.get('default_gender') or '').strip()
        default_gender = dg if dg in ('M', 'F') else GENDER_WORDS.get(normalize_ar(dg), '')
        lines = [ln for ln in str(data.get('lines') or '').splitlines() if ln.strip()]
        if not lines:
            return err('الصق الأسماء الأول.')
        if len(lines) > 400:
            return err('الحد الأقصى 400 اسم في المرة.')

        existing = {normalize_ar(n) for n in Makhdoum.objects.values_list('name', flat=True)}
        planned_names = set()
        first = int(re.search(r'(\d+)$', next_code(letter)).group(1))
        rows, counter = [], first
        for index, line in enumerate(lines):
            name, gender, phone, birth = parse_bulk_line(line)
            key = normalize_ar(name)
            dup = bool(key) and (key in existing or key in planned_names)
            invalid = len(name) < 3
            row = {'index': index, 'name': name, 'gender': gender or default_gender, 'phone': phone, 'birth_date': birth,
                   'duplicate': dup, 'invalid': invalid, 'code': None}
            if not dup and not invalid:
                row['code'] = f'{letter}{counter}'
                counter += 1
                planned_names.add(key)
            rows.append(row)
        new_rows = [r for r in rows if r['code']]
        summary = {'total': len(rows), 'new': len(new_rows), 'duplicates': len([r for r in rows if r['duplicate']]), 'invalid': len([r for r in rows if r['invalid']])}
        if data.get('dry_run'):
            return Response({'rows': rows, 'summary': summary})
        if bool(data.get('allow_duplicates')):
            for r in rows:
                if r['duplicate'] and not r['invalid']:
                    r['code'] = f'{letter}{counter}'
                    counter += 1
            new_rows = [r for r in rows if r['code']]
        created = []
        with transaction.atomic():
            for r in new_rows:
                m = Makhdoum.objects.create(code=r['code'], batch_letter=letter, name=r['name'], stage=stage, gender=r['gender'],
                                            parent_phone=r['phone'], birth_date=r['birth_date'])
                created.append({'id': m.id, 'code': m.code, 'name': m.name})
        audit(request.user, 'bulk_add', f'إضافة {len(created)} مخدوم (دفعة {letter}) في {stage.name}', stage)
        return Response({'created': created, 'ids': [c['id'] for c in created], 'skipped': summary['duplicates'] + summary['invalid']}, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------- المهام
def task_payload(task, manager, me):
    rows = list(task.assignments.select_related('khadem'))
    mine = next((a for a in rows if me and a.khadem_id == me.id), None)
    data = {'id': task.id, 'title': task.title, 'details': task.details, 'due_date': task.due_date, 'stage': task.stage.name,
            'created_at': task.created_at, 'overdue': bool(task.due_date and task.due_date < datetime.date.today() and any(a.done_at is None for a in rows)),
            'mine': mine is not None, 'my_done': bool(mine and mine.done_at)}
    if manager:
        data['assignees'] = [{'khadem_id': a.khadem_id, 'name': a.khadem.full_name, 'done': a.done_at is not None} for a in rows]
    return data


class TaskListView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        me = get_khadem(request.user)
        manager = is_manager(request.user)
        qs = Task.objects.select_related('stage').order_by('-created_at')
        if is_top_admin(request.user):
            pass
        elif manager:
            qs = qs.filter(stage_id=me.stage_id)
        else:
            qs = qs.filter(assignments__khadem=me)
        return Response([task_payload(t, manager, me) for t in qs.distinct()[:100]])

    def post(self, request):
        if not is_manager(request.user):
            return err('المهام لأمين الخدمة وأبونا بس.', status.HTTP_403_FORBIDDEN)
        data = body(request)
        title = str(data.get('title') or '').strip()[:200]
        if not title:
            return err('اكتب المهمة.')
        stage = resolve_stage(request, data.get('stage'))
        if stage is None:
            return err('مفيش مرحلة.')
        pool = Khadem.objects.filter(stage=stage, is_active=True)
        ids = data.get('khadem_ids')
        assignees = pool if ids in (None, 'all', []) else pool.filter(pk__in=[int(x) for x in ids if str(x).isdigit()])
        assignees = list(assignees)
        if not assignees:
            return err('اختار خادم واحد على الأقل.')
        with transaction.atomic():
            task = Task.objects.create(title=title, details=str(data.get('details') or '')[:1000], stage=stage,
                                       due_date=parse_date(data.get('due_date')), created_by=request.user)
            for k in assignees:
                TaskAssignment.objects.create(task=task, khadem=k)
        audit(request.user, 'task_create', f'مهمة: {title} ({len(assignees)} خادم)', stage)
        send_push_to_users({k.user_id for k in assignees} - {request.user.id}, 'مهمة جديدة', title, '/app/#tasks', tag=f'task-{task.id}')
        return Response(task_payload(task, True, get_khadem(request.user)), status=status.HTTP_201_CREATED)


class TaskDetailView(APIView):
    permission_classes = [IsActiveServant]

    def post(self, request, pk):
        """تعليم المهمة تمت / مش تمت. الخادم لنفسه، وأمين الخدمة لأي خادم (khadem_id)."""
        task = get_object_or_404(Task, pk=pk)
        me = get_khadem(request.user)
        data = body(request)
        target = me
        if str(data.get('khadem_id') or '').isdigit() and is_manager(request.user):
            target = Khadem.objects.filter(pk=data['khadem_id']).first()
        assignment = task.assignments.filter(khadem=target).first() if target else None
        if assignment is None:
            return err('المهمة دي مش متسجلة عليك.', status.HTTP_404_NOT_FOUND)
        done = data.get('done', True)
        done = done if isinstance(done, bool) else str(done).lower() in ('1', 'true', 'yes')
        assignment.done_at = timezone.now() if done else None
        assignment.save(update_fields=['done_at'])
        return Response({'done': done})

    def delete(self, request, pk):
        task = get_object_or_404(Task, pk=pk)
        if not is_manager(request.user) or (not is_top_admin(request.user) and get_khadem(request.user).stage_id != task.stage_id):
            return err('مش مسموح.', status.HTTP_403_FORBIDDEN)
        audit(request.user, 'task_delete', f'حذف مهمة: {task.title}', task.stage)
        task.delete()
        return Response({'status': 'deleted'})


# ---------------------------------------------------------------- خطة المنهج الأسبوعية
def plan_payload(p):
    return {'id': p.id, 'week_start': p.week_start, 'week_end': p.week_start + datetime.timedelta(days=6), 'title': p.title, 'details': p.details,
            'stage': p.stage.name, 'stage_id': p.stage_id, 'book': p.curriculum.title if p.curriculum_id else None,
            'preps_count': p.preps.count(), 'is_current': p.week_start == current_week_start()}


class PlanListView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        qs = LessonPlan.objects.select_related('stage', 'curriculum')
        if is_top_admin(request.user):
            raw = request.query_params.get('stage')
            if raw and str(raw).isdigit():
                qs = qs.filter(stage_id=raw)
        else:
            qs = qs.filter(stage_id=get_khadem(request.user).stage_id)
        since = current_week_start() - datetime.timedelta(days=28)
        return Response([plan_payload(p) for p in qs.filter(week_start__gte=since).order_by('week_start')[:60]])

    def post(self, request):
        if not is_manager(request.user):
            return err('خطة المنهج لأمين الخدمة وأبونا بس.', status.HTTP_403_FORBIDDEN)
        data = body(request)
        title = str(data.get('title') or '').strip()[:200]
        week = parse_date(data.get('week'))
        stage = resolve_stage(request, data.get('stage'))
        if not title or week is None or stage is None:
            return err('اكتب الدرس والأسبوع.')
        book = Curriculum.objects.filter(pk=data.get('curriculum_id')).first() if str(data.get('curriculum_id') or '').isdigit() else None
        plan, _ = LessonPlan.objects.update_or_create(
            stage=stage, week_start=current_week_start(week),
            defaults={'title': title, 'details': str(data.get('details') or '')[:1000], 'curriculum': book, 'created_by': request.user})
        audit(request.user, 'plan_save', f'خطة {stage.name} أسبوع {plan.week_start}: {title}', stage)
        return Response(plan_payload(plan), status=status.HTTP_201_CREATED)


class PlanDetailView(APIView):
    permission_classes = [IsAmin]

    def delete(self, request, pk):
        plan = get_object_or_404(LessonPlan, pk=pk)
        if not is_top_admin(request.user) and get_khadem(request.user).stage_id != plan.stage_id:
            return err('مش مسموح.', status.HTTP_403_FORBIDDEN)
        plan.delete()
        return Response({'status': 'deleted'})


# ---------------------------------------------------------------- تقارير شهرية / سنوية + غياب الخدام
class PeriodReportView(APIView):
    """scope=month&month=2026-11  أو  scope=year&year=2026 (السنة بتبدأ سبتمبر)."""
    permission_classes = [IsAmin]

    def get(self, request):
        stage = resolve_stage(request)
        if stage is None:
            return err('مفيش مرحلة.')
        scope = request.query_params.get('scope', 'month')
        if scope == 'year':
            try:
                year = int(request.query_params.get('year') or (datetime.date.today().year if datetime.date.today().month >= 9 else datetime.date.today().year - 1))
                first, last = reports.academic_year_bounds(year)
            except ValueError:
                return err('السنة غلط.')
            data = reports.period_report(stage, first, last, monthly_breakdown=True)
            data['label'] = f'السنة الكنسية {year}/{year + 1}'
        else:
            ym = reports.parse_month(request.query_params.get('month'))
            if ym is None:
                return err('الشهر لازم يكون بالشكل 2026-11.')
            import calendar
            first, last = datetime.date(ym[0], ym[1], 1), datetime.date(ym[0], ym[1], calendar.monthrange(*ym)[1])
            data = reports.period_report(stage, first, last)
            data['label'] = f'شهر {ym[0]}-{ym[1]:02d}'
        data['scope'] = scope
        return Response(data)


class KhademMonthReportView(APIView):
    permission_classes = [IsAmin]

    def get(self, request):
        ym = reports.parse_month(request.query_params.get('month'))
        if ym is None:
            return err('الشهر لازم يكون بالشكل 2026-11.')
        stage = resolve_stage(request)
        if stage is None:
            return err('مفيش مرحلة.')
        return Response(reports.khadem_month_report(stage, *ym))


# ---------------------------------------------------------------- نسخة احتياطية (سوبر أدمن)
class BackupDownloadView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        if not request.user.is_superuser:
            return err('النسخة الاحتياطية للسوبر أدمن فقط.', status.HTTP_403_FORBIDDEN)
        from church_attendance.backup import temp_backup_file
        path = temp_backup_file()
        try:
            data = path.read_bytes()
        finally:
            path.unlink()
        audit(request.user, 'backup_download', 'تنزيل نسخة احتياطية من التطبيق')
        response = HttpResponse(data, content_type='application/octet-stream')
        response['Content-Disposition'] = f'attachment; filename="church_backup_{datetime.date.today()}.sqlite3"'
        response['Cache-Control'] = 'no-store'
        return response
