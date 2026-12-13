"""الرحلات: اللي طالعين (حجز)، فرق الخدام، الدفعات والمتبقي، الإلغاء، عهدة الخدام، كشف الركوب."""
import csv
import datetime
import io
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from church_attendance.access import get_khadem, is_amin_like, is_top_admin
from church_attendance.audit import audit
from church_attendance.models import (
    ROLE_AMIN, ROLE_KHADEM, Khadem, Makhdoum, Stage, Trip, TripBooking, TripHandover,
    TripKhadem, TripPayment, TripTeam,
)

from .permissions import IsActiveServant, IsAmin
from .views import MAX_BATCH, parse_date, parse_decimal

ZERO = Decimal('0')
GO_KHADEM_ROLES = [ROLE_KHADEM, ROLE_AMIN]


def f(value):
    return float(value or 0)


def visible_trips(user):
    qs = Trip.objects.select_related('stage')
    if is_top_admin(user):
        return qs
    khadem = get_khadem(user)
    if not khadem.stage_id:
        return qs.none()
    qs = qs.filter(stage_id=khadem.stage_id)
    return qs if is_amin_like(user, khadem) else qs.filter(is_active=True)


def get_trip(request, pk):
    return visible_trips(request.user).filter(pk=pk).first()


def can_manage(user, trip):
    if is_top_admin(user):
        return True
    khadem = get_khadem(user)
    return bool(khadem and is_amin_like(user, khadem) and khadem.stage_id == trip.stage_id)


def not_found():
    return Response({'error': 'الرحلة مش موجودة.'}, status=status.HTTP_404_NOT_FOUND)


def forbidden(msg='مش مسموح.'):
    return Response({'error': msg}, status=status.HTTP_403_FORBIDDEN)


def bad(msg):
    return Response({'error': msg}, status=status.HTTP_400_BAD_REQUEST)


def bad_if(errors, saved):
    return status.HTTP_400_BAD_REQUEST if (errors and saved == 0) else status.HTTP_200_OK


def payload_dict(request):
    data = request.data
    if hasattr(data, 'dict'):
        data = data.dict()
    return data if isinstance(data, dict) else {}


def booking_rows(trip):
    """صفوف الحجوزات مع المدفوع والمتبقي ومين استلم الفلوس."""
    bookings = list(trip.bookings.select_related('makhdoum', 'team').annotate(paid=Sum('payments__amount')).order_by('makhdoum__name'))
    received = defaultdict(lambda: defaultdict(lambda: ZERO))
    for p in TripPayment.objects.filter(booking__trip=trip).select_related('received_by'):
        received[p.booking_id][p.received_by.full_name if p.received_by_id else '—'] += p.amount
    rows = []
    for b in bookings:
        paid = b.paid or ZERO
        price = b.price
        booked = b.status == 'booked'
        rows.append({
            'makhdoum_id': b.makhdoum_id, 'code': b.makhdoum.code, 'name': b.makhdoum.name, 'gender': b.makhdoum.gender,
            'parent_phone': b.makhdoum.parent_phone, 'status': b.status, 'team_id': b.team_id,
            'price': f(price), 'paid': f(paid), 'custom_price': f(b.custom_price) if b.custom_price is not None else None,
            'remaining': f(max(price - paid, ZERO)) if booked else 0,
            'refund_due': f(paid) if (not booked and paid > 0) else 0,
            'received_by': [{'name': n, 'amount': f(a)} for n, a in received[b.id].items() if a != 0],
            'boarded_go': b.boarded_go, 'boarded_back': b.boarded_back, 'cancel_reason': b.cancel_reason,
        })
    return rows


def my_received_rows(trip, me, rows):
    """الحجوزات اللي الخادم ده استلم فلوسها (عشان يقدر يلغي الحجز ويرد الفلوس منها)."""
    if me is None:
        return []
    mine = {}
    for p in TripPayment.objects.filter(booking__trip=trip, received_by=me).select_related('booking'):
        mine[p.booking.makhdoum_id] = mine.get(p.booking.makhdoum_id, ZERO) + p.amount
    return [dict(r, my_amount=f(mine[r['makhdoum_id']])) for r in rows if mine.get(r['makhdoum_id'], ZERO) != 0]


