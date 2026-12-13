import csv

from django import forms
from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.safestring import mark_safe
from django.utils import timezone
from django.utils.html import format_html

from .cards import khadem_cards, makhdoum_cards
from .models import (
    Activity, Attendance, AuditLog, Curriculum, EftikadRecord, LessonPlan, MakhdoumNote, Task, TaskAssignment, Trip, TripBooking,
    TripHandover, TripKhadem, TripPayment, TripTeam, Exam, ExamResult, FinancialRecord, Khadem,
    KhademAttendance, LessonPrep, LessonPrepImage, Makhdoum, Notification,
    PromotionLog, PushSubscription, Stage, UserRequest,
)


@admin.register(Stage)
class StageAdmin(admin.ModelAdmin):
    list_display = ('name', 'amin_service', 'meeting_day')


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ('name', 'stage', 'khaddamin_count')
    list_filter = ('stage',)
    search_fields = ('name',)
    # صندوقين (المتاح / المختار) و سهم للإزالة - بدل القايمة اللي كانت محتاجة Ctrl
    filter_horizontal = ('khaddamin',)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == 'khaddamin':
            kwargs['queryset'] = Khadem.objects.filter(is_active=True).order_by('full_name')
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    @admin.display(description='عدد الخدام')
    def khaddamin_count(self, obj):
        return obj.khaddamin.count()


class KhademAdminForm(forms.ModelForm):
    new_username = forms.CharField(
        required=False, label='اسم مستخدم جديد',
        help_text='لو الخادم معندوش حساب: اكتب اسم مستخدم و كلمة سر هنا و سيب خانة "حساب الدخول" فاضية.',
    )
    new_password = forms.CharField(required=False, label='كلمة السر', widget=forms.PasswordInput(render_value=False))

    class Meta:
        model = Khadem
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['user'].required = False

    def clean(self):
        data = super().clean()
        if data.get('user'):
            return data
        username = (data.get('new_username') or '').strip()
        password = data.get('new_password') or ''
        if not username or not password:
            raise ValidationError('اختار حساب موجود، أو اكتب اسم مستخدم و كلمة سر جديدين.')
        if User.objects.filter(username__iexact=username).exists():
            self.add_error('new_username', 'اسم المستخدم ده موجود قبل كده.')
        else:
            try:
                validate_password(password, User(username=username))
            except ValidationError as exc:
                self.add_error('new_password', exc)
        return data


@admin.register(Khadem)
class KhademAdmin(admin.ModelAdmin):
    form = KhademAdminForm
    list_display = ('code', 'full_name', 'stage', 'role', 'is_active')
    search_fields = ('code', 'full_name')
    list_filter = ('stage', 'role', 'is_active')
    autocomplete_fields = ('user',)
    list_select_related = ('stage',)

    actions = ['print_qr_cards', 'make_viewer', 'remove_viewer']

    @admin.action(description='👁️ تحويل لحساب قراءة فقط (يشوف زي الأمين من غير تعديل)')
    def make_viewer(self, request, queryset):
        from django.contrib.auth.models import Group
        from .access import VIEWER_GROUP
        from .models import ROLE_KHADEM
        group, _ = Group.objects.get_or_create(name=VIEWER_GROUP)
        done = 0
        for k in queryset.select_related('user'):
            if k.user_id and k.role == ROLE_KHADEM:
                k.user.groups.add(group)
                done += 1
        self.message_user(request, f'اتحوّل {done} حساب لقراءة فقط (الحسابات اللي رتبتها خادم فصل بس).')

    @admin.action(description='✏️ إلغاء وضع القراءة فقط')
    def remove_viewer(self, request, queryset):
        from django.contrib.auth.models import Group
        from .access import VIEWER_GROUP
        group = Group.objects.filter(name=VIEWER_GROUP).first()
        if group:
            for k in queryset.select_related('user'):
                if k.user_id:
                    k.user.groups.remove(group)
        self.message_user(request, 'اتلغى وضع القراءة فقط.')

    @admin.action(description='🖨️ طباعة كروت QR للخدام المحددين')
    def print_qr_cards(self, request, queryset):
        try:
            from .qr import qr_svg
        except ImportError:
            self.message_user(request, 'مكتبة segno مش متسطبة. شغّل: pip install segno', level='error')
            return None
        people = list(queryset.select_related('stage').order_by('stage__name', 'full_name')[:300])
        return render(request, 'qr_cards.html', {'cards': khadem_cards(people, qr_svg)})

    def save_model(self, request, obj, form, change):
        if not obj.user_id:
            obj.user = User.objects.create_user(
                username=form.cleaned_data['new_username'].strip(),
                password=form.cleaned_data['new_password'],
            )
        super().save_model(request, obj, form, change)


