"""Case serializers — NIPPT."""
from django.db import transaction
from django.db.models import F
from django.db.models.functions import Length
from rest_framework import serializers
from django.utils import timezone
import datetime
import re
from .status_utils import case_progress_summary
from .models import Case, CaseSample, NipptPreProcessingBatch, NipptPreProcessingSample, NipptPlasmaTubeLog


_PT_FATHER_LABEL_RE = re.compile(r"^PT\d+H([A-Z])(?:_[RT]\d+)*$")
# 2026-11-10：单个 H（PT72567H）也要认出来。原来只认 PTxxxxHA/HB，
# 多疑父（H + HB）时父亲列表里 H 那一条匹配不到 → 退化成「按位置」给出 HA，
# 与样本自身编号不符（附表/QC/结果对不上）。
_PT_FATHER_LABEL_PLAIN_RE = re.compile(r"^PT\d+H(?:_[RT]\d+)*$")


def father_label_of(bioinfo_sample, idx=0, total=1):
    """父标签 = 父方样本自己的 PT 后缀（PT72482HB → HB）。

    2026-11-09 修：原来按 enumerate 顺序给 A/B/C/D，而生信样本来自无序 queryset →
    标签与样本错位（HA 行挂着 HB 的样本），导入的 QC/结果按标签落库，
    于是报告里出现「这个人 + 别人的结果」（用户报障：A/B 报告结果与质控相反）。
    """
    for cid in (getattr(bioinfo_sample, "case_sample_ids", None) or []):
        cs = CaseSample.objects.filter(id=cid).only("test_sample_id").first()
        tid = ((getattr(cs, "test_sample_id", "") or "") if cs else "").strip().upper()
        m = _PT_FATHER_LABEL_RE.match(tid)
        if m:
            return "H" + m.group(1)
        if _PT_FATHER_LABEL_PLAIN_RE.match(tid):
            return "H"
    return "H" if total == 1 else "H" + chr(65 + idx)


class CaseSampleSerializer(serializers.ModelSerializer):
    sample_id = serializers.CharField(source="sample.sample_id", read_only=True)
    patient_name = serializers.CharField(source="sample.patient_name", read_only=True)
    sample_status = serializers.CharField(source="sample.status", read_only=True)
    rejection_reason = serializers.CharField(source="sample.rejection_reason", read_only=True)
    rejection_note = serializers.CharField(source="sample.rejection_note", read_only=True)
    receipt_photo_url = serializers.SerializerMethodField()
    case_source = serializers.CharField(source="sample.sample_source", read_only=True, allow_null=True, allow_blank=True)
    collection_date = serializers.CharField(source="sample.collection_date", read_only=True, allow_null=True)
    fedex_no = serializers.CharField(source="sample.fedex_no", read_only=True, allow_null=True, allow_blank=True)
    external_id = serializers.CharField(source="sample.external_id", read_only=True)
    id_card = serializers.CharField(source="sample.id_card", read_only=True, allow_null=True, allow_blank=True, default="")
    tube_no = serializers.CharField(source="sample.tube_no", read_only=True, allow_null=True, allow_blank=True, default="")
    gender_info = serializers.CharField(source="sample.gender_info", read_only=True, allow_null=True, allow_blank=True)
    patient_dob = serializers.CharField(source="sample.patient_dob", read_only=True, allow_null=True, allow_blank=True)
    last_menstrual_period = serializers.CharField(source="sample.last_menstrual_period", read_only=True, allow_null=True, allow_blank=True)
    plasma_tubes = serializers.SerializerMethodField()

    class Meta:
        model = CaseSample
        fields = [
            "id", "case", "sample", "sample_id", "patient_name", "sample_status",
            "role", "sample_source", "ethnicity", "relationship_to_mother",
            "receipt_condition", "received_at", "received_by", "received_by_name",
            "receipt_location",
            "collection_site", "collection_notes",
            "test_sample_id", "resample_of", "resample_number",
            "redo_of", "redo_count",
            "workflow_stage", "is_active",
            "is_backup", "backup_released", "backup_released_at",
            "report_exempt", "report_exempt_reason",
            "arrival_date", "actual_sample_type", "preservation_method",
            "receipt_note",
            "rejection_reason", "rejection_note", "external_id",
            "id_card", "tube_no",
            "receipt_photo_url",
            "case_source",
            "collection_date", "fedex_no", "gender_info",
            "patient_dob", "last_menstrual_period",
            "plasma_tubes",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "received_at"]

    def get_receipt_photo_url(self, obj):
        if obj.receipt_photo:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(obj.receipt_photo.url)
            return obj.receipt_photo.url
        return None

    def get_plasma_tubes(self, obj):
        """孕妇样本剩余血浆管数（取最新前处理记录）。

        列表接口会在 context 里预置 plasma_tubes_map（一次 SQL 覆盖整页），
        避免每个孕妇样本各查一次；未提供时回退为单条查询（详情页路径）。"""
        if obj.role != "MOTHER":
            return None
        cached = self.context.get("plasma_tubes_map")
        if cached is not None:
            return cached.get(str(obj.id))
        rec = NipptPreProcessingSample.objects.filter(
            case_sample_ids__contains=[str(obj.id)]
        ).order_by("-created_at").first()
        return rec.aliquot_tubes if rec else None


class CaseListSerializer(serializers.ModelSerializer):
    panel_code = serializers.CharField(source="panel.code", read_only=True)
    panel_name = serializers.CharField(source="panel.name", read_only=True)
    sample_count = serializers.SerializerMethodField()
    received_count = serializers.SerializerMethodField()
    workflow_status = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    mother_name = serializers.SerializerMethodField()
    can_redo = serializers.SerializerMethodField()
    case_source = serializers.SerializerMethodField()
    progress = serializers.SerializerMethodField()
    progress_groups = serializers.SerializerMethodField()
    case_samples = CaseSampleSerializer(many=True, read_only=True)

    class Meta:
        model = Case
        fields = [
            "id", "case_number", "pt_number", "panel_code", "panel_name",
            "status", "status_display", "is_urgent",
            "sample_count", "received_count", "mother_name", "can_redo", "progress", "progress_groups",
            "gestational_age_weeks", "gestational_age_days",
            "clinic_name", "sales_person", "report_version",
            "applicant", "case_source", "registration_type",
            "collection_method", "application_signed",
            "expected_completion", "workflow_status", "created_at",
            "notes",
            "case_samples",
            "calculation_method",
            "twin_type",
            "application_date",
        ]

    def get_status(self, obj):
        return obj.computed_status

    def get_status_display(self, obj):
        st = obj.computed_status
        M = {"REGISTERED":"已登记","RECEIVED":"已签收","PRE_PROCESSING":"前处理",
             "EXTRACTION":"提取中","LIBRARY_PREP":"建库中","POOLING":"Pooling",
             "HYB_SEQ":"测序中","BIOINFO":"生信中","REPORT_DRAFT":"报告草稿",
             "COMPLETED":"已完成","HAS_FAILURE":"有失败","HAS_RESAMPLE":"有重采","REJECTED":"已拒收","CANCELLED":"已取消"}
        return M.get(st, st)

    def get_mother_name(self, obj):
        for cs in obj.case_samples.all():          # 走 prefetch，不再逐案例查询
            if cs.role == "MOTHER" and cs.sample:
                return cs.sample.patient_name or cs.sample.sample_id
        return ""

    def get_case_source(self, obj):
        """案例级来源：优先孕妇样本，其次任一已填来源的样本（等价 Case.origin_country()，
        但走已预取样本，避免每案例一次查询）。"""
        css = list(obj.case_samples.all())
        for cs in css:
            if cs.role == "MOTHER" and cs.sample and cs.sample.sample_source:
                return cs.sample.sample_source
        for cs in css:
            if cs.sample and cs.sample.sample_source:
                return cs.sample.sample_source
        return ""

    def get_status(self, obj):
        return obj.computed_status

    def get_status_display(self, obj):
        st = obj.computed_status
        M = {"REGISTERED":"已登记","RECEIVED":"已签收","PRE_PROCESSING":"前处理",
             "EXTRACTION":"提取中","LIBRARY_PREP":"建库中","POOLING":"Pooling",
             "HYB_SEQ":"测序中","BIOINFO":"生信中","REPORT_DRAFT":"报告草稿",
             "COMPLETED":"已完成","HAS_FAILURE":"有失败","HAS_RESAMPLE":"有重采","REJECTED":"已拒收","CANCELLED":"已取消"}
        return M.get(st, st)

    def get_can_redo(self, obj):
        """Return list of CaseSample IDs that have a FAIL workflow stage."""
        return [str(cs.id) for cs in obj.case_samples.all()
                if (cs.workflow_stage or "").endswith("_FAILED")]

    def get_progress(self, obj):
        """案例总进度：按人分组后取「最靠后那一组」的百分比（不再对全部样本求平均）。

        2026-11-21 用户口径：同一人多种样本类型取最快的一份；组间取最靠后的组。
        例 NIPPT-20261109-0021：母亲血液 92 / 疑父血液 92 / 疑父血痕 35
        → 疑父组取 92、案例 92%（旧的「平均」给出 73%）。
        """
        return case_progress_summary(obj.case_samples.all())[1]

    def get_progress_groups(self, obj):
        """每个「人」一份进度明细（母亲 W + 各疑父 H/HB），前端用于双疑父分行显示。"""
        return case_progress_summary(obj.case_samples.all())[2]

    def get_sample_count(self, obj):
        return len(obj.case_samples.all())

    def get_received_count(self, obj):
        return sum(1 for cs in obj.case_samples.all() if cs.received_at is not None)

    def get_workflow_status(self, obj):
        """案例状态：组内取最快、组间取最靠后；整组失败仍返回 HAS_FAILURE。

        与 Case.computed_status（最慢样本口径）并存：列表页用这个新口径，
        dashboard / 签收页继续用 Case.status，互不影响。
        """
        return case_progress_summary(obj.case_samples.all())[0]


class CaseDetailSerializer(serializers.ModelSerializer):
    panel_code = serializers.CharField(source="panel.code", read_only=True)
    panel_name = serializers.CharField(source="panel.name", read_only=True)
    case_samples = CaseSampleSerializer(many=True, read_only=True)
    status = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    mother_name = serializers.SerializerMethodField()
    can_redo = serializers.SerializerMethodField()
    case_source = serializers.SerializerMethodField()
    all_samples_received = serializers.BooleanField(read_only=True)
    registration_url = serializers.SerializerMethodField()
    progress = serializers.SerializerMethodField()
    progress_groups = serializers.SerializerMethodField()
    plasma_tube_logs = serializers.SerializerMethodField()

    class Meta:
        model = Case
        fields = [
            "id", "case_number", "pt_number", "panel", "panel_code", "panel_name",
            "status", "status_display", "all_samples_received", "progress", "progress_groups",
            "gestational_age_weeks", "gestational_age_days",
            "clinic_name", "clinic_contact", "sales_person", "report_version",
            "applicant", "phone", "email", "multiple_gestation",
            "risk_warnings", "registration_type",
            "collection_method", "application_signed",
            "notes", "is_urgent", "expected_completion",
            "registration_token", "registration_url",
            "case_samples", "site", "created_by",
            "created_at", "updated_at", "mother_name", "can_redo", "case_source",
            "plasma_tube_logs",
            "calculation_method",
            "twin_type",
            "application_date",
        ]
        read_only_fields = [
            "id", "case_number", "pt_number", "registration_token", "created_at", "updated_at",
        ]

    def get_registration_url(self, obj):
        if obj.registration_token:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(f"/register/{obj.registration_token}/")
        return None

    def get_plasma_tube_logs(self, obj):
        """孕妇血浆管数变动台账（时间/原因/前后值）"""
        def fmt(dt):
            if not dt:
                return ""
            return timezone.localtime(dt).strftime("%m-%d %H:%M")
        logs = obj.plasma_tube_logs.select_related("operator").order_by("created_at")[:200]
        return [{
            "time": fmt(l.created_at),
            "reason": l.reason,
            "before": l.before_count,
            "after": l.after_count,
            "batch_number": l.batch_number or "",
            "operator": (l.operator.username if l.operator else ""),
        } for l in logs]

    def get_status(self, obj):
        return obj.computed_status

    def get_status_display(self, obj):
        st = obj.computed_status
        M = {"REGISTERED":"已登记","RECEIVED":"已签收","PRE_PROCESSING":"前处理",
             "EXTRACTION":"提取中","LIBRARY_PREP":"建库中","POOLING":"Pooling",
             "HYB_SEQ":"测序中","BIOINFO":"生信中","REPORT_DRAFT":"报告草稿",
             "COMPLETED":"已完成","HAS_FAILURE":"有失败","HAS_RESAMPLE":"有重采","REJECTED":"已拒收","CANCELLED":"已取消"}
        return M.get(st, st)

    def get_mother_name(self, obj):
        for cs in obj.case_samples.all():          # 走 prefetch，不再逐案例查询
            if cs.role == "MOTHER" and cs.sample:
                return cs.sample.patient_name or cs.sample.sample_id
        return ""

    def get_case_source(self, obj):
        """案例级来源：优先孕妇样本，其次任一已填来源的样本（等价 Case.origin_country()，
        但走已预取样本，避免每案例一次查询）。"""
        css = list(obj.case_samples.all())
        for cs in css:
            if cs.role == "MOTHER" and cs.sample and cs.sample.sample_source:
                return cs.sample.sample_source
        for cs in css:
            if cs.sample and cs.sample.sample_source:
                return cs.sample.sample_source
        return ""

    def get_progress_groups(self, obj):
        """与列表同口径的分组进度（母亲 W + 各疑父 H/HB）——2026-11-21。"""
        return case_progress_summary(obj.case_samples.all())[2]

    def get_can_redo(self, obj):
        """Return list of CaseSample IDs that have a FAIL workflow stage."""
        return [str(cs.id) for cs in obj.case_samples.all()
                if (cs.workflow_stage or "").endswith("_FAILED")]

    def get_progress(self, obj):
        WORKFLOW_WEIGHT = {
            "REGISTERED": 5, "RECEIVED": 12,
            "PRE_PROCESSING": 22, "EXTRACTION": 35,
            "LIBRARY_PREP": 48, "POOLING": 58,
            "HYB_SEQ": 70, "BIOINFO": 82,
            "REPORT_DRAFT": 92, "COMPLETED": 100,
        }
        css = obj.case_samples.all()
        total_weight = 0
        count = 0
        for cs in css:
            if not cs.is_active:
                continue
            stage = cs.workflow_stage or "REGISTERED"
            if stage.endswith("_FAILED"):
                continue
            total_weight += WORKFLOW_WEIGHT.get(stage, 0)
            count += 1
        if count == 0:
            return 0
        return round(total_weight / count, 1)


