# ترقية نظام الكنيسة – الدفعة الأولى (أمان + إصلاحات + API الموبايل)

**القاعدة الذهبية:** مفيش حاجة بتتعدل على السيرفر الأصلي قبل ما تتجرب على نسخة، وقبلها نسخة احتياطية.

## اللي اتصلح / اتضاف
| المشكلة | الحل |
|---|---|
| الخدام في النشاط بيتسجلوا بحسابات دجانجو (adminn…) | النشاط دلوقتي مربوط بـ **الخادم**، و في الأدمن صندوقين (المتاح/المختار) فيه سهم للإزالة |
| مش عارف تشيل حد ضفته بالغلط | الصندوقين دول + Ctrl+Click كان هو السبب (القايمة القديمة) |
| روابط `api/mobile/*` من غير حماية | اتشالت. بدلها API محمي بـ Token و بصلاحيات (خادم / أمين / أبونا) |
| أي حد يخمن كود مخدوم يشوف بياناته | رقم سري اختياري لكل مخدوم + قفل بعد 10 محاولات غلط + نفس رسالة الخطأ للكود الغلط و الرقم الغلط |
| الـ SECRET_KEY و DEBUG=True و CORS مفتوح | كله من ملف `.env`، و DEBUG مقفول افتراضيا |
| `LessonPrep.save` كان بيمسح التحضير القديم بصوره | اتشال. بقى فيه حالات: مرفوع / معتمد / يحتاج تعديل + ملاحظة المراجع |
| حضور مدارس الأحد ممكن يتكرر | قيود في الداتابيز تمنع التكرار |
| نسبة الحضور مضللة | بتتحسب على عدد أيام مدارس الأحد المسجلة للمرحلة |
| صفحة الأهالي مبتعرضش تفاصيل الحضور | اتضاف آخر أيام الحضور و حضور الأنشطة |
| الترحيل نهائي و مفيهوش تراجع | معاينة ← تأكيد ← سجل الترحيل، و في الأدمن إجراء **تراجع عن الترحيل** |
| `post_notification` كانت بتضرب 500 لو أبونا ملوش مرحلة | أبونا يقدر يبعت لكل المراحل |
| مفيش صفحة دخول للوحة | `/accounts/login/` |
| الخزنة بتتكرر لو الموبايل بعت مرتين | `client_uuid` لكل سجل |
| UserRequest و صور التحضير مش ظاهرين في الأدمن | اتسجلوا |

## الخطوات (على PythonAnywhere)

### 0) نسخة احتياطية (إجباري)
```bash
cd ~/ChurchApp-main
source venv/bin/activate
cp db.sqlite3 ~/db_backup_$(date +%F).sqlite3
python manage.py dumpdata --indent 2 > ~/backup_$(date +%F).json
mkdir -p ~/code_backup && cp -r core church_attendance service ~/code_backup/
```
نزّل `db_backup_...sqlite3` على جهازك كمان.

### 1) نسخة تجربة (مش هتلمس الأصلي)
```bash
rsync -a --exclude venv --exclude static --exclude media ~/ChurchApp-main/ ~/ChurchApp-test/
```
ارفع محتويات الـ zip فوق `~/ChurchApp-test` (مجلدات `core` و `church_attendance` و `service` + `requirements.txt`، و لا ترفع `manage.py` لو عندك).

اعمل ملف `.env` جوه `~/ChurchApp-test` (انسخ `.env.example`)، و ولّد مفتاح:
```bash
cd ~/ChurchApp-test
source ~/ChurchApp-main/venv/bin/activate
python -c "import secrets; print(secrets.token_urlsafe(60))"
```
حط الناتج في `DJANGO_SECRET_KEY` جوه `.env`.

### 2) جرّب
```bash
python manage.py check
python manage.py makemigrations     # لازم يعمل migration رقم 0004 (من غير ما يسألك)
python manage.py migrate            # على نسخة الداتا التجريبية بس
python manage.py test               # كل الاختبارات لازم تنجح
python manage.py shell -c "from church_attendance.models import *; print(Makhdoum.objects.count(), ExamResult.objects.count())"
```
المفروض الأرقام تفضل **285** و **216**. لو أي أمر فشل: ابعتلي الخطأ كامل و متكملش.

### 3) على السيرفر الأصلي
1. فعّل **Force HTTPS** من تاب Web.
2. في تاب Web أضف Static mapping: URL `/media/` ← Directory `/home/kerollos7/ChurchApp-main/media`.
3. انسخ الملفات الجديدة فوق `~/ChurchApp-main` (نفس المجلدات) **و** انسخ ملف `church_attendance/migrations/0004_*.py` اللي اتولد في مجلد التجربة.
4. اعمل `.env` جوه `~/ChurchApp-main` بمفتاح جديد (مش نفس مفتاح التجربة).
5. شغّل:
```bash
cd ~/ChurchApp-main && source venv/bin/activate
pip install -r requirements.txt
python manage.py check
python manage.py migrate
```
6. اضغط **Reload** في تاب Web، و جرّب: صفحة الأهالي، `/admin/`، `/dashboard/`.
7. اضغط "Run until 1 month from today" (لازم تعملها كل شهر).

### 4) لو حصل أي مشكلة (رجوع)
```bash
cd ~/ChurchApp-main
cp ~/db_backup_YYYY-MM-DD.sqlite3 db.sqlite3
cp -r ~/code_backup/* .
```
ثم Reload.

## بعد التشغيل
1. من الأدمن ← المخدومين: حدد الكل ← **توليد رقم سري** ← **تصدير كروت CSV** ← اطبع الكروت.
2. لما الكروت توصل للأهالي، غيّر `PORTAL_REQUIRE_PIN=1` في `.env` و Reload.
3. الأنشطة: الأدمن ← الأنشطة ← اختار الخدام من الصندوقين.
4. الترحيل: `/dashboard/` ← معاينة ← تأكيد. و التراجع من الأدمن ← سجل الترحيل.

## ملاحظات
- ملف `church_attendance/serializers.py` القديم بقى مش مستخدم. سيبه أو امسحه.
- المسارات `api/makhdomeen/` و `api/attendance/` و `api/eftikad/` و `api/lessons/` و `api/finances/` و `api/notifications/` و `api/requests/` و `api-token-auth/` فضلت بنفس الأسماء، بس سلوكها اتغير (صلاحيات + تحقق).
- الخزنة من الـ API بقت لأمين الخدمة و أبونا بس.
- حد المحاولات بيستخدم كاش على ملفات (`.django_cache`)، و ممكن تمسحه في أي وقت.
- الاختبارات اتكتبت من غير ما اقدر أشغّلها عندي (مفيش Django على الجهاز اللي بشتغل عليه)، فتشغيلها على نسخة التجربة هو الخطوة الأهم.

## مرجع سريع لـ API الموبايل (للمرحلة الجاية)
- `POST /api-token-auth/` {username, password} ← token + المرحلة + الأنشطة
- كل الطلبات بعدها بالهيدر `Authorization: Token <token>`
- `GET /api/me/` · `GET /api/makhdomeen/?activity_id=` · `GET/POST /api/attendance/`
  (بيقبل `{"records":[...]}` للمزامنة الجماعية أوفلاين) · `GET/POST /api/eftikad/`
- `GET/POST /api/lessons/` (multipart: title, content, images) · `POST /api/lessons/<id>/review/` {status, note}
- `GET/POST /api/finances/` · `GET/POST /api/notifications/` · `POST /api/requests/`