MONTHS_AR = ['يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو', 'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر']


class BirthMonthFilter(admin.SimpleListFilter):
    title = 'شهر الميلاد'
    parameter_name = 'birth_month'

    def lookups(self, request, model_admin):
        return [(str(i), name) for i, name in enumerate(MONTHS_AR, 1)]

    def queryset(self, request, queryset):
        value = self.value()
        return queryset.filter(birth_date__month=int(value)) if value and value.isdigit() else queryset


@admin.register(Makhdoum)
class MakhdoumAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'gender', 'stage', 'khadem_responsible', 'birth_date', 'parent_phone', 'batch_letter', 'has_pin', 'is_active')
    list_editable = ('khadem_responsible', 'gender')  # اختار الخادم المسئول مباشرة من القايمة
    search_fields = ('code', 'name', 'parent_phone')
    list_filter = ('stage', 'gender', 'khadem_responsible', BirthMonthFilter, 'batch_letter', 'is_active', 'activities')
    list_select_related = ('stage', 'khadem_responsible')
    list_per_page = 50
    filter_horizontal = ('activities',)
    actions = ['print_qr_cards', 'set_boys', 'set_girls', 'generate_pins', 'reset_pins', 'export_cards_csv', 'export_info_template', 'deactivate', 'activate']

    @admin.display(description='رقم سري؟', boolean=True)
    def has_pin(self, obj):
        return bool(obj.portal_pin)

    @admin.action(description='🖨️ طباعة كروت QR للمحددين (الاسم + الكود + QR)')
    def print_qr_cards(self, request, queryset):
        try:
            from .qr import qr_svg
        except ImportError:
            self.message_user(request, 'مكتبة segno مش متسطبة. شغّل: pip install segno', level='error')
            return None
        people = list(queryset.select_related('stage').order_by('stage__name', 'name')[:300])
        if queryset.count() > 300:
            self.message_user(request, 'اتطبع أول 300 بس. حدد مجموعة أصغر للباقي.', level='warning')
        return render(request, 'qr_cards.html', {'cards': makhdoum_cards(people, qr_svg)})

    @admin.action(description='تحديد النوع: ولد')
    def set_boys(self, request, queryset):
        self.message_user(request, f'تم تحديد {queryset.update(gender="M")} ولد.')

    @admin.action(description='تحديد النوع: بنت')
    def set_girls(self, request, queryset):
        self.message_user(request, f'تم تحديد {queryset.update(gender="F")} بنت.')

    @admin.action(description='توليد رقم سري للمحددين (اللي ملهومش رقم بس)')
    def generate_pins(self, request, queryset):
        n = 0
        for m in queryset.filter(portal_pin=''):
            m.generate_pin()
            m.save(update_fields=['portal_pin'])
            n += 1
        self.message_user(request, f'تم توليد {n} رقم سري.')

    @admin.action(description='إعادة توليد رقم سري جديد للمحددين')
    def reset_pins(self, request, queryset):
        n = 0
        for m in queryset:
            m.generate_pin()
            m.save(update_fields=['portal_pin'])
            n += 1
        self.message_user(request, f'تم تغيير الرقم السري لـ {n} مخدوم.')

    @admin.action(description='تصدير كروت المخدومين (كود + رقم سري + رابط) CSV للطباعة')
    def export_cards_csv(self, request, queryset):
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="makhdoumin_cards.csv"'
        response.write('\ufeff')  # عشان Excel يقرا العربي صح
        writer = csv.writer(response)
        writer.writerow(['الكود', 'الاسم', 'المرحلة', 'الرقم السري', 'الرابط'])
        base = request.build_absolute_uri('/')
        for m in queryset.select_related('stage'):
            writer.writerow([m.code, m.name, m.stage.name, m.portal_pin, f'{base}?code={m.code}'])
        return response

    @admin.action(description='تصدير قالب (كود + تاريخ الميلاد + رقم ولي الأمر) CSV لتعبئته ورفعه')
    def export_info_template(self, request, queryset):
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="makhdoumin_info.csv"'
        response.write('\ufeff')
        writer = csv.writer(response)
        writer.writerow(['الكود', 'الاسم', 'النوع', 'تاريخ الميلاد', 'رقم ولي الأمر'])
        for m in queryset.order_by('code'):
            writer.writerow([m.code, m.name, m.get_gender_display(), m.birth_date.isoformat() if m.birth_date else '', m.parent_phone])
        return response

    @admin.action(description='إيقاف المحددين (بدل الحذف)')
    def deactivate(self, request, queryset):
        self.message_user(request, f'تم إيقاف {queryset.update(is_active=False)} مخدوم.')

    @admin.action(description='تفعيل المحددين')
    def activate(self, request, queryset):
        self.message_user(request, f'تم تفعيل {queryset.update(is_active=True)} مخدوم.')


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('makhdoum', 'date', 'status', 'activity')
    list_filter = ('date', 'status', 'activity', 'makhdoum__stage')
    search_fields = ('makhdoum__name', 'makhdoum__code')
    autocomplete_fields = ('makhdoum',)
    date_hierarchy = 'date'
    list_select_related = ('makhdoum', 'activity')