class CaseCreateSerializer(serializers.ModelSerializer):
    """Lab staff creates a case manually (supports 首次/补充/重采)."""
    # Write-only fields (not on Case model directly)
    sample_id = serializers.CharField(write_only=True, required=False, allow_blank=True)
    mother_name = serializers.CharField(write_only=True, required=False, allow_blank=True, default="")
    mother_dob = serializers.DateField(write_only=True, required=False)
    # 2026-11-10：登记时原样输入的出生日期文本（泰国报告按它出）
    mother_dob_text = serializers.CharField(write_only=True, required=False, allow_blank=True, default="")
    father_names = serializers.ListField(
        child=serializers.CharField(), write_only=True, required=False, default=list
    )
    father_dobs = serializers.ListField(
        child=serializers.DateField(allow_null=True), required=False, default=list,
        write_only=True, help_text='每个父亲的出生日期，与 father_names 一一对应',
    )
    father_dob_texts = serializers.ListField(
        child=serializers.CharField(allow_blank=True), required=False, default=list,
        write_only=True, help_text='每个父亲出生日期的原样文本（与 father_names 一一对应）',
    )
    father_sample_types = serializers.ListField(
        child=serializers.ListField(
            child=serializers.ChoiceField(choices=CaseSample.SampleSource.choices)
        ),
        write_only=True, required=False, default=list,
        help_text='每个父亲的样本类型列表，如 [["BLOOD","HAIR"], ["SWAB"]]'
    )
    multiple_gestation = serializers.BooleanField(required=False, allow_null=True)
    collection_method = serializers.CharField(write_only=True, required=False, allow_blank=True)
    application_signed = serializers.CharField(write_only=True, required=False, allow_blank=True)
    expected_completion = serializers.DateField(write_only=True, required=False, allow_null=True)
    # New fields
    external_id = serializers.CharField(write_only=True, required=False, allow_blank=True, 
                                         help_text="外部样本编号")
    sample_source = serializers.CharField(write_only=True, required=False, allow_blank=True,
                                          help_text="样本来源")
    fedex_no = serializers.CharField(write_only=True, required=False, allow_blank=True)
    female_arrival_date = serializers.DateField(write_only=True, required=False)
    # 额外信息（2026-10-13）：登记页「是/否」→ 写母亲样本 gender_info（Yes/No）
    gender_info = serializers.CharField(write_only=True, required=False, allow_blank=True, default="")
    male_arrival_dates = serializers.ListField(
        child=serializers.DateField(), write_only=True, required=False, default=list
    )
    last_menstrual_period = serializers.DateField(write_only=True, required=False,
                                                   help_text="末次月经")
    # 2026-10-15：登记页「计算方式」「双胎类型」「申请日期」
    calculation_method = serializers.CharField(write_only=True, required=False,
                                                allow_blank=True, default="")
    twin_type = serializers.CharField(write_only=True, required=False,
                                      allow_blank=True, default="")
    application_date = serializers.DateField(write_only=True, required=False,
                                             allow_null=True)

    case_number = serializers.CharField(read_only=True)
    id = serializers.UUIDField(read_only=True)

    class Meta:
        model = Case
        fields = [
            "id", "case_number",
            "sample_id", "gestational_age_weeks", "gestational_age_days",
            "clinic_name", "clinic_contact", "sales_person", "report_version",
            "applicant", "phone", "email", "multiple_gestation",
            "risk_warnings", "registration_type",
            "last_menstrual_period",
            "notes", "is_urgent", "expected_completion",
            "mother_name", "mother_dob", "mother_dob_text",
            "father_names", "father_dobs", "father_dob_texts",
            "father_sample_types",
            "external_id", "sample_source", "fedex_no",
            "female_arrival_date", "male_arrival_dates", "gender_info",
            "collection_method", "application_signed", "expected_completion",
            # 2026-10-15 三端打通：与 Web 端登记页表单项对齐
            "calculation_method", "twin_type", "application_date",
        ]

    def create(self, validated_data):
        from lims.apps.samples.models import Sample, SampleType, TestPanel

        request = self.context["request"]
        custom_sample_id = validated_data.pop("sample_id", "").strip()
        mother_name = validated_data.pop("mother_name", "") or ""
        mother_dob = validated_data.pop("mother_dob", None)
        mother_dob_text = (validated_data.pop("mother_dob_text", "") or "").strip()[:32]
        father_names = validated_data.pop("father_names", [])
        father_sample_types = validated_data.pop("father_sample_types", [])
        father_dobs = validated_data.pop("father_dobs", []) or []
        father_dob_texts = validated_data.pop("father_dob_texts", []) or []
        if not mother_name.strip() and not any((n or "").strip() for n in father_names):
            raise serializers.ValidationError("至少需要一个样本：孕妇或疑父（至少填写一个姓名）")
        external_id = validated_data.pop("external_id", "") or ""
        sample_source = validated_data.pop("sample_source", "") or ""
        # 外部编号：本次没有登记孕妇时，落到男性样本上（否则整单信息随「无母样本」丢失）
        father_external_id = "" if mother_name.strip() else external_id
        fedex_no = validated_data.pop("fedex_no", "") or ""
        gender_info = (validated_data.pop("gender_info", "") or "").strip()   # 额外信息（Yes/No，2026-10-13）
        female_arrival = validated_data.pop("female_arrival_date", None)
        male_arrivals = validated_data.pop("male_arrival_dates", [])
        last_menstrual_period = validated_data.pop("last_menstrual_period", None)

        panel = TestPanel.objects.filter(code="NIPPT", is_active=True).first()
        if not panel:
            raise serializers.ValidationError("NIPPT panel not found")

        today = datetime.date.today()
        now = datetime.datetime.now()

        prefix = f"NIPPT-{today.strftime('%Y%m%d')}"
        last_no = (Case.objects.filter(case_number__startswith=prefix)
                   .order_by("-case_number").values_list("case_number", flat=True).first())
        if last_no:
            try:
                seq = int(last_no.rsplit("-", 1)[1]) + 1
            except (ValueError, IndexError):
                seq = Case.objects.filter(case_number__startswith=prefix).count() + 1
        else:
            seq = 1
        # 纳入 Sample 表：delete_case 为 soft-delete，sample_id 仍占用唯一键，
        # 若被删 Case 的样本编号大于现存 Case 编号，必须跳过，否则建样本时撞 samples_barcode_key
        from lims.apps.samples.models import Sample as _Sample
        _last_sid = (_Sample.objects.filter(sample_id__startswith=prefix + "-")
                     .order_by("-sample_id").values_list("sample_id", flat=True).first())
        if _last_sid:
            _m = re.match(rf"^{re.escape(prefix)}-(\d+)", _last_sid)
            if _m:
                seq = max(seq, int(_m.group(1)) + 1)
        case_number = f"{prefix}-{seq:04d}"

        case = Case.objects.create(
            case_number=case_number,
            panel=panel,
            status=Case.Status.REGISTERED,
            site=request.user.site,
            created_by=request.user,
            **validated_data,
        )
        # PT number assigned later during sample receipt confirmation

        sample_type, _ = SampleType.objects.get_or_create(
            code="PERIPHERAL_BLOOD",
            defaults={"name": "Peripheral Blood"},
        )

        # Create mother sample（无孕妇姓名时跳过——"至少一个样本"由校验保证）
        if mother_name.strip():
            mother_sample = Sample.objects.create(
                sample_id=custom_sample_id or f"{case_number}-M",
                sample_type=sample_type,
                panel=panel,
                patient_name=mother_name,
                patient_dob=mother_dob,
                patient_dob_text=mother_dob_text,
                external_id=external_id,
                sample_source=sample_source,
                fedex_no=fedex_no,
                gender_info=gender_info,                     # 额外信息（Yes/No，2026-10-13）
                last_menstrual_period=last_menstrual_period,
                multiple_gestation=bool(validated_data.get("multiple_gestation")),
                collection_date=today,
                receipt_date=today,
                receipt_time=now.time(),
                status="REGISTERED",
                site=request.user.site,
                created_by=request.user,
            )
            CaseSample.objects.create(
                case=case, sample=mother_sample, role=CaseSample.Role.MOTHER,
                arrival_date=female_arrival,
            )
            # test_sample_id assigned later during receipt confirmation

        # Create father samples (one CaseSample per sample type)
        for i, name in enumerate(father_names, 1):
            # 获取该父亲的样本类型列表，默认["BLOOD"]
            types = father_sample_types[i-1] if i-1 < len(father_sample_types) else ["BLOOD"]
            f_dob = father_dobs[i-1] if i-1 < len(father_dobs) else None
            f_dob_text = (father_dob_texts[i-1] if i-1 < len(father_dob_texts) else "") or ""
            f_dob_text = f_dob_text.strip()[:32]
            arrival = male_arrivals[i-1] if i-1 < len(male_arrivals) else None
            for j, st in enumerate(types, 1):
                father_sample = Sample.objects.create(
                    sample_id=f"{case_number}-AF{i}-{j}",
                    sample_type=sample_type,
                    panel=panel,
                    patient_name=name,
                    patient_dob=f_dob,
                    patient_dob_text=f_dob_text,
                    external_id=father_external_id,
                    sample_source=sample_source,
                    collection_date=today,
                    receipt_date=today,
                    receipt_time=now.time(),
                    status="REGISTERED",
                    site=request.user.site,
                    created_by=request.user,
                )
                father_cs = CaseSample.objects.create(
                    case=case, sample=father_sample,
                    role=CaseSample.Role.ALLEGED_FATHER,
                    sample_source=st,
                    arrival_date=arrival,
                )
                # test_sample_id assigned later during receipt confirmation

        return case



class NipptImportFatherSerializer(serializers.Serializer):
    """巴西导入：单个疑父"""
    name = serializers.CharField(allow_blank=True, default="")
    id_card = serializers.CharField(required=False, allow_blank=True, default="")
    tube_no = serializers.CharField(required=False, allow_blank=True, default="")  # ID do tubo-M
    sample_types = serializers.ListField(
        child=serializers.ChoiceField(choices=CaseSample.SampleSource.choices),
        required=False, default=list,
    )


class NipptImportCaseItemSerializer(serializers.Serializer):
    """巴西导入：一个 Case（Seq 基号分组后）"""
    seq = serializers.CharField()
    mother_name = serializers.CharField()
    mother_dob = serializers.CharField(required=False, allow_blank=True, default="")      # DD/MM/YYYY
    mother_id_card = serializers.CharField(required=False, allow_blank=True, default="")
    mother_tube_no = serializers.CharField(required=False, allow_blank=True, default="")  # ID do tubo-F
    gestational_age_weeks = serializers.IntegerField(required=False, allow_null=True, default=None)
    collection_date = serializers.CharField(required=False, allow_blank=True, default="") # DD/MM/YYYY
    collection_site = serializers.CharField(required=False, allow_blank=True, default="")
    fedex_no = serializers.CharField(required=False, allow_blank=True, default="")
    fathers = NipptImportFatherSerializer(many=True, required=False, default=list)
    sales_person = serializers.CharField(required=False, allow_blank=True, default="")
    price = serializers.CharField(required=False, allow_blank=True, default="")
    balance = serializers.CharField(required=False, allow_blank=True, default="")
    gender_info = serializers.CharField(required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    expected_completion = serializers.CharField(required=False, allow_blank=True, default="")  # DD/MM/YYYY
    merge_kind = serializers.CharField(required=False, allow_blank=True, default="")  # 补样合并: MOTHER/FATHER/FATHER2/FORCE
    # 2026-11-03：备注里引用的原案例编号（VGBR*）→ 该行男性作为补充样本并入原案例
    reuse_external_id = serializers.CharField(required=False, allow_blank=True, default="")
    # 2026-11-12：表内 Remarks 标 10 DIAS ÚTEIS = 加急
    is_urgent = serializers.BooleanField(required=False, default=False)


class NipptBatchImportSerializer(serializers.Serializer):
    """巴西送检单批量导入"""
    cases = NipptImportCaseItemSerializer(many=True)


class NipptCnImportCaseItemSerializer(serializers.Serializer):
    """国内送检表单行（一行 = 一个案例：孕妇 + 单疑父）"""
    row_no = serializers.IntegerField(required=False)
    file = serializers.CharField(required=False, allow_blank=True, default="")
    mother_name = serializers.CharField(required=False, allow_blank=True, default="")
    father_name = serializers.CharField(required=False, allow_blank=True, default="")
    father_sample_type = serializers.CharField(required=False, allow_blank=True, default="BLOOD")
    external_id = serializers.CharField(required=False, allow_blank=True, default="")
    applicant = serializers.CharField(required=False, allow_blank=True, default="")
    sales_person = serializers.CharField(required=False, allow_blank=True, default="")
    phone = serializers.CharField(required=False, allow_blank=True, default="")
    gestational_age_weeks = serializers.IntegerField(required=False, allow_null=True, default=None)
    gestational_age_days = serializers.IntegerField(required=False, allow_null=True, default=None)
    collection_date = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")  # YYYY-MM-DD
    expected_completion = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")  # YYYY-MM-DD
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    pt_ref = serializers.CharField(required=False, allow_blank=True, default="")


class NipptCnBatchImportSerializer(serializers.Serializer):
    """国内送检表批量导入"""
    cases = NipptCnImportCaseItemSerializer(many=True)

class NipptVnImportCaseItemSerializer(serializers.Serializer):
    """越南客户信息表单行（一行 = 一个案例：孕妇 + 单疑父，疑父可多类型样本）"""
    row_no = serializers.IntegerField(required=False)
    file = serializers.CharField(required=False, allow_blank=True, default="")
    mother_name = serializers.CharField(required=False, allow_blank=True, default="")
    father_name = serializers.CharField(required=False, allow_blank=True, default="")
    father_sample_types = serializers.ListField(
        child=serializers.ChoiceField(choices=CaseSample.SampleSource.choices),
        required=False, default=list,
        help_text="疑父样本类型列表（表里一格写多种时建多个样本）",
    )
    external_id = serializers.CharField(required=False, allow_blank=True, default="")
    applicant = serializers.CharField(required=False, allow_blank=True, default="越南")
    sales_person = serializers.CharField(required=False, allow_blank=True, default="吴梦婷")
    gestational_age_weeks = serializers.IntegerField(required=False, allow_null=True, default=None)
    gestational_age_days = serializers.IntegerField(required=False, allow_null=True, default=None)
    mother_collection_date = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")
    father_collection_date = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")
    expected_completion = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")  # YYYY-MM-DD
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    type_warnings = serializers.ListField(child=serializers.CharField(), required=False, default=list)


class NipptVnBatchImportSerializer(serializers.Serializer):
    """越南客户信息表批量导入"""
    cases = NipptVnImportCaseItemSerializer(many=True)


class SupplementSerializer(serializers.Serializer):
    """补充样本：给已有 Case 添加新的 CaseSample (母亲或父亲)."""
    role = serializers.ChoiceField(choices=[("MOTHER", "Mother"), ("ALLEGED_FATHER", "Alleged Father")])
    patient_name = serializers.CharField(max_length=200)
    sample_types = serializers.ListField(
        child=serializers.ChoiceField(choices=CaseSample.SampleSource.choices),
        required=False, default=list,
        help_text="样本类型列表，男性可多选"
    )
    arrival_date = serializers.DateField(required=False)
    external_id = serializers.CharField(max_length=100, required=False, allow_blank=True)
    ethnicity = serializers.CharField(max_length=50, required=False, allow_blank=True)
    relationship_to_mother = serializers.CharField(max_length=50, required=False, allow_blank=True)
    is_backup = serializers.BooleanField(required=False, default=False,
                                         help_text="备用样本：签收后挂起，不进前处理待处理列表（2026-11-20）")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="",
                                  help_text="备注，存 CaseSample.collection_notes")
    # 2026-11-09（巴西报告需要）：补充样本也要登记证件号(RG) / 管号(ID do tubo)。
    # 存在 Sample 上（报告取 mother_display/father_display）。
    # · 多类型补样：type_docs = {"BLOOD": {"id_card": "...", "tube_no": "..."}, ...}
    # · 单类型补样：也可直接传顶层 id_card / tube_no（兼容旧调用）
    id_card = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    tube_no = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    type_docs = serializers.DictField(required=False, default=dict,
                                      help_text="按样本类型分别给证件/管号")
    gestational_age_weeks = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=45,
                                                     help_text="孕妇补样：更新孕周（空=不更新）")
    gestational_age_days = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=6,
                                                    help_text="孕妇补样：孕周天数")
    multiple_gestation = serializers.BooleanField(required=False, allow_null=True,
                                                  help_text="孕妇补样：更新单双胎（null/缺省=不更新）")

    def create(self, validated_data):
        from lims.apps.samples.models import Sample, SampleType
        case = self.context["case"]
        request = self.context["request"]

        role = validated_data["role"]
        patient_name = validated_data["patient_name"]
        sample_types = validated_data.get("sample_types", ["BLOOD"])
        if isinstance(sample_types, str):
            sample_types = [sample_types]  # 兼容旧格式
        arrival_date = validated_data.get("arrival_date")
        external_id = validated_data.get("external_id", "")
        ethnicity = validated_data.get("ethnicity", "")
        relationship = validated_data.get("relationship_to_mother", "")
        notes = validated_data.get("notes", "") or ""
        _idc = (validated_data.get("id_card") or "").strip()
        _tube = (validated_data.get("tube_no") or "").strip()
        _type_docs = validated_data.get("type_docs") or {}
        ga_weeks = validated_data.get("gestational_age_weeks")
        ga_days = validated_data.get("gestational_age_days")
        mg = validated_data.get("multiple_gestation")

        # 孕妇补样：明确传入时更新 Case 的孕周/单双胎（None=不更新）
        if role == "MOTHER":
            if ga_weeks is not None:
                case.gestational_age_weeks = ga_weeks
                case.gestational_age_days = ga_days or 0
                case.save(update_fields=["gestational_age_weeks", "gestational_age_days"])
            if mg is not None:
                case.multiple_gestation = mg
                case.save(update_fields=["multiple_gestation"])

        today = datetime.date.today()
        now = datetime.datetime.now()

        sample_type, _ = SampleType.objects.get_or_create(
            code="PERIPHERAL_BLOOD",
            defaults={"name": "Peripheral Blood"},
        )

        # 外部编号：调用方未显式给时继承案例级已有值（先登记男性、后补孕妇/补样场景）
        # ⚠️ sample_id 仍按「显式 external_id」决定，保持既有编号规则不变
        explicit_external_id = external_id
        if not external_id:
            for _cs in case.case_samples.select_related("sample").order_by("created_at"):
                if (_cs.sample.external_id or "").strip():
                    external_id = _cs.sample.external_id
                    break

        # Determine sample ID
        role_prefix = "M" if role == "MOTHER" else f"AF{case.case_samples.filter(role='ALLEGED_FATHER').count() + 1}"
        sample_id = explicit_external_id or f"{case.case_number}-{role_prefix}-SUP"

        # 补样样本号：取该案例已有 SUP-{A|M}-* 的最大序号 +1。
        # 不能用 len(css)+1 —— 每次请求都从 1 重数，第二次补样必然撞
        # samples_barcode_key 唯一约束 -> HTTP 500（2026-11-02 报障）。
        _sup_prefix = f"{case.case_number}-SUP-{role[0]}-"
        _sup_seq = 0
        for _sid in Sample.objects.filter(
            sample_id__startswith=_sup_prefix
        ).values_list("sample_id", flat=True):
            _tail = _sid[len(_sup_prefix):].split("-")[0]
            if _tail.isdigit():
                _sup_seq = max(_sup_seq, int(_tail))

        css = []
        batch_pt = None        # 同一次补样里同时选的多个类型共用同一个 PT 号（用户 2026-11-03）
        batch_first = None
        for st in sample_types:
            # 每个类型创建独立的 Sample + CaseSample
            _sup_seq += 1
            # 证件/管号：优先取该类型自己的，没有再退回顶层值
            _doc = _type_docs.get(st) or _type_docs.get(str(st).upper()) or {}
            _this_idc = str(_doc.get("id_card") or _idc or "").strip()
            _this_tube = str(_doc.get("tube_no") or _tube or "").strip()
            s = Sample.objects.create(
                sample_id=f"{_sup_prefix}{_sup_seq}",
                sample_type=sample_type,
                panel=case.panel,
                patient_name=patient_name,
                id_card=_this_idc,
                tube_no=_this_tube,
                external_id=external_id,
                sample_source=case.origin_country(),
                patient_sex="F" if role == "MOTHER" else "M",
                collection_date=today,
                receipt_date=today,
                receipt_time=now.time(),
                status="REGISTERED",
                site=case.site,
                created_by=request.user,
            )
            cs_obj = CaseSample.objects.create(
                case=case,
                sample=s,
                role=role,
                sample_source=st,
                arrival_date=arrival_date,
                ethnicity=ethnicity,
                relationship_to_mother=relationship,
                collection_notes=(("备用样本（暂不实验，需案例管理启用）：" + notes)
                                  if validated_data.get("is_backup") else notes),
                is_backup=bool(validated_data.get("is_backup")),
            )
            # PT 编号：
            # · 本次补样的第一个类型 → 正常分配（与既有样本撞号时按重采给 _R{n}）
            # · 同一次补样里的其余类型 → 直接沿用第一个类型的 PT 号
            #   （用户 2026-11-03：同一次登记的多类型是同一个人，不该出现 _R1）
            if batch_pt is None:
                case.assign_supplement_test_id(cs_obj)
                batch_pt = cs_obj.test_sample_id
                batch_first = cs_obj
            else:
                cs_obj.test_sample_id = batch_pt
                cs_obj.resample_of = batch_first.resample_of
                cs_obj.resample_number = batch_first.resample_number
                cs_obj.save(update_fields=["test_sample_id", "resample_of", "resample_number"])
            css.append(cs_obj)

        # 新增疑父后：把仍在登记阶段的疑父后缀重排为 HA/HB/HC
        # 已有男性若已签收或已进后续实验 -> 保持原编号不动（用户 2026-12-01）
        if role == "ALLEGED_FATHER":
            try:
                case.reassign_father_suffixes()
            except Exception:
                # 重排失败不应阻断补样主流程
                import logging
                logging.getLogger(__name__).exception("reassign_father_suffixes failed")

        # 备注同步案例级 Case.notes（签收页"登记备注"列与案例管理共用）
        if notes:
            case.notes = (case.notes + "\n" if case.notes else "") + f"[补充样本] {notes}"
            case.save(update_fields=["notes", "updated_at"])

        return css[0] if css else None


