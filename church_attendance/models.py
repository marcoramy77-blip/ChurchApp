import os
import re
import secrets
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.db.models import Q
from django.utils import timezone

# قيم الصلاحيات مخزنة في الداتابيز بالعربي (سيبناها زي ما هي عشان الداتا القديمة تفضل شغالة)
ROLE_KHADEM = 'خادم_فصل'
ROLE_AMIN = 'أمين_خدمة'
ROLE_ADMIN = 'أدمن_أبونا'


def prep_image_path(instance, filename):
    """اسم عشوائي لصور التحضير عشان محدش يقدر يخمّن الرابط."""
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        ext = '.jpg'
    return f"lesson_preps/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


MAX_CURRICULUM_MB = 60


def receipt_path(instance, filename):
    """صور فواتير الخزنة: اسم عشوائي."""
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        ext = '.jpg'
    return f"receipts/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{ext}"


def curriculum_path(instance, filename):
    """اسم عشوائي لملفات المنهج عشان محدش يقدر يخمّن الرابط."""
    return f"curriculum/{timezone.now():%Y/%m}/{uuid.uuid4().hex}.pdf"


class Stage(models.Model):
    name = models.CharField(max_length=100, verbose_name="اسم المرحلة")
    amin_service = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="managed_stages", verbose_name="أمين الخدمة للمرحلة")
    meeting_day = models.CharField(max_length=20, default="الجمعة", verbose_name="يوم الاجتماع الأسبوعي")

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "المرحلة"
        verbose_name_plural = "1. المراحل"


class Khadem(models.Model):
    ROLES = [(ROLE_KHADEM, 'خادم فصل'), (ROLE_AMIN, 'أمين خدمة'), (ROLE_ADMIN, 'أبونا / سوبر أدمن')]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="khadem_profile", verbose_name="حساب الدخول (اليوزر)")
    code = models.CharField(max_length=20, unique=True, verbose_name="كود الخادم")
    full_name = models.CharField(max_length=200, verbose_name="الاسم الرباعي")
    stage = models.ForeignKey(Stage, on_delete=models.SET_NULL, null=True, blank=True, related_name="khaddamin", verbose_name="المرحلة الأساسية")
    role = models.CharField(max_length=20, choices=ROLES, default=ROLE_KHADEM, verbose_name="الرتبة / الصلاحية")
    is_active = models.BooleanField(default=True, verbose_name="خادم نشط؟")

    @property
    def is_top_admin(self):
        return self.role == ROLE_ADMIN

    def __str__(self):
        return self.full_name

    class Meta:
        verbose_name = "الخادم"
        verbose_name_plural = "3. الخدام"


class Activity(models.Model):
    name = models.CharField(max_length=100, verbose_name="اسم النشاط")
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, related_name="activities", verbose_name="المرحلة التابع لها")
    # كان مربوط بـ User (حسابات دجانجو). دلوقتي مربوط بالخدام نفسهم.
    khaddamin = models.ManyToManyField(Khadem, blank=True, related_name="assigned_activities", verbose_name="الخدام المسؤولين عن النشاط")

    def __str__(self):
        return f"{self.name} - ({self.stage.name})"

    class Meta:
        verbose_name = "النشاط"
        verbose_name_plural = "2. الأنشطة"


GENDER_CHOICES = [('M', 'ولد'), ('F', 'بنت')]


def next_code(letter):
    """بيكمّل الكود من حرف الدفعة: آخر كود C44 يبقى الجديد C45."""
    letter = (letter or '').strip().upper()
    pattern = re.compile('^' + re.escape(letter) + r'(\d+)$')
    biggest = 0
    for code in Makhdoum.objects.filter(code__istartswith=letter).values_list('code', flat=True):
        found = pattern.match(code.upper())
        if found:
            biggest = max(biggest, int(found.group(1)))
    return f'{letter}{biggest + 1}'