@admin.register(KhademAttendance)
class KhademAttendanceAdmin(admin.ModelAdmin):
    list_display = ('khadem', 'date', 'activity', 'is_present')
    list_filter = ('date', 'is_present', 'activity')
    autocomplete_fields = ('khadem',)


@admin.register(EftikadRecord)
class EftikadRecordAdmin(admin.ModelAdmin):
    list_display = ('makhdoum', 'khadem', 'week_start_date', 'is_done', 'eftikad_type')
    list_filter = ('is_done', 'week_start_date', 'eftikad_type')
    autocomplete_fields = ('makhdoum', 'khadem')


class LessonPrepImageInline(admin.TabularInline):
    model = LessonPrepImage
    extra = 0
    fields = ('image', 'preview')
    readonly_fields = ('preview',)

    @admin.display(description='معاينة')
    def preview(self, obj):
        if obj.pk and obj.image:
            return format_html('<a href="{0}" target="_blank"><img src="{0}" style="max-height:140px;border-radius:6px"></a>', obj.image.url)
        return '-'


@admin.register(LessonPrep)
class LessonPrepAdmin(admin.ModelAdmin):
    list_display = ('title', 'khadem', 'stage', 'status', 'prep_date')
    list_filter = ('status', 'stage', 'prep_date')
    search_fields = ('title', 'khadem__full_name')
    readonly_fields = ('prep_date', 'reviewed_by', 'reviewed_at')
    inlines = [LessonPrepImageInline]
    actions = ['approve', 'needs_revision']
    list_select_related = ('khadem', 'stage')

    def save_model(self, request, obj, form, change):
        if change and {'status', 'review_note'} & set(form.changed_data):
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
        super().save_model(request, obj, form, change)

    def _set_status(self, request, queryset, status):
        n = queryset.update(status=status, reviewed_by=request.user, reviewed_at=timezone.now())
        self.message_user(request, f'تم تحديث {n} تحضير.')

    @admin.action(description='اعتماد التحضيرات المحددة')
    def approve(self, request, queryset):
        self._set_status(request, queryset, 'approved')

    @admin.action(description='رفض / طلب تعديل (اكتب الملاحظة جوه التحضير)')
    def needs_revision(self, request, queryset):
        self._set_status(request, queryset, 'needs_revision')


@admin.register(FinancialRecord)
class FinancialRecordAdmin(admin.ModelAdmin):
    list_display = ('stage', 'record_type', 'amount', 'description', 'date', 'created_by')
    list_filter = ('stage', 'record_type', 'date')
    search_fields = ('description',)
    readonly_fields = ('created_by', 'client_uuid')

    def save_model(self, request, obj, form, change):
        if not change and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ('title', 'stage', 'max_score', 'pass_score')
    list_filter = ('stage',)
    search_fields = ('title',)


@admin.register(ExamResult)
class ExamResultAdmin(admin.ModelAdmin):
    list_display = ('makhdoum', 'exam', 'score')
    list_filter = ('exam',)
    search_fields = ('makhdoum__name', 'makhdoum__code')
    autocomplete_fields = ('makhdoum',)
    list_select_related = ('makhdoum', 'exam')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('message', 'stage', 'sender', 'created_at')
    list_filter = ('stage',)


@admin.register(UserRequest)
class UserRequestAdmin(admin.ModelAdmin):
    list_display = ('sender_name', 'message', 'created_at', 'is_resolved')
    list_filter = ('is_resolved',)
    actions = ['mark_resolved']

    @admin.action(description='تم التعامل معه')
    def mark_resolved(self, request, queryset):
        self.message_user(request, f'تم تحديث {queryset.update(is_resolved=True)} طلب.')