class PublicRegistrationSerializer(serializers.Serializer):
    """Public registration form (no auth required)."""
    mother_name = serializers.CharField(max_length=200)
    mother_dob = serializers.DateField(required=False)
    mother_ethnicity = serializers.CharField(max_length=50, required=False, allow_blank=True)
    gestational_age_weeks = serializers.IntegerField(required=False, min_value=0, max_value=45)
    father_count = serializers.IntegerField(default=1, min_value=1, max_value=5)
    father_names = serializers.ListField(child=serializers.CharField(max_length=200))
    father_ethnicities = serializers.ListField(
        child=serializers.CharField(max_length=50, required=False), required=False
    )
    father_relationships = serializers.ListField(
        child=serializers.CharField(max_length=50, required=False), required=False
    )
    father_sample_sources = serializers.ListField(
        child=serializers.ChoiceField(choices=["BLOOD", "SWAB", "HAIR", "DBS"]),
        required=False,
    )
    clinic_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    clinic_contact = serializers.CharField(max_length=100, required=False, allow_blank=True)
    sales_person = serializers.CharField(max_length=100, required=False, allow_blank=True)
    collection_date = serializers.DateField(required=False)
    is_urgent = serializers.BooleanField(default=False)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)



# ============================================================
# NIPPT Pre-Processing Serializers
# ============================================================

# ── 签收地（receipt_location）辅助 ──────────────────────────────
RECEIPT_LOCATION_LABELS = {"XIAMEN": "厦门", "HONGKONG": "香港"}


def batch_receipt_location(batch):
    """批次级签收地：'香港' / '厦门' / '香港/厦门'(混合) / ''（无数据）
    混合时用 '/' 连接，前端据此标红警示。"""
    from .models import CaseSample
    ids = []
    for sp in batch.samples.all():
        for i in (sp.case_sample_ids or []):
            ids.append(i)
    if not ids:
        return ""
    try:
        locs = set(
            CaseSample.objects.filter(id__in=ids)
            .exclude(receipt_location="")
            .values_list("receipt_location", flat=True)
        )
    except Exception:
        return ""
    if not locs:
        return ""
    return "/".join(sorted(RECEIPT_LOCATION_LABELS.get(x, x) for x in locs))


def sample_receipt_location(obj):
    """样本级签收地（中文显示名），取其关联 CaseSample 的值。"""
    from .models import CaseSample
    for csid in (obj.case_sample_ids or []):
        cs = CaseSample.objects.filter(id=csid).first()
        if cs and cs.receipt_location:
            return cs.get_receipt_location_display()
    return ""


class NipptPreProcessingSampleSerializer(serializers.ModelSerializer):
    """单个前处理样本条目"""
    received_sample_types = serializers.ListField(read_only=True)
    remaining_sample_types = serializers.ListField(read_only=True)
    test_sample_id = serializers.SerializerMethodField()
    owned_sample_types = serializers.SerializerMethodField()   # 2026-11-30 该人已有类型（下拉置灰用）

    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptPreProcessingSample
        fields = [
            "id", "batch", "case", "patient_name", "role", "category",
            "case_sample_ids",
            "sample_condition", "aliquot_tubes", "plasma_volume",
            "experiment_sample_type", "elution_volume", "dna_concentration",
            "remaining_override",
            "qc_status", "qc_note", "operator", "processed_at",
            "received_sample_types", "remaining_sample_types",
            "test_sample_id", "created_at", "owned_sample_types",
                    "receipt_location",
        ]
        read_only_fields = ["id", "created_at", "received_sample_types", "remaining_sample_types"]

    def get_owned_sample_types(self, obj):
        """该男性在案例里已有的样本类型（含阶段）。

        2026-11-30：前处理「+ 新增样本类型」的下拉用它把已有类型置灰，
        避免用户选了一个已经存在的类型才被后端拦住（PT73019H 事故）。
        """
        from .models import CaseSample as _CS
        _LABEL = {
            "REGISTERED": "已登记", "RECEIVED": "已签收", "PRE_PROCESSING": "前处理",
            "EXTRACTION": "核酸提取", "LIBRARY_PREP": "文库构建", "POOLING": "Pooling",
            "HYBSEQ": "杂交测序", "BIOINFO": "生信分析", "BIOINFO_FAILED": "生信失败",
            "REPORT_DRAFT": "报告", "COMPLETED": "已完成",
        }
        in_row = set(str(x) for x in (obj.case_sample_ids or []))
        out = []
        for cs in (_CS.objects
                   .filter(case_id=obj.case_id, role=obj.role, is_active=True)
                   .select_related("sample")):
            t = (cs.effective_sample_type or "").upper()
            if not t:
                continue
            out.append({
                "value": t,
                "test_id": cs.test_sample_id or "",
                "stage": cs.workflow_stage,
                "stage_label": _LABEL.get(cs.workflow_stage, cs.workflow_stage),
                "in_batch": str(cs.id) in in_row,
            })
        return out

    def get_index(self, obj):
        if obj.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=obj.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(str(obj.source_pooling_sample_id), "")
        return ""
    def get_test_sample_id(self, obj):
        """Get the test_sample_id from the first CaseSample."""
        if obj.case_sample_ids:
            from .models import CaseSample
            cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs:
                return cs.test_sample_id
        return None

    def get_receipt_location(self, obj):
        return sample_receipt_location(obj)


class NipptPreProcessingBatchListSerializer(serializers.ModelSerializer):
    """批次列表"""
    sample_count = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()

    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptPreProcessingBatch
        fields = [
            "id", "batch_number", "status", "status_display",
            "sample_count", "female_count", "male_blood_count", "male_other_count",
            "created_by", "operator_name", "reviewer", "experiment_time", "created_at", "updated_at",
                    "receipt_location",
        ]
        read_only_fields = ["id", "batch_number", "created_at", "updated_at"]

    def get_sample_count(self, obj):
        return obj.samples.count()

    def get_female_count(self, obj):
        return obj.samples.filter(category="FEMALE_BLOOD").count()

    def get_male_blood_count(self, obj):
        return obj.samples.filter(category="MALE_BLOOD").count()

    def get_male_other_count(self, obj):
        return obj.samples.filter(category="MALE_OTHER").count()

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)


class NipptPreProcessingBatchDetailSerializer(serializers.ModelSerializer):
    """批次详情（含样本分组）"""
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    female_samples = serializers.SerializerMethodField()
    male_blood_samples = serializers.SerializerMethodField()
    male_other_samples = serializers.SerializerMethodField()

    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptPreProcessingBatch
        fields = [
            "id", "batch_number", "status", "status_display",
            "sample_count", "female_count", "male_blood_count", "male_other_count",
            "female_samples", "male_blood_samples", "male_other_samples",
            "processing_data", "pp_date", "pp_time", "created_by", "operator_name", "reviewer", "experiment_time", "created_at", "updated_at",
                    "receipt_location",
        ]
        read_only_fields = ["id", "batch_number", "created_at", "updated_at"]

    def get_sample_count(self, obj):
        return obj.samples.count()

    def get_female_count(self, obj):
        return obj.samples.filter(category="FEMALE_BLOOD").count()

    def get_male_blood_count(self, obj):
        return obj.samples.filter(category="MALE_BLOOD").count()

    def get_male_other_count(self, obj):
        return obj.samples.filter(category="MALE_OTHER").count()

    def get_female_samples(self, obj):
        qs = obj.samples.filter(category="FEMALE_BLOOD")
        return NipptPreProcessingSampleSerializer(qs, many=True).data

    def get_male_blood_samples(self, obj):
        qs = obj.samples.filter(category="MALE_BLOOD")
        return NipptPreProcessingSampleSerializer(qs, many=True).data

    def get_male_other_samples(self, obj):
        qs = obj.samples.filter(category="MALE_OTHER")
        return NipptPreProcessingSampleSerializer(qs, many=True).data

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)


class NipptPreProcessingBatchCreateSerializer(serializers.ModelSerializer):
    """创建批次"""
    case_sample_ids = serializers.ListField(
        child=serializers.CharField(), write_only=True,
        help_text="要加入批次的 CaseSample UUID 列表"
    )

    class Meta:
        model = NipptPreProcessingBatch
        fields = ["id", "batch_number", "status", "case_sample_ids"]
        read_only_fields = ["id", "batch_number"]

    def create(self, validated_data):
        from .models import CaseSample
        from django.db import transaction

        request = self.context["request"]
        case_sample_ids = validated_data.pop("case_sample_ids", [])

        with transaction.atomic():
            # Generate batch number with row lock to prevent duplicates
            batch_number = NipptPreProcessingBatch.generate_batch_number()

            batch = NipptPreProcessingBatch.objects.create(
                batch_number=batch_number,
                status=NipptPreProcessingBatch.Status.DRAFT,
                created_by=request.user,
            )

            # One PP sample per CaseSample
            css = CaseSample.objects.filter(
                id__in=case_sample_ids
            ).select_related("case", "sample")

            # Group by person — one row per person with all sample types
            groups = {}
            for cs in css:
                key = (str(cs.case_id), cs.sample.patient_name)
                if key not in groups:
                    if cs.role == "MOTHER":
                        cat = "FEMALE_BLOOD"
                    elif cs.effective_sample_type == "BLOOD":
                        cat = "MALE_BLOOD"
                    else:
                        cat = "MALE_OTHER"
                    groups[key] = {"case": cs.case, "name": cs.sample.patient_name, "role": cs.role, "category": cat, "ids": []}
                groups[key]["ids"].append(str(cs.id))

            for gdata in groups.values():
                kwargs = {
                    "batch": batch,
                    "case": gdata["case"],
                    "patient_name": gdata["name"],
                    "role": gdata["role"],
                    "category": gdata["category"],
                    "case_sample_ids": gdata["ids"],
                }
                if gdata["category"] == "MALE_BLOOD":
                    kwargs["aliquot_tubes"] = 2
                    kwargs["plasma_volume"] = 30.0
                elif gdata["category"] == "FEMALE_BLOOD":
                    kwargs["aliquot_tubes"] = 3
                # MALE_OTHER: no aliquot_tubes
                # Filter case_sample_ids by experiment_sample_type if set
                exp_type = gdata.get("experiment_sample_type", "")
                if exp_type:
                    matching = []
                    for cid in kwargs.get("case_sample_ids", []):
                        cs = CaseSample.objects.filter(id=cid).first()
                        if cs and cs.sample_source == exp_type:
                            matching.append(cid)
                    kwargs["case_sample_ids"] = matching
                NipptPreProcessingSample.objects.create(**kwargs)
                # 孕妇建档台账（初始管数入账）
                if gdata["category"] == "FEMALE_BLOOD":
                    NipptPlasmaTubeLog.objects.create(
                        case=gdata["case"],
                        case_sample_id=gdata["ids"][0] if gdata["ids"] else None,
                        before_count=0, after_count=kwargs.get("aliquot_tubes", 0),
                        reason="前处理建档", batch_number=batch_number, operator=request.user,
                    )

            CaseSample.objects.filter(id__in=case_sample_ids).update(workflow_stage="PRE_PROCESSING", reactivated=False)
            from .models import WorkflowLog, sync_case_status_for_samples
            WorkflowLog.objects.bulk_create([
                WorkflowLog(case_sample_id=cid, stage="PRE_PROCESSING", action="ENTER", batch_number=batch_number)
                for cid in case_sample_ids
            ])
            # Sync Case status（进入前处理批次后同步案例级状态）
            sync_case_status_for_samples(case_sample_ids)

        return batch


class PendingEntrySerializer(serializers.Serializer):
    """待前处理队列条目 — 逐条CaseSample"""
    case_id = serializers.CharField()
    case_number = serializers.CharField()
    patient_name = serializers.CharField()
    role = serializers.CharField()
    category = serializers.CharField()
    sample_types = serializers.ListField(child=serializers.CharField())
    case_sample_ids = serializers.ListField(child=serializers.CharField())
    test_sample_id = serializers.CharField(allow_null=True)
    receipt_location = serializers.CharField(allow_blank=True, required=False)


# ══════════════════════════════════════════
# NIPPT Extraction (核酸提取)
# ══════════════════════════════════════════

from .models import NipptExtractionBatch, NipptExtractionSample

class NipptExtractionSampleSerializer(serializers.ModelSerializer):
    test_sample_id = serializers.SerializerMethodField()
    experiment_sample_type = serializers.SerializerMethodField()

    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptExtractionSample
        fields = "__all__"
        read_only_fields = ["id", "created_at"]

    def get_index(self, obj):
        if obj.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=obj.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(str(obj.source_pooling_sample_id), "")
        return ""
    def get_test_sample_id(self, obj):
        """质控样本统一显示为 PTxxxx-QC（2026-10-20 用户确认口径）。"""
        tid = None
        if obj.case_sample_ids:
            cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs:
                tid = cs.test_sample_id
        if tid and getattr(obj, "is_qc", False) and not str(tid).endswith("-QC"):
            return "%s-QC" % tid
        return tid

    def get_experiment_sample_type(self, obj):
        if getattr(obj, "experiment_sample_type", ""):
            return obj.experiment_sample_type
        if obj.source_preprocessing_sample_id:
            pp = NipptPreProcessingSample.objects.filter(id=obj.source_preprocessing_sample_id).first()
            if pp:
                if "BLOOD" in obj.category:
                    return "BLOOD"
                if pp.experiment_sample_type:
                    return pp.experiment_sample_type
        # 兜底（历史数据 src_pp 缺失时）：
        # MALE_OTHER：按 csids 找到前处理记录的 experiment_sample_type；再退回 cs.sample_source
        if "BLOOD" in obj.category:
            return "BLOOD"
        if obj.case_sample_ids:
            for cid in obj.case_sample_ids:
                for cand in NipptPreProcessingSample.objects.filter(case_sample_ids__contains=[str(cid)]).order_by("-created_at")[:1]:
                    if cand.experiment_sample_type:
                        return cand.experiment_sample_type
            cs0 = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs0:
                return cs0.sample_source or ""
        return ""

    def get_receipt_location(self, obj):
        return sample_receipt_location(obj)


class NipptExtractionBatchListSerializer(serializers.ModelSerializer):
    sample_count = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()

    receipt_location = serializers.SerializerMethodField()
    photos_pending = serializers.SerializerMethodField()

    class Meta:
        model = NipptExtractionBatch
        fields = ["id", "batch_number", "status", "status_display", "sample_count",
                  "female_count", "male_blood_count", "male_other_count",
                  "created_by", "operator_name", "reviewer", "created_at", "updated_at", "receipt_location", "photos_pending",
        ]
        read_only_fields = ["id", "batch_number", "created_at", "updated_at"]

    def get_sample_count(self, obj): return obj.samples.count()
    def get_female_count(self, obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self, obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self, obj): return obj.samples.filter(category="MALE_OTHER").count()

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)

    def get_photos_pending(self, obj):
        """已完成但缺实验照片（任一侧有样本却无照片）→ 前端显示「📷 待补照片」提醒"""
        if obj.status != "COMPLETED":
            return False
        ed = obj.extraction_data or {}
        cats = {}
        for s_obj in obj.samples.all():
            cats[s_obj.category] = cats.get(s_obj.category, 0) + 1
        if cats.get("FEMALE_BLOOD") and not (ed.get("photos_female") or []):
            return True
        if (cats.get("MALE_BLOOD") or cats.get("MALE_OTHER")) and not (ed.get("photos_male") or []):
            return True
        return False

class NipptExtractionBatchDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    female_samples = serializers.SerializerMethodField()
    male_blood_samples = serializers.SerializerMethodField()
    male_other_samples = serializers.SerializerMethodField()

    receipt_location = serializers.SerializerMethodField()
    photos_pending = serializers.SerializerMethodField()

    class Meta:
        model = NipptExtractionBatch
        fields = ["id", "batch_number", "status", "status_display",
                  "sample_count", "female_count", "male_blood_count", "male_other_count",
                  "female_samples", "male_blood_samples", "male_other_samples",
                  "extraction_data", "created_by", "operator_name", "reviewer", "created_at", "updated_at", "receipt_location", "photos_pending",
        ]
        read_only_fields = ["id", "batch_number", "created_at", "updated_at"]

    def get_sample_count(self, obj): return obj.samples.count()
    def get_female_count(self, obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self, obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self, obj): return obj.samples.filter(category="MALE_OTHER").count()
    def get_female_samples(self, obj):
        qs = obj.samples.filter(category="FEMALE_BLOOD")
        # 仅未完成批次按 PT 编号排序；已完成批次保持数据库自然顺序（历史孔板图不变）
        if obj.status != "COMPLETED":
            qs = qs.order_by(Length("case__pt_number"), "case__pt_number", "patient_name")
        return NipptExtractionSampleSerializer(qs, many=True).data
    def get_male_blood_samples(self, obj):
        qs = obj.samples.filter(category="MALE_BLOOD")
        # 仅未完成批次按 PT 编号排序；已完成批次保持数据库自然顺序（历史孔板图不变）
        if obj.status != "COMPLETED":
            qs = qs.order_by(Length("case__pt_number"), "case__pt_number", "patient_name")
        return NipptExtractionSampleSerializer(qs, many=True).data
    def get_male_other_samples(self, obj):
        qs = obj.samples.filter(category="MALE_OTHER")
        # 仅未完成批次按 PT 编号排序；已完成批次保持数据库自然顺序（历史孔板图不变）
        if obj.status != "COMPLETED":
            qs = qs.order_by(Length("case__pt_number"), "case__pt_number", "patient_name")
        return NipptExtractionSampleSerializer(qs, many=True).data

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)

    def get_photos_pending(self, obj):
        """已完成但缺实验照片（任一侧有样本却无照片）→ 前端显示「📷 待补照片」提醒"""
        if obj.status != "COMPLETED":
            return False
        ed = obj.extraction_data or {}
        cats = {}
        for s_obj in obj.samples.all():
            cats[s_obj.category] = cats.get(s_obj.category, 0) + 1
        if cats.get("FEMALE_BLOOD") and not (ed.get("photos_female") or []):
            return True
        if (cats.get("MALE_BLOOD") or cats.get("MALE_OTHER")) and not (ed.get("photos_male") or []):
            return True
        return False

