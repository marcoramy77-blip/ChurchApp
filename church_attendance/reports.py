"""حسابات التقارير: تقرير الحضور الشهري، المحتاجين افتقاد، ملخص المرحلة."""
import calendar
import csv
import datetime
import io
from collections import defaultdict

from .models import ROLE_AMIN, ROLE_KHADEM, Attendance, EftikadRecord, Khadem, KhademAttendance, LessonPlan, LessonPrep, Makhdoum

SESSION_LOOKBACK_DAYS = 120
GIFT_MIN_ATTENDANCE = 4  # المواظبين: حضروا 4 جمعات أو أكتر في الشهر
WEEK_STARTS_ON = 5  # الأسبوع بيبدأ السبت (الإثنين=0 ... السبت=5)
RISK_STREAK = 2         # غاب مرتين متتاليتين
RISK_MONTH_ABSENCES = 3  # أو 3 مرات في الشهر


def current_week_start(today=None):
    today = today or datetime.date.today()
    return today - datetime.timedelta(days=(today.weekday() - WEEK_STARTS_ON) % 7)


def parse_month(raw, today=None):
    """'2026-11' ← (2026, 11). بيرجّع None لو غلط."""
    today = today or datetime.date.today()
    if not raw:
        return today.year, today.month
    try:
        year, month = (int(x) for x in str(raw).split('-'))
        datetime.date(year, month, 1)
        return year, month
    except (ValueError, TypeError):
        return None


def _school_sessions(stage_ids, since):
    """{stage_id: [تواريخ أيام مدارس الأحد المسجلة، الأحدث أول]}"""
    rows = (Attendance.objects.filter(activity__isnull=True, makhdoum__stage_id__in=list(stage_ids), date__gte=since)
            .values_list('makhdoum__stage_id', 'date').distinct())
    found = defaultdict(set)
    for stage_id, day in rows:
        found[stage_id].add(day)
    return {sid: sorted(days, reverse=True) for sid, days in found.items()}


def risk_flags(makhdoumin, today=None):
    """المخدومين المحتاجين افتقاد: غاب مرتين متتاليتين (آخر جلستين) أو 3 مرات في الشهر الحالي.
    الغياب = مسجل غياب أو مفيش تسجيل في يوم كشف المرحلة. الأيام قبل انضمام المخدوم مبتتحسبش."""
    today = today or datetime.date.today()
    people = list(makhdoumin)
    if not people:
        return {}
    since = today - datetime.timedelta(days=SESSION_LOOKBACK_DAYS)
    sessions = _school_sessions({m.stage_id for m in people}, since)
    present = defaultdict(set)
    rows = Attendance.objects.filter(makhdoum_id__in=[m.id for m in people], activity__isnull=True, status='حضور', date__gte=since)
    for mid, day in rows.values_list('makhdoum_id', 'date'):
        present[mid].add(day)

    flags = {}
    for m in people:
        days = [d for d in sessions.get(m.stage_id, []) if d >= m.join_date]  # الأحدث أول
        if not days:
            continue
        streak = 0
        for d in days:
            if d in present[m.id]:
                break
            streak += 1
        month_absent = sum(1 for d in days if (d.year, d.month) == (today.year, today.month) and d not in present[m.id])
        reasons = []
        if streak >= RISK_STREAK:
            reasons.append(f'غاب آخر {streak} مرات متتالية')
        if month_absent >= RISK_MONTH_ABSENCES:
            reasons.append(f'غاب {month_absent} مرات هذا الشهر')
        if reasons:
            flags[m.id] = {'streak': streak, 'month_absent': month_absent, 'reasons': reasons}
    return flags


def at_risk_pending(makhdoumin, today=None):
    """عدد المحتاجين افتقاد اللي لسه ماتفتقدوش الأسبوع ده."""
    people = list(makhdoumin)
    flags = risk_flags(people, today)
    if not flags:
        return 0
    done = set(EftikadRecord.objects.filter(makhdoum_id__in=list(flags), week_start_date=current_week_start(today), is_done=True)
               .values_list('makhdoum_id', flat=True))
    return len([mid for mid in flags if mid not in done])


