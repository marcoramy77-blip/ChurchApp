from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve


def media_serve(request, path):
    return serve(request, path, document_root=settings.MEDIA_ROOT)


urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('church_attendance.urls')),
    path('', include('service.urls')),
    # ملفات الصور و الـ PDF: لو الـ Static mapping بتاع /media/ متظبط في PythonAnywhere
    # السيرفر بيقدمها مباشرة (أسرع)، ولو مش متظبط الروابط دي بتشتغل برضه.
    re_path(r'^media/(?P<path>.*)$', media_serve),
]