# ── 2026-11-20：建批次防重（同一批样本不能建两次）──────────────────────────
NIPPT_DUP_WINDOW_MINUTES = 10


def nippt_batch_sample_set(batch):
    ids = set()
    for sp in batch.samples.all():
        for cid in (sp.case_sample_ids or []):
            ids.add(str(cid))
    return ids


def nippt_find_identical_batch(model, sample_set):
    """同阶段 10 分钟内、样本集合完全相同的 DRAFT/IN_PROGRESS 批次 → 幂等返回它。

    用于吃掉「接口慢 + 用户连点」「两个标签页同时点」「前端重试」造成的重复提交：
    命中时直接返回已有批次，不新建、不重复扣血浆管。
    """
    from datetime import timedelta
    from django.utils import timezone as _tz
    if not sample_set:
        return None
    since = _tz.now() - timedelta(minutes=NIPPT_DUP_WINDOW_MINUTES)
    for b in model.objects.filter(status__in=["DRAFT", "IN_PROGRESS"], created_at__gte=since).order_by("-created_at"):
        if nippt_batch_sample_set(b) == sample_set:
            return b
    return None


def nippt_find_overlap_batch(model, sample_set):
    """同阶段已有 DRAFT/IN_PROGRESS 批次里出现过的样本 → (批次, 重叠数)。"""
    if not sample_set:
        return None, 0
    for b in model.objects.filter(status__in=["DRAFT", "IN_PROGRESS"]).order_by("-created_at"):
        n = len(nippt_batch_sample_set(b) & sample_set)
        if n:
            return b, n
    return None, 0


class NipptExtractionBatchCreateSerializer(serializers.ModelSerializer):
    case_sample_ids = serializers.ListField(child=serializers.CharField(), write_only=True)
    qc_sample_id = serializers.UUIDField(required=False, allow_null=True, write_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["idempotent"] = bool(getattr(instance, "_nippt_idempotent", False))
        return data

    class Meta:
        model = NipptExtractionBatch
        fields = ["id", "batch_number", "status", "case_sample_ids", "qc_sample_id"]
        read_only_fields = ["id", "batch_number"]

    def create(self, validated_data):
        request = self.context["request"]
        case_sample_ids = validated_data.pop("case_sample_ids", [])
        qc_sample_id = validated_data.pop("qc_sample_id", None)
        # 2026-11-20：防重复提交（双击/多窗口/网络重放）——相同样本集合只建一个批次
        _set = {str(x) for x in case_sample_ids}
        _same = nippt_find_identical_batch(NipptExtractionBatch, _set)
        if _same is not None:
            _same._nippt_idempotent = True
            return _same
        _prev, _n = nippt_find_overlap_batch(NipptExtractionBatch, _set)
        if _prev is not None:
            raise serializers.ValidationError({
                "case_sample_ids": "这些样本已在待处理批次 %s（%d 个）里，请先完成或删除它"
                                   % (_prev.batch_number, _n)})
        with transaction.atomic():
            batch_number = NipptExtractionBatch.generate_batch_number()
            batch = NipptExtractionBatch.objects.create(batch_number=batch_number, status="DRAFT", created_by=request.user)
            css = CaseSample.objects.filter(id__in=case_sample_ids).select_related("case", "sample")
            groups = {}
            for cs in css:
                if cs.role == "MOTHER": cat = "FEMALE_BLOOD"
                elif cs.effective_sample_type == "BLOOD": cat = "MALE_BLOOD"
                else: cat = "MALE_OTHER"
                key = (str(cs.case_id), cs.sample.patient_name, cat)
                if key not in groups: groups[key] = {"case": cs.case, "ids": [], "role": cs.role}
                groups[key]["ids"].append(str(cs.id))
            for (_, name, cat), gdata in groups.items():
                pp_sample = None
                for pp in NipptPreProcessingSample.objects.filter(
                    batch__status="COMPLETED", qc_status="PASS"
                ).order_by("-created_at"):
                    if pp.case_sample_ids and any(cid in pp.case_sample_ids for cid in gdata["ids"]):
                        pp_sample = pp; break
                kwargs = {"batch": batch, "case": gdata["case"], "patient_name": name,
                          "role": gdata["role"], "category": cat, "case_sample_ids": gdata["ids"]}
                if pp_sample:
                    if pp_sample.plasma_volume: kwargs["plasma_volume"] = pp_sample.plasma_volume
                    kwargs["aliquot_tubes"] = pp_sample.aliquot_tubes
                    kwargs["source_preprocessing_sample_id"] = pp_sample.id
                    kwargs["experiment_sample_type"] = pp_sample.experiment_sample_type or ""
                es = NipptExtractionSample.objects.create(**kwargs)
                for cid in kwargs.get("case_sample_ids", []):
                    WorkflowLog.objects.update_or_create(
                        case_sample_id=cid, stage="EXTRACTION", action="ENTER",
                        batch_number=batch.batch_number,
                        defaults={"batch_sample_id": str(es.id), "operator": request.user})
                if pp_sample:
                    NipptPreProcessingSample.objects.filter(id=pp_sample.id).update(aliquot_tubes=F('aliquot_tubes') - 1)
                    if pp_sample.role == "MOTHER":
                        NipptPlasmaTubeLog.objects.create(
                            case=pp_sample.case,
                            case_sample_id=(pp_sample.case_sample_ids or [None])[0],
                            before_count=pp_sample.aliquot_tubes, after_count=max(0, pp_sample.aliquot_tubes - 1),
                            reason="提取使用", batch_number=batch.batch_number, operator=request.user,
                        )
            if qc_sample_id:
                qc = NipptPreProcessingSample.objects.filter(id=qc_sample_id).first()
                if qc:
                    NipptExtractionSample.objects.create(batch=batch, case=qc.case, patient_name=qc.patient_name+" (QC)",
                        role="MOTHER", category="FEMALE_BLOOD", case_sample_ids=qc.case_sample_ids,
                        source_preprocessing_sample_id=qc.id, aliquot_tubes=qc.aliquot_tubes, is_qc=True,
                        experiment_sample_type=(qc.experiment_sample_type or ""))
                    NipptPreProcessingSample.objects.filter(id=qc.id).update(aliquot_tubes=F('aliquot_tubes') - 1)
                    NipptPlasmaTubeLog.objects.create(
                        case=qc.case,
                        case_sample_id=(qc.case_sample_ids or [None])[0],
                        before_count=qc.aliquot_tubes, after_count=max(0, qc.aliquot_tubes - 1),
                        reason="质控使用", batch_number=batch.batch_number, operator=request.user,
                    )
            # 进入提取批次：更新工作流阶段（失败重处理样本恢复"提取中"显示）
            if case_sample_ids:
                CaseSample.objects.filter(id__in=case_sample_ids).update(workflow_stage="EXTRACTION")
                from .models import sync_case_status_for_samples
                sync_case_status_for_samples(case_sample_ids)
        return batch


# ══════════════════════════════════════════
# NIPPT Library Prep (文库构建)
# ══════════════════════════════════════════

from .models import NipptLibraryBatch, NipptLibrarySample

class NipptLibrarySampleSerializer(serializers.ModelSerializer):
    test_sample_id = serializers.SerializerMethodField()
    experiment_sample_type = serializers.SerializerMethodField()
    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptLibrarySample
        fields = "__all__"
        read_only_fields = ["id", "created_at"]
    def get_index(self, obj):
        if obj.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=obj.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(str(obj.source_pooling_sample_id), "")
        return ""
    def get_test_sample_id(self, obj):
        if obj.case_sample_ids:
            cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs: return cs.test_sample_id
        return None
    def get_experiment_sample_type(self, obj):
        if obj.source_extraction_sample_id:
            es = NipptExtractionSample.objects.filter(id=obj.source_extraction_sample_id).first()
            if es:
                if "BLOOD" in obj.category: return "BLOOD"
                return getattr(es, 'experiment_sample_type', '') or ''
        return ''

    def get_receipt_location(self, obj):
        return sample_receipt_location(obj)


class NipptLibraryBatchListSerializer(serializers.ModelSerializer):
    sample_count = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    receipt_location = serializers.SerializerMethodField()

    photos_pending = serializers.SerializerMethodField()

    class Meta:
        model = NipptLibraryBatch
        fields = ["id","batch_number","status","status_display","sample_count","female_count","male_blood_count","male_other_count","created_by", "operator_name", "reviewer","created_at","updated_at", "receipt_location", "photos_pending",
        ]
        read_only_fields = ["id","batch_number","created_at","updated_at"]
    def get_sample_count(self,obj): return obj.samples.count()
    def get_female_count(self,obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self,obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self,obj): return obj.samples.filter(category="MALE_OTHER").count()

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)

    def get_photos_pending(self, obj):
        return _nippt_library_photos_pending(obj)


def _nippt_library_photos_pending(batch):
    """已完成但缺实验照片 → 前端显示「📷 待补照片」。

    厦门 = 合并记录（单套照片，photos_female/male/legacy 任一有即算有）；
    香港 = 男女各自一套。只提示、不阻断完成。
    """
    if batch.status != "COMPLETED":
        return False
    ld = batch.library_data or {}
    legacy = ld.get("photos") if isinstance(ld.get("photos"), list) else []
    pf = ld.get("photos_female") if isinstance(ld.get("photos_female"), list) else []
    pm = ld.get("photos_male") if isinstance(ld.get("photos_male"), list) else []
    is_xm = (ld.get("region") or "XIAMEN") == "XIAMEN"

    cats = {}
    for row in batch.samples.all():
        cats[row.category] = cats.get(row.category, 0) + 1
    has_f = bool(cats.get("FEMALE_BLOOD"))
    has_m = bool(cats.get("MALE_BLOOD") or cats.get("MALE_OTHER"))

    if is_xm:
        return (has_f or has_m) and not (pf or pm or legacy)
    if has_f and not (pf or legacy):
        return True
    if has_m and not (pm or legacy):
        return True
    return False


class NipptLibraryBatchDetailSerializer(serializers.ModelSerializer):
    photos_pending = serializers.SerializerMethodField()

    def get_photos_pending(self, obj):
        return _nippt_library_photos_pending(obj)

    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    female_samples = serializers.SerializerMethodField()
    male_blood_samples = serializers.SerializerMethodField()
    male_other_samples = serializers.SerializerMethodField()
    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptLibraryBatch
        fields = ["id","batch_number","status","status_display","sample_count","female_count","male_blood_count","male_other_count","female_samples","male_blood_samples","male_other_samples","library_data","created_by", "operator_name", "reviewer","created_at","updated_at", "receipt_location", "photos_pending",
        ]
        read_only_fields = ["id","batch_number","created_at","updated_at"]
    def get_sample_count(self,obj): return obj.samples.count()
    def get_female_count(self,obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self,obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self,obj): return obj.samples.filter(category="MALE_OTHER").count()
    def get_female_samples(self,obj): return NipptLibrarySampleSerializer(obj.samples.filter(category="FEMALE_BLOOD").order_by(Length("case__pt_number"), "case__pt_number", "patient_name"), many=True).data
    def get_male_blood_samples(self,obj): return NipptLibrarySampleSerializer(obj.samples.filter(category="MALE_BLOOD").order_by(Length("case__pt_number"), "case__pt_number", "patient_name"), many=True).data
    def get_male_other_samples(self,obj): return NipptLibrarySampleSerializer(obj.samples.filter(category="MALE_OTHER").order_by(Length("case__pt_number"), "case__pt_number", "patient_name"), many=True).data

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)


class NipptLibraryBatchCreateSerializer(serializers.ModelSerializer):
    case_sample_ids = serializers.ListField(child=serializers.CharField(), write_only=True, required=False, default=list)
    qc_source_ids = serializers.ListField(child=serializers.CharField(), write_only=True, required=False, default=list)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["idempotent"] = bool(getattr(instance, "_nippt_idempotent", False))
        return data
    class Meta:
        model = NipptLibraryBatch
        fields = ["id","batch_number","status","case_sample_ids","qc_source_ids"]
        read_only_fields = ["id","batch_number"]
    def create(self, validated_data):
        request = self.context["request"]
        case_sample_ids = validated_data.pop("case_sample_ids",[])
        qc_source_ids = validated_data.pop("qc_source_ids", [])
        # 2026-11-20：防重复提交（与提取同一口径）
        _set = {str(x) for x in case_sample_ids}
        _same = nippt_find_identical_batch(NipptLibraryBatch, _set)
        if _same is not None:
            _same._nippt_idempotent = True
            return _same
        _prev, _n = nippt_find_overlap_batch(NipptLibraryBatch, _set)
        if _prev is not None:
            raise serializers.ValidationError({
                "case_sample_ids": "这些样本已在待处理批次 %s（%d 个）里，请先完成或删除它"
                                   % (_prev.batch_number, _n)})
        with transaction.atomic():
            batch_number = NipptLibraryBatch.generate_batch_number()
            batch = NipptLibraryBatch.objects.create(batch_number=batch_number, status="DRAFT", created_by=request.user)
            css = CaseSample.objects.filter(id__in=case_sample_ids).select_related("case","sample").order_by(Length("case__pt_number"), "case__pt_number", "sample__patient_name")
            es_map = {}
            for es in NipptExtractionSample.objects.filter(batch__status="COMPLETED", qc_status="PASS"):
                if es.case_sample_ids:
                    for cid in es.case_sample_ids: es_map[cid] = es
            groups = {}
            for cs in css:
                if cs.role == "MOTHER": cat = "FEMALE_BLOOD"
                elif cs.effective_sample_type == "BLOOD": cat = "MALE_BLOOD"
                else: cat = "MALE_OTHER"
                key = (str(cs.case_id), cs.sample.patient_name, cat)
                if key not in groups: groups[key] = {"case":cs.case,"ids":[],"role":cs.role}
                groups[key]["ids"].append(str(cs.id))
            for (_,name,cat), gdata in groups.items():
                es = None
                for cid in gdata["ids"]:
                    if cid in es_map: es = es_map[cid]; break
                kwargs = {"batch":batch,"case":gdata["case"],"patient_name":name,"role":gdata["role"],"category":cat,"case_sample_ids":gdata["ids"]}
                if es: kwargs["source_extraction_sample_id"] = es.id
                ls = NipptLibrarySample.objects.create(**kwargs)
                for cid in kwargs.get("case_sample_ids", []):
                    WorkflowLog.objects.update_or_create(
                        case_sample_id=cid, stage="LIBRARY_PREP", action="ENTER",
                        batch_number=batch.batch_number,
                        defaults={"batch_sample_id": str(ls.id), "operator": request.user})
            # ── QC 行（2026-10-20）：独立成行、带 is_qc、不写 WorkflowLog、不动 case 阶段 ──
            for _es in NipptExtractionSample.objects.filter(id__in=qc_source_ids, is_qc=True).select_related("case"):
                NipptLibrarySample.objects.create(
                    batch=batch, case=_es.case, patient_name=_es.patient_name,
                    role="MOTHER", category="FEMALE_BLOOD",
                    case_sample_ids=_es.case_sample_ids or [],
                    source_extraction_sample_id=_es.id, is_qc=True,
                )
            # 进入建库批次：更新工作流阶段（失败重处理样本恢复"建库中"显示）
            if case_sample_ids:
                CaseSample.objects.filter(id__in=case_sample_ids).update(workflow_stage="LIBRARY_PREP")
                from .models import sync_case_status_for_samples
                sync_case_status_for_samples(case_sample_ids)
        return batch


from .models import NipptPoolingBatch, NipptPoolingSample

class NipptPoolingSampleSerializer(serializers.ModelSerializer):
    test_sample_id = serializers.SerializerMethodField()
    experiment_sample_type = serializers.SerializerMethodField()
    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptPoolingSample
        fields = "__all__"
        read_only_fields = ["id", "created_at"]
    def get_index(self, obj):
        if obj.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=obj.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(str(obj.source_pooling_sample_id), "")
        return ""
    def get_test_sample_id(self, obj):
        if obj.case_sample_ids:
            cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs: return cs.test_sample_id
        return None
    def get_experiment_sample_type(self, obj):
        if "BLOOD" in obj.category: return "BLOOD"
        if obj.source_library_sample_id:
            ls = NipptLibrarySample.objects.filter(id=obj.source_library_sample_id).first()
            if ls and ls.source_extraction_sample_id:
                es = NipptExtractionSample.objects.filter(id=ls.source_extraction_sample_id).first()
                if es:
                    if es.source_preprocessing_sample_id:
                        pp = NipptPreProcessingSample.objects.filter(id=es.source_preprocessing_sample_id).first()
                        if pp and pp.experiment_sample_type: return pp.experiment_sample_type
                    if es.experiment_sample_type: return es.experiment_sample_type
        return ''

    def get_receipt_location(self, obj):
        return sample_receipt_location(obj)


# ── NIPPT Pooling：mix 分组与样本分配（写杂交 与 展示待选 mix 共用同一逻辑）──
NIPPT_POOL_MAX_PER_GROUP = 34