# ---------------------------------------------------------------- تقرير الحضور الشهري
def attendance_report(stage, year, month, gift_min=GIFT_MIN_ATTENDANCE):
    first = datetime.date(year, month, 1)
    last = datetime.date(year, month, calendar.monthrange(year, month)[1])
    report = attendance_range(stage, first, last, gift_min)
    report['month'] = f'{year}-{month:02d}'
    return report


def attendance_range(stage, first, last, gift_min=GIFT_MIN_ATTENDANCE):
    people = list(Makhdoum.objects.filter(stage=stage, is_active=True).order_by('name'))
    base = Attendance.objects.filter(activity__isnull=True, date__range=(first, last))
    session_dates = sorted(set(base.filter(makhdoum__stage=stage).values_list('date', flat=True)))
    present = defaultdict(set)
    for mid, day in base.filter(makhdoum_id__in=[m.id for m in people], status='حضور').values_list('makhdoum_id', 'date'):
        present[mid].add(day)

    rows = []
    for m in people:
        days = [d for d in session_dates if d >= m.join_date]
        p = sum(1 for d in days if d in present[m.id])
        rows.append({
            'id': m.id, 'code': m.code, 'name': m.name,
            'sessions': len(days), 'present': p, 'absent': len(days) - p,
            'percent': round(p * 100 / len(days)) if days else None,
            'present_dates': [d.isoformat() for d in days if d in present[m.id]],
            'absent_dates': [d.isoformat() for d in days if d not in present[m.id]],
        })
    slots = sum(r['sessions'] for r in rows)
    average = round(sum(r['present'] for r in rows) * 100 / slots) if slots else None
    rows.sort(key=lambda r: (-r['absent'], r['name']))
    return {
        'stage': {'id': stage.id, 'name': stage.name},
        'sessions': [d.isoformat() for d in session_dates],
        'average_percent': average,
        'makhdoumin_count': len(people),
        'rows': rows,
        'top_absent': [r for r in rows if r['absent'] > 0][:5],
        'gift_min': gift_min,
        'gift_list': sorted(({'id': r['id'], 'code': r['code'], 'name': r['name'], 'present': r['present']} for r in rows if r['present'] >= gift_min), key=lambda r: r['name']),
    }


def attendance_csv(report):
    """CSV بيتفتح في Excel (UTF-8 مع BOM)."""
    out = io.StringIO()
    out.write('\ufeff')
    w = csv.writer(out)
    dates = report['sessions']
    w.writerow(['الكود', 'الاسم'] + dates + ['حضور', 'غياب', 'النسبة %'])
    for r in sorted(report['rows'], key=lambda r: r['code']):
        w.writerow([r['code'], r['name']] + ['✓' if d in r['present_dates'] else ('✗' if d in r['absent_dates'] else '') for d in dates]
                   + [r['present'], r['absent'], '' if r['percent'] is None else r['percent']])
    return out.getvalue()


# ---------------------------------------------------------------- ملخص "مرحلتي"
def _upcoming_birthdays(people, today, days=7):
    result = []
    for m in people:
        if not m.birth_date:
            continue
        try:
            nxt = m.birth_date.replace(year=today.year)
        except ValueError:  # 29 فبراير
            nxt = datetime.date(today.year, 3, 1)
        if nxt < today:
            try:
                nxt = m.birth_date.replace(year=today.year + 1)
            except ValueError:
                nxt = datetime.date(today.year + 1, 3, 1)
        gap = (nxt - today).days
        if gap <= days:
            result.append({'name': m.name, 'in_days': gap, 'turning_age': nxt.year - m.birth_date.year})
    return sorted(result, key=lambda r: r['in_days'])


