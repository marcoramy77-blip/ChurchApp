"""تجهيز بيانات كروت الـ QR (من غير ما نحتاج مكتبة segno هنا)."""
from django.conf import settings
from django.utils.safestring import mark_safe


def makhdoum_cards(people, qr_svg):
    """كروت المخدومين: الـ QR بيفتح صفحة الأهالي بكود المخدوم."""
    return [{
        'name': m.name, 'sub': m.stage.name, 'code': m.code, 'pin': m.portal_pin,
        'svg': mark_safe(qr_svg(f'{settings.SITE_URL}/?code={m.code}')),
    } for m in people]


def khadem_cards(people, qr_svg):
    """كروت الخدام: الـ QR فيه الكود بس."""
    return [{
        'name': k.full_name, 'sub': f"{k.get_role_display()} · {k.stage.name if k.stage_id else 'بدون مرحلة'}", 'code': k.code, 'pin': '',
        'svg': mark_safe(qr_svg(k.code)),
    } for k in people]