def nippt_pool_mix_groups(pb, pd=None):
    """返回 Pooling 批次的 mix 分组 [{"female": n, "male": n}, ...]（目标数）。

    **manual_alloc 优先**（用户手动分组，决定 mix 个数与各组目标数）；
    没有 manual_alloc 时，只对 qc_status="PASS" 的样本按 ≤34/组 均摊。
    """
    pd = pd if pd is not None else (pb.pooling_data or {})
    raw = pd.get("manual_alloc") or []
    if raw:
        out = []
        for g in raw:
            try:
                out.append({"female": int(g.get("female", 0) or 0),
                            "male": int(g.get("male", 0) or 0)})
            except (TypeError, ValueError):
                out.append({"female": 0, "male": 0})
        if out:
            return out
    pass_qs = pb.samples.filter(qc_status="PASS")
    f_all = pass_qs.filter(category="FEMALE_BLOOD").count()
    m_all = pass_qs.count() - f_all
    total = f_all + m_all
    if total <= 0:
        return []
    num = 1 if total <= NIPPT_POOL_MAX_PER_GROUP else (total + NIPPT_POOL_MAX_PER_GROUP - 1) // NIPPT_POOL_MAX_PER_GROUP
    out = []
    fr, mr = f_all, m_all
    for g in range(num):
        rg = num - g
        tf = -(-fr // rg) if rg > 0 else fr
        tm = -(-mr // rg) if rg > 0 else mr
        out.append({"female": tf, "male": tm})
        fr -= tf
        mr -= tm
    return out


def _nippt_group_lane(lane, groups, gi, override, gender_key):
    """确定性分组取样本：① mixOverride 指定到本组的优先 ② 其余按顺序填各组缺口。"""
    n = len(groups)
    if not (0 <= gi < n):
        return []
    buckets = [[] for _ in range(n)]
    rest = []
    for s in lane:
        mo = override.get(str(s.id))
        if mo and 1 <= mo <= n:
            buckets[mo - 1].append(s)
        else:
            rest.append(s)
    ri = 0
    for g in range(n):
        target = (groups[g].get(gender_key, 0) or 0)
        need = max(0, target - len(buckets[g]))
        take = rest[ri:ri + need]
        buckets[g].extend(take)
        ri += len(take)
    return buckets[gi]


def _nippt_ordered_lane(qs, pd):
    """按 pooling_data.rows[] 的顺序返回样本。

    rows 的顺序就是操作者在 Pooling 页看到并操作的顺序（保存时写入），
    用它统一前后端的「分配输入顺序」，避免后端按 patient_name 排序导致的 mix 分配漂移。
    未出现在 rows 中的样本（如后补的）排在最后，保持稳定。
    """
    items = list(qs)
    order = {}
    for _i, _r in enumerate(pd.get("rows") or []):
        if _r.get("id"):
            order[str(_r["id"])] = _i
    if not order:
        return items
    items.sort(key=lambda s: order.get(str(s.id), len(order)))
    return items


def nippt_pool_mix_lanes(pb, pd=None):
    """返回每个 mix 实际参与杂交的样本：[(female_list, male_list), ...]。

    只取 qc_status="PASS" 的样本（FAIL 样本停在 Pooling，不进杂交）。
    与 advance_batch 写入杂交用的是同一套分配，二者必然一致。
    """
    pd = pd if pd is not None else (pb.pooling_data or {})
    groups = nippt_pool_mix_groups(pb, pd)
    if not groups:
        return []
    override = {}
    for _r in (pd.get("rows") or []):
        if _r.get("id") and _r.get("mixOverride"):
            try:
                override[str(_r.get("id"))] = int(_r.get("mixOverride"))
            except (TypeError, ValueError):
                pass
    f_lane = _nippt_ordered_lane(pb.samples.filter(category="FEMALE_BLOOD", qc_status="PASS"), pd)
    m_lane = _nippt_ordered_lane(pb.samples.filter(category__in=["MALE_BLOOD", "MALE_OTHER"], qc_status="PASS"), pd)
    return [(_nippt_group_lane(f_lane, groups, gi, override, "female"),
             _nippt_group_lane(m_lane, groups, gi, override, "male"))
            for gi in range(len(groups))]



class NipptPoolingBatchListSerializer(serializers.ModelSerializer):
    sample_count = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptPoolingBatch
        fields = ["id","batch_number","status","status_display","sample_count","female_count","male_blood_count","male_other_count","created_by", "operator_name", "reviewer","created_at","updated_at", "receipt_location",
        ]
        read_only_fields = ["id","batch_number","created_at","updated_at"]
    def get_sample_count(self,obj): return obj.samples.count()
    def get_female_count(self,obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self,obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self,obj): return obj.samples.filter(category="MALE_OTHER").count()

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)


class NipptPoolingBatchDetailSerializer(serializers.ModelSerializer):
    library_plate = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    female_samples = serializers.SerializerMethodField()
    male_blood_samples = serializers.SerializerMethodField()
    male_other_samples = serializers.SerializerMethodField()
    library_index_map = serializers.SerializerMethodField()
    library_conc_map = serializers.SerializerMethodField()
    receipt_location = serializers.SerializerMethodField()

    class Meta:
        model = NipptPoolingBatch
        fields = ["id","batch_number","status","status_display","sample_count","female_count","male_blood_count","male_other_count","female_samples","male_blood_samples","male_other_samples","pooling_data","library_plate","library_index_map","library_conc_map","created_by", "operator_name", "reviewer","created_at","updated_at", "receipt_location",
        ]
        read_only_fields = ["id","batch_number","created_at","updated_at"]
    def get_sample_count(self,obj): return obj.samples.count()
    def get_female_count(self,obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self,obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self,obj): return obj.samples.filter(category="MALE_OTHER").count()
    def get_female_samples(self,obj): return NipptPoolingSampleSerializer(obj.samples.filter(category="FEMALE_BLOOD"), many=True).data
    def get_male_blood_samples(self,obj): return NipptPoolingSampleSerializer(obj.samples.filter(category="MALE_BLOOD"), many=True).data
    def get_male_other_samples(self,obj): return NipptPoolingSampleSerializer(obj.samples.filter(category="MALE_OTHER"), many=True).data
    def get_library_conc_map(self, obj):
        """2026-11-06：建库模块「浓度板」录入的浓度 → 供 Pooling 作默认值（仅当 Pooling 还没填时用）。
        返回 {PT(vgId): 浓度}；另附「去 _R/_T 后缀」的别名，兼容 PT 改名的情况。
        """
        import re as _re

        out = {}
        seen_batches = set()

        def take(plate):
            if not plate or not isinstance(plate, list):
                return
            for row in plate:
                if not isinstance(row, list):
                    continue
                for cell in row:
                    if not isinstance(cell, dict):
                        continue
                    vg = str(cell.get("vgId") or "").strip()
                    c = cell.get("conc")
                    if vg and isinstance(c, (int, float)):
                        # 同一 PT 多条时存列表（与 index_map 同口径）
                        _prev = out.get(vg)
                        if _prev is None:
                            out[vg] = float(c)
                        else:
                            _lst = _prev if isinstance(_prev, list) else [_prev]
                            if float(c) not in _lst:
                                _lst.append(float(c))
                            out[vg] = _lst

        def any_plate(val):
            if not val:
                return
            if (isinstance(val, list) and val and isinstance(val[0], list)
                    and val[0] and isinstance(val[0][0], list)):
                for g in val:
                    take(g)
            else:
                take(val)

        for sp in obj.samples.all():
            if not sp.source_library_sample_id:
                continue
            ls = NipptLibrarySample.objects.filter(id=sp.source_library_sample_id).first()
            if not ls or not ls.batch or ls.batch.id in seen_batches:
                continue
            seen_batches.add(ls.batch.id)
            ld = ls.batch.library_data or {}
            for k in ("xiamen_plates", "xiamen_plate", "female_plates", "female_plate",
                      "male_plates", "male_plate"):
                any_plate(ld.get(k))

        # PT 改名兜底：去掉 _R{n}/_T{n} 后同名且浓度一致的，作为别名
        for vg, c in list(out.items()):
            base = _re.sub(r"_(R|T)\d+$", "", vg)
            if base != vg:
                out.setdefault(base, c)
        return out

    def get_library_index_map(self, obj):
        index_map = {}
        seen_batches = set()
        for sp in obj.samples.all():
            if not sp.source_library_sample_id:
                continue
            ls = NipptLibrarySample.objects.filter(id=sp.source_library_sample_id).first()
            if not ls or not ls.batch.library_data or ls.batch.id in seen_batches:
                continue
            seen_batches.add(ls.batch.id)
            ld = ls.batch.library_data

            def extract_from_plate(plate):
                if not plate: return
                for row in plate:
                    for cell in row:
                        if isinstance(cell, dict) and cell.get("vgId") and cell.get("index"):
                            # 2026-11-09：同一 PT 可能有多条（同一人不同类型样本，如 精斑+毛发），
                            # 孔位号不能互相覆盖 → 重复时存成列表，前端按行顺序依次取用
                            _vg, _ix = cell["vgId"], str(cell["index"])
                            _prev = index_map.get(_vg)
                            if _prev is None:
                                index_map[_vg] = _ix
                            else:
                                _lst = _prev if isinstance(_prev, list) else [_prev]
                                if _ix not in _lst:
                                    _lst.append(_ix)
                                index_map[_vg] = _lst

            def extract_any(val):
                """兼容单板(8x12)与多板数组([8x12, ...])——2026-10-14 建库自动增板。

                板数组优先（含全部板）；旧批次只有单板键时按单板处理。
                """
                if not val:
                    return
                if (isinstance(val, list) and val and isinstance(val[0], list)
                        and val[0] and isinstance(val[0][0], list)):
                    for g in val:
                        extract_from_plate(g)
                else:
                    extract_from_plate(val)

            extract_any(ld.get("xiamen_plates") or ld.get("xiamen_plate"))
            extract_any(ld.get("female_plates") or ld.get("female_plate"))
            extract_any(ld.get("male_plates") or ld.get("male_plate"))
            # ── 合并行的孔位别名（2026-10-21）──
            # 同一建库行可能携带多个 case_sample（如母亲主样本 + 补送样本，PT 号不同）。
            # 孔位是按当时显示的 PT 号登记的，若 Pooling 行显示的是另一个 PT，索引会查不到。
            # 这里把「该行任一 PT 的孔位」也挂到显示用的 PT 上，避免出现空 Index / × 提示。
            try:
                for _sp in obj.samples.all():
                    if not _sp.case_sample_ids or not _sp.source_library_sample_id:
                        continue
                    _css = list(CaseSample.objects.filter(id__in=_sp.case_sample_ids))
                    _pts = [c.test_sample_id for c in _css if c.test_sample_id]
                    if not _pts:
                        continue
                    _hit = next((index_map[p] for p in _pts if index_map.get(p)), "")
                    if _hit:
                        for p in _pts:
                            index_map.setdefault(p, _hit)
            except Exception:
                pass

        # ── PT 改名兼容（2026-11-03）──
        # 建库板面 cell.vgId 存的是「建库当时的 PT 字符串」，之后 PT 可能变化
        # （重采 R / 重做 T / 编号修正）。精确匹配不到时，去掉 _R{n}/_T{n} 后缀再试一次；
        # 只有唯一命中才采用，避免把别的样本的 Index 张冠李戴。
        if index_map:
            import re as _re
            def _strip_sfx(v):
                return _re.sub(r"_(R|T)\d+$", "", (v or "").strip())

            _norm = {}
            for _vg, _ix in index_map.items():
                # 2026-11-09：同一 PT 多条时 _ix 是列表，逐个展开（直接 add(list) 会 TypeError）
                if not _ix:
                    continue
                for _one in (_ix if isinstance(_ix, list) else [_ix]):
                    if _one:
                        _norm.setdefault(_strip_sfx(_vg), set()).add(str(_one))
            _cs_ids = []
            for _sp in obj.samples.all():
                _cs_ids.extend(_sp.case_sample_ids or [])
            _pt_by_id = {
                str(_cid): _pt
                for _cid, _pt in CaseSample.objects.filter(id__in=_cs_ids)
                    .values_list("id", "test_sample_id")
            }
            for _sp in obj.samples.all():
                _pts = [_pt_by_id.get(c) for c in (_sp.case_sample_ids or [])]
                _pts = [p for p in _pts if p]
                if not _pts or any(p in index_map for p in _pts):
                    continue
                _cand = set()
                for p in _pts:
                    _cand |= _norm.get(_strip_sfx(p), set())
                if len(_cand) == 1:
                    _idx = _cand.pop()
                    for p in _pts:
                        index_map[p] = _idx
        return index_map

    def get_library_plate(self, obj):
        first = obj.samples.first()
        if first and first.source_library_sample_id:
            ls = NipptLibrarySample.objects.filter(id=first.source_library_sample_id).first()
            if ls and ls.batch.library_data:
                ld = ls.batch.library_data
                # 保持旧的「单块板」返回形状（多板取第 1 块）——2026-10-14
                _xp = ld.get("xiamen_plates") or ld.get("xiamen_plate")
                if _xp: return (_xp[0] if isinstance(_xp, list) and _xp and isinstance(_xp[0], list) and _xp[0] and isinstance(_xp[0][0], list) else _xp)
                _fp = ld.get("female_plates") or ld.get("female_plate")
                if _fp: return (_fp[0] if isinstance(_fp, list) and _fp and isinstance(_fp[0], list) and _fp[0] and isinstance(_fp[0][0], list) else _fp)
                _mp = ld.get("male_plates") or ld.get("male_plate")
                if _mp: return (_mp[0] if isinstance(_mp, list) and _mp and isinstance(_mp[0], list) and _mp[0] and isinstance(_mp[0][0], list) else _mp)
        return []

    def get_receipt_location(self, obj):
        return batch_receipt_location(obj)


def _is_sup_case_sample(case_sample_id):
    """补送样本（samples.sample_id 含 -SUP-）→ True；用于让主样本排在 case_sample_ids 前面。"""
    try:
        cs = CaseSample.objects.select_related("sample").filter(id=case_sample_id).first()
        return bool(cs and "-SUP-" in (cs.sample.sample_id or ""))
    except Exception:
        return False


class NipptPoolingBatchCreateSerializer(serializers.ModelSerializer):
    case_sample_ids = serializers.ListField(child=serializers.CharField(), write_only=True, required=False, default=list)
    qc_source_ids = serializers.ListField(child=serializers.CharField(), write_only=True, required=False, default=list)
    class Meta:
        model = NipptPoolingBatch
        fields = ["id","batch_number","status","case_sample_ids","qc_source_ids"]
        read_only_fields = ["id","batch_number"]
    def create(self, validated_data):
        request = self.context["request"]
        case_sample_ids = validated_data.pop("case_sample_ids",[])
        qc_source_ids = validated_data.pop("qc_source_ids", [])
        with transaction.atomic():
            batch_number = NipptPoolingBatch.generate_batch_number()
            batch = NipptPoolingBatch.objects.create(batch_number=batch_number, status="DRAFT", created_by=request.user)
            # 防御：已被重做取代的失效样本即使被传进来也不建行（候选列表已过滤）
            css = CaseSample.objects.filter(id__in=case_sample_ids, is_active=True).select_related("case","sample")
            ls_map = {}
            for ls in NipptLibrarySample.objects.filter(batch__status="COMPLETED", qc_status="PASS"):
                if ls.case_sample_ids:
                    for cid in ls.case_sample_ids: ls_map[cid] = ls
            groups = {}
            _cat_of = {}
            for cs in css:
                if cs.role == "MOTHER": cat = "FEMALE_BLOOD"
                elif cs.effective_sample_type == "BLOOD": cat = "MALE_BLOOD"
                else: cat = "MALE_OTHER"
                # 2026-10-21：按「来源建库行」分组 —— 建库阶段把同一人同类别的多个样本合并成一行时，
                # Pooling 必须也是 1 行（否则同一份建库产物被拆成多行、重复 Pooling）。
                # 仅在没有建库行时回退按 (case, 姓名, 类别, PT) 分组。
                _ls = ls_map.get(str(cs.id))
                key = ("LS", str(_ls.id)) if _ls else ("CS", str(cs.case_id), cs.sample.patient_name, cat, cs.test_sample_id or "")
                _cat_of[key] = (cs.case, cs.sample.patient_name, cat, cs.role)
                if key not in groups: groups[key] = {"case":cs.case,"ids":[],"role":cs.role}
                groups[key]["ids"].append(str(cs.id))
            # 主样本排前（-SUP- 补送样本排后）：详情/索引按 case_sample_ids[0] 取 PT 号
            for g in groups.values():
                g["ids"].sort(key=lambda cid: (1 if _is_sup_case_sample(cid) else 0, cid))
            for key, gdata in groups.items():
                _c, name, cat, _r = _cat_of[key]
                ls = None
                for cid in gdata["ids"]:
                    if cid in ls_map: ls = ls_map[cid]; break
                kwargs = {"batch":batch,"case":gdata["case"],"patient_name":name,"role":gdata["role"],"category":cat,"case_sample_ids":gdata["ids"]}
                if ls: kwargs["source_library_sample_id"] = ls.id
                ps = NipptPoolingSample.objects.create(**kwargs)
                for cid in kwargs.get("case_sample_ids", []):
                    WorkflowLog.objects.update_or_create(
                        case_sample_id=cid, stage="POOLING", action="ENTER",
                        batch_number=batch.batch_number,
                        defaults={"batch_sample_id": str(ps.id), "operator": request.user})
            # ── QC 行：来自建库批次的质控行，独立成行 ──
            for _ls in NipptLibrarySample.objects.filter(id__in=qc_source_ids, is_qc=True).select_related("case"):
                NipptPoolingSample.objects.create(
                    batch=batch, case=_ls.case, patient_name=_ls.patient_name,
                    role="MOTHER", category="FEMALE_BLOOD",
                    case_sample_ids=_ls.case_sample_ids or [],
                    source_library_sample_id=_ls.id, is_qc=True,
                )
            # 进入 Pooling 批次：更新工作流阶段（失败重处理样本恢复"Pooling"显示）
            if case_sample_ids:
                CaseSample.objects.filter(id__in=case_sample_ids).update(workflow_stage="POOLING")
                from .models import sync_case_status_for_samples
                sync_case_status_for_samples(case_sample_ids)
        return batch

from .models import NipptHybSeqBatch, NipptHybSeqSample, NipptHybSeqReagentMemory, WorkflowLog

class NipptHybSeqSampleSerializer(serializers.ModelSerializer):
    test_sample_id = serializers.SerializerMethodField()
    experiment_sample_type = serializers.SerializerMethodField()
    index = serializers.SerializerMethodField()
    class Meta:
        model = NipptHybSeqSample
        fields = "__all__"
        read_only_fields = ["id", "created_at"]
    def get_index(self, obj):
        if obj.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=obj.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(str(obj.source_pooling_sample_id), "")
        return ""
    def get_test_sample_id(self, obj):
        if obj.case_sample_ids:
            cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs: return cs.test_sample_id
        return None
    def get_experiment_sample_type(self, obj):
        if obj.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=obj.source_pooling_sample_id).first()
            if ps:
                if "BLOOD" in obj.category: return "BLOOD"
                return getattr(ps, 'experiment_sample_type', '') or ''
        return ''

