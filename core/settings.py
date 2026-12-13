"""
إعدادات المشروع.
كل الأسرار (SECRET_KEY وغيرها) بتتقرأ من ملف .env جنب manage.py، ومبتتكتبش هنا.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path):
    if not path.exists():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(BASE_DIR / '.env')


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


def env_list(name, default=''):
    return [x.strip() for x in os.environ.get(name, default).split(',') if x.strip()]


# ------------------------------------------------------------------ الأمان
DEBUG = env_bool('DJANGO_DEBUG', False)

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'dev-only-insecure-key'
    else:
        raise ImproperlyConfigured(
            'DJANGO_SECRET_KEY مش موجود. اعمل ملف .env جنب manage.py (شوف .env.example).'
        )

ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS', 'kerollos7.pythonanywhere.com,localhost,127.0.0.1')
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS', 'https://kerollos7.pythonanywhere.com')

if not DEBUG:
    # الكوكيز مبتتبعتش غير على HTTPS (فعّل Force HTTPS في تاب Web الأول)
    SESSION_COOKIE_SECURE = env_bool('DJANGO_SECURE_COOKIES', True)
    CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
    X_FRAME_OPTIONS = 'DENY'
    SECURE_REFERRER_POLICY = 'same-origin'

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14  # أسبوعين

# ------------------------------------------------------------------ التطبيقات
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'church_attendance',
    'service',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'core.middleware.ApiGZipMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'
WSGI_APPLICATION = 'core.wsgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'church_attendance' / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

# ------------------------------------------------------------------ قاعدة البيانات
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
        'OPTIONS': {'timeout': 20},
        'CONN_MAX_AGE': 60,   # بيعيد استخدام الاتصال بالداتابيز بدل ما يفتح واحد جديد في كل طلب
    }
}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# كاش على ملفات (مشترك بين عمليات السيرفر) - بيستخدم في حد المحاولات و الـ throttling
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': str(BASE_DIR / '.django_cache'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/dashboard/'
LOGOUT_REDIRECT_URL = '/accounts/login/'

# ------------------------------------------------------------------ اللغة و الملفات
LANGUAGE_CODE = 'ar'
TIME_ZONE = 'Africa/Cairo'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'static'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
DATA_UPLOAD_MAX_MEMORY_SIZE = 30 * 1024 * 1024  # صور التحضير

# ------------------------------------------------------------------ API
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ['rest_framework.authentication.TokenAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.ScopedRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ],
    'NUM_PROXIES': 1,   # خلف بروكسي الاستضافة: بنثق في آخر عنوان بس (عشان حد المحاولات ميتزوّرش)
    'DEFAULT_THROTTLE_RATES': {
        'login': '10/min',
        'public_request': '5/hour',
        'push_test': '20/hour',
        'client_error': '30/hour',
        'user': '3000/hour',
    },
}

# بتحدد مين يقدر يكلم الـ API من موقع تاني (سيبها فاضية لو التطبيق بيتفتح من نفس الدومين)
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = env_list('DJANGO_CORS_ORIGINS', '')

# ------------------------------------------------------------------ بوابة الأهالي
PORTAL_REQUIRE_PIN = env_bool('PORTAL_REQUIRE_PIN', False)   # True = مفيش دخول للمخدوم اللي ملوش رقم سري
PORTAL_MAX_FAILS_PER_CODE = 10
PORTAL_MAX_FAILS_PER_IP = 30
PORTAL_LOCK_SECONDS = 600

# ------------------------------------------------------------------ الإشعارات (Web Push) و الـ QR
# مفاتيح الإشعارات بتتولّد تلقائي (شوف church_attendance/vapid.py). تقدر تحطها في .env بنفسك لو عايز.
VAPID_PUBLIC_KEY = os.environ.get('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY = os.environ.get('VAPID_PRIVATE_KEY', '')
if not (VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
    # مفيش مفاتيح في .env؟ هنولّدها تلقائي ونحفظها في .vapid_keys.json (خدها نسخة احتياطية مع الداتابيز)
    from church_attendance.vapid import load_or_create  # noqa: E402
    VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY = load_or_create(BASE_DIR / '.vapid_keys.json')
VAPID_SUBJECT = os.environ.get('VAPID_SUBJECT', '')
PUSH_TIMEOUT = 4          # ثواني لكل جهاز
PUSH_MAX_PER_SEND = 100   # أقصى عدد أجهزة في التنبيه الواحد
# مسموح نبعت بس لخدمات الإشعارات المعروفة (حماية من أي رابط غريب)
PUSH_ALLOWED_HOSTS = ['googleapis.com', 'push.services.mozilla.com', 'push.apple.com', 'notify.windows.com', 'notify.live.net']
# الرابط اللي بيتكتب جوه كود QR (غيّره لو اشتريت دومين)
SITE_URL = os.environ.get('SITE_URL', 'https://kerollos7.pythonanywhere.com').rstrip('/')
# آبل بترفض إشعارات مرسلها example.com، فلو الإيميل لسه الافتراضي بنستخدم رابط الموقع
if not VAPID_SUBJECT or VAPID_SUBJECT.endswith('@example.com') or 'اكتب' in VAPID_SUBJECT:
    VAPID_SUBJECT = SITE_URL

# سجل الأخطاء: أي خطأ في السيرفر أو في التطبيق على الموبايل بيتسجل هنا، والسوبر أدمن بيشوفه من التطبيق (صفحة "سجل الأخطاء")
ERROR_LOG_PATH = BASE_DIR / 'logs' / 'errors.log'
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'plain': {'format': '%(asctime)s %(levelname)s %(name)s: %(message)s'}},
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
}
try:
    if 'test' not in __import__('sys').argv:
        ERROR_LOG_PATH.parent.mkdir(exist_ok=True)
        LOGGING['handlers']['errfile'] = {'class': 'logging.handlers.RotatingFileHandler', 'filename': str(ERROR_LOG_PATH),
                                          'maxBytes': 400_000, 'backupCount': 1, 'encoding': 'utf-8', 'formatter': 'plain', 'level': 'ERROR'}
        LOGGING['root']['handlers'].append('errfile')
except OSError:
    pass   # مفيش صلاحية كتابة: السجل بيفضل في error.log بتاع الاستضافة بس

# بيسرّع الاختبارات جداً (تشفير الباسورد التقيل مش مطلوب في الاختبار). مبيأثرش على الموقع الحقيقي.
import sys  # noqa: E402
if 'test' in sys.argv:
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