@admin.register(PromotionLog)
class PromotionLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'batch_letter', 'target_stage', 'girls_stage', 'moved_count', 'performed_by', 'is_undone')
    list_filter = ('is_undone',)
    readonly_fields = ('created_at', 'performed_by', 'batch_letter', 'target_stage', 'girls_stage', 'cleared_activities', 'snapshot', 'is_undone', 'undone_at')
    actions = ['undo_promotion']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='↩️ تراجع عن الترحيل المحدد (يرجّع المراحل و الأنشطة)')
    def undo_promotion(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, 'التراجع للسوبر أدمن بس.', level='error')
            return
        total = sum(log.undo() for log in queryset.filter(is_undone=False))
        self.message_user(request, f'تم الرجوع بـ {total} مخدوم لحالتهم قبل الترحيل.')


@admin.register(Curriculum)
class CurriculumAdmin(admin.ModelAdmin):
    list_display = ('title', 'stage', 'size_mb', 'is_active', 'created_at')
    list_filter = ('stage', 'is_active')
    search_fields = ('title', 'description')
    readonly_fields = ('uploaded_by', 'created_at')

    def save_model(self, request, obj, form, change):
        if not change and not obj.uploaded_by_id:
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)


class TripTeamInline(admin.TabularInline):
    model = TripTeam
    extra = 0


class TripKhademInline(admin.TabularInline):
    model = TripKhadem
    extra = 0
    autocomplete_fields = ('khadem',)
    fields = ('khadem', 'team', 'boarded_go', 'boarded_back')


@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ('name', 'stage', 'trip_date', 'price', 'is_active', 'booked_count')
    list_filter = ('stage', 'is_active')
    search_fields = ('name',)
    inlines = [TripTeamInline, TripKhademInline]
    readonly_fields = ('created_by',)

    @admin.display(description='المحجوزين')
    def booked_count(self, obj):
        return obj.bookings.filter(status='booked').count()

    def save_model(self, request, obj, form, change):
        if not change and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


class TripPaymentInline(admin.TabularInline):
    model = TripPayment
    extra = 0
    autocomplete_fields = ('received_by',)
    fields = ('amount', 'received_by', 'note')


@admin.register(TripBooking)
class TripBookingAdmin(admin.ModelAdmin):
    list_display = ('makhdoum', 'trip', 'status', 'team', 'custom_price', 'boarded_go', 'boarded_back')
    list_filter = ('trip', 'status')
    search_fields = ('makhdoum__name', 'makhdoum__code')
    autocomplete_fields = ('makhdoum',)
    inlines = [TripPaymentInline]


@admin.register(TripHandover)
class TripHandoverAdmin(admin.ModelAdmin):
    list_display = ('trip', 'khadem', 'amount', 'received_by', 'created_at')
    list_filter = ('trip',)
    readonly_fields = ('received_by',)


class TaskAssignmentInline(admin.TabularInline):
    model = TaskAssignment
    extra = 0
    autocomplete_fields = ('khadem',)


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ('title', 'stage', 'due_date', 'created_at')
    list_filter = ('stage',)
    search_fields = ('title',)
    inlines = [TaskAssignmentInline]
    readonly_fields = ('created_by',)

    def save_model(self, request, obj, form, change):
        if not change and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(LessonPlan)
class LessonPlanAdmin(admin.ModelAdmin):
    list_display = ('stage', 'week_start', 'title', 'curriculum')
    list_filter = ('stage',)
    search_fields = ('title',)
    readonly_fields = ('created_by',)

    def save_model(self, request, obj, form, change):
        if not change and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(MakhdoumNote)
class MakhdoumNoteAdmin(admin.ModelAdmin):
    list_display = ('makhdoum', 'author_name', 'created_at')
    search_fields = ('makhdoum__name', 'text')
    autocomplete_fields = ('makhdoum',)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'username', 'action', 'summary', 'stage')
    list_filter = ('action', 'stage', 'created_at')
    search_fields = ('username', 'summary')
    date_hierarchy = 'created_at'
    readonly_fields = ('user', 'username', 'action', 'summary', 'stage', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ('user', 'short_endpoint', 'user_agent', 'created_at')
    search_fields = ('user__username',)
    readonly_fields = ('user', 'endpoint', 'p256dh', 'auth', 'user_agent', 'created_at')

    @admin.display(description='الخدمة')
    def short_endpoint(self, obj):
        return obj.endpoint[:50]

    def has_add_permission(self, request):
        return False


admin.site.site_header = "كنيسه الشهيد العظيم مارجرجس "
admin.site.site_title = "كنيسه مارجرجس"
admin.site.index_title = "كنيسه مارجرجس "