class NipptHybSeqBatchListSerializer(serializers.ModelSerializer):
    sample_count = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    chip_number = serializers.SerializerMethodField()
    class Meta:
        model = NipptHybSeqBatch
        fields = ["id","batch_number","status","status_display","sample_count","female_count","male_blood_count","male_other_count","chip_number","created_by", "operator_name", "reviewer","created_at","updated_at"]
        read_only_fields = ["id","batch_number","created_at","updated_at"]
    def get_sample_count(self,obj): return obj.samples.count()
    def get_female_count(self,obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self,obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self,obj): return obj.samples.filter(category="MALE_OTHER").count()
    def get_chip_number(self,obj): return (obj.hyb_seq_data or {}).get("chip_number") or ""

class NipptHybSeqBatchDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    female_count = serializers.SerializerMethodField()
    male_blood_count = serializers.SerializerMethodField()
    male_other_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    female_samples = serializers.SerializerMethodField()
    male_blood_samples = serializers.SerializerMethodField()
    male_other_samples = serializers.SerializerMethodField()
    mix_sources = serializers.SerializerMethodField()
    class Meta:
        model = NipptHybSeqBatch
        fields = ["id","batch_number","status","status_display","sample_count","female_count","male_blood_count","male_other_count","female_samples","male_blood_samples","male_other_samples","mix_sources","hyb_seq_data","created_by", "operator_name", "reviewer","created_at","updated_at"]
        read_only_fields = ["id","batch_number","created_at","updated_at"]
    def get_sample_count(self,obj): return obj.samples.count()
    def get_female_count(self,obj): return obj.samples.filter(category="FEMALE_BLOOD").count()
    def get_male_blood_count(self,obj): return obj.samples.filter(category="MALE_BLOOD").count()
    def get_male_other_count(self,obj): return obj.samples.filter(category="MALE_OTHER").count()
    def get_female_samples(self,obj): return NipptHybSeqSampleSerializer(obj.samples.filter(category="FEMALE_BLOOD"), many=True).data
    def get_male_blood_samples(self,obj): return NipptHybSeqSampleSerializer(obj.samples.filter(category="MALE_BLOOD"), many=True).data
    def get_male_other_samples(self,obj): return NipptHybSeqSampleSerializer(obj.samples.filter(category="MALE_OTHER"), many=True).data

    def get_mix_sources(self, obj):
        hd = obj.hyb_seq_data or {}
        # Return stored value if available
        stored = hd.get("mix_sources")
        if stored:
            return stored
        # Otherwise compute from mix_ids
        mix_ids = hd.get("mix_ids", [])
        from .models import NipptPoolingBatch
        sources = []
        for mid in mix_ids:
            try:
                pb_id, gi_str = mid.rsplit("_", 1)
                gi = int(gi_str)
                pb = NipptPoolingBatch.objects.filter(id=pb_id).first()
                if pb:
                    sources.append(f"{pb.batch_number}-mix{gi+1}")
                else:
                    sources.append(mid)
            except Exception:
                sources.append(mid)
        return sources

class NipptHybSeqBatchCreateSerializer(serializers.ModelSerializer):
    mix_ids = serializers.ListField(child=serializers.CharField(), write_only=True)
    chip_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    mix_sources = serializers.ListField(child=serializers.CharField(), write_only=True, required=False, default=list)
    class Meta:
        model = NipptHybSeqBatch
        fields = ["id","batch_number","status","mix_ids","mix_sources","chip_number"]
        read_only_fields = ["id","batch_number"]
    def create(self, validated_data):
        request = self.context["request"]
        mix_ids = validated_data.pop("mix_ids",[])
        chip = validated_data.pop("chip_number","")
        with transaction.atomic():
            batch_number = NipptHybSeqBatch.generate_batch_number()
            pooling_batch_id = mix_ids[0].split("_")[0] if mix_ids else ""
            _pb_ids = []
            for _m in mix_ids:
                _pid = _m.split("_")[0]
                if _pid and _pid not in _pb_ids:
                    _pb_ids.append(_pid)
            batch = NipptHybSeqBatch.objects.create(batch_number=batch_number, status="DRAFT", created_by=request.user)
            mix_sources = validated_data.pop("mix_sources", [])
            # 继承最近一个设置过测序平台的批次的测序参数（平台/芯片/ReadType/设备，仅继承非空值）
            # 2026-12-18：不再继承 sequencing_kit —— 测序试剂下拉留空（操作员先选盒，再带出该盒上次的批号/有效期）
            _inherit = {}
            for _pb0 in NipptHybSeqBatch.objects.exclude(id=batch.id).order_by("-created_at")[:50]:
                _sd0 = _pb0.hyb_seq_data or {}
                if _sd0.get("platform"):
                    _inherit = {_k: _sd0[_k] for _k in ("platform","chip","read_type","equipment") if _sd0.get(_k)}
                    break
            # 2026-12-18：试剂键建批次即预置：杂交/测序留空（等操作员选盒）；固定类（探针/封闭/定量）带记忆值
            _reagent_seed = {"hyb_kit": "", "sequencing_kit": ""}
            for _c in ("probe", "blocker", "hyb", "seq", "quant"):
                _reagent_seed["reagent_%s_lot" % _c] = ""
                _reagent_seed["reagent_%s_expiry" % _c] = ""
            _rmem = NipptHybSeqReagentMemory.objects.filter(pk=1).first()
            if _rmem:
                for _c in ("probe", "blocker", "quant"):
                    _rslot = (_rmem.data or {}).get(_c) or {}
                    _reagent_seed["reagent_%s_lot" % _c] = _rslot.get("lot") or ""
                    _reagent_seed["reagent_%s_expiry" % _c] = _rslot.get("expiry") or ""
            batch.hyb_seq_data = {"pooling_batch_id": pooling_batch_id, "pooling_batch_ids": _pb_ids, "mix_ids": mix_ids, "mix_sources": mix_sources, "chip_number": chip, **_inherit, **_reagent_seed}
            batch.save(update_fields=["hyb_seq_data"])
            # Create samples only for selected mixes
            # Parse mix_ids: {pooling_batch_id}_{group_index}
            def _build_groups(pb, pd, f_all, m_all):
                """组拆分：统一走 nippt_pool_mix_groups（manual_alloc 优先）"""
                return nippt_pool_mix_groups(pb, pd)

            _group_lane = _nippt_group_lane

            for mix_id in mix_ids:
                try:
                    pb_id, gi_str = mix_id.rsplit("_", 1)
                    gi = int(gi_str)
                    pb = NipptPoolingBatch.objects.get(id=pb_id, status="COMPLETED")
                    pd = pb.pooling_data or {}
                    f_all = pb.samples.filter(category="FEMALE_BLOOD", qc_status="PASS").count()
                    m_all = pb.samples.filter(qc_status="PASS").count() - f_all
                    groups = _build_groups(pb, pd, f_all, m_all)
                    if gi >= len(groups): continue
                    # mixOverride：从 pooling_data.rows 读取（样本级手动指定）
                    _override = {}
                    for _r in (pd.get("rows") or []):
                        if _r.get("id") and _r.get("mixOverride"):
                            try:
                                _override[str(_r.get("id"))] = int(_r.get("mixOverride"))
                            except (TypeError, ValueError):
                                pass
                    f_lane = _nippt_ordered_lane(pb.samples.filter(category="FEMALE_BLOOD", qc_status="PASS"), pd)
                    m_lane = _nippt_ordered_lane(pb.samples.filter(category__in=["MALE_BLOOD","MALE_OTHER"], qc_status="PASS"), pd)
                    f_pool = _group_lane(f_lane, groups, gi, _override, "female")
                    m_pool = _group_lane(m_lane, groups, gi, _override, "male")
                    for ps in f_pool + m_pool:
                        if not NipptHybSeqSample.objects.filter(batch=batch, source_pooling_sample_id=ps.id).exists():
                            NipptHybSeqSample.objects.create(
                                batch=batch, case=ps.case, patient_name=ps.patient_name,
                                role=ps.role, category=ps.category,
                                case_sample_ids=ps.case_sample_ids,
                                source_pooling_sample_id=ps.id,
                                is_qc=getattr(ps, "is_qc", False),
                            )
                except (ValueError, NipptPoolingBatch.DoesNotExist):
                    continue
            # 进入测序批次：更新工作流阶段（失败重处理样本恢复"测序中"显示）
            _hs_ids = []
            for _hs in batch.samples.all():
                _hs_ids.extend(_hs.case_sample_ids or [])
            if _hs_ids:
                CaseSample.objects.filter(id__in=_hs_ids).update(workflow_stage="HYB_SEQ")
                from .models import sync_case_status_for_samples as _sync_hs
                _sync_hs(_hs_ids)
        return batch


from .models import NipptBioinfoBatch, NipptBioinfoSample, NipptBioinfoPair, NipptHybSeqBatch, NipptHybSeqSample


# ── NIPPT Bioinformatics Serializers ──

class CaseNoteSampleSerializer(serializers.ModelSerializer):
    """案例备注聚合原料：字段与案例管理「备注」列渲染逻辑一一对应（不多不少）"""

    patient_name = serializers.CharField(source="sample.patient_name", read_only=True)
    sample_status = serializers.CharField(source="sample.status", read_only=True)
    rejection_reason = serializers.CharField(source="sample.rejection_reason", read_only=True)
    rejection_note = serializers.CharField(source="sample.rejection_note", read_only=True)
    received_at = serializers.DateTimeField(read_only=True, allow_null=True)
    resample_number = serializers.IntegerField(read_only=True)
    redo_count = serializers.IntegerField(read_only=True)
    collection_notes = serializers.CharField(read_only=True)
    receipt_note = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)

    class Meta:
        model = CaseSample
        fields = [
            "id", "patient_name", "sample_status",
            "rejection_reason", "rejection_note", "received_at",
            "resample_of", "resample_number", "redo_count",
            "collection_notes", "receipt_note", "created_at",
        ]


def _user_display_name(u):
    """用户显示名（2026-10-13）：中文名（姓+名）；无中文名时回退登录名。

    报告模块原先直接显示 report_reviewer.username → 界面出现 zhangyunhong 这类登录名。
    """
    if not u:
        return None
    # 中文名 last_name 通常为空 → strip 后无多余空格；西文名则保留空格（与 User.__str__ 一致）
    nm = ("%s %s" % (getattr(u, "first_name", "") or "", getattr(u, "last_name", "") or "")).strip()
    return nm or getattr(u, "username", None)


def nippt_chips_by_batch_number(batch_numbers):
    """杂交测序批次号 → chip 号（一次查询；用于配对行显示母/父来源 chip）。"""
    bns = {str(b) for b in batch_numbers if b}
    if not bns:
        return {}
    from .models import NipptHybSeqBatch
    return {hb.batch_number: ((hb.hyb_seq_data or {}).get("chip_number") or "")
            for hb in NipptHybSeqBatch.objects.filter(batch_number__in=bns).only("batch_number", "hyb_seq_data")}


def nippt_pair_chip_map(serializer, obj):
    """按需累积解析 chip（放进 serializer.context，整个请求共享）。

    ⚠️ 不要依赖 serializer.instance：pairs 是嵌套 many=True 字段时，
    child 的 instance 恒为 None（DRF 的 ListSerializer 不会回填），
    用 instance 建缓存会只解析到「第一条 pair」的两个批次 → 其余配对全空。
    """
    cmap = serializer.context.setdefault("_nippt_pair_chip_map", {})
    todo = [b for b in (obj.mother_source_batch or "", obj.father_source_batch or "")
            if b and b not in cmap]
    if todo:
        cmap.update(nippt_chips_by_batch_number(todo))
        for b in todo:
            cmap.setdefault(b, "")
    return cmap


def nippt_build_pair_cache(pairs):
    """一次请求内把 pair 用到的 CaseSample / 杂交行 / Pooling 行批量取回（消除 N+1）。

    2026-10-30：报告页打开一个 86 对的批次会产生 1600+ 条 SQL（每对 15~19 条），
    单次 1.4s。改为视图层预取 + 本缓存后降到 ~100 条。
    """
    from .models import NipptHybSeqSample, NipptPoolingSample

    cs_ids, hyb_ids = set(), set()
    for p in pairs:
        for sm in (getattr(p, "mother_sample", None), getattr(p, "father_sample", None)):
            if sm is None:
                continue
            cs_ids.update(sm.case_sample_ids or [])
            if sm.source_hybseq_sample_id:
                hyb_ids.add(str(sm.source_hybseq_sample_id))

    cs_map = ({str(x.id): x for x in
               CaseSample.objects.filter(id__in=list(cs_ids)).select_related("sample")}
              if cs_ids else {})
    hs_map = ({str(x.id): x for x in NipptHybSeqSample.objects.filter(id__in=list(hyb_ids))}
              if hyb_ids else {})
    pool_ids = [x.source_pooling_sample_id for x in hs_map.values() if x.source_pooling_sample_id]
    ps_map = ({str(x.id): x for x in
               NipptPoolingSample.objects.filter(id__in=pool_ids).select_related("batch")}
              if pool_ids else {})
    indexes = {}
    for pid, ps in ps_map.items():
        batch = getattr(ps, "batch", None)
        if not batch:
            continue
        v = ((batch.pooling_data or {}).get("indexes") or {}).get(pid)
        if v:
            indexes[pid] = v
    return {"cs": cs_map, "hyb": hs_map, "pool": ps_map, "indexes": indexes}


class NipptBioinfoPairListSerializer(serializers.ListSerializer):
    """配对列表序列化：一次性取本列表所有配对的真实 Sample（证件号/管号）。

    2026-11-04：原先每个配对在 _real_samples() 里各查 1 条 SQL，
    86 个配对 = 86 条额外查询（整批详情 1949 条 SQL / 1.66s）。
    这里在 to_representation 前面批量取一次，放进 context 共享。
    """

    def to_representation(self, data):
        # 嵌套 many=True 时 DRF 传进来的是 RelatedManager（不是列表）→ 同 DRF 原生写法先 .all()
        from django.db.models.manager import BaseManager
        if isinstance(data, BaseManager):
            data = data.all()
        pairs = list(data)
        ids = set()
        for p in pairs:
            for _sm in (getattr(p, "mother_sample", None), getattr(p, "father_sample", None)):
                for cid in (getattr(_sm, "case_sample_ids", None) or []):
                    ids.add(str(cid))
        by_id = {}
        if ids:
            for cs in CaseSample.objects.filter(id__in=list(ids)).select_related("sample"):
                by_id[str(cs.id)] = cs.sample
        if isinstance(self.context, dict):
            self.context["_nippt_real_samples"] = by_id
        return [self.child.to_representation(item) for item in pairs]