def stage_summary(stage, today=None):
    today = today or datetime.date.today()
    people = list(Makhdoum.objects.filter(stage=stage, is_active=True))
    since = today - datetime.timedelta(days=SESSION_LOOKBACK_DAYS)
    sessions = _school_sessions({stage.id}, since).get(stage.id, [])

    def day_stats(day):
        eligible = len([m for m in people if m.join_date <= day])
        present = Attendance.objects.filter(makhdoum__stage=stage, makhdoum__is_active=True, activity__isnull=True, date=day, status='حضور').count()
        return {'date': day.isoformat(), 'present': present, 'total': eligible,
                'percent': round(present * 100 / eligible) if eligible else None}

    week = current_week_start(today)
    eftikad_done = EftikadRecord.objects.filter(makhdoum__stage=stage, makhdoum__is_active=True, week_start_date=week, is_done=True).count()
    flags = risk_flags(people, today)
    by_id = {m.id: m for m in people}
    risk_list = [{'id': mid, 'name': by_id[mid].name, 'reasons': f['reasons']}
                 for mid, f in sorted(flags.items(), key=lambda kv: -kv[1]['streak'])][:15]
    teachers = Khadem.objects.filter(stage=stage, is_active=True, role=ROLE_KHADEM)
    plan = LessonPlan.objects.filter(stage=stage, week_start=week).first()
    if plan:
        uploaded = set(LessonPrep.objects.filter(stage=stage, plan=plan).values_list('khadem_id', flat=True))
    else:
        uploaded = set(LessonPrep.objects.filter(stage=stage, prep_date__gte=week).values_list('khadem_id', flat=True))
    return {
        'stage': {'id': stage.id, 'name': stage.name},
        'makhdoumin_count': len(people),
        'last_session': day_stats(sessions[0]) if sessions else None,
        'previous_session': day_stats(sessions[1]) if len(sessions) > 1 else None,
        'eftikad': {'week_start': week.isoformat(), 'done': eftikad_done, 'total': len(people)},
        'at_risk_count': len(flags),
        'at_risk': risk_list,
        'preps_pending': LessonPrep.objects.filter(stage=stage, status='submitted').count(),
        'khadem_without_prep': [k.full_name for k in teachers if k.id not in uploaded],
        'plan': {'id': plan.id, 'title': plan.title} if plan else None,
        'khadem_at_risk': khadem_streaks(stage, today),
        'birthdays_this_week': _upcoming_birthdays(people, today),
    }


# ---------------------------------------------------------------- جدول الخدام الأسبوعي
def week_start_from(raw, today=None):
    """أي تاريخ جوه الأسبوع ← بداية الأسبوع (السبت). None لو التاريخ غلط. فاضي = الأسبوع الحالي."""
    today = today or datetime.date.today()
    if not raw:
        return current_week_start(today)
    try:
        return current_week_start(datetime.date.fromisoformat(str(raw)))
    except ValueError:
        return None


def khadem_week_report(stage, start):
    from .models import ROLE_AMIN, Activity, KhademAttendance
    end = start + datetime.timedelta(days=6)
    people = list(Khadem.objects.filter(stage=stage, is_active=True, role__in=[ROLE_KHADEM, ROLE_AMIN]).order_by('full_name'))
    activities = list(Activity.objects.filter(stage=stage).order_by('name'))
    assigned = {a.id: set(a.khaddamin.values_list('id', flat=True)) for a in activities}
    ids = [k.id for k in people]

    status = {}
    for kid, act_id, present in KhademAttendance.objects.filter(khadem_id__in=ids, date__range=(start, end)).values_list('khadem_id', 'activity_id', 'is_present'):
        status[(kid, act_id)] = status.get((kid, act_id), False) or present
    preps = defaultdict(int)
    for kid in LessonPrep.objects.filter(khadem_id__in=ids, prep_date__range=(start, end)).values_list('khadem_id', flat=True):
        preps[kid] += 1

    def label(value):
        return None if value is None else ('present' if value else 'absent')

    rows = []
    for k in people:
        rows.append({
            'id': k.id, 'code': k.code, 'name': k.full_name, 'role_label': k.get_role_display(),
            'school': label(status.get((k.id, None))),
            'activities': {str(a.id): ('na' if k.id not in assigned[a.id] else label(status.get((k.id, a.id)))) for a in activities},
            'prep': preps[k.id] > 0, 'preps_count': preps[k.id],
        })
    return {
        'week_start': start.isoformat(), 'week_end': end.isoformat(),
        'stage': {'id': stage.id, 'name': stage.name},
        'activities': [{'id': a.id, 'name': a.name} for a in activities],
        'rows': rows,
    }


