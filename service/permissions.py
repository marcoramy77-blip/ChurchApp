from rest_framework.permissions import BasePermission

from rest_framework.permissions import SAFE_METHODS

from church_attendance.access import get_khadem, is_amin_like, is_top_admin, is_viewer
from church_attendance.models import ROLE_AMIN, Makhdoum


class IsActiveServant(BasePermission):
    """أي خادم نشط (أو superuser)."""
    message = 'الحساب غير مرتبط بخادم نشط.'

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_superuser:
            return True
        khadem = get_khadem(user)
        if not (khadem and khadem.is_active):
            return False
        if request.method not in SAFE_METHODS and is_viewer(user) and not getattr(view, 'viewer_can_write', False):
            self.message = 'حسابك للقراءة فقط: تقدر تشوف بس مش تعدّل.'
            return False
        return True


class IsAmin(IsActiveServant):
    """أمين خدمة أو أبونا فقط."""
    message = 'الصلاحية دي لأمين الخدمة و أبونا فقط.'

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if is_top_admin(request.user):
            return True
        return is_amin_like(request.user)


def makhdoumin_in_scope(user):
    """المخدومين اللي من حق المستخدم يشوفهم و ياخد غيابهم و يفتقدهم:
    أبونا = كل المراحل، أي خادم أو أمين = كل مخدومين مرحلته (من غير ما تحدد "الخادم المسئول")."""
    qs = Makhdoum.objects.filter(is_active=True)
    if is_top_admin(user):
        return qs
    khadem = get_khadem(user)
    return qs.filter(stage_id=khadem.stage_id) if khadem.stage_id else qs.none()


def can_manage_activity(user, activity):
    if is_top_admin(user):
        return True
    khadem = get_khadem(user)
    if is_amin_like(user, khadem):
        return khadem.stage_id == activity.stage_id
    return activity.khaddamin.filter(pk=khadem.pk).exists()


def can_see_birthdays(user):
    """أعياد الميلاد (تاريخ الميلاد) لأمين الخدمة و أبونا بس."""
    if is_top_admin(user):
        return True
    khadem = get_khadem(user)
    return bool(khadem and khadem.is_active and is_amin_like(user, khadem))