class Makhdoum(models.Model):
    code = models.CharField(max_length=20, unique=True, blank=True, verbose_name="كود المخدوم", help_text="سيب الكود فاضي واكتب حرف الدفعة تحت، والكود هيتكمّل لوحده")
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, blank=True, default='', verbose_name="النوع")
    batch_letter = models.CharField(max_length=5, blank=True, verbose_name="حرف الترحيل")
    name = models.CharField(max_length=200, verbose_name="اسم المخدوم")
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="makhdoumin", verbose_name="المرحلة الحالية")
    khadem_responsible = models.ForeignKey(Khadem, on_delete=models.SET_NULL, null=True, blank=True, related_name="my_makhdoumin", verbose_name="الخادم المسئول")
    activities = models.ManyToManyField(Activity, blank=True, related_name="members", verbose_name="الأنشطة المشترك فيها")
    join_date = models.DateField(auto_now_add=True, verbose_name="تاريخ الانضمام")
    notes = models.TextField(blank=True, null=True, verbose_name="ملاحظات")
    portal_pin = models.CharField(max_length=10, blank=True, default='', verbose_name="الرقم السري لبوابة الأهالي")
    is_active = models.BooleanField(default=True, verbose_name="نشط؟")
    birth_date = models.DateField(null=True, blank=True, verbose_name="تاريخ الميلاد")
    parent_phone = models.CharField(
        max_length=20, blank=True, default='', verbose_name="رقم ولي الأمر",
        validators=[RegexValidator(r'^\+?[0-9\s-]{7,19}$', 'رقم التليفون غير صحيح (أرقام فقط).')],
    )

    @property
    def age(self):
        if not self.birth_date:
            return None
        today = timezone.localdate()
        return today.year - self.birth_date.year - ((today.month, today.day) < (self.birth_date.month, self.birth_date.day))

    def clean(self):
        if not self.code and not (self.batch_letter or '').strip():
            raise ValidationError('اكتب الكود، أو اكتب حرف الدفعة وسيب الكود فاضي عشان يتكمّل لوحده.')
        if self.birth_date and self.birth_date > timezone.localdate():
            raise ValidationError({'birth_date': 'تاريخ الميلاد في المستقبل.'})

    def save(self, *args, **kwargs):
        if not self.code:
            self.batch_letter = (self.batch_letter or '').strip().upper()
            with transaction.atomic():
                self.code = next_code(self.batch_letter)
        if self.code and not self.batch_letter:
            self.batch_letter = ''.join([c for c in self.code if c.isalpha()]).upper()
        super().save(*args, **kwargs)

    def generate_pin(self, length=4):
        self.portal_pin = ''.join(secrets.choice('0123456789') for _ in range(length))
        return self.portal_pin

    def __str__(self):
        return f"{self.name} ({self.code})"

    class Meta:
        verbose_name = "المخدوم"
        verbose_name_plural = "4. المخدومين"


class Attendance(models.Model):
    STATUS_CHOICES = [('حضور', 'حضور'), ('غياب', 'غياب')]
    makhdoum = models.ForeignKey(Makhdoum, on_delete=models.CASCADE, related_name="attendance_records", verbose_name="المخدوم")
    date = models.DateField(verbose_name="تاريخ اليوم")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, verbose_name="الحالة")
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, null=True, blank=True, verbose_name="النشاط (فاضي = مدارس الأحد)")

    def __str__(self):
        return f"{self.makhdoum.name} - {self.date} - {self.status}"

    class Meta:
        # unique_together القديمة كانت بتسمح بتكرار حضور مدارس الأحد (لأن activity فاضي) - ده الحل
        constraints = [
            models.UniqueConstraint(fields=['makhdoum', 'date', 'activity'], condition=Q(activity__isnull=False), name='uniq_attendance_activity'),
            models.UniqueConstraint(fields=['makhdoum', 'date'], condition=Q(activity__isnull=True), name='uniq_attendance_school'),
        ]
        verbose_name = "حضور المخدومين"
        verbose_name_plural = "5. كشوف الحضور"