def khadem_week_csv(report):
    out = io.StringIO()
    out.write('\ufeff')
    w = csv.writer(out)
    w.writerow(['الاسم', 'الكود', 'مدارس الأحد'] + [a['name'] for a in report['activities']] + ['التحضير'])
    mark = {'present': '✓', 'absent': '✗', None: '-', 'na': ''}
    for r in report['rows']:
        w.writerow([r['name'], r['code'], mark[r['school']]] + [mark[r['activities'][str(a['id'])]] for a in report['activities']] + ['✓' if r['prep'] else '✗'])
    return out.getvalue()


# ---------------------------------------------------------------- غياب الخدام
def khadem_streaks(stage, today=None):
    """الخدام اللي غابوا آخر مرتين متتاليتين (أو أكتر) في كشف مدارس الأحد. [{id, name, streak}]"""
    today = today or datetime.date.today()
    since = today - datetime.timedelta(days=SESSION_LOOKBACK_DAYS)
    people = list(Khadem.objects.filter(stage=stage, is_active=True, role__in=[ROLE_KHADEM, ROLE_AMIN]))
    records = list(KhademAttendance.objects.filter(khadem_id__in=[k.id for k in people], activity__isnull=True, date__gte=since)
                   .values_list('khadem_id', 'date', 'is_present'))
    sessions = sorted({d for _, d, _ in records}, reverse=True)
    present = defaultdict(set)
    for kid, d, ok in records:
        if ok:
            present[kid].add(d)
    tracked = {kid for kid, _, _ in records}   # الخدام اللي اتسجل لهم حضور فعلاً (اللي عمره ما اتسجل مبيتحسبش)
    flagged = []
    for k in people:
        if k.id not in tracked:
            continue
        streak = 0
        for d in sessions:
            if d in present[k.id]:
                break
            streak += 1
        if streak >= RISK_STREAK:
            flagged.append({'id': k.id, 'name': k.full_name, 'streak': streak})
    return sorted(flagged, key=lambda r: -r['streak'])


def khadem_month_report(stage, year, month):
    first = datetime.date(year, month, 1)
    last = datetime.date(year, month, calendar.monthrange(year, month)[1])
    people = list(Khadem.objects.filter(stage=stage, is_active=True, role__in=[ROLE_KHADEM, ROLE_AMIN]).order_by('full_name'))
    records = list(KhademAttendance.objects.filter(khadem_id__in=[k.id for k in people], activity__isnull=True, date__range=(first, last))
                   .values_list('khadem_id', 'date', 'is_present'))
    sessions = sorted({d for _, d, _ in records})
    present = defaultdict(set)
    for kid, d, ok in records:
        if ok:
            present[kid].add(d)
    streaks = {r['id']: r['streak'] for r in khadem_streaks(stage)}
    rows = []
    for k in people:
        p = len([d for d in sessions if d in present[k.id]])
        rows.append({'id': k.id, 'name': k.full_name, 'code': k.code, 'sessions': len(sessions), 'present': p, 'absent': len(sessions) - p,
                     'percent': round(p * 100 / len(sessions)) if sessions else None, 'streak': streaks.get(k.id, 0)})
    rows.sort(key=lambda r: (-r['absent'], r['name']))
    return {'month': f'{year}-{month:02d}', 'stage': {'id': stage.id, 'name': stage.name}, 'sessions': [d.isoformat() for d in sessions], 'rows': rows}