def custody_raw(trip):
    """عهدة كل خادم (بالأرقام العشرية):
    معاه = اللي استلمه من المخدومين + اللي استلمه من خدام تانيين (تسليمات) - اللي رده لمخدومين - اللي سلّمه لحد."""
    table = {}

    def row(khadem_id, name):
        return table.setdefault(khadem_id, {'khadem_id': khadem_id, 'name': name, 'collected': ZERO, 'refunded': ZERO, 'taken': ZERO, 'handed': ZERO})

    for p in TripPayment.objects.filter(booking__trip=trip, received_by__isnull=False).select_related('received_by'):
        c = row(p.received_by_id, p.received_by.full_name)
        if p.amount >= 0:
            c['collected'] += p.amount
        else:
            c['refunded'] += -p.amount
    handovers = list(trip.handovers.select_related('khadem'))
    takers = {k.user_id: k for k in Khadem.objects.filter(user_id__in={h.received_by_id for h in handovers if h.received_by_id})}
    for h in handovers:
        row(h.khadem_id, h.khadem.full_name)['handed'] += h.amount
        taker = takers.get(h.received_by_id)
        if taker:
            row(taker.id, taker.full_name)['taken'] += h.amount   # اللي استلم التسليم عهدته بتزيد
    for c in table.values():
        c['balance'] = c['collected'] + c['taken'] - c['refunded'] - c['handed']
    return sorted(table.values(), key=lambda c: c['name'])


def custody_table(trip):
    return [{'khadem_id': c['khadem_id'], 'name': c['name'], 'collected': f(c['collected']), 'refunded': f(c['refunded']),
             'taken': f(c['taken']), 'handed': f(c['handed']), 'balance': f(c['balance'])} for c in custody_raw(trip)]


EMPTY_CUSTODY = {'collected': 0, 'refunded': 0, 'taken': 0, 'handed': 0, 'balance': 0}


def my_custody_of(trip, me):
    if me is None:
        return dict(EMPTY_CUSTODY)
    return next((c for c in custody_table(trip) if c['khadem_id'] == me.id), dict(EMPTY_CUSTODY))


def trip_payload(request, trip):
    me = get_khadem(request.user)
    manage = can_manage(request.user, trip)
    teams = list(trip.teams.all())
    going = list(trip.going_khadem.select_related('khadem', 'team'))
    rows = booking_rows(trip)
    by_team = defaultdict(list)
    for r in rows:
        if r['status'] == 'booked':
            by_team[r['team_id']].append(r)
    my_link = next((g for g in going if me and g.khadem_id == me.id), None)
    my_team_id = my_link.team_id if my_link else None
    custody = custody_table(trip)
    mine = next((c for c in custody if me and c['khadem_id'] == me.id), dict(EMPTY_CUSTODY))
    booked = [r for r in rows if r['status'] == 'booked']
    booked_ids = {r['makhdoum_id'] for r in booked}
    data = {
        'trip': {'id': trip.id, 'name': trip.name, 'trip_date': trip.trip_date, 'price': f(trip.price), 'notes': trip.notes,
                 'is_active': trip.is_active, 'stage': {'id': trip.stage_id, 'name': trip.stage.name}},
        'can_manage': manage,
        'teams': [{'id': t.id, 'name': t.name, 'kids_count': len(by_team.get(t.id, [])),
                   'members': [{'khadem_id': g.khadem_id, 'name': g.khadem.full_name} for g in going if g.team_id == t.id]} for t in teams],
        'going_khadem': [{'khadem_id': g.khadem_id, 'name': g.khadem.full_name, 'team_id': g.team_id,
                          'boarded_go': g.boarded_go, 'boarded_back': g.boarded_back} for g in going],
        'my_team_id': my_team_id,
        'my_kids': by_team.get(my_team_id, []) if my_team_id else [],
        'my_custody': mine,
        'my_received': my_received_rows(trip, me, rows),
        'booked_count': len(booked),
        'unassigned_count': len(by_team.get(None, [])),
        # كل مخدومين المرحلة (اسم + كود بس) عشان البحث في تسجيل الدفعة يشتغل لأي خادم
        'kids': [{'id': k.id, 'code': k.code, 'name': k.name, 'booked': k.id in booked_ids}
                 for k in Makhdoum.objects.filter(stage=trip.stage, is_active=True).order_by('name')],
    }
    if manage:
        data.update({
            'bookings': rows,
            'owing': [r for r in booked if r['remaining'] > 0],
            'refunds_due': [r for r in rows if r['refund_due'] > 0],
            'custody': custody,
            'handovers': [{'id': h.id, 'khadem_id': h.khadem_id, 'name': h.khadem.full_name, 'amount': f(h.amount), 'note': h.note,
                           'created_at': h.created_at} for h in trip.handovers.select_related('khadem')],
            'summary': {'booked': len(booked), 'cancelled': len(rows) - len(booked), 'expected': sum(r['price'] for r in booked),
                        'collected': sum(r['paid'] for r in rows), 'remaining': sum(r['remaining'] for r in booked),
                        'refund_due': sum(r['refund_due'] for r in rows), 'in_custody': sum(c['balance'] for c in custody)},
            'khadem_choices': [{'id': k.id, 'name': k.full_name, 'role': k.role}
                               for k in Khadem.objects.filter(stage=trip.stage, is_active=True, role__in=GO_KHADEM_ROLES).order_by('full_name')],
        })
    return data