class KhademAttendance(models.Model):
    khadem = models.ForeignKey(Khadem, on_delete=models.CASCADE, related_name="my_attendance", verbose_name="الخادم")
    date = models.DateField(verbose_name="التاريخ")
    is_present = models.BooleanField(default=True, verbose_name="حضر؟")
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, null=True, blank=True, verbose_name="النشاط (فاضي = مدارس الأحد)")

    def __str__(self):
        return f"{self.khadem.full_name} - {self.date}"

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['khadem', 'date', 'activity'], condition=Q(activity__isnull=False), name='uniq_khadem_att_activity'),
            models.UniqueConstraint(fields=['khadem', 'date'], condition=Q(activity__isnull=True), name='uniq_khadem_att_school'),
        ]
        verbose_name = "حضور الخدام"
        verbose_name_plural = "6. حضور الخدام"


class EftikadRecord(models.Model):
    TYPES = [('مكالمة', 'مكالمة تليفونية'), ('زيارة', 'زيارة منزلية'), ('سوشيال', 'شات / نت')]
    makhdoum = models.ForeignKey(Makhdoum, on_delete=models.CASCADE, related_name="eftikad_history")
    khadem = models.ForeignKey(Khadem, on_delete=models.CASCADE)
    week_start_date = models.DateField(verbose_name="بداية الأسبوع")
    is_done = models.BooleanField(default=False, verbose_name="تم الافتقاد؟")
    eftikad_type = models.CharField(max_length=20, choices=TYPES, blank=True, null=True)
    date_done = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.makhdoum.name} - أسبوع {self.week_start_date}"

    class Meta:
        unique_together = ('makhdoum', 'week_start_date')
        verbose_name = "سجل الافتقاد"
        verbose_name_plural = "7. الافتقاد الأسبوعي"


class LessonPrep(models.Model):
    STATUS = [
        ('submitted', 'مرفوع - في انتظار المراجعة'),
        ('approved', 'معتمد'),
        ('needs_revision', 'يحتاج تعديل'),
    ]
    khadem = models.ForeignKey(Khadem, on_delete=models.CASCADE, related_name="preps")
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE)
    title = models.CharField(max_length=200, verbose_name="عنوان الدرس")
    content = models.TextField(blank=True, null=True, verbose_name="نص أو محتوى التحضير")
    prep_date = models.DateField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS, default='submitted', verbose_name="حالة المراجعة")
    plan = models.ForeignKey('LessonPlan', on_delete=models.SET_NULL, null=True, blank=True, related_name='preps', verbose_name="درس الأسبوع")
    review_note = models.TextField(blank=True, default='', verbose_name="ملاحظات المراجع")
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_preps", verbose_name="راجعه")
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name="وقت المراجعة")

    @classmethod
    def purge_reviewed(cls, khadem, keep=None):
        """لما الخادم يرفع تحضير جديد: بنمسح تحضيراته القديمة اللي اتراجعت (معتمد / يحتاج تعديل)
        عشان المساحة. اللي لسه مستني مراجعة بيفضل. بيرجّع عدد اللي اتمسح."""
        qs = cls.objects.filter(khadem=khadem).exclude(status='submitted')
        if keep is not None:
            qs = qs.exclude(pk=keep.pk)
        count = qs.count()
        qs.delete()  # مسح الصور من القرص بيتم بالـ signal تحت
        return count

    def __str__(self):
        return f"{self.title} - {self.khadem.full_name}"

    class Meta:
        verbose_name = "تحضير درس"
        verbose_name_plural = "8. تحضيرات الدروس"


class LessonPrepImage(models.Model):
    lesson_prep = models.ForeignKey(LessonPrep, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to=prep_image_path, verbose_name="صورة التحضير")

    class Meta:
        verbose_name = "صورة تحضير"
        verbose_name_plural = "صور التحضيرات"


