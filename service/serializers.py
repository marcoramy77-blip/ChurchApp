import datetime

from django.utils import timezone
from rest_framework import serializers

from church_attendance.access import is_top_admin

from .permissions import can_see_birthdays

from church_attendance.models import (
    Curriculum, Attendance, FinancialRecord, LessonPrep, LessonPrepImage, Makhdoum,
    Notification, UserRequest,
)


class MakhdoumSerializer(serializers.ModelSerializer):
    stage_name = serializers.ReadOnlyField(source='stage.name')
    activities = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = Makhdoum
        # حقول محددة بالاسم عشان الرقم السري مايتسربش أبداً
        fields = ['id', 'code', 'name', 'stage', 'stage_name', 'khadem_responsible', 'activities', 'notes', 'birth_date', 'parent_phone', 'gender']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        # تاريخ الميلاد لأمين الخدمة و أبونا بس. رقم ولي الأمر متاح للخادم (للافتقاد).
        if request is not None and not can_see_birthdays(request.user):
            data.pop('birth_date', None)
        return data


class AttendanceInputSerializer(serializers.Serializer):
    makhdoum_id = serializers.IntegerField()
    date = serializers.DateField(required=False)
    status = serializers.ChoiceField(choices=['حضور', 'غياب'], default='حضور')
    activity_id = serializers.IntegerField(required=False, allow_null=True, default=None)


class AttendanceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Attendance
        fields = ['id', 'makhdoum', 'date', 'status', 'activity']


class EftikadInputSerializer(serializers.Serializer):
    makhdoum_id = serializers.IntegerField()
    week_start_date = serializers.DateField(required=False)
    is_done = serializers.BooleanField(default=True)
    eftikad_type = serializers.ChoiceField(choices=['مكالمة', 'زيارة', 'سوشيال'], required=False, allow_null=True, default=None)


class LessonPrepImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = LessonPrepImage
        fields = ['id', 'image']


class LessonPrepSerializer(serializers.ModelSerializer):
    images = LessonPrepImageSerializer(many=True, read_only=True)
    khadem_name = serializers.ReadOnlyField(source='khadem.full_name')
    stage_name = serializers.ReadOnlyField(source='stage.name')
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    plan_title = serializers.SerializerMethodField()

    def get_plan_title(self, obj):
        return obj.plan.title if obj.plan_id else None

    class Meta:
        model = LessonPrep
        fields = ['id', 'khadem', 'khadem_name', 'stage', 'stage_name', 'title', 'content', 'prep_date',
                  'status', 'status_label', 'review_note', 'reviewed_at', 'plan_title', 'images']
        read_only_fields = fields


def can_delete_finance(user, record):
    """أبونا يحذف أي معاملة. الأمين يحذف معاملته هو خلال 24 ساعة بس."""
    if is_top_admin(user):
        return True
    return record.created_by_id == user.id and (timezone.now() - record.created_at) <= datetime.timedelta(hours=24)


class FinancialRecordSerializer(serializers.ModelSerializer):
    stage = serializers.PrimaryKeyRelatedField(read_only=True)
    stage_name = serializers.ReadOnlyField(source='stage.name')
    client_uuid = serializers.UUIDField(required=False, allow_null=True)
    receipt_url = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    def get_receipt_url(self, obj):
        if not obj.receipt:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.receipt.url) if request else obj.receipt.url

    def get_created_by_name(self, obj):
        return obj.created_by.username if obj.created_by_id else None

    def get_can_delete(self, obj):
        request = self.context.get('request')
        return bool(request and can_delete_finance(request.user, obj))

    class Meta:
        model = FinancialRecord
        fields = ['id', 'stage', 'stage_name', 'record_type', 'amount', 'description', 'date', 'created_at',
                  'client_uuid', 'receipt_url', 'created_by_name', 'can_delete']
        read_only_fields = ['id', 'stage', 'date', 'created_at']


class NotificationSerializer(serializers.ModelSerializer):
    sender_name = serializers.ReadOnlyField(source='sender.username')
    activity_name = serializers.SerializerMethodField()
    message = serializers.CharField(max_length=2000)

    def get_activity_name(self, obj):
        return obj.activity.name if obj.activity_id else None

    class Meta:
        model = Notification
        fields = ['id', 'stage', 'activity', 'activity_name', 'sender_name', 'message', 'created_at']
        read_only_fields = ['id', 'stage', 'activity', 'activity_name', 'sender_name', 'created_at']


class UserRequestSerializer(serializers.ModelSerializer):
    sender_name = serializers.CharField(max_length=150)
    message = serializers.CharField(max_length=2000)

    class Meta:
        model = UserRequest
        fields = ['id', 'sender_name', 'message', 'created_at']
        read_only_fields = ['id', 'created_at']


class CurriculumSerializer(serializers.ModelSerializer):
    stage_name = serializers.SerializerMethodField()
    url = serializers.SerializerMethodField()
    size_mb = serializers.ReadOnlyField()

    def get_stage_name(self, obj):
        return obj.stage.name if obj.stage_id else 'كل المراحل'

    def get_url(self, obj):
        request = self.context.get('request')
        return request.build_absolute_uri(obj.file.url) if request else obj.file.url

    class Meta:
        model = Curriculum
        fields = ['id', 'title', 'description', 'stage_name', 'url', 'size_mb', 'created_at']
