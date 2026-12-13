"""تسجيل النشاط (مين عمل إيه). أي فشل هنا مبيوقفش العملية الأصلية."""
import logging

from .models import AuditLog

log = logging.getLogger(__name__)

ACTIONS = {
    'finance_add': 'تسجيل معاملة مالية',
    'finance_delete': 'حذف معاملة مالية',
    'lesson_review': 'مراجعة تحضير',
    'notification': 'إرسال تنبيه',
    'exam_create': 'إنشاء امتحان',
    'exam_scores': 'رصد درجات',
    'attendance_finalize': 'إنهاء كشف الحضور',
    'promotion': 'ترحيل مخدومين',
    'backup_download': 'تنزيل نسخة احتياطية',
}


def audit(user, action, summary, stage=None):
    try:
        authed = bool(user and getattr(user, 'is_authenticated', False))
        AuditLog.objects.create(
            user=user if authed else None,
            username=user.username if authed else '',
            action=action, summary=str(summary)[:300], stage=stage,
        )
    except Exception:  # noqa: BLE001
        log.exception('audit log failed')
