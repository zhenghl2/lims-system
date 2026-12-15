"""Sample management models."""
import uuid
from django.db import models
from django.conf import settings
from lims.apps.organizations.models import Receiver


class SampleType(models.Model):
    """Type of sample (plasma, cervical swab, etc.)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=20, unique=True)  # 'PLASMA_CFDNA', 'CERVICAL_SWAB'
    name = models.CharField(max_length=100)
    collection_tube = models.CharField(max_length=200, blank=True)  # 'Streck Cell-Free DNA BCT'
    storage_temp = models.CharField(max_length=20, blank=True)  # '-80C', '4C'
    retention_days = models.PositiveIntegerField(default=365)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "sample_types"

    def __str__(self):
        return self.name


class TestPanel(models.Model):
    """NGS test panel definition."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=20, db_index=True)  # 'NIPT', 'NIPT_PLUS', 'HPV'
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    sop_document = models.ForeignKey(
        "documents.Document",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    turnaround_days = models.PositiveIntegerField(default=7)
    report_template_code = models.CharField(max_length=50, blank=True)
    is_active = models.BooleanField(default=True)
    site = models.ForeignKey(
        "organizations.Site",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="test_panels",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "test_panels"
        unique_together = [["code", "site"]]

    def __str__(self):
        return f"{self.code} - {self.name}"


class Sample(models.Model):
    """Main sample record."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sample_id = models.CharField(max_length=50, unique=True, db_index=True)
    additional_barcodes = models.JSONField(default=list, blank=True)
    sample_type = models.ForeignKey(SampleType, on_delete=models.PROTECT)
    patient_id = models.CharField(max_length=50, blank=True, db_index=True)
    patient_name = models.CharField(max_length=200, blank=True)
    patient_dob = models.DateField(null=True, blank=True)
    # 2026-11-10：登记时用户「原样输入」的出生日期文本（如 "14 Jul 1998" / "31/12/2005"）。
    # 泰国报告要按登记时的写法出，不能统一成 ISO；patient_dob 仍是解析后的日期（排序/年龄/导入用）。
    patient_dob_text = models.CharField(max_length=32, blank=True, default="")
    gestational_weeks = models.PositiveSmallIntegerField(null=True, blank=True)
    id_card = models.CharField(max_length=50, blank=True, default="")
    tube_no = models.CharField(
        max_length=60, blank=True, default="",
        help_text="送检方管号（如巴西送检单 ID do tubo-F / ID do tubo-M）",
    )
    external_id = models.CharField(max_length=100, blank=True, default="")
    vg_id = models.CharField(max_length=50, blank=True, default="", db_index=True, help_text="VG internal lab ID")
    maternal_weight = models.FloatField(null=True, blank=True, help_text="Maternal weight in kg")
    maternal_bmi = models.FloatField(null=True, blank=True, help_text="Maternal BMI")
    ivf_status = models.BooleanField(default=False, help_text="IVF conception")
    multiple_gestation = models.BooleanField(default=False, help_text="Multiple gestation (twins etc.)")
    fetal_fraction = models.FloatField(null=True, blank=True, help_text="Fetal fraction percentage")
    clinical_diagnosis = models.TextField(blank=True, default="", help_text="Clinical diagnosis / adverse pregnancy history")
    extra_info = models.TextField(
        blank=True, default="",
        help_text="额外信息（NIPT 登记时填写的补充说明，原样记录）",
    )

    report_code = models.CharField(max_length=50, blank=True, default="", help_text="Report code from external lab (Thai/Brazil)")
    send_report_id = models.CharField(max_length=50, blank=True, default="", help_text="Send report ID")
    last_menstrual_period = models.DateField(null=True, blank=True, help_text="Last menstrual period")
    physician = models.CharField(max_length=100, blank=True, default="", help_text="Referring physician")
    pregnancy_history = models.CharField(max_length=500, blank=True, default="", help_text="Pregnancy history (gravida/para)")
    fedex_no = models.CharField(max_length=50, blank=True, default="", help_text="FedEx tracking number")
    price = models.CharField(max_length=100, blank=True, default="", help_text="Price (Brazil-specific)")
    sinal = models.CharField(max_length=50, blank=True, default="", help_text="Sinal/deposit (Brazil-specific)")
    # 2026-12-14：巴西表 BALANÇO 列常写「570,00 12 CRÉDITO/ 1.570,00 12X CRÉDITO/ 1.850,00 PIX」，
    # 53 字符 > 原 varchar(50) → 导入报 value too long（用户误以为是外部编号太长）。放宽到 200。
    balance = models.CharField(max_length=200, blank=True, default="", help_text="Balance (Brazil-specific)")
    gender_info = models.CharField(max_length=50, blank=True, default="", help_text="Gender info / fetal gender (Brazil-specific)")
    report_due_date = models.CharField(max_length=50, blank=True, default="", help_text="Report due date (Brazil-specific)")
    # 2026-12-15：报告上的「Date of Report」；空 → 回退 released_at / 生成时间（原逻辑不变）
    report_date = models.DateField(null=True, blank=True, help_text="Date of Report shown on report (overrides released_at/generation time)")
    # 2026-11-12（用户口径）：巴西送检表 WD / Remarks 写「10/11 DIAS ÚTEIS」= 加急（标准 15）
    is_urgent = models.BooleanField(default=False, db_index=True, help_text="Rush / urgent (Brazil planilha prazo)")
    acceptance_date = models.DateField(null=True, blank=True, help_text="Sample acceptance date")
    test_option = models.CharField(max_length=20, blank=True, default="", help_text="Test option (basic/basic_all/plus)")
    zscore_21 = models.FloatField(null=True, blank=True, help_text="Z-score for chromosome 21")
    zscore_18 = models.FloatField(null=True, blank=True, help_text="Z-score for chromosome 18")
    zscore_13 = models.FloatField(null=True, blank=True, help_text="Z-score for chromosome 13")
    t21 = models.CharField(max_length=20, blank=True, default="", help_text="T21 result")
    t18 = models.CharField(max_length=20, blank=True, default="", help_text="T18 result")
    t13 = models.CharField(max_length=20, blank=True, default="", help_text="T13 result")
    xo = models.CharField(max_length=20, blank=True, default="", help_text="XO result")
    xxx = models.CharField(max_length=20, blank=True, default="", help_text="XXX result", db_column="xxx_col")
    xxy = models.CharField(max_length=20, blank=True, default="", help_text="XXY result")
    xyy = models.CharField(max_length=20, blank=True, default="", help_text="XYY result")
    all_chrom = models.CharField(max_length=20, blank=True, default="", help_text="All chromosome result")
    gender = models.CharField(max_length=10, blank=True, default="", help_text="Fetal gender prediction")
    other = models.CharField(max_length=500, blank=True, default="", help_text="Other notes", db_column="other_col")

    patient_sex = models.CharField(max_length=1, blank=True, choices=[("M", "Male"), ("F", "Female")])
    age = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Age in years")
    sample_source = models.CharField(max_length=200, blank=True, help_text="Sample source institution")
    institution_sample_id = models.CharField(max_length=100, blank=True, help_text="Institution sample ID")
    hpv_sample_type = models.CharField(
        max_length=20, blank=True,
        choices=[("CERVICAL_CELLS", "Cervical Exfoliated Cells"), ("CERVICAL_SWAB", "Cervical Swab")],
        help_text="HPV sample type: cervical exfoliated cells or cervical swab",
    )
    test_item = models.CharField(
        max_length=20, blank=True,
        choices=[("HPV_15", "HPV 15-Type"), ("HPV_23", "HPV 23-Type")],
        help_text="HPV test item: 15-type or 23-type panel",
    )
    ordering_physician = models.CharField(max_length=200, blank=True)
    ordering_facility = models.CharField(max_length=200, blank=True)
    panel = models.ForeignKey(
        "TestPanel",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="samples",
    )
    collection_date = models.DateField()
    collection_time = models.TimeField(null=True, blank=True)
    receipt_date = models.DateField()
    receipt_time = models.TimeField()
    receipt_temp = models.CharField(max_length=10, blank=True)
    received_by = models.ForeignKey(Receiver, on_delete=models.SET_NULL, null=True, blank=True, related_name="received_samples")
    received_by_name = models.CharField(max_length=50, blank=True, default="",
        help_text="Receiver name typed at acceptance (not bound to a Receiver account)")
    transport_time_days = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        default="REGISTERED",
        choices=[
            ("REGISTERED", "Registered"),
            ("RECEIVING", "Receiving"),
            ("RECEIVED", "Received"),
            ("ACCEPTED", "Accepted"),
            ("PRE_PROCESSING", "Pre-Processing"),
            ("REJECTED", "Rejected"),
            ("IN_PROCESS", "In Process"),
            ("PLASMA_SEPARATED", "血浆已分离"),
            ("EXTRACTION", "NIPT — 核酸提取"),
            ("LIBRARY_PREP", "NIPT — 文库构建"),
            ("POOLING", "NIPT — 文库定量及Pooling"),
            ("SEQUENCING", "NIPT — 上机测序"),
            ("BIOINFORMATICS", "NIPT — 生物信息分析"),
            ("TESTING", "Testing"),
            ("ANALYZING", "Analyzing"),
            ("COMPLETED", "Completed"),
            ("REPORTED", "Reported"),
            ("ARCHIVED", "Archived"),
            ("DISPOSED", "Disposed"),
        ],
        db_index=True,
    )
    rejection_reason = models.CharField(max_length=100, blank=True)
    rejection_note = models.TextField(blank=True)
    rejection_handling = models.TextField(blank=True)
    rejection_communication = models.TextField(blank=True)

    # 🆕 Plasma tracking
    plasma_count = models.PositiveSmallIntegerField(default=3, help_text="血浆分离所得总份数")
    plasma_remaining = models.PositiveSmallIntegerField(default=3, help_text="剩余可用血浆份数")

    # 🆕 Retest markers
    retest_flag = models.CharField(max_length=20, blank=True, default="", help_text="重做标记 R1/R2/...")
    retest_reason = models.CharField(max_length=100, blank=True, default="", help_text="重做或重采原因")

    # 🆕 Experiment history
    experiment_history = models.JSONField(default=list, blank=True, help_text="历史实验记录 [{run_number, status, rejection_reason, step, timestamp, ...}]")

    # 🆕 Recollection linkage
    recollected_from_vg_id = models.CharField(max_length=50, blank=True, default="", db_index=True, help_text="重采来源样本的 VG-ID")
    consent_given = models.BooleanField(null=True, blank=True)
    consent_date = models.DateField(null=True, blank=True)
    site = models.ForeignKey("organizations.Site", on_delete=models.PROTECT, related_name="samples", null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Soft delete support
    is_deleted = models.BooleanField(default=False, db_index=True)
    image = models.ImageField(upload_to="samples/", null=True, blank=True)

    class Meta:
        db_table = "samples"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["site", "is_deleted", "status"]),
            models.Index(fields=["site", "receipt_date"]),
            models.Index(fields=["patient_id", "site"]),
        ]

    def __str__(self):
        return f"{self.sample_id} ({self.status})"


class SamplePhoto(models.Model):
    """Photo taken during sample receiving — can link to multiple samples."""
    image = models.ImageField(upload_to="sample_photos/%Y/%m/")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    notes = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Photo {self.id} — {self.created_at:%Y-%m-%d %H:%M}"


class SampleMovement(models.Model):
    """Chain of custody — every sample movement is logged."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name="movements")
    from_location = models.CharField(max_length=200, blank=True)
    to_location = models.CharField(max_length=200)
    reason = models.CharField(max_length=100)  # 'PROCESSING', 'STORAGE', 'DISPOSAL'
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    performed_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "sample_movements"
        ordering = ["performed_at"]

    def __str__(self):
        return f"{self.sample.sample_id}: {self.from_location} → {self.to_location}"


class SampleAliquot(models.Model):
    """Aliquots derived from parent samples."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    parent_sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name="aliquots")

    child_sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name="parent_of")
    aliquot_type = models.CharField(max_length=50)  # 'PLASMA', 'EXTRACTED_DNA', 'LIBRARY'
    volume_ml = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True)
    sample_id = models.CharField(max_length=50, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "sample_aliquots"