class FinancialRecord(models.Model):
    TYPES = [('إيراد', 'إيراد / عطا دخل للمرحلة'), ('مصروف', 'مصروف / أنشطة ورحلات')]
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, related_name="finances", verbose_name="المرحلة")
    record_type = models.CharField(max_length=10, choices=TYPES, verbose_name="النوع")
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))], verbose_name="المبلغ")
    description = models.CharField(max_length=255, verbose_name="البيان")
    date = models.DateField(auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="سجّله")
    client_uuid = models.UUIDField(null=True, blank=True, unique=True, verbose_name="معرّف المزامنة")  # يمنع تكرار السجل لو الموبايل بعت مرتين
    receipt = models.ImageField(upload_to=receipt_path, null=True, blank=True, verbose_name="صورة الفاتورة / الإيصال")
    created_at = models.DateTimeField(default=timezone.now, editable=False, verbose_name="وقت التسجيل")

    def __str__(self):
        return f"{self.record_type} {self.amount} - {self.stage.name}"

    class Meta:
        verbose_name = "معاملة مالية"
        verbose_name_plural = "9. حسابات الخزنة"


class Exam(models.Model):
    title = models.CharField(max_length=150, verbose_name="اسم الامتحان")
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, verbose_name="المرحلة")
    max_score = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal('100'), validators=[MinValueValidator(Decimal('0.01'))], verbose_name="الدرجة النهائية")
    pass_score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True, verbose_name="درجة الصعود (اختياري)")

    def clean(self):
        if self.pass_score is not None and self.max_score is not None and self.pass_score > self.max_score:
            raise ValidationError({'pass_score': 'درجة الصعود أكبر من الدرجة النهائية.'})

    def __str__(self):
        return f"{self.title} ({self.stage.name})"

    class Meta:
        verbose_name = "امتحان"
        verbose_name_plural = "10. الامتحانات"


class ExamResult(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="results", verbose_name="الامتحان")
    makhdoum = models.ForeignKey(Makhdoum, on_delete=models.CASCADE, related_name="exam_scores", verbose_name="المخدوم")
    score = models.DecimalField(max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal('0'))], verbose_name="الدرجة")

    def clean(self):
        if self.exam_id and self.score is not None and (self.score < 0 or self.score > self.exam.max_score):
            raise ValidationError({'score': f'الدرجة لازم تكون بين 0 و {float(self.exam.max_score):g}.'})

    @property
    def passed(self):
        """صاعد: لو الامتحان ليه درجة صعود والمخدوم جاب نفسها أو أكتر."""
        return self.exam.pass_score is not None and self.score >= self.exam.pass_score

    @property
    def is_low(self):
        """أقل من نص الدرجة النهائية (بيتعرض بالأحمر)."""
        return self.score < self.exam.max_score / 2

    def __str__(self):
        return f"{self.makhdoum.name}: {self.score}"

    class Meta:
        unique_together = ('exam', 'makhdoum')
        verbose_name = "درجة مخدوم"
        verbose_name_plural = "11. رصد الدرجات"


class Notification(models.Model):
    # stage فاضية = تنبيه لكل المراحل (أبونا)
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, null=True, blank=True, related_name="notifications", verbose_name="المرحلة (فاضي = الكل)")
    sender = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name="المرسل")
    message = models.TextField(verbose_name="نص التنبيه")
    created_at = models.DateTimeField(auto_now_add=True)
    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, null=True, blank=True, verbose_name="النشاط (اختياري)")

    def __str__(self):
        return self.message[:40]

    class Meta:
        verbose_name = "تنبيه"
        verbose_name_plural = "12. التنبيهات"


class UserRequest(models.Model):
    sender_name = models.CharField(max_length=150, verbose_name="اسم الراسل")
    message = models.TextField(verbose_name="نص الطلب")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الطلب")
    is_resolved = models.BooleanField(default=False, verbose_name="تم التعامل معه؟")

    def __str__(self):
        return f"{self.sender_name}: {self.message[:30]}"

    class Meta:
        verbose_name = "طلب / استفسار"
        verbose_name_plural = "13. صندوق الطلبات"


