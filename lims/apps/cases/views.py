"""Case views."""
import logging
import math

from django.db import transaction
from django.http import HttpResponse
from django.db.models import Q, F
from django.db.models.functions import Length
from django.utils import timezone
from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.exceptions import ValidationError, NotFound
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import OrderingFilter, SearchFilter
from .models import Case, CaseSample, WorkflowLog, NipptPreProcessingBatch, NipptPreProcessingSample, NipptExtractionBatch, NipptExtractionSample, NipptLibraryBatch, NipptLibrarySample, NipptPoolingBatch, NipptPoolingSample, NipptHybSeqBatch, NipptHybSeqSample, NipptHybSeqReagentMemory, NipptBioinfoBatch, NipptBioinfoSample
from lims.apps.audit.utils import log_audit
from .nippt_photos import NipptPhotosMixin, purge_nippt_photos

logger = logging.getLogger(__name__)
from .report_gen import service as report_service
from .serializers import (
    CaseListSerializer, CaseDetailSerializer, CaseCreateSerializer,
    CaseSampleSerializer, PublicRegistrationSerializer,
    NipptPreProcessingBatchListSerializer, NipptPreProcessingBatchDetailSerializer,
    NipptPreProcessingBatchCreateSerializer, NipptPreProcessingSampleSerializer,
    PendingEntrySerializer,
    SupplementSerializer,
    NipptBatchImportSerializer,
    NipptCnBatchImportSerializer,
    NipptVnBatchImportSerializer,
)
from lims.apps.samples.models import Sample, SampleType
from lims.apps.organizations.models import Site
import os
from datetime import date
import datetime


def _classify_supplement_kind(text):
    """巴西补样备注判定: MOTHER=补孕妇 / FATHER=补疑父 / FATHER2=补疑父二 / DUPLICATE=重复"""
    t = (text or "").upper()
    t = t.replace("º", "º").replace("°", "º")
    if "RECOLETA DA GESTANTE" in t or "RECOLETA GESTANTE" in t:
        return "MOTHER"
    if ("2º SUPOSTO PAI" in t or "2O SUPOSTO PAI" in t or "2 SUPOSTO PAI" in t
            or "SEGUNDO SUPOSTO PAI" in t or "SEGUNDA SUPOSTO PAI" in t):
        return "FATHER2"
    if "SUPOSTO PAI" in t:
        return "FATHER"
    return "DUPLICATE"


def _parse_flex_date(d):
    """DD/MM/YYYY 或 DD-MM-YYYY → date；失败返回 None。"""
    from datetime import datetime
    if not d:
        return None
    s = str(d).strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except (ValueError, TypeError):
            continue
    return None


def _sync_case_report_date(request, case, raw_date, seq):
    """补样/重采导入时同步报告日期（Case.expected_completion）。B1：REUSE 场景同样复用。

    2026-12-10（用户口径 A1）：Excel 有报告日期就以 Excel 为准 —— 空→填、不同→改、相同→不动；
    每次实际改动写审计。返回 dict 供导入结果展示。
    报告已发布（RELEASED）时不阻塞，只在返回里带 published_warning 提示。
    """
    if not raw_date or not str(raw_date).strip():
        return None
    due = _parse_flex_date(raw_date)
    old = case.expected_completion
    if not due:
        return {"seq": seq, "case_number": case.case_number, "parsed": False,
                "raw": str(raw_date), "old": str(old or ""), "new": "", "changed": False}
    info = {"seq": seq, "case_number": case.case_number, "parsed": True,
            "old": str(old or ""), "new": due.isoformat(), "changed": old != due}
    if old == due:
        return info
    try:
        from lims.apps.reports.models import Report
        info["published_warning"] = Report.objects.filter(
            sample__case_sample__case=case, status="RELEASED").exists()
    except Exception:            # noqa: BLE001
        info["published_warning"] = False
    case.expected_completion = due
    case.save(update_fields=["expected_completion", "updated_at"])
    try:
        log_audit(request, "UPDATE", case, changes={
            "报告日期": {"old": str(old or ""), "new": due.isoformat()},
            "来源": {"old": "", "new": "巴西导入：补样/重采同步报告日期"},
        }, entity_type="case", entity_repr=case.case_number)
    except Exception:            # noqa: BLE001
        pass
    return info


def _norm_name(s):
    """姓名比对口径：去重音符号、大写、压缩空格（巴西名字常带重音）"""
    import unicodedata
    t = unicodedata.normalize("NFKD", (s or "")).encode("ascii", "ignore").decode()
    return " ".join(t.upper().split())


def _names_match(a, b):
    na, nb = _norm_name(a), _norm_name(b)
    return bool(na) and na == nb


def _add_father_supplements(request, case, item, external_id):
    """把导入行里的疑父作为补充样本并入已有案例（备注引用原案例编号场景，用户 2026-11-03）。

    · 同一人 + 同一类型已存在 → 跳过并在结果里说明，不重复建档
    · 本行 Client Code 记到样本 Sample.external_id（便于下次查重）
    """
    from .serializers import SupplementSerializer

    existing = list(
        case.case_samples.select_related("sample").filter(role=CaseSample.Role.ALLEGED_FATHER)
    )
    made, dup = [], []
    for f in (item.get("fathers") or []):
        name = (f.get("name") or "").strip()
        if not name or name == "-":
            continue
        for st in (f.get("sample_types") or ["BLOOD"]):
            hit = next(
                (cs for cs in existing
                 if _names_match(cs.sample.patient_name, name)
                 and (cs.sample_source or "") == st),
                None,
            )
            if hit is not None:
                dup.append({"name": name, "sample_type": st,
                            "test_sample_id": hit.test_sample_id or ""})
                continue
            sup = SupplementSerializer(data={
                "role": "ALLEGED_FATHER",
                "patient_name": name,
                "sample_types": [st],
                "notes": item.get("notes") or "",
            }, context={"case": case, "request": request})
            sup.is_valid(raise_exception=True)
            cs = sup.save()
            smp = cs.sample
            upd = ["external_id", "updated_at"]
            smp.external_id = external_id
            if f.get("id_card"):
                smp.id_card = f["id_card"]; upd.append("id_card")
            if f.get("tube_no"):
                smp.tube_no = f["tube_no"]; upd.append("tube_no")
            smp.save(update_fields=upd)
            existing.append(cs)
            made.append({"name": name, "sample_type": st,
                         "test_sample_id": cs.test_sample_id or ""})
    return made, dup


def _is_sales_scoped(user):
    """销售账号判定（小程序自助注册）：数据范围限本人登记的案例。

    仅当用户「只」持有 sales 角色且非 staff/superuser 时成立 ——
    实验室角色（technologist / bioinformatician / site_director / ...）与管理端不受影响。
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser or user.is_staff:
        return False
    from lims.apps.users.models import UserRole

    roles = set(UserRole.objects.filter(user=user).values_list("role__name", flat=True))
    return roles == {"sales"}


class CaseViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    filterset_fields = ["panel", "is_urgent"]
    search_fields = []
    ordering_fields = ["created_at", "case_number", "expected_completion"]

    def filter_queryset(self, queryset):
        qs = super().filter_queryset(queryset)
        search = self.request.query_params.get("search", "").strip()
        if search:
            # 2026-11-04（用户要求）：补上「外部编号 / 样本编号 / 代理」；
            # 销售(sales_person) 本来就在，代理另外存在 applicant（越南/MV/ALB/BCC…），两个都搜
            qs = qs.filter(
                Q(case_number__icontains=search)
                | Q(pt_number__icontains=search)
                | Q(clinic_name__icontains=search)
                | Q(sales_person__icontains=search)
                | Q(applicant__icontains=search)
                | Q(case_samples__test_sample_id__icontains=search)       # PT72583W / H / _R1
                | Q(case_samples__sample__external_id__icontains=search)  # VGBR* / ALB03 / MED18
                | Q(case_samples__sample__patient_name__icontains=search)
            ).distinct()
        wf = self.request.query_params.get("workflow_status", "").strip()
        if wf:
            qs = qs.filter(case_samples__workflow_stage=wf).distinct()
        return qs

    def get_serializer_context(self):
        """列表接口预置 plasma_tubes_map：一条 SQL 覆盖整页孕妇样本的前处理记录，
        避免 CaseSampleSerializer.plasma_tubes 逐样本查询（原每样本 1 条 SQL）。"""
        ctx = super().get_serializer_context()
        if getattr(self, "action", None) == "list":
            try:
                from .models import NipptPreProcessingSample
                # 2026-11-04：分页结果已经取到了，直接复用这一页的案例 id。
                # 原来又跑一次 filter_queryset(...).values_list("id") —— 检索时等于
                # 把「三表 join + DISTINCT」的模糊查询再执行一遍（每次列表请求 3 次里最浪费的一次）
                _page = getattr(getattr(self, "paginator", None), "page", None)
                if _page is not None:
                    case_ids = [obj.id for obj in _page]
                else:
                    case_ids = list(self.filter_queryset(self.get_queryset()).values_list("id", flat=True))
                m = {}
                if case_ids:
                    rows = (NipptPreProcessingSample.objects
                            .filter(case_id__in=case_ids)
                            .only("case_sample_ids", "aliquot_tubes", "created_at")
                            .order_by("created_at"))          # 升序 → 后者覆盖前者 = 取最新
                    for r in rows:
                        for cid in (r.case_sample_ids or []):
                            m[str(cid)] = r.aliquot_tubes
                ctx["plasma_tubes_map"] = m
            except Exception:
                pass    # 兜底：失败则回退为逐样本查询，不影响功能
        return ctx

    def get_queryset(self):
        qs = Case.objects.prefetch_related("case_samples__sample").select_related("panel").all()
        # ?receiving=1 —— 样本签收页专用：只回「含待签收/已签收/拒收样本」的 case。
        # 这三个条件恰好覆盖签收页三个 Tab（REGISTERED / 工序=RECEIVED / REJECTED），
        # 所以「Tab 计数与列表同源」的设计不受影响；不传该参数的其他页面行为完全不变。
        if str(self.request.query_params.get("receiving", "")).lower() in ("1", "true", "yes"):
            from django.db.models import Q
            qs = qs.filter(
                Q(case_samples__sample__status="REGISTERED")
                | Q(case_samples__workflow_stage="RECEIVED")
                | Q(case_samples__sample__status="REJECTED")
            ).distinct()
        # Support comma-separated status values (e.g. ?status=REGISTERED,RECEIVING)
        status_param = self.request.query_params.get("status", "")
        if status_param:
            statuses = [s.strip() for s in status_param.split(",") if s.strip()]
            # 按样本级状态过滤（避免 Case 状态与样本状态不一致导致拒收样本泄漏）
            qs = qs.filter(case_samples__sample__status__in=statuses).distinct()
        # ?case_status= —— 按【案例级】状态过滤（小程序案例列表用）。
        # 语义区分：?status= 是「样本状态」口径（签收页沿用）；?workflow_status= 是「样本工序阶段」；
        # 本参数过滤 Case.status，支持逗号多值（如 ?case_status=REGISTERED,RECEIVED）。
        case_status_param = self.request.query_params.get("case_status", "").strip()
        if case_status_param:
            case_statuses = [v.strip() for v in case_status_param.split(",") if v.strip()]
            qs = qs.filter(status__in=case_statuses)
        # Source/applicant filter
        applicant = self.request.query_params.get("applicant", "").strip()
        if applicant:
            # 2026-11-30：来源筛选是下拉精确值 → 精确匹配。
            # 原来 icontains 会让「美国」同时命中「CYJ美国」、「巴西」命中「巴西万基」。
            qs = qs.filter(case_samples__sample__sample_source=applicant).distinct()
        # Date range filter
        date_after = self.request.query_params.get("created_after", "").strip()
        if date_after:
            qs = qs.filter(created_at__date__gte=date_after)
        date_before = self.request.query_params.get("created_before", "").strip()
        if date_before:
            qs = qs.filter(created_at__date__lte=date_before)

        # 签收时间过滤（按首个样本 received_at）
        received_after = self.request.query_params.get("received_after", "").strip()
        if received_after:
            qs = qs.filter(case_samples__received_at__date__gte=received_after).distinct()
        received_before = self.request.query_params.get("received_before", "").strip()
        if received_before:
            qs = qs.filter(case_samples__received_at__date__lte=received_before).distinct()

        # 有重采样本的 Case
        has_resample = self.request.query_params.get("has_resample", "").strip().lower()
        if has_resample == "true":
            qs = qs.filter(case_samples__resample_of__isnull=False).distinct()
        elif has_resample == "false":
            qs = qs.exclude(case_samples__resample_of__isnull=False).distinct()
        # 站点隔离：仅对实验室/机构账号生效。销售账号的数据范围由下方 created_by /
        # sales_extra_scope 规则决定（导入案例 site 多为空，不能再被站点过滤挡掉）。
        if self.request.user.site_id and not _is_sales_scoped(self.request.user):
            qs = qs.filter(site=self.request.user.site)
        # 销售账号（小程序自助注册）：只返回本人登记的案例（数据隔离）。
        # 2026-10-26：User.sales_extra_scope 配置了外部编号时，样本 external_id 命中的案例也可见
        # （例如王荔春名下样本：外部编号填「王荔春」的案例）。
        if _is_sales_scoped(self.request.user):
            from django.db.models import Q as _Q
            cond = _Q(created_by=self.request.user)
            _extra = [x.strip() for x in (getattr(self.request.user, "sales_extra_scope", "") or "").split(",") if x.strip()]
            if _extra:
                cond |= _Q(case_samples__sample__external_id__in=_extra)
            qs = qs.filter(cond).distinct()
        return qs

    def get_serializer_class(self):
        if self.action == "list":
            return CaseListSerializer
        if self.action == "create":
            return CaseCreateSerializer
        return CaseDetailSerializer

    def perform_create(self, serializer):
        # 销售自助注册账号登记时，自动补上 sales_person（供 Web 端展示）
        extra = {}
        if _is_sales_scoped(self.request.user) and not serializer.validated_data.get(
            "sales_person"
        ):
            extra["sales_person"] = self.request.user.first_name or self.request.user.username
        case = serializer.save(**extra)
        log_audit(self.request, "CREATE", case, changes={
            "case_number": {"old": "", "new": case.case_number},
            "pt_number": {"old": "", "new": case.pt_number or ""},
        }, entity_type="case", entity_repr=str(case))

    # ── 案例管理编辑：可编辑白名单与锁定判定 ──────────────────────────
    # Case 级可编辑字段（编号/状态/流程/site/created_by/时间戳 绝不放开）
    CASE_EDITABLE_FIELDS = [
        "gestational_age_weeks", "gestational_age_days", "multiple_gestation",
        "clinic_name", "clinic_contact", "sales_person",
        "applicant", "phone", "email", "report_version",
        "collection_method", "application_signed", "expected_completion",
        "risk_warnings", "registration_type", "notes", "is_urgent",
        # 2026-10-15 三端打通：登记/编辑均可维护这三项
        "calculation_method", "twin_type", "application_date",
    ]
    # 样本级可编辑字段（实际写入 cs.sample）
    SAMPLE_EDITABLE_FIELDS = ["patient_name", "collection_date"]
    # 备注：任何状态都可改
    NOTE_FIELDS = ["collection_notes", "receipt_note"]
    STAGE_DISPLAY = {
        "REGISTERED": "已登记", "PRE_PROCESSING": "前处理", "EXTRACTION": "提取",
        "LIBRARY": "文库构建", "POOLING": "定量Pooling", "HYB_SEQ": "杂交测序",
        "BIOINFO": "生信分析", "REPORT_DRAFT": "报告草稿", "COMPLETED": "已完成",
    }

    def _sample_lock_reason(self, case, cs):
        """样本锁定原因：None=可编辑；否则返回中文原因。

        ① 已匹配：同 case 内存在共享同一 external_id 的另一 CaseSample（导入补样合并过）
        ② 已进实验：workflow_stage != REGISTERED
        """
        ext = (getattr(cs.sample, "external_id", "") or "").strip()
        if ext:
            dup = CaseSample.objects.filter(
                case=case, sample__external_id=ext
            ).exclude(id=cs.id).exists()
            if dup:
                return "已与导入样本匹配"
        stage = cs.workflow_stage or "REGISTERED"
        if stage != "REGISTERED":
            return "已进实验（%s）" % self.STAGE_DISPLAY.get(stage, stage)
        return None

    def _sample_matched_reason(self, case, cs):
        """只判「已与导入样本匹配」这一条锁（外部编号专用）。

        外部编号改动只避开这一条：同案例内已有另一条共享同一编号（导入补样合并过），
        改了会破坏匹配关系。已进实验/已出报告仍允许改（修正录入错误，用户 2026-10-13）。
        """
        ext = (getattr(cs.sample, "external_id", "") or "").strip()
        if ext and CaseSample.objects.filter(
            case=case, sample__external_id=ext
        ).exclude(id=cs.id).exists():
            return "已与导入样本匹配（同案例共享同一编号）"
        return None

    def _external_id_target(self, case):
        """外部编号在界面上是「案例级」展示，实际落在样本上。

        取法必须与案例列表「外部编号」列一致：母亲样本 → 任一有值的样本 → 第一条。
        """
        css = list(case.case_samples.select_related("sample").order_by("role", "created_at"))
        for cs in css:
            if cs.role == "MOTHER":
                return cs
        for cs in css:
            if (cs.sample.external_id or "").strip():
                return cs
        return css[0] if css else None

    @action(detail=False, methods=["get"], url_path="report-versions")
    def report_versions(self, request):
        """报告版本候选项：预设清单 + 库里已用过的值（登记时可自由输入新增）"""
        presets = ["英文", "英繁", "英文-美", "泰国", "法语", "意大利",
                   "西班牙", "加纳", "印度", "德语", "澳洲", "巴西"]
        used = list(
            Case.objects.exclude(report_version="").exclude(report_version__isnull=True)
            .values_list("report_version", flat=True).distinct()
        )
        return Response({"presets": presets, "used": used,
                         "options": presets + [u for u in used if u not in presets]})

    @action(detail=True, methods=["get"])
    def notes_summary(self, request, pk=None):
        """实时汇总各工序的样本级备注（qc_note / note），只读。

        设计：不改工序模块、不冗余写库 —— 读取时从各工序样本表实时聚合，
        天然带「工序名 + 时间 + 操作人」，工序备注改了自动同步。
        """
        from lims.core.timefmt import bj
        case = self.get_object()
        cs_list = list(case.case_samples.select_related("sample").all())
        id2label = {}
        for cs in cs_list:
            id2label[str(cs.id)] = "%s (%s)" % (cs.sample.sample_id, cs.sample.patient_name or "")

        MODELS = [
            ("前处理", NipptPreProcessingSample),
            ("提取", NipptExtractionSample),
            ("文库构建", NipptLibrarySample),
            ("定量Pooling", NipptPoolingSample),
            ("杂交测序", NipptHybSeqSample),
            ("生信分析", NipptBioinfoSample),
        ]
        out = []
        for label, M in MODELS:
            if M is None:
                continue
            try:
                recs = M.objects.exclude(case_sample_ids=[]).order_by("-processed_at", "-id")
            except Exception:
                try:
                    recs = M.objects.all().order_by("-processed_at", "-id")
                except Exception:
                    continue
            for rec in recs:
                ids = rec.case_sample_ids or []
                if not isinstance(ids, list):
                    continue
                hits = [str(i) for i in ids if str(i) in id2label]
                if not hits:
                    continue
                note = (getattr(rec, "qc_note", "") or "").strip()
                if not note:
                    continue
                op = getattr(rec, "operator", None)
                out.append({
                    "stage": label,
                    "sample_ids": id2label[hits[0]] if len(hits) == 1 else "%d 个样本" % len(hits),
                    "note": note,
                    "time": bj(rec.processed_at, "%Y-%m-%d %H:%M") if getattr(rec, "processed_at", None) else "",
                    "operator": (
                        getattr(op, "real_name", None)
                        or (op.get_full_name() if hasattr(op, "get_full_name") else None)
                        or getattr(op, "username", None)
                        or ""
                    ) if op else "",
                })
        out.sort(key=lambda x: x["time"] or "", reverse=True)
        return Response({"count": len(out), "results": out})

    @action(detail=True, methods=["get"])
    def editable_state(self, request, pk=None):
        """返回该案例的可编辑状态：案例级是否可编辑 + 每个样本的锁定原因。"""
        case = self.get_object()
        samples = []
        for cs in case.case_samples.select_related("sample").order_by("role", "created_at"):
            samples.append({
                "id": str(cs.id),
                "sample_id": cs.sample.sample_id,
                "patient_name": cs.sample.patient_name or "",
                "collection_date": str(cs.sample.collection_date) if cs.sample.collection_date else "",
                "collection_notes": cs.collection_notes or "",
                "role": cs.role,
                "workflow_stage": cs.workflow_stage,
                "locked": bool(self._sample_lock_reason(case, cs)),
                "lock_reason": self._sample_lock_reason(case, cs) or "",
            })
        case_locked = all(s["locked"] for s in samples) if samples else False
        # 2026-11-18：额外信息落点 = 母亲样本（与报告模块 set-gender-info 同一口径）
        _mom = case.case_samples.filter(role="MOTHER").select_related("sample").first()
        _graw = ((_mom.sample.gender_info or "").strip() if (_mom and _mom.sample_id) else "")
        _gval = _graw if _graw in ("Yes", "No") else ""
        # 外部编号（案例级）：写在目标样本上，单独一把更宽松的锁
        _tgt = self._external_id_target(case)
        _ext_reason = self._sample_matched_reason(case, _tgt) if _tgt else None
        return Response({
            "case_editable": not case_locked,
            "case_locked_reason": "全部样本均已锁定" if case_locked else "",
            "external_id": (_tgt.sample.external_id or "") if _tgt else "",
            "external_id_locked": bool(_ext_reason),
            "external_id_lock_reason": _ext_reason or "",
            "external_id_target": (_tgt.sample.sample_id if _tgt else ""),
            # 2026-11-18：gender（= 报告模块「额外信息」列同一字段，存母亲样本 gender_info）。
            #   只认 Yes/No，其它值一律当未填（报告引擎只认 Yes 才出性别报告）。
            "gender_info": _gval,
            "gender_target": (_mom.sample.sample_id if (_mom and _mom.sample_id) else ""),
            "gender_editable": bool(_mom and _mom.sample_id),
            "samples": samples,
        })

    def _apply_case_edit(self, request, case):
        """案例管理编辑：edited_by 必填；G1 案例级 + G2/G3 样本级 + 备注。"""
        from lims.apps.audit.utils import log_audit

        edited_by = (request.data.get("edited_by") or "").strip()
        if not edited_by:
            raise ValidationError({"edited_by": "请填写编辑人"})

        changes = {}
        # ── 阶段一：全量校验（先不写，避免部分成功）──
        sample_plan = []          # [(cs, {field: (old, new)})]
        for item in (request.data.get("case_samples") or []):
            cs_id = item.get("id")
            if not cs_id:
                raise ValidationError({"case_samples": "缺少样本 id"})
            cs = case.case_samples.filter(id=cs_id).select_related("sample").first()
            if not cs:
                raise ValidationError({"case_samples": "样本不属于该案例: %s" % cs_id})

            reason = self._sample_lock_reason(case, cs)
            plan = {}
            # 受锁字段（姓名/采集日期）
            for f in self.SAMPLE_EDITABLE_FIELDS:
                if f not in item:
                    continue
                if reason:
                    raise ValidationError({
                        "case_samples": "%s 已锁定（%s），不可修改 %s" % (cs.sample.sample_id, reason, f)
                    })
                new = item.get(f)
                if f == "patient_name":
                    new = (new or "").strip()
                    if not new:
                        raise ValidationError({"case_samples": "姓名不能为空"})
                    old = cs.sample.patient_name or ""
                else:  # collection_date（必填，不允许清空）
                    if not new:
                        raise ValidationError({"case_samples": "采集日期不能为空（必填字段）"})
                    old = str(cs.sample.collection_date) if cs.sample.collection_date else ""
                if str(old) != str(new):
                    plan[f] = (old, new)
            # 备注：任何状态都可改
            for f in self.NOTE_FIELDS:
                if f not in item:
                    continue
                new = item.get(f)
                if new is None:
                    continue
                old = getattr(cs, f, "") or ""
                if str(old) != str(new):
                    plan[f] = (old, new)
            if plan:
                sample_plan.append((cs, plan))

        case_plan = {}
        for f in self.CASE_EDITABLE_FIELDS:
            if f not in request.data:
                continue
            new = request.data.get(f)
            old = getattr(case, f)
            # 风险提示是列表，按集合比较，顺序不同不算变更
            if f == "risk_warnings":
                _nl = [str(x) for x in (new or [])]
                _ol = [str(x) for x in (old or [])]
                if sorted(_nl) != sorted(_ol):
                    case_plan[f] = (_ol, _nl)
                continue
            # 空字符串归一（数值/布尔字段除外）
            if isinstance(new, str):
                new = new.strip()
                if f in ("gestational_age_weeks", "gestational_age_days", "expected_completion") and new == "":
                    new = None
            if str(old) != str(new):
                case_plan[f] = (old, new)

        # 外部编号（案例级展示 → 写入目标样本；只避开"已匹配"锁）
        ext_plan = None
        if "external_id" in request.data:
            _tgt = self._external_id_target(case)
            if _tgt is None:
                raise ValidationError({"external_id": "该案例下没有样本，无法写入外部编号"})
            _new = (request.data.get("external_id") or "").strip()
            _old = (_tgt.sample.external_id or "").strip()
            # ⚠️ 2026-10-15 修复：锁定检查必须放在「值真的变了」**之后**。
            # 原顺序先查锁定 → 而前端每次保存都会带 external_id（哪怕没改），
            # 于是只要案例属于「同案例共享同一编号」（导入补样合并过）的受保护情形，
            # 改任何别的字段都会被误拦成 400（且错误挂在 external_id 键下，
            # 前端读不到 → 只显示 AxiosError: 400，用户完全看不出原因）。
            # 本方法注释写的是「外部编号**改动**只避开这一条锁」——没改动就不该拦。
            if _new != _old:
                _reason = self._sample_matched_reason(case, _tgt)
                if _reason:
                    raise ValidationError({
                        "external_id": "%s 已锁定（%s），不可修改外部编号" % (_tgt.sample.sample_id, _reason)
                    })
                ext_plan = (_tgt, _old, _new)

        # gender（额外信息）：写母亲样本 gender_info。与报告模块 set-gender-info 同一口径
        #   —— 不受样本锁定限制（报告模块随时可改），但改动一定进审计。
        gender_plan = None
        if "gender_info" in request.data:
            _raw = str(request.data.get("gender_info") or "").strip()
            _new = _raw if _raw in ("Yes", "No") else ""
            _mom = case.case_samples.filter(role="MOTHER").select_related("sample").first()
            # 没有母亲样本 → 静默跳过（不能让「改别的字段」被这个字段卡成 400）
            if _mom is not None and _mom.sample_id:
                _old = (_mom.sample.gender_info or "").strip()
                if _old != _new:
                    gender_plan = (_mom.sample, _old, _new)

        if not case_plan and not sample_plan and not ext_plan and not gender_plan:
            return Response({"updated": 0, "changes": {}, "message": "没有变更"})

        # ── 阶段二：写入 ──
        with transaction.atomic():
            if case_plan:
                for f, (old, new) in case_plan.items():
                    setattr(case, f, new)
                case.save(update_fields=list(case_plan.keys()) + ["updated_at"])
                for f, (old, new) in case_plan.items():
                    changes[f] = {"old": "" if old is None else str(old),
                                  "new": "" if new is None else str(new)}
            for cs, plan in sample_plan:
                sample_updates = {}
                cs_updates = {}
                # 审计键加样本标识前缀，避免同案例多样本互相覆盖
                prefix = cs.sample.sample_id or str(cs.id)
                for f, (old, new) in plan.items():
                    if f in self.SAMPLE_EDITABLE_FIELDS:
                        setattr(cs.sample, f, new)
                        sample_updates[f] = True
                    else:
                        setattr(cs, f, new)
                        cs_updates[f] = True
                    changes["%s.%s" % (prefix, f)] = {
                        "old": "" if old is None else str(old),
                        "new": "" if new is None else str(new),
                    }
                if sample_updates:
                    cs.sample.save(update_fields=list(sample_updates.keys()) + ["updated_at"])
                if cs_updates:
                    cs.save(update_fields=list(cs_updates.keys()) + ["updated_at"])

            if ext_plan:
                _tgt, _old, _new = ext_plan
                _tgt.sample.external_id = _new
                _tgt.sample.save(update_fields=["external_id", "updated_at"])
                changes["external_id"] = {"old": _old, "new": _new}

            if gender_plan:
                _sp, _old, _new = gender_plan
                _sp.gender_info = _new
                _sp.save(update_fields=["gender_info", "updated_at"])
                changes["gender_info"] = {"old": _old, "new": _new}

            changes["edited_by"] = {"old": "", "new": edited_by}
            changes["source"] = {"old": "", "new": "case_manage_edit"}
            log_audit(
                request, "UPDATE", case, changes=changes,
                entity_type="case", entity_repr=case.case_number,
            )

        return Response({"updated": len(case_plan) + sum(len(p) for _, p in sample_plan)
                         + (1 if ext_plan else 0) + (1 if gender_plan else 0),
                         "changes": changes})

    def partial_update(self, request, *args, **kwargs):
        """行内编辑保存：请求带 case_sample_id 时，更新指定样本的可编辑字段。
        （原实现被 DRF 默认逻辑忽略，导致签收页行内编辑静默不保存）

        案例管理编辑：带 edited_by / case_samples 时走 _apply_case_edit。
        """
        cs_id = request.data.get("case_sample_id")
        if cs_id:
            case = self.get_object()
            cs = case.case_samples.filter(id=cs_id).first()
            if not cs:
                raise NotFound("Sample not found in this case")
            EDITABLE = ["receipt_note", "actual_sample_type", "preservation_method",
                        "collection_notes"]
            updated = []
            for field in EDITABLE:
                if field in request.data:
                    setattr(cs, field, request.data.get(field) or "")
                    updated.append(field)
            if updated:
                cs.save(update_fields=updated + ["updated_at"])
            return self.retrieve(request, *args, **kwargs)

        # 案例管理编辑（带编辑人）
        if "edited_by" in request.data or "case_samples" in request.data:
            case = self.get_object()
            return self._apply_case_edit(request, case)

        # 堵漏：请求若含可编辑字段却没带 edited_by，说明绕过了编辑流程 → 拒绝
        # （is_urgent 是「加急」按钮独立调用，不在此列）
        guarded = set(self.CASE_EDITABLE_FIELDS) - {"is_urgent"}
        touched = [f for f in guarded if f in request.data]
        if touched:
            raise ValidationError({
                "edited_by": "请填写编辑人后再保存（涉及字段: %s）" % ", ".join(sorted(touched))
            })

        return super().partial_update(request, *args, **kwargs)

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser, JSONParser])
    def parse_nippt_docs(self, request):
        """巴西送检单 Word 解析：上传多个 .docx，解析并查重，不创建数据。"""
        from .nippt_docx_parser import parse_docx_bytes, NipptDocxParseError
        from .nippt_xlsx_parser import parse_xlsx_bytes as parse_xlsx

        files = request.FILES.getlist("files")
        if not files:
            raise ValidationError("请上传至少一个文件（.docx 或 .xlsx）")

        cases = []
        nipt_files = []
        error_files = []
        duplicate_files = []
        seen_seq_files = {}

        for f in files:
            fname = f.name
            lower = fname.lower()
            try:
                data = f.read()
                if len(data) > 20 * 1024 * 1024:
                    raise ValidationError("文件超过 20MB")
                if lower.endswith(".xlsx"):
                    parsed_cases, nipt_rows = parse_xlsx(data, fname)
                    for nr in nipt_rows:
                        nipt_files.append({"file": fname, "test_item": nr.get("test_item", "")})
                    for r in parsed_cases:
                        seq = r["seq"]
                        if seq in seen_seq_files:
                            duplicate_files.append({"file": fname, "seq": seq, "merged_with": seen_seq_files[seq]})
                            existing = next((c for c in cases if c["seq"] == seq), None)
                            if existing:
                                existing["fathers"].extend(r["fathers"])
                            continue
                        seen_seq_files[seq] = fname
                        cases.append(r)
                    continue
                if not lower.endswith(".docx"):
                    error_files.append({"file": fname, "error": "仅支持 .docx / .xlsx 文件"})
                    continue
                r = parse_docx_bytes(data, fname)
            except NipptDocxParseError as e:
                error_files.append({"file": fname, "error": str(e)})
                continue
            except Exception as e:
                error_files.append({"file": fname, "error": f"解析异常: {str(e)[:200]}"})
                continue

            if r.get("_nipt"):
                nipt_files.append({"file": fname, "test_item": r.get("test_item", "")})
                continue

            seq = r["seq"]
            if seq in seen_seq_files:
                # 同批内重复 Seq：合并疑父
                duplicate_files.append({"file": fname, "seq": seq, "merged_with": seen_seq_files[seq]})
                existing = next((c for c in cases if c["seq"] == seq), None)
                if existing:
                    existing["fathers"].extend(r["fathers"])
                continue
            seen_seq_files[seq] = fname
            cases.append(r)

        # 查重：库中已存在的 Seq（附补样判定）
        existing_seqs = []
        existing_info = []
        if cases:
            seqs = [c["seq"] for c in cases]
            existing_seqs = list(
                Sample.objects.filter(external_id__in=seqs).values_list("external_id", flat=True)
            )
            existing_set = set(existing_seqs)
            for c in cases:
                if c["seq"] not in existing_set:
                    continue
                cs = CaseSample.objects.filter(
                    sample__external_id=c["seq"]
                ).select_related("case").first()
                if not cs:
                    continue
                kind = _classify_supplement_kind(c.get("remarks_raw") or c.get("notes") or "")
                existing_info.append({
                    "seq": c["seq"], "kind": kind,
                    "case_number": cs.case.case_number,
                    # 2026-12-10：预览显示「报告日期 旧→新」（C1）
                    "expected_completion": str(cs.case.expected_completion or ""),
                })

        # ── 备注引用原案例编号（VGBR*）：判定能否作为男性补充样本并入原案例 ──
        reuse_info = []
        for c in cases:
            rid = (c.get("reuse_external_id") or "").strip()
            if not rid:
                continue
            info = {
                "seq": c["seq"], "reuse_seq": rid, "found": False,
                "mother_name_file": c.get("mother_name") or "",
                "fathers": [{"name": f.get("name") or "",
                             "sample_types": f.get("sample_types") or []}
                            for f in (c.get("fathers") or [])],
                "blocked": False, "block_reason": "",
            }
            tcs = (CaseSample.objects.filter(sample__external_id=rid)
                   .select_related("case").first())
            if tcs is not None:
                target = tcs.case
                m = (target.case_samples.filter(role=CaseSample.Role.MOTHER)
                     .select_related("sample").first())
                existing_mother = m.sample.patient_name if m else ""
                info.update({
                    "found": True,
                    "case_number": target.case_number,
                    "pt_number": target.pt_number or "",
                    "mother_name_existing": existing_mother,
                    "mother_match": _names_match(existing_mother, c.get("mother_name") or ""),
                    "existing_samples": [
                        {"role": cs.role, "name": cs.sample.patient_name,
                         "sample_source": cs.sample_source,
                         "sample_source_display": cs.get_sample_source_display(),
                         "test_sample_id": cs.test_sample_id or ""}
                        for cs in target.case_samples.select_related("sample").order_by("created_at")
                    ],
                })
                if not info["mother_match"]:
                    info["blocked"] = True
                    info["block_reason"] = "孕妇姓名与原案例不一致（原案例孕妇：%s）" % (existing_mother or "—")
            reuse_info.append(info)

        return Response({
            "cases": cases,
            "nipt_files": nipt_files,
            "error_files": error_files,
            "duplicate_files": duplicate_files,
            "existing": existing_seqs,
            "existing_info": existing_info,
            "reuse_info": reuse_info,
            "case_count": len(cases),
            "nipt_count": len(nipt_files),
            "error_count": len(error_files),
        })

    @action(detail=False, methods=["post"])
    def batch_import_nippt(self, request):
        """巴西送检单批量导入：按 Seq 分组的 Case 列表，事务创建（防重：external_id）。"""
        from datetime import datetime

        serializer = NipptBatchImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        dry_run = str(request.data.get("dry_run", "")).lower() in ("true", "1", "yes")
        if dry_run:
            existing = [
                item["seq"] for item in serializer.validated_data["cases"]
                if Sample.objects.filter(external_id=item["seq"]).exists()
            ]
            return Response({"dry_run": True, "existing": existing})

        def parse_d(d):
            """DD/MM/YYYY -> date, 失败返回 None"""
            if not d:
                return None
            try:
                return datetime.strptime(d.strip(), "%d/%m/%Y").date()
            except (ValueError, AttributeError):
                try:
                    return datetime.strptime(d.strip(), "%d-%m-%Y").date()
                except (ValueError, AttributeError):
                    return None

        created, skipped, errors, merged = [], [], [], []
        reuse_missing = []
        date_updated = []        # 2026-12-10：补样/重采同步报告日期的明细（C3）
        for item in serializer.validated_data["cases"]:
            seq = item["seq"]
            merge_kind = (item.get("merge_kind") or "").strip()
            if Sample.objects.filter(external_id=seq).exists():
                if not merge_kind:
                    skipped.append({"seq": seq, "reason": "exists"})
                    continue
                # ── 补样/重采合并到原 Case ──
                try:
                    with transaction.atomic():
                        existing_cs = CaseSample.objects.filter(
                            sample__external_id=seq
                        ).select_related("case").first()
                        if not existing_cs:
                            skipped.append({"seq": seq, "reason": "exists"})
                            continue
                        case = existing_cs.case
                        kind = merge_kind
                        if kind == "FORCE":
                            kind = "MOTHER" if (item.get("mother_name") or "").strip() else "FATHER"
                        created_father = 0
                        if kind == "MOTHER":
                            sup = SupplementSerializer(data={
                                "role": "MOTHER",
                                "patient_name": item["mother_name"],
                                "sample_types": ["BLOOD"],
                                "external_id": seq,
                                "notes": item.get("notes") or "",
                            }, context={"case": case, "request": request})
                            sup.is_valid(raise_exception=True)
                            sup.save()
                        else:
                            for f in item["fathers"]:
                                if not f["name"] or f["name"] == "-":
                                    continue
                                sup = SupplementSerializer(data={
                                    "role": "ALLEGED_FATHER",
                                    "patient_name": f["name"],
                                    "sample_types": f.get("sample_types") or ["BLOOD"],
                                    "external_id": seq,
                                    "notes": item.get("notes") or "",
                                }, context={"case": case, "request": request})
                                sup.is_valid(raise_exception=True)
                                sup.save()
                                created_father += 1
                        if item.get("is_urgent") and not case.is_urgent:
                            case.is_urgent = True
                            case.save(update_fields=["is_urgent", "updated_at"])
                        # 2026-12-10（用户口径 A1）：补样/重采导入要同步报告日期
                        d = _sync_case_report_date(request, case, item.get("expected_completion"), seq)
                        if d is not None:
                            date_updated.append(d)
                        merged.append({"seq": seq, "case_number": case.case_number, "kind": kind,
                                       "report_date": (d or {}).get("new", "")})
                except Exception as e:
                    errors.append({"seq": seq, "error": str(e)[:300]})
                continue
            # ── 备注引用原案例编号（VGBR*）→ 男性补充样本并入原案例（用户 2026-11-03）──
            reuse_seq = (item.get("reuse_external_id") or "").strip()
            if reuse_seq:
                target_cs = (CaseSample.objects.filter(sample__external_id=reuse_seq)
                             .select_related("case").first())
                if target_cs is not None:
                    target_case = target_cs.case
                    mother_cs = (target_case.case_samples.filter(role=CaseSample.Role.MOTHER)
                                 .select_related("sample").first())
                    existing_mother = mother_cs.sample.patient_name if mother_cs else ""
                    if existing_mother and not _names_match(existing_mother, item["mother_name"]):
                        errors.append({"seq": seq,
                                       "error": "孕妇姓名与原案例不一致，已阻止导入（原案例孕妇：%s）"
                                                % existing_mother})
                        continue
                    try:
                        with transaction.atomic():
                            made, dup_skipped = _add_father_supplements(
                                request, target_case, item, seq)
                            if item.get("is_urgent") and not target_case.is_urgent:
                                target_case.is_urgent = True
                                target_case.save(update_fields=["is_urgent", "updated_at"])
                            # 2026-12-10（B1）：REUSE（男性补充样本并入原案例）同样同步报告日期
                            d = _sync_case_report_date(request, target_case,
                                                       item.get("expected_completion"), seq)
                            if d is not None:
                                date_updated.append(d)
                            if made:
                                log_audit(request, "UPDATE", target_case, changes={
                                    "来源": {"old": "", "new": "巴西导入：复用原案例材料（男性补充样本）"},
                                    "原案例编号": {"old": "", "new": reuse_seq},
                                    "本次编号": {"old": "", "new": seq},
                                    "新增样本": {"old": "", "new": "、".join(
                                        "%s/%s" % (x["name"], x["sample_type"]) for x in made)},
                                    "跳过(已存在)": {"old": "", "new": "、".join(
                                        "%s/%s" % (x["name"], x["sample_type"]) for x in dup_skipped) or "无"},
                                }, entity_type="case", entity_repr=target_case.case_number)
                        merged.append({"seq": seq, "case_number": target_case.case_number,
                                       "kind": "REUSE", "reuse_seq": reuse_seq,
                                       "created_samples": made,
                                       "skipped_duplicates": dup_skipped})
                    except Exception as e:
                        errors.append({"seq": seq, "error": str(e)[:300]})
                    continue
                # 原案例找不到 → 照常新建（结果里标注）
                reuse_missing.append(seq)

            try:
                with transaction.atomic():
                    father_names = [f["name"] for f in item["fathers"] if f["name"] and f["name"] != "-"]
                    father_sample_types = [
                        f["sample_types"] or ["BLOOD"]
                        for f in item["fathers"] if f["name"] and f["name"] != "-"
                    ]
                    mother_dob = parse_d(item["mother_dob"])

                    # 2026-12-14：先按列宽自检，超长时明确告知是哪个字段（DB 原生报错只有
                    # "value too long for type character varying(50)"，用户会误读成编号太长）
                    _too_long = []
                    for _label, _val, _lim in (
                        ("价格 price", item.get("price"), 100),
                        ("余额 balance", item.get("balance"), 200),
                        ("证件号 id_card", item.get("mother_id_card"), 50),
                        ("管号 tube_no", item.get("mother_tube_no"), 50),
                        ("快递单号 fedex_no", item.get("fedex_no"), 50),
                        ("性别 gender_info", item.get("gender_info"), 50),
                    ):
                        if _val and len(str(_val)) > _lim:
                            _too_long.append("%s %d 字符（上限 %d）：%s"
                                             % (_label, len(str(_val)), _lim, str(_val)[:40]))
                    if _too_long:
                        errors.append({"seq": seq, "error": "字段过长 —— " + "；".join(_too_long)})
                        continue

                    create_data = {
                        "mother_name": item["mother_name"],
                        "father_names": father_names,
                        "father_sample_types": father_sample_types,
                        "gestational_age_weeks": item.get("gestational_age_weeks"),
                        "sample_source": "巴西",
                        "report_version": "巴西",
                        "sales_person": item["sales_person"],
                        "notes": item["notes"],
                        "external_id": seq,
                        "registration_type": "FIRST",
                    }
                    if item.get("is_urgent"):
                        create_data["is_urgent"] = True
                    if mother_dob:
                        create_data["mother_dob"] = mother_dob.isoformat()
                    create_serializer = CaseCreateSerializer(data=create_data, context={"request": request})
                    create_serializer.is_valid(raise_exception=True)
                    case = create_serializer.save()

                    # 附加字段：母亲
                    mother_cs = case.case_samples.filter(role=CaseSample.Role.MOTHER).select_related("sample").first()
                    if mother_cs:
                        m = mother_cs.sample
                        m.id_card = item["mother_id_card"] or ""
                        m.tube_no = item.get("mother_tube_no", "") or ""
                        m.price = item["price"] or ""
                        m.balance = item["balance"] or ""
                        m.gender_info = item["gender_info"] or ""
                        cd = parse_d(item["collection_date"])
                        if cd:
                            m.collection_date = cd
                        fx = item.get("fedex_no", "") or ""
                        if fx:
                            m.fedex_no = fx
                        m.save(update_fields=[
                            "id_card", "tube_no", "price", "balance", "gender_info",
                            "collection_date", "fedex_no", "updated_at",
                        ])
                    # 采集地点存母亲 CaseSample.collection_site
                    site = item.get("collection_site", "") or ""
                    if site and mother_cs:
                        mother_cs.collection_site = site
                        mother_cs.save(update_fields=["collection_site", "updated_at"])
                    # 附加字段：疑父 id_card
                    for f in item["fathers"]:
                        f_id = f.get("id_card") or ""
                        f_tube = f.get("tube_no") or ""
                        if not f["name"] or f["name"] == "-" or (not f_id and not f_tube):
                            continue
                        fcss = case.case_samples.filter(
                            role=CaseSample.Role.ALLEGED_FATHER,
                            sample__patient_name=f["name"],
                        ).select_related("sample")
                        for cs in fcss:
                            cs.sample.id_card = f_id
                            cs.sample.tube_no = f_tube
                            if fx:
                                cs.sample.fedex_no = fx
                            cs.sample.save(update_fields=["id_card", "tube_no", "fedex_no", "updated_at"])
                    # 报告截止日期
                    due = parse_d(item["expected_completion"])
                    if due:
                        case.expected_completion = due
                        case.save(update_fields=["expected_completion", "updated_at"])

                    created.append({"seq": seq, "case_number": case.case_number})
                    log_audit(request, "CREATE", case, changes={
                        "source": {"old": "", "new": "batch_import_nippt"},
                        "seq": {"old": "", "new": seq},
                    }, entity_type="case", entity_repr=str(case))
            except Exception as e:
                errors.append({"seq": seq, "error": str(e)[:300]})

        return Response({
            "created": created,
            "skipped": skipped,
            "errors": errors,
            "merged": merged,
            "date_updated": [d for d in date_updated if d.get("changed")],
            "date_skipped": [d for d in date_updated if not d.get("changed")],
            "created_count": len(created),
            "skipped_count": len(skipped),
            "error_count": len(errors),
            "merged_count": len(merged),
            "reuse_missing": reuse_missing,
        })

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser, JSONParser])
    def parse_cn_docs(self, request):
        """国内送检表解析：上传 .xlsx，解析并查重（孕妇+疑父姓名），不创建数据。"""
        from .nippt_cn_xlsx_parser import parse_cn_xlsx_bytes, NipptCnParseError

        files = request.FILES.getlist("files")
        if not files:
            raise ValidationError("请上传至少一个文件（.xlsx）")

        cases, error_files = [], []
        for f in files:
            fname = f.name
            if not fname.lower().endswith(".xlsx"):
                error_files.append({"file": fname, "error": "仅支持 .xlsx 文件"})
                continue
            try:
                data = f.read()
                if len(data) > 20 * 1024 * 1024:
                    raise ValidationError("文件超过 20MB")
                parsed, row_errors = parse_cn_xlsx_bytes(data, fname)
                for r in parsed:
                    r["file"] = fname
                cases.extend(parsed)
                for e in row_errors:
                    error_files.append({"file": fname, "row_no": e["row_no"], "error": e["error"]})
            except NipptCnParseError as e:
                error_files.append({"file": fname, "error": str(e)})
            except Exception as e:
                error_files.append({"file": fname, "error": f"解析异常: {str(e)[:200]}"})

        # 查重：孕妇姓名 + 疑父姓名 组合（在已有 NIPPT Case 中查找）
        existing_info = []
        if cases:
            mnames = {c["mother_name"] for c in cases if c["mother_name"]}
            pairs = []
            if mnames:
                qs = CaseSample.objects.filter(
                    sample__patient_name__in=mnames,
                    role=CaseSample.Role.MOTHER,
                    case__case_number__startswith="NIPPT",
                ).select_related("case", "sample").prefetch_related("case__case_samples__sample")
                for cs in qs:
                    for fcs in cs.case.case_samples.all():
                        if fcs.role == CaseSample.Role.ALLEGED_FATHER:
                            pairs.append((cs.sample.patient_name, fcs.sample.patient_name, cs.case.case_number))
            for c in cases:
                hit = next((p for p in pairs if p[0] == c["mother_name"] and p[1] == c["father_name"]), None)
                if hit:
                    existing_info.append({"row_no": c["row_no"], "file": c.get("file", ""), "case_number": hit[2]})

        return Response({
            "cases": cases,
            "errors": error_files,
            "existing_info": existing_info,
            "case_count": len(cases),
        })

    @action(detail=False, methods=["post"])
    def batch_import_cn(self, request):
        """国内送检表批量导入：逐行创建 Case（孕妇+单疑父），查重（孕妇+疑父姓名）。"""
        from datetime import datetime as _dt

        serializer = NipptCnBatchImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        def parse_iso(d):
            if not d:
                return None
            try:
                return _dt.strptime(d.strip(), "%Y-%m-%d").date()
            except (ValueError, AttributeError):
                return None

        created, skipped, errors = [], [], []
        for item in serializer.validated_data["cases"]:
            mother = (item["mother_name"] or "").strip()
            father = (item["father_name"] or "").strip()
            if not mother and not father:
                skipped.append({"row_no": item.get("row_no"), "reason": "empty"})
                continue
            # 查重：孕妇+疑父 组合
            dup = None
            if mother:
                qs2 = CaseSample.objects.filter(
                    sample__patient_name=mother, role=CaseSample.Role.MOTHER,
                    case__case_number__startswith="NIPPT",
                ).select_related("case").prefetch_related("case__case_samples__sample")
                for cs in qs2:
                    for fcs in cs.case.case_samples.all():
                        if fcs.role == CaseSample.Role.ALLEGED_FATHER and fcs.sample.patient_name == father:
                            dup = cs.case.case_number
                            break
                    if dup:
                        break
            if dup:
                skipped.append({"row_no": item.get("row_no"), "reason": "exists", "case_number": dup})
                continue
            try:
                with transaction.atomic():
                    create_data = {
                        "mother_name": mother,
                        "father_names": [father] if father else [],
                        "father_sample_types": [[item["father_sample_type"] or "BLOOD"]] if father else [],
                        "sample_source": "国内",
                        "report_version": "国内",
                        "sales_person": item["sales_person"] or "",
                        "notes": item["notes"] or "",
                        "external_id": item["external_id"] or "",
                        "applicant": item["applicant"] or "",
                        "phone": item["phone"] or "",
                        "registration_type": "FIRST",
                    }
                    due = parse_iso(item["expected_completion"])
                    if due:
                        create_data["expected_completion"] = due
                    if item["gestational_age_weeks"] is not None:
                        create_data["gestational_age_weeks"] = item["gestational_age_weeks"]
                        create_data["gestational_age_days"] = item["gestational_age_days"] or 0
                    create_serializer = CaseCreateSerializer(data=create_data, context={"request": request})
                    create_serializer.is_valid(raise_exception=True)
                    case = create_serializer.save()
                    # 母样本采集日期 = 申请日期
                    cd = parse_iso(item["collection_date"])
                    if cd:
                        mother_cs = case.case_samples.filter(role=CaseSample.Role.MOTHER).select_related("sample").first()
                        if mother_cs:
                            mother_cs.sample.collection_date = cd
                            mother_cs.sample.save(update_fields=["collection_date", "updated_at"])
                    created.append({"row_no": item.get("row_no"), "case_number": case.case_number})
                    log_audit(request, "CREATE", case, changes={
                        "source": {"old": "", "new": "batch_import_cn"},
                        "row_no": {"old": "", "new": item.get("row_no")},
                    }, entity_type="case", entity_repr=str(case))
            except Exception as e:
                errors.append({"row_no": item.get("row_no"), "error": str(e)[:300]})

        return Response({
            "created": created,
            "skipped": skipped,
            "errors": errors,
            "created_count": len(created),
            "skipped_count": len(skipped),
            "error_count": len(errors),
        })

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser, JSONParser])
    def parse_vn_docs(self, request):
        """越南客户信息表解析：上传 .xlsx，解析并按 S/N 编号查重，不创建数据。"""
        from .nippt_vn_xlsx_parser import (
            parse_vn_xlsx_bytes, NipptVnParseError, repair_truncated_zip, missing_tail_bytes,
        )

        files = request.FILES.getlist("files")
        if not files:
            raise ValidationError("请上传至少一个文件（.xlsx）")

        cases, error_files = [], []
        for f in files:
            fname = f.name
            if not fname.lower().endswith((".xlsx", ".xlsm", ".xls")):
                error_files.append({"file": fname, "error": "仅支持 .xlsx 文件（当前文件扩展名不是 .xlsx/.xlsm/.xls）"})
                continue
            data = b""
            try:
                data = f.read()
                if len(data) > 20 * 1024 * 1024:
                    error_files.append({"file": fname, "error": "文件超过 20MB"})
                    continue
                # ── 内容体检：openpyxl 对 .xls / 空文件 / HTML 都只报同一句 BadZipFile（File is not a zip file），
                #    这里先按文件头把真实原因讲清楚，避免"看不到病因"。 ──
                magic = data[:4]
                if len(data) == 0:
                    error_files.append({
                        "file": fname,
                        "error": "文件内容为空（0 字节）：可能只是快捷方式/别名，或拖拽时没有真正读取到文件"})
                    continue
                if magic[:2] != b"PK":
                    if magic == b"\xd0\xcf\x11\xe0":
                        tip = ("这是 Excel 97-2003 格式（.xls）；越南导入只支持 .xlsx："
                               "请用 Excel/WPS 打开后「另存为 → Excel 工作簿 (*.xlsx)」再上传")
                    elif data[:200].lstrip()[:1] in (b"<", b"{", b"["):
                        tip = ("文件内容看着是网页/文本（不是 Excel）：请确认文件已完整下载"
                               "（微信、邮件里有时给出的是预览页而非原文件）")
                    else:
                        tip = ("文件头不是 PK（.xlsx 的 zip 标志）：文件可能损坏，或不是 Excel 文件")
                    error_files.append({
                        "file": fname,
                        "error": f"{tip}（大小 {len(data)} 字节，文件头 {magic.hex(' ')}）"})
                    continue
                # 尾部截断（微信下载/另存时结尾 0x00 被丢）→ 补 0x00 修复
                # 仅当 EOCD 缺 ≤4 字节且补完能通过 zip 完整性校验（testzip）才接受
                repaired, padded = repair_truncated_zip(data)
                repair_note = ""
                if padded:
                    data = repaired
                    repair_note = f"已修复尾部缺失的 {padded} 字节（数据未受影响）"
                parsed, row_errors = parse_vn_xlsx_bytes(data, fname)
                for r in parsed:
                    r["file"] = fname
                    if repair_note:
                        r["file_repaired"] = repair_note
                cases.extend(parsed)
                for e in row_errors:
                    error_files.append({"file": fname, "row_no": e["row_no"], "error": e["error"]})
            except NipptVnParseError as e:
                error_files.append({"file": fname, "error": str(e)})
            except Exception as e:
                miss = missing_tail_bytes(data)
                tail_hint = (f"；zip 结尾记录缺 {miss} 字节 → 文件被截断，请重新获取/另存该文件"
                             if miss else "")
                error_files.append({
                    "file": fname,
                    "error": f"解析异常: {str(e)[:200]}{tail_hint}（大小 {len(data)} 字节，文件头 {data[:4].hex(' ')}）"})

        # 查重：按 S/N 编号（落在母样本 Sample.external_id 上，Case 本身无此字段）
        from lims.apps.samples.models import Sample
        existing_info = []
        sns = [c.get("external_id") for c in cases if c.get("external_id")]
        if sns:
            hit = {}
            qs = (Sample.objects.filter(external_id__in=sns)
                  .select_related("case_sample__case"))
            for smp in qs:
                cs = getattr(smp, "case_sample", None)
                if cs and cs.case and str(cs.case.case_number).startswith("NIPPT"):
                    hit.setdefault(smp.external_id, cs.case.case_number)
            for c in cases:
                sn = c.get("external_id")
                if sn and sn in hit:
                    existing_info.append({"row_no": c["row_no"], "file": c.get("file", ""), "case_number": hit[sn]})

        return Response({
            "cases": cases,
            "errors": error_files,
            "existing_info": existing_info,
            "case_count": len(cases),
        })

    @action(detail=False, methods=["post"])
    def batch_import_vn(self, request):
        """越南客户信息表批量导入：逐行创建 Case（孕妇 + 单疑父，疑父可多样本），按 S/N 编号查重。"""
        from datetime import datetime as _dt

        serializer = NipptVnBatchImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        def parse_iso(d):
            if not d:
                return None
            try:
                return _dt.strptime(str(d).strip(), "%Y-%m-%d").date()
            except (ValueError, AttributeError):
                return None

        created, skipped, errors = [], [], []
        for item in serializer.validated_data["cases"]:
            mother = (item["mother_name"] or "").strip()
            father = (item["father_name"] or "").strip()
            sn = (item["external_id"] or "").strip()
            if not mother and not father:
                skipped.append({"row_no": item.get("row_no"), "reason": "empty"})
                continue
            # 查重：S/N 编号（与预览口径一致）
            dup = None
            if sn:
                from lims.apps.samples.models import Sample as _Smp
                dup_smp = (_Smp.objects
                           .filter(external_id=sn, case_sample__case__case_number__startswith="NIPPT")
                           .select_related("case_sample__case").first())
                if dup_smp:
                    dup = dup_smp.case_sample.case.case_number
            if dup:
                skipped.append({"row_no": item.get("row_no"), "reason": "exists", "case_number": dup})
                continue
            try:
                with transaction.atomic():
                    ftypes = [t for t in (item["father_sample_types"] or []) if t] or ["BLOOD"]
                    create_data = {
                        "mother_name": mother,
                        "father_names": [father] if father else [],
                        "father_sample_types": [ftypes] if father else [],
                        "sample_source": "越南",
                        "report_version": "英文",
                        "sales_person": item["sales_person"] or "",
                        "notes": item["notes"] or "",
                        "external_id": sn,
                        "applicant": item["applicant"] or "",
                        "registration_type": "FIRST",
                    }
                    due = parse_iso(item.get("expected_completion"))
                    if due:
                        create_data["expected_completion"] = due
                    if item["gestational_age_weeks"] is not None:
                        create_data["gestational_age_weeks"] = item["gestational_age_weeks"]
                        create_data["gestational_age_days"] = item["gestational_age_days"] or 0
                    create_serializer = CaseCreateSerializer(data=create_data, context={"request": request})
                    create_serializer.is_valid(raise_exception=True)
                    case = create_serializer.save()
                    # 采集日期：孕妇（E 列）、疑父（I 列）分别写入
                    mcd = parse_iso(item.get("mother_collection_date"))
                    if mcd:
                        mother_cs = case.case_samples.filter(role=CaseSample.Role.MOTHER).select_related("sample").first()
                        if mother_cs:
                            mother_cs.sample.collection_date = mcd
                            mother_cs.sample.save(update_fields=["collection_date", "updated_at"])
                    fcd = parse_iso(item.get("father_collection_date"))
                    if fcd:
                        for fcs in case.case_samples.filter(role=CaseSample.Role.ALLEGED_FATHER).select_related("sample"):
                            fcs.sample.collection_date = fcd
                            fcs.sample.save(update_fields=["collection_date", "updated_at"])
                    created.append({"row_no": item.get("row_no"), "case_number": case.case_number})
                    log_audit(request, "CREATE", case, changes={
                        "source": {"old": "", "new": "batch_import_vn"},
                        "row_no": {"old": "", "new": item.get("row_no")},
                        "external_id": {"old": "", "new": sn},
                    }, entity_type="case", entity_repr=str(case))
            except Exception as e:
                errors.append({"row_no": item.get("row_no"), "error": str(e)[:300]})

        return Response({
            "created": created,
            "skipped": skipped,
            "errors": errors,
            "created_count": len(created),
            "skipped_count": len(skipped),
            "error_count": len(errors),
        })

    @action(detail=False, methods=["get"])
    def latest_pt(self, request):
        """最新（数字最大）PT 编号 + 全部已用编号：供签收页手编 PT 参考，避免位数错/重复。"""
        import re as _re
        latest_pt, latest_num = "", 0
        existing = set()
        for pt in Case.objects.exclude(pt_number__isnull=True).exclude(pt_number="").values_list("pt_number", flat=True):
            m = _re.search(r"(\d+)", pt or "")
            if not m:
                continue
            n = int(m.group(1))
            existing.add(n)                      # 归一化（去前导零）：02260 与 2260 视为同号
            if n > latest_num:
                latest_num = n
                latest_pt = pt
        return Response({
            "latest_pt": latest_pt,
            "latest_number": latest_num,
            "next_number": latest_num + 1 if latest_num else None,
            "existing": sorted(existing),        # 供前端查重（只提醒不拦）
        })

    @action(detail=True, methods=["post"])
    def generate_token(self, request, pk=None):
        """Generate a public registration token for this case."""
        case = self.get_object()
        token = case.generate_token()
        case.save(update_fields=["registration_token", "registration_token_expires"])
        url = request.build_absolute_uri(f"/register/{token}/")
        return Response({"token": token, "url": url, "expires": case.registration_token_expires})

    @action(detail=True, methods=["post"])
    def confirm_receipt(self, request, pk=None):
        """Confirm receipt of a specific CaseSample."""
        case = self.get_object()
        sample_id = request.data.get("sample_id")
        condition = request.data.get("condition", "OK")

        cs = case.case_samples.filter(sample_id=sample_id).first()
        if not cs:
            raise NotFound("Sample not found in this case")

        # ── 强制校验：签收人 + PT 编号 + 图片（签收与拒收均要求）──
        received_by_name = (request.data.get("received_by_name") or "").strip()
        if not received_by_name:
            raise ValidationError("请先选择签收人")
        receipt_location = (request.data.get("receipt_location") or "").strip()
        if not receipt_location:
            raise ValidationError("请先选择签收地")
        if receipt_location not in ("XIAMEN", "HONGKONG"):
            raise ValidationError("签收地无效（仅支持 厦门/香港）")
        pt_number = (request.data.get("pt_number") or "").strip()
        if not pt_number and not case.pt_number:
            raise ValidationError("请先填写 PT 编号")
        has_photo = case.case_samples.exclude(receipt_photo__isnull=True).exclude(receipt_photo="").exists()
        if not has_photo:
            raise ValidationError("请先上传样本图片")

        # Accept receiving metadata
        actual_sample_type = request.data.get("actual_sample_type", "")
        preservation_method = request.data.get("preservation_method", "")

        # Save user-provided PT number to Case (before auto-assign fallback)
        if pt_number and not case.pt_number:
            case.pt_number = pt_number
            case.save(update_fields=["pt_number", "updated_at"])

        cs.confirm_receipt(request.user, condition=condition)
        # 生成样本级 test_sample_id（若缺失）：case.pt_number 手填/自动已存在时，
        # 原逻辑因 all_samples_received and not case.pt_number 条件永不进入，
        # 导致手填 PT 的样本 test_sample_id 永远为空。此处补生成。
        if case.pt_number and not cs.test_sample_id:
            # assign_supplement_test_id 内含 generate + 撞号 _R{n}：
            # 同一疑父多个样本（血痕/血液）签收时不会拿到同一个 PT 号
            case.assign_supplement_test_id(cs)
        # Save new receiving fields
        if received_by_name:
            cs.received_by_name = received_by_name
            cs.save(update_fields=["received_by_name"])
        if receipt_location:
            cs.receipt_location = receipt_location
            cs.save(update_fields=["receipt_location"])
        if actual_sample_type:
            cs.actual_sample_type = actual_sample_type
            cs.save(update_fields=["actual_sample_type"])
        if preservation_method:
            cs.preservation_method = preservation_method
            cs.save(update_fields=["preservation_method"])

        sample = cs.sample
        if condition == "OK":
            sample.status = "RECEIVED"
        else:
            sample.status = "REJECTED"
            sample.rejection_reason = condition
            sample.rejection_note = request.data.get("rejection_note", "")
        sample.receipt_date = timezone.now().date()
        sample.receipt_time = timezone.now().time()
        sample.save(update_fields=[
            "status", "rejection_reason", "rejection_note",
            "receipt_date", "receipt_time", "updated_at",
        ])

        # Clear prefetch cache to avoid staleness from get_queryset's prefetch_related
        if hasattr(case, '_prefetched_objects_cache'):
            case._prefetched_objects_cache.pop('case_samples', None)

        # Sync Case status from CaseSample states
        case.update_status()

        if case.all_samples_received and not case.pt_number:
            case.assign_pt_number()
            case.save(update_fields=["pt_number", "updated_at"])
            # 生成 test_sample_id（2026-11-09 改）：统一走 assign_supplement_test_id，
            # 它内含「撞号判定」——同一人不同类型样本沿用同一 PT（精斑+毛发），
            # 同类型再次出现才按重采 _R{n}。原来手写后缀会给两条样本同一个号且不带重采标记。
            for cs in case.case_samples.all():
                if not cs.test_sample_id:
                    case.assign_supplement_test_id(cs)

            # Auto-create Run with NIPPT workflow protocol
            from lims.apps.workflows.models import SampleRun, WorkflowStep, WorkflowProtocol, RunSample
            from datetime import date

            protocol = WorkflowProtocol.objects.filter(
                panel=case.panel, is_active=True
            ).order_by("-version").first()

            if protocol:
                today_str = date.today().strftime("%Y%m%d")
                prefix = f"RUN-{case.case_number}"
                last_run = (SampleRun.objects.filter(run_number__startswith=prefix)
                            .order_by("-run_number").values_list("run_number", flat=True).first())
                if last_run:
                    try:
                        seq = int(last_run.rsplit("-", 1)[1]) + 1
                    except (ValueError, IndexError):
                        seq = SampleRun.objects.filter(run_number__startswith=prefix).count() + 1
                else:
                    seq = 1
                run_number = f"{prefix}-{seq:04d}"

                run = SampleRun.objects.create(
                    run_number=run_number,
                    panel=case.panel,
                    protocol=protocol,
                    status="PLANNED",
                    site=case.site or request.user.site or Site.objects.first(),
                    operator=request.user,
                    notes=f"Auto-created for case {case.case_number}",
                )

                for cs in case.case_samples.select_related("sample").all():
                    rs = RunSample.objects.create(
                        run=run, sample=cs.sample, status="QUEUED"
                    )
                    for step_def in protocol.steps_definition:
                        WorkflowStep.objects.create(
                            run=run,
                            sample=cs.sample,
                            step_id=step_def.get("step_id", ""),
                            step_name=step_def.get("step_name", ""),
                            step_order=step_def.get("step_order", 0),
                            status="PENDING",
                        )

                # Activate first step
                first_step = WorkflowStep.objects.filter(
                    run=run, step_order=1
                ).first()
                if first_step:
                    first_step.status = "IN_PROGRESS"
                    first_step.started_at = timezone.now()
                    first_step.save(update_fields=["status", "started_at"])

        log_audit(request, "RECEIVE", cs, changes={
            "receipt_condition": {"old": "", "new": cs.receipt_condition or ""},
            "received_by_name": {"old": "", "new": cs.received_by_name or ""},
            "receipt_location": {"old": "", "new": cs.receipt_location or ""},
            "test_sample_id": {"old": "", "new": cs.test_sample_id or ""},
        }, entity_type="casesample", entity_repr="%s/%s" % (case.case_number, cs.sample_id))

        return Response(CaseSampleSerializer(cs).data)

    @staticmethod
    def _unique_supplement_sample_id(case, role, type_code):
        """补样样本编号：{case_number}-SUP-{M|F}-{类型码}，冲突自动加序号。"""
        prefix = f"{case.case_number}-SUP-{'M' if role == 'MOTHER' else 'F'}-{type_code}"
        sid = prefix
        i = 1
        while Sample.objects.filter(sample_id=sid).exists():
            i += 1
            sid = f"{prefix}-{i}"
        return sid

    @action(detail=True, methods=["post"], url_path="receipt-supplement")
    def receipt_supplement(self, request, pk=None):
        """签收时补录「实收比登记多出」的样本类型 → 按补样新建 CaseSample（**待签收**）。

        2026-10-30 用户要求：加号新增的补样不再提前签收，签收状态跟「加号所在行」一致
        （= 待签收），因为 PT 号/照片等内容还要在现场核对后统一修改；签收人/签收地在
        整批签收时按行选择，创建时不需要。
        · PT 号：案例已有 PT → 按补样规则立即生成（撞号 _R{n}）；没有 → 留空，签收时生成
        · 新样本 Sample.status=REGISTERED、CaseSample.received_at 为空 → 出现在待签收列表

        仅限疑父（ALLEGED_FATHER）；母亲样本走登记/补充样本入口。
        幂等：该人已存在的类型进 skipped，不重复建档。
        """
        case = self.get_object()
        src_id = (request.data.get("case_sample_id") or "").strip()
        types = request.data.get("sample_types") or []
        if isinstance(types, str):
            types = [types]
        types = list(dict.fromkeys(str(t).strip() for t in types if str(t or "").strip()))
        # 2026-10-30：补样不再直接签收 → 签收人/签收地不再必填（签收时按批次统一选）
        received_by_name = (request.data.get("received_by_name") or "").strip()
        receipt_location = (request.data.get("receipt_location") or "").strip()
        pt_number = (request.data.get("pt_number") or "").strip()
        # 2026-11-20：用途=备用样本（签收后挂起，原样本失败时才启用）
        is_backup = str(request.data.get("is_backup")).lower() in ("1", "true", "yes", "on")

        if not src_id:
            raise ValidationError("case_sample_id is required")
        if not types:
            raise ValidationError("请至少选择一个实收样本类型")
        invalid = [t for t in types if t not in CaseSample.SampleSource.values]
        if invalid:
            raise ValidationError("无效的样本类型：%s" % "、".join(invalid))
        src_cs = case.case_samples.filter(id=src_id).select_related("sample").first()
        if not src_cs:
            raise NotFound("CaseSample not found in this case")
        if src_cs.role != CaseSample.Role.ALLEGED_FATHER:
            raise ValidationError("仅疑父样本支持补录实收类型，母亲样本请在登记/补充样本入口处理")
        if src_cs.receipt_condition == "REJECTED" or src_cs.sample.status == "REJECTED":
            raise ValidationError("该样本已拒收，无法补录实收类型")

        # PT 编号：加号所在行（案例）已填 PT → 立刻按规则补号；没填 → 留空，签收时再生成
        if pt_number and not case.pt_number:
            case.pt_number = pt_number
            case.save(update_fields=["pt_number", "updated_at"])
        has_pt = bool((case.pt_number or "").strip())

        # 该人（同 role + 同姓名）已有的类型集合 → 只有「未登记」的类型才建档
        person_css = list(
            case.case_samples.filter(
                role=src_cs.role, sample__patient_name=src_cs.sample.patient_name
            ).select_related("sample")
        )
        existing = set()
        for cs_x in person_css:
            if (cs_x.sample_source or "").strip():
                existing.add(cs_x.sample_source.strip())
            if cs_x.effective_sample_type:
                existing.add(cs_x.effective_sample_type)
        # 2026-11-06（用户口径）：重采 —— 同一个人可以再采一次同类型样本（如指甲）。
        # 前端勾「重采」后带 allow_repeat=true：不再把已登记类型丢进 skipped，
        # 而是照常建档；PT 号由 assign_supplement_test_id 自动判撞号 → _R{n}。
        allow_repeat = str(request.data.get("allow_repeat")).lower() in ("1", "true", "yes", "on")
        # 备用样本天然是「同一个人 + 同一类型再来一管」，必须按重采口径建档（不跳过已登记类型），
        # 这样 PT 号才会走 assign_supplement_test_id 的撞号逻辑 → _R{n}
        if is_backup:
            allow_repeat = True
        if allow_repeat:
            extras = list(types)
            skipped = []
        else:
            extras = [t for t in types if t not in existing]
            skipped = [t for t in types if t in existing]

        created = []
        if extras:
            sample_type, _ = SampleType.objects.get_or_create(
                code="BLOOD", defaults={"name": "Peripheral Blood"}
            )
            now = timezone.now()
            with transaction.atomic():
                for t in extras:
                    sid = self._unique_supplement_sample_id(case, src_cs.role, t)
                    s = Sample.objects.create(
                        sample_id=sid,
                        sample_type=sample_type,
                        panel=case.panel,
                        patient_name=src_cs.sample.patient_name,
                        patient_sex=src_cs.sample.patient_sex,
                        patient_dob=src_cs.sample.patient_dob,
                        external_id=src_cs.sample.external_id,
                        fedex_no=src_cs.sample.fedex_no,
                        sample_source=case.origin_country(),
                        collection_date=now.date(),
                        # receipt_date/time 是 NOT NULL（登记口径就是到样登记时间），
                        # 真正的签收状态看 CaseSample.received_at
                        receipt_date=now.date(),
                        receipt_time=now.time(),
                        status="REGISTERED",          # 待签收：与加号所在行保持一致
                        site=case.site,
                        created_by=request.user,
                    )
                    new_cs = CaseSample.objects.create(
                        case=case,
                        sample=s,
                        role=src_cs.role,
                        sample_source=t,
                        actual_sample_type=t,
                        workflow_stage="REGISTERED",  # 待签收
                        receipt_condition="",
                        is_backup=is_backup,
                        collection_notes=("签收补录新增备用样本（待签收，暂不实验）" if is_backup
                                          else ("签收补录新增重采样本（待签收）" if allow_repeat
                                                else "签收补录新增补样（待签收）")),
                    )
                    if has_pt:
                        # 案例已有 PT → 按补样规则立即补号（撞号自动 _R{n}）；
                        # 同一次补登的多个类型共用同一个 PT 号（用户 2026-11-03）；
                        # 但「重采」必须各自算号，否则两条重采会拿到同一个 _R{n}
                        if created and not allow_repeat:
                            new_cs.test_sample_id = created[0].test_sample_id
                            new_cs.resample_of = created[0].resample_of
                            new_cs.resample_number = created[0].resample_number
                        else:
                            case.assign_supplement_test_id(new_cs, save=False)
                        new_cs.save(update_fields=["test_sample_id", "resample_of", "resample_number"])
                    created.append(new_cs)

                labels = "、".join(
                    (cs.get_sample_source_display() or cs.sample_source) for cs in created
                )
                case.notes = (case.notes + "\n" if case.notes else "") + \
                    ("[签收补登] 新增备用样本 %s（待签收，暂不实验）" % labels if is_backup
                     else f"[签收补登] 新增补样 {labels}（待签收）")
                case.save(update_fields=["notes", "updated_at"])
                case.update_status()

        for nc in created:
            log_audit(request, "CREATE", nc, changes={
                "sample_source": {"old": "", "new": nc.sample_source},
                "actual_sample_type": {"old": "", "new": nc.actual_sample_type or ""},
                "test_sample_id": {"old": "", "new": nc.test_sample_id or ""},
                "received_by_name": {"old": "", "new": nc.received_by_name or ""},
                "来源": {"old": "", "new": "签收补录（待签收）"},
            }, entity_type="casesample",
                entity_repr="%s/%s" % (case.case_number, nc.sample_id))

        return Response({
            "created": [{
                "cs_id": str(cs.id),
                "sample_id": cs.sample.sample_id,
                "sample_source": cs.sample_source,
                "sample_source_display": cs.get_sample_source_display() or cs.sample_source,
                "test_sample_id": cs.test_sample_id or "",
            } for cs in created],
            "skipped": skipped,
            "pending": True,      # 新增的是待签收样本，需随本批一起签收
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """Reject a specific CaseSample with reason."""
        case = self.get_object()
        sample_id = request.data.get("sample_id")
        rejection_reason = request.data.get("rejection_reason", "")
        rejection_note = request.data.get("rejection_note", "")

        if not rejection_reason:
            raise ValidationError("rejection_reason is required")

        cs = case.case_samples.filter(sample_id=sample_id).first()
        if not cs:
            raise NotFound("Sample not found in this case")

        cs.receipt_condition = rejection_reason
        cs.received_at = timezone.now()
        cs.received_by = request.user
        cs.save(update_fields=["receipt_condition", "received_at", "received_by", "updated_at"])

        sample = cs.sample
        sample.status = "REJECTED"
        sample.rejection_reason = rejection_reason
        sample.rejection_note = rejection_note
        sample.receipt_date = timezone.now().date()
        sample.receipt_time = timezone.now().time()
        sample.save(update_fields=[
            "status", "rejection_reason", "rejection_note",
            "receipt_date", "receipt_time", "updated_at",
        ])

        # Clear prefetch cache
        if hasattr(case, '_prefetched_objects_cache'):
            case._prefetched_objects_cache.pop('case_samples', None)

        # Sync Case status from CaseSample states
        case.update_status()

        log_audit(request, "REJECT", cs, changes={
            "rejection_reason": {"old": "", "new": rejection_reason},
            "rejection_note": {"old": "", "new": rejection_note},
            "status": {"old": "", "new": "REJECTED"},
        }, entity_type="casesample", entity_repr="%s/%s" % (case.case_number, cs.sample_id))

        return Response(CaseSampleSerializer(cs).data)

    @action(detail=True, methods=["post"])
    def supplement(self, request, pk=None):
        """补充样本：给已有 Case 添加新的 CaseSample (母亲或父亲补采)."""
        case = self.get_object()
        serializer = SupplementSerializer(data=request.data, context={"case": case, "request": request})
        serializer.is_valid(raise_exception=True)
        new_cs = serializer.save()
        # 2026-11-03（用户要求）：补样登记写审计（只记操作人 + 时间）
        log_audit(request, "SUPPLEMENT", case, {}, entity_type="case",
                  entity_repr=case.case_number)
        return Response(CaseSampleSerializer(new_cs).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="supplement-batch")
    def supplement_batch(self, request, pk=None):
        """批量补充样本（2026-12-01）：一次提交多个人（孕妇 + 多个疑父）。

        与 supplement 的区别：多次 append 在一个事务里，任一份失败整批回滚，
        不会出现「补了 2 个成功、第 3 个报错」的半截状态。
        """
        from django.db import transaction as _tx

        case = self.get_object()
        items = request.data.get("items")
        if not isinstance(items, list) or not items:
            raise ValidationError("items 不能为空（至少要有一份补样）")
        if len(items) > 20:
            raise ValidationError("一次最多补 20 份")
        if len([x for x in items if (x.get("role") or "") == "MOTHER"]) > 1:
            raise ValidationError("一次只能补 1 份孕妇样本（其余为疑父）")

        _LABELS = {"role": "补样对象", "patient_name": "姓名", "sample_types": "样本类型",
                   "arrival_date": "到样日期", "is_backup": "用途"}
        created = []
        with _tx.atomic():
            for idx, item in enumerate(items):
                ser = SupplementSerializer(data=item, context={"case": case, "request": request})
                if not ser.is_valid():
                    _MSG = {"This field may not be blank.": "不能为空",
                            "This field is required.": "必填",
                            "Not a valid choice.": "取值不合法"}
                    msgs = []
                    for f, errs in ser.errors.items():
                        _txt = "；".join(_MSG.get(str(e), str(e)) for e in errs)
                        msgs.append("%s：%s" % (_LABELS.get(f, f), _txt))
                    raise ValidationError("第 %d 份：%s" % (idx + 1, "，".join(msgs)))
                created.append(ser.save())
            try:
                log_audit(request, "SUPPLEMENT", case,
                          changes={"count": {"old": "", "new": str(len(created))},
                                   "samples": {"old": "", "new": "；".join(
                                       "%s %s" % (c.test_sample_id or c.sample_id,
                                                  (c.sample.patient_name or "")) for c in created)}},
                          entity_type="case", entity_repr=case.case_number)
            except Exception:          # noqa: BLE001
                pass

        return Response({"count": len(created),
                         "created": CaseSampleSerializer(created, many=True,
                                                         context={"request": request}).data},
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def redo(self, request, pk=None):
        """重做：创建新 CaseSample (T后缀) + 管道记录，进入目标模块 pending 列表."""
        from django.db.models import Max, F
        from django.db import transaction
        from lims.apps.samples.models import Sample
        
        case = self.get_object()
        original_cs_id = request.data.get("original_case_sample_id")
        target_stage = (request.data.get("target_stage") or "").strip()
        sample_source = request.data.get("sample_source", "BLOOD")
        use_cs_id = request.data.get("use_case_sample_id")
        
        if not original_cs_id:
            raise ValidationError("original_case_sample_id required")
        
        original_cs = case.case_samples.filter(id=original_cs_id).first()
        if not original_cs:
            raise NotFound("CaseSample not found")

        # 2026-12-08（用户口径）：重做起点按「原样本走到哪一步」自动推导，不再一律回前处理。
        # 已做过前处理（有 COMPLETED+PASS 的前处理记录）→ 直接回提取（提 DNA），
        # 否则才回前处理。调用方可显式传 target_stage 覆盖（例如需要重新分装）。
        if not target_stage:
            _did_pre = NipptPreProcessingSample.objects.filter(
                case_sample_ids__contains=[str(original_cs.id)],
                batch__status="COMPLETED", qc_status="PASS",
            ).exists()
            target_stage = "EXTRACTION" if _did_pre else "PRE_PROCESSING"

        # ── 方式二：用该男性的其他样本做 —— 激活目标样本进入前处理待做，原失败样本保持显示并失活 ──
        if use_cs_id:
            target_cs = case.case_samples.filter(id=use_cs_id).exclude(id=original_cs.id).first()
            if not target_cs:
                raise ValidationError("use_case_sample_id not found in this case")
            with transaction.atomic():
                target_cs.reactivated = True
                target_cs.workflow_stage = "PRE_PROCESSING"
                target_cs.save(update_fields=["reactivated", "workflow_stage", "updated_at"])
                if target_cs.sample and target_cs.sample.status == "PRE_PROCESSED":
                    target_cs.sample.status = "RECEIVED"
                    target_cs.sample.save(update_fields=["status", "updated_at"])
                original_cs.is_active = False
                original_cs.save(update_fields=["is_active"])
                WorkflowLog.objects.create(
                    case_sample=target_cs, stage="PRE_PROCESSING", action="REACTIVATE",
                    operator=request.user,
                    note=f"重做：由 {original_cs.test_sample_id or original_cs.sample_id} 激活进入前处理"
                )
                case.update_status()
            return Response(CaseSampleSerializer(target_cs).data, status=201)
        
        # 检查血液管数
        if sample_source in ("BLOOD", "DBS"):
            pp_sample = NipptPreProcessingSample.objects.filter(
                case_sample_ids__contains=[str(original_cs.id)]
            ).order_by("-created_at").first()
            if not pp_sample or pp_sample.aliquot_tubes <= 0:
                raise ValidationError("No remaining blood tubes available")
            before_tubes = pp_sample.aliquot_tubes
            pp_sample.aliquot_tubes = F("aliquot_tubes") - 1
            pp_sample.save(update_fields=["aliquot_tubes"])
            if pp_sample.role == "MOTHER":
                from .models import NipptPlasmaTubeLog
                NipptPlasmaTubeLog.objects.create(
                    case=case, case_sample=original_cs,
                    before_count=before_tubes, after_count=max(0, before_tubes - 1),
                    reason="重做使用", operator=request.user,
                )
        
        max_n = CaseSample.objects.filter(redo_of=original_cs).aggregate(m=Max("redo_count"))["m"]
        next_n = (max_n or 0) + 1

        # 2026-12-08：next_n 是按「本条父样本链」数的，同一案例里另一条样本链可能已占用了
        # -REDO-T1，直接 create 会撞 samples_barcode_key（实测 500）。这里按案例号查重递增。
        _seq = next_n
        while Sample.objects.filter(sample_id="%s-REDO-T%d" % (case.case_number, _seq)).exists():
            _seq += 1
        next_n = _seq

        with transaction.atomic():
            new_sample = Sample.objects.create(
                sample_id=f"{case.case_number}-REDO-T{next_n}",
                sample_type=original_cs.sample.sample_type,
                panel=case.panel, patient_name=original_cs.sample.patient_name,
                patient_sex=original_cs.sample.patient_sex,
                sample_source=(original_cs.sample.sample_source or case.origin_country()),
                status="RECEIVED", site=case.site,
                collection_date=timezone.now().date(),
                receipt_date=timezone.now().date(),
                receipt_time=timezone.now().time(),
                created_by=request.user,
            )
            new_cs = CaseSample.objects.create(
                case=case, sample=new_sample, role=original_cs.role,
                sample_source=sample_source,
                redo_of=original_cs, redo_count=next_n,
                workflow_stage=target_stage,
                # 重做沿用原样本的签收地，否则候选列表/批次里看不到 📍 标签
                receipt_location=original_cs.receipt_location,
            )
            # 2026-11-09：同一 PT 可能有多条（同一人不同类型样本），两个样本各自重做会得到
            # 同一个 _T1 → 这里递增到不撞号为止
            _tn = next_n
            _cand = case.generate_test_sample_id(
                new_cs, resample_num=original_cs.resample_number, redo_num=_tn)
            # 2026-12-07：_cand 可能为 None（案例无 PT / 撞号保护）——必须短路，
            # 否则 filter(test_sample_id=None) 退化成 IS NULL，会无限自增
            while _cand and CaseSample.objects.filter(case=case, test_sample_id=_cand).exclude(id=new_cs.id).exists():
                _tn += 1
                _cand = case.generate_test_sample_id(
                    new_cs, resample_num=original_cs.resample_number, redo_num=_tn)
                # 2026-12-08：PT 号被占用而递增时，条码同步递增，保持 PT_Tn 与 REDO-Tn 一致
                _sid = "%s-REDO-T%d" % (case.case_number, _tn)
                if not Sample.objects.filter(sample_id=_sid).exclude(id=new_sample.id).exists():
                    new_sample.sample_id = _sid
                    new_sample.save(update_fields=["sample_id"])
            new_cs.redo_count = _tn
            new_cs.test_sample_id = _cand
            new_cs.save(update_fields=["test_sample_id", "redo_count"])
            
            register_redo_samples(original_cs, target_stage, new_cs, request.user, sample_source)

            original_cs.is_active = False
            original_cs.save(update_fields=["is_active"])
            case.update_status()
            
            WorkflowLog.objects.create(
                case_sample=new_cs, stage=target_stage, action="REDO",
                operator=request.user,
                note=f"Redo #{next_n} from {original_cs.test_sample_id or 'unknown'}"
            )
        
        return Response(CaseSampleSerializer(new_cs).data, status=201)

    @action(detail=False, methods=["get"], url_path="source-options")
    def source_options(self, request):
        """来源筛选选项（2026-11-30）：直接取 Sample.sample_source 的实际值。

        原因：案例管理 / 样本签收的来源下拉是前端硬编码，登记时新填的来源筛不到
        （库里已有 31 种，固定列表漏了 10 种）。
        返回按样本数倒序：[{value, count}]，站点隔离与列表接口一致。
        """
        from django.db.models import Count, Q as _Q
        from lims.apps.samples.models import Sample

        qs = (Sample.objects
              .exclude(sample_source="").exclude(sample_source__isnull=True)
              .values("sample_source").annotate(count=Count("id"))
              .order_by("-count", "sample_source"))
        site_id = getattr(request.user, "site_id", None)
        if site_id:
            qs = qs.filter(_Q(site_id=site_id) | _Q(site_id__isnull=True))

        rows = []
        for r in qs:
            v = (r["sample_source"] or "").strip()
            if v:
                rows.append({"value": v, "count": r["count"]})
        return Response({"results": rows, "total": len(rows)})

    @action(detail=True, methods=["get"])
    def audit_logs(self, request, pk=None):
        """案例的审计日志：case 级 + 其所有样本(casesample)级合并，最新在上。"""
        from django.db.models import Q
        from lims.apps.audit.models import AuditLog

        case = self.get_object()
        cs_ids = [cs.id for cs in case.case_samples.all()]

        ACTION_DISPLAY = {
            "CREATE": "登记建档", "RECEIVE": "签收", "REJECT": "拒收",
            "UPDATE": "修改", "DELETE": "删除", "IMPORT": "批量导入",
            "RESAMPLE": "重采登记", "SUPPLEMENT": "补样登记",
            "NO_REPORT": "不出报告", "RESTORE_REPORT": "撤销不出报告",
        }

        qs = AuditLog.objects.filter(
            Q(entity_type="case", entity_id=case.id)
            | Q(entity_type__in=["casesample", "case_sample"], entity_id__in=cs_ids)
        )
        # 站点隔离（与 AuditLogViewSet 一致）
        if getattr(request.user, "site_id", None):
            qs = qs.filter(Q(site_id=request.user.site_id) | Q(site_id__isnull=True))

        out = []
        for a in qs.order_by("-timestamp", "-id")[:500]:
            label = ACTION_DISPLAY.get(a.action, a.action)
            # 批量导入的 CREATE 更准确地标为「批量导入」
            src = (a.changes or {}).get("source", {})
            src_val = src.get("new") if isinstance(src, dict) else None
            if a.action == "CREATE" and src_val in ("batch_import_nippt", "batch_import_cn"):
                label = "批量导入"

            changes = []
            for field, delta in (a.changes or {}).items():
                if field in ("source", "seq", "row_no"):
                    continue
                if isinstance(delta, dict):
                    old, new = delta.get("old"), delta.get("new")
                else:
                    old, new = None, delta
                changes.append({
                    "field": field,
                    "old": "" if old is None else str(old),
                    "new": "" if new is None else str(new),
                })

            out.append({
                "id": a.id,
                "action": a.action,
                "action_display": label,
                "timestamp": a.timestamp,
                "user": a.user_email or "",
                "user_role": a.user_role or "",
                "entity_type": a.entity_type,
                "entity_repr": a.entity_repr or "",
                "entity_id": str(a.entity_id),
                "changes": changes,
                "row_hash": a.row_hash,
                "previous_hash": a.previous_hash,
            })
        return Response({"count": len(out), "results": out})

    @action(detail=True, methods=["get"])
    def sample_history(self, request, pk=None):
        """返回 Case 下每个 CaseSample 的实验历史."""
        from collections import defaultdict
        from .models import WorkflowLog
        from lims.core.timefmt import bj
        case = self.get_object()
        logs = WorkflowLog.objects.filter(
            case_sample__case=case
        ).select_related("case_sample").order_by("created_at")
        
        history = {}
        # 1. Prep：签收记录作为第一条 stage
        for cs in case.case_samples.all():
            if cs.received_at is None:
                continue
            cs_id = str(cs.id)
            history[cs_id] = {
                "test_sample_id": cs.test_sample_id or "",
                "stages": [{
                    "stage": "RECEIVED", "action": cs.receipt_condition or "签收",
                    "timestamp": bj(cs.received_at), "batch_number": "",
                    "pt_number": cs.test_sample_id or cs.case.pt_number or "",
                    "receipt_photo_url": cs.receipt_photo.url if cs.receipt_photo else "",
                    "received_by": cs.received_by_name or (cs.received_by.username if cs.received_by else ""),
                    "condition": cs.receipt_condition or "OK",
                    "receipt_note": cs.receipt_note or "",
                    "receipt_location": cs.get_receipt_location_display() if cs.receipt_location else "",
                }]
            }

        # 2. 追加 WorkflowLog 条目（同 阶段+动作+批次 合并，保留最后一次）
        merged = {}          # (cs_id, stage, action, batch_number) -> [第一/最后时间戳, 次数]
        for log in logs:
            cs_id = str(log.case_sample_id)
            if cs_id not in history:
                history[cs_id] = {"test_sample_id": log.case_sample.test_sample_id or "", "stages": []}
            bn = (log.batch_number or "").strip()
            key = (cs_id, log.stage, log.action, bn)
            if key in merged:
                rec = merged[key]
                rec["count"] += 1
                rec["last_ts"] = bj(log.created_at)
            else:
                extra = self._stage_extras(log)
                rec = {
                    "count": 1,
                    "first_ts": bj(log.created_at),
                    "last_ts": bj(log.created_at),
                    "entry": {
                        "stage": log.stage, "action": log.action,
                        "batch_number": bn,
                        "timestamp": bj(log.created_at),
                        **extra,
                    },
                }
                merged[key] = rec
                history[cs_id]["stages"].append(rec)

        # 3. 收尾：把内部记录展开成响应结构（含重复次数、首次时间、孤儿批次标注）
        for cs_id, h in history.items():
            stages = []
            for rec in h["stages"]:
                if "entry" not in rec:
                    # 签收记录等直接构造的条目：补默认字段后原样保留
                    rec.setdefault("repeat_count", 1)
                    rec.setdefault("first_timestamp", rec.get("timestamp", ""))
                    rec.setdefault("batch_deleted", False)
                    stages.append(rec)
                    continue
                e = rec["entry"]
                e["repeat_count"] = rec["count"]
                e["first_timestamp"] = rec["first_ts"]
                # 孤儿批次：日志引用的批次已不存在（批次被删除，未清理日志）
                if e.get("batch_number"):
                    e["batch_deleted"] = self._batch_missing(e["stage"], e["batch_number"])
                else:
                    e["batch_deleted"] = False
                stages.append(e)
            h["stages"] = stages
        return Response(history)

    def _batch_missing(self, stage, batch_number):
        """该 stage 下的 batch_number 是否已不存在（批次被删除）。"""
        from .models import (NipptPreProcessingBatch, NipptExtractionBatch,
                             NipptLibraryBatch, NipptPoolingBatch,
                             NipptHybSeqBatch, NipptBioinfoBatch)
        MAP = {
            "PRE_PROCESSING": NipptPreProcessingBatch,
            "EXTRACTION": NipptExtractionBatch,
            "LIBRARY_PREP": NipptLibraryBatch,
            "POOLING": NipptPoolingBatch,
            "HYB_SEQ": NipptHybSeqBatch,
            "BIOINFO": NipptBioinfoBatch,
        }
        M = MAP.get(stage)
        if M is None:
            return False
        try:
            return not M.objects.filter(batch_number=batch_number).exists()
        except Exception:
            return False

    def _stage_extras(self, log):
        """各步骤的质控结果/备注/实验人/审核人/照片（前处理/提取/文库按样本取，混样步骤批次级）"""
        from .models import (NipptPreProcessingBatch, NipptExtractionBatch,
                             NipptLibraryBatch, NipptPoolingBatch,
                             NipptHybSeqBatch, NipptBioinfoBatch)
        out = {"qc_status": "", "qc_note": "", "operator": "", "reviewer": "", "photos": []}
        cs = log.case_sample
        is_mother = bool(cs and cs.role == "MOTHER")
        bn = (log.batch_number or "").strip()
        if not bn:
            return out
        csid = str(cs.id) if cs else ""

        def _find_sp(batch):
            for x in batch.samples.all():
                ids = x.case_sample_ids or []
                if csid and csid in [str(i) for i in ids]:
                    return x
            return None

        try:
            if log.stage == "PRE_PROCESSING":
                b = NipptPreProcessingBatch.objects.filter(batch_number=bn).first()
                if b:
                    pd = b.processing_data or {}
                    sp = _find_sp(b)
                    if sp:
                        out["qc_status"] = sp.qc_status or ""
                        out["qc_note"] = sp.qc_note or ""
                    out["operator"] = ((pd.get("operator_female") if is_mother else pd.get("operator_male")) or b.operator_name or "")
                    out["reviewer"] = ((pd.get("reviewer_female") if is_mother else pd.get("reviewer_male")) or b.reviewer or "")
                    out["photos"] = list((pd.get("photos_female") if is_mother else pd.get("photos_male")) or pd.get("photos") or [])
            elif log.stage == "EXTRACTION":
                b = NipptExtractionBatch.objects.filter(batch_number=bn).first()
                if b:
                    ed = b.extraction_data or {}
                    sp = _find_sp(b)
                    if sp:
                        out["qc_status"] = sp.qc_status or ""
                        out["qc_note"] = sp.qc_note or ""
                    out["operator"] = ((ed.get("operator_female") if is_mother else ed.get("operator_male")) or b.operator_name or "")
                    out["reviewer"] = ((ed.get("reviewer_female") if is_mother else ed.get("reviewer_male")) or b.reviewer or "")
                    out["photos"] = list((ed.get("photos_female") if is_mother else ed.get("photos_male")) or ed.get("photos") or [])
            elif log.stage == "LIBRARY_PREP":
                b = NipptLibraryBatch.objects.filter(batch_number=bn).first()
                if b:
                    ld = b.library_data or {}
                    sp = _find_sp(b)
                    if sp:
                        out["qc_status"] = sp.qc_status or ""
                        out["qc_note"] = sp.qc_note or ""
                    out["operator"] = ((ld.get("operator_female") if is_mother else ld.get("operator_male")) or b.operator_name or "")
                    out["reviewer"] = ((ld.get("reviewer_female") if is_mother else ld.get("reviewer_male")) or b.reviewer or "")
                    out["photos"] = list((ld.get("photos_female") if is_mother else ld.get("photos_male")) or ld.get("photos") or [])
            else:
                # 混样/下游步骤：批次级实验人/审核人
                for M in (NipptPoolingBatch, NipptHybSeqBatch, NipptBioinfoBatch):
                    b = M.objects.filter(batch_number=bn).first()
                    if b:
                        out["operator"] = getattr(b, "operator_name", "") or ""
                        out["reviewer"] = getattr(b, "reviewer", "") or ""
                        break
        except Exception:
            pass
        return out

    @action(detail=True, methods=["post"], url_path="release-backup")
    def release_backup(self, request, pk=None):
        """启用备用样本：签收后挂起的备用样本 → 进入前处理待处理列表。

        用户口径（2026-11-20）：
        · 原样本一律不动（不删除、不作废 is_active、不改阶段）——原样本通常已 fail，
          但可能还要重做复核；
        · 原样本即使已出结果也允许启用，按「重做」口径处理（备用样本自己走一遍流程）；
        · 同一人（同案例 + 同角色 + 同姓名）同一时刻只允许启用一份备用。
        """
        case = self.get_object()
        cs_id = (request.data.get("case_sample_id") or request.data.get("cs_id") or "").strip()
        cs = case.case_samples.filter(id=cs_id).select_related("sample").first() if cs_id else None
        if not cs:
            raise NotFound("CaseSample not found")
        if not cs.is_backup:
            raise ValidationError("该样本不是备用样本")
        if cs.backup_released:
            raise ValidationError("该备用样本已启用，无需重复操作")
        if cs.sample.status != "RECEIVED":
            raise ValidationError("备用样本尚未签收，请先在「样本签收」页签收后再启用")

        pname = (cs.sample.patient_name or "").strip()
        released_others = [
            x for x in case.case_samples.filter(role=cs.role, is_backup=True, backup_released=True)
            .exclude(id=cs.id).select_related("sample")
            if (x.sample.patient_name or "").strip() == pname
        ]
        if released_others:
            raise ValidationError(
                "该人已有备用样本 %s 处于启用状态，请先完成/取消它再启用这一份"
                % (released_others[0].test_sample_id or released_others[0].sample.sample_id))

        with transaction.atomic():
            cs.backup_released = True
            cs.backup_released_at = timezone.now()
            cs.reactivated = True                 # 与「重做/用该男性其他样本做」同一口径
            cs.workflow_stage = "PRE_PROCESSING"
            cs.save(update_fields=["backup_released", "backup_released_at",
                                   "reactivated", "workflow_stage", "updated_at"])
            WorkflowLog.objects.create(
                case_sample=cs, stage="PRE_PROCESSING", action="REACTIVATE",
                operator=request.user,
                note="启用备用样本 → 进入前处理待处理（原样本未改动）")
            case.notes = ((case.notes or "") + "\n" if case.notes else "") + \
                "[启用备用] %s 进入前处理（原样本保持不动）" % (cs.test_sample_id or cs.sample.sample_id)
            case.save(update_fields=["notes", "updated_at"])
            # ⚠️ get_object() 预取了 case_samples，不清缓存 computed_status 会读到旧阶段
            #    （实测：启用后案例状态仍停在 COMPLETED）
            if hasattr(case, "_prefetched_objects_cache"):
                case._prefetched_objects_cache.pop("case_samples", None)
            case.update_status()

        log_audit(request, "UPDATE", cs, changes={
            "backup_released": {"old": False, "new": True},
            "workflow_stage": {"old": "RECEIVED", "new": "PRE_PROCESSING"},
            "reason": {"old": "", "new": "启用备用样本（原样本不动）"},
        }, entity_type="casesample",
            entity_repr="%s/%s" % (case.case_number, cs.sample_id))
        return Response(CaseSampleSerializer(cs).data)

    @action(detail=True, methods=["post"])
    def resample(self, request, pk=None):
        """Create a resample for a rejected CaseSample."""
        from django.db.models import Max, Q

        case = self.get_object()
        case_sample_id = request.data.get("case_sample_id")
        patient_name = request.data.get("patient_name", "").strip()
        sample_source = request.data.get("sample_source", "BLOOD")
        notes = (request.data.get("notes", "") or "").strip()
        ga_weeks = request.data.get("gestational_age_weeks")
        ga_days = request.data.get("gestational_age_days")

        # 兼容多类型：sample_source 可能是列表（重采换类型，如血液→口拭子）
        if isinstance(sample_source, list):
            sample_source = sample_source[0] if sample_source else "BLOOD"

        if not case_sample_id:
            raise ValidationError("case_sample_id is required")

        original_cs = case.case_samples.filter(id=case_sample_id).first()
        if not original_cs:
            raise NotFound("CaseSample not found in this case")

        # Determine next resample number — Case 级全局唯一
        # （sample_id 为 {case_number}-RESAMPLE-{n}，不同原样本的重采也必须全局递增，否则撞唯一键）
        max_existing = case.case_samples.filter(
            resample_number__isnull=False
        ).aggregate(m=Max("resample_number"))["m"]
        next_num = (max_existing or 0) + 1

        if not patient_name:
            patient_name = (original_cs.sample.patient_name or "") if original_cs.sample else ""

        # 孕妇重采：孕周更新 Case（旧值轨迹记入备注，便于统计重采时孕周）
        ga_note = ""
        if original_cs.role == "MOTHER" and ga_weeks is not None:
            old_ga = f"{case.gestational_age_weeks or 0}周{case.gestational_age_days or 0}天"
            new_ga = f"{ga_weeks}周{ga_days or 0}天"
            if old_ga != new_ga:
                ga_note = f"[重采] 孕周 {old_ga} → {new_ga}"
                case.gestational_age_weeks = ga_weeks
                case.gestational_age_days = ga_days or 0
                case.save(update_fields=["gestational_age_weeks", "gestational_age_days"])

        final_notes = " | ".join(x for x in [notes, ga_note] if x)

        with transaction.atomic():
            sample_type = original_cs.sample.sample_type
            new_sample = Sample.objects.create(
                sample_id=f"{case.case_number}-RESAMPLE-{next_num}",
                sample_type=sample_type,
                panel=case.panel,
                patient_name=patient_name,
                patient_sex=original_cs.sample.patient_sex,
                sample_source=(original_cs.sample.sample_source or case.origin_country()),
                status="REGISTERED",
                site=case.site,
                collection_date=timezone.now().date(),
                receipt_date=timezone.now().date(),
                receipt_time=timezone.now().time(),
            )

            arrival_date = request.data.get("arrival_date")
            new_cs = CaseSample.objects.create(
                case=case,
                sample=new_sample,
                role=original_cs.role,
                sample_source=sample_source.upper(),
                ethnicity=original_cs.ethnicity,
                resample_of=original_cs,
                resample_number=next_num,
                arrival_date=arrival_date,
                collection_notes=final_notes,
            )
            new_cs.test_sample_id = case.generate_test_sample_id(new_cs, resample_num=next_num)
            new_cs.save(update_fields=["test_sample_id"])
            # 备注同步案例级 Case.notes（签收页"登记备注"列与案例管理共用）
            if final_notes:
                case.notes = (case.notes + "\n" if case.notes else "") + f"[重采] {final_notes}"
                case.save(update_fields=["notes", "updated_at"])

        case.update_status()
        # 2026-11-03（用户要求）：重采登记写审计 —— 只记录「谁、什么时候」，
        # 编号/原因实验记录里已有，不重复写
        log_audit(request, "RESAMPLE", case, {}, entity_type="case",
                  entity_repr=case.case_number)
        return Response(CaseSampleSerializer(new_cs).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="upload-receipt-photo")
    def upload_receipt_photo(self, request, pk=None):
        """Upload receipt photo for a CaseSample."""
        case = self.get_object()
        case_sample_id = request.data.get("case_sample_id")
        photo = request.FILES.get("photo")
        if not case_sample_id or not photo:
            logger.warning("[receipt-photo] 缺参数 case=%s case_sample_id=%r photo=%r",
                           getattr(case, "case_number", pk), case_sample_id, bool(photo))
            raise ValidationError("case_sample_id and photo are required")
        cs = case.case_samples.filter(id=case_sample_id).first()
        if not cs:
            raise NotFound("CaseSample not found in this case")
        # 体积上限：前端已压缩（长边 1920 / JPEG 0.85，通常 <1MB），超过 40MB 基本是原图/异常文件
        if photo.size > 40 * 1024 * 1024:
            logger.warning("[receipt-photo] 文件过大 case=%s cs=%s size=%.1fMB",
                           case.case_number, case_sample_id, photo.size / 1048576.0)
            return Response({"detail": "图片超过 40MB，请压缩后再上传"}, status=400)
        logger.info("[receipt-photo] case=%s cs=%s name=%s size=%.2fMB type=%s",
                    case.case_number, case_sample_id, photo.name,
                    photo.size / 1048576.0, photo.content_type)
        try:
            cs.receipt_photo = photo
            cs.save(update_fields=["receipt_photo", "updated_at"])
        except Exception:
            logger.exception("[receipt-photo] 保存失败 case=%s cs=%s", case.case_number, case_sample_id)
            return Response({"detail": "照片保存失败，请重试或换一张图"}, status=500)
        return Response({
            "id": str(cs.id),
            "receipt_photo_url": request.build_absolute_uri(cs.receipt_photo.url) if cs.receipt_photo else None,
        })

    @action(detail=True, methods=["post"])
    def add_sample(self, request, pk=None):

        """Directly add a sample to a case (internal use)."""
        case = self.get_object()
        role = request.data.get("role", "ALLEGED_FATHER")
        patient_name = request.data.get("patient_name", "").strip()
        sample_source = request.data.get("sample_source", "BLOOD")
        ethnicity = request.data.get("ethnicity", "").strip()
        collection_date = request.data.get("collection_date") or timezone.now().date()
        custom_sample_id = request.data.get("sample_id", "").strip()

        if not patient_name:
            raise ValidationError("patient_name is required")

        # Validate role
        if role not in ("MOTHER", "ALLEGED_FATHER"):
            raise ValidationError("role must be MOTHER or ALLEGED_FATHER")

        with transaction.atomic():
            # Create Sample
            from lims.apps.samples.models import Sample, SampleType
            from lims.apps.organizations.models import Site
            sample_type = SampleType.objects.filter(is_active=True).first()
            if not sample_type:
                sample_type = SampleType.objects.create(
                    code="BLOOD", name="Peripheral Blood",
                    collection_tube="Streck Cell-Free DNA BCT"
                )
            sample = Sample.objects.create(
                sample_id=custom_sample_id or f"SMP-{timezone.now().strftime('%Y%m%d%H%M%S')}-{pk[:8]}",
                sample_type=sample_type,
                panel=case.panel,
                patient_name=patient_name,
                collection_date=collection_date,
                receipt_date=timezone.now().date(),
                receipt_time=timezone.now().time(),
                status="RECEIVED",
            )
            # Create CaseSample
            cs = case.case_samples.create(
                sample=sample,
                role=role,
                sample_source=sample_source.upper(),
                ethnicity=ethnicity,
                received_at=None,  # Not yet received
            )

        from .serializers import CaseSampleSerializer
        return Response(CaseSampleSerializer(cs).data, status=status.HTTP_201_CREATED)


    @action(detail=True, methods=["post"], url_path="delete_sample")
    def delete_sample(self, request, pk=None):
        """删除误登记的样本（2026-12-02 重写）。

        用户口径：**签收后不能删除** —— 签收已有实物、照片、签收人，删了无法追溯。
        允许条件（全部满足）：
          · Sample.status == REGISTERED 且 workflow_stage ∈ (REGISTERED, "")
          · 没有下游重采样本
          · 任何表都没有指向它的数据（前处理/提取/建库/Pooling/测序/生信/流水/文件）
        兼容参数：case_sample_id（新） / sample_id（旧，Sample UUID 或 CaseSample UUID）
        删除前写 JSON 备份 + 审计 DELETE，删后重算案例状态。
        """
        import json as _json
        import os as _os

        from django.apps import apps as _apps
        from lims.apps.audit.utils import log_audit

        case = self.get_object()
        key = request.data.get("case_sample_id") or request.data.get("sample_id")
        if not key:
            raise ValidationError("case_sample_id（或 sample_id）必填")

        cs = case.case_samples.select_related("sample").filter(id=key).first()
        if not cs:
            cs = case.case_samples.select_related("sample").filter(sample_id=key).first()
        if not cs:
            raise NotFound("Sample not found in this case")

        smp = cs.sample
        tid = cs.test_sample_id or smp.sample_id
        stage = cs.workflow_stage or "REGISTERED"

        # ① 签收后不可删
        if smp.status != "REGISTERED" or stage not in ("REGISTERED", ""):
            _st = dict(Sample._meta.get_field("status").choices).get(smp.status, smp.status)
            raise ValidationError(
                "样本 %s 已进入流程（%s），不能删除；如需作废请在对应模块处理" % (tid, _st)
            )

        # ② 有下游重采 → 先删下游
        child = CaseSample.objects.filter(resample_of=cs).exclude(id=cs.id).first()
        if child:
            raise ValidationError("样本 %s 已有重采样本 %s，请先删除重采样本"
                                  % (tid, child.test_sample_id or child.sample_id))

        # ③ 任何下游数据 → 拒绝
        hits = []
        for model in _apps.get_models():
            if model is CaseSample:
                continue
            for f in model._meta.get_fields():
                if not getattr(f, "is_relation", False) or not getattr(f, "many_to_one", False):
                    continue
                try:
                    tgt = f.remote_field.model
                    if tgt is CaseSample:
                        n = model.objects.filter(**{f.name: cs}).count()
                    elif tgt is Sample:
                        n = model.objects.filter(**{f.name: smp}).count()
                    else:
                        continue
                except Exception:            # noqa: BLE001
                    continue
                if n:
                    hits.append("%s(%d)" % (model._meta.verbose_name, n))
        if hits:
            raise ValidationError("样本 %s 已有下游数据（%s），不能删除"
                                  % (tid, "、".join(hits[:5])))

        # ④ 备份（失败即中止，宁可删不掉也不丢证据）
        snap = {
            "case": case.case_number, "case_status_before": case.status,
            "case_sample": {"id": str(cs.id), "test_sample_id": cs.test_sample_id,
                            "role": cs.role, "sample_source": cs.sample_source,
                            "workflow_stage": cs.workflow_stage,
                            "is_active": cs.is_active, "is_backup": cs.is_backup,
                            "resample_of": str(cs.resample_of_id) if cs.resample_of_id else None,
                            "resample_number": cs.resample_number,
                            "collection_notes": cs.collection_notes,
                            "created_at": cs.created_at.isoformat()},
            "sample": {"id": str(smp.id), "sample_id": smp.sample_id, "status": smp.status,
                       "sample_type": getattr(smp.sample_type, "code", None) or str(smp.sample_type or ""),
                       "sample_source": smp.sample_source,
                       "patient_name": getattr(smp, "patient_name", ""),
                       "created_at": smp.created_at.isoformat()},
            "deleted_by": getattr(request.user, "username", ""),
        }
        try:
            _dir = "/app/backups/sample_delete"
            _os.makedirs(_dir, exist_ok=True)
            _path = "%s/%s_%s_%s.json" % (
                _dir, case.case_number, str(tid or "sample").replace("/", "_"),
                timezone.now().strftime("%Y%m%d_%H%M%S"))
            with open(_path, "w", encoding="utf-8") as fh:
                _json.dump(snap, fh, ensure_ascii=False, indent=2)
        except Exception as exc:             # noqa: BLE001
            raise ValidationError("备份失败，已中止删除：%s" % exc)

        # ⑤ 审计 + 删除 + 重算状态
        with transaction.atomic():
            try:
                log_audit(request, "DELETE", cs, changes={
                    "test_sample_id": {"old": tid, "new": None},
                    "reason": {"old": "", "new": "案例管理删除未签收样本"},
                }, entity_type="case_sample",
                    entity_repr="%s/%s" % (case.case_number, tid))
            except Exception:                # noqa: BLE001
                pass
            smp.delete()
            case.refresh_from_db()
            case.update_status()

        case.refresh_from_db()
        remaining = case.case_samples.count()
        return Response({
            "ok": True,
            "message": "样本 %s 已删除" % tid,
            "deleted": tid,
            "backup": _path,
            "remaining_samples": remaining,
            "case_status": case.status,
        })

    @action(detail=True, methods=["post"])
    def delete_case(self, request, pk=None):
        """Delete an entire case and all associated samples. Any status allowed for testing cleanup."""
        case = self.get_object()

        with transaction.atomic():
            # Soft-delete all associated Samples
            for cs in case.case_samples.select_related("sample").all():
                cs.sample.is_deleted = True
                cs.sample.save(update_fields=["is_deleted", "updated_at"])

            # Delete CaseSamples (CASCADE from case will handle this, but explicit is safer)
            case.case_samples.all().delete()

            # Delete the case itself
            case.delete()

        return Response({
            "message": f"Case {case.case_number} and all associated samples deleted",
        })

    @action(detail=False, methods=["get"])
    def dashboard(self, request):
        qs = self.get_queryset()
        status_counts = {}
        for s in Case.Status.values:
            status_counts[s.lower()] = qs.filter(status=s).count()
        urgent = qs.filter(is_urgent=True).count()
        now = timezone.now().date()
        near_deadline = qs.filter(
            expected_completion__lte=now + timezone.timedelta(days=2),
            status__in=["PRE_PROCESSING","EXTRACTION","LIBRARY_PREP","POOLING","HYB_SEQ","BIOINFO","REPORT_DRAFT","RECEIVED"],
        ).count()
        incomplete_cases = 0
        for case in qs.filter(status="RECEIVED"):
            mother = case.mother_sample
            if mother and mother.received_at:
                fathers = case.father_samples
                if fathers.filter(received_at=None).exists():
                    incomplete_cases += 1
        today_expected = qs.filter(status=Case.Status.REGISTERED).count()
        # Module-based stage counts from CaseSample workflow_stage
        all_css = CaseSample.objects.all()
        stage_counts = {
            "registered": all_css.filter(workflow_stage="REGISTERED").count(),
            "received": all_css.filter(workflow_stage="RECEIVED").count(),
            "rejected": all_css.filter(sample__status="REJECTED").count(),
            "pre_processing": all_css.filter(workflow_stage="PRE_PROCESSING").count(),
            "extraction": all_css.filter(workflow_stage="EXTRACTION").count(),
            "library_prep": all_css.filter(workflow_stage="LIBRARY_PREP").count(),
            "pooling": all_css.filter(workflow_stage="POOLING").count(),
            "hyb_seq": all_css.filter(workflow_stage="HYB_SEQ").count(),
            "bioinfo": all_css.filter(workflow_stage="BIOINFO").count(),
            "report_draft": all_css.filter(workflow_stage="REPORT_DRAFT").count(),
            "completed": all_css.filter(workflow_stage="COMPLETED").count(),
            "failed": all_css.filter(workflow_stage__endswith="_FAILED").count(),
        }
        # Stage detail: top 20 samples per stage
        stage_detail = {}
        for stage in ["REGISTERED","RECEIVED","PRE_PROCESSING","EXTRACTION",
                       "LIBRARY_PREP","POOLING","HYB_SEQ","BIOINFO","REPORT_DRAFT","COMPLETED"]:
            css = all_css.filter(workflow_stage=stage, is_active=True).select_related("case","sample")[:100]
            stage_detail[stage] = [{
                "case_id": str(cs.case_id), "case_number": cs.case.case_number,
                "pt_number": cs.case.pt_number or "", "patient_name": cs.sample.patient_name or "",
                "sample_source": cs.sample_source, "test_sample_id": cs.test_sample_id or "",
                "updated_at": str(cs.updated_at),
            } for cs in css]
        # Rejected
        rj = all_css.filter(sample__status="REJECTED").select_related("case","sample")[:100]
        stage_detail["REJECTED"] = [{
            "case_id": str(cs.case_id), "case_number": cs.case.case_number,
            "patient_name": cs.sample.patient_name or "", "sample_source": cs.sample_source,
            "test_sample_id": cs.test_sample_id or "", "updated_at": str(cs.updated_at),
        } for cs in rj]

        # Urgent / near-deadline detail (top 20)
        def _case_brief(c):
            m = c.mother_sample
            return {
                "case_id": str(c.id), "case_number": c.case_number,
                "pt_number": c.pt_number or "", "status": c.status,
                "mother_name": (m.sample.patient_name if m and m.sample else "") or "",
                "expected_completion": str(c.expected_completion or ""),
                "created_at": str(c.created_at),
            }
        urgent_detail = [_case_brief(c) for c in qs.filter(is_urgent=True).order_by("-created_at")[:20]]
        deadline_detail = [_case_brief(c) for c in qs.filter(
            expected_completion__lte=now + timezone.timedelta(days=2),
            status__in=["PRE_PROCESSING","EXTRACTION","LIBRARY_PREP","POOLING","HYB_SEQ","BIOINFO","REPORT_DRAFT","RECEIVED"],
        ).order_by("expected_completion")[:20]]

        return Response({
            "total_cases": qs.count(),
            "total_samples": CaseSample.objects.count(),
            "case_status": status_counts,
            "urgent": urgent,
            "near_deadline": near_deadline,
            "incomplete_pairs": incomplete_cases,
            "today_expected": today_expected,
            "workflow_stages": stage_counts,
            "stage_detail": stage_detail,
            "urgent_detail": urgent_detail,
            "deadline_detail": deadline_detail,
        })

    @action(detail=False, methods=["get"])
    def stats(self, request):
        """可筛选统计：时间范围(登记/签收) x 维度(孕周/销售/来源/单双胎/状态)"""
        from django.db.models import Count
        qs = self.get_queryset()
        dim = (request.query_params.get("dimension") or "gestational_age").strip()
        time_type = (request.query_params.get("time_type") or "created").strip()
        start = (request.query_params.get("start") or "").strip()
        end = (request.query_params.get("end") or "").strip()

        if start or end:
            if time_type == "received":
                if start: qs = qs.filter(case_samples__received_at__date__gte=start).distinct()
                if end: qs = qs.filter(case_samples__received_at__date__lte=end).distinct()
            else:
                if start: qs = qs.filter(created_at__date__gte=start)
                if end: qs = qs.filter(created_at__date__lte=end)

        total = qs.count()
        STATUS_MAP = {"REGISTERED":"已登记","RECEIVED":"已签收","PRE_PROCESSING":"前处理",
            "EXTRACTION":"提取中","LIBRARY_PREP":"建库中","POOLING":"Pooling",
            "HYB_SEQ":"测序中","BIOINFO":"生信中","REPORT_DRAFT":"报告草稿",
            "COMPLETED":"已完成","HAS_FAILURE":"有失败","HAS_RESAMPLE":"有重采","REJECTED":"已拒收","CANCELLED":"已取消"}

        if dim == "sales_person":
            rows = qs.values("sales_person").annotate(n=Count("id")).order_by("-n")
            buckets = [{"label": (r["sales_person"] or "未填写"), "count": r["n"]} for r in rows]
        elif dim == "case_source":
            rows = qs.filter(case_samples__role="MOTHER").values(
                "case_samples__sample__sample_source"
            ).annotate(n=Count("id", distinct=True)).order_by("-n")
            buckets = [{"label": (r["case_samples__sample__sample_source"] or "未填写"), "count": r["n"]} for r in rows]
        elif dim == "multiple_gestation":
            rows = qs.values("multiple_gestation").annotate(n=Count("id")).order_by("-n")
            buckets = [{"label": {True: "双胎", False: "单胎"}.get(r["multiple_gestation"], "未填写"), "count": r["n"]} for r in rows]
        elif dim == "status":
            rows = qs.values("status").annotate(n=Count("id")).order_by("-n")
            buckets = [{"label": STATUS_MAP.get(r["status"], r["status"] or "未填写"), "count": r["n"]} for r in rows]
        else:  # gestational_age
            rows = qs.values("gestational_age_weeks").annotate(n=Count("id")).order_by("-n")
            buckets = [{"label": f"{r['gestational_age_weeks']}周" if r["gestational_age_weeks"] is not None else "未填写", "count": r["n"]} for r in rows]

        return Response({"total": total, "dimension": dim, "buckets": buckets})


# ---- Public registration (no auth) ----

@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def public_register(request, token):
    """Public registration via token link."""
    from django.core.exceptions import PermissionDenied

    case = Case.objects.filter(registration_token=token).first()
    if not case:
        raise NotFound("Invalid registration token")
    if case.registration_token_expires and case.registration_token_expires < timezone.now():
        raise PermissionDenied("Registration token has expired")

    if case.status not in ("REGISTERED", "RECEIVED"):
        return Response(
            {"error": f"Case is already {case.get_status_display()}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    serializer = PublicRegistrationSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    with transaction.atomic():
        case.gestational_age_weeks = data.get("gestational_age_weeks")
        case.clinic_name = data.get("clinic_name", "")
        case.clinic_contact = data.get("clinic_contact", "")
        case.sales_person = data.get("sales_person", "")
        case.is_urgent = data.get("is_urgent", False)
        case.notes = data.get("notes", "")
        if data.get("collection_date"):
            case.expected_completion = data["collection_date"] + timezone.timedelta(
                days=case.panel.turnaround_days
            )
        if not case.pt_number:
            case.assign_pt_number()
        case.status = Case.Status.REGISTERED
        case.save()

        today = date.today()
        now = datetime.datetime.now()
        sample_type, _ = SampleType.objects.get_or_create(
            code="PERIPHERAL_BLOOD",
            defaults={"name": "Peripheral Blood", "description": "Peripheral blood sample"},
        )

        # Check if mother already exists (created during CaseCreateSerializer)
        mother = case.case_samples.filter(role=CaseSample.Role.MOTHER).select_related("sample").first()
        if mother:
            # Update existing mother sample with registration data
            mother.sample.patient_name = data["mother_name"]
            if data.get("mother_dob"):
                mother.sample.patient_dob = data["mother_dob"]
            mother.sample.status = "REGISTERED"
            mother.sample.save(update_fields=["patient_name", "patient_dob", "status"])
            mother.ethnicity = data.get("mother_ethnicity", "")
            mother.save(update_fields=["ethnicity"])
        else:
            mother_sample = Sample.objects.create(
                sample_id=f"{case.case_number}-M",
                sample_type=sample_type,
                panel=case.panel,
                patient_name=data["mother_name"],
                patient_dob=data.get("mother_dob"),
                patient_sex="F",
                status="REGISTERED",
                site=case.site,
                created_by=case.created_by,
                receipt_date=today,
                receipt_time=now.time(),
                collection_date=data.get("collection_date") or today,
            )
            pub_mother_cs = CaseSample.objects.create(
                case=case, sample=mother_sample, role=CaseSample.Role.MOTHER,
                ethnicity=data.get("mother_ethnicity", ""),
                sample_source=CaseSample.SampleSource.PERIPHERAL_BLOOD,
            )
            case.assign_supplement_test_id(pub_mother_cs)   # 含撞号判定（2026-11-09）

        father_count = data.get("father_count", 1)
        for i in range(father_count):
            name = data["father_names"][i] if i < len(data["father_names"]) else f"Father {i+1}"
            ethnicity = (
                data["father_ethnicities"][i]
                if data.get("father_ethnicities") and i < len(data["father_ethnicities"])
                else ""
            )
            relationship = (
                data["father_relationships"][i]
                if data.get("father_relationships") and i < len(data["father_relationships"])
                else ""
            )
            source = (
                data["father_sample_sources"][i]
                if data.get("father_sample_sources") and i < len(data["father_sample_sources"])
                else "BLOOD"
            )

            father = Sample.objects.create(
                sample_id=f"{case.case_number}-AF{i+1}",
                sample_type=sample_type,
                panel=case.panel,
                patient_name=name,
                patient_sex="M",
                status="REGISTERED",
                site=case.site,
                created_by=case.created_by,
                receipt_date=today,
                receipt_time=now.time(),
                collection_date=data.get("collection_date") or today,
            )
            pub_father_cs = CaseSample.objects.create(
                case=case, sample=father,
                role=CaseSample.Role.ALLEGED_FATHER,
                ethnicity=ethnicity,
                relationship_to_mother=relationship,
                sample_source=source,
            )
            case.assign_supplement_test_id(pub_father_cs)   # 含撞号判定（2026-11-09）

        case.registration_token = None
        case.registration_token_expires = None
        case.save(update_fields=["registration_token", "registration_token_expires"])

    return Response({
        "case_number": case.case_number,
        "message": "Registration submitted successfully",
        "sample_count": case.case_samples.count(),
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def public_register_info(request, token):
    """Get case info for the public registration page."""
    from django.core.exceptions import PermissionDenied

    case = Case.objects.filter(registration_token=token).first()
    if not case:
        raise NotFound("Invalid registration token")
    if case.registration_token_expires and case.registration_token_expires < timezone.now():
        raise PermissionDenied("Registration token has expired")

    return Response({
        "case_number": case.case_number,
        "panel": case.panel.code,
        "panel_name": case.panel.name,
        "expires": case.registration_token_expires,
    })



# ============================================================
# NIPPT Pre-Processing ViewSet
# ============================================================


# ═══ Workflow tracking helper ═══

WORKFLOW_ORDER = [
    "REGISTERED", "RECEIVED", "PRE_PROCESSING", "EXTRACTION",
    "LIBRARY_PREP", "POOLING", "HYB_SEQ", "BIOINFO",
    "REPORT_DRAFT", "COMPLETED"
]

def sync_case_status(case_sample_ids):
    """Sync Case workflow_status from the slowest (most behind) active sample."""
    if not case_sample_ids:
        return
    case_ids = set()
    for cs in CaseSample.objects.filter(id__in=case_sample_ids).select_related("case"):
        if cs.case:
            case_ids.add(cs.case_id)
    for case in Case.objects.filter(id__in=case_ids):
        all_css = case.case_samples.filter(is_active=True)
        if not all_css.exists():
            all_css = case.case_samples.all()
        slowest = "COMPLETED"
        slowest_idx = len(WORKFLOW_ORDER)
        for cs in all_css:
            stage = cs.workflow_stage or "REGISTERED"
            if stage.endswith("_FAILED"):
                continue
            if stage in WORKFLOW_ORDER:
                idx = WORKFLOW_ORDER.index(stage)
                if idx < slowest_idx:
                    slowest_idx = idx
                    slowest = stage
        # Only update if the Case is past RECEIVING
        if case.status in ("IN_PROCESS", "COMPLETED") and slowest_idx < len(WORKFLOW_ORDER):
            case.workflow_status = slowest
            case.save(update_fields=["updated_at"])

def update_wf(case_sample_ids, stage, action, batch_num="", operator=None):
    from .models import WorkflowLog
    if not case_sample_ids: return
    # ⚠️ 普通阶段推进只作用于 is_active=True 的样本：
    # 被重做/重采替代的样本（is_active=False）已经退出主流程，批次重建/重入时
    # 不应再把它们的阶段重置（曾把 POOLING_FAILED 覆盖成 POOLING，失败模块查不到）。
    # 失败标记 *_FAILED 例外——照写，保证"哪个模块失败"始终可追溯（用户 2026-10-13）。
    _qs = CaseSample.objects.filter(id__in=case_sample_ids)
    if not stage.endswith("_FAILED"):
        _qs = _qs.filter(is_active=True)
        # 2026-10-16：已失败(*)的阶段不得被普通推进/回退覆盖（否则"哪个模块失败"不可追溯，
        # 曾出现 POOLING_FAILED 被后续 POOLING ENTER / 批次删除回退覆盖成 LIBRARY_PREP）。
        # 例外：reactivated=True —— 用其他样本重做激活的，允许重新走流程。
        _qs = _qs.exclude(workflow_stage__endswith="_FAILED", reactivated=False)
    _ids = list(_qs.values_list("id", flat=True))
    if _ids:
        CaseSample.objects.filter(id__in=_ids).update(workflow_stage=stage)
        WorkflowLog.objects.bulk_create([
            WorkflowLog(case_sample_id=cid, stage=stage, action=action, batch_number=batch_num, operator=operator)
            for cid in _ids
        ])
    if stage == "COMPLETED":
        for cs in CaseSample.objects.filter(id__in=case_sample_ids).select_related("case"):
            if cs.role == "MOTHER":
                CaseSample.objects.filter(case=cs.case, role="ALLEGED_FATHER", workflow_stage="PENDING_ACTIVATION").update(
                    workflow_stage="CANCELLED", is_active=False
                )
    # Sync Case status（样本阶段变化后同步案例级状态）
    from .models import sync_case_status_for_samples
    sync_case_status_for_samples(case_sample_ids)

def register_redo_samples(case_sample, target_stage, new_cs, operator, sample_source):
    """Create upstream module Sample records so the redo'd sample appears in pending lists."""
    from .models import (
        NipptPreProcessingBatch, NipptPreProcessingSample,
        NipptExtractionBatch, NipptExtractionSample,
        NipptLibraryBatch, NipptLibrarySample,
        NipptPoolingBatch, NipptPoolingSample,
        NipptHybSeqBatch, NipptHybSeqSample,
        WorkflowLog,
    )
    def _find_batch(model_class, fallback_cls):
        obj = model_class.objects.filter(
            case_sample_ids__contains=[str(case_sample.id)]
        ).order_by("-created_at").first()
        if obj:
            return obj.batch
        return fallback_cls.objects.filter(status="COMPLETED").first()

    base = dict(
        case=case_sample.case,
        patient_name=case_sample.sample.patient_name,
        role=case_sample.role,
        case_sample_ids=[str(new_cs.id)],
        qc_status="PASS",
        category="FEMALE_BLOOD" if case_sample.role=="MOTHER"
                 else ("MALE_BLOOD" if sample_source == "BLOOD" else "MALE_OTHER"),
    )
    logs = []

    if target_stage == "PRE_PROCESSING":
        # 重做回前处理：不预建记录（样本经 sample.status=RECEIVED 出现在前处理待做列表），
        # 由实验人员实际建批次时录入；主流程已写 REDO 日志。reactivated 标志在入批次时清除。
        pass

    elif target_stage == "EXTRACTION":
        pp = NipptPreProcessingSample.objects.create(
            batch=_find_batch(NipptPreProcessingSample, NipptPreProcessingBatch),
            experiment_sample_type=sample_source, aliquot_tubes=1, **base)
        logs.append(WorkflowLog(case_sample=new_cs, stage="PRE_PROCESSING",
            action="ENTER", batch_number=pp.batch.batch_number,
            batch_sample_id=str(pp.id), operator=operator))
    
    elif target_stage == "LIBRARY_PREP":
        pp = NipptPreProcessingSample.objects.create(
            batch=_find_batch(NipptPreProcessingSample, NipptPreProcessingBatch),
            experiment_sample_type=sample_source, aliquot_tubes=0, **base)
        es = NipptExtractionSample.objects.create(
            batch=_find_batch(NipptExtractionSample, NipptExtractionBatch),
            source_preprocessing_sample_id=pp.id,
            **{k:v for k,v in base.items() if k!="batch"})
        logs.append(WorkflowLog(case_sample=new_cs, stage="PRE_PROCESSING",
            action="ENTER", batch_number=pp.batch.batch_number,
            batch_sample_id=str(pp.id), operator=operator))
        logs.append(WorkflowLog(case_sample=new_cs, stage="EXTRACTION",
            action="ENTER", batch_number=es.batch.batch_number,
            batch_sample_id=str(es.id), operator=operator))
    
    elif target_stage == "POOLING":
        pp = NipptPreProcessingSample.objects.create(
            batch=_find_batch(NipptPreProcessingSample, NipptPreProcessingBatch),
            experiment_sample_type=sample_source, aliquot_tubes=0, **base)
        es = NipptExtractionSample.objects.create(
            batch=_find_batch(NipptExtractionSample, NipptExtractionBatch),
            source_preprocessing_sample_id=pp.id,
            **{k:v for k,v in base.items() if k!="batch"})
        ls = NipptLibrarySample.objects.create(
            batch=_find_batch(NipptLibrarySample, NipptLibraryBatch),
            source_extraction_sample_id=es.id,
            **{k:v for k,v in base.items() if k!="batch"})
        for s, stage in [(pp,"PRE_PROCESSING"),(es,"EXTRACTION"),(ls,"LIBRARY_PREP")]:
            logs.append(WorkflowLog(case_sample=new_cs, stage=stage,
                action="ENTER", batch_number=s.batch.batch_number,
                batch_sample_id=str(s.id), operator=operator))
    
    elif target_stage == "HYB_SEQ":
        pp = NipptPreProcessingSample.objects.create(
            batch=_find_batch(NipptPreProcessingSample, NipptPreProcessingBatch),
            experiment_sample_type=sample_source, aliquot_tubes=0, **base)
        es = NipptExtractionSample.objects.create(
            batch=_find_batch(NipptExtractionSample, NipptExtractionBatch),
            source_preprocessing_sample_id=pp.id,
            **{k:v for k,v in base.items() if k!="batch"})
        ls = NipptLibrarySample.objects.create(
            batch=_find_batch(NipptLibrarySample, NipptLibraryBatch),
            source_extraction_sample_id=es.id,
            **{k:v for k,v in base.items() if k!="batch"})
        ps = NipptPoolingSample.objects.create(
            batch=_find_batch(NipptPoolingSample, NipptPoolingBatch),
            source_library_sample_id=ls.id,
            **{k:v for k,v in base.items() if k!="batch"})
        for s, stage in [(pp,"PRE_PROCESSING"),(es,"EXTRACTION"),
                         (ls,"LIBRARY_PREP"),(ps,"POOLING")]:
            logs.append(WorkflowLog(case_sample=new_cs, stage=stage,
                action="ENTER", batch_number=s.batch.batch_number,
                batch_sample_id=str(s.id), operator=operator))
    
    elif target_stage == "BIOINFO":
        pp = NipptPreProcessingSample.objects.create(
            batch=_find_batch(NipptPreProcessingSample, NipptPreProcessingBatch),
            experiment_sample_type=sample_source, aliquot_tubes=0, **base)
        es = NipptExtractionSample.objects.create(
            batch=_find_batch(NipptExtractionSample, NipptExtractionBatch),
            source_preprocessing_sample_id=pp.id,
            **{k:v for k,v in base.items() if k!="batch"})
        ls = NipptLibrarySample.objects.create(
            batch=_find_batch(NipptLibrarySample, NipptLibraryBatch),
            source_extraction_sample_id=es.id,
            **{k:v for k,v in base.items() if k!="batch"})
        ps = NipptPoolingSample.objects.create(
            batch=_find_batch(NipptPoolingSample, NipptPoolingBatch),
            source_library_sample_id=ls.id,
            **{k:v for k,v in base.items() if k!="batch"})
        hs = NipptHybSeqSample.objects.create(
            batch=_find_batch(NipptHybSeqSample, NipptHybSeqBatch),
            source_pooling_sample_id=ps.id,
            **{k:v for k,v in base.items() if k!="batch"})
        for s, stage in [(pp,"PRE_PROCESSING"),(es,"EXTRACTION"),
                         (ls,"LIBRARY_PREP"),(ps,"POOLING"),(hs,"HYB_SEQ")]:
            logs.append(WorkflowLog(case_sample=new_cs, stage=stage,
                action="ENTER", batch_number=s.batch.batch_number,
                batch_sample_id=str(s.id), operator=operator))
    
    if logs:
        WorkflowLog.objects.bulk_create(logs)


def advance_batch(batch, next_stage, operator=None, failed_stage=None):
    passed, failed = [], []
    for s in batch.samples.all():
        if getattr(s, "is_qc", False): continue      # QC 与 case 无关：不推进任何 case 阶段
        if not s.case_sample_ids: continue
        ids = list(s.case_sample_ids)
        if s.qc_status == "PASS": passed.extend(ids)
        else: failed.extend(ids)
    if passed: update_wf(passed, next_stage, "COMPLETE", batch.batch_number, operator)
    if failed: update_wf(failed, f"{failed_stage or next_stage}_FAILED", "FAIL", batch.batch_number, operator)
    # Sync Case status
    all_ids = set(passed + failed)
    if all_ids:
        case_ids = set(CaseSample.objects.filter(id__in=all_ids).values_list("case_id", flat=True))
        for cid in case_ids:
            try: Case.objects.get(id=cid).update_status()
            except Case.DoesNotExist: pass

# ══════════════════════════════════════════
# NIPPT 批次删除：阶段回退 + 下游引用保护 + 审计
# ══════════════════════════════════════════

NIPPT_STAGE_BEFORE = {
    "EXTRACTION": "PRE_PROCESSING",
    "LIBRARY_PREP": "EXTRACTION",
    "POOLING": "LIBRARY_PREP",
    "HYB_SEQ": "POOLING",
    "BIOINFO": "HYB_SEQ",
}
NIPPT_STAGE_LABEL = {
    "REGISTERED": "已登记", "RECEIVED": "已签收",
    "PRE_PROCESSING": "前处理", "EXTRACTION": "核酸提取",
    "LIBRARY_PREP": "文库构建", "POOLING": "文库定量及 Pooling",
    "HYB_SEQ": "杂交测序", "BIOINFO": "生物信息",
}
# 各阶段样本被下游表用哪个字段引用（删之前必须检查，避免悬空引用）
NIPPT_DOWNSTREAM_REF = {
    "EXTRACTION": ("NipptLibrarySample", "source_extraction_sample_id"),
    "LIBRARY_PREP": ("NipptPoolingSample", "source_library_sample_id"),
    "POOLING": ("NipptHybSeqSample", "source_pooling_sample_id"),
    "HYB_SEQ": ("NipptBioinfoSample", "source_hybseq_sample_id"),
    "BIOINFO": None,
}


class NipptBatchDeleteMixin:
    """批次删除统一行为：先查下游引用，再回退阶段，最后删。

    子类需设置：
        nippt_stage      : 本批次所属阶段（EXTRACTION / LIBRARY_PREP / ...）
        nippt_revert_to  : 回退目标阶段（默认取 NIPPT_STAGE_BEFORE[nippt_stage]）
        nippt_photos_ns  : 照片命名空间（有则清理）
    可选覆盖 nippt_before_delete() 做额外处理（如回退血浆管数）。
    """

    nippt_stage = None
    nippt_revert_to = None

    # ── 工具 ──
    def _nippt_photos_ns(self):
        return getattr(self, "photos_namespace", None)
    def _nippt_case_sample_ids(self, batch):
        ids = []
        for sp in batch.samples.all():
            ids.extend(sp.case_sample_ids or [])
        return list(dict.fromkeys(ids))

    def _nippt_missing(self, batch, stage):
        """引用了未知阶段的子类 → 返回 None 表示不处理。"""
        if stage is None or stage not in NIPPT_STAGE_BEFORE:
            return None
        return True

    def nippt_blocked_by_downstream(self, batch, stage):
        """返回被下游引用的 [(下游批次号, 样本数)]；空表示可以删。"""
        ref = NIPPT_DOWNSTREAM_REF.get(stage)
        if not ref:
            return []
        model_name, field = ref
        Model = globals().get(model_name)
        if Model is None:
            return []
        sample_ids = [sp.id for sp in batch.samples.all()]
        if not sample_ids:
            return []
        qs = Model.objects.filter(**{field + "__in": sample_ids})
        out = {}
        for obj in qs.select_related("batch"):
            bn = getattr(getattr(obj, "batch", None), "batch_number", "") or "(未知批次)"
            out[bn] = out.get(bn, 0) + 1
        return sorted(out.items())

    def nippt_revert_stage(self, batch, stage, to_stage, request):
        """回退批次内样本的 workflow_stage，返回回退的 CaseSample id 列表。"""
        csids = self._nippt_case_sample_ids(batch)
        if not csids:
            return []
        # 只回退"当前正处于本阶段或更靠后"的样本，避免把已失败的样本拉回正常流程
        qs = CaseSample.objects.filter(id__in=csids)
        if to_stage == "RECEIVED":
            qs = qs.exclude(workflow_stage="REGISTERED")
        else:
            qs = qs.exclude(workflow_stage__in=["REGISTERED", "RECEIVED", "POOLING_FAILED"])
        touched = list(qs.values_list("id", flat=True))
        if touched:
            CaseSample.objects.filter(id__in=touched).update(workflow_stage=to_stage)
            from .models import sync_case_status_for_samples
            sync_case_status_for_samples(touched)
        return touched

    def nippt_before_delete(self, request, batch):
        """钩子：子类可覆盖做额外清理（返回 Response 表示中断删除）。"""
        return None

    # ── 共用 destroy ──
    def destroy(self, request, *args, **kwargs):
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response({"detail": "Cannot delete completed batch"}, status=400)
        stage = self.nippt_stage
        to_stage = self.nippt_revert_to or NIPPT_STAGE_BEFORE.get(stage)

        # ① 下游引用保护：已被下游批次使用 → 拒绝
        blocked = self.nippt_blocked_by_downstream(batch, stage)
        if blocked:
            detail = "该批次已被下游批次使用，请先删除下游批次：%s" % "、".join(
                "%s（%d 个样本）" % (bn, n) for bn, n in blocked)
            return Response({"detail": detail, "blocked": [{"batch_number": b, "count": n} for b, n in blocked]},
                            status=400)

        # ② 子类额外处理
        err = self.nippt_before_delete(request, batch)
        if err is not None:
            return err

        # ③ 回退阶段
        reverted = self.nippt_revert_stage(batch, stage, to_stage, request) if to_stage else []

        # ④ 审计留痕
        try:
            from ..audit.utils import log_audit
            log_audit(request, "DELETE", batch,
                      changes={
                          "batch_number": {"old": batch.batch_number, "new": None},
                          "stage": {"old": stage, "new": None},
                          "reverted_samples": {"old": None, "new": len(reverted)},
                          "revert_to": {"old": None, "new": to_stage},
                      },
                      entity_type="batch", entity_repr=batch.batch_number)
        except Exception as _ex:
            print("[audit] batch delete log failed:", _ex)

        # ⑤ 清理照片 + 删除
        bn = batch.batch_number
        ns = self._nippt_photos_ns()
        if ns:
            try:
                purge_nippt_photos(ns, batch.id)
            except Exception as _ex:
                print("[photos] purge failed:", _ex)
        batch.delete()
        return Response({
            "message": "已删除批次 %s" % bn,
            "reverted": len(reverted),
            "to_stage": to_stage or "",
            "to_stage_label": NIPPT_STAGE_LABEL.get(to_stage or "", to_stage or ""),
            "blocked": [],
        })

    # ── 管理员强制删除（已完成批次）─────────────────────────────
    def _force_backup(self, batch):
        """把批次、样本行、受影响 case_sample / case 的当前值落成 JSON 备份，返回路径。"""
        import json as _json, os as _os, datetime as _dt
        from django.conf import settings as _settings
        ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        # 备份落在宿主机可见的 bind mount 上（容器 /app ↔ 宿主 /opt/lims），
        # 放 /root 会随容器重建丢失；/opt/lims/backups/force_delete 直接可查
        base = "/app/backups/force_delete"
        if not _os.path.isdir("/app/backups"):
            _os.makedirs("/app/backups", exist_ok=True)
        _os.makedirs(base, exist_ok=True)
        path = _os.path.join(base, "%s_%s.json" % (batch.batch_number, ts))
        cs_ids = self._nippt_case_sample_ids(batch)
        css = list(CaseSample.objects.filter(id__in=cs_ids).select_related("case"))
        data = {
            "batch_number": batch.batch_number,
            "stage": self.nippt_stage,
            "batch": {f.name: str(getattr(batch, f.name)) for f in batch._meta.fields},
            "samples": [{f.name: str(getattr(sp, f.name)) for f in sp._meta.fields}
                        for sp in batch.samples.all()],
            "case_samples": {str(cs.id): {"test_sample_id": cs.test_sample_id,
                                          "workflow_stage": cs.workflow_stage,
                                          "case_number": cs.case.case_number} for cs in css},
            "cases": {str(cs.case_id): {"case_number": cs.case.case_number, "status": cs.case.status} for cs in css},
        }
        with open(path, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False, indent=2)
        return path

    @action(detail=True, methods=["post"], url_path="force-delete")
    def force_delete(self, request, pk=None):
        """管理员强制删除批次：必填原因 + 二次确认（前端）+ 自动备份 + 审计。

        与普通 destroy 的区别：允许删除 COMPLETED 批次；下游引用仍然拦截。
        """
        from django.db import transaction as _tx
        from ..audit.utils import log_audit
        from lims.apps.samples.models import Sample as _Sample

        user = request.user
        if not (getattr(user, "is_staff", False) or getattr(user, "is_superuser", False)):
            return Response({"detail": "仅管理员可强制删除批次"}, status=403)
        reason = (request.data.get("reason") or "").strip()
        if len(reason) < 5:
            return Response({"detail": "请填写删除原因（至少 5 个字）"}, status=400)

        batch = self.get_object()
        stage = self.nippt_stage
        to_stage = self.nippt_revert_to or NIPPT_STAGE_BEFORE.get(stage) or "RECEIVED"
        blocked = self.nippt_blocked_by_downstream(batch, stage)
        if blocked:
            detail = "该批次已被下游批次使用，请先删除下游批次：%s" % "、".join(
                "%s（%d 个样本）" % (bn, n) for bn, n in blocked)
            return Response({"detail": detail, "blocked": [{"batch_number": b, "count": n} for b, n in blocked]},
                            status=400)

        bn = batch.batch_number
        cs_ids = self._nippt_case_sample_ids(batch)
        backup = self._force_backup(batch)
        reverted = []

        with _tx.atomic():
            err = self.nippt_before_delete(request, batch)
            if err is not None:
                return err
            if to_stage:
                reverted = self.nippt_revert_stage(batch, stage, to_stage, request) or []

            # 前处理批次：物理样本状态同步回退（PRE_PROCESSED → RECEIVED）
            if to_stage == "RECEIVED" or stage in (None, "", "PRE_PROCESSING"):
                sids = list(CaseSample.objects.filter(id__in=cs_ids).values_list("sample_id", flat=True))
                if sids:
                    _Sample.objects.filter(id__in=sids, status="PRE_PROCESSED").update(status="RECEIVED")

            log_audit(request, "DELETE", batch, changes={
                "batch_number": {"old": bn, "new": None},
                "stage": {"old": stage, "new": None},
                "forced": {"old": False, "new": True},
                "reason": {"old": "", "new": reason},
                "backup": {"old": "", "new": backup},
                "reverted_samples": {"old": None, "new": len(reverted)},
                "revert_to": {"old": None, "new": to_stage},
                "status_before": {"old": batch.status, "new": None},
            }, entity_type="nipptpreprocessingbatch" if stage in (None, "", "PRE_PROCESSING") else "batch",
               entity_repr=bn)

            ns = self._nippt_photos_ns()
            if ns:
                try:
                    purge_nippt_photos(ns, batch.id)
                except Exception as _ex:
                    print("[photos] purge failed:", _ex)
            batch.delete()

            # 仍被其它同阶段批次引用的样本 → 恢复到原阶段（多批次共用样本场景）
            if stage in (None, "", "PRE_PROCESSING"):
                still = set()
                for sp in NipptPreProcessingSample.objects.filter(case_sample_ids__overlap=cs_ids):
                    still.update(sp.case_sample_ids or [])
                keep = [i for i in cs_ids if i in still]
                if keep:
                    CaseSample.objects.filter(id__in=keep).update(workflow_stage="PRE_PROCESSING")
                    _Sample.objects.filter(id__in=CaseSample.objects.filter(id__in=keep).values_list("sample_id", flat=True))                         .update(status="PRE_PROCESSED")
                    reverted = [i for i in reverted if i not in keep]

        return Response({
            "message": "已强制删除批次 %s" % bn,
            "reverted": len(reverted),
            "to_stage": to_stage,
            "to_stage_label": NIPPT_STAGE_LABEL.get(to_stage, to_stage),
            "backup": backup,
        })

    # ── 删除预览（前端确认框用）──
    @action(detail=True, methods=["get"], url_path="delete_preview")
    def delete_preview(self, request, pk=None):
        batch = self.get_object()
        stage = self.nippt_stage
        to_stage = self.nippt_revert_to or NIPPT_STAGE_BEFORE.get(stage)
        blocked = self.nippt_blocked_by_downstream(batch, stage)
        csids = self._nippt_case_sample_ids(batch)
        return Response({
            "batch_number": batch.batch_number,
            "status": batch.status,
            "can_delete": batch.status != "COMPLETED" and not blocked,
            "can_force": (bool(getattr(request.user, "is_staff", False) or getattr(request.user, "is_superuser", False))
                          and not blocked),
            "completed": batch.status == "COMPLETED",
            "stage": stage or "",
            "stage_label": NIPPT_STAGE_LABEL.get(stage or "", stage or ""),
            "to_stage": to_stage or "",
            "to_stage_label": NIPPT_STAGE_LABEL.get(to_stage or "", to_stage or ""),
            "revert_count": len(csids),
            "blocked": [{"batch_number": b, "count": n} for b, n in blocked],
        })


class NipptPreProcessingViewSet(NipptPhotosMixin, NipptBatchDeleteMixin, viewsets.ModelViewSet):
    nippt_stage = None
    nippt_revert_to = "RECEIVED"
    """NIPPT 前处理批次管理"""
    photos_namespace = "nippt_preprocessing"
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    search_fields = ["batch_number"]
    ordering_fields = ["created_at", "batch_number"]

    def get_queryset(self):
        return NipptPreProcessingBatch.objects.prefetch_related("samples").all()

    def get_serializer_class(self):
        if self.action == "list":
            return NipptPreProcessingBatchListSerializer
        if self.action == "create":
            return NipptPreProcessingBatchCreateSerializer
        return NipptPreProcessingBatchDetailSerializer

    @action(detail=False, methods=["get"], url_path="device_defaults")
    def device_defaults(self, request):
        """前处理离心机：按签收地（厦门/香港）分组取「该地区最近一次保存」的设备号。

        2026-11-09 用户要求：
        · 厦门 低速 YSFH-EI-003 / 高速 YSFH-EI-020-01、020-02（两台可多选）
        · 香港 低速 VBL-TLD-01 / 高速 VBL-TG-01
        男女各记一套 → key 带 _female / _male 后缀；多选值用「、」拼接。
        """
        from .models import NipptPreProcessingBatch

        qs = list(NipptPreProcessingBatch.objects
                  .order_by("-updated_at")
                  .only("id", "batch_number", "processing_data", "updated_at")
                  .prefetch_related("samples")[:500])
        region_of = _nippt_batch_region_map(qs)
        out = {"XIAMEN": {}, "HONGKONG": {}, "": {}}
        for b in qs:
            bucket = out.setdefault(region_of.get(str(b.id), ""), {})
            pd = b.processing_data or {}
            for side in ("female", "male"):
                for key in ("dev_low", "dev_high"):
                    k = "%s_%s" % (key, side)
                    if k in bucket:
                        continue
                    val = str(pd.get(k) or "").strip()
                    if val:
                        bucket[k] = {
                            "no": val,
                            "batch_number": b.batch_number,
                            "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                        }
        return Response(out)

    @action(detail=False, methods=["get"])
    def pending(self, request):
        """Return samples waiting for pre-processing, grouped by person."""
        # Collect case_sample_ids that should be excluded:
        # - DRAFT/IN_PROGRESS: exclude ALL (being actively processed)
        # - COMPLETED+PASS: exclude (successfully processed)
        # - COMPLETED+FAIL: NOT excluded (allow re-processing)
        # 被重做激活的样本（reactivated）即使进过批次，也要重新出现在前处理待处理列表
        reactivated_ids = set(
            str(x) for x in CaseSample.objects.filter(reactivated=True).values_list("id", flat=True)
        )
        excluded_ids = set()
        all_batches = NipptPreProcessingBatch.objects.all().prefetch_related("samples")
        for b in all_batches:
            for sp in b.samples.all():
                if not sp.case_sample_ids:
                    continue
                ids = [i for i in sp.case_sample_ids if i not in reactivated_ids]
                if b.status in ("DRAFT", "IN_PROGRESS"):
                    excluded_ids.update(ids)
                elif b.status == "COMPLETED" and sp.qc_status == "PASS":
                    excluded_ids.update(ids)
                elif b.status == "COMPLETED" and sp.qc_status == "FAIL":
                    # 2026-11-03：QC 不过只有「还有剩余样本」才回到待处理（可重做）；
                    # 没有剩余样本（如毛发无毛囊、只能重采）→ 不再列出，避免无限循环出现
                    if not (sp.remaining_sample_types or []):
                        excluded_ids.update(ids)

        # is_active=True：已被重做取代的失效样本不再进入候选（否则原始+重做会被合并处理）
        qs = CaseSample.objects.filter(
            sample__status="RECEIVED", is_active=True
        ).exclude(
            is_backup=True, backup_released=False      # 2026-11-20：挂起的备用样本不进待处理
        ).exclude(
            id__in=list(excluded_ids)[:10000] if excluded_ids else []
        ).select_related("case", "sample").order_by("case__case_number", "sample__patient_name")

        # Group males by person — one row per person with all sample types
        groups = {}
        for cs in qs:
            if cs.role == "MOTHER":
                cat = "FEMALE_BLOOD"
            elif cs.effective_sample_type == "BLOOD":
                cat = "MALE_BLOOD"
            else:
                cat = "MALE_OTHER"

            key = (str(cs.case_id), cs.sample.patient_name, cs.sample_source)
            if key not in groups:
                groups[key] = {
                    "case_id": str(cs.case_id),
                    "case_number": cs.case.case_number,
                    "patient_name": cs.sample.patient_name,
                    "role": cs.role,
                    "category": cat,
                    "sample_types": [],
                    "case_sample_ids": [],
                    "test_sample_id": cs.test_sample_id,
                    "receipt_location": cs.receipt_location or "",
                }
            g = groups[key]
            _rsp = (cs.actual_sample_type or "").strip() or (cs.sample_source or "").strip()
            if _rsp and _rsp not in g["sample_types"]:
                g["sample_types"].append(_rsp)
            g["case_sample_ids"].append(str(cs.id))
            if not g["test_sample_id"]:
                g["test_sample_id"] = cs.test_sample_id

        entries = list(groups.values())
        female_count = sum(1 for e in entries if e["role"] == "MOTHER")
        male_blood_count = sum(1 for e in entries if e["role"] != "MOTHER")
        male_other_count = 0

        serializer = PendingEntrySerializer(entries, many=True)
        return Response({
            "female_count": female_count,
            "male_blood_count": male_blood_count,
            "male_other_count": male_other_count,
            "total_pending": len(entries),
            "entries": serializer.data,
        })

    @action(detail=True, methods=["post"])
    def save_processing(self, request, pk=None):
        """Save processing data for all samples in the batch."""
        batch = self.get_object()
        samples_data = request.data.get("samples", [])

        # 校验：所有样本必须填写实验样本类型
        no_type = [sd for sd in samples_data if not (sd.get("experiment_sample_type") or "").strip()]
        if no_type:
            return Response({"detail": "存在未填写实验样本类型的样本，请填写后再保存"}, status=400)

        # 校验：实验样本类型必须来自该样本「收到样本类型」（母亲不校验——女样本均为血液，类型不影响流转）
        invalid = []
        for sd in samples_data:
            if not sd.get("id"):
                continue
            sp = batch.samples.filter(id=sd.get("id")).first()
            if not sp or sp.category == "FEMALE_BLOOD":
                continue
            et = (sd.get("experiment_sample_type") or "").strip()
            rec = [t for t in (sp.received_sample_types or []) if t]
            if et and rec and et not in rec:
                invalid.append((sp.patient_name or "", et, rec))
        if invalid:
            details = "；".join(
                "%s 选了 %s，但收到的是 %s" % (nm or "样本", et, "/".join(rec))
                for nm, et, rec in invalid[:5]
            )
            more = "等 %d 个" % len(invalid) if len(invalid) > 5 else ""
            return Response({
                "detail": "实验样本类型必须是该样本收到的样本类型之一：%s%s" % (details, more)
            }, status=400)

        for sd in samples_data:
            sample_id = sd.get("id")
            if not sample_id:
                continue
            sp = batch.samples.filter(id=sample_id).first()
            if not sp:
                continue
            for field in ["sample_condition", "aliquot_tubes", "plasma_volume",
                          "experiment_sample_type", "elution_volume",
                          "dna_concentration", "qc_status", "qc_note"]:
                if field in sd:
                    setattr(sp, field, sd[field])
            # 允许手动指定「剩余样本类型」（2026-10-13）：
            #   显式给列表（含空列表 []）= 实验室人工值 → 原样存 remaining_override
            #   给 null / 不传        = 交回默认（收到 − 实验用）
            # 说明：原实现是 `or None`，会把"清空=没有剩余"误判成"用默认"。
            if "remaining_sample_types" in sd:
                _rv = sd.get("remaining_sample_types")
                sp.remaining_override = list(_rv) if isinstance(_rv, (list, tuple)) else None
            # 2026-11-09 修正（用户反馈「剩余样本类型保存不了」）：
            #   原先在这里把「实验样本类型」从人工值里剔除，导致实验室明确勾选的类型被静默丢掉。
            #   默认值由前端 computeRemaining 保证（收到 − 实验用，男生血 BLOOD 例外），
            #   人工值必须原样落库 —— 显示口径不该覆盖用户输入。
            sp.operator = request.user
            sp.processed_at = timezone.now()
            sp.save()

        # Save batch processing_data
        if "processing_data" in request.data:
            batch.processing_data = request.data["processing_data"]
        if batch.status == NipptPreProcessingBatch.Status.DRAFT:
            batch.status = NipptPreProcessingBatch.Status.IN_PROGRESS
        batch.save()

        return Response(NipptPreProcessingBatchDetailSerializer(batch).data)

    @action(detail=True, methods=["post"], url_path="add-sample-type")
    def add_sample_type(self, request, pk=None):
        """前处理阶段给男性「新增一个样本类型」（2026-11-30 用户需求）。

        场景：客户补寄了另一种材质的样本，签收/登记时没建记录 —— 前处理时直接补。
        规则（用户 2026-11-30 确认）：
        - 仅男性样本；批次已完成（只读）不允许
        - 只能选该男性「还没收到」的类型（同类型再来一份请走重采/补样）
        - 案例已完成 / 已出报告 → 禁止（避免报告与状态不一致）
        - 新建 Sample + CaseSample，PT 号沿用该男性现有编号（同一人不同类型不换号）
        - 状态：workflow_stage=PRE_PROCESSING、received_at=现在（Sample.status 保持 RECEIVED，
          由前处理批次完成时统一置 PRE_PROCESSED，否则删批次会留下不可再处理的幽灵样本）
        - 立即并入当前前处理行的 case_sample_ids（剩余样本类型随之多一项）
        """
        from django.db import transaction as _tx
        from lims.apps.samples.models import Sample, SampleType
        from lims.apps.audit.utils import log_audit
        from .models import NipptBioinfoPair

        batch = self.get_object()
        if batch.status == NipptPreProcessingBatch.Status.COMPLETED:
            raise ValidationError("批次已完成（只读），不能新增样本类型")

        sample_id = (request.data.get("sample_id") or "").strip()
        new_type = (request.data.get("sample_type") or "").strip().upper()
        note = (request.data.get("note") or "").strip()
        if not sample_id or not new_type:
            raise ValidationError("缺少 sample_id 或 sample_type")

        sp = batch.samples.filter(id=sample_id).first()
        if not sp:
            raise ValidationError("该样本不属于本批次")
        if sp.role != "ALLEGED_FATHER":
            raise ValidationError("只有男性样本支持新增样本类型")
        if new_type not in CaseSample.SampleSource.values:
            raise ValidationError(f"不支持的样本类型：{new_type}")

        received = [t for t in (sp.received_sample_types or []) if t]
        if new_type in received:
            raise ValidationError("该样本已收到该类型，同一类型再来一份请走重采/补样")

        # ── 2026-11-30（PT73019H 事故）：查重不能只看本行 ──
        # 批次被删/重建后，行里可能少了某个类型，但这个人在案例里已经有该类型的记录；
        # 再建一条会撞号成 _R1（把"重复录入"误判成"重采"）。所以按人查全部存活样本。
        _STAGE_CN = {
            "REGISTERED": "已登记", "RECEIVED": "已签收", "PRE_PROCESSING": "前处理",
            "EXTRACTION": "核酸提取", "LIBRARY_PREP": "文库构建", "POOLING": "Pooling",
            "HYBSEQ": "杂交测序", "BIOINFO": "生信分析", "BIOINFO_FAILED": "生信失败",
            "REPORT_DRAFT": "报告", "COMPLETED": "已完成",
        }
        _in_row = set(str(x) for x in (sp.case_sample_ids or []))
        _sib = (CaseSample.objects
                .filter(case=sp.case, role="ALLEGED_FATHER", is_active=True)
                .exclude(id__in=[x for x in _in_row if x])
                .select_related("sample"))
        _same = [c for c in _sib if (c.effective_sample_type or "").upper() == new_type]
        if _same:
            _c = _same[0]
            raise ValidationError(
                "该男性已有「%s」记录：%s（当前阶段：%s），不能重复新增。"
                "同一类型换一份样本请走重采；同一类型多份实物请走补样登记。"
                % (new_type, _c.test_sample_id or _c.sample.sample_id,
                   _STAGE_CN.get(_c.workflow_stage, _c.workflow_stage))
            )

        case = sp.case
        if case.status == "COMPLETED":
            raise ValidationError("案例已完成，不能新增样本类型")
        if any(NipptBioinfoPair.objects.filter(case=case).values_list("report_file", flat=True)):
            raise ValidationError("该案例已出报告，不能新增样本类型（报告不会自动重出）")

        now = timezone.now()
        user = request.user
        origin_cs = None
        for cid in (sp.case_sample_ids or []):
            origin_cs = CaseSample.objects.filter(id=cid).select_related("sample").first()
            if origin_cs:
                break

        sample_type_obj, _ = SampleType.objects.get_or_create(
            code="PERIPHERAL_BLOOD", defaults={"name": "Peripheral Blood"})

        # sample_id：{case_number}-SUP-A-{n}（与补样同规则，取已有最大序号 +1）
        prefix = f"{case.case_number}-SUP-A-"
        seq = 0
        for sid in Sample.objects.filter(sample_id__startswith=prefix).values_list("sample_id", flat=True):
            tail = sid[len(prefix):].split("-")[0]
            if tail.isdigit():
                seq = max(seq, int(tail))

        with _tx.atomic():
            s_obj = Sample.objects.create(
                sample_id=f"{prefix}{seq + 1}",
                sample_type=sample_type_obj,
                panel=case.panel,
                patient_name=sp.patient_name,
                external_id=((origin_cs.sample.external_id if origin_cs else "") or ""),
                sample_source=case.origin_country(),
                patient_sex="M",
                collection_date=now.date(),
                receipt_date=now.date(),
                receipt_time=now.time(),
                status="RECEIVED",          # 已收到（不是 PRE_PROCESSED：那是前处理批次完成时才置）
                site=case.site,
                created_by=user,
            )
            cs = CaseSample.objects.create(
                case=case, sample=s_obj, role="ALLEGED_FATHER",
                sample_source=new_type, actual_sample_type=new_type,
                received_at=now, received_by=user,
                received_by_name=(getattr(user, "get_full_name", lambda: "")() or user.username),
                receipt_location=((origin_cs.receipt_location if origin_cs else "") or ""),
                workflow_stage="PRE_PROCESSING",
                collection_notes=note,
            )
            # PT 号：同一人不同类型沿用同一编号（同人同类型才按重采加 _R）
            case.assign_supplement_test_id(cs)

            ids = list(sp.case_sample_ids or [])
            ids.append(str(cs.id))
            sp.case_sample_ids = ids
            if isinstance(sp.remaining_override, list):     # 有手工值时把新类型也列进剩余
                ro = list(sp.remaining_override)
                if new_type not in ro:
                    ro.append(new_type)
                sp.remaining_override = ro
            sp.save(update_fields=["case_sample_ids", "remaining_override"])

            WorkflowLog.objects.create(
                case_sample=cs, stage="PRE_PROCESSING", action="ADD_SAMPLE_TYPE",
                batch_number=batch.batch_number, operator=user,
                note=("前处理新增样本类型 %s" % new_type) + (("：" + note) if note else ""),
            )
            log_audit(request, "CREATE", cs, changes={
                "sample_type": {"old": None, "new": new_type},
                "test_sample_id": {"old": None, "new": cs.test_sample_id},
                "reason": {"old": None, "new": note or "前处理阶段新增样本类型"},
            }, entity_type="case_sample",
                entity_repr="%s/%s" % (case.case_number, cs.test_sample_id or ""))
            case.update_status()

        return Response(NipptPreProcessingBatchDetailSerializer(batch).data)

    @action(detail=True, methods=["post"], url_path="correct-sample-type")
    def correct_sample_type(self, request, pk=None):
        """前处理阶段更正样本类型（签收未发现、前处理才发现时使用）。

        规则（2026-10-21）：
        - 仅男性样本；女性样本类型固定为血液，不开放更正
        - 该样本已进入提取 → 禁止更正（避免与提取历史错位）
        - 批次已完成也允许，但必须填写原因
        - 联动：重算 category（BLOOD→MALE_BLOOD，否则 MALE_OTHER）、管数/血浆量；
                同步 CaseSample.actual_sample_type（登记值 sample_source 保留）
        - 留痕：审计日志（预处理样本 + CaseSample）+ WorkflowLog 操作流水
        """
        from django.db import transaction as _tx
        from .models import NipptExtractionSample, WorkflowLog

        batch = self.get_object()
        sample_id = (request.data.get("sample_id") or "").strip()
        new_type = (request.data.get("new_type") or "").strip().upper()
        old_type_in = (request.data.get("old_type") or "").strip().upper()
        reason = (request.data.get("reason") or "").strip()
        if not sample_id or not new_type:
            raise ValidationError("缺少 sample_id 或 new_type")
        if len(reason) < 5:
            raise ValidationError("请填写更正原因（至少 5 个字），便于追溯")

        sp = batch.samples.filter(id=sample_id).first()
        if not sp:
            raise ValidationError("该样本不属于本批次")
        if sp.category == "FEMALE_BLOOD" or sp.role == "MOTHER":
            raise ValidationError("女性样本类型固定为血液，不支持在前处理更正")

        VALID = {"BLOOD", "DBS", "SWAB", "HAIR", "NAIL", "SEMEN", "TOOTHBRUSH",
                 "CIGARETTE", "BOTTLE", "BEARD", "FLOSS", "SEMSTAIN", "GUM"}
        if new_type not in VALID:
            raise ValidationError(f"不支持的样本类型：{new_type}")

        old_type = (sp.experiment_sample_type or "").strip()
        if new_type == old_type:
            raise ValidationError("新类型与当前类型相同，无需更正")

        cs_ids = [str(x) for x in (sp.case_sample_ids or [])]
        if cs_ids and NipptExtractionSample.objects.filter(case_sample_ids__overlap=cs_ids).exists():
            raise ValidationError("该样本已进入提取，不能在前处理更正类型；请先处理对应提取批次")

        # 被替换的「收到类型」：多类型行由前端指定；单类型行默认就是那一种
        _received = [t for t in (sp.received_sample_types or []) if t]
        replaced = old_type_in or (old_type if old_type in _received else "")
        if not replaced and len(_received) == 1:
            replaced = _received[0]
        if old_type_in and _received and old_type_in not in _received:
            raise ValidationError(f"被更正的样本类型 {old_type_in} 不在该样本的收到类型中")

        # 剩余样本 = 收到类型 − 被更正的那一种（不再按「实验类型」硬减，避免精斑不在收到列表时剩余不减）
        _remaining = []
        for t in _received:
            if t == replaced:
                continue
            if t not in _remaining:
                _remaining.append(t)

        new_cat = "MALE_BLOOD" if new_type == "BLOOD" else "MALE_OTHER"
        new_tubes = 2 if new_type == "BLOOD" else 0
        new_plasma = 30.0 if new_type == "BLOOD" else None
        old_snapshot = {
            "experiment_sample_type": old_type,
            "category": sp.category,
            "aliquot_tubes": sp.aliquot_tubes,
            "plasma_volume": sp.plasma_volume,
        }
        cs_before = {str(cs.id): (cs.actual_sample_type or "")
                     for cs in CaseSample.objects.filter(id__in=cs_ids)}

        with _tx.atomic():
            sp.experiment_sample_type = new_type
            sp.category = new_cat
            sp.aliquot_tubes = new_tubes
            sp.plasma_volume = new_plasma
            # 剩余口径显式落库：收到类型里去掉被更正的那一种
            sp.remaining_override = _remaining
            sp.operator = request.user
            sp.save(update_fields=["experiment_sample_type", "category", "aliquot_tubes",
                                   "plasma_volume", "remaining_override", "operator"])
            # 2026-10-21：只把「被更正的那一种」实收类型改掉，其余类型保留。
            # 一条前处理行可能聚合同一人多管/多种类型；按 effective_sample_type == replaced 精确定位。
            _target_cs = []
            for _cs in CaseSample.objects.filter(id__in=cs_ids):
                if replaced and (_cs.effective_sample_type or "").upper() == replaced:
                    _target_cs.append(_cs)
                elif not replaced and len(cs_ids) == 1:
                    _target_cs.append(_cs)
            for _cs in _target_cs:
                _cs.actual_sample_type = new_type
                _cs.save(update_fields=["actual_sample_type"])

            log_audit(request, "UPDATE", sp, changes={
                "experiment_sample_type": {"old": old_snapshot["experiment_sample_type"], "new": new_type},
                "category": {"old": old_snapshot["category"], "new": new_cat},
                "aliquot_tubes": {"old": old_snapshot["aliquot_tubes"], "new": new_tubes},
                "plasma_volume": {"old": old_snapshot["plasma_volume"], "new": new_plasma},
                "reason": reason,
                "batch_number": batch.batch_number,
                "stage": "PRE_PROCESSING",
            })
            for cs in CaseSample.objects.filter(id__in=cs_ids):
                _hit = cs in _target_cs
                log_audit(request, "UPDATE", cs, changes={
                    "actual_sample_type": {"old": cs_before.get(str(cs.id), ""),
                                           "new": new_type if _hit else cs_before.get(str(cs.id), "")},
                    "reason": reason,
                    "note": (f"前处理阶段更正样本类型：{replaced or '—'} → {new_type}" if _hit
                             else "该行含多种实收类型，本类型未更正，保持原值"),
                    "batch_number": batch.batch_number,
                })
                WorkflowLog.objects.create(
                    case_sample=cs, stage="PRE_PROCESSING", action="TYPE_CHANGED",
                    batch_number=batch.batch_number, batch_sample_id=str(sp.id),
                    operator=request.user,
                    note=f"样本类型更正：{old_type or '—'} → {new_type}（{reason}）",
                )

        return Response({
            "message": "已更正样本类型",
            "sample_id": str(sp.id),
            "old": old_snapshot,
            "new": {"experiment_sample_type": new_type, "category": new_cat,
                    "aliquot_tubes": new_tubes, "plasma_volume": new_plasma,
                    "replaced": replaced, "remaining_sample_types": _remaining},
        })

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """Mark batch as complete. PASS samples advance to lab workflow."""
        from django.db import transaction

        batch = self.get_object()
        if batch.status == NipptPreProcessingBatch.Status.COMPLETED:
            raise ValidationError("Batch already completed")

        # ── 完成前校验：有样本的侧必须已保存（实验照片+操作人+审核人）──
        pd = batch.processing_data or {}
        missing = []
        if batch.samples.filter(category="FEMALE_BLOOD").exists():
            if not (pd.get("operator_female") and pd.get("reviewer_female") and (pd.get("photos_female") or [])):
                missing.append("女性")
        if batch.samples.filter(category__in=["MALE_BLOOD", "MALE_OTHER"]).exists():
            if not (pd.get("operator_male") and pd.get("reviewer_male") and (pd.get("photos_male") or [])):
                missing.append("男性")
        if missing:
            raise ValidationError(f"请先保存{'、'.join(missing)}实验数据（实验照片+操作人+审核人）后再完成批次")

        with transaction.atomic():
            batch.status = NipptPreProcessingBatch.Status.COMPLETED
            batch.save(update_fields=["status", "updated_at"])

            # For PASS samples, update CaseSample/Sample status
            for sp in batch.samples.filter(qc_status="PASS"):
                # Update the linked CaseSamples to mark them as pre-processed
                if sp.case_sample_ids:
                    CaseSample.objects.filter(id__in=sp.case_sample_ids).update(
                        updated_at=timezone.now()
                    )
                    # Update associated Samples
                    Sample.objects.filter(
                        case_sample__id__in=sp.case_sample_ids
                    ).update(status="PRE_PROCESSED", updated_at=timezone.now())

        advance_batch(batch, "EXTRACTION", request.user, failed_stage="PRE_PROCESSING")
        return Response({"message": f"Batch {batch.batch_number} completed"})



    def nippt_before_delete(self, request, batch):
        # 前处理批次删除：血浆管数无需回退（前处理本身就是管数产生点）
        return None

    # destroy 由 NipptBatchDeleteMixin 提供（回退到 RECEIVED）


# ══════════════════════════════════════════
# NIPPT Extraction ViewSet (核酸提取)
# ══════════════════════════════════════════

from .serializers import (
    NipptExtractionBatchListSerializer, NipptExtractionBatchDetailSerializer,
    NipptExtractionBatchCreateSerializer, NipptExtractionSampleSerializer,
)

def _nippt_batch_region_map(batches):
    """{batch_id: 'XIAMEN'|'HONGKONG'|''} —— 由批次样本的签收地推出来。

    2026-11-09：试剂盒/定量试剂/设备的「上次值」按厦门、香港分开记。
    混地区（同时含两地样本）或没有签收地 → ''（前端据此不自动带值）。
    """
    from .models import CaseSample

    cs_ids = set()
    for b in batches:
        for sp in b.samples.all():
            for i in (sp.case_sample_ids or []):
                cs_ids.add(str(i))
    locs = {}
    if cs_ids:
        for row in CaseSample.objects.filter(id__in=list(cs_ids)).values("id", "receipt_location"):
            if row["receipt_location"]:
                locs[str(row["id"])] = row["receipt_location"]

    out = {}
    for b in batches:
        found = set()
        for sp in b.samples.all():
            for i in (sp.case_sample_ids or []):
                val = locs.get(str(i))
                if val:
                    found.add(val)
        out[str(b.id)] = next(iter(found)) if len(found) == 1 else ""
    return out


class NipptExtractionViewSet(NipptPhotosMixin, NipptBatchDeleteMixin, viewsets.ModelViewSet):
    nippt_stage = "EXTRACTION"
    photos_namespace = "nippt_extraction"
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    search_fields = ["batch_number"]
    ordering_fields = ["created_at", "batch_number"]

    def get_queryset(self):
        return NipptExtractionBatch.objects.prefetch_related("samples").all()

    def get_serializer_class(self):
        if self.action == "list":
            return NipptExtractionBatchListSerializer
        if self.action == "create":
            return NipptExtractionBatchCreateSerializer
        return NipptExtractionBatchDetailSerializer

    @action(detail=False, methods=["get"], url_path="device_nos")
    def device_nos(self, request):
        """按签收地分组：金属浴 / Qubit定量仪「该地区最近一次保存」的设备编号。

        2026-11-09：两地设备不同 → 分开记忆。只记非空值（清空不会抹掉记忆）。
        返回 {"XIAMEN": {...}, "HONGKONG": {...}, "": {...}}
        """
        from .models import NipptExtractionBatch

        qs = list(NipptExtractionBatch.objects
                  .order_by("-updated_at")
                  .only("id", "batch_number", "extraction_data", "updated_at")
                  .prefetch_related("samples")[:800])
        region_of = _nippt_batch_region_map(qs)
        out = {"XIAMEN": {}, "HONGKONG": {}, "": {}}
        for b in qs:
            bucket = out.setdefault(region_of.get(str(b.id), ""), {})
            data = b.extraction_data or {}
            for side in ("female", "male"):
                sec = data.get(side) or {}
                for key in ("dev_metal", "dev_qubit", "dev_extractor"):
                    if key in bucket:
                        continue
                    val = str(sec.get(key) or "").strip()
                    if val:
                        bucket[key] = {
                            "no": val,
                            "batch_number": b.batch_number,
                            "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                        }
        return Response(out)

    @action(detail=False, methods=["get"], url_path="kit_lots")
    def kit_lots(self, request):
        """按签收地分组：每种试剂盒「该地区最近一次保存」的批号/有效期。

        2026-11-09 用户要求：同一个试剂盒厦门、香港可能不同批号 → 分开记忆。
        · "XIAMEN"/"HONGKONG" = 该地区最近一次保存
        · "" = 签收地为空 / 混地区批次汇总（前端不使用，避免串地区）
        男侧定量试剂 quant_lot/quant_expiry 同样按地区入桶（key=VAHTS_DSDNA_HS）。
        """
        from .models import NipptExtractionBatch

        qs = list(NipptExtractionBatch.objects
                  .order_by("-updated_at")
                  .only("id", "batch_number", "extraction_data", "updated_at")
                  .prefetch_related("samples")[:800])
        region_of = _nippt_batch_region_map(qs)
        out = {"XIAMEN": {}, "HONGKONG": {}, "": {}}
        for b in qs:
            bucket = out.setdefault(region_of.get(str(b.id), ""), {})
            data = b.extraction_data or {}
            for side in ("female", "male"):
                sec = data.get(side) or {}
                rows = sec.get("kits")
                if not isinstance(rows, list) or not rows:
                    kt = sec.get("kit_type")
                    rows = ([{"kit": kt, "lot": sec.get("reagent_lot"),
                              "expiry": sec.get("reagent_expiry")}] if kt else [])
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    k = str(r.get("kit") or "").strip()
                    if not k or k in bucket:
                        continue
                    bucket[k] = {
                        "lot": str(r.get("lot") or ""),
                        "expiry": str(r.get("expiry") or ""),
                        "batch_number": b.batch_number,
                        "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                    }
                if "VAHTS_DSDNA_HS" not in bucket and (sec.get("quant_lot") or sec.get("quant_expiry")):
                    bucket["VAHTS_DSDNA_HS"] = {
                        "lot": str(sec.get("quant_lot") or ""),
                        "expiry": str(sec.get("quant_expiry") or ""),
                        "batch_number": b.batch_number,
                        "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                    }
        return Response(out)

    @action(detail=False, methods=["get"])
    def pending(self, request):
        from .models import NipptExtractionBatch, NipptExtractionSample
        passed_ids = set()
        # 男性非血液（口拭/指甲/毛发…）没有血浆管，管数常为 0，不能按血浆管数过滤掉
        _pp_qs = (NipptPreProcessingSample.objects
                  .filter(batch__status="COMPLETED", qc_status="PASS")
                  .filter(Q(aliquot_tubes__gte=1) | Q(category="MALE_OTHER")))
        for pp in _pp_qs:
            if not pp.case_sample_ids:
                continue
            exp_type = pp.experiment_sample_type or ""
            # 女性全进；男性只进"实验样本类型"对应的样本（类型通用：BLOOD/NAIL/HAIR/DBS...）
            for _cs in CaseSample.objects.filter(id__in=pp.case_sample_ids):
                if _cs.role == "MOTHER":
                    passed_ids.add(str(_cs.id))
                elif exp_type and _cs.effective_sample_type == exp_type:
                    passed_ids.add(str(_cs.id))
        excluded_ids = set()
        for b in NipptExtractionBatch.objects.all().prefetch_related("samples"):
            for sp in b.samples.all():
                if not sp.case_sample_ids: continue
                if b.status in ("DRAFT", "IN_PROGRESS"): excluded_ids.update(sp.case_sample_ids)
                elif b.status == "COMPLETED" and sp.qc_status == "PASS": excluded_ids.update(sp.case_sample_ids)
        valid_ids = passed_ids - excluded_ids
        if not valid_ids:
            return Response({"female_count":0,"male_blood_count":0,"male_other_count":0,"total_pending":0,"entries":[]})
        # is_active=True：已被重做取代的失效样本不再进入候选
        qs = CaseSample.objects.filter(id__in=valid_ids, is_active=True).select_related("case","sample").order_by("case__case_number","sample__patient_name")
        groups = {}
        for cs in qs:
            if cs.role == "MOTHER": cat = "FEMALE_BLOOD"
            else:
                if cs.effective_sample_type == "BLOOD": cat = "MALE_BLOOD"
                else: cat = "MALE_OTHER"
            key = (str(cs.case_id), cs.sample.patient_name, cs.sample_source)
            if key not in groups:
                groups[key] = {"case_id":str(cs.case_id),"case_number":cs.case.case_number,
                    "patient_name":cs.sample.patient_name,"role":cs.role,"category":cat,
                    "sample_types":[],"case_sample_ids":[],"test_sample_id":cs.test_sample_id,"receipt_location":cs.receipt_location or "","redo_count":0}
            g = groups[key]
            _rsp = cs.effective_sample_type
            if _rsp and _rsp not in g["sample_types"]: g["sample_types"].append(_rsp)
            g["case_sample_ids"].append(str(cs.id))
            if not g["test_sample_id"]: g["test_sample_id"] = cs.test_sample_id
            if cs.redo_count and cs.redo_count > g["redo_count"]: g["redo_count"] = cs.redo_count
        entries = list(groups.values())
        return Response({"female_count":sum(1 for e in entries if e["category"]=="FEMALE_BLOOD"),
            "male_blood_count":sum(1 for e in entries if e["category"]=="MALE_BLOOD"),
            "male_other_count":sum(1 for e in entries if e["category"]=="MALE_OTHER"),
            "total_pending":len(entries),"entries":entries})

    @action(detail=False, methods=["get"])
    def qc_candidates(self, request):
        """质控候选：已完成前处理、QC 通过、还有剩余血浆管的女性样本。

        搜索支持 姓名 / case 编号 / PT 编号（2026-10-20 修：原先用未导入的 models.Q 直接 500，
        且只看姓名/case，实验室按 PT 搜不到）。
        """
        search = (request.query_params.get("search") or "").strip()
        qs = (NipptPreProcessingSample.objects
              .filter(batch__status="COMPLETED", qc_status="PASS",
                      category="FEMALE_BLOOD", aliquot_tubes__gte=1)
              .select_related("case"))
        if search:
            # PT 编号在 CaseSample 上：先按 PT 反查 case_sample，再用 JSON 重叠筛出对应前处理行
            pt_cs_ids = set(str(x) for x in CaseSample.objects
                            .filter(test_sample_id__icontains=search)
                            .values_list("id", flat=True)[:500])
            cond = Q(patient_name__icontains=search) | Q(case__case_number__icontains=search)
            if pt_cs_ids:
                # 注意：qs 带 select_related("case")，再 .only() 会抛 FieldError → 用独立 queryset 扫 id
                pp_ids = [pk for pk, csids in
                          NipptPreProcessingSample.objects
                          .filter(id__in=qs.values_list("id", flat=True))
                          .values_list("id", "case_sample_ids")
                          if pt_cs_ids & set(str(c) for c in (csids or []))]
                qs = qs.filter(cond | Q(id__in=pp_ids))
            else:
                qs = qs.filter(cond)

        results = [{"id": str(pp.id), "patient_name": pp.patient_name,
                    "case_number": pp.case.case_number,
                    "test_sample_id": (CaseSample.objects.filter(id__in=pp.case_sample_ids)
                                       .first().test_sample_id if pp.case_sample_ids else None),
                    "aliquot_tubes": pp.aliquot_tubes} for pp in qs[:20]]
        return Response({"results": results})

    @action(detail=True, methods=["post"])
    def save_processing(self, request, pk=None):
        batch = self.get_object()
        ed = request.data.get("extraction_data", {})
        if ed:
            batch.extraction_data = ed
            batch.save(update_fields=["extraction_data","updated_at"])
        for sd in request.data.get("samples", []):
            NipptExtractionSample.objects.filter(id=sd.get("id")).update(
                qc_status=sd.get("qc_status","PASS"), qc_note=sd.get("qc_note",""),
                dna_concentration=sd.get("dna_concentration"), elution_volume=sd.get("elution_volume"),
                plasma_volume=sd.get("plasma_volume"), well_position=sd.get("well_position",""),
                extraction_method=sd.get("extraction_method",""), processed_at=timezone.now(), operator=request.user)
        return Response({"message":"Saved"})

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        batch = self.get_object()
        if batch.status == "COMPLETED": return Response({"message":"Already"}, status=400)
        # ── 完成前校验：有样本的侧必须已保存（实验照片+操作人+审核人）──
        ed = batch.extraction_data or {}
        missing = []
        # 实验照片**不再是完成前提**：允许先完成、之后再补传（前端保存时会弹窗提醒）
        if batch.samples.filter(category="FEMALE_BLOOD").exists():
            if not (ed.get("operator_female") and ed.get("reviewer_female")):
                missing.append("女性")
        if batch.samples.filter(category__in=["MALE_BLOOD", "MALE_OTHER"]).exists():
            if not (ed.get("operator_male") and ed.get("reviewer_male")):
                missing.append("男性")
        if missing:
            raise ValidationError(f"请先保存{'、'.join(missing)}实验数据（操作人+审核人）后再完成批次")
        batch.status = "COMPLETED"; batch.save(update_fields=["status","updated_at"])
        advance_batch(batch, "LIBRARY_PREP", request.user, failed_stage="EXTRACTION")
        return Response({"message": f"Completed {batch.samples.count()} samples"})



    def nippt_before_delete(self, request, batch):
        # 提取批次删除：退回被消耗的血浆管数（2026-10-20 起同时补写退回日志，避免审计缺口）
        for sp in batch.samples.all():
            if not sp.source_preprocessing_sample_id:
                continue
            pp = NipptPreProcessingSample.objects.filter(id=sp.source_preprocessing_sample_id).first()
            if pp is None:
                continue
            before = pp.aliquot_tubes
            NipptPreProcessingSample.objects.filter(id=pp.id).update(aliquot_tubes=F("aliquot_tubes") + 1)
            try:
                from .models import NipptPlasmaTubeLog as _TubeLog
                _TubeLog.objects.create(
                    case=pp.case,
                    case_sample_id=((pp.case_sample_ids or [None])[0]),
                    before_count=before, after_count=before + 1,
                    reason=("质控退回" if getattr(sp, "is_qc", False) else "提取退回"),
                    batch_number=batch.batch_number, operator=request.user,
                )
            except Exception as _ex:
                print("[tube-log] revert log failed:", _ex)
        return None

    # destroy 由 NipptBatchDeleteMixin 提供（回退到 PRE_PROCESSING）


# ══════════════════════════════════════════
# NIPPT Library ViewSet (文库构建)
# ══════════════════════════════════════════

from .serializers import (
    NipptLibraryBatchListSerializer, NipptLibraryBatchDetailSerializer,
    NipptLibraryBatchCreateSerializer, NipptLibrarySampleSerializer,
    NipptPoolingBatchListSerializer, NipptPoolingBatchDetailSerializer,
    NipptPoolingBatchCreateSerializer, NipptPoolingSampleSerializer,
    NipptHybSeqBatchListSerializer, NipptHybSeqBatchDetailSerializer,
    NipptHybSeqBatchCreateSerializer, NipptHybSeqSampleSerializer,
)

def _lib_tsid(ls):
    """建库样本的 test_sample_id：取 case_sample_ids 第一条的 CaseSample.test_sample_id。"""
    try:
        if ls.case_sample_ids:
            cs = CaseSample.objects.filter(id=ls.case_sample_ids[0]).first()
            if cs:
                return cs.test_sample_id or ""
    except Exception:
        pass
    return ""


def _nippt_log_library_conc_changes(batch, user):
    """建库「浓度板」改了浓度，但 Pooling 批次里已经存过浓度 → 在 pooling_data.conc_log 记一条。

    规则（用户 2026-11-06）：Pooling 已填的值为准，不覆盖；只记录变更便于追溯。
    """
    from .models import CaseSample, NipptPoolingBatch, NipptPoolingSample

    ld = batch.library_data or {}
    conc_by_pt = {}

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
                    conc_by_pt[vg] = float(c)

    def any_plate(val):
        if not val:
            return
        if (isinstance(val, list) and val and isinstance(val[0], list)
                and val[0] and isinstance(val[0][0], list)):
            for g in val:
                take(g)
        else:
            take(val)

    for k in ("xiamen_plates", "xiamen_plate", "female_plates", "female_plate",
              "male_plates", "male_plate"):
        any_plate(ld.get(k))
    if not conc_by_pt:
        return 0

    case_ids = set(batch.samples.values_list("case_id", flat=True))
    if not case_ids:
        return 0

    # Pooling 样本 → 所属批次
    ps_rows = list(NipptPoolingSample.objects.filter(case_id__in=case_ids)
                   .values("id", "case_sample_ids", "batch_id"))
    if not ps_rows:
        return 0

    cs_ids = [cid for r in ps_rows for cid in (r["case_sample_ids"] or [])]
    pt_by_cs = {}
    for cid, pt in CaseSample.objects.filter(id__in=cs_ids).values_list("id", "test_sample_id"):
        if pt:
            pt_by_cs[str(cid)] = pt

    by_batch = {}
    for r in ps_rows:
        pt = next((pt_by_cs.get(str(cid)) for cid in (r["case_sample_ids"] or [])
                   if pt_by_cs.get(str(cid))), None)
        if not pt:
            continue
        new_c = conc_by_pt.get(pt)
        if new_c is None:
            continue
        by_batch.setdefault(str(r["batch_id"]), []).append((str(r["id"]), pt, new_c))

    changed = 0
    now_iso = timezone.now().isoformat()
    uname = getattr(user, "username", "") or ""
    for bid, items in by_batch.items():
        pb = NipptPoolingBatch.objects.filter(id=bid).first()
        if not pb:
            continue
        pd = pb.pooling_data or {}
        row_conc = {str(x.get("id")): x.get("concentration")
                    for x in (pd.get("rows") or []) if isinstance(x, dict)}
        log = list(pd.get("conc_log") or [])
        dirty = False
        for ps_id, pt, new_c in items:
            old_c = row_conc.get(ps_id)
            if old_c in (None, ""):
                continue                      # Pooling 没填 → 下次会直接带入，无需记录
            try:
                same = abs(float(old_c) - float(new_c)) < 1e-9
            except (TypeError, ValueError):
                same = False
            if same:
                continue
            log.append({"pt": pt, "old": old_c, "new": new_c, "at": now_iso, "by": uname})
            dirty = True
            changed += 1
        if dirty:
            pd["conc_log"] = log[-100:]
            pb.pooling_data = pd
            pb.save(update_fields=["pooling_data", "updated_at"])
    return changed


class NipptLibraryViewSet(NipptPhotosMixin, NipptBatchDeleteMixin, viewsets.ModelViewSet):
    @action(detail=False, methods=["get"], url_path="reagent_defaults")
    def reagent_defaults(self, request):
        """纯化磁珠 / 定量试剂：按地区取「该地区最近一次填过」的批号+有效期。

        2026-11-09 用户要求：这两种试剂名称固定，只需批号/有效期；
        新建批次时默认带出该地区上一批（往前找最近一次填过的）的值。
        返回 {"XIAMEN": {"beads": {...}, "quant": {...}}, "HONGKONG": {...}, "": {...}}
        """
        from .models import NipptLibraryBatch

        qs = list(NipptLibraryBatch.objects
                  .order_by("-updated_at")
                  .only("id", "batch_number", "library_data", "updated_at")
                  .prefetch_related("samples")[:500])
        region_of = _nippt_batch_region_map(qs)
        out = {"XIAMEN": {}, "HONGKONG": {}, "": {}}
        for b in qs:
            ld = b.library_data or {}
            reg = str(ld.get("region") or "").strip().upper() or region_of.get(str(b.id), "")
            bucket = out.setdefault(reg if reg in ("XIAMEN", "HONGKONG") else "", {})
            for key, lot_key, exp_key in (
                ("beads", "beads_lot", "beads_expiry"),
                ("quant", "quant_lot", "quant_expiry"),
            ):
                if key in bucket:
                    continue
                lot = str(ld.get(lot_key) or "").strip()
                exp = str(ld.get(exp_key) or "").strip()
                if lot or exp:
                    bucket[key] = {
                        "lot": lot,
                        "expiry": exp,
                        "batch_number": b.batch_number,
                        "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                    }
        return Response(out)

    @action(detail=False, methods=["get"], url_path="device_defaults")
    def device_defaults(self, request):
        """文库构建设备：按地区（厦门/香港）分组取「该地区最近一次保存」的设备号。

        2026-11-09 用户要求：
        · 厦门 打断仪 YSFH-EI-049；PCR仪 YSFH-EI-024-08/05/12/07（可多选）；Qubit YSFH-EI-021-04
        · 香港 PCR仪 VBL-THC-01~04（可多选）；Qubit VBL-QB-03（无打断仪）
        男女各一套 → key 带 _female / _male；多选值用「、」拼接。
        地区取 library_data.region，缺省按样本签收地推。
        """
        from .models import NipptLibraryBatch

        qs = list(NipptLibraryBatch.objects
                  .order_by("-updated_at")
                  .only("id", "batch_number", "library_data", "updated_at")
                  .prefetch_related("samples")[:500])
        region_of = _nippt_batch_region_map(qs)
        out = {"XIAMEN": {}, "HONGKONG": {}, "": {}}
        for b in qs:
            ld = b.library_data or {}
            reg = str(ld.get("region") or "").strip().upper() or region_of.get(str(b.id), "")
            bucket = out.setdefault(reg if reg in ("XIAMEN", "HONGKONG") else "", {})
            # 2026-11-13：地区与设备号前缀校验，防止历史脏值继续被带出
            # （香港设备 VBL-*、厦门设备 YSFH-*；不确定的桶不做限制）
            _want = {"XIAMEN": "YSFH-", "HONGKONG": "VBL-"}.get(reg, "")
            for side in ("female", "male"):
                for key in ("dev_stopper", "dev_pcr", "dev_qubit"):
                    k = "%s_%s" % (key, side)
                    if k in bucket:
                        continue
                    val = str(ld.get(k) or "").strip()
                    if val and _want and _want not in val.upper():
                        continue
                    if val:
                        bucket[k] = {
                            "no": val,
                            "batch_number": b.batch_number,
                            "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                        }
        return Response(out)


    nippt_stage = "LIBRARY_PREP"

    photos_namespace = "nippt_library"
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    search_fields = ["batch_number"]
    ordering_fields = ["created_at", "batch_number"]

    def get_queryset(self):
        return NipptLibraryBatch.objects.prefetch_related("samples").all()

    def get_serializer_class(self):
        if self.action == "list": return NipptLibraryBatchListSerializer
        if self.action == "create": return NipptLibraryBatchCreateSerializer
        return NipptLibraryBatchDetailSerializer

    @action(detail=False, methods=["get"])
    def pending(self, request):
        passed_ids = set()
        id2es = {}
        exp_type_map = {}
        for es in NipptExtractionSample.objects.filter(batch__status="COMPLETED", qc_status="PASS"):
            if es.case_sample_ids:
                for cid in es.case_sample_ids:
                    passed_ids.add(cid); id2es[cid] = es
                    exp_type = es.experiment_sample_type or ""
                    if exp_type:
                        exp_type_map[cid] = exp_type
        excluded_ids = set()
        for b in NipptLibraryBatch.objects.all().prefetch_related("samples"):
            for sp in b.samples.all():
                if not sp.case_sample_ids: continue
                if b.status in ("DRAFT","IN_PROGRESS"): excluded_ids.update(sp.case_sample_ids)
                elif b.status=="COMPLETED" and sp.qc_status=="PASS": excluded_ids.update(sp.case_sample_ids)
        valid_ids = passed_ids - excluded_ids
        if not valid_ids:
            return Response({"female_count":0,"male_blood_count":0,"male_other_count":0,"total_pending":0,"entries":[]})
        # is_active=True：已被重做取代的失效样本不再进入候选
        qs = CaseSample.objects.filter(id__in=valid_ids, is_active=True).select_related("case","sample").order_by(Length("case__pt_number"), "case__pt_number", "sample__patient_name")
        groups = {}
        for cs in qs:
            es = id2es.get(str(cs.id))
            if cs.role == "MOTHER": cat = "FEMALE_BLOOD"
            elif cs.effective_sample_type == "BLOOD": cat = "MALE_BLOOD"
            else: cat = "MALE_OTHER"
            key = (str(cs.case_id), cs.sample.patient_name, cs.sample_source)
            if key not in groups:
                groups[key] = {"case_id":str(cs.case_id),"case_number":cs.case.case_number,
                    "patient_name":cs.sample.patient_name,"role":cs.role,"category":cat,
                    "sample_types":[],"case_sample_ids":[],"test_sample_id":cs.test_sample_id,
                    "receipt_location":cs.receipt_location or "",
                    "dna_concentration":es.dna_concentration if es else None,
                    "extraction_sample_id":str(es.id) if es else None}
            g = groups[key]
            _rsp = cs.effective_sample_type
            if _rsp and _rsp not in g["sample_types"]: g["sample_types"].append(_rsp)
            g["case_sample_ids"].append(str(cs.id))
            if not g["test_sample_id"]: g["test_sample_id"] = cs.test_sample_id
        entries = list(groups.values())

        # ── QC 分支（2026-10-20）：质控样本单独成行，不参与 case 分组/统计 ──
        _used_qc = set(x for x in NipptLibrarySample.objects.filter(is_qc=True)
                       .values_list("source_extraction_sample_id", flat=True) if x)
        for _es in (NipptExtractionSample.objects
                    .filter(is_qc=True, batch__status="COMPLETED", qc_status="PASS")
                    .exclude(id__in=_used_qc).select_related("case")):
            _tid = None
            _cs = None
            if _es.case_sample_ids:
                _cs = CaseSample.objects.filter(id=_es.case_sample_ids[0]).first()
                _tid = _cs.test_sample_id if _cs else None
            # 2026-12-08：同 Pooling —— QC 行沿用来源样本的签收地
            _loc = (_cs.receipt_location or "") if _cs else ""
            if not _loc:
                _loc = (CaseSample.objects.filter(case_id=_es.case_id)
                        .exclude(receipt_location="")
                        .values_list("receipt_location", flat=True).first() or "")
            entries.append({
                "case_id": str(_es.case_id), "case_number": "QC",
                "patient_name": _es.patient_name, "role": "MOTHER", "category": "FEMALE_BLOOD",
                "sample_types": [], "case_sample_ids": _es.case_sample_ids or [],
                "test_sample_id": ((_tid + "-QC") if _tid and not str(_tid).endswith("-QC") else _tid),
                "receipt_location": _loc, "dna_concentration": _es.dna_concentration,
                "extraction_sample_id": str(_es.id), "is_qc": True, "qc_source_id": str(_es.id),
            })
        return Response({"female_count":sum(1 for e in entries if e["category"]=="FEMALE_BLOOD"),
            "male_blood_count":sum(1 for e in entries if e["category"]=="MALE_BLOOD"),
            "male_other_count":sum(1 for e in entries if e["category"]=="MALE_OTHER"),
            "total_pending":len(entries),"entries":entries})

    @action(detail=True, methods=["get"], url_path="extraction-order")
    def extraction_order(self, request, pk=None):
        """按提取板的物理顺序列出本建库批次的样本（供「提取顺序填入」用）。

        只读，不改任何数据。规则与提取模块 buildMagneticPlates 一致：
        · 磁棒法：每块板只用 1 列、7 列（各 8 行 A-H），plate_skip_coords 里的孔为 SKIP
        · 手工法等其他：A1..H1、A2..H2 … 列优先
        · 提取批次之间按 created_at 先后；批次内 plate_layout（拖过位置）优先，否则按规则排
        · 整列没有有效样本（全是 SKIP / 不在本建库批次）→ 不占一列（用户 2026-10-30 确认）
        返回 { female: {columns:[{plate,col,cells:[{well,sample(s)|skip|empty}]}], ...}, male: {...},
               missing: [本批次样本但找不到提取记录的] }
        """
        ROWS8 = ["A", "B", "C", "D", "E", "F", "G", "H"]
        batch = self.get_object()
        lib_samples = list(batch.samples.select_related("case").all())

        # 建库样本 → 提取样本
        es_ids = [str(x.source_extraction_sample_id) for x in lib_samples
                  if x.source_extraction_sample_id]
        es_map = {str(e.id): e for e in NipptExtractionSample.objects.filter(id__in=es_ids)}
        lib_by_es = {}
        for ls in lib_samples:
            if ls.source_extraction_sample_id and str(ls.source_extraction_sample_id) in es_map:
                lib_by_es[str(ls.source_extraction_sample_id)] = ls
        missing = [{"sample_id": str(ls.id), "test_sample_id": _lib_tsid(ls),
                    "patient_name": ls.patient_name, "category": ls.category}
                   for ls in lib_samples
                   if not ls.source_extraction_sample_id
                   or str(ls.source_extraction_sample_id) not in es_map]

        # 按提取批次分组（时间先后）
        ex_batches = {}
        for e in es_map.values():
            ex_batches.setdefault(str(e.batch_id), []).append(e)
        ordered_batches = sorted(
            NipptExtractionBatch.objects.filter(id__in=list(ex_batches.keys())),
            key=lambda b: (b.created_at, b.batch_number),
        )

        out = {"female": {"columns": []}, "male": {"columns": []}, "missing": missing,
               "batches": [b.batch_number for b in ordered_batches]}

        for ex_b in ordered_batches:
            ed = ex_b.extraction_data or {}
            es_list = sorted(ex_batches[str(ex_b.id)], key=lambda e: (e.created_at, e.patient_name))
            for side in ("female", "male"):
                side_es = [e for e in es_list
                           if (e.category == "FEMALE_BLOOD") == (side == "female")]
                if not side_es:
                    continue
                sec = ed.get(side) or {}
                method = (sec.get("method") or "").upper()
                layout = sec.get("plate_layout") or {}
                skip_raw = sec.get("plate_skip_coords") or {}
                skip_sets = {}
                for pk_, sv in skip_raw.items():
                    try:
                        pidx = int(pk_)
                    except (TypeError, ValueError):
                        continue
                    skip_sets[pidx] = {str(w).strip().upper() for w in str(sv or "").split(",")
                                       if str(w).strip()}
                magnetic = method in ("MAGNETIC_ROD", "")   # 空=旧数据，按磁棒口径（两列）
                plate_cols = (1, 7) if magnetic else tuple(range(1, 13))

                # ① plate_layout 优先：**按提取板上的真实孔位**摆放（用户 2026-11-10）
                #    原来只在「layout 覆盖的样本集合 == 本批次该侧样本集合」时才用 layout，
                #    一旦建库批次只挑了提取批次的一部分样本，就退化成「按顺序往 A1、B1… 塞」，
                #    导致样本既丢了原列也丢了原行（PT72509H 原来在 A1，被排到 D1）。
                #    现在：layout 里有的样本 → 用它原来的孔位；不在 layout 里的 → 再按规则补空孔。
                well_map = {}
                plate_count = 0
                placed_ids = set()
                used_wells = set()
                for pkey, m in layout.items():
                    try:
                        pidx = int(pkey)
                    except (TypeError, ValueError):
                        continue
                    for well, sid in (m or {}).items():
                        if not sid:
                            continue
                        wk = (pidx, str(well).upper())
                        well_map[wk] = str(sid)
                        used_wells.add(wk)
                        if str(sid) in lib_by_es:
                            placed_ids.add(str(sid))
                    plate_count = max(plate_count, pidx + 1)

                # ② layout 里没有的本批样本（无排板记录的）→ 按规则补进空孔
                rest = [e for e in side_es if str(e.id) not in placed_ids
                        and str(e.id) not in {v for v in well_map.values()}]
                if rest:
                    k = 0
                    pidx = 0
                    while k < len(rest) and pidx < 96:
                        for c in plate_cols:
                            for r in ROWS8:
                                wk = (pidx, "%s%d" % (r, c))
                                if wk in used_wells or wk[1] in skip_sets.get(pidx, set()):
                                    continue
                                if k < len(rest):
                                    well_map[wk] = str(rest[k].id)
                                    used_wells.add(wk)
                                    placed_ids.add(str(rest[k].id))
                                    k += 1
                        pidx += 1
                    plate_count = max(plate_count, pidx)

                # ③ 转成列序列（列内 A..H），整列无有效样本则不占位
                for pidx in range(max(plate_count, 0)):
                    for c in plate_cols:
                        cells = []
                        has = False
                        for r in ROWS8:
                            well = "%s%d" % (r, c)
                            sid = well_map.get((pidx, well))
                            ls = lib_by_es.get(sid) if sid else None
                            if ls is not None:
                                cells.append({"well": well, "sample": {
                                    "id": str(ls.id),
                                    "test_sample_id": _lib_tsid(ls),
                                    "patient_name": ls.patient_name,
                                    "is_qc": bool(ls.is_qc),
                                    "category": ls.category,
                                }})
                                has = True
                            elif well in skip_sets.get(pidx, set()):
                                cells.append({"well": well, "skip": True})
                            else:
                                cells.append({"well": well, "empty": True})
                        if has:
                            out[side]["columns"].append({
                                "batch": ex_b.batch_number,
                                "plate": pidx + 1,
                                "col": c,
                                "cells": cells,
                            })

        for side in ("female", "male"):
            out[side]["total_columns"] = len(out[side]["columns"])
        return Response(out)

    @action(detail=True, methods=["post"])
    def save_processing(self, request, pk=None):
        batch = self.get_object()
        ed = request.data.get("library_data", {})
        if ed:
            batch.library_data = ed; batch.save(update_fields=["library_data","updated_at"])
        for sd in request.data.get("samples", []):
            NipptLibrarySample.objects.filter(id=sd.get("id")).update(
                qc_status=sd.get("qc_status","PASS"), qc_note=sd.get("qc_note",""),
                processed_at=timezone.now(), operator=request.user)
        # 2026-11-06：浓度板改浓度、而 Pooling 已存过浓度 → 记一条变更（Pooling 值不被覆盖）
        try:
            _nippt_log_library_conc_changes(batch, request.user)
        except Exception as _ex:
            print("[conc-log] failed:", _ex)
        return Response({"message":"Saved"})

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        batch = self.get_object()
        if batch.status == "COMPLETED": return Response({"message":"Already"}, status=400)
        batch.status = "COMPLETED"; batch.save(update_fields=["status","updated_at"])
        advance_batch(batch, "POOLING", request.user, failed_stage="LIBRARY_PREP")
        return Response({"message": f"Completed {batch.samples.count()} samples"})

    # destroy 由 NipptBatchDeleteMixin 提供



class NipptPoolingViewSet(NipptBatchDeleteMixin, viewsets.ModelViewSet):
    @action(detail=False, methods=["get"], url_path="device_defaults")
    def device_defaults(self, request):
        """文库定量 / Pooling 的设备：取全库最近一次填过的浓缩仪。

        2026-11-09 用户要求：这步不区分实验室（签收地不影响设备），
        只有浓缩仪一项，可多选 → {"concentrator": {"no": "036-01、036-02（常用）", ...}}
        """
        from .models import NipptPoolingBatch

        for b in (NipptPoolingBatch.objects.order_by("-updated_at")
                  .only("batch_number", "pooling_data", "updated_at")[:300]):
            pd = b.pooling_data or {}
            val = str(pd.get("dev_concentrator") or "").strip()
            if val:
                return Response({"concentrator": {
                    "no": val,
                    "batch_number": b.batch_number,
                    "saved_at": b.updated_at.isoformat() if b.updated_at else None,
                }})
        return Response({})


    nippt_stage = "POOLING"
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    search_fields = ["batch_number"]
    ordering_fields = ["created_at", "batch_number"]

    def get_queryset(self):
        return NipptPoolingBatch.objects.prefetch_related("samples").all()

    def get_serializer_class(self):
        if self.action == "list": return NipptPoolingBatchListSerializer
        if self.action == "create": return NipptPoolingBatchCreateSerializer
        return NipptPoolingBatchDetailSerializer

    @action(detail=False, methods=["get"])
    def pending(self, request):
        passed_ids = set()
        for ls in NipptLibrarySample.objects.filter(batch__status="COMPLETED", qc_status="PASS"):
            if ls.case_sample_ids:
                for cid in ls.case_sample_ids:
                    passed_ids.add(cid)
        excluded_ids = set()
        for b in NipptPoolingBatch.objects.all().prefetch_related("samples"):
            for sp in b.samples.all():
                if not sp.case_sample_ids: continue
                if b.status in ("DRAFT","IN_PROGRESS"): excluded_ids.update(sp.case_sample_ids)
                # 2026-10-16（用户口径）：已完成批次里的样本，无论 PASS/FAIL 都算"这一轮做过了"。
                # FAIL 的要重做/重采（会生成 _R2/_R5/HB 等新样本行），旧行不应再回候选。
                elif b.status=="COMPLETED": excluded_ids.update(sp.case_sample_ids)
        valid_ids = passed_ids - excluded_ids
        if not valid_ids:
            return Response({"female_count":0,"male_blood_count":0,"male_other_count":0,"total_pending":0,"entries":[]})
        # is_active=True：已被重做取代的失效样本不再进入候选
        qs = CaseSample.objects.filter(id__in=valid_ids, is_active=True).select_related("case","sample").order_by("case__case_number","sample__patient_name")
        groups = {}
        for cs in qs:
            if cs.role == "MOTHER": cat = "FEMALE_BLOOD"
            else:
                if cs.effective_sample_type == "BLOOD": cat = "MALE_BLOOD"
                else: cat = "MALE_OTHER"
            key = (str(cs.case_id), cs.sample.patient_name, cs.sample_source)
            if key not in groups:
                groups[key] = {"case_id":str(cs.case_id),"case_number":cs.case.case_number,
                    "patient_name":cs.sample.patient_name,"role":cs.role,"category":cat,
                    "expected_completion": cs.case.expected_completion.isoformat() if cs.case.expected_completion else "",
                    "sample_types":[],"case_sample_ids":[],"test_sample_id":cs.test_sample_id,"receipt_location":cs.receipt_location or ""}
            g = groups[key]
            _rsp = cs.effective_sample_type
            if _rsp and _rsp not in g["sample_types"]: g["sample_types"].append(_rsp)
            g["case_sample_ids"].append(str(cs.id))
            if not g["test_sample_id"]: g["test_sample_id"] = cs.test_sample_id
        entries = list(groups.values())

        # ── QC 分支：建库批次里的质控行单独进 Pooling ──
        _used_qc = set(x for x in NipptPoolingSample.objects.filter(is_qc=True)
                       .values_list("source_library_sample_id", flat=True) if x)
        for _ls in (NipptLibrarySample.objects
                    .filter(is_qc=True, batch__status="COMPLETED", qc_status="PASS")
                    .exclude(id__in=_used_qc)):
            _tid = None
            _cs = None
            if _ls.case_sample_ids:
                _cs = CaseSample.objects.filter(id=_ls.case_sample_ids[0]).first()
                _tid = _cs.test_sample_id if _cs else None
            # 2026-12-08：QC 行必须有签收地（沿用来源样本的），否则一按地点筛选 QC 就消失
            _loc = (_cs.receipt_location or "") if _cs else ""
            if not _loc:
                _loc = (CaseSample.objects.filter(case_id=_ls.case_id)
                        .exclude(receipt_location="")
                        .values_list("receipt_location", flat=True).first() or "")
            entries.append({
                "case_id": str(_ls.case_id), "case_number": "QC",
                "patient_name": _ls.patient_name, "role": "MOTHER", "category": "FEMALE_BLOOD",
                "sample_types": [], "case_sample_ids": _ls.case_sample_ids or [],
                "test_sample_id": ((_tid + "-QC") if _tid and not str(_tid).endswith("-QC") else _tid),
                "receipt_location": _loc, "is_qc": True, "qc_source_id": str(_ls.id),
            })
        return Response({"female_count":sum(1 for e in entries if e["category"]=="FEMALE_BLOOD"),
            "male_blood_count":sum(1 for e in entries if e["category"]=="MALE_BLOOD"),
            "male_other_count":sum(1 for e in entries if e["category"]=="MALE_OTHER"),
            "total_pending":len(entries),"entries":entries})

    @action(detail=True, methods=["post"])
    def save_processing(self, request, pk=None):
        batch = self.get_object()
        pd = request.data.get("pooling_data", {})
        if pd: batch.pooling_data = pd; batch.save(update_fields=["pooling_data","updated_at"])
        for sd in request.data.get("samples", []):
            NipptPoolingSample.objects.filter(id=sd.get("id")).update(
                qc_status=sd.get("qc_status","PASS"), qc_note=sd.get("qc_note",""),
                processed_at=timezone.now(), operator=request.user)
        return Response({"message":"Saved"})

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        batch = self.get_object()
        if batch.status == "COMPLETED": return Response({"message":"Already"}, status=400)
        # 2026-12-28：产量淘汰（<300ng）的样本 QC 默认留空，必须人工选 PASS/FAIL 才能完成批次。
        # 否则空 QC 会被 advance_batch 当非 PASS 处理（或误判），前端也会拦但 API 必须同口径。
        _pending = batch.samples.filter(is_qc=False).exclude(qc_status__in=["PASS", "FAIL"])
        if _pending.exists():
            _labels = []
            for _sp in _pending[:8]:
                _cid = (_sp.case_sample_ids or [None])[0]
                _pt = (CaseSample.objects.filter(id=_cid).values_list("test_sample_id", flat=True).first()
                       if _cid else None)
                _labels.append(_pt or _sp.patient_name or str(_sp.id)[:8])
            return Response({"detail": "还有 %d 个样本未选择 QC（产量淘汰的请手动选 PASS/FAIL 后再完成）：%s%s" % (
                _pending.count(), "、".join(_labels), "…" if _pending.count() > 8 else "")},
                status=400)
        batch.status = "COMPLETED"; batch.save(update_fields=["status","updated_at"])
        advance_batch(batch, "HYB_SEQ", request.user, failed_stage="POOLING")
        return Response({"message": f"Completed {batch.samples.count()} samples"})

    # destroy 由 NipptBatchDeleteMixin 提供（回退阶段）


# ── 2026-12-18：杂交及测序「试剂」批号/有效期记忆（按 类别(+试剂盒) 分桶）──
HYB_FIXED_REAGENT_CATS = ("probe", "blocker", "quant")            # 名称固定 → 单槽
HYB_KIT_REAGENT_CATS = (("hyb", "hyb_kit"), ("seq", "sequencing_kit"))  # 有试剂盒下拉 → 按盒分桶
HYB_REAGENT_CATS = ("probe", "blocker", "hyb", "seq", "quant")
HYB_REAGENT_DATA_KEYS = (["hyb_kit", "sequencing_kit"]
                         + ["reagent_%s_%s" % (c, f) for c in HYB_REAGENT_CATS for f in ("lot", "expiry")])


def _hyb_reagent_slot(sd, cat):
    sd = sd or {}
    return {"lot": str(sd.get("reagent_%s_lot" % cat) or "").strip(),
            "expiry": str(sd.get("reagent_%s_expiry" % cat) or "").strip()}


def update_hyb_reagent_memory(sd, user=None):
    """保存批次且试剂值有变化时：把本次选中的盒子 + 3 个固定类的 批号/有效期 合并进记忆表。

    只覆盖「本次选中的试剂盒」那个桶，其它盒子的历史槽位保留；空串也是一次有效修改（清空生效）。
    """
    mem = NipptHybSeqReagentMemory.objects.filter(pk=1).first()
    if mem is None:
        mem = NipptHybSeqReagentMemory(pk=1, data={})
    data = dict(mem.data or {})
    for c in HYB_FIXED_REAGENT_CATS:
        data[c] = _hyb_reagent_slot(sd, c)
    for cat, kit_key in HYB_KIT_REAGENT_CATS:
        kit = str((sd or {}).get(kit_key) or "").strip()
        if kit:
            slot = dict(data.get(cat) or {})
            slot[kit] = _hyb_reagent_slot(sd, cat)
            data[cat] = slot
    mem.data = data
    mem.updated_by = getattr(user, "username", "") or ""
    mem.save()
    return mem


class NipptHybSeqViewSet(NipptBatchDeleteMixin, viewsets.ModelViewSet):
    nippt_stage = "HYB_SEQ"

    @action(detail=False, methods=["get"], url_path="reagent_defaults")
    def reagent_defaults(self, request):
        """杂交及测序 试剂记忆（2026-12-18 重写）：按 类别(+试剂盒) 记的 批号/有效期。

        不再从历史批次反推 —— 直接读 NipptHybSeqReagentMemory（单行）；
        写入在 save_processing（试剂值有变化才写）。
        返回 {"slots": {"probe": {lot,expiry}, "blocker": ..., "quant": ...,
                        "hyb": {"<kit>": {lot,expiry}}, "seq": {"<kit>": {...}}},
              "updated_at": ..., "updated_by": ...}
        """
        mem = NipptHybSeqReagentMemory.objects.filter(pk=1).first()
        if mem is None:
            return Response({"slots": {}, "updated_at": None, "updated_by": ""})
        return Response({"slots": mem.data or {}, "updated_at": mem.updated_at,
                         "updated_by": mem.updated_by})
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    search_fields = ["batch_number"]
    ordering_fields = ["created_at", "batch_number"]

    def get_queryset(self):
        return NipptHybSeqBatch.objects.prefetch_related("samples").all()

    def get_serializer_class(self):
        if self.action == "list": return NipptHybSeqBatchListSerializer
        if self.action == "create": return NipptHybSeqBatchCreateSerializer
        return NipptHybSeqBatchDetailSerializer

    @action(detail=False, methods=["get"])
    def pending_mixes(self, request):
        used_mix_ids = set()
        for hb in NipptHybSeqBatch.objects.all():
            for mid in hb.hyb_seq_data.get("mix_ids", []):
                used_mix_ids.add(mid)
        mixes = []
        for pb in NipptPoolingBatch.objects.filter(status="COMPLETED").prefetch_related("samples"):
            if not pb.pooling_data: continue
            pd = pb.pooling_data
            rows = pd.get("rows",[])
            groups = pd.get("manual_alloc") or []
            # 与「写杂交」共用同一套分配：mix 个数/结构与 Pooling 页一致（manual_alloc），
            # 但每组只统计实际会进杂交的 PASS 样本（FAIL 样本停在 Pooling 不进下一步）
            from .serializers import nippt_pool_mix_lanes, nippt_pool_mix_groups
            lanes = nippt_pool_mix_lanes(pb, pd)
            _targets = nippt_pool_mix_groups(pb, pd)
            _failed_total = pb.samples.filter(qc_status="FAIL").count()
            # 2026-11-05：每个 mix 的「计划样本数」—— 手动分组（rows[].mixOverride）优先，
            # 没有手动分组时才用均摊目标。
            # 原来一律用均摊目标 → 操作员手动把样本挪到别的 mix 后，少的那个 mix 会被
            # 当成「失败样本」，弹窗里显示成「N 个失败样本未进入杂交测序」（实际 0 个 FAIL）。
            _override_cnt = [0] * len(lanes)
            for _r in rows:
                try:
                    _mo = int(_r.get("mixOverride") or 0)
                except (TypeError, ValueError):
                    _mo = 0
                if 1 <= _mo <= len(lanes):
                    _override_cnt[_mo - 1] += 1

            for gi, (f_list, m_list) in enumerate(lanes):
                mid = f"{pb.id}_{gi}"
                if mid in used_mix_ids: continue
                nf, nm = len(f_list), len(m_list)
                _tgt = _targets[gi] if gi < len(_targets) else {}
                _target_total = int(_tgt.get("female", 0) or 0) + int(_tgt.get("male", 0) or 0)
                # 手动分组时以「手动分到本 mix 的样本数」为计划数，差额才是真的没进来（FAIL/剔除）
                _planned_total = _override_cnt[gi] if any(_override_cnt) else _target_total
                _missing = max(0, _planned_total - (nf + nm))
                mixes.append({
                    "id": mid,
                    "pooling_batch_id": str(pb.id),
                    "pooling_batch_number": pb.batch_number,
                    "mix_name": f"{pb.batch_number}-mix{gi+1}",
                    "female": nf,
                    "male": nm,
                    "data_amount": (nf*2 + nm*1),
                    # 该 mix 相对于 Pooling 分组目标少掉的样本数（因质检失败未进入杂交）
                    "missing": _missing,
                    "planned_total": _planned_total,
                    "target_total": _target_total,
                    "pooling_failed_total": _failed_total,
                })
        return Response({"mixes": mixes})

    @action(detail=True, methods=["post"])
    def save_processing(self, request, pk=None):
        batch = self.get_object()
        sd = request.data.get("hyb_seq_data", {})
        # 保留创建时的元数据键（前端保存 payload 不含，防被清空）
        old = batch.hyb_seq_data or {}
        for k in ("mix_ids", "mix_sources", "pooling_batch_id", "pooling_batch_ids", "chip_number", "chip", "read_type"):
            if k not in sd and k in old:
                sd[k] = old[k]
        # 2026-12-18：试剂（批号/有效期）真的变了才更新「试剂记忆」；只改别的字段不动记忆
        reagents_changed = any(str(old.get(k) or "").strip() != str(sd.get(k) or "").strip()
                               for k in HYB_REAGENT_DATA_KEYS)
        if sd: batch.hyb_seq_data = sd; batch.save(update_fields=["hyb_seq_data","updated_at"])
        if sd and reagents_changed:
            update_hyb_reagent_memory(sd, request.user)
        return Response({"message":"Saved"})

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        batch = self.get_object()
        if batch.status == "COMPLETED": return Response({"message":"Already"}, status=400)
        batch.status = "COMPLETED"; batch.save(update_fields=["status","updated_at"])
        advance_batch(batch, "BIOINFO", request.user, failed_stage="HYB_SEQ")
        return Response({"message": f"Completed {batch.samples.count()} samples"})

    # destroy 由 NipptBatchDeleteMixin 提供（回退阶段）


from .models import NipptBioinfoBatch, NipptBioinfoSample, NipptBioinfoPair
from .serializers import (
    NipptBioinfoBatchListSerializer, NipptBioinfoBatchDetailSerializer,
    NipptBioinfoBatchCreateSerializer, NipptBioinfoPairSerializer,
    NipptBioinfoSampleSerializer,
)


# ── NIPPT 生信：模板结果字母 ↔ 库内枚举 ↔ CPI 派生规则 ──
# 模板里 auto_result / result 两列都用字母；库内 result 仍是 INCLUSION/EXCLUSION/INCONCLUSIVE
NIPPT_RESULT_LETTER = {"INCLUSION": "Y", "EXCLUSION": "N", "INCONCLUSIVE": "O"}
NIPPT_LETTER_RESULT = {
    "Y": "INCLUSION", "N": "EXCLUSION", "O": "INCONCLUSIVE",
    # 中文（人工填 result 时常用；与页面下拉文案一致）
    "支持": "INCLUSION", "不支持": "EXCLUSION", "临界": "INCONCLUSIVE", "亲缘临界": "INCONCLUSIVE",
    # 兼容旧模板（字母约定启用前下载的那批用全称）
    "INCLUSION": "INCLUSION", "EXCLUSION": "EXCLUSION", "INCONCLUSIVE": "INCONCLUSIVE",
}


def nippt_pipeline_parse_name(h_val, w_val):
    """从管线文件名解析 (父方 PT 号, 父标签, 母方 PT 号)。

    例：H='H_chip7028_020_PT71839H.unif', W='W_chip7028_006_PT71839W.unif'
        → ('PT71839', 'H', 'PT71839')
    解析不出 PT 号时返回 ('', '', '')。
    """
    import re as _re

    def _pt(s):
        m = _re.search(r"PT\s*(\d+)", str(s or ""), _re.I)
        return ("PT" + m.group(1)) if m else ""

    h = str(h_val or "")
    m = _re.search(r"PT\s*(\d+)\s*([A-Za-z0-9]*)", h, _re.I)
    pt_h = ("PT" + m.group(1)) if m else ""
    label = (m.group(2) or "").upper() if m else ""
    return pt_h, label, _pt(w_val)


def nippt_father_label_ord(label):
    """疑父标签 → 「第几个疑父」序号：H/HA=1、HB=2、HC=3…（无法判定返回 0）。

    为什么要归一化：LIMS 里只有 1 个疑父时编号是 `PT123H`，有 2 个时是 `PT123HA` / `PT123HB`；
    而测序管线文件对两个疑父一律生成 `..._PT123HA.unif` / `..._PT123HB.unif`。
    只做字符串比较的话 `H` 与 `HA` 永远不等 → 上传结果会对不上号（2026-11-20 报障）。
    """
    t = str(label or "").strip().upper()
    if not t:
        return 0
    if t == "H":
        return 1
    if len(t) == 2 and t[0] == "H" and t[1].isalpha():
        return ord(t[1]) - ord("A") + 1
    return 0


def nippt_pt_norm(s):
    """PT 号归一化（去空白、转大写）用于匹配比较。"""
    import re as _re
    return _re.sub(r"\s+", "", str(s or "")).upper()


# 管线/表格里的"无数据"占位符（大小写不敏感）一律当空处理
NIPPT_EMPTY_TOKENS = {"", "na", "n/a", "n.a.", "nan", "null", "none", "nil", "-", "--", "—", "－"}


def nippt_cell_norm(v):
    """单元格归一化：na / N/A / nan / null / none / - / 空 → ""（不覆盖原值、不报错）。"""
    if v is None:
        return ""
    if isinstance(v, str):
        t = v.strip()
    else:
        t = str(v).strip()
    return "" if t.lower() in NIPPT_EMPTY_TOKENS else t


def nippt_parse_metric_number(raw):
    """解析指标数值：支持小数('0.09')与百分号('9%' / '9％')两种写法。

    百分号按小数换算（9% → 0.09），与库内既有口径一致（库内指标均为小数）；
    无法解析时抛 ValueError，由调用方记为该行错误。
    """
    t = str(raw or "").strip().replace(" ", "").replace("％", "%")
    if t.endswith("%"):
        return float(t[:-1]) / 100.0
    return float(t)
def nippt_metric_is_finite(v):
    """指标值是否为有限数（挡 inf / nan）。

    2026-11-30：低层数样本的 Het 由管线算出 inf，上传后入库，
    导致该批次详情接口 JSON 渲染报「Out of range float values are not JSON compliant: inf」→ 整页 load fail。
    """
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


# cpi 不再由文件/页面提供，一律由 result 自动派生：支持=10000 / 不支持=0.0001 / 临界与无结果=空
NIPPT_CPI_BY_RESULT = {"INCLUSION": 10000.0, "EXCLUSION": 0.0001, "INCONCLUSIVE": None, "": None}

# ── 2026-12-15：生信 QC 新增 4 选项 —— 判定口径集中在这里（complete / 完成后修改共用）──
#   男女都层数低(BOTH_LOW_LAYERS) / 男女都被污染(BOTH_CONTAM) → 双侧都判失败（样本模块给重做/重采）
#   亲缘临界更换疑父(INCONCLUSIVE_CHANGE_FATHER) → 疑父侧失败、母亲留生信等待
#   亲缘临界不出(INCONCLUSIVE_NO_REPORT) → 双侧照常进报告 + 自动「不出报告」(report_exempt)
NIPPT_QC_FATHER_FAIL = {"MALE_LOW_LAYERS", "MALE_CONTAM", "INCONCLUSIVE_CHANGE_FATHER"}
NIPPT_QC_MOTHER_FAIL = {"FEMALE_LOW_LAYERS", "FEMALE_CONTAM", "FETAL_LOW_CONC"}
NIPPT_QC_BOTH_FAIL = {"BOTH_LOW_LAYERS", "BOTH_CONTAM"}
NIPPT_QC_NO_REPORT = "INCONCLUSIVE_NO_REPORT"
NIPPT_QC_NO_REPORT_REASON = "亲缘临界不出"


def apply_pair_report_exempt(pair, exempt, reason, user, request=None, batch_number=""):
    """给一个配对写「不出报告」标记并留痕（pair + 两侧 CaseSample + 报告历史 + WorkflowLog + 审计）。

    2026-12-15：从 NipptBioinfoViewSet._do_report_exempt 抽出 —— 报告模块人工「不出报告」与
    生信 QC「亲缘临界不出」自动免报告共用这一套；完成后修改 QC 撤销自动豁免也复用它。
    """
    now = timezone.now()
    label = "不出报告" if exempt else "撤销不出报告"
    pair.report_exempt = exempt
    pair.report_exempt_reason = reason if exempt else ""
    pair.report_exempt_by = user if exempt else None
    pair.report_exempt_at = now if exempt else None
    hist = list(pair.report_history or [])
    hist.append({"action": "exempt" if exempt else "unexempt", "reason": reason,
                 "by": getattr(user, "username", ""), "at": now.isoformat()})
    pair.report_history = hist
    pair.save(update_fields=["report_exempt", "report_exempt_reason", "report_exempt_by",
                             "report_exempt_at", "report_history", "updated_at"])
    cs_ids = set(str(x) for x in (pair.mother_sample.case_sample_ids or [])) | \
             set(str(x) for x in (pair.father_sample.case_sample_ids or []))
    for cs in CaseSample.objects.filter(id__in=cs_ids, case=pair.case):
        cs.report_exempt = exempt
        cs.report_exempt_reason = reason if exempt else ""
        cs.save(update_fields=["report_exempt", "report_exempt_reason", "updated_at"])
        WorkflowLog.objects.create(
            case_sample=cs, stage="REPORT",
            action="NO_REPORT" if exempt else "RESTORE_REPORT",
            batch_number=batch_number, operator=user,
            note=(f"{label}：{reason}" + (f"（{pair.father_label}）" if pair.father_label else "")),
        )
        log_audit(request, "NO_REPORT" if exempt else "RESTORE_REPORT", cs,
                  changes={"report_exempt": {"old": (not exempt), "new": exempt},
                           "reason": {"old": "", "new": reason},
                           "pair": {"old": "", "new": str(pair.id)}},
                  entity_type="case_sample",
                  entity_repr=f"{pair.case.case_number}/{cs.test_sample_id or ''}")


class NipptBioinfoViewSet(NipptBatchDeleteMixin, viewsets.ModelViewSet):
    nippt_stage = "BIOINFO"
    """NIPPT Bioinformatics — pair-based CPI analysis"""
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]
    search_fields = ["batch_number"]
    ordering_fields = ["created_at", "batch_number"]

    def get_queryset(self):
        """2026-10-30 性能：报告页详情 86 对原本 1625 条 SQL / 1.4s。

        详情页把 pair 的 FK、案例的 samples、备注样本一次性预取（配合
        serializers.nippt_build_pair_cache 的批量缓存），降到 ~100 条。
        """
        qs = NipptBioinfoBatch.objects.all()
        if self.action == "retrieve":
            from django.db.models import Prefetch
            from .models import NipptBioinfoPair
            qs = qs.select_related("report_reviewer", "report_auditor").prefetch_related(
                Prefetch("samples", queryset=NipptBioinfoSample.objects
                         .select_related("case").prefetch_related("case__case_samples__sample")),
                Prefetch("pairs", queryset=NipptBioinfoPair.objects
                         .select_related("case", "mother_sample", "father_sample",
                                         "report_reviewer", "report_auditor")
                         .prefetch_related("case__case_samples__sample")),
            )
        else:
            qs = qs.prefetch_related("samples", "pairs")
        return qs

    def retrieve(self, request, *args, **kwargs):
        """详情：预构建 pair 批量缓存后再序列化（消除 N+1）。"""
        inst = self.get_object()
        ctx = self.get_serializer_context()
        try:
            from .serializers import nippt_build_pair_cache
            ctx["_nippt_pair_cache"] = nippt_build_pair_cache(list(inst.pairs.all()))
        except Exception as _ex:      # noqa: BLE001
            print("[bioinfo] pair cache failed:", _ex)
        ser = self.get_serializer(inst, context=ctx)
        return Response(ser.data)

    def get_serializer_class(self):
        if self.action == "list":
            return NipptBioinfoBatchListSerializer
        if self.action == "create":
            return NipptBioinfoBatchCreateSerializer
        return NipptBioinfoBatchDetailSerializer

    @action(detail=False, methods=["get"])
    def pending_info(self, request):
        # Exclude HybSeq batches already used in bioinfo batches
        used_hs_ids = set()
        for bb in NipptBioinfoBatch.objects.all():
            bid = (bb.bioinfo_data or {}).get("source_hybseq_batch_id")
            if bid:
                used_hs_ids.add(bid)
        
        latest_hs = NipptHybSeqBatch.objects.filter(
            status="COMPLETED"
        ).exclude(id__in=used_hs_ids).order_by("-created_at").first()
        
        if not latest_hs:
            return Response({"available": False, "message": "No completed HybSeq batch available"})
        hs_samples = NipptHybSeqSample.objects.filter(batch=latest_hs, qc_status="PASS").select_related("case")
        cases_in_batch = {}
        for hs in hs_samples:
            cases_in_batch.setdefault(hs.case_id, {"mother": False, "fathers": []})
            if hs.role == "MOTHER":
                cases_in_batch[hs.case_id]["mother"] = True
            else:
                cases_in_batch[hs.case_id]["fathers"].append(hs.patient_name)
        batch_internal = sum(1 for c in cases_in_batch.values() if c["mother"] and c["fathers"])
        total_pairs = sum(len(c["fathers"]) for c in cases_in_batch.values() if c["mother"])
        all_hs = NipptHybSeqBatch.objects.filter(status="COMPLETED").exclude(id__in=used_hs_ids).order_by("-created_at")[:20]

        def _chip(hb):
            """Chip 号存在 hyb_seq_data["chip_number"]（与生信列表 hybseq_chip 同源）。"""
            return str((hb.hyb_seq_data or {}).get("chip_number") or "").strip()

        return Response({
            "available": True,
            "primary_batch": {"id": str(latest_hs.id), "batch_number": latest_hs.batch_number,
                              "chip_number": _chip(latest_hs),
                              "created_at": latest_hs.created_at, "sample_count": hs_samples.count()},
            "pairing_summary": {"batch_internal_cases": batch_internal, "batch_internal_pairs": total_pairs},
            "all_hybseq_batches": [{"id": str(hb.id), "batch_number": hb.batch_number,
                                    "chip_number": _chip(hb)} for hb in all_hs],
        })

    @action(detail=True, methods=["post"])
    def save_processing(self, request, pk=None):
        batch = self.get_object()
        # 2026-10-30：已完成批次不再整单 400。
        # QC 标记（污染/层数低/胎儿浓度低）与备注属于「事后判读」，出报告后仍可能补记；
        # 原来这里直接返回 400，前端 QC 改完保存必然失败（页面上连 Save 按钮都不显示）。
        # 已完成时只写 qc_flag / note / qc_note，其它实验指标与 bioinfo_data 一律忽略。
        completed = batch.status == "COMPLETED"
        # 2026-10-30：已完成批次允许改 Result / Note / QC，但必须提交「人员 + 原因」并写审计
        post_operator = (request.data.get("operator_name") or "").strip()
        post_reason = (request.data.get("reason") or "").strip()
        if completed and not (post_operator and post_reason):
            return Response({"error": "已完成批次修改必须填写「人员」和「原因」"}, status=400)
        ignored_fields = 0
        qc_touched = []
        post_changes = []          # [(pair, {field: {old,new}})] → 写审计
        pairs_data = request.data.get("pairs", [])
        METRIC_FIELDS = [
            "mother_layers", "mother_concentration", "mother_het_ratio", "mother_y_ratio",
            "father_layers", "father_concentration", "father_het_ratio", "father_y_ratio",
        ]
        for pd in pairs_data:
            pair_id = pd.get("id")
            if not pair_id: continue
            if completed:
                pair = NipptBioinfoPair.objects.filter(id=pair_id, batch=batch).select_related("case").first()
                if pair is None:
                    continue
                upd = {}
                if "qc_flag" in pd:
                    upd["qc_flag"] = pd.get("qc_flag") or ""
                if "note" in pd:
                    upd["note"] = pd.get("note") or ""
                if "result" in pd:
                    rv = pd.get("result") or ""
                    upd["result"] = rv
                    upd["cpi"] = NIPPT_CPI_BY_RESULT.get(rv)      # 与正常保存同口径派生
                # 完成后的实验指标（Layers/Het/Y/Conc）与 report_data 不允许改
                ignored_fields += len([k for k in pd
                                       if k not in ("id", "qc_flag", "note", "result")])
                if upd:
                    diff = {}
                    for k, v in upd.items():
                        if k == "cpi":
                            continue
                        old = getattr(pair, k, "") or ""
                        if str(old) != str(v or ""):
                            diff[k] = {"old": str(old), "new": str(v or "")}
                    upd["updated_at"] = timezone.now()
                    if NipptBioinfoPair.objects.filter(id=pair_id, batch=batch).update(**upd):
                        qc_touched.append(str(pair_id))
                        if diff:
                            post_changes.append((pair, diff))
                continue
            result_val = pd.get("result", "") or ""
            updates = {
                # cpi 由 result 自动派生（前端 CPI 列已改为只读展示）：支持=10000 / 不支持=0.0001 / 临界与空=空
                "cpi": NIPPT_CPI_BY_RESULT.get(result_val),
                "cpi_combined": pd.get("cpi_combined"),
                "result": result_val, "note": pd.get("note", ""),
                "report_data": pd.get("report_data", {}), "updated_at": timezone.now(),
            }
            # 修复：此前 pairs 不接受 qc_flag → 页面上设的 QC 标记保存后被静默丢弃
            if "qc_flag" in pd:
                updates["qc_flag"] = pd.get("qc_flag") or ""
            for f in METRIC_FIELDS:
                if f in pd and pd[f] is not None:
                    # 2026-11-30：前端可能传 'inf'/'NaN'/Infinity → 统一存 None，避免整页 JSON 500
                    updates[f] = pd[f] if nippt_metric_is_finite(pd[f]) else None
            NipptBioinfoPair.objects.filter(id=pair_id, batch=batch).update(**updates)
        # ── 未配对样本的指标保存（前端 editingSamples → samples 数组）──
        # 修复：此前只处理 pairs，samples 被静默丢弃 → 未配对样本指标填完刷新就没了
        samples_data = request.data.get("samples", [])
        SAMPLE_METRIC_FIELDS = ["layers", "concentration", "het_ratio", "y_ratio"]
        samples_updated = 0
        for sd2 in samples_data:
            sid = sd2.get("id")
            if not sid:
                continue
            if completed:
                supd = {}
                if "qc_flag" in sd2:
                    supd["qc_flag"] = (sd2.get("qc_flag") or "").strip()
                if "qc_note" in sd2:
                    supd["qc_note"] = sd2.get("qc_note") or ""
                ignored_fields += len([k for k in sd2 if k not in ("id", "qc_flag", "qc_note")])
                if supd:
                    supd["processed_at"] = timezone.now()
                    samples_updated += NipptBioinfoSample.objects.filter(id=sid, batch=batch).update(**supd)
                continue
            supd = {"processed_at": timezone.now()}
            for f in SAMPLE_METRIC_FIELDS:
                if f in sd2 and sd2[f] is not None:
                    supd[f] = sd2[f] if nippt_metric_is_finite(sd2[f]) else None
            if "qc_flag" in sd2:
                supd["qc_flag"] = sd2.get("qc_flag") or ""
            samples_updated += NipptBioinfoSample.objects.filter(id=sid, batch=batch).update(**supd)
        sd = request.data.get("bioinfo_data", {})
        if sd and not completed:
            batch.bioinfo_data = sd
            batch.save(update_fields=["bioinfo_data", "updated_at"])
        elif sd and completed:
            ignored_fields += 1
        # 2026-10-16：「最后保存」用 batch.updated_at 呈现。前端只传 {pairs, samples}，
        # 走的是 .update()（不触发 auto_now）→ 此前批次时间戳几乎不变，必须显式戳一次。
        batch.save(update_fields=["updated_at"])
        post_flow = {"to_report": 0, "to_failed": 0, "to_hold": 0}
        if completed and post_changes:
            # ── 完成后改 Result / QC → 重新判定这对样本的流程阶段，并同步案例状态 ──
            #   合格（有结果 且 无 QC）→ 报告阶段 REPORT_DRAFT
            #   不合格 → 按 QC 判侧：男性* → 疑父失败、母亲回生信等待；女性*/胎儿* → 反之；无 QC → 双方失败
            #   反向也生效：原本在报告阶段的配对改成不合格 → 退回 BIOINFO_FAILED
            from .models import WorkflowLog, sync_case_status_for_samples
            passed_ids, failed_ids, held_ids = [], [], []
            audit_items = []
            for pair, diff in post_changes:
                pair = (NipptBioinfoPair.objects.filter(id=pair.id)
                        .select_related("mother_sample", "father_sample", "case").first())
                if pair is None:
                    continue
                m_smp, f_smp = pair.mother_sample, pair.father_sample
                m_ids = [str(x) for x in (m_smp.case_sample_ids or [])]
                f_ids = [str(x) for x in (f_smp.case_sample_ids or [])]
                qc = (pair.qc_flag or "").strip()
                ok = bool((pair.result or "").strip()) and not qc
                no_report = qc == NIPPT_QC_NO_REPORT
                auto_exempt = (pair.report_exempt_reason or "") == NIPPT_QC_NO_REPORT_REASON
                if ok or no_report:
                    passed_ids += m_ids + f_ids
                    NipptBioinfoSample.objects.filter(
                        id__in=[m_smp.id, f_smp.id]).update(qc_status="PASS")
                    new_stage = "REPORT_DRAFT"
                    # 「亲缘临界不出」↔ 自动「不出报告」 双向联动
                    if no_report and not pair.report_exempt:
                        apply_pair_report_exempt(pair, True, NIPPT_QC_NO_REPORT_REASON, request.user,
                                                 request=request, batch_number=batch.batch_number)
                    elif ok and auto_exempt:
                        apply_pair_report_exempt(pair, False, "生信 QC 改为正常，自动撤销「不出报告」",
                                                 request.user, request=request, batch_number=batch.batch_number)
                else:
                    if auto_exempt:
                        apply_pair_report_exempt(pair, False, f"生信 QC 改为 {qc}，自动撤销「不出报告」",
                                                 request.user, request=request, batch_number=batch.batch_number)
                    if qc in NIPPT_QC_FATHER_FAIL:
                        fail_ids, hold_ids = f_ids, m_ids
                    elif qc in NIPPT_QC_MOTHER_FAIL:
                        fail_ids, hold_ids = m_ids, f_ids
                    elif qc in NIPPT_QC_BOTH_FAIL:
                        fail_ids, hold_ids = m_ids + f_ids, []
                    else:
                        fail_ids, hold_ids = m_ids + f_ids, []
                    failed_ids += fail_ids
                    held_ids += hold_ids
                    NipptBioinfoSample.objects.filter(id=m_smp.id).update(
                        qc_status="FAIL" if (m_ids and m_ids[0] in fail_ids) else "PASS")
                    NipptBioinfoSample.objects.filter(id=f_smp.id).update(
                        qc_status="FAIL" if (f_ids and f_ids[0] in fail_ids) else "PASS")
                    new_stage = "BIOINFO_FAILED" if fail_ids else "BIOINFO"
                audit_items.append((pair, diff, new_stage))

            if passed_ids or failed_ids or held_ids:
                with transaction.atomic():
                    # 直接落阶段 + 写工作流日志，不用 update_wf：
                    # update_wf 会拦「_FAILED 不得覆盖」，而这里的修改本质就是对失败结论的更正，
                    # 否则 BIOINFO_FAILED 的样本永远回不到报告阶段。
                    for ids, stage, act in (
                        (passed_ids, "REPORT_DRAFT", "COMPLETE"),
                        (failed_ids, "BIOINFO_FAILED", "FAIL"),
                        (held_ids, "BIOINFO", "HOLD"),
                    ):
                        ids = [str(x) for x in ids]
                        if not ids:
                            continue
                        touched = list(CaseSample.objects.filter(id__in=ids, is_active=True)
                                       .values_list("id", flat=True))
                        if not touched:
                            continue
                        CaseSample.objects.filter(id__in=touched).update(workflow_stage=stage)
                        WorkflowLog.objects.bulk_create([
                            WorkflowLog(case_sample_id=cid, stage=stage, action=act,
                                        batch_number=batch.batch_number, operator=request.user)
                            for cid in touched
                        ])
                    sync_case_status_for_samples(
                        list({str(x) for x in (passed_ids + failed_ids + held_ids)}))
                post_flow = {"to_report": len(passed_ids),
                             "to_failed": len(failed_ids),
                             "to_hold": len(held_ids)}

            for pair, diff, new_stage in audit_items:
                try:
                    payload = dict(diff)
                    payload["配对"] = {"old": "", "new": "%s / %s" % (
                        getattr(pair.case, "case_number", ""),
                        getattr(pair.case, "pt_number", "") or "")}
                    payload["样本阶段"] = {"old": "", "new": new_stage}
                    payload["operator_name"] = {"old": "", "new": post_operator}
                    payload["reason"] = {"old": "", "new": post_reason}
                    payload["来源"] = {"old": "", "new": "生信完成后修改"}
                    # 记到「案例」实体上 → 案例管理 → 修改/审计历史 里能直接看到
                    log_audit(request, "UPDATE", pair.case, changes=payload,
                              entity_type="case", entity_repr=pair.case.case_number)
                except Exception as _ex:      # noqa: BLE001
                    print("[bioinfo] post-complete audit failed:", _ex)
        return Response({"message": "Saved", "samples_updated": samples_updated,
                         "qc_only": completed, "ignored_fields": ignored_fields,
                         "changed_pairs": len(post_changes), "flow": post_flow})

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """完成批次前的准入：pair 有结果 且 QC 为 normal → 进报告；否则退回（需重做/重采）。

        · 不满足条件的 pair 不能进报告（报告需要男女双方数据齐全）
        · 按 QC 标记判断"有问题的那侧"：男性* → 疑父；女性* / 胎儿* → 母亲
          → 该侧样本 workflow_stage=BIOINFO_FAILED（需重做/重采）
          → 另一侧退回 BIOINFO（在生信等待对方重做/重采结果，双方齐了再一起进报告）
        · QC 为空（只是没结果）→ 两侧都判 FAIL
        · Case 级状态由 update_wf → sync_case_status_for_samples 自动同步为「有失败」
        """
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response({"error": "Already completed"}, status=400)

        passed_ids, failed_ids, held_ids = [], [], []
        bad_pairs = []
        ok_count = 0
        exempt_count = 0
        no_report_pairs = []
        for pair in batch.pairs.select_related("mother_sample", "father_sample", "case"):
            m_smp, f_smp = pair.mother_sample, pair.father_sample
            qc = (pair.qc_flag or "").strip()
            m_ids = [str(x) for x in (m_smp.case_sample_ids or [])]
            f_ids = [str(x) for x in (f_smp.case_sample_ids or [])]
            ok = bool((pair.result or "").strip()) and not qc
            no_report = qc == NIPPT_QC_NO_REPORT
            if ok or no_report:
                # 「亲缘临界不出」= 达标但自动免报告：双侧照常进报告阶段、随报告批次完成
                if no_report:
                    exempt_count += 1
                    no_report_pairs.append(pair)
                else:
                    ok_count += 1
                passed_ids += m_ids + f_ids
                NipptBioinfoSample.objects.filter(id__in=[m_smp.id, f_smp.id]).update(qc_status="PASS")
                continue
            if qc in NIPPT_QC_FATHER_FAIL:
                fail_ids, hold_ids, side = f_ids, m_ids, "疑父"
            elif qc in NIPPT_QC_MOTHER_FAIL:
                fail_ids, hold_ids, side = m_ids, f_ids, "母亲"
            elif qc in NIPPT_QC_BOTH_FAIL:
                fail_ids, hold_ids, side = m_ids + f_ids, [], "双方"
            else:
                fail_ids, hold_ids, side = m_ids + f_ids, [], "双方"
            failed_ids += fail_ids
            held_ids += hold_ids
            NipptBioinfoSample.objects.filter(id=m_smp.id).update(
                qc_status="FAIL" if (m_ids and m_ids[0] in fail_ids) else "PASS")
            NipptBioinfoSample.objects.filter(id=f_smp.id).update(
                qc_status="FAIL" if (f_ids and f_ids[0] in fail_ids) else "PASS")
            bad_pairs.append({"case_number": pair.case.case_number,
                              "pt_number": pair.case.pt_number or "",
                              "result": pair.result or "", "qc_flag": qc, "fail_side": side})

        with transaction.atomic():
            batch.status = "COMPLETED"
            batch.save(update_fields=["status", "updated_at"])
            # 2026-12-15：「亲缘临界不出」→ 自动「不出报告」（pair + 样本徽标 + 日志/审计）
            for _p in no_report_pairs:
                apply_pair_report_exempt(_p, True, NIPPT_QC_NO_REPORT_REASON, request.user,
                                         request=request, batch_number=batch.batch_number)
            if passed_ids:
                update_wf(passed_ids, "REPORT_DRAFT", "COMPLETE", batch.batch_number, request.user)
            if failed_ids:
                update_wf(failed_ids, "BIOINFO_FAILED", "FAIL", batch.batch_number, request.user)
            if held_ids:
                # 在生信阶段等待对方重做/重采结果
                update_wf(held_ids, "BIOINFO", "HOLD", batch.batch_number, request.user)
            # 统一再同步一次案例状态（避免分组调用顺序影响结果）
            all_ids = list({*passed_ids, *failed_ids, *held_ids})
            if all_ids:
                from .models import sync_case_status_for_samples
                sync_case_status_for_samples(all_ids)

        msg = f"完成：{ok_count} 个 pair 进入报告"
        if exempt_count:
            msg += f"；{exempt_count} 个亲缘临界不出（不出报告）"
        if bad_pairs:
            msg += f"；{len(bad_pairs)} 个未进报告（需重做/重采）"
        return Response({
            "message": msg,
            "ok_pairs": ok_count,
            "exempt_pairs": exempt_count,
            "bad_pair_count": len(bad_pairs),
            "bad_pairs": bad_pairs[:50],
            "failed_samples": len(failed_ids),
            "held_samples": len(held_ids),
        })
    @action(detail=True, methods=["post"], url_path="set-sample-qc")
    def set_sample_qc(self, request, pk=None):
        """未配对样本的 QC 标记 / 备注（2026-10-16）。

        独立于 save_processing 的原因：
          · save_processing 在批次 COMPLETED 后整体返回 400，而"没配对的样本也可能要重做/重采"
            → 操作者需要能在完成后仍补上 QC 标记/备注，以便提前通知实验室。
          · 作用域限定"未配对样本"：已配对样本的 QC 走配对行（pair.qc_flag）与完成流程。
        """
        batch = self.get_object()
        sid = request.data.get("sample_id")
        if not sid:
            return Response({"error": "sample_id required"}, status=400)
        sp = NipptBioinfoSample.objects.filter(id=sid, batch=batch).first()
        if not sp:
            return Response({"error": "sample not found in this batch"}, status=404)
        if NipptBioinfoPair.objects.filter(batch=batch).filter(
                Q(mother_sample=sp) | Q(father_sample=sp)).exists():
            return Response({"error": "该样本已配对，请在配对行上修改"}, status=400)
        upd = {}
        if "qc_flag" in request.data:
            upd["qc_flag"] = (request.data.get("qc_flag") or "").strip()
        if "qc_note" in request.data:
            upd["qc_note"] = request.data.get("qc_note") or ""
        if not upd:
            return Response({"error": "nothing to update"}, status=400)
        upd["processed_at"] = timezone.now()
        NipptBioinfoSample.objects.filter(id=sp.id).update(**upd)
        batch.save(update_fields=["updated_at"])   # QC/备注也算一次保存 → 刷新「最后保存」
        return Response({
            "ok": True, "sample_id": str(sp.id),
            "qc_flag": upd.get("qc_flag", sp.qc_flag or ""),
            "qc_note": upd.get("qc_note", sp.qc_note or ""),
        })

    @action(detail=True, methods=["post"], url_path="set-surrogacy")
    def set_surrogacy(self, request, pk=None):
        """报告模块直接勾/取消「代孕」（写 Case.risk_warnings，口径同报告引擎）。

        body: {"pair_ids": ["..."], "is_surrogacy": true}
        注意：代孕是**案例级**属性 → 会作用于该案例的全部配对（防止之前漏写）。
        """
        batch = self.get_object()
        ids = request.data.get("pair_ids") or []
        val = bool(request.data.get("is_surrogacy"))
        qs = batch.pairs.select_related("case")
        if ids:
            qs = qs.filter(id__in=ids)
        touched = []
        for pair in qs:
            case = pair.case
            if case is None or str(case.id) in touched:
                continue
            rw = [str(x) for x in (case.risk_warnings or [])]
            has = any(x.strip().lower() == "surrogacy" for x in rw)
            if val == has:
                continue                      # 状态没变 → 不写库
            touched.append(str(case.id))
            old = list(case.risk_warnings or [])
            new_rw = rw + ["surrogacy"] if val else [x for x in rw if x.strip().lower() != "surrogacy"]
            case.risk_warnings = new_rw
            case.save(update_fields=["risk_warnings", "updated_at"])
            try:
                log_audit(request, "UPDATE", case, changes={"risk_warnings": {"old": old, "new": new_rw}})
            except Exception:
                pass
        return Response({"updated_cases": touched, "is_surrogacy": val})

    @action(detail=True, methods=["post"], url_path="set-report-info")
    def set_report_info(self, request, pk=None):
        """报告模块行内编辑：报告版本 / 报告日期。

        body: {"pair_ids": ["..."], "report_version": "巴西", "report_date": "2026-10-19"}
        - 报告版本 = Case.report_version（同时决定用哪个语种模板生成报告）
        - 报告日期 = Case.expected_completion（报告模板里的「检测日期/预计出报告时间」也取它）
        两者都是案例级 → 同一案例的全部配对一起变。
        锁定：报告批次已完成 / 该配对已审核 → 不允许「修改已有值」，
              但**允许补填空白**（2026-11-04：否则已完成批次里缺报告日期的
              配对永远补不上，生成报告又被必填校验拦住，等于死锁）。
        """
        from datetime import date as _date
        batch = self.get_object()
        ids = request.data.get("pair_ids") or []
        pairs = list(batch.pairs.select_related("case").filter(id__in=ids)) if ids else []
        if not pairs:
            return Response({"error": "Pair not found"}, status=404)

        has_ver = "report_version" in request.data
        has_date = "report_date" in request.data
        if not (has_ver or has_date):
            return Response({"error": "没有要更新的字段（report_version / report_date）"}, status=400)

        version = str(request.data.get("report_version") or "").strip()[:50]
        new_date = None
        if has_date:
            raw = str(request.data.get("report_date") or "").strip()
            if raw:
                try:
                    new_date = _date.fromisoformat(raw[:10])
                except ValueError:
                    return Response({"error": "报告日期格式应为 YYYY-MM-DD"}, status=400)

        # ── 锁定判定：只允许「补空」，不允许覆盖已有值 ──
        lock_reason = ""
        if batch.report_status == "COMPLETED":
            lock_reason = "报告批次已完成"
        else:
            audited = [p for p in pairs if p.report_audited_at]
            if audited:
                lock_reason = "配对已审核（%s）" % "、".join(
                    (p.case.pt_number or str(p.id)) for p in audited[:5])
        if lock_reason:
            block = []
            seen_cases = set()
            for p in pairs:
                c = p.case
                if c is None or str(c.id) in seen_cases:
                    continue
                seen_cases.add(str(c.id))
                old_ver = (c.report_version or "").strip()
                if has_ver and old_ver and version != old_ver:
                    block.append("%s 报告版本已有值「%s」" % (c.case_number, old_ver))
                if has_date and c.expected_completion and new_date != c.expected_completion:
                    block.append("%s 报告日期已有值「%s」" % (c.case_number, c.expected_completion))
            if block:
                return Response({"error": "%s，只能补填空白项，不能修改已有值：%s"
                                          % (lock_reason, "；".join(block[:5]))}, status=400)

        updated = []
        seen = set()
        for pair in pairs:
            case = pair.case
            if case is None or str(case.id) in seen:
                continue
            seen.add(str(case.id))
            changes = {}
            if has_ver and (case.report_version or "") != version:
                changes["report_version"] = {"old": case.report_version or "", "new": version}
                case.report_version = version
            if has_date and case.expected_completion != new_date:
                changes["expected_completion"] = {
                    "old": str(case.expected_completion or ""),
                    "new": new_date.isoformat() if new_date else "",
                }
                case.expected_completion = new_date
            if not changes:
                continue
            case.save(update_fields=list(changes.keys()) + ["updated_at"])
            try:
                log_audit(request, "UPDATE", case, changes=changes)
            except Exception:
                pass
            updated.append(case.case_number)

        return Response({
            "updated_cases": updated,
            "report_version": version if has_ver else None,
            "report_date": (new_date.isoformat() if new_date else "") if has_date else None,
        })

    @action(detail=True, methods=["post"], url_path="set-sample-docs")
    def set_sample_docs(self, request, pk=None):
        """报告模块行内编辑：孕妇 / 疑父 的「证件号(RG) / 管号(ID do tubo)」。

        body: {"pair_ids": ["..."], "side": "mother"|"father",
               "id_card": "...", "tube_no": "..."}
        · 写在 Sample 上（一个人一份）→ 同案例的其他配对一起显示新值
        · 锁定（批次已完成 / 配对已审核）：只允许补空，不允许覆盖已有值（与报告日期一致）
        """
        batch = self.get_object()
        ids = request.data.get("pair_ids") or []
        side = str(request.data.get("side") or "").lower()
        if side not in ("mother", "father"):
            return Response({"error": "side 必须是 mother / father"}, status=400)
        has_idc = "id_card" in request.data
        has_tube = "tube_no" in request.data
        if not (has_idc or has_tube):
            return Response({"error": "没有要更新的字段（id_card / tube_no）"}, status=400)

        pairs = list(batch.pairs.filter(id__in=ids).select_related("case")) if ids else []
        if not pairs:
            return Response({"error": "Pair not found"}, status=404)

        new_idc = str(request.data.get("id_card") or "").strip()[:50]
        new_tube = str(request.data.get("tube_no") or "").strip()[:100]

        # 收集要改的 Sample（同一个人只改一次）
        targets = {}
        for p in pairs:
            ns = p.mother_sample if side == "mother" else p.father_sample
            if not ns:
                continue
            for cid in (getattr(ns, "case_sample_ids", None) or []):
                cs = CaseSample.objects.select_related("sample").filter(id=cid).first()
                if cs and cs.sample_id:
                    targets[str(cs.sample_id)] = cs.sample
        if not targets:
            return Response({"error": "该配对没有可写证件/管号的样本"}, status=400)

        locked = (batch.report_status == "COMPLETED") or any(p.report_audited_at for p in pairs)
        if locked:
            block = []
            for sm in targets.values():
                old_i = (sm.id_card or "").strip()
                old_t = (sm.tube_no or "").strip()
                if has_idc and old_i and old_i != new_idc:
                    block.append("证件号已有值「%s」" % old_i)
                if has_tube and old_t and old_t != new_tube:
                    block.append("管号已有值「%s」" % old_t)
            if block:
                return Response({"error": "批次已完成或配对已审核，只能补填空白项：%s"
                                          % "；".join(dict.fromkeys(block))}, status=400)

        updated = []
        changes = {}
        for sm in targets.values():
            if has_idc and (sm.id_card or "") != new_idc:
                changes.setdefault("id_card", {"old": sm.id_card or "", "new": new_idc})
                sm.id_card = new_idc
            if has_tube and (sm.tube_no or "") != new_tube:
                changes.setdefault("tube_no", {"old": sm.tube_no or "", "new": new_tube})
                sm.tube_no = new_tube
            sm.save()
            updated.append(sm.sample_id)

        if changes:
            try:
                log_audit(request, "UPDATE", pairs[0].case, changes=changes, entity_type="case",
                          entity_repr=pairs[0].case.case_number if pairs[0].case else "")
            except Exception:
                pass

        return Response({
            "side": side,
            "id_card": new_idc,
            "tube_no": new_tube,
            "display": " · ".join([x for x in (new_idc, new_tube) if x]),
            "updated_samples": updated,
        })

    @action(detail=True, methods=["post"], url_path="set-gender-info")
    def set_gender_info(self, request, pk=None):
        """报告模块直接改「额外信息」——案例管理基本信息里显示为 gender 的那一项。

        body: {"pair_ids": ["..."], "gender_info": "Yes" | "No" | ""}
        存在母亲样本的 gender_info（Yes/No）；案例级属性 → 作用于该案例的全部配对。
        报告引擎据此决定是否出性别报告（Yes 才出）。
        """
        batch = self.get_object()
        ids = request.data.get("pair_ids") or []
        raw = str(request.data.get("gender_info") or "").strip()
        val = raw if raw in ("Yes", "No") else ""          # 只接受 Yes / No / 空
        qs = batch.pairs.select_related("case")
        if ids:
            qs = qs.filter(id__in=ids)
        touched = []
        for pair in qs:
            case = pair.case
            if case is None or str(case.id) in touched:
                continue
            cs = case.case_samples.filter(role="MOTHER").select_related("sample").first()
            if not cs or not cs.sample_id:
                continue
            sp = cs.sample
            old = (sp.gender_info or "").strip()
            if old == val:
                continue                                    # 幂等：没变不写库
            touched.append(str(case.id))
            sp.gender_info = val
            sp.save(update_fields=["gender_info", "updated_at"])
            try:
                log_audit(request, "UPDATE", case, changes={"gender_info": {"old": old, "new": val}})
            except Exception:
                pass
        return Response({"updated_cases": touched, "gender_info": val})

    # ══════════════════════════════════════════════════════════════════
    # 报告生成（2026-10-12）：生信模块上传附表 .last → 报告模块按需生成
    # ══════════════════════════════════════════════════════════════════
    def _appendix_pair_meta(self, pair, cs_map=None):
        """附表上传用的配对标识（2026-11-30）。

        同一男性多个样本类型（血痕/毛发）会生成多个 pair，PT 号 + 父标签完全相同，
        文件名无法区分 —— 所以要把「父方样本类型」带给前端让人选。
        """
        import re as _re
        ids = list(getattr(pair.father_sample, "case_sample_ids", None) or [])
        cs = None
        for cid in ids:
            cs = (cs_map or {}).get(str(cid)) or CaseSample.objects.filter(id=cid).first()
            if cs:
                break
        pt = ""
        if cs:
            m = _re.search(r"(PT\s*\d+)", cs.test_sample_id or "", _re.I)
            pt = nippt_pt_norm(m.group(1)) if m else (cs.test_sample_id or "")
        return {
            "pair_id": str(pair.id),
            "case": pair.case.case_number if pair.case else "",
            "pt": pt,
            "label": pair.father_label or "",
            "father_name": getattr(pair.father_sample, "patient_name", "") or "",
            "father_sample_type": (cs.get_sample_source_display() or cs.sample_source) if cs else "",
            "father_sample_id": (cs.test_sample_id or "") if cs else "",
            "has_appendix": bool(pair.appendix_file),
            "result": pair.result or "",
        }

    @action(detail=True, methods=["post"], url_path="upload-appendix")
    def upload_appendix(self, request, pk=None):
        """给单个配对上传附表（2026-11-30）。

        用途：同一男性有血痕 + 毛发两个样本类型时，两个 pair 的 PT 号/父标签相同，
        批量按文件名匹配必然歧义 —— 前端每行给一个按钮，直接指定目标配对。
        """
        import os as _os

        batch = self.get_object()
        pair_id = (request.data.get("pair_id") or "").strip()
        f = request.FILES.get("file")
        if not f:
            f = (request.FILES.getlist("files") or [None])[0]
        if not pair_id:
            raise ValidationError("缺少 pair_id")
        if not f:
            raise ValidationError("请选择 .last 文件")
        if not (getattr(f, "name", "") or "").lower().endswith(".last"):
            return Response({"error": "只支持 .last 附表文件"}, status=400)

        pair = (batch.pairs.filter(id=pair_id)
                .select_related("case", "mother_sample", "father_sample").first())
        if not pair:
            raise ValidationError("该配对不属于本批次")
        replaced = bool(pair.appendix_file)
        pair.appendix_file.save(_os.path.basename(f.name), f, save=True)
        try:
            from lims.apps.audit.utils import log_audit as _log
            _log(request, "UPDATE", pair,
                 changes={"appendix_file": {"old": "已存在" if replaced else "", "new": f.name}},
                 entity_type="nippt_bioinfo_pair", entity_repr=str(pair.id))
        except Exception:      # noqa: BLE001
            pass
        meta = self._appendix_pair_meta(pair)
        meta["replaced"] = replaced
        return Response({"ok": True, "pair": meta})

    @action(detail=True, methods=["post"], url_path="upload-appendices")
    def upload_appendices(self, request, pk=None):
        """上传报告附表(.last)：按文件名里的 PT 号 + 父标签匹配本批次配对，存到 pair.appendix_file。"""
        import os as _os
        import re as _re

        batch = self.get_object()
        files = request.FILES.getlist("files")
        if not files and request.FILES.get("file"):
            files = [request.FILES["file"]]
        if not files:
            raise ValidationError("请选择至少一个 .last 文件")
        # 只收 .last（2026-10-13）：以前非 .last 也返回 200，只是进 failed 清单，容易让人误以为"传上去了"
        _bad = [getattr(f, "name", "") or "" for f in files
                if not (getattr(f, "name", "") or "").lower().endswith(".last")]
        if _bad:
            return Response({"error": "只支持 .last 附表文件，请重新选择：%s" % "、".join(_bad[:3])},
                            status=400)

        # 本批次配对索引：(归一化PT号, 父标签) → [pair]
        _pairs = list(batch.pairs.select_related("mother_sample", "father_sample", "case"))
        _all_ids = set()
        for p in _pairs:
            _all_ids.update(str(x) for x in (p.mother_sample.case_sample_ids or []))
            _all_ids.update(str(x) for x in (p.father_sample.case_sample_ids or []))
        cs_map = {str(c.id): c for c in CaseSample.objects.filter(id__in=list(_all_ids))}
        idx = {}
        for p in _pairs:
            ids = list(p.mother_sample.case_sample_ids or []) + list(p.father_sample.case_sample_ids or [])
            labels = [(p.father_label or "").upper()]
            for cid in ids:
                cs = cs_map.get(str(cid))
                if not cs:
                    continue
                m = _re.search(r"(PT\s*\d+)", cs.test_sample_id or "", _re.I)
                if not m:
                    continue
                key = (nippt_pt_norm(m.group(1)), labels[0])
                idx.setdefault(key, [])
                if p not in idx[key]:
                    idx[key].append(p)

        # 2026-11-30：前端为歧义文件指定目标配对后重新提交
        #   mapping = {"0": "<pair_id>", "some.last": "<pair_id>"}（文件序号 或 文件名）
        mapping = request.data.get("mapping") or {}
        if isinstance(mapping, str):
            try:
                import json as _json
                mapping = _json.loads(mapping or "{}")
            except Exception:      # noqa: BLE001
                mapping = {}
        if not isinstance(mapping, dict):
            mapping = {}
        _pair_by_id = {str(p.id): p for p in _pairs}

        matched, failed, ambiguous = [], [], []
        for _i, f in enumerate(files):
            fname = getattr(f, "name", "") or ""
            parts = _re.split(r"\.unif", fname, flags=_re.I)
            h_val = parts[1] if len(parts) > 1 else fname
            w_val = parts[0] if len(parts) > 1 else ""
            pt_h, label, _ptw = nippt_pipeline_parse_name(h_val, w_val)
            if not pt_h:
                failed.append({"file": fname, "reason": "文件名里解析不出 PT 号"})
                continue
            cands = idx.get((nippt_pt_norm(pt_h), (label or "").upper())) or []
            if not cands:   # 标签对不上时退一步：只看 PT 号
                cands = [p for k, ps in idx.items() if k[0] == nippt_pt_norm(pt_h) for p in ps]
            if not cands:
                failed.append({"file": fname, "reason": "本批次没有匹配的配对（PT=%s 标签=%s）" % (pt_h, label)})
                continue

            # ① 指定了目标 → 用它（必须属于本批次且在该 PT 的候选里，避免传错人）
            picked = None
            _want = (mapping.get(str(_i)) or mapping.get(fname) or "").strip()
            if _want:
                _p = _pair_by_id.get(_want)
                if not _p:
                    failed.append({"file": fname, "reason": "指定的配对不属于本批次"})
                    continue
                if _p not in cands:
                    failed.append({"file": fname, "reason": "指定的配对与文件名 PT=%s 不匹配" % pt_h})
                    continue
                picked = _p

            # ② 没指定且候选唯一 → 直接用
            if picked is None and len(cands) == 1:
                picked = cands[0]

            # ③ 仍有歧义 → 交回前端选（同 PT 多样本类型：血痕/毛发…）
            if picked is None:
                ambiguous.append({
                    "file": fname,
                    "index": _i,
                    "pt": pt_h,
                    "label": label,
                    "reason": "同一 PT 有 %d 个样本类型，请指定这一份附表属于哪一个" % len(cands),
                    "candidates": [self._appendix_pair_meta(p, cs_map) for p in cands],
                })
                continue

            replaced = bool(picked.appendix_file)
            picked.appendix_file.save(_os.path.basename(fname), f, save=True)
            row = {"file": fname, "pair_id": str(picked.id), "pt": pt_h, "label": label,
                   "case": picked.case.case_number if picked.case else "",
                   "father_sample_type": self._appendix_pair_meta(picked, cs_map).get("father_sample_type", ""),
                   "replaced": replaced}
            matched.append(row)
        return Response({"matched": len(matched), "failed": len(failed),
                         "ambiguous": len(ambiguous),
                         "details": matched, "errors": failed, "pending": ambiguous})

    def _pair_brief(self, pair):
        """给前端的结果行：配对的可读标识。"""
        pt = ""
        try:
            ids = list(pair.mother_sample.case_sample_ids or []) or list(pair.father_sample.case_sample_ids or [])
            cs = CaseSample.objects.filter(id__in=ids).first() if ids else None
            pt = cs.test_sample_id if cs else ""
        except Exception:      # noqa: BLE001
            pass
        return {"pair_id": str(pair.id), "pt": pt,
                "case": pair.case.case_number if pair.case else "",
                "patient": getattr(pair.mother_sample, "patient_name", "") or "",
                "father_label": pair.father_label or "",
                "result": pair.result or ""}

    @action(detail=True, methods=["post"], url_path="generate-reports")
    def generate_reports(self, request, pk=None):
        """生成报告：body {"pair_ids": [...]}；ids 为空 = 本批次全部可出报告的配对。"""
        import tempfile as _tempfile

        batch = self.get_object()
        ids = request.data.get("pair_ids") or request.data.get("ids") or []
        qs = batch.pairs.select_related("case", "mother_sample", "father_sample")
        if ids:
            qs = qs.filter(id__in=ids)
        # 2026-11-03：报告日期（Case.expected_completion）必填 —— 原来为空会静默用"今天"，
        # 生成出错误日期的报告；这里整批拦住（用户确认口径）
        _pairs = [p for p in qs if not p.report_exempt]     # 2026-11-30：人工「不出报告」的不再生成
        # 只校验「可出报告」的配对（有结果且 QC 正常）——未达标的本就不会生成，不该拖累整批
        _missing = [
            p for p in _pairs
            if (p.result or "").strip() and not (p.qc_flag or "").strip()
            and not p.case.expected_completion
        ]
        if _missing:
            _names = "、".join(
                (p.case.pt_number or p.case.case_number or "") for p in _missing[:10]
            )
            raise ValidationError(
                "以下 %d 个配对未填「报告日期」，无法生成报告：%s%s（请先在报告模块补齐）"
                % (len(_missing), _names, "…" if len(_missing) > 10 else "")
            )

        out_dir = _tempfile.mkdtemp(prefix="nippt_report_")
        generated, skipped = [], []
        for pair in _pairs:
            base = self._pair_brief(pair)
            files, why = report_service.generate_and_save(pair, out_dir, request.user)
            if files:
                generated.append(dict(base, files=files))
            else:
                skipped.append(dict(base, reason=why))
        try:
            log_audit(request, "GENERATE_REPORTS", batch,
                      {"generated": len(generated), "skipped": len(skipped)})
        except Exception:      # 审计失败不影响报告生成
            pass
        return Response({"batch": batch.batch_number, "generated": generated, "skipped": skipped,
                         "count": len(generated), "skipped_count": len(skipped)})

    @action(detail=True, methods=["post"])
    def generate_sex_reports(self, request, pk=None):
        """只补「孕期胎儿性别报告」（2026-11-18）。

        与 generate_reports 的区别：
        - 只渲染性别模板 → 只写 report_file_sex，主报告 report_file 一个字不动
        - 不标记 report_pdf_stale（主报告 PDF 仍然有效）
        - 不要求附表：性别模板只用到母亲/日期/编号
        条件：报告版本有性别模板（海外 11 版 / 巴西）＋「额外信息」=是＋性别可判定（M/F）。
        """
        import tempfile as _tempfile
        from .report_gen import service as _rs
        from .report_gen.source_db import build_row
        from .report_gen.render_hk import render_sex_only as _hk_sex
        from .report_gen.render_br import render_sex_only as _br_sex

        batch = self.get_object()
        ids = request.data.get("pair_ids") or request.data.get("ids") or []
        qs = batch.pairs.select_related("case", "mother_sample", "father_sample")
        if ids:
            qs = qs.filter(id__in=ids)
        out_dir = _tempfile.mkdtemp(prefix="nippt_sex_")
        generated, skipped = [], []
        for pair in qs:
            base = self._pair_brief(pair)
            rv = (pair.case.report_version or "").strip()
            ch = _rs.channel_of(rv)
            if ch not in ("hk", "br"):
                skipped.append(dict(base, reason="报告版本 %r 没有额外报告模板" % (rv or "空")))
                continue
            row = build_row(pair)
            tpl_dir = os.path.join(_rs.TEMPLATES_DIR, ch)
            try:
                name, why = (_hk_sex if ch == "hk" else _br_sex)(row, tpl_dir, out_dir)
            except Exception as exc:                       # noqa: BLE001
                name, why = None, "渲染异常: %s" % exc
            if not name:
                skipped.append(dict(base, reason=why))
                continue
            try:
                _rs.save_sex_only(pair, os.path.join(out_dir, name), request.user)
            except Exception as exc:                       # noqa: BLE001
                skipped.append(dict(base, reason="保存失败: %s" % exc))
                continue
            generated.append(dict(base, files=[name]))
        try:
            log_audit(request, "GENERATE_SEX_REPORTS", batch,
                      {"generated": len(generated), "skipped": len(skipped)})
        except Exception:                                  # noqa: BLE001
            pass
        return Response({"batch": batch.batch_number, "generated": generated,
                         "skipped": skipped, "count": len(generated),
                         "skipped_count": len(skipped)})

    @action(detail=True, methods=["get"], url_path="report-zip")
    def report_zip(self, request, pk=None):
        """把本批次已生成的报告打包下载（可选 pair_ids 过滤）。"""
        import os as _os
        import tempfile as _tempfile
        import zipfile as _zipfile

        batch = self.get_object()
        from django.db.models import Q
        _has = (Q(report_file__isnull=False) & ~Q(report_file="")) | \
               (Q(report_file_pdf__isnull=False) & ~Q(report_file_pdf=""))
        qs = batch.pairs.filter(_has)
        ids = request.query_params.get("pair_ids", "")
        if ids:
            qs = qs.filter(id__in=[x for x in ids.split(",") if x])
        if not qs.exists():
            raise ValidationError("本批次还没有已生成的报告")
        tmp = _tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        tmp.close()
        used = set()
        with _zipfile.ZipFile(tmp.name, "w", _zipfile.ZIP_DEFLATED) as z:
            for p in qs:
                # 2026-10-13：Word / PDF 两个槽位都收（每对有哪份放哪份）
                for _f in (p.report_file, p.report_file_pdf):
                    if not _f:
                        continue
                    try:
                        name = _os.path.basename(_f.name)
                        if name in used:
                            name = "%s_%s" % (str(p.id)[:8], name)
                        used.add(name)
                        with _f.open("rb") as fh:
                            z.writestr(name, fh.read())
                    except Exception:     # noqa: BLE001
                        continue
        with open(tmp.name, "rb") as fh:
            data = fh.read()
        _os.unlink(tmp.name)
        resp = HttpResponse(data, content_type="application/zip")
        resp["Content-Disposition"] = 'attachment; filename="nippt_reports_%s.zip"' % batch.batch_number
        return resp

    @action(detail=True, methods=["post"], url_path="set-review")
    def set_review(self, request, pk=None):
        """Reports：复核/审核/报告备注（下拉选人 + 自动记录日期）"""
        from django.contrib.auth import get_user_model
        User = get_user_model()
        batch = self.get_object()
        pair = batch.pairs.filter(id=request.data.get("pair_id")).first()
        if not pair:
            return Response({"error": "Pair not found"}, status=404)
        act = request.data.get("action_type")
        if act in ("review", "audit"):
            qc = (pair.qc_flag or "").strip()
            if not (pair.result or "").strip() or qc:
                return Response({"error": "该配对未达标（无结果/QC异常），不需要复核/审核"}, status=400)
        if act == "review":
            rid = request.data.get("reviewer_id")
            pair.report_reviewer = User.objects.filter(id=rid).first() if rid else None
            pair.report_reviewed_at = timezone.now() if pair.report_reviewer else None
            pair.save(update_fields=["report_reviewer", "report_reviewed_at", "updated_at"])
        elif act == "audit":
            aid = request.data.get("auditor_id")
            pair.report_auditor = User.objects.filter(id=aid).first() if aid else None
            pair.report_audited_at = timezone.now() if pair.report_auditor else None
            pair.save(update_fields=["report_auditor", "report_audited_at", "updated_at"])
        elif act == "note":
            pair.report_note = (request.data.get("report_note") or "").strip()
            pair.save(update_fields=["report_note", "updated_at"])
        return Response(NipptBioinfoPairSerializer(pair, context={"request": request}).data)

    @staticmethod
    def _reportable_pairs(batch):
        """达标（可出报告）= 有结果 且 QC 为 normal

        ⚠️ 必须重新查库：batch.pairs.all() 在有 prefetch 缓存时会把刚保存的
        report_exempt 读成旧值 → 标记「不出报告」后批次状态不重算（2026-11-30 踩过）。
        """
        from .models import NipptBioinfoPair as _P
        return [p for p in _P.objects.filter(batch_id=batch.id)
                .select_related("case", "mother_sample", "father_sample")
                if p.is_reportable()]      # 2026-12-15：含「亲缘临界不出」（达标免报告）

    def _need_report_pairs(self, batch):
        """需要报告的配对 = 达标 且 未被人工标记「不出报告」（2026-11-30）。

        完成校验 / 待复核判定 / 待上传计数都必须用这个，不能用 _reportable_pairs，
        否则标了「不出报告」的配对照样卡住批次。
        """
        return [p for p in self._reportable_pairs(batch) if not p.report_exempt]

    def _recompute_report_status(self, batch):
        """需要报告的配对是否都已上传报告 → 待复核；否则 待上传。已完成的不动。"""
        if batch.report_status == "COMPLETED":
            return
        todo = self._need_report_pairs(batch)
        done = [p for p in todo if p.report_file]
        new = "TO_REVIEW" if len(done) == len(todo) else "PENDING"
        if new != batch.report_status:
            batch.report_status = new
            batch.save(update_fields=["report_status", "updated_at"])

    @action(detail=True, methods=["post"], url_path="upload-report")
    def upload_report(self, request, pk=None):
        """Reports：上传/替换某个配对的报告文件（PDF 或 Word(.docx)）。

        multipart/form-data: file=<file>, pair_id=<uuid>, mode=overwrite|keep
        · 未达标（结果未填 或 QC 非 normal）的配对不允许上传报告（前后端两层都拦）
        · mode=keep：保留原报告，只记一条「保留」记录
        · 每次都写 pair.report_history（谁/何时/文件名/动作/大小）并落审计
        """
        batch = self.get_object()
        pair = batch.pairs.filter(id=request.data.get("pair_id")).first()
        if not pair:
            return Response({"error": "Pair not found"}, status=404)

        if pair.report_exempt:
            return Response({"error": "该配对已标记「不出报告」，请先撤销再上传报告"}, status=400)
        qc = (pair.qc_flag or "").strip()
        if not (pair.result or "").strip() or qc:
            reason = "结果未填" if not (pair.result or "").strip() else f"QC异常：{(pair.get_qc_flag_display() or qc)}"
            return Response({"error": f"该配对未达标（{reason}），不能上传报告"}, status=400)

        f = request.FILES.get("file")
        if not f:
            return Response({"error": "未选择文件"}, status=400)
        # 2026-10-13：允许 PDF 或 Word(.docx) 两种格式；单文件上限 20MB
        _ext = os.path.splitext(str(f.name or ""))[1].lower()
        if _ext not in (".pdf", ".docx"):
            return Response({"error": "只支持 PDF 或 Word（.docx）文件"}, status=400)
        if f.size and f.size > 20 * 1024 * 1024:
            return Response({"error": "文件超过 20MB 上限，请压缩后上传"}, status=400)

        mode = (request.data.get("mode") or "overwrite").strip().lower()
        if mode not in ("overwrite", "keep"):
            mode = "overwrite"
        # 2026-10-21：kind=sex → 额外报告（性别报告）独立槽位；其余仍走主报告
        _kind = (request.data.get("kind") or "main").strip().lower()
        if _kind == "sex":
            slot = "report_file_sex" if _ext == ".docx" else "report_file_sex_pdf"
        else:
            # 2026-10-13：按扩展名分流 —— Word 与 PDF 各占一个槽位，互不覆盖
            slot = "report_file" if _ext == ".docx" else "report_file_pdf"
        fmt = "word" if _ext == ".docx" else "pdf"
        cur = getattr(pair, slot)
        prev_name = str(cur.name).rsplit("/", 1)[-1] if cur else ""
        now = timezone.now()

        if mode == "keep" and prev_name:
            entry = {"action": "keep", "filename": f.name, "prev_filename": prev_name, "format": fmt,
                     "by": getattr(request.user, "username", ""), "at": now.isoformat(), "size": f.size}
            hist = list(pair.report_history or [])
            hist.append(entry)
            pair.report_history = hist[-50:]
            pair.save(update_fields=["report_history", "updated_at"])
            log_audit(request, "UPDATE", pair,
                      {slot: {"old": prev_name, "new": prev_name,
                              "note": f"保留原有 {fmt.upper()} 未替换；本次上传 {f.name}"}})
            self._recompute_report_status(batch)
            data = NipptBioinfoPairSerializer(pair, context={"request": request}).data
            return Response({"message": f"已保留原 {fmt.upper()} 报告（仅记录本次上传）",
                             "mode": "keep", "format": fmt, "pair": data})

        action = "replace" if prev_name else "upload"
        # 2026-11-03：替换时先删旧实体，避免同名文件被 Django 追加 _7位随机串、也避免堆垃圾文件
        # 2026-11-04：删前把旧文件读进内存，保存失败则回滚（否则 DB 指向已删文件 → 报告 404）
        _bak_bytes = None
        if cur:
            try:
                with cur.storage.open(cur.name, "rb") as _fh:
                    _bak_bytes = _fh.read()
            except Exception:                      # noqa: BLE001
                _bak_bytes = None
            try:
                cur.delete(save=False)
            except Exception:                      # noqa: BLE001
                pass
        setattr(pair, slot, f)
        fields = [slot, "report_history", "updated_at"]
        if slot == "report_file_pdf":
            pair.report_pdf_stale = False        # 新 PDF 上传 → 清除「可能过期」标记
            fields.append("report_pdf_stale")
        entry = {"action": action, "filename": f.name, "prev_filename": prev_name, "format": fmt,
                 "by": getattr(request.user, "username", ""), "at": now.isoformat(), "size": f.size}
        hist = list(pair.report_history or [])
        hist.append(entry)
        pair.report_history = hist[-50:]
        try:
            pair.save(update_fields=fields)
        except Exception:
            # 新文件没落地 → 把刚删掉的旧文件写回，保持 DB 与磁盘一致
            if _bak_bytes is not None and prev_name:
                try:
                    from django.core.files.base import ContentFile
                    cur.storage.save(prev_name, ContentFile(_bak_bytes))
                except Exception:                  # noqa: BLE001
                    pass
            raise
        log_audit(request, "UPDATE", pair, {slot: {"old": prev_name, "new": f.name}})
        self._recompute_report_status(batch)
        data = NipptBioinfoPairSerializer(pair, context={"request": request}).data
        return Response({"message": (f"{fmt.upper()} 报告已上传" if action == "upload" else f"{fmt.upper()} 报告已替换"),
                         "mode": mode, "format": fmt, "pair": data})

    @action(detail=True, methods=["post"], url_path="complete-report")
    def complete_report(self, request, pk=None):
        """Reports：完成报告批次。

        · 准入：所有达标配对（有结果且 QC normal）都已上传报告 + 已选复核人/审核人
        · 完成时把达标配对两侧样本的 workflow_stage 置 COMPLETED
          → 案例管理里对应的 case 变成「已完成」
        · 未达标配对不参与（其 case 保持「有失败」，需重做/重采）
        """
        from django.contrib.auth import get_user_model
        User = get_user_model()
        batch = self.get_object()
        if batch.report_status == "COMPLETED":
            return Response({"error": "该批次报告已完成"}, status=400)

        todo = self._reportable_pairs(batch)                  # 达标（含人工豁免，豁免的也要推进到已完成）
        missing = [p for p in self._need_report_pairs(batch) if not p.has_report()]   # 豁免的不再要求报告
        exempt_n = len([p for p in todo if p.report_exempt])
        if missing:
            names = "、".join((p.case.pt_number or p.case.case_number) for p in missing)
            return Response({"error": f"以下配对还未上传报告：{names}"}, status=400)

        rid, aid = request.data.get("reviewer_id"), request.data.get("auditor_id")
        reviewer = User.objects.filter(id=rid).first() if rid else None
        auditor = User.objects.filter(id=aid).first() if aid else None
        if not reviewer or not auditor:
            return Response({"error": "请先选择复核人和审核人"}, status=400)

        now = timezone.now()
        ids = []
        for p in todo:
            ids += [str(x) for x in (p.mother_sample.case_sample_ids or [])]
            ids += [str(x) for x in (p.father_sample.case_sample_ids or [])]
        ids = list(dict.fromkeys(ids))

        # ── 备用样本：同一 test_sample_id（同一孕妇/同一疑父）但不属于任何配对的样本
        #    → is_active=False 退出 case 状态计算（阶段保持不动，与“重做替代”样本的处理一致）
        #    ⚠️ 不同疑父（HA/HB，test_id 不同）不受影响 → 必须等各自配对都完成，case 才算完成
        referenced = set()
        for pp in NipptBioinfoPair.objects.select_related("mother_sample", "father_sample"):
            referenced |= {str(x) for x in (pp.mother_sample.case_sample_ids or [])}
            referenced |= {str(x) for x in (pp.father_sample.case_sample_ids or [])}
        spare_ids = []
        for p in todo:
            own = {str(x) for x in (p.mother_sample.case_sample_ids or [])}
            own |= {str(x) for x in (p.father_sample.case_sample_ids or [])}
            tids = set(CaseSample.objects.filter(id__in=own).exclude(test_sample_id="")
                       .values_list("test_sample_id", flat=True))
            if not tids:
                continue
            for cs in CaseSample.objects.filter(case=p.case, is_active=True, test_sample_id__in=tids):
                if str(cs.id) not in referenced:
                    spare_ids.append(str(cs.id))
        spare_ids = list(dict.fromkeys(spare_ids))

        with transaction.atomic():
            if spare_ids:
                CaseSample.objects.filter(id__in=spare_ids).update(is_active=False)
            batch.report_reviewer = reviewer
            batch.report_auditor = auditor
            batch.report_reviewed_at = now
            batch.report_audited_at = now
            batch.report_status = "COMPLETED"
            batch.save(update_fields=["report_reviewer", "report_auditor", "report_reviewed_at",
                                      "report_audited_at", "report_status", "updated_at"])
            if ids:
                # COMPLETED 分支内部会同步案例级状态（sync_case_status_for_samples）
                update_wf(ids, "COMPLETED", "COMPLETE", batch.batch_number, request.user)

        log_audit(request, "UPDATE", batch, {"report_status": {"old": "TO_REVIEW", "new": "COMPLETED",
                                                              "note": f"复核 {reviewer.username} / 审核 {auditor.username}"}})
        _ex = f"（其中 {exempt_n} 个「不出报告」）" if exempt_n else ""
        return Response({"message": f"报告批次已完成（{len(todo)} 个达标配对{_ex}，{len(ids)} 个样本转入已完成）",
                         "advanced_samples": len(ids), "report_status": "COMPLETED"})

    # ── 2026-11-30 人工「不出报告」────────────────────────────────────────
    @action(detail=True, methods=["post"], url_path="set-report-exempt")
    def set_report_exempt(self, request, pk=None):
        """标记「不出报告」（体 {pair_ids:[...], reason:"..."}）。

        业务：有些样本因客户取消/退款等原因不出报告，但批次完成要求所有达标配对都有报告。
        规则（用户 2026-11-30 确认）：
        · 只对达标配对（有结果且 QC normal）生效；已上传报告的必须先删报告
        · 批次报告已完成（COMPLETED）后不可再改
        · 原因必填，写 WorkflowLog + AuditLog（案例管理可见）+ pair.report_history
        · 两侧 CaseSample 打 report_exempt 徽标
        """
        return self._do_report_exempt(request, pk, exempt=True)

    @action(detail=True, methods=["post"], url_path="clear-report-exempt")
    def clear_report_exempt(self, request, pk=None):
        """撤销「不出报告」（体同上，原因必填）。"""
        return self._do_report_exempt(request, pk, exempt=False)

    def _do_report_exempt(self, request, pk, exempt):
        from django.db import transaction as _tx

        batch = self.get_object()
        if batch.report_status == "COMPLETED":
            return Response({"error": "该批次报告已完成，不能再改「不出报告」"}, status=400)

        reason = (request.data.get("reason") or "").strip()
        if not reason:
            return Response({"error": "请填写原因"}, status=400)

        ids = request.data.get("pair_ids") or []
        if not ids and request.data.get("pair_id"):
            ids = [request.data.get("pair_id")]
        ids = [str(x) for x in ids]
        if not ids:
            return Response({"error": "请选择要操作的配对"}, status=400)

        pairs = list(batch.pairs.filter(id__in=ids)
                     .select_related("case", "mother_sample", "father_sample"))
        if len(pairs) != len(set(ids)):
            return Response({"error": "有配对不属于本批次"}, status=400)

        bad = []
        for p in pairs:
            tag = f"{p.case.pt_number or p.case.case_number}{p.father_label or ''}"
            qc = (p.qc_flag or "").strip()
            if not (p.result or "").strip() or qc:
                bad.append(f"{tag}：未达标（本来就不出报告，无需标记）")
            elif exempt and p.has_report():
                bad.append(f"{tag}：已上传报告，请先删除报告再标记")
            elif exempt and p.report_exempt:
                bad.append(f"{tag}：已经是「不出报告」")
            elif (not exempt) and not p.report_exempt:
                bad.append(f"{tag}：当前不是「不出报告」")
        if bad:
            return Response({"error": "；".join(bad[:6]) + ("…" if len(bad) > 6 else "")}, status=400)

        label = "不出报告" if exempt else "撤销不出报告"
        with _tx.atomic():
            for p in pairs:
                # 2026-12-15：写入逻辑抽到 apply_pair_report_exempt()（生信「亲缘临界不出」自动免报告复用）
                apply_pair_report_exempt(p, exempt, reason, request.user,
                                         request=request, batch_number=batch.batch_number)
            self._recompute_report_status(batch)

        return Response({
            "message": f"已{'标记' if exempt else '撤销'} {len(pairs)} 个配对「{label}」",
            "exempt": exempt, "count": len(pairs),
            "pairs": NipptBioinfoPairSerializer(pairs, many=True, context={"request": request}).data,
        })

    @action(detail=False, methods=["get"], url_path="lookup-pt")
    def lookup_pt(self, request):
        """按 PT 号跨批次定位（报告模块检索用，2026-11-30）。

        报告模块只能看到当前批次的配对；PT 检索在别的批次时，用它提示「在批次 X」并可跳转。
        """
        import re as _re
        raw = (request.query_params.get("pt") or "").strip()
        if not raw:
            return Response({"pt": raw, "results": []})
        # PT72630H / 72630HA / 72630 → 取数字主体（PT 号是案例级，后缀是疑父标签）
        m = _re.search(r"(\d{3,})", raw)
        if not m:
            return Response({"pt": raw, "results": []})
        digits = m.group(1)
        suffix = (raw[m.end():] or "").strip().upper()
        qs = (NipptBioinfoPair.objects
              .select_related("batch", "case")
              .filter(case__pt_number__icontains=digits)
              .order_by("-batch__created_at"))
        if suffix:
            pool = list(qs[:300])
            exact = [p for p in pool if (p.father_label or "").upper() == suffix]
            # 精确优先（H 不吞 HA/HB）；没有精确命中再按前缀兜底（用户只输 H 想找这个男性）
            picked = exact or [p for p in pool if (p.father_label or "").upper().startswith(suffix)]
            qs = picked
        out = {}
        for p in list(qs)[:300]:
            e = out.setdefault(str(p.batch_id), {
                "batch_id": str(p.batch_id), "batch_number": p.batch.batch_number,
                "report_status": p.batch.report_status, "pairs": [],
            })
            e["pairs"].append({
                "id": str(p.id), "pt_number": p.case.pt_number or "",
                "case_number": p.case.case_number, "father_label": p.father_label or "",
                "has_report": p.has_report(), "report_exempt": p.report_exempt,
            })
        results = sorted(out.values(), key=lambda x: x["batch_number"], reverse=True)
        return Response({"pt": raw, "results": results})

    @action(detail=True, methods=["post"])
    def add_manual_pair(self, request, pk=None):
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response({"error": "Batch already completed"}, status=400)
        mid = request.data.get("mother_sample_id")
        fid = request.data.get("father_sample_id")
        if not mid or not fid:
            return Response({"error": "mother_sample_id and father_sample_id required"}, status=400)
        try:
            mother = NipptBioinfoSample.objects.get(id=mid, batch=batch)
            father = NipptBioinfoSample.objects.get(id=fid, batch=batch)
        except NipptBioinfoSample.DoesNotExist as e:
            return Response({"error": str(e)}, status=404)
        if mother.role != "MOTHER":
            return Response({"error": "mother must be MOTHER"}, status=400)
        label = request.data.get("father_label") or ""
        if not label:
            # 2026-11-09：优先用父方样本自己的 H 后缀（PT72482HB → HB），没后缀才按已有条数推
            from .serializers import father_label_of as _fl_of
            _all_f = NipptBioinfoPair.objects.filter(batch=batch, mother_sample=mother).count()
            label = _fl_of(father, _all_f, _all_f + 1)
        pair = NipptBioinfoPair.objects.create(
            batch=batch, case=mother.case, mother_sample=mother,
            father_sample=father, father_label=label, is_cross_batch=True)
        return Response(NipptBioinfoPairSerializer(pair).data, status=201)

    @action(detail=True, methods=["get"])
    def appendable_samples(self, request, pk=None):
        """本批次「可以补做配对」的疑父样本（2026-11-18）。

        场景：旧配对因女性浓度低失败 → 男性退回 BIOINFO；母亲重采/补样后建的新批次
        在创建时他还没回到 BIOINFO（当时是 BIOINFO_FAILED），没被带进去；批次完成后再也进不来。
        """
        from .models import NipptHybSeqSample
        batch = self.get_object()
        case_ids = set(batch.samples.values_list("case_id", flat=True))
        case_ids |= set(batch.pairs.values_list("case_id", flat=True))
        in_batch = set()
        for smp in batch.samples.all():
            for cid in (smp.case_sample_ids or []):
                in_batch.add(str(cid))
        items = []
        for cs in (CaseSample.objects
                   .filter(case_id__in=case_ids, is_active=True, role="ALLEGED_FATHER",
                           workflow_stage__in=["BIOINFO", "BIOINFO_FAILED"])
                   .select_related("case", "sample")):
            if str(cs.id) in in_batch:
                continue
            hs = (NipptHybSeqSample.objects
                  .filter(case_sample_ids__contains=[str(cs.id)],
                          batch__status="COMPLETED", qc_status="PASS")
                  .select_related("batch").first())
            if hs is None:
                continue
            mother = NipptBioinfoSample.objects.filter(
                batch=batch, case_id=cs.case_id, role="MOTHER").first()
            items.append({
                "case_sample_id": str(cs.id),
                "test_sample_id": cs.test_sample_id or "",
                "patient_name": getattr(cs.sample, "patient_name", "") or hs.patient_name,
                "case_number": cs.case.case_number,
                "pt_number": cs.case.pt_number or "",
                "workflow_stage": cs.workflow_stage,
                "hybseq_batch": hs.batch.batch_number,
                "has_mother_in_batch": bool(mother),
            })
        return Response({"batch": batch.batch_number, "count": len(items), "items": items})

    @action(detail=True, methods=["post"])
    def append_pair(self, request, pk=None):
        """把待分析的疑父补进本批次并与本批次母亲配对（允许已完成批次，2026-11-18）。"""
        from .models import NipptHybSeqSample, NipptBioinfoPair
        from .serializers import father_label_of

        batch = self.get_object()
        cs_id = str(request.data.get("case_sample_id") or "").strip()
        if not cs_id:
            return Response({"error": "case_sample_id required"}, status=400)
        cs = (CaseSample.objects.filter(id=cs_id, is_active=True)
              .select_related("case", "sample").first())
        if cs is None:
            return Response({"error": "案例样本不存在或已停用"}, status=404)
        if cs.role != "ALLEGED_FATHER":
            return Response({"error": "只能补疑父样本"}, status=400)
        if cs.workflow_stage not in ("BIOINFO", "BIOINFO_FAILED"):
            return Response({"error": "该样本当前阶段为 %s，只有待分析/生信失败的样本需要补做"
                                      % cs.workflow_stage}, status=400)
        hs = (NipptHybSeqSample.objects
              .filter(case_sample_ids__contains=[str(cs.id)],
                      batch__status="COMPLETED", qc_status="PASS")
              .select_related("batch").first())
        if hs is None:
            return Response({"error": "找不到该样本已完成的杂交测序记录"}, status=400)
        mother = NipptBioinfoSample.objects.filter(
            batch=batch, case_id=cs.case_id, role="MOTHER").first()
        if mother is None:
            return Response({"error": "本批次里没有该案例的母亲样本，无法配对"}, status=400)

        father = None
        for smp in NipptBioinfoSample.objects.filter(
                batch=batch, case_id=cs.case_id, role="ALLEGED_FATHER"):
            if str(cs.id) in [str(x) for x in (smp.case_sample_ids or [])]:
                father = smp
                break
        created_sample = False
        if father is None:
            father = NipptBioinfoSample.objects.create(
                batch=batch, case=cs.case,
                patient_name=getattr(cs.sample, "patient_name", "") or hs.patient_name,
                role="ALLEGED_FATHER", category=hs.category,
                case_sample_ids=hs.case_sample_ids,
                source_hybseq_sample_id=str(hs.id),
            )
            created_sample = True
        if NipptBioinfoPair.objects.filter(
                batch=batch, mother_sample=mother, father_sample=father).exists():
            return Response({"error": "该配对已存在"}, status=400)

        label = father_label_of(father)
        m_hs = NipptHybSeqSample.objects.filter(
            id=mother.source_hybseq_sample_id).select_related("batch").first()
        src_hs_id = str((batch.bioinfo_data or {}).get("source_hybseq_batch_id") or "")
        pair = NipptBioinfoPair.objects.create(
            batch=batch, case=cs.case, mother_sample=mother, father_sample=father,
            father_label=label,
            is_cross_batch=(str(hs.batch_id) != src_hs_id),
            mother_source_batch=(m_hs.batch.batch_number if m_hs else ""),
            father_source_batch=hs.batch.batch_number,
        )
        try:
            log_audit(request, "APPEND_PAIR", batch, {
                "pair_id": str(pair.id), "case": cs.case.case_number,
                "sample": cs.test_sample_id, "label": label,
                "created_sample": created_sample, "father_from": hs.batch.batch_number,
            })
        except Exception:      # 审计失败不影响补对
            pass
        return Response(NipptBioinfoPairSerializer(pair).data, status=201)

    @action(detail=True, methods=["get"])
    def export_template(self, request, pk=None):
        """Download CSV template with pair info pre-filled (including metric columns)"""
        batch = self.get_object()
        pairs = batch.pairs.select_related("case").order_by("case__case_number", "father_label")
        import csv, io
        output = io.StringIO()
        writer = csv.writer(output)
        # 14 列：不再含 cpi / cpi_combined（cpi 由 result 自动派生）；result 前新增 auto_result
        # auto_result = 分析系统自动生成的结果（人工从分析系统转录，不落库，仅用于上传时核对）
        writer.writerow([
            "case_number", "pt_number", "father_label",
            "auto_result", "result", "note",
            # 指标列顺序：layers → het_ratio → y_ratio → concentration（母、父各 4）
            "mother_layers", "mother_het_ratio", "mother_y_ratio", "mother_concentration",
            "father_layers", "father_het_ratio", "father_y_ratio", "father_concentration",
        ])
        for p in pairs:
            writer.writerow([
                p.case.case_number, p.case.pt_number or "", p.father_label,
                "", NIPPT_RESULT_LETTER.get(p.result, ""), p.note or "",
                p.mother_layers or "", p.mother_het_ratio or "", p.mother_y_ratio or "", p.mother_concentration or "",
                p.father_layers or "", p.father_het_ratio or "", p.father_y_ratio or "", p.father_concentration or "",
            ])
        response = HttpResponse(output.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="bioinfo_{batch.batch_number}_template.csv"'
        return response

    @action(detail=True, methods=["post"])
    def import_cpi(self, request, pk=None):
        """Import result (Y/N/O) + metrics from CSV or Excel file.

- result / auto_result 取值 Y=支持 N=不支持 O=临界（兼容旧模板全称）
- auto_result 与 result 同时有值且不一致 → **整批中止**，不写入任何行
- cpi 不再从文件读取，按 result 自动派生（支持=10000 / 不支持=0.0001 / 临界与空=空）
- auto_result 不落库，仅用于核对
"""
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response({"error": "Batch already completed"}, status=400)
        uploaded = request.FILES.get("file")
        if not uploaded:
            return Response({"error": "No file uploaded"}, status=400)
        # Parse（2026-10-13 加固：坏文件 / 非 UTF-8 编码 / 老版 .xls 一律 400 友好提示，不再 500）
        rows = []
        fname = uploaded.name.lower()
        try:
            if fname.endswith(".csv"):
                import csv, io
                content_bytes = uploaded.read()
                content_str = None
                for _enc in ("utf-8-sig", "gbk", "latin-1"):   # 编码逐级兜底（GBK 的化验单很常见）
                    try:
                        content_str = content_bytes.decode(_enc)
                        break
                    except UnicodeDecodeError:
                        continue
                if content_str is None:
                    return Response({"error": "CSV 编码无法识别，请另存为 UTF-8 后上传"}, status=400)
                reader = csv.DictReader(io.StringIO(content_str))
                rows = list(reader)
            elif fname.endswith(".xls"):
                # openpyxl 只支持 .xlsx；老版 .xls 以前会直接 500，这里给出明确指引
                return Response({"error": "不支持老版 .xls，请用 Excel 另存为 .xlsx 后上传"}, status=400)
            elif fname.endswith(".xlsx"):
                import openpyxl
                wb = openpyxl.load_workbook(uploaded, read_only=True)
                ws = wb.active
                headers = [str(cell.value or "") for cell in next(ws.iter_rows(min_row=1, max_row=1))]
                for row in ws.iter_rows(min_row=2, values_only=True):
                    rows.append(dict(zip(headers, [str(v) if v is not None else "" for v in row])))
            else:
                return Response({"error": "Unsupported format. Use .csv or .xlsx"}, status=400)
        except Exception as exc:
            return Response({"error": "文件无法解析（可能已损坏、被加密或格式不符）：%s" % exc}, status=400)
        # ── 单元格归一化：na / N/A / nan / - / null 等一律视为空（不覆盖原值、不报错）──
        rows = [{k: nippt_cell_norm(v) for k, v in r.items()} for r in rows]

        # Build pair index（模板格式：三键精确匹配）
        pair_index = {}
        # Build PT index（管线格式：按 PT 号自动匹配，仅限本批次）
        pt_index = {}
        paired_sample_ids = set()
        for p in batch.pairs.select_related("case"):
            key = (p.case.case_number, p.case.pt_number or "", p.father_label)
            pair_index[key] = p
            pt_index.setdefault(nippt_pt_norm(p.case.pt_number or ""), []).append(p)
            paired_sample_ids.add(str(p.mother_sample_id))
            paired_sample_ids.add(str(p.father_sample_id))
        # 未配对样本索引（按 PT 号）：只有一侧数据时写到样本行指标
        unpaired_mother_index = {}
        unpaired_father_index = {}
        for s in batch.samples.select_related("case"):
            if str(s.id) in paired_sample_ids:
                continue
            k = nippt_pt_norm(s.case.pt_number or "")
            (unpaired_mother_index if s.role == "MOTHER" else unpaired_father_index).setdefault(k, []).append(s)

        # ── 格式判定：管线原始格式（W/H 文件名列）还是标准 14 列模板 ──
        _hdr = {str(k).strip().lower() for k in (rows[0].keys() if rows else [])}
        is_pipeline = ("w" in _hdr and "h" in _hdr and "case_number" not in _hdr)

        def _row_get(row, name):
            """按列名取值（忽略大小写/空白）"""
            for k, v in row.items():
                if str(k).strip().lower() == name:
                    return v
            return ""
        METRIC_FIELDS = [
            "mother_layers", "mother_concentration", "mother_het_ratio", "mother_y_ratio",
            "father_layers", "father_concentration", "father_het_ratio", "father_y_ratio",
        ]
        # ── Pass 1：解析 + 校验 + 收集 auto_result/result 不一致 ──
        parsed = []       # [(pair, upd, result_enum|None)]
        errors = []
        mismatches = []
        warnings = []
        matched = []      # 管线模式：自动匹配成功的行（配对）
        sample_matched = []   # 只有一侧数据时落到"未配对样本"的行
        for i, row in enumerate(rows, start=2):
            # ── 行身份：PT 号（pt_number 列 或 W/H 文件名）+ 父标签 ──
            h_raw = str(_row_get(row, "h") or "")
            w_raw = str(_row_get(row, "w") or "")
            pt_h, label_file, pt_w = nippt_pipeline_parse_name(h_raw, w_raw)
            pt_col = nippt_pt_norm(_row_get(row, "pt_number"))
            pt_key = pt_col or nippt_pt_norm(pt_h) or nippt_pt_norm(pt_w)
            label = str(_row_get(row, "father_label") or "").strip().upper() or label_file
            if not pt_key:
                errors.append(
                    f"行 {i}: 无法确定 PT 号（H 列='{h_raw}'，W 列='{w_raw}'，pt_number 列="
                    f"'{_row_get(row, 'pt_number')}'）")
                continue

            # 两侧是否有数据：该侧文件名叫得出 PT、该侧任一指标非空，或（模板格式）填了 father_label
            # 注意：模板行可能"只填 result 不填指标"，此时 father_label='H' 说明这是配对行，不能当"只有孕妇"
            f_side = ["father_layers", "father_concentration", "father_het_ratio", "father_y_ratio"]
            m_side = ["mother_layers", "mother_concentration", "mother_het_ratio", "mother_y_ratio"]
            label_col = str(_row_get(row, "father_label") or "").strip()
            has_f = (bool(pt_h) or bool(label_col)
                     or any(str(_row_get(row, f) or "").strip() for f in f_side))
            has_m = bool(pt_w) or any(str(_row_get(row, f) or "").strip() for f in m_side)

            auto_raw = str(_row_get(row, "auto_result") or "").strip().upper()
            result_raw = str(_row_get(row, "result") or "").strip().upper()
            auto_enum = NIPPT_LETTER_RESULT.get(auto_raw) if auto_raw else None
            result_enum = NIPPT_LETTER_RESULT.get(result_raw) if result_raw else None
            if auto_raw and not auto_enum:
                errors.append(f"行 {i}: invalid auto_result '{auto_raw}'（允许 Y/N/O 或 支持/不支持/临界）")
                continue
            if result_raw and not result_enum:
                errors.append(f"行 {i}: invalid result '{result_raw}'（允许 Y/N/O 或 支持/不支持/临界）")
                continue

            pair = None
            target_sample = None
            write_result = False
            if has_f:
                # ── 有疑父数据：按 PT 找配对（同 PT 多父时用文件名标签缩小）──
                cands = pt_index.get(pt_key, [])
                label_ord = nippt_father_label_ord(label)
                if len(cands) == 1:
                    # 2026-11-20：唯一配对也必须校验标签序号 —— 否则同一 PT 的 HA 行会把结果
                    # 覆盖到 HB 上（该 PT 在本批次只有 HB 时，HA 的行会命中这唯一的配对）
                    _only = cands[0]
                    _only_ord = nippt_father_label_ord(_only.father_label)
                    if label_ord and _only_ord and label_ord != _only_ord:
                        errors.append(
                            f"行 {i}: 文件疑父标签 '{label}'（第{label_ord}个疑父）与本批次该 PT 的唯一疑父 "
                            f"'{_only.father_label}'（第{_only_ord}个）不符 → 已跳过，未覆盖已有结果")
                        continue
                    pair = _only
                elif len(cands) > 1:
                    narrowed = [p for p in cands if (p.father_label or "").upper() == label]
                    if len(narrowed) != 1 and label_ord:
                        # H 与 HA 视为同一个（第 1 个疑父），HB=第 2 个…
                        narrowed = [p for p in cands
                                    if nippt_father_label_ord(p.father_label) == label_ord]
                    if len(narrowed) != 1:
                        errors.append(
                            f"行 {i}: PT={pt_key} 在本批次有 {len(cands)} 个疑父样本，标签='{label}' 无法唯一确定 → 已跳过")
                        continue
                    pair = narrowed[0]
                else:
                    s_cands = unpaired_father_index.get(pt_key, [])
                    if len(s_cands) == 1:
                        target_sample = s_cands[0]
                    elif len(s_cands) > 1:
                        errors.append(f"行 {i}: PT={pt_key} 在本批次有 {len(s_cands)} 个未配对疑父样本 → 已跳过")
                        continue
                    else:
                        errors.append(
                            f"行 {i}: 本批次没有 PT={pt_key} 的配对或未配对样本（H 文件名='{h_raw}'）→ 已跳过")
                        continue
                if pair is not None:
                    write_result = True
                    if pt_w and pt_h and nippt_pt_norm(pt_w) != nippt_pt_norm(pt_h):
                        warnings.append(
                            f"行 {i}: 母/父文件名 PT 号不一致（W={pt_w} / H={pt_h}），已按 H 列匹配")
                    matched.append({"row": i, "case_number": pair.case.case_number,
                                    "pt_number": pair.case.pt_number or "",
                                    "father_label": pair.father_label, "h_file": h_raw})
                else:
                    if result_raw:
                        warnings.append(
                            f"行 {i}: 未配对样本没有 CPI 结果字段，文件里的 result='{result_raw}' 已忽略")
                    sample_matched.append({"row": i, "kind": "未配对疑父样本",
                                           "case_number": target_sample.case.case_number,
                                           "pt_number": target_sample.case.pt_number or "",
                                           "name": target_sample.patient_name})
            else:
                # ── 只有孕妇（H 为 na/空）：先找未配对母样本，再找配对；只写母侧指标，不动 result/cpi ──
                s_cands = unpaired_mother_index.get(pt_key, [])
                p_cands = pt_index.get(pt_key, [])
                if len(s_cands) == 1 and not p_cands:
                    target_sample = s_cands[0]
                elif len(p_cands) == 1 and not s_cands:
                    pair = p_cands[0]
                elif not s_cands and not p_cands:
                    errors.append(f"行 {i}: 本批次没有 PT={pt_key} 的样本或配对（W 文件名='{w_raw}'）→ 已跳过")
                    continue
                else:
                    errors.append(
                        f"行 {i}: PT={pt_key} 匹配不唯一（未配对母样本 {len(s_cands)} 个、配对 {len(p_cands)} 个）"
                        f" → 已跳过，请人工确认")
                    continue
                if result_raw:
                    warnings.append(
                        f"行 {i}: 只有孕妇的行不含 CPI 结果，文件里的 result='{result_raw}' 已忽略")
                if pair is not None:
                    matched.append({"row": i, "case_number": pair.case.case_number,
                                    "pt_number": pair.case.pt_number or "",
                                    "father_label": pair.father_label, "h_file": h_raw,
                                    "mother_only": True})
                else:
                    sample_matched.append({"row": i, "kind": "未配对母样本",
                                           "case_number": target_sample.case.case_number,
                                           "pt_number": target_sample.case.pt_number or "",
                                           "name": target_sample.patient_name})

            # 一致性核对：仅对会写入 result 的配对行生效（只有孕妇的行不含 CPI，不参与核对）
            if write_result and auto_enum and result_enum and auto_enum != result_enum:
                mismatches.append({
                    "row": i, "case_number": pair.case.case_number,
                    "pt_number": pair.case.pt_number or "", "father_label": pair.father_label,
                    "auto_result": auto_raw, "result": result_raw,
                })
                continue

            upd = {"updated_at": timezone.now()}
            if pair is not None:
                note_s = str(_row_get(row, "note") or "").strip()
                if note_s:
                    upd["note"] = note_s
                fields = METRIC_FIELDS
            else:
                # 未配对样本：该侧指标 → 样本行字段（father_layers → layers 等）；样本无 note 字段、无 updated_at
                fields = m_side if (target_sample.role == "MOTHER") else f_side
                upd = {"processed_at": timezone.now()}
            bad = False
            for f in fields:
                val_s = str(_row_get(row, f) or "").strip()
                if val_s:
                    try:
                        v = nippt_parse_metric_number(val_s)
                    except (ValueError, TypeError):
                        errors.append(f"行 {i}: invalid {f} '{val_s}'")
                        bad = True
                        break
                    if not math.isfinite(v):
                        # 2026-11-30：inf / nan 视为「无法计算」，留空并提示，绝不入库
                        warnings.append(f"行 {i}: {f}='{val_s}' 不是有限数值（inf/nan）→ 已留空")
                        continue
                    upd[f if pair is not None else f.split("_", 1)[1]] = v
            if bad:
                continue
            parsed.append((pair, target_sample, upd, result_enum, write_result))

        # 有不一致 → 整批中止，一行都不写入
        if mismatches:
            return Response({
                "error": f"导入已中止：auto_result 与 result 不一致 {len(mismatches)} 行，请核对后再上传",
                "aborted": True,
                "mismatch_count": len(mismatches),
                "mismatches": mismatches[:20],
                "errors": errors[:20],
                "total_rows": len(rows),
            }, status=400)

        # ── Pass 2：写入（配对：cpi 由 result 自动派生；未配对样本：只写该侧指标）──
        updated = 0
        samples_updated = 0
        for pair, target_sample, upd, result_enum, write_result in parsed:
            if pair is not None:
                if write_result:
                    # 文件里 result 为空 → 结果就为空（低浓度样本可能没有结果），不再保留库内原值
                    final_result = result_enum if result_enum is not None else ""
                    upd["result"] = final_result
                    upd["cpi"] = NIPPT_CPI_BY_RESULT.get(final_result)
                NipptBioinfoPair.objects.filter(id=pair.id).update(**upd)
                updated += 1
            else:
                NipptBioinfoSample.objects.filter(id=target_sample.id, batch=batch).update(**upd)
                samples_updated += 1
        skipped = len(errors)
        if is_pipeline or samples_updated or matched or sample_matched:
            msg = f"导入完成：配对更新 {updated} 行"
            if samples_updated:
                msg += f"、未配对样本更新 {samples_updated} 行"
            msg += f"，跳过 {skipped} 行"
        else:
            msg = f"Updated {updated}, skipped {skipped}"
        return Response({
            "message": msg,
            "mode": "pipeline" if is_pipeline else "template",
            "updated": updated, "samples_updated": samples_updated, "skipped": skipped,
            "errors": errors[:20], "total_rows": len(rows), "mismatches": [],
            "matched": matched[:50], "sample_matched": sample_matched[:50], "warnings": warnings[:20],
        })

    # destroy 由 NipptBatchDeleteMixin 提供