# ---------------------------------------------------------------- تقرير شهري / سنوي (للطباعة PDF)
def academic_year_bounds(year):
    """السنة الكنسية بتبدأ سبتمبر: year=2026 ← 1/9/2026 لحد 31/8/2027."""
    return datetime.date(year, 9, 1), datetime.date(year + 1, 8, 31)


def _month_starts(first, last):
    cur = datetime.date(first.year, first.month, 1)
    while cur <= last:
        yield cur
        cur = datetime.date(cur.year + (cur.month // 12), cur.month % 12 + 1, 1)


def period_report(stage, first, last, monthly_breakdown=False):
    from decimal import Decimal

    from django.db.models import Sum

    from .models import Exam, ExamResult, FinancialRecord, Trip, TripPayment

    att = attendance_range(stage, first, last)
    fin = FinancialRecord.objects.filter(stage=stage, date__range=(first, last))

    def total(kind):
        return fin.filter(record_type=kind).aggregate(t=Sum('amount'))['t'] or Decimal('0')

    income, expense = total('إيراد'), total('مصروف')
    preps = defaultdict(int)
    for st in LessonPrep.objects.filter(stage=stage, prep_date__range=(first, last)).values_list('status', flat=True):
        preps[st] += 1
    teachers = list(Khadem.objects.filter(stage=stage, is_active=True, role__in=[ROLE_KHADEM, ROLE_AMIN]).values_list('id', flat=True))
    krec = list(KhademAttendance.objects.filter(khadem_id__in=teachers, activity__isnull=True, date__range=(first, last)).values_list('is_present', flat=True))
    efts = EftikadRecord.objects.filter(makhdoum__stage=stage, week_start_date__range=(first, last), is_done=True)
    exams = []
    for e in Exam.objects.filter(stage=stage).order_by('id'):
        scores = list(ExamResult.objects.filter(exam=e).values_list('score', flat=True))
        if scores:
            exams.append({'title': e.title, 'max_score': float(e.max_score), 'count': len(scores), 'average': round(float(sum(scores)) / len(scores), 1),
                          'pass_rate': round(100 * len([x for x in scores if x >= e.pass_score]) / len(scores)) if e.pass_score is not None else None})
    trips = []
    for t in Trip.objects.filter(stage=stage, trip_date__range=(first, last)):
        pay = TripPayment.objects.filter(booking__trip=t).aggregate(s=Sum('amount'))['s'] or Decimal('0')
        trips.append({'name': t.name, 'date': t.trip_date.isoformat(), 'booked': t.bookings.filter(status='booked').count(), 'collected': float(pay)})
    monthly = []
    if monthly_breakdown:
        for m in _month_starts(first, last):
            r = attendance_range(stage, m, datetime.date(m.year, m.month, calendar.monthrange(m.year, m.month)[1]))
            monthly.append({'month': f'{m.year}-{m.month:02d}', 'sessions': len(r['sessions']), 'average_percent': r['average_percent']})
    return {
        'stage': {'id': stage.id, 'name': stage.name}, 'from': first.isoformat(), 'to': last.isoformat(),
        'attendance': {'sessions': len(att['sessions']), 'average_percent': att['average_percent'], 'makhdoumin_count': att['makhdoumin_count'],
                       'top_absent': att['top_absent'], 'gift_list': att['gift_list'], 'gift_min': att['gift_min']},
        'monthly': monthly,
        'eftikad': {'done': efts.count(), 'kids_reached': efts.values('makhdoum_id').distinct().count()},
        'finance': {'income': float(income), 'expense': float(expense), 'net': float(income - expense)},
        'preps': {'approved': preps['approved'], 'needs_revision': preps['needs_revision'], 'submitted': preps['submitted']},
        'khadem_attendance': {'records': len(krec), 'percent': round(100 * len([x for x in krec if x]) / len(krec)) if krec else None},
        'exams': exams, 'trips': trips,
    }
