from django.contrib.auth import views as auth_views
from django.urls import path

from . import pwa, views

urlpatterns = [
    # بوابة استعلام الأهالي
    path('', views.makhdoum_report_by_code, name='makhdoum_report'),

    # دخول و خروج الإدارة
    path('accounts/login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('accounts/logout/', auth_views.LogoutView.as_view(), name='logout'),

    # لوحة التحكم (أبونا / الإدارة العليا)
    path('dashboard/', views.main_dashboard, name='main_dashboard'),
    path('dashboard/migrate/', views.bulk_migrate_stage, name='bulk_migrate_stage'),
    path('dashboard/notify/', views.post_notification, name='post_notification'),
    path('dashboard/cards/', views.cards_page, name='cards_page'),
    path('dashboard/backup/', views.backup_download, name='backup_download'),

    # تطبيق الموبايل (PWA)
    path('app/', pwa.index, name='pwa_index'),
    path('app/sw.js', pwa.service_worker, name='pwa_sw'),
    path('app/icons/<str:name>', pwa.icon, name='pwa_icon'),
    path('app/<str:name>', pwa.asset, name='pwa_asset'),
]