def stage_for_create(request):
    if is_top_admin(request.user):
        raw = str(payload_dict(request).get('stage') or '')
        return Stage.objects.filter(pk=raw).first() if raw.isdigit() else None
    return get_khadem(request.user).stage


class TripListView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request):
        me = get_khadem(request.user)
        my_team = dict(TripKhadem.objects.filter(khadem=me).values_list('trip_id', 'team_id')) if me else {}
        rows = []
        qs = visible_trips(request.user).annotate(booked=Count('bookings', filter=Q(bookings__status='booked'))).order_by('-trip_date', '-id')[:100]
        for t in qs:
            team_id = my_team.get(t.id)
            mine = t.bookings.filter(status='booked', team_id=team_id).count() if team_id else 0
            rows.append({'id': t.id, 'name': t.name, 'trip_date': t.trip_date, 'price': f(t.price), 'is_active': t.is_active,
                         'stage': {'id': t.stage_id, 'name': t.stage.name}, 'booked': t.booked, 'my_count': mine, 'going': t.id in my_team})
        return Response(rows)

    def post(self, request):
        if not IsAmin().has_permission(request, self):
            return forbidden('إنشاء الرحلات لأمين الخدمة وأبونا بس.')
        data = payload_dict(request)
        name = str(data.get('name') or '').strip()[:150]
        price = parse_decimal(data.get('price')) if str(data.get('price', '')).strip() != '' else ZERO
        if not name:
            return bad('اكتب اسم الرحلة.')
        if price is None or not 0 <= price <= 100000:
            return bad('سعر الرحلة غير صحيح.')
        stage = stage_for_create(request)
        if stage is None:
            return bad('حدد المرحلة.')
        trip = Trip.objects.create(name=name, stage=stage, trip_date=parse_date(data.get('trip_date')), price=price,
                                   notes=str(data.get('notes') or '')[:1000], created_by=request.user)
        audit(request.user, 'trip_create', f'رحلة: {trip.name} - {stage.name} - {price}', stage)
        return Response(trip_payload(request, trip), status=status.HTTP_201_CREATED)


