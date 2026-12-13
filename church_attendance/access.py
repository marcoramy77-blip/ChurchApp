"""دوال مشتركة لمعرفة صلاحيات المستخدم (بتتستخدم في الويب و الـ API)."""
from django.core.exceptions import ObjectDoesNotExist

from .models import ROLE_ADMIN, ROLE_AMIN

VIEWER_GROUP = 'قراءة فقط'   # مجموعة دجانجو: الحساب فيها بيشوف زي أمين الخدمة بس مبيعدّلش حاجة


def get_khadem(user):
    if not getattr(user, 'is_authenticated', False):
        return None
    try:
        return user.khadem_profile
    except ObjectDoesNotExist:
        return None


def is_top_admin(user):
    """أبونا / سوبر أدمن (أو superuser في دجانجو)."""
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    k = get_khadem(user)
    return bool(k and k.is_active and k.role == ROLE_ADMIN)


def is_viewer(user):
    """حساب \"قراءة فقط\" (بيتحدد من لوحة الإدارة)."""
    if not getattr(user, 'is_authenticated', False) or user.is_superuser:
        return False
    if not hasattr(user, '_is_viewer'):
        user._is_viewer = user.groups.filter(name=VIEWER_GROUP).exists()
    return user._is_viewer


def is_amin_like(user, khadem=None):
    """أمين الخدمة، أو حساب قراءة فقط (بيشوف نفس اللي الأمين بيشوفه)."""
    khadem = khadem or get_khadem(user)
    return bool(khadem and (khadem.role == ROLE_AMIN or is_viewer(user)))
