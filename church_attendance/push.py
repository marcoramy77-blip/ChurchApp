"""إرسال إشعارات الموبايل (Web Push). أي فشل هنا مبيبوّظش حفظ التنبيه نفسه."""
import json
import logging
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth.models import User

from .models import ROLE_ADMIN, ROLE_AMIN, Khadem, PushSubscription

log = logging.getLogger(__name__)


def push_status():
    """'ok' أو سبب إن الإشعارات مش شغالة: no_keys (مفاتيح ناقصة) / no_lib (مكتبة pywebpush مش متسطبة)."""
    if not (settings.VAPID_PRIVATE_KEY and settings.VAPID_PUBLIC_KEY):
        return 'no_keys'
    try:
        import pywebpush  # noqa: F401
    except ImportError:
        return 'no_lib'
    return 'ok'


def push_enabled():
    return push_status() == 'ok'


def endpoint_allowed(endpoint):
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return False
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not host:
        return False
    return any(host == h or host.endswith('.' + h) for h in settings.PUSH_ALLOWED_HOSTS)


def recipient_user_ids(note):
    """مين يوصله التنبيه: نفس اللي بيشوفوه (من غير اللي بعته)."""
    active = Khadem.objects.filter(is_active=True)
    ids = set(User.objects.filter(is_superuser=True, is_active=True).values_list('id', flat=True))
    ids |= set(active.filter(role=ROLE_ADMIN).values_list('user_id', flat=True))
    if note.activity_id:
        ids |= set(note.activity.khaddamin.filter(is_active=True).values_list('user_id', flat=True))
        ids |= set(active.filter(role=ROLE_AMIN, stage_id=note.activity.stage_id).values_list('user_id', flat=True))
    elif note.stage_id:
        ids |= set(active.filter(stage_id=note.stage_id).values_list('user_id', flat=True))
    else:
        ids |= set(active.values_list('user_id', flat=True))
    ids.discard(note.sender_id)
    return ids


def _send_one(sub, payload, detail=None):
    """بيرجّع 'ok' أو 'gone' (الجهاز مبقاش موجود) أو 'error'. لو detail (قايمة) اتبعتت بنحط فيها سبب الفشل."""
    from pywebpush import WebPushException, webpush
    try:
        webpush(
            subscription_info={'endpoint': sub.endpoint, 'keys': {'p256dh': sub.p256dh, 'auth': sub.auth}},
            data=payload,
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={'sub': settings.VAPID_SUBJECT},
            timeout=settings.PUSH_TIMEOUT,
            ttl=86400,
        )
        return 'ok'
    except WebPushException as exc:
        response = getattr(exc, 'response', None)
        status = getattr(response, 'status_code', None)
        if detail is not None:
            body = ''
            try:
                body = (response.text or '')[:120] if response is not None else ''
            except Exception:  # noqa: BLE001
                body = ''
            detail.append(f'{status or "?"} {body}'.strip())
        log.warning('push rejected: status=%s endpoint=%s', status, sub.endpoint[:60])
        return 'gone' if status in (404, 410) else 'error'
    except Exception as exc:  # noqa: BLE001
        if detail is not None:
            detail.append(f'{type(exc).__name__}: {str(exc)[:120]}')
        log.exception('push send failed')
        return 'error'


def send_push_for_notification(note):
    result = {'enabled': push_enabled(), 'sent': 0, 'failed': 0, 'removed': 0}
    if not result['enabled']:
        return result
    try:
        subs = list(PushSubscription.objects.filter(user_id__in=recipient_user_ids(note))[:settings.PUSH_MAX_PER_SEND])
        title = f'تنبيه · {note.activity.name}' if note.activity_id else 'تنبيه جديد من الخدمة'
        payload = json.dumps({'title': title, 'body': note.message[:160], 'url': '/app/#notes', 'tag': f'note-{note.pk}'}, ensure_ascii=False)
        gone = []
        for sub in subs:
            outcome = _send_one(sub, payload)
            if outcome == 'ok':
                result['sent'] += 1
            else:
                result['failed'] += 1
                if outcome == 'gone':
                    gone.append(sub.pk)
        if gone:
            PushSubscription.objects.filter(pk__in=gone).delete()
            result['removed'] = len(gone)
    except Exception:  # noqa: BLE001
        log.exception('push batch failed')
    return result


def send_push_to_users(user_ids, title, body, url='/app/', tag='church'):
    """إشعار لمستخدمين محددين (مهام، تنبيهات غياب...). أي فشل بيتتجاهل."""
    result = {'enabled': push_enabled(), 'sent': 0, 'failed': 0, 'removed': 0}
    if not result['enabled'] or not user_ids:
        return result
    try:
        subs = list(PushSubscription.objects.filter(user_id__in=list(user_ids))[:settings.PUSH_MAX_PER_SEND])
        payload = json.dumps({'title': title, 'body': str(body)[:160], 'url': url, 'tag': tag}, ensure_ascii=False)
        gone = []
        for sub in subs:
            outcome = _send_one(sub, payload)
            if outcome == 'ok':
                result['sent'] += 1
            else:
                result['failed'] += 1
                if outcome == 'gone':
                    gone.append(sub.pk)
        if gone:
            PushSubscription.objects.filter(pk__in=gone).delete()
            result['removed'] = len(gone)
    except Exception:  # noqa: BLE001
        log.exception('push to users failed')
    return result


def notify_khadem_streaks(stage):
    """بيبعت لأمين المرحلة وأبونا لو في خدام غابوا مرتين متتاليتين."""
    try:
        from . import reports
        flagged = reports.khadem_streaks(stage)
        if not flagged:
            return flagged
        ids = set(Khadem.objects.filter(is_active=True, role=ROLE_AMIN, stage=stage).values_list('user_id', flat=True))
        ids |= set(Khadem.objects.filter(is_active=True, role=ROLE_ADMIN).values_list('user_id', flat=True))
        send_push_to_users(ids, f'غياب خدام - {stage.name}', 'غابوا مرتين متتاليتين: ' + '، '.join(r['name'] for r in flagged[:5]), '/app/#kat', tag=f'kabs-{stage.id}')
        return flagged
    except Exception:  # noqa: BLE001
        log.exception('khadem streak notify failed')
        return []


def send_test_push(user):
    """إشعار تجريبي لأجهزة المستخدم نفسه، وبيرجّع تفاصيل كل جهاز (عشان نعرف المشكلة فين بالظبط)."""
    status = push_status()
    result = {'status': status, 'sent': 0, 'failed': 0, 'removed': 0, 'devices': 0, 'errors': []}
    if status != 'ok':
        return result
    subs = list(PushSubscription.objects.filter(user=user)[:settings.PUSH_MAX_PER_SEND])
    result['devices'] = len(subs)
    payload = json.dumps({'title': 'تجربة الإشعارات ✅', 'body': 'لو وصلتك الرسالة دي يبقى الإشعارات شغالة على الجهاز ده.', 'url': '/app/', 'tag': 'push-test'}, ensure_ascii=False)
    gone = []
    for sub in subs:
        detail = []
        outcome = _send_one(sub, payload, detail)
        if outcome == 'ok':
            result['sent'] += 1
        else:
            result['failed'] += 1
            result['errors'] += detail
            if outcome == 'gone':
                gone.append(sub.pk)
    if gone:
        PushSubscription.objects.filter(pk__in=gone).delete()
        result['removed'] = len(gone)
    return result