class TripDetailView(APIView):
    permission_classes = [IsActiveServant]

    def get(self, request, pk):
        trip = get_trip(request, pk)
        return Response(trip_payload(request, trip)) if trip else not_found()

    def patch(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        if not can_manage(request.user, trip):
            return forbidden('تعديل الرحلة لأمين الخدمة وأبونا بس.')
        data = payload_dict(request)
        if 'name' in data and str(data['name']).strip():
            trip.name = str(data['name']).strip()[:150]
        if 'price' in data:
            price = parse_decimal(data['price'])
            if price is None or not 0 <= price <= 100000:
                return bad('سعر الرحلة غير صحيح.')
            trip.price = price
        if 'trip_date' in data:
            trip.trip_date = parse_date(data['trip_date'])
        if 'notes' in data:
            trip.notes = str(data['notes'] or '')[:1000]
        if 'is_active' in data:
            trip.is_active = bool(data['is_active'])
        trip.save()
        audit(request.user, 'trip_update', f'تعديل رحلة: {trip.name} - السعر {trip.price}', trip.stage)
        return Response(trip_payload(request, trip))

    def delete(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        if not can_manage(request.user, trip):
            return forbidden('حذف الرحلة لأمين الخدمة وأبونا بس.')
        audit(request.user, 'trip_delete', f'حذف رحلة: {trip.name}', trip.stage)
        trip.delete()
        return Response({'status': 'deleted'})


class ManagedTripView(APIView):
    """أساس لكل العمليات اللي أمين الخدمة/أبونا بس يعملوها على الرحلة."""
    permission_classes = [IsAmin]

    def managed(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return None, not_found()
        if not can_manage(request.user, trip):
            return None, forbidden('مش مسؤول عن الرحلة دي.')
        return trip, None


class TripTeamsView(ManagedTripView):
    """تحديد الفرق: كل فريق فيه خادمين (أو أكتر). الخدام اللي في الفرق هم اللي طالعين."""

    def post(self, request, pk):
        trip, error = self.managed(request, pk)
        if error:
            return error
        teams = payload_dict(request).get('teams')
        if not isinstance(teams, list) or not teams or len(teams) > 30:
            return bad('ابعت فريق واحد على الأقل.')
        valid = set(Khadem.objects.filter(stage=trip.stage, is_active=True, role__in=GO_KHADEM_ROLES).values_list('id', flat=True))
        seen = set()
        parsed = []
        for index, t in enumerate(teams):
            t = t if isinstance(t, dict) else {}
            name = str(t.get('name') or f'فريق {index + 1}').strip()[:60]
            ids = [int(x) for x in (t.get('khadem_ids') or []) if str(x).isdigit()]
            if not ids or any(i not in valid for i in ids):
                return bad('كل فريق لازم يكون فيه خادم من خدام المرحلة.')
            if seen & set(ids) or len(set(ids)) != len(ids):
                return bad('الخادم ممكن يكون في فريق واحد بس.')
            seen |= set(ids)
            parsed.append((t.get('id'), name, ids))
        with transaction.atomic():
            keep = {t.id: t for t in trip.teams.all()}
            flags = {g.khadem_id: (g.boarded_go, g.boarded_back) for g in trip.going_khadem.all()}
            used = set()
            trip.going_khadem.all().delete()
            for team_id, name, ids in parsed:
                team = keep.get(int(team_id)) if str(team_id or '').isdigit() and int(team_id) in keep else None
                if team is None:
                    team = TripTeam.objects.create(trip=trip, name=name)
                else:
                    team.name = name
                    team.save(update_fields=['name'])
                used.add(team.id)
                for kid in ids:
                    go, back = flags.get(kid, (False, False))
                    TripKhadem.objects.create(trip=trip, khadem_id=kid, team=team, boarded_go=go, boarded_back=back)
            trip.teams.exclude(pk__in=used).delete()
        audit(request.user, 'trip_teams', f'تحديد {len(parsed)} فريق في رحلة {trip.name}', trip.stage)
        return Response(trip_payload(request, trip))


class TripDistributeView(ManagedTripView):
    """توزيع اللي طالعين (المحجوزين) على الفرق بالتساوي."""

    def post(self, request, pk):
        trip, error = self.managed(request, pk)
        if error:
            return error
        teams = list(trip.teams.all())
        if not teams:
            return bad('حدد الفرق الأول.')
        reset = bool(payload_dict(request).get('reset'))
        kids = list(trip.bookings.filter(status='booked').select_related('makhdoum').order_by('makhdoum__name'))
        sizes = {t.id: 0 for t in teams}
        pending = []
        for b in kids:
            if b.team_id in sizes and not reset:
                sizes[b.team_id] += 1
            else:
                pending.append(b)
        with transaction.atomic():
            for b in pending:
                target = min(sizes, key=lambda tid: (sizes[tid], tid))
                b.team_id = target
                b.save(update_fields=['team'])
                sizes[target] += 1
        audit(request.user, 'trip_distribute', f'توزيع {len(pending)} مخدوم على {len(teams)} فريق - {trip.name}', trip.stage)
        return Response(trip_payload(request, trip))


class TripAssignView(ManagedTripView):
    """نقل مخدوم من فريق لفريق: records [{makhdoum_id, team_id|null}]."""

    def post(self, request, pk):
        trip, error = self.managed(request, pk)
        if error:
            return error
        records = payload_dict(request).get('records')
        if not isinstance(records, list) or not records or len(records) > MAX_BATCH:
            return bad(f'ابعت من 1 إلى {MAX_BATCH} سجل.')
        teams = set(trip.teams.values_list('id', flat=True))
        booked = {b.makhdoum_id: b for b in trip.bookings.filter(status='booked')}
        saved, errors = 0, []
        for index, rec in enumerate(records):
            try:
                mid = int(rec.get('makhdoum_id'))
                raw = rec.get('team_id')
                team_id = int(raw) if raw not in (None, '') else None
            except (AttributeError, TypeError, ValueError):
                errors.append({'index': index, 'error': 'بيانات غير صحيحة'})
                continue
            if mid not in booked or (team_id is not None and team_id not in teams):
                errors.append({'index': index, 'error': 'المخدوم مش محجوز أو الفريق غير موجود'})
                continue
            booked[mid].team_id = team_id
            booked[mid].save(update_fields=['team'])
            saved += 1
        return Response({'saved': saved, 'errors': errors}, status=bad_if(errors, saved))


class TripBookingsView(ManagedTripView):
    """أمين الخدمة يضيف مخدوم للرحلة يدوي (من غير دفع) أو يحط له سعر خاص."""

    def post(self, request, pk):
        trip, error = self.managed(request, pk)
        if error:
            return error
        data = payload_dict(request)
        ids = data.get('makhdoum_ids') if isinstance(data.get('makhdoum_ids'), list) else [data.get('makhdoum_id')]
        people = {m.id: m for m in Makhdoum.objects.filter(stage=trip.stage, is_active=True)}
        custom = None
        has_custom = 'custom_price' in data
        if has_custom and str(data.get('custom_price')).strip() not in ('', 'None'):
            custom = parse_decimal(data['custom_price'])
            if custom is None or custom < 0:
                return bad('السعر الخاص غير صحيح.')
        saved = 0
        for raw in ids:
            if not str(raw or '').isdigit() or int(raw) not in people:
                continue
            booking, created = TripBooking.objects.get_or_create(trip=trip, makhdoum_id=int(raw))
            if not created and booking.status == 'cancelled':
                booking.status, booking.cancel_reason, booking.cancelled_at = 'booked', '', None
            if has_custom:
                booking.custom_price = custom
            booking.save()
            saved += 1
        if not saved:
            return bad('المخدوم مش من مرحلة الرحلة.')
        audit(request.user, 'trip_booking', f'إضافة {saved} مخدوم لرحلة {trip.name}', trip.stage)
        return Response(trip_payload(request, trip))


class TripPaymentView(APIView):
    """تسجيل دفعة: أي خادم في المرحلة بيلم فلوس. أول دفعة بتحجز المخدوم في الرحلة.
    المخدوم مش محتاج يكون في فريق الخادم اللي استلم الفلوس - الدفع والتوزيع على الفرق حاجات منفصلة."""
    permission_classes = [IsActiveServant]

    def post(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        data = payload_dict(request)
        amount = parse_decimal(data.get('amount'))
        if amount is None or not 0 < amount <= 1000000:
            return bad('اكتب مبلغ صحيح.')
        mid = str(data.get('makhdoum_id') or '')
        makhdoum = Makhdoum.objects.filter(pk=mid, stage=trip.stage, is_active=True).first() if mid.isdigit() else None
        if makhdoum is None:
            return bad('المخدوم مش من مرحلة الرحلة.')
        me = get_khadem(request.user)
        # رقم مرجعي من الموبايل (للدفعات اللي اتسجلت من غير نت) عشان الدفعة متتسجلش مرتين لو الإرسال اتكرر
        ref = ''.join(ch for ch in str(data.get('client_ref') or '') if ch.isalnum() or ch == '-')[:40]
        marker = f'ref:{ref}' if ref else ''
        with transaction.atomic():
            if marker and TripPayment.objects.filter(booking__trip=trip, note__endswith=marker).exists():
                return Response({'duplicate': True, 'my_custody': my_custody_of(trip, me)}, status=status.HTTP_200_OK)
            booking, created = TripBooking.objects.get_or_create(trip=trip, makhdoum=makhdoum)
            reactivated = False
            if booking.status == 'cancelled':
                booking.status, booking.cancel_reason, booking.cancelled_at, reactivated = 'booked', '', None, True
                booking.save()
            paid = booking.payments.aggregate(s=Sum('amount'))['s'] or ZERO
            remaining = booking.price - paid
            if booking.price > 0 and amount > remaining:
                transaction.set_rollback(True)
                return bad(f'المبلغ أكبر من المتبقي ({f(remaining):g}).')
            note = (str(data.get('note') or '')[:140] + (' ' + marker if marker else '')).strip()
            payment = TripPayment.objects.create(booking=booking, amount=amount, received_by=me, note=note)
        audit(request.user, 'trip_payment', f'{makhdoum.name}: {amount} - {trip.name} (استلمها {me.full_name if me else request.user.get_username()})', trip.stage)
        mine = my_custody_of(trip, me)   # العهدة المحدّثة للخادم اللي استلم
        return Response({'id': payment.id, 'paid': f(paid + amount), 'remaining': f(max(booking.price - paid - amount, ZERO)),
                         'booked_now': created or reactivated, 'my_custody': mine}, status=status.HTTP_201_CREATED)


class TripPaymentDetailView(APIView):
    """حذف دفعة غلط: اللي سجّلها خلال 24 ساعة، أو أمين الخدمة / أبونا."""
    permission_classes = [IsActiveServant]

    def delete(self, request, pk, payment_id):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        payment = TripPayment.objects.filter(pk=payment_id, booking__trip=trip).select_related('booking__makhdoum').first()
        if payment is None:
            return not_found()
        me = get_khadem(request.user)
        own_recent = bool(me and payment.received_by_id == me.id and timezone.now() - payment.created_at <= datetime.timedelta(hours=24))
        if not (can_manage(request.user, trip) or own_recent):
            return forbidden('تقدر تحذف دفعتك أنت خلال 24 ساعة بس. للتعديل بعد كده كلّم أمين الخدمة.')
        audit(request.user, 'trip_payment_delete', f'حذف دفعة {payment.amount} - {payment.booking.makhdoum.name} - {trip.name}', trip.stage)
        payment.delete()
        return Response({'status': 'deleted', 'my_custody': my_custody_of(trip, me)})


class TripCancelView(APIView):
    """إلغاء حجز: أي خادم في المرحلة. لو كان دافع بيظهر "فلوس لازم تترد"."""
    permission_classes = [IsActiveServant]

    def post(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        data = payload_dict(request)
        reason = str(data.get('reason') or '').strip()[:200]
        mid = str(data.get('makhdoum_id') or '')
        booking = trip.bookings.filter(makhdoum_id=mid, status='booked').select_related('makhdoum').first() if mid.isdigit() else None
        if booking is None:
            return bad('الحجز مش موجود.')
        if not reason:
            return bad('اكتب سبب الإلغاء.')
        booking.status, booking.cancel_reason, booking.cancelled_at, booking.cancelled_by = 'cancelled', reason, timezone.now(), request.user
        booking.team = None
        booking.boarded_go = booking.boarded_back = False
        booking.save()
        paid = booking.payments.aggregate(s=Sum('amount'))['s'] or ZERO
        audit(request.user, 'trip_cancel', f'إلغاء حجز {booking.makhdoum.name} - {trip.name} (مدفوع {paid}): {reason}', trip.stage)
        return Response({'status': 'cancelled', 'refund_due': f(paid) if paid > 0 else 0})


class TripRefundView(APIView):
    """تسجيل رد فلوس لحجز ملغي: الخادم اللي استلم الفلوس أو أمين الخدمة/أبونا."""
    permission_classes = [IsActiveServant]

    def post(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        data = payload_dict(request)
        mid = str(data.get('makhdoum_id') or '')
        booking = trip.bookings.filter(makhdoum_id=mid, status='cancelled').select_related('makhdoum').first() if mid.isdigit() else None
        if booking is None:
            return bad('مفيش حجز ملغي للمخدوم ده.')
        me = get_khadem(request.user)
        holders = set(booking.payments.filter(amount__gt=0).values_list('received_by_id', flat=True))
        if not (can_manage(request.user, trip) or (me and me.id in holders)):
            return forbidden('الرد للخادم اللي استلم الفلوس أو أمين الخدمة.')
        paid = booking.payments.aggregate(s=Sum('amount'))['s'] or ZERO
        amount = parse_decimal(data.get('amount')) if str(data.get('amount', '')).strip() != '' else paid
        if amount is None or not 0 < amount <= paid:
            return bad(f'المبلغ لازم يكون من 0.01 لحد {f(paid):g}.')
        # الرد بيتخصم من عهدة اللي نفّذه (بيدفع الفلوس لولي الأمر). لو معاه أقل، رصيده بيبقى سالب = ليه فلوس
        # لحد ما الخادم اللي استلمها أصلاً يسلّمله (تسليم الفلوس بيزوّد عهدة اللي استلم).
        TripPayment.objects.create(booking=booking, amount=-amount, received_by=me, note='رد فلوس بعد إلغاء الحجز')
        audit(request.user, 'trip_refund', f'رد {amount} لـ {booking.makhdoum.name} - {trip.name}', trip.stage)
        return Response({'refunded': f(amount), 'still_due': f(paid - amount), 'my_custody': my_custody_of(trip, me)})


class TripBoardView(APIView):
    """كشف الركوب: ذهاب / عودة. الخادم لمخدومين فريقه، وأمين الخدمة/أبونا للكل."""
    permission_classes = [IsActiveServant]

    def post(self, request, pk):
        trip = get_trip(request, pk)
        if trip is None:
            return not_found()
        records = payload_dict(request).get('records')
        if not isinstance(records, list) or not records or len(records) > MAX_BATCH:
            return bad(f'ابعت من 1 إلى {MAX_BATCH} سجل.')
        manage = can_manage(request.user, trip)
        me = get_khadem(request.user)
        my_link = trip.going_khadem.filter(khadem=me).first() if me else None
        my_team = my_link.team_id if my_link else None
        kids = {b.makhdoum_id: b for b in trip.bookings.filter(status='booked')}
        going = {g.khadem_id: g for g in trip.going_khadem.all()}
        saved, errors = 0, []
        for index, rec in enumerate(records):
            try:
                kind, rid, direction = rec.get('type'), int(rec.get('id')), rec.get('direction')
            except (AttributeError, TypeError, ValueError):
                errors.append({'index': index, 'error': 'بيانات غير صحيحة'})
                continue
            value = rec.get('value', True)
            value = value if isinstance(value, bool) else str(value).lower() in ('1', 'true', 'yes')
            field = {'go': 'boarded_go', 'back': 'boarded_back'}.get(direction)
            target = kids.get(rid) if kind == 'kid' else going.get(rid) if kind == 'khadem' else None
            if field is None or target is None:
                errors.append({'index': index, 'error': 'غير موجود في الرحلة'})
                continue
            allowed = manage or (kind == 'kid' and my_team and target.team_id == my_team) or (kind == 'khadem' and me and rid == me.id)
            if not allowed:
                errors.append({'index': index, 'error': 'مش من مسؤوليتك'})
                continue
            setattr(target, field, value)
            target.save(update_fields=[field])
            saved += 1
        return Response({'saved': saved, 'errors': errors}, status=bad_if(errors, saved))


class TripHandoverView(ManagedTripView):
    """أمين الخدمة / أبونا بيستلم فلوس من خادم: عهدة الخادم بتقل وعهدة اللي استلم بتزيد."""

    def post(self, request, pk):
        trip, error = self.managed(request, pk)
        if error:
            return error
        data = payload_dict(request)
        kid = str(data.get('khadem_id') or '')
        amount = parse_decimal(data.get('amount'))
        row = next((c for c in custody_raw(trip) if str(c['khadem_id']) == kid), None)
        if row is None or row['balance'] <= 0:
            return bad('الخادم ده معاه مفيش فلوس للرحلة دي.')
        taker = get_khadem(request.user)
        if taker and taker.id == row['khadem_id']:
            return bad('مينفعش تستلم من نفسك.')
        if amount is None or not 0 < amount <= row['balance']:
            return bad(f'المبلغ لازم يكون من 0.01 لحد {f(row["balance"]):g} (اللي معاه).')
        handover = TripHandover.objects.create(trip=trip, khadem_id=row['khadem_id'], amount=amount, received_by=request.user, note=str(data.get('note') or '')[:200])
        audit(request.user, 'trip_handover', f'استلام {amount} من {row["name"]} - {trip.name}', trip.stage)
        updated = next((c for c in custody_table(trip) if c['khadem_id'] == row['khadem_id']), dict(EMPTY_CUSTODY))
        return Response({'custody': updated, 'my_custody': my_custody_of(trip, taker),
                         'handover': {'id': handover.id, 'khadem_id': handover.khadem_id, 'name': row['name'], 'amount': f(handover.amount),
                                      'note': handover.note, 'created_at': handover.created_at}})


class TripHandoverDetailView(ManagedTripView):
    def delete(self, request, pk, handover_id):
        trip, error = self.managed(request, pk)
        if error:
            return error
        handover = trip.handovers.filter(pk=handover_id).first()
        if handover is None:
            return not_found()
        audit(request.user, 'trip_handover_delete', f'حذف تسليم {handover.amount} - {trip.name}', trip.stage)
        handover.delete()
        return Response({'status': 'deleted'})


class TripRosterCsvView(ManagedTripView):
    def get(self, request, pk):
        trip, error = self.managed(request, pk)
        if error:
            return error
        data = trip_payload(request, trip)
        teams = {t['id']: t['name'] for t in data['teams']}
        out = io.StringIO()
        out.write('\ufeff')
        w = csv.writer(out)
        w.writerow(['الفريق', 'النوع', 'الاسم', 'الكود', 'تليفون ولي الأمر', 'المدفوع', 'المتبقي', 'ذهاب', 'عودة'])
        mark = lambda v: '✓' if v else ''  # noqa: E731
        for g in sorted(data['going_khadem'], key=lambda g: (teams.get(g['team_id'], ''), g['name'])):
            w.writerow([teams.get(g['team_id'], ''), 'خادم', g['name'], '', '', '', '', mark(g['boarded_go']), mark(g['boarded_back'])])
        for r in sorted((r for r in data['bookings'] if r['status'] == 'booked'), key=lambda r: (teams.get(r['team_id'], 'ي'), r['name'])):
            w.writerow([teams.get(r['team_id'], ''), 'مخدوم', r['name'], r['code'], r['parent_phone'], r['paid'], r['remaining'], mark(r['boarded_go']), mark(r['boarded_back'])])
        response = HttpResponse(out.getvalue(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="trip_{trip.id}.csv"'
        return response
