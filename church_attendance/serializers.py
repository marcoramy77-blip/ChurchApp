import json
from django.core.serializers.json import DjangoJSONEncoder
from .models import Stage, Activity, Makhdoum, Notification

def serialize_khadem_dashboard_data(khadem):
    """تحويل كافة بيانات الخادم والمراحل والأنشطة لـ JSON عشان الموبايل يشتغل Offline"""
    stage = khadem.stage
    if not stage:
        return json.dumps({"error": "هذا الخادم غير مربوط بمرحلة حالياً"})
        
    makhdoumin = Makhdoum.objects.filter(stage=stage).select_related('khadem_responsible')
    activities = Activity.objects.filter(stage=stage)
    notifications = Notification.objects.filter(stage=stage).order_by('-created_at')[:10]
    
    data = {
        "khadem": {
            "id": khadem.id,
            "name": khadem.full_name,
            "role": khadem.role,
            "stage_id": stage.id,
            "stage_name": stage.name
        },
        "makhdoumin": [
            {
                "id": m.id,
                "code": m.code,
                "name": m.name,
                "responsible_khadem_id": m.khadem_responsible.id if m.khadem_responsible else None,
                "activities": [act.id for act in m.activities.all()]
            } for m in makhdoumin
        ],
        "activities": [
            {
                "id": a.id,
                "name": a.name
            } for a in activities
        ],
        "notifications": [
            {
                "message": n.message,
                "sender": n.sender.username,
                "date": n.created_at.strftime('%Y-%m-%d %H:%M')
            } for n in notifications
        ]
    }
    return json.dumps(data, cls=DjangoJSONEncoder)