class NipptBioinfoPairSerializer(serializers.ModelSerializer):
    mother_source_chip = serializers.SerializerMethodField()
    father_source_chip = serializers.SerializerMethodField()

    def get_mother_source_chip(self, obj):
        """母方来源杂交测序批次（mother_source_batch）的 Chip 号"""
        bn = getattr(obj, "mother_source_batch", "") or ""
        return nippt_pair_chip_map(self, obj).get(bn, "") if bn else ""

    def get_father_source_chip(self, obj):
        """父方来源杂交测序批次（father_source_batch）的 Chip 号"""
        bn = getattr(obj, "father_source_batch", "") or ""
        return nippt_pair_chip_map(self, obj).get(bn, "") if bn else ""

    mother_name = serializers.CharField(source="mother_sample.patient_name", read_only=True)
    father_name = serializers.CharField(source="father_sample.patient_name", read_only=True)
    mother_index = serializers.SerializerMethodField()
    father_index = serializers.SerializerMethodField()
    father_sample_type = serializers.SerializerMethodField()
    gender_info = serializers.SerializerMethodField()      # 额外信息（Yes/No，2026-10-13）
    is_surrogacy = serializers.SerializerMethodField()
    case_number = serializers.CharField(source="case.case_number", read_only=True)
    pt_number = serializers.CharField(source="case.pt_number", read_only=True)
    report_version = serializers.CharField(source="case.report_version", read_only=True, default="")
    has_appendix = serializers.SerializerMethodField()
    appendix_file_url = serializers.SerializerMethodField()
    case_source = serializers.SerializerMethodField()
    result_display = serializers.CharField(source="get_result_display", read_only=True)
    qc_flag_display = serializers.CharField(source="get_qc_flag_display", read_only=True)
    report_file_url = serializers.SerializerMethodField()
    report_file_pdf_url = serializers.SerializerMethodField()     # 2026-10-13 PDF 槽位
    report_file_sex_url = serializers.SerializerMethodField()     # 2026-10-21 额外报告（性别）Word
    report_file_sex_pdf_url = serializers.SerializerMethodField() # 2026-10-21 额外报告（性别）PDF
    report_reviewer_name = serializers.SerializerMethodField()
    report_exempt_by_name = serializers.SerializerMethodField()   # 2026-11-30 不出报告操作人
    # 2026-11-18：能否「只补性别报告」（前端据此显示补录按钮）
    sex_report_ready = serializers.SerializerMethodField()
    sex_report_hint = serializers.SerializerMethodField()

    def _sex_state(self, obj):
        """(能不能补, 原因) —— 与 generate_sex_reports / 渲染器同一口径。"""
        try:
            from .report_gen.service import channel_of
            from .report_gen.core import fetal_sex_from_y_ratio
            from .report_gen.render_hk import SEX_BY_VERSION
        except Exception:                              # noqa: BLE001
            return False, "报告引擎不可用"
        rv = (obj.case.report_version or "").strip() if obj.case else ""
        if not rv:
            return False, "案例未设置报告版本"
        ch = channel_of(rv)
        if ch == "wj":
            return False, "国内报告没有额外报告模板"
        if ch == "hk" and rv not in SEX_BY_VERSION:
            return False, "报告版本 %r 没有额外报告模板" % rv
        if ch not in ("hk", "br"):
            return False, "报告版本 %r 不支持额外报告" % rv
        if str(obj.case.mother_gender_info() or "").strip() != "Yes":
            return False, "「额外信息」不是「是」"
        sex = fetal_sex_from_y_ratio(getattr(obj, "mother_y_ratio", None))
        if sex not in ("M", "F"):
            return False, "性别无法判定（%s）" % ("临界" if sex == "uncertain" else "空")
        return True, ""

    def get_sex_report_ready(self, obj):
        return self._sex_state(obj)[0]

    def get_sex_report_hint(self, obj):
        # _sex_state 的第二个返回值；放这里是因为 _sex_state 是私有方法
        return self._sex_state(obj)[1]
    report_auditor_name = serializers.SerializerMethodField()

    def get_report_exempt_by_name(self, obj):
        return _user_display_name(getattr(obj, "report_exempt_by", None))

    def get_report_reviewer_name(self, obj):
        return _user_display_name(getattr(obj, "report_reviewer", None))

    def get_report_auditor_name(self, obj):
        return _user_display_name(getattr(obj, "report_auditor", None))

    @staticmethod
    def _file_version(f):
        """文件版本号（mtime 秒）。

        2026-11-04：报告重新生成时文件名不变（WJ..-Y(2026.11.04).docx），
        而 nginx 对 /media/ 设了 expires 7d → 浏览器 7 天内都拿旧文件
        （用户改了代孕重新生成，下载下来还是旧版附表报告）。
        在 URL 上带 ?v=mtime，文件一变 URL 就变，缓存自然失效。
        """
        try:
            ts = f.storage.get_modified_time(f.name)
            return int(ts.timestamp()) if hasattr(ts, "timestamp") else 0
        except Exception:                          # noqa: BLE001
            return 0

    def _report_file_url(self, f):
        if not f:
            return ""
        request = self.context.get("request")
        url = request.build_absolute_uri(f.url) if request else f.url
        v = self._file_version(f)
        if v:
            url += ("&" if "?" in url else "?") + "v=%s" % v
        return url

    def get_report_file_pdf_url(self, obj):
        """PDF 槽位地址（2026-10-13：与 Word 并存，互不覆盖）"""
        return self._report_file_url(obj.report_file_pdf)

    def get_report_file_sex_url(self, obj):
        return self._report_file_url(getattr(obj, "report_file_sex", None))

    def get_report_file_sex_pdf_url(self, obj):
        return self._report_file_url(getattr(obj, "report_file_sex_pdf", None))
    case_notes = serializers.CharField(source="case.notes", read_only=True, default="", allow_blank=True)
    case_note_samples = CaseNoteSampleSerializer(source="case.case_samples", many=True, read_only=True)
    # 报告模块用：报告日期（案例的报告截止）+ 母/父样本的 外部编号/到样日期/采样日期
    report_date = serializers.DateField(source="case.expected_completion", read_only=True, allow_null=True)
    sample_dates = serializers.SerializerMethodField()
    mother_id_card = serializers.SerializerMethodField()
    mother_tube_no = serializers.SerializerMethodField()
    father_id_card = serializers.SerializerMethodField()
    father_tube_no = serializers.SerializerMethodField()
    mother_display = serializers.SerializerMethodField()
    father_display = serializers.SerializerMethodField()

    @staticmethod
    def _sattr(sample, attr):
        return (getattr(sample, attr, "") or "") if sample else ""

    def get_sample_dates(self, obj):
        """母/父样本的 外部编号 + 到样日期(收样 receipt_date) + 采样日期(collection_date)
        经 case_sample_ids 回查 CaseSample/Sample（与 case_source 同路径）；一次查询覆盖两侧。"""
        def _empty():
            return {"external_id": "", "receipt_date": None, "collection_date": None}

        if not obj.mother_sample and not obj.father_sample:
            return {"mother": _empty(), "father": _empty()}
        ids = list(getattr(obj.mother_sample, "case_sample_ids", None) or []) + \
            list(getattr(obj.father_sample, "case_sample_ids", None) or [])
        cache = self.context.get("_nippt_pair_cache") or {}
        cs_map = cache.get("cs") if cache else {}
        if not cs_map and ids:
            cs_map = {}
            for cs in CaseSample.objects.filter(id__in=ids).select_related("sample"):
                cs_map[str(cs.id)] = cs

        def pick(sample):
            if not sample:
                return _empty()
            cs = None
            for cid in (getattr(sample, "case_sample_ids", None) or []):
                cs = cs_map.get(str(cid))
                if cs:
                    break
            if not cs or not cs.sample:
                return _empty()
            sm = cs.sample
            return {
                "external_id": sm.external_id or "",
                "receipt_date": sm.receipt_date.isoformat() if sm.receipt_date else None,
                "collection_date": sm.collection_date.isoformat() if sm.collection_date else None,
            }

        md = pick(obj.mother_sample)
        fd = pick(obj.father_sample)
        # 合并外部编号：母优先、父兜底（只登记男性或母样本编号缺失时仍能显示）
        return {"mother": md, "father": fd,
                "external_id": md["external_id"] or fd["external_id"]}

    def _real_samples(self, obj):
        """母/父的「真实 Sample」——证件号/管号(id_card/tube_no)存在 Sample 上。

        2026-11-03 修：原来直接 self._sattr(obj.mother_sample, "id_card")，
        而 obj.mother_sample 是 NipptBioinfoSample（只有 case_sample_ids，没有这两个字段），
        于是报告模块的「孕妇/疑父 证件/管号」列恒为空。
        改为经 case_sample_ids 反查 CaseSample→Sample（与 sample_dates 同路径），每对只查一次。
        """
        # 批量模式（列表序列化）已一次性取好 → 直接用，不再逐对查询
        _shared = self.context.get("_nippt_real_samples") if isinstance(self.context, dict) else None
        if _shared is not None:
            def _pick_in_shared(sample):
                if not sample:
                    return None
                for cid in (getattr(sample, "case_sample_ids", None) or []):
                    sm = _shared.get(str(cid))
                    if sm:
                        return sm
                return None
            return (_pick_in_shared(obj.mother_sample), _pick_in_shared(obj.father_sample))

        # ⚠️ many=True 时 DRF 复用同一个 child serializer 实例 → 缓存必须按配对 id 区分
        _cache = getattr(self, "_real_sm_cache", None)
        if _cache is None:
            _cache = self._real_sm_cache = {}
        _key = str(getattr(obj, "id", ""))
        if _key in _cache:
            return _cache[_key]
        ids = []
        for _s in (obj.mother_sample, obj.father_sample):
            ids.extend(list(getattr(_s, "case_sample_ids", None) or []))
        by_id = {}
        if ids:
            for _cs in CaseSample.objects.filter(id__in=ids).select_related("sample"):
                by_id[str(_cs.id)] = _cs.sample

        def _pick(sample):
            if not sample:
                return None
            for cid in (getattr(sample, "case_sample_ids", None) or []):
                sm = by_id.get(str(cid))
                if sm:
                    return sm
            return None

        _cache[_key] = (_pick(obj.mother_sample), _pick(obj.father_sample))
        return _cache[_key]

    def get_mother_id_card(self, obj):
        m, _ = self._real_samples(obj)
        return (getattr(m, "id_card", "") or "") if m else ""

    def get_mother_tube_no(self, obj):
        m, _ = self._real_samples(obj)
        return (getattr(m, "tube_no", "") or "") if m else ""

    def get_father_id_card(self, obj):
        _, f = self._real_samples(obj)
        return (getattr(f, "id_card", "") or "") if f else ""

    def get_father_tube_no(self, obj):
        _, f = self._real_samples(obj)
        return (getattr(f, "tube_no", "") or "") if f else ""

    def get_mother_display(self, obj):
        """证件号 / 管号（前端一列显示）"""
        m, _ = self._real_samples(obj)
        if not m:
            return ""
        return " · ".join([x for x in (getattr(m, "id_card", "") or "",
                                       getattr(m, "tube_no", "") or "") if x])

    def get_father_display(self, obj):
        _, f = self._real_samples(obj)
        if not f:
            return ""
        return " · ".join([x for x in (getattr(f, "id_card", "") or "",
                                       getattr(f, "tube_no", "") or "") if x])

    class Meta:
        model = NipptBioinfoPair
        list_serializer_class = NipptBioinfoPairListSerializer
        fields = [
            "id", "batch", "case", "case_number", "pt_number", "case_source",
            "mother_sample", "mother_name", "mother_index",
            "mother_id_card", "mother_tube_no", "mother_display",
            "father_sample", "father_name", "father_index", "father_sample_type", "is_surrogacy",
            "gender_info",
            "father_id_card", "father_tube_no", "father_display",
            "father_label", "is_cross_batch",
            "mother_source_batch", "father_source_batch",
            "mother_source_chip", "father_source_chip",
            "cpi", "cpi_combined", "result", "result_display",
            "note", "report_data",
            "report_file", "report_file_url", "report_file_pdf_url", "report_pdf_stale",
            "report_file_sex", "report_file_sex_url", "report_file_sex_pdf_url",
            "sex_report_ready", "sex_report_hint",
            "report_reviewer", "report_reviewer_name",
            "report_auditor", "report_auditor_name", "report_note", "report_version",
            "has_appendix", "appendix_file_url",
            "report_reviewed_at", "report_audited_at", "report_history",
            "report_exempt", "report_exempt_reason", "report_exempt_by", "report_exempt_by_name",
            "report_exempt_at",
            "case_notes", "case_note_samples",
            "report_date", "sample_dates",
            "qc_flag", "qc_flag_display",
            "mother_layers", "mother_concentration", "mother_het_ratio", "mother_y_ratio",
            "father_layers", "father_concentration", "father_het_ratio", "father_y_ratio",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_has_appendix(self, obj):
        return bool(obj.appendix_file)

    def get_appendix_file_url(self, obj):
        if not obj.appendix_file:
            return None
        try:
            return self._report_file_url(obj.appendix_file)
        except Exception:      # noqa: BLE001
            return None

    def get_report_file_url(self, obj):
        # 复用 _report_file_url：带上 ?v=mtime，重新生成后不会命中浏览器旧缓存
        return self._report_file_url(obj.report_file) or None

    def get_mother_index(self, obj):
        return self._get_index(obj.mother_sample)

    def get_father_index(self, obj):
        return self._get_index(obj.father_sample)

    def get_father_sample_type(self, obj):
        return self._get_sample_type(obj.father_sample)

    def get_is_surrogacy(self, obj):
        """是否代孕（与报告引擎同一口径：risk_warnings 勾选 或 备注以「代孕」开头）"""
        case = getattr(obj, "case", None)
        if case is not None and hasattr(case, "is_surrogacy"):
            return bool(case.is_surrogacy())
        return False

    def get_gender_info(self, obj):
        """额外信息（Yes/No）：母亲样本的 gender_info，与报告引擎同一口径。

        2026-10-13：登记页新增该登记项；报告模块显示/编辑它，报告引擎据此决定是否出性别报告。
        """
        case = getattr(obj, "case", None)
        if case is not None and hasattr(case, "mother_gender_info"):
            return case.mother_gender_info()
        return ""

    def get_case_source(self, obj):
        """来源：案例级（优先孕妇样本，其次任一已填来源的样本）。

        2026-10-30：与 Case.origin_country() 同口径，但读预取的 case.case_samples，
        不再每对单独查库（86 对时省 86 条 SQL）。
        """
        case = getattr(obj, "case", None)
        if case is None:
            return ""
        try:
            rows = list(case.case_samples.all())        # 预取命中，无查询
        except Exception:                               # noqa: BLE001
            return case.origin_country()
        mothers, others = [], []
        for cs in rows:
            sm = getattr(cs, "sample", None)
            if sm is None or not (sm.sample_source or ""):
                continue
            (mothers if cs.role == "MOTHER" else others).append(sm.sample_source)
        if mothers:
            return mothers[0]
        return others[0] if others else ""

    def _get_index(self, sample):
        if not sample or not sample.source_hybseq_sample_id:
            return ""
        cache = self.context.get("_nippt_pair_cache") or {}
        if cache:
            hs = cache["hyb"].get(str(sample.source_hybseq_sample_id))
            if hs and hs.source_pooling_sample_id:
                return cache["indexes"].get(str(hs.source_pooling_sample_id), "")
            return ""
        from .models import NipptHybSeqSample, NipptPoolingSample
        hs = NipptHybSeqSample.objects.filter(id=sample.source_hybseq_sample_id).first()
        if hs and hs.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=hs.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(
                    str(hs.source_pooling_sample_id), ""
                )
        return ""

    def _get_sample_type(self, sample):
        if not sample or not sample.case_sample_ids:
            return ""
        cache = self.context.get("_nippt_pair_cache") or {}
        if cache:
            cs = cache["cs"].get(str(sample.case_sample_ids[0]))
            return (cs.get_sample_source_display() or cs.sample_source) if cs else ""
        cs = CaseSample.objects.filter(id=sample.case_sample_ids[0]).first()
        if cs:
            return cs.get_sample_source_display() or cs.sample_source
        return ""


class NipptBioinfoSampleSerializer(serializers.ModelSerializer):
    case_number = serializers.CharField(source="case.case_number", read_only=True)
    pt_number = serializers.CharField(source="case.pt_number", read_only=True)
    test_sample_id = serializers.SerializerMethodField()
    index = serializers.SerializerMethodField()
    sample_type = serializers.SerializerMethodField()
    qc_flag_display = serializers.CharField(source="get_qc_flag_display", read_only=True)
    case_notes = serializers.CharField(source="case.notes", read_only=True, default="", allow_blank=True)
    case_note_samples = CaseNoteSampleSerializer(source="case.case_samples", many=True, read_only=True)

    class Meta:
        model = NipptBioinfoSample
        fields = [
            "id", "batch", "case", "patient_name", "role", "category",
            "case_sample_ids", "source_hybseq_sample_id",
            "test_sample_id", "index", "sample_type",
            "case_number", "pt_number",
            "qc_flag", "qc_flag_display", "layers", "concentration", "het_ratio", "y_ratio",
            "qc_status", "qc_note",
            "case_notes", "case_note_samples",
        ]

    def get_test_sample_id(self, obj):
        if obj.case_sample_ids:
            cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
            if cs:
                return cs.test_sample_id
        return None

    def get_index(self, obj):
        if not obj.source_hybseq_sample_id:
            return ""
        from .models import NipptHybSeqSample, NipptPoolingSample
        hs = NipptHybSeqSample.objects.filter(id=obj.source_hybseq_sample_id).first()
        if hs and hs.source_pooling_sample_id:
            ps = NipptPoolingSample.objects.filter(id=hs.source_pooling_sample_id).first()
            if ps and ps.batch.pooling_data:
                return ps.batch.pooling_data.get("indexes", {}).get(
                    str(hs.source_pooling_sample_id), ""
                )
        return ""

    def get_sample_type(self, obj):
        if not obj.case_sample_ids:
            return ""
        cs = CaseSample.objects.filter(id=obj.case_sample_ids[0]).first()
        if cs:
            return cs.get_sample_source_display() or cs.sample_source
        return ""


def nippt_hybseq_chip_map(batches):
    """bioinfo 批次 → 来源杂交测序批次的 Chip 号（一次查询，避免 N+1）。

    来源批次 id 存于 bioinfo_data["source_hybseq_batch_id"]（建生信批次时写入），
    Chip 号存于 nippt_hybseq_batches.hyb_seq_data["chip_number"]。
    """
    ids = set()
    for b in batches:
        hid = ((getattr(b, "bioinfo_data", None) or {}).get("source_hybseq_batch_id") or "")
        if hid:
            ids.add(str(hid))
    if not ids:
        return {}
    from .models import NipptHybSeqBatch
    return {str(hb.id): ((hb.hyb_seq_data or {}).get("chip_number") or "")
            for hb in NipptHybSeqBatch.objects.filter(id__in=ids).only("id", "hyb_seq_data")}


def nippt_hybseq_chip_of(serializer, obj):
    """序列化器 context 做请求级缓存（list 共 1 次查询；detail 1 次）。"""
    cmap = serializer.context.get("_nippt_hs_chip_map")
    if cmap is None:
        # 注意：many=True 时 DRF 会把 child.instance 设成「对象列表」，不是 queryset
        inst = serializer.instance
        if isinstance(inst, (list, tuple)):
            seq = list(inst)
        elif hasattr(inst, "all"):
            seq = list(inst.all())
        elif inst is not None:
            seq = [inst]
        else:
            seq = [obj]
        cmap = nippt_hybseq_chip_map(seq)
        serializer.context["_nippt_hs_chip_map"] = cmap
    hid = ((getattr(obj, "bioinfo_data", None) or {}).get("source_hybseq_batch_id") or "")
    return cmap.get(str(hid), "") if hid else ""


class NipptBioinfoBatchListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    report_status = serializers.SerializerMethodField()
    report_status_display = serializers.SerializerMethodField()
    report_reviewer_name = serializers.SerializerMethodField()
    report_auditor_name = serializers.SerializerMethodField()

    def get_report_reviewer_name(self, obj):
        return _user_display_name(getattr(obj, "report_reviewer", None))

    def get_report_auditor_name(self, obj):
        return _user_display_name(getattr(obj, "report_auditor", None))
    pair_count = serializers.SerializerMethodField()
    completed_pair_count = serializers.SerializerMethodField()
    reported_pair_count = serializers.SerializerMethodField()
    reportable_pair_count = serializers.SerializerMethodField()
    report_uploaded_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    unpaired_count = serializers.SerializerMethodField()
    hybseq_chip = serializers.SerializerMethodField()

    class Meta:
        model = NipptBioinfoBatch
        fields = [
            "id", "batch_number", "status", "status_display",
            "report_status", "report_status_display", "report_reviewer", "report_reviewer_name",
            "report_auditor", "report_auditor_name", "report_reviewed_at", "report_audited_at",
            "pair_count", "completed_pair_count", "reported_pair_count",
            "reportable_pair_count", "report_uploaded_count", "sample_count", "unpaired_count",
            "hybseq_chip",
            "created_by", "operator_name", "reviewer", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "batch_number", "created_at", "updated_at"]

    def get_unpaired_count(self, obj):
        """未配对样本数 = 批内样本 - 已被任意 pair 引用的样本（走预取的 pairs/samples，避免 N+1）"""
        if not hasattr(obj, "pairs"):
            return 0
        paired = {p.mother_sample_id for p in obj.pairs.all()} | {p.father_sample_id for p in obj.pairs.all()}
        return sum(1 for x in obj.samples.all() if x.id not in paired)

    def get_pair_count(self, obj):
        return obj.pairs.count() if hasattr(obj, 'pairs') else 0

    def get_completed_pair_count(self, obj):
        return obj.pairs.exclude(result="").count() if hasattr(obj, 'pairs') else 0

    def _eff_report_status(self, obj):
        """已完成以库里为准（含复核/审核锁定）；否则实时推导 待上传/待复核，避免陈旧状态"""
        if obj.report_status == "COMPLETED":
            return "COMPLETED"
        pairs = list(obj.pairs.all()) if hasattr(obj, "pairs") else []
        todo = [p for p in pairs if p.is_reportable()]      # 2026-12-15：含「亲缘临界不出」（达标免报告）
        done = [p for p in todo if p.has_report()]
        return "TO_REVIEW" if len(done) == len(todo) else "PENDING"

    def get_report_status(self, obj):
        return self._eff_report_status(obj)

    def get_report_status_display(self, obj):
        return dict(NipptBioinfoBatch.ReportStatus.choices).get(self._eff_report_status(obj), "")

    def get_reportable_pair_count(self, obj):
        """达标（可出报告）= 有结果 且 QC 为 normal"""
        if not hasattr(obj, "pairs"):
            return 0
        return sum(1 for p in obj.pairs.all() if p.is_reportable())

    def get_report_uploaded_count(self, obj):
        """达标且已上传报告的配对数"""
        if not hasattr(obj, "pairs"):
            return 0
        return sum(1 for p in obj.pairs.all()
                   if p.is_reportable() and p.has_report())

    def get_reported_pair_count(self, obj):
        if not hasattr(obj, 'pairs'):
            return 0
        from django.db.models import Q
        return obj.pairs.filter(
            (Q(report_file__isnull=False) & ~Q(report_file=""))
            | (Q(report_file_pdf__isnull=False) & ~Q(report_file_pdf=""))
        ).count()

    def get_sample_count(self, obj):
        return obj.samples.count() if hasattr(obj, 'samples') else 0

    def get_hybseq_chip(self, obj):
        """来源杂交及测序批次的 Chip 号（新建生信批次时选的那个批次）"""
        return nippt_hybseq_chip_of(self, obj)


class NipptBioinfoBatchDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    report_status = serializers.SerializerMethodField()
    report_status_display = serializers.SerializerMethodField()
    report_reviewer_name = serializers.SerializerMethodField()
    report_auditor_name = serializers.SerializerMethodField()

    def get_report_reviewer_name(self, obj):
        return _user_display_name(getattr(obj, "report_reviewer", None))

    def get_report_auditor_name(self, obj):
        return _user_display_name(getattr(obj, "report_auditor", None))
    pair_count = serializers.SerializerMethodField()
    sample_count = serializers.SerializerMethodField()
    reportable_pair_count = serializers.SerializerMethodField()
    report_uploaded_count = serializers.SerializerMethodField()
    pairs = NipptBioinfoPairSerializer(many=True, read_only=True)
    hybseq_chip = serializers.SerializerMethodField()
    unpaired_mothers = serializers.SerializerMethodField()
    unpaired_fathers = serializers.SerializerMethodField()

    class Meta:
        model = NipptBioinfoBatch
        fields = [
            "id", "batch_number", "status", "status_display",
            "report_status", "report_status_display", "report_reviewer", "report_reviewer_name",
            "report_auditor", "report_auditor_name", "report_reviewed_at", "report_audited_at",
            "bioinfo_data", "hybseq_chip", "pair_count", "sample_count", "reportable_pair_count", "report_uploaded_count",
            "pairs", "unpaired_mothers", "unpaired_fathers",
            "created_by", "operator_name", "reviewer", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "batch_number", "created_at", "updated_at"]

    def get_pair_count(self, obj):
        return obj.pairs.count() if hasattr(obj, 'pairs') else 0

    def get_hybseq_chip(self, obj):
        """来源杂交及测序批次的 Chip 号（新建生信批次时选的那个批次）"""
        return nippt_hybseq_chip_of(self, obj)

    def get_sample_count(self, obj):
        return obj.samples.count() if hasattr(obj, 'samples') else 0

    def _eff_report_status(self, obj):
        """已完成以库里为准（含复核/审核锁定）；否则实时推导 待上传/待复核，避免陈旧状态"""
        if obj.report_status == "COMPLETED":
            return "COMPLETED"
        pairs = list(obj.pairs.all()) if hasattr(obj, "pairs") else []
        todo = [p for p in pairs if p.is_reportable()]      # 2026-12-15：含「亲缘临界不出」（达标免报告）
        done = [p for p in todo if p.has_report()]
        return "TO_REVIEW" if len(done) == len(todo) else "PENDING"

    def get_report_status(self, obj):
        return self._eff_report_status(obj)

    def get_report_status_display(self, obj):
        return dict(NipptBioinfoBatch.ReportStatus.choices).get(self._eff_report_status(obj), "")

    def get_reportable_pair_count(self, obj):
        if not hasattr(obj, "pairs"):
            return 0
        return sum(1 for p in obj.pairs.all() if p.is_reportable())

    def get_report_uploaded_count(self, obj):
        if not hasattr(obj, "pairs"):
            return 0
        return sum(1 for p in obj.pairs.all()
                   if p.is_reportable() and p.has_report())

    def get_unpaired_mothers(self, obj):
        if not hasattr(obj, 'pairs'):
            return []
        paired_ids = set(obj.pairs.values_list("mother_sample_id", flat=True))
        unpaired = obj.samples.filter(role="MOTHER").exclude(id__in=paired_ids)
        return NipptBioinfoSampleSerializer(unpaired, many=True).data

    def get_unpaired_fathers(self, obj):
        if not hasattr(obj, 'pairs'):
            return []
        paired_ids = set(obj.pairs.values_list("father_sample_id", flat=True))
        unpaired = obj.samples.exclude(role="MOTHER").exclude(id__in=paired_ids)
        return NipptBioinfoSampleSerializer(unpaired, many=True).data


def nippt_mothers_resampled(mothers):
    """本批次里的母亲样本是否为「重采」（CaseSample.resample_of 非空）。"""
    ids = [cid for m in mothers for cid in (m.case_sample_ids or [])]
    if not ids:
        return False
    return CaseSample.objects.filter(id__in=ids, resample_of__isnull=False).exists()


def nippt_supplement_fathers_for_resampled_mother(batch, case_id, groups, created_sample_map, primary_hs):
    """母亲被重采时，把该 case 其它「杂交 QC PASS 且还没进本批次」的疑父补进来，
    并跟本批次的每位母亲建立配对。返回新增配对数（2026-11-10）。

    背景（PT72567 卡在生信）：PT72567W 胎儿浓度低 → 母亲重采 W_R1；新杂交批次里只有
    W_R1 + 新加的疑父 HB，旧疑父 H 只挂着「母亲 QC FAIL」的老配对 → 结果永远填不进去、
    H 一直停在 BIOINFO。原来 Phase 2 的 `if has_mother and has_father: continue` 直接跳过，
    跨批次补充那一段根本不会跑，于是补不上。
    """
    mothers = groups["MOTHER"]
    fathers = groups["FATHER"]
    case = Case.objects.get(id=case_id)

    # 补齐父亲样本（本批次没有、但杂交 QC PASS 的 active 男性）
    for cs in case.case_samples.filter(
            role="ALLEGED_FATHER", is_active=True,
            # 2026-11-18：加入 BIOINFO_FAILED —— 旧配对被判失败后男性会停在「生信失败」，
        # 原来这里不含该阶段，母亲重采/补样后他就补不进新批次（PT72611H 就是这么卡住的）
        workflow_stage__in=["HYB_SEQ", "BIOINFO", "BIOINFO_FAILED", "REPORT_DRAFT", "COMPLETED"],
    ).select_related("sample"):
        hss = NipptHybSeqSample.objects.filter(
            case_sample_ids__contains=[str(cs.id)],
            batch__status="COMPLETED", qc_status="PASS",
        ).select_related("batch").first()
        if not hss or str(hss.id) in created_sample_map:
            continue
        bs = NipptBioinfoSample.objects.create(
            batch=batch, case=case,
            patient_name=hss.patient_name, role="ALLEGED_FATHER",
            category=hss.category,
            case_sample_ids=hss.case_sample_ids,
            source_hybseq_sample_id=str(hss.id),
        )
        created_sample_map[str(hss.id)] = bs
        fathers.append(bs)

    # 每位母亲 × 每位父亲（父亲标签取样本自身 PT 后缀 HA/HB…，与 Phase 1 一致）
    added = 0
    labeled = sorted(((father_label_of(f, i, len(fathers)), f) for i, f in enumerate(fathers)),
                     key=lambda x: x[0])
    for label, father in labeled:
        for mother in mothers:
            if NipptBioinfoPair.objects.filter(
                    batch=batch, mother_sample=mother, father_sample=father).exists():
                continue
            m_hs = NipptHybSeqSample.objects.filter(id=mother.source_hybseq_sample_id).first()
            f_hs = NipptHybSeqSample.objects.filter(id=father.source_hybseq_sample_id).first()
            is_cross = bool((m_hs and str(m_hs.batch_id) != str(primary_hs.id)) or
                            (f_hs and str(f_hs.batch_id) != str(primary_hs.id)))
            NipptBioinfoPair.objects.create(
                batch=batch, case_id=case_id,
                mother_sample=mother, father_sample=father,
                father_label=label,
                is_cross_batch=is_cross,
                mother_source_batch=m_hs.batch.batch_number if m_hs else "",
                father_source_batch=f_hs.batch.batch_number if f_hs else "",
            )
            added += 1
    return added


class NipptBioinfoBatchCreateSerializer(serializers.ModelSerializer):
    hybseq_batch_id = serializers.UUIDField(write_only=True, required=False)

    class Meta:
        model = NipptBioinfoBatch
        fields = ["id", "batch_number", "hybseq_batch_id"]
        read_only_fields = ["id", "batch_number"]

    def create(self, validated_data):
        request = self.context["request"]
        hybseq_batch_id = validated_data.pop("hybseq_batch_id", None)

        # Collect already-used HybSeq batch IDs
        used_ids = set()
        for bb in NipptBioinfoBatch.objects.all():
            bid = (bb.bioinfo_data or {}).get("source_hybseq_batch_id")
            if bid:
                used_ids.add(bid)

        if hybseq_batch_id:
            if hybseq_batch_id in used_ids:
                raise serializers.ValidationError({"hybseq_batch_id": "This HybSeq batch has already been used"})
            primary_hs = NipptHybSeqBatch.objects.get(id=hybseq_batch_id, status="COMPLETED")
        else:
            primary_hs = NipptHybSeqBatch.objects.filter(
                status="COMPLETED"
            ).exclude(id__in=used_ids).order_by("-created_at").first()
            if not primary_hs:
                raise serializers.ValidationError({"hybseq_batch_id": "No completed HybSeq batch found"})

        with transaction.atomic():
            batch_number = NipptBioinfoBatch.generate_batch_number()
            # 生信模块默认操作人/审核人（页面上仍可改选并保存）
            batch = NipptBioinfoBatch.objects.create(
                batch_number=batch_number, status="DRAFT", created_by=request.user,
                operator_name="郑海灵", reviewer="祝兴强",
            )

            hs_samples = NipptHybSeqSample.objects.filter(
                batch=primary_hs, qc_status="PASS"
            ).select_related("case")

            created_sample_map = {}
            case_samples_map = {}

            for hs in hs_samples:
                bs = NipptBioinfoSample.objects.create(
                    batch=batch, case=hs.case,
                    patient_name=hs.patient_name, role=hs.role,
                    category=hs.category,
                    case_sample_ids=hs.case_sample_ids,
                    source_hybseq_sample_id=str(hs.id),
                    is_qc=getattr(hs, "is_qc", False),
                )
                created_sample_map[str(hs.id)] = bs
                if getattr(hs, "is_qc", False):
                    continue      # QC 不进配对 → 永远不会出现在报告里
                role_key = "MOTHER" if hs.role == "MOTHER" else "FATHER"
                case_samples_map.setdefault(hs.case_id, {"MOTHER": [], "FATHER": []})
                case_samples_map[hs.case_id][role_key].append(bs)

            cross_batch_count = 0

            # Phase 1: within-batch pairing
            for case_id, groups in case_samples_map.items():
                mothers = groups["MOTHER"]
                fathers = groups["FATHER"]
                for mother in mothers:
                    # 2026-11-09：标签取样本自身的 A/B/C/D，并按标签排序（顺序稳定、与样本一致）
                    _labeled = sorted(
                        ((father_label_of(f, i, len(fathers)), f) for i, f in enumerate(fathers)),
                        key=lambda x: x[0])
                    for idx, (label, father) in enumerate(_labeled):
                        NipptBioinfoPair.objects.create(
                            batch=batch, case_id=case_id,
                            mother_sample=mother, father_sample=father,
                            father_label=label,
                            is_cross_batch=False,
                            mother_source_batch=primary_hs.batch_number,
                            father_source_batch=primary_hs.batch_number,
                        )

            # Phase 1.5（2026-11-10）：母亲是重采样本 → 该 case 其它有效疑父也要跟新母亲配对。
            # 用户口径：母亲重采后，之前那条「母亲 QC FAIL」的旧疑父必须能重新配上
            #（本案例重采时还同时新增了另一个疑父 HB，两者都要配）。
            resample_supplement_count = 0
            for case_id, groups in case_samples_map.items():
                if not groups["MOTHER"]:
                    continue
                if not nippt_mothers_resampled(groups["MOTHER"]):
                    continue
                try:
                    resample_supplement_count += nippt_supplement_fathers_for_resampled_mother(
                        batch, case_id, groups, created_sample_map, primary_hs)
                except Exception:          # noqa: BLE001 —— 补充失败不能挡住建批次
                    import logging
                    logging.getLogger(__name__).exception("supplement pairs for resampled mother failed: %s", case_id)

            # Phase 2: cross-batch supplement
            for case_id, groups in case_samples_map.items():
                has_mother = len(groups["MOTHER"]) > 0
                has_father = len(groups["FATHER"]) > 0
                # 2026-11-20：原来「父母都在本批」直接 continue，导致同一案例的第二个疑父
                #（分批测序、在别的杂交批次里）永远配不上、一直停在「生信」没有结果。
                # 现在母亲侧仍只在缺失时补；疑父侧改为逐个判断（见下）。
                case = Case.objects.get(id=case_id)
                all_cs = case.case_samples.filter(
                    # 2026-11-18：加入 BIOINFO_FAILED（失败后需重新配对的男性）
                    workflow_stage__in=["HYB_SEQ", "BIOINFO", "BIOINFO_FAILED",
                                        "REPORT_DRAFT", "COMPLETED"],
                    is_active=True,
                ).select_related("sample")

                if not has_mother:
                    for cs in all_cs.filter(role="MOTHER"):
                        hss = NipptHybSeqSample.objects.filter(
                            case_sample_ids__contains=[str(cs.id)],
                            batch__status="COMPLETED", qc_status="PASS",
                        ).select_related("batch").first()
                        if hss and str(hss.id) not in created_sample_map:
                            bs = NipptBioinfoSample.objects.create(
                                batch=batch, case=case,
                                patient_name=hss.patient_name, role="MOTHER",
                                category=hss.category,
                                case_sample_ids=hss.case_sample_ids,
                                source_hybseq_sample_id=str(hss.id),
                            )
                            created_sample_map[str(hss.id)] = bs
                            groups["MOTHER"].append(bs)

                # 疑父：本批没有这个人、且他还没有任何结果 → 从其它已完成杂交批次补进来配
                existing_names = {f.patient_name for f in groups["FATHER"]}
                for cs in all_cs.filter(role="ALLEGED_FATHER"):
                    if cs.sample.patient_name in existing_names:
                        continue
                    # 已有结果的疑父不再补（避免给已出报告的人重复造报告）
                    if NipptBioinfoPair.objects.filter(
                        case_id=case_id,
                        father_sample__patient_name=cs.sample.patient_name,
                    ).exclude(result="").exists():
                        continue
                    hss = NipptHybSeqSample.objects.filter(
                        case_sample_ids__contains=[str(cs.id)],
                        batch__status="COMPLETED", qc_status="PASS",
                    ).select_related("batch").first()
                    if hss and str(hss.id) not in created_sample_map:
                        bs = NipptBioinfoSample.objects.create(
                            batch=batch, case=case,
                            patient_name=hss.patient_name, role="ALLEGED_FATHER",
                            category=hss.category,
                            case_sample_ids=hss.case_sample_ids,
                            source_hybseq_sample_id=str(hss.id),
                        )
                        created_sample_map[str(hss.id)] = bs
                        groups["FATHER"].append(bs)

                # Cross-batch pairing
                for mother in groups["MOTHER"]:
                    _fl = groups["FATHER"]
                    _labeled = sorted(
                        ((father_label_of(f, i, len(_fl)), f) for i, f in enumerate(_fl)),
                        key=lambda x: x[0])
                    for idx, (label, father) in enumerate(_labeled):
                        if NipptBioinfoPair.objects.filter(
                            batch=batch, mother_sample=mother, father_sample=father,
                        ).exists():
                            continue
                        m_hs = NipptHybSeqSample.objects.filter(
                            id=mother.source_hybseq_sample_id
                        ).first()
                        f_hs = NipptHybSeqSample.objects.filter(
                            id=father.source_hybseq_sample_id
                        ).first()
                        is_cross = (
                            (m_hs and str(m_hs.batch_id) != str(primary_hs.id)) or
                            (f_hs and str(f_hs.batch_id) != str(primary_hs.id))
                        )
                        NipptBioinfoPair.objects.create(
                            batch=batch, case_id=case_id,
                            mother_sample=mother, father_sample=father,
                            father_label=label,
                            is_cross_batch=is_cross,
                            mother_source_batch=m_hs.batch.batch_number if m_hs else "",
                            father_source_batch=f_hs.batch.batch_number if f_hs else "",
                        )
                        if is_cross:
                            cross_batch_count += 1

            batch.bioinfo_data = {
                "source_hybseq_batch_id": str(primary_hs.id),
                "source_hybseq_batch_number": primary_hs.batch_number,
                "auto_paired": True,
                "cross_batch_count": cross_batch_count,
                "resample_supplement_count": resample_supplement_count,
            }
            batch.save(update_fields=["bioinfo_data"])
            # 进入生信批次：更新工作流阶段
            _bi_ids = []
            for _bs in NipptBioinfoSample.objects.filter(batch=batch):
                _bi_ids.extend(_bs.case_sample_ids or [])
            if _bi_ids:
                CaseSample.objects.filter(id__in=_bi_ids).update(workflow_stage="BIOINFO")
                from .models import sync_case_status_for_samples as _sync_bi
                _sync_bi(_bi_ids)

        return batch


class WorkflowLogSerializer(serializers.ModelSerializer):
    operator_name = serializers.SerializerMethodField()
    class Meta:
        model = WorkflowLog
        fields = ["id", "stage", "action", "batch_number", "note", "created_at", "operator_name"]
    def get_operator_name(self, obj):
        return obj.operator.username if obj.operator else ""