class PromotionLog(models.Model):
    """سجل كل عملية ترحيل، فيه لقطة بالحالة قبل الترحيل عشان نقدر نرجّعها."""
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="وقت الترحيل")
    performed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="اللي عمل الترحيل")
    batch_letter = models.CharField(max_length=5, verbose_name="حرف الكود")
    target_stage = models.ForeignKey(Stage, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="المرحلة الجديدة (الأولاد / الكل)")
    girls_stage = models.ForeignKey(Stage, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="المرحلة الجديدة للبنات (لو اتقسموا)")
    cleared_activities = models.BooleanField(default=True, verbose_name="اتصفّرت الأنشطة؟")
    snapshot = models.JSONField(default=list, verbose_name="الحالة قبل الترحيل")
    is_undone = models.BooleanField(default=False, verbose_name="اتراجع عنه؟")
    undone_at = models.DateTimeField(null=True, blank=True)

    @property
    def moved_count(self):
        return len(self.snapshot)

    def undo(self):
        """يرجّع كل مخدوم لمرحلته و أنشطته قبل الترحيل. بيرجّع عدد اللي اتصلحوا."""
        if self.is_undone:
            return 0
        restored = 0
        with transaction.atomic():
            for item in self.snapshot:
                m = Makhdoum.objects.filter(pk=item['id']).first()
                if m is None or not Stage.objects.filter(pk=item['stage_id']).exists():
                    continue
                m.stage_id = item['stage_id']
                m.save(update_fields=['stage'])
                if self.cleared_activities:
                    m.activities.set(Activity.objects.filter(pk__in=item.get('activities', [])))
                restored += 1
            self.is_undone = True
            self.undone_at = timezone.now()
            self.save(update_fields=['is_undone', 'undone_at'])
        return restored

    def __str__(self):
        return f"ترحيل {self.batch_letter} ({self.created_at:%Y-%m-%d})"

    class Meta:
        verbose_name = "سجل ترحيل"
        verbose_name_plural = "14. سجل الترحيل"
        ordering = ['-created_at']


