"""用户管理模块 — 序列化器（阶段1：账号审批）。

独立文件，不改动 wechat/serializers.py。
"""
from rest_framework import serializers

from .models import SalesApplication, WechatUser


class SalesApplicationListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    site_code = serializers.CharField(source="site.code", read_only=True)

    # 疑似关联的已有账号（姓名相同）——供管理员在审核时决定"关联"还是"新建"
    matched_user_id = serializers.UUIDField(read_only=True)
    matched_user_name = serializers.SerializerMethodField()
    matched_user_username = serializers.SerializerMethodField()
    matched_user_employee_id = serializers.SerializerMethodField()
    matched_user_has_wechat = serializers.SerializerMethodField()

    class Meta:
        model = SalesApplication
        fields = [
            "id", "code", "real_name", "phone",
            "status", "status_display",
            "site_id", "site_code",
            "reviewer_name", "reviewed_at", "reject_reason",
            "created_user_id", "remark",
            "matched_user_id", "matched_user_name", "matched_user_username",
            "matched_user_employee_id", "matched_user_has_wechat", "matched_note",
            "created_at", "updated_at",
        ]
        read_only_fields = fields

    def get_matched_user_name(self, obj):
        return obj.matched_user.first_name if obj.matched_user_id else None

    def get_matched_user_username(self, obj):
        return obj.matched_user.username if obj.matched_user_id else None

    def get_matched_user_employee_id(self, obj):
        return obj.matched_user.employee_id if obj.matched_user_id else None

    def get_matched_user_has_wechat(self, obj):
        """该账号是否已经绑过微信（已绑则不能再关联）。

        注意：OneToOneField 的反向访问在记录不存在时抛 RelatedObjectDoesNotExist，
        而不是返回 None，所以必须用 filter().exists() 判断。
        """
        if not obj.matched_user_id:
            return False
        return WechatUser.objects.filter(user_id=obj.matched_user_id).exists()


class SalesApplicationDetailSerializer(SalesApplicationListSerializer):
    """详情：列表字段 + 创建账号 / 初始密码查看时间 / 审计链摘要。

    用 SerializerMethodField 而不是 source="created_user.username"：
    可空 FK 上做属性链在 DRF 里容易抛 AttributeError。
    """

    created_user_username = serializers.SerializerMethodField()
    created_user_name = serializers.SerializerMethodField()
    initial_password_shown_at = serializers.DateTimeField(read_only=True)
    audit_trail = serializers.SerializerMethodField()

    class Meta(SalesApplicationListSerializer.Meta):
        fields = SalesApplicationListSerializer.Meta.fields + [
            "created_user_username", "created_user_name",
            "initial_password_shown_at", "audit_trail",
        ]
        read_only_fields = fields

    def get_created_user_username(self, obj):
        return obj.created_user.username if obj.created_user_id else None

    def get_created_user_name(self, obj):
        return obj.created_user.first_name if obj.created_user_id else None

    def get_audit_trail(self, obj):
        """最近 20 条审计（新→旧）。审计链本身不可改，这里只做只读展示。"""
        from lims.apps.audit.models import AuditLog

        rows = (
            AuditLog.objects.filter(entity_type="sales_application", entity_id=obj.id)
            .order_by("-timestamp")[:20]
        )
        return [
            {
                "action": a.action,
                "user_email": a.user_email,
                "timestamp": a.timestamp,
                "changes": a.changes or {},
            }
            for a in rows
        ]


class SalesApplicationRejectSerializer(serializers.Serializer):
    reason = serializers.CharField(required=True, max_length=200, allow_blank=False)

    def validate_reason(self, value):
        v = (value or "").strip()
        if len(v) < 2:
            raise serializers.ValidationError("请填写拒绝原因（至少 2 个字）")
        return v
