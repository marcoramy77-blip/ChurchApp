# الدفعة 4: المنهج + كروت QR من الويب + أعياد الميلاد لأمين الخدمة + إصلاح الصور

## 1) الصور/الملفات مش بتفتح (Not Found على /media/...)
السبب: الـ Static mapping بتاع `/media/` مش متضاف في PythonAnywhere. حلّين (اعمل الأول وده كفاية):
- **تاب Web ← Static files ← أضف سطر:** URL = `/media/` و Directory = `/home/kerollos7/ChurchApp-main/media` ← **Reload**.
- و الدفعة دي فيها كمان **حل احتياطي في الكود**: لو الـ mapping مش موجود الروابط بتشتغل برضه (أبطأ شوية).
اتأكد إن الملفات موجودة: `ls -R ~/ChurchApp-main/media | head`

## 2) أعياد الميلاد
- في التطبيق بتظهر **لأمين الخدمة وأبونا بس** (الخادم العادي مبيشوفهاش، والسيرفر بيرفض لو حاول).
- تاريخ الميلاد نفسه مبيتبعتش لتطبيق الخادم العادي. رقم ولي الأمر متاح للخادم بزرار اتصال في الافتقاد.
- مكانها للأمين: الرئيسية ← 🎂 أعياد الميلاد (و عليها شريط في الرئيسية).

## 3) المنهج 📚
- **الرفع:** الأدمن ← **16. المنهج ← أضف**: اسم الكتاب، المرحلة (أو سيبها فاضية = كل المراحل)، ملف PDF (حد أقصى 60 ميجا). **خلّي بالك:** مساحة الحساب المجاني 512 ميجا والمستخدم دلوقتي حوالي 140 ميجا.
- **للخدام:** تبويب 📚 **المنهج** في التطبيق: كتب مرحلته + كتب "كل المراحل"، بزرار **فتح**.
- لإخفاء كتاب من غير حذف: شيل علامة "ظاهر للخدام؟".

## 4) كروت QR
- **من الويب (أسهل):** `/dashboard/cards/` ← اختار المرحلة ← **كروت المخدومين** ← **🖨️ طباعة**. أمين الخدمة بيشوف مرحلته بس (يدخل الأول من `/accounts/login/`)، وأبونا بيشوف كل المراحل و **كروت الخدام** كمان. و في لوحة التحكم كارت فيه رابط الصفحة.
- **من الأدمن:** المخدومين (أو الخدام) ← حدد ← الإجراء **🖨️ طباعة كروت QR**.
- ولّد الأرقام السرية الأول (المخدومين ← الإجراء "توليد رقم سري") عشان تتطبع على الكارت.
- لو ظهرت رسالة "مكتبة segno مش متسطبة": `pip install segno` في الكونسول ثم Reload.

## التحديث
```bash
cd ~/ChurchApp-main && source venv/bin/activate
cp db.sqlite3 ~/db_before_phase4.sqlite3
mkdir -p ~/code_backup_before_phase4 && cp -r core church_attendance service ~/code_backup_before_phase4/
pip install segno pywebpush      # لو لسه ما اتسطبوش
cd ~/ChurchApp-test
unzip -o ~/ChurchApp-phase4.zip
python manage.py makemigrations   # هيعمل 0007 (المنهج)
python manage.py migrate
python manage.py test             # حوالي 90 اختبار، لازم OK
cp -r core service church_attendance requirements.txt ~/ChurchApp-main/
cd ~/ChurchApp-main && python manage.py migrate && python manage.py check
```
ثم **Reload**.