class PushSubscription(models.Model):
    """اشتراك جهاز في الإشعارات (Web Push). كل خادم ممكن يكون عنده أكتر من جهاز."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="push_subscriptions", verbose_name="المستخدم")
    endpoint = models.CharField(max_length=700, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    user_agent = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.endpoint[:40]}"

    class Meta:
        verbose_name = "اشتراك إشعارات"
        verbose_name_plural = "15. أجهزة الإشعارات"


class Curriculum(models.Model):
    """المنهج: كتاب (PDF) بيشرح منه الخدام. stage فاضية = لكل المراحل."""
    title = models.CharField(max_length=200, verbose_name="اسم الكتاب / المنهج")
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, null=True, blank=True, related_name="curricula", verbose_name="المرحلة (فاضي = كل المراحل)")
    description = models.TextField(blank=True, default='', verbose_name="وصف أو ملاحظات")
    file = models.FileField(upload_to=curriculum_path, validators=[FileExtensionValidator(['pdf'])], verbose_name="ملف PDF")
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="رفعه")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الرفع")
    is_active = models.BooleanField(default=True, verbose_name="ظاهر للخدام؟")

    def clean(self):
        try:
            size = self.file.size if self.file else 0
        except OSError:
            size = 0
        if size > MAX_CURRICULUM_MB * 1024 * 1024:
            raise ValidationError({'file': f'حجم الملف أكبر من {MAX_CURRICULUM_MB} ميجا. صغّره الأول (مساحة الاستضافة محدودة).'})

    @property
    def size_mb(self):
        try:
            return round(self.file.size / (1024 * 1024), 1)
        except (OSError, ValueError):
            return None

    def __str__(self):
        return self.title

    class Meta:
        verbose_name = "منهج"
        verbose_name_plural = "16. المنهج"
        ordering = ['stage__name', 'title']


class AuditLog(models.Model):
    """سجل نشاط: مين عمل إيه ومتى (من التطبيق و لوحة التحكم)."""
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="المستخدم")
    username = models.CharField(max_length=150, blank=True, default='', verbose_name="اسم المستخدم")
    action = models.CharField(max_length=40, verbose_name="العملية")
    summary = models.CharField(max_length=300, verbose_name="التفاصيل")
    stage = models.ForeignKey(Stage, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="المرحلة")
    created_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="الوقت")

    def __str__(self):
        return f"{self.username}: {self.action}"

    class Meta:
        verbose_name = "سجل نشاط"
        verbose_name_plural = "17. سجل النشاط"
        ordering = ['-created_at']


class Trip(models.Model):
    """رحلة: أمين الخدمة أو أبونا بيسميها و يحدد سعرها و الفرق و مين طالع."""
    name = models.CharField(max_length=150, verbose_name="اسم الرحلة")
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, related_name="trips", verbose_name="المرحلة")
    trip_date = models.DateField(null=True, blank=True, verbose_name="تاريخ الرحلة")
    price = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0'), validators=[MinValueValidator(Decimal('0'))], verbose_name="سعر الرحلة للفرد")
    notes = models.TextField(blank=True, default='', verbose_name="ملاحظات")
    is_active = models.BooleanField(default=True, verbose_name="ظاهرة للخدام؟")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="أنشأها")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.name} ({self.stage.name})"

    class Meta:
        verbose_name = "رحلة"
        verbose_name_plural = "18. الرحلات"
        ordering = ['-trip_date', '-id']


class TripTeam(models.Model):
    """فريق خدام (اتنين مثلاً) مسؤولين عن مجموعة مخدومين في الرحلة."""
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="teams", verbose_name="الرحلة")
    name = models.CharField(max_length=60, verbose_name="اسم الفريق")

    def __str__(self):
        return f"{self.trip.name} - {self.name}"

    class Meta:
        verbose_name = "فريق رحلة"
        verbose_name_plural = "فرق الرحلات"
        ordering = ['id']


class TripKhadem(models.Model):
    """خادم طالع الرحلة و فريقه."""
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="going_khadem", verbose_name="الرحلة")
    khadem = models.ForeignKey(Khadem, on_delete=models.CASCADE, related_name="trips_going", verbose_name="الخادم")
    team = models.ForeignKey(TripTeam, on_delete=models.SET_NULL, null=True, blank=True, related_name="members", verbose_name="الفريق")
    boarded_go = models.BooleanField(default=False, verbose_name="ركب (ذهاب)")
    boarded_back = models.BooleanField(default=False, verbose_name="ركب (عودة)")

    def __str__(self):
        return f"{self.trip.name}: {self.khadem.full_name}"

    class Meta:
        unique_together = ('trip', 'khadem')
        verbose_name = "خادم في رحلة"
        verbose_name_plural = "خدام الرحلات"


class TripBooking(models.Model):
    """حجز مخدوم في الرحلة (بيتعمل لما يدفع أو أمين الخدمة يضيفه). اللي طالعين هم المحجوزين."""
    STATUS = [('booked', 'محجوز'), ('cancelled', 'ملغي')]
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="bookings", verbose_name="الرحلة")
    makhdoum = models.ForeignKey(Makhdoum, on_delete=models.CASCADE, related_name="trip_bookings", verbose_name="المخدوم")
    team = models.ForeignKey(TripTeam, on_delete=models.SET_NULL, null=True, blank=True, related_name="kids", verbose_name="الفريق")
    status = models.CharField(max_length=10, choices=STATUS, default='booked', verbose_name="الحالة")
    custom_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, verbose_name="سعر خاص (اختياري)")
    boarded_go = models.BooleanField(default=False, verbose_name="ركب (ذهاب)")
    boarded_back = models.BooleanField(default=False, verbose_name="ركب (عودة)")
    cancel_reason = models.CharField(max_length=200, blank=True, default='', verbose_name="سبب الإلغاء")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    @property
    def price(self):
        return self.custom_price if self.custom_price is not None else self.trip.price

    def __str__(self):
        return f"{self.trip.name}: {self.makhdoum.name}"

    class Meta:
        unique_together = ('trip', 'makhdoum')
        verbose_name = "حجز في رحلة"
        verbose_name_plural = "حجوزات الرحلات"


class TripPayment(models.Model):
    """دفعة اتسلّمت لخادم (موجبة) أو مبلغ اترد (سالبة)."""
    booking = models.ForeignKey(TripBooking, on_delete=models.CASCADE, related_name="payments", verbose_name="الحجز")
    amount = models.DecimalField(max_digits=9, decimal_places=2, verbose_name="المبلغ (سالب = مبلغ اترد)")
    received_by = models.ForeignKey(Khadem, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_payments", verbose_name="استلمها")
    note = models.CharField(max_length=200, blank=True, default='', verbose_name="ملاحظة")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.booking}: {self.amount}"

    class Meta:
        verbose_name = "دفعة رحلة"
        verbose_name_plural = "دفعات الرحلات"
        ordering = ['id']


class TripHandover(models.Model):
    """خادم سلّم فلوس الرحلة لأمين الخدمة (بيقلل عهدته)."""
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="handovers", verbose_name="الرحلة")
    khadem = models.ForeignKey(Khadem, on_delete=models.CASCADE, related_name="trip_handovers", verbose_name="الخادم اللي سلّم")
    amount = models.DecimalField(max_digits=9, decimal_places=2, verbose_name="المبلغ")
    received_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="استلمها")
    note = models.CharField(max_length=200, blank=True, default='', verbose_name="ملاحظة")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.khadem.full_name}: {self.amount}"

    class Meta:
        verbose_name = "تسليم فلوس رحلة"
        verbose_name_plural = "تسليمات فلوس الرحلات"
        ordering = ['id']


class MakhdoumNote(models.Model):
    """ملاحظات الخدام الخاصة عن المخدوم (مبتظهرش للأهالي)."""
    makhdoum = models.ForeignKey(Makhdoum, on_delete=models.CASCADE, related_name="private_notes", verbose_name="المخدوم")
    author = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="كتبها")
    author_name = models.CharField(max_length=150, blank=True, default='')
    text = models.TextField(max_length=1000, verbose_name="الملاحظة")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.makhdoum.name}: {self.text[:30]}"

    class Meta:
        verbose_name = "ملاحظة عن مخدوم"
        verbose_name_plural = "ملاحظات المخدومين"
        ordering = ['-created_at']


class LessonPlan(models.Model):
    """خطة المنهج: درس كل أسبوع لكل مرحلة."""
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, related_name="plans", verbose_name="المرحلة")
    week_start = models.DateField(verbose_name="بداية الأسبوع (السبت)")
    title = models.CharField(max_length=200, verbose_name="درس الأسبوع")
    details = models.TextField(blank=True, default='', verbose_name="تفاصيل (صفحات، ملاحظات)")
    curriculum = models.ForeignKey(Curriculum, on_delete=models.SET_NULL, null=True, blank=True, related_name="plans", verbose_name="من كتاب")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.stage.name} - {self.week_start}: {self.title}"

    class Meta:
        unique_together = ('stage', 'week_start')
        verbose_name = "خطة درس"
        verbose_name_plural = "19. خطة المنهج"
        ordering = ['-week_start']


class Task(models.Model):
    """مهمة من أمين الخدمة/أبونا لخدام (تجهيز هدايا، حجز أتوبيس...)."""
    title = models.CharField(max_length=200, verbose_name="المهمة")
    details = models.TextField(blank=True, default='', verbose_name="تفاصيل")
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, related_name="tasks", verbose_name="المرحلة")
    due_date = models.DateField(null=True, blank=True, verbose_name="الموعد")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return self.title

    class Meta:
        verbose_name = "مهمة"
        verbose_name_plural = "20. المهام"
        ordering = ['-created_at']


class TaskAssignment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="assignments")
    khadem = models.ForeignKey(Khadem, on_delete=models.CASCADE, related_name="tasks")
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('task', 'khadem')


# ------------------------------------------------------------------ مسح الملفات من القرص مع مسح السجل (توفير مساحة)
def _drop_file(field_file):
    try:
        if field_file:
            field_file.delete(save=False)
    except Exception:  # noqa: BLE001
        pass


@receiver(post_delete, sender=LessonPrepImage)
def _delete_prep_image_file(sender, instance, **kwargs):
    _drop_file(instance.image)


@receiver(post_delete, sender=FinancialRecord)
def _delete_receipt_file(sender, instance, **kwargs):
    _drop_file(instance.receipt)


@receiver(post_delete, sender=Curriculum)
def _delete_curriculum_file(sender, instance, **kwargs):
    _drop_file(instance.file)
