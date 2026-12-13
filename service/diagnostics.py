"""سجل الأخطاء: تقارير أخطاء التطبيق من الموبايل + عرض السجل للسوبر أدمن."""
import logging

from django.conf import settings
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from church_attendance.access import is_top_admin

from .permissions import IsActiveServant

log = logging.getLogger('church.client')
TAIL_BYTES = 60_000


class ClientErrorView(APIView):
    """التطبيق بيبلّغ هنا لما يحصل فيه خطأ جافاسكريبت (بدل ما نستنى المستخدم يصوّر الشاشة)."""
    permission_classes = [IsActiveServant]
    viewer_can_write = True
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'client_error'

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        clean = lambda v, n: ' '.join(str(v or '').split())[:n]  # noqa: E731
        log.error('[JS] user=%s page=%s msg=%s | %s', request.user.get_username(), clean(data.get('page'), 60),
                  clean(data.get('message'), 300), clean(data.get('stack'), 500))
        return Response({'status': 'logged'}, status=status.HTTP_201_CREATED)


class ErrorLogView(APIView):
    """آخر الأخطاء المسجلة (سوبر أدمن / أبونا بس)."""
    permission_classes = [IsActiveServant]

    def get(self, request):
        if not is_top_admin(request.user):
            return Response({'error': 'الصفحة دي لأبونا فقط.'}, status=status.HTTP_403_FORBIDDEN)
        path = settings.ERROR_LOG_PATH
        text, size = '', 0
        try:
            size = path.stat().st_size
            with open(path, 'rb') as fh:
                fh.seek(max(0, size - TAIL_BYTES))
                text = fh.read().decode('utf-8', 'replace')
        except OSError:
            pass
        if size > TAIL_BYTES:
            text = text.split('\n', 1)[-1]   # أول سطر غالباً مقطوع
        return Response({'text': text, 'size': size})

    def delete(self, request):
        if not is_top_admin(request.user):
            return Response({'error': 'الصفحة دي لأبونا فقط.'}, status=status.HTTP_403_FORBIDDEN)
        try:
            open(settings.ERROR_LOG_PATH, 'w').close()
        except OSError:
            pass
        return Response({'status': 'cleared'})
