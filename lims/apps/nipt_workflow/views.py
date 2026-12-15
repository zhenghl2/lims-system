"""NIPT 分步批次 API（阶段2：提取 / 建库）。

设计要点（对应方案 §15）：
- 路径平铺：`/api/v1/nipt/extraction/…`、`/api/v1/nipt/library/…`
- **不改 `SampleRun` 任何行为**：旧 `/runs/{id}/save_extraction/` 继续可用（对照/回退）
- `save_*` 的 body 与旧接口**完全一致**（`{extraction_data: {...}, extraction_method: ...}` /
  `{library_data: {...}, library_method: ...}`），只是把落点从 run 换成批次
- 签名复用 `workflows.views.SampleRunViewSet._resolve_workflow_signers`（同一套签名人+密码校验）
- 照片复用 `workflows.nipt_run_photos`（namespace `nipt_workflow/<batch_id>/<module>/`）
- `Sample.status` 只在 complete 时**向前推进**（panel 限定 + 只升不降）
"""
import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from lims.apps.samples.models import Sample
from lims.apps.workflows.nipt_run_photos import delete_run_photo, ensure_thumb, store_run_photo
from lims.apps.workflows.views import SampleRunViewSet

from .models import (NiptBioinformaticsBatch, NiptBioinformaticsSample,
                     NiptExtractionBatch, NiptExtractionSample,
                     NiptLibraryBatch, NiptLibrarySample,
                     NiptPoolingBatch, NiptPoolingSample,
                     NiptSequencingBatch, NiptSequencingSample)
from .serializers import (CreateExtractionBatchSerializer, CreateLibraryBatchSerializer,
                          NiptBioinformaticsBatchDetailSerializer, NiptBioinformaticsBatchListSerializer,
                          NiptExtractionBatchDetailSerializer, NiptExtractionBatchListSerializer,
                          NiptLibraryBatchDetailSerializer, NiptLibraryBatchListSerializer,
                          NiptPoolingBatchDetailSerializer, NiptPoolingBatchListSerializer,
                          NiptSequencingBatchDetailSerializer, NiptSequencingBatchListSerializer)

NIPT_PANELS = ("NIPT", "NIPT_PLUS", "NIPT_FULL", "twin_basic")

#: 批次完成后仍允许补改的字段（补照片）；其余字段保持锁定
PHOTO_ONLY_KEYS = {"photos", "photos_female", "photos_male"}

_LADDER = ["REGISTERED", "RECEIVING", "RECEIVED", "ACCEPTED", "PRE_PROCESSING",
           "PLASMA_SEPARATED", "EXTRACTION", "LIBRARY_PREP", "POOLING", "SEQUENCING",
           "BIOINFORMATICS", "COMPLETED"]


def _advance_sample_status(sample_ids, target):
    """把样本状态**向前**推到 target：panel 限定 NIPT*，已超过 target 的一律跳过。"""
    if not sample_ids or target not in _LADDER:
        return 0
    tgt = _LADDER.index(target)
    moved = 0
    for s in Sample.objects.filter(id__in=sample_ids, panel__code__in=NIPT_PANELS).only("id", "status"):
        cur = s.status or "REGISTERED"
        if cur in _LADDER and _LADDER.index(cur) < tgt:
            Sample.objects.filter(id=s.id).update(status=target, updated_at=timezone.now())
            moved += 1
    return moved


def _sync_index_report_codes(batch):
    """把测序批次 index 表里的 Report Code 回写到样本（报告页 / 报告模板都用它）。
    原来这个值只存在 sequencing_data.index_samples 里，Sample.report_code 一直是空。"""
    idx = (getattr(batch, "sequencing_data", None) or {}).get("index_samples") or []
    n = 0
    for it in idx:
        vg = (it or {}).get("vgId") or ""
        code = (it or {}).get("reportCode") or ""
        if not vg or not code:
            continue
        n += (Sample.objects.filter(vg_id=vg, panel__code__in=NIPT_PANELS)
              .exclude(report_code=code).update(report_code=code))
    return n


# 生信失败 / QC 不合格的 qc_status 取值（这些样本不出报告）
_BIO_FAIL_VALUES = {"FAIL", "低浓度", "高GC", "数据量不足", "多条染色体临界", "其他"}


def _create_reports_for_bioinformatics(batch, user, request=None):
    """2026-11-10：生信批次完成后，自动为样本建报告草稿（DRAFT），
    这样样本直接出现在报告模块，可以直接审核并生成报告。
    跳过：QC 质控样本、生信失败/QC 不合格样本。已存在报告的不重复建。"""
    from datetime import date
    from lims.apps.reports.models import Report, ReportTemplate
    from lims.apps.organizations.models import Site

    bio_all = batch.bioinformatics_data or {}
    site = getattr(batch, "site", None) or (getattr(user, "site", None) if user else None) \
        or Site.objects.filter(is_active=True).first()
    today = date.today().strftime("%Y%m%d")
    created, skipped, eligible = 0, [], []

    # test_option → 模板 code（按面板/项目类型选模板）
    TOPT_TEMPLATE = {"Plus": "nipt_plus_v1_zh", "Basic All": "nipt_basic_all_v1_zh"}

    for bs in batch.samples.select_related("sample__panel"):
        sample = bs.sample
        if bs.is_qc:
            skipped.append((sample.sample_id, "QC质控样本"))
            continue
        bio = bio_all.get(str(bs.id)) or {}
        qc_val = str(bio.get("qc_status") or "").strip()
        failed = (str(bs.qc_status or "").upper() == "FAIL"
                  or str(bs.status or "") == "FAILED_QC"
                  or str(sample.status or "") == "REJECTED"
                  or qc_val in _BIO_FAIL_VALUES)
        if failed:
            skipped.append((sample.sample_id, "生信失败/QC不合格(%s)" % (qc_val or bs.qc_status)))
            continue
        if Report.objects.filter(sample=sample).exists():
            skipped.append((sample.sample_id, "已存在报告"))
            eligible.append(sample.id)   # 已有报告也算「可完成」
            continue

        code = TOPT_TEMPLATE.get(sample.test_option or "", "nipt_v1_zh")
        tpl = ReportTemplate.objects.filter(code=code, is_active=True).first()
        if not tpl:
            tpl = ReportTemplate.objects.filter(panel=sample.panel, is_active=True).first()
        if not tpl:
            tpl = ReportTemplate.objects.create(
                panel=sample.panel,
                code="%s_v1_zh" % (sample.panel.code.lower() if sample.panel else "nipt"),
                name="%s Report" % (sample.panel.name if sample.panel else "NIPT"),
                language="zh", version=1,
                template_content={"title": "NIPT Report", "version": 1},
                site=site, created_by=user,
            )

        seq = Report.objects.filter(report_number__startswith="RPT-%s" % today).count() + 1
        content = {
            "batch_number": batch.batch_number,
            "panel": sample.panel.code if sample.panel else "",
            "test_option": sample.test_option or "",
            "sample_barcode": sample.sample_id,
            "patient_id": sample.patient_id,
            "patient_name": sample.patient_name,
            "patient_dob": str(sample.patient_dob) if sample.patient_dob else None,
            "patient_sex": sample.patient_sex,
            "collection_date": str(sample.collection_date) if sample.collection_date else None,
            "receipt_date": str(sample.receipt_date) if sample.receipt_date else None,
            "ordering_physician": sample.ordering_physician,
            "ordering_facility": sample.ordering_facility,
            # 生信结果（report_generator.build_context 与本流程共用同一套 key）
            "results": bio,
            "qc_status": qc_val or bs.qc_status or "",
            "status": "DRAFT",
            "version": 1,
            "generated_at": timezone.now().isoformat(),
            "generated_by": (("%s %s" % (user.first_name, user.last_name)).strip() or user.username) if user else "",
        }
        # 2026-12-14：新报告默认把「接收编号」填进 发送报告ID（与报告页自动回填同一规则；
        # 只填空值，之后仍可在报告页内联编辑覆盖）
        if not (sample.send_report_id or "").strip() and (sample.external_id or "").strip():
            sample.send_report_id = sample.external_id.strip()
            sample.save(update_fields=["send_report_id", "updated_at"])

        rep = Report.objects.create(
            report_number="RPT-%s-%04d" % (today, seq),
            sample=sample,
            run_sample=None,          # 新分步流程没有 RunSample
            template=tpl,
            site=site,
            content=content,
        )
        # 2026-12-15：自动建报告草稿 → 审计（报告「记录」抽屉）
        try:
            from lims.apps.audit.utils import log_audit
            log_audit(request, "CREATE", rep, changes={
                "report_number": {"old": "", "new": rep.report_number},
                "batch_number": {"old": "", "new": batch.batch_number},
                "sample": {"old": "", "new": sample.sample_id},
            }, entity_type="report", entity_repr=rep.report_number,
                site_id=getattr(rep, "site_id", None))
        except Exception:
            pass
        created += 1
        eligible.append(sample.id)

    return created, skipped, eligible


class _StepBatchViewSet(viewsets.GenericViewSet,
                        mixins.ListModelMixin, mixins.RetrieveModelMixin,
                        mixins.CreateModelMixin, mixins.DestroyModelMixin):
    """批次 ViewSet 公共部分：list/retrieve/create/destroy/photos/save/complete/reopen。"""

    DATA_KEY = ""          # 'extraction_data' / 'library_data'
    METHOD_KEY = ""        # 'extraction_method' / 'library_method'
    PHOTO_MODULE = ""      # 'extraction' / 'library'
    COMPLETE_STATUS = ""   # complete 后样本应推进到的 Sample.status
    PENDING_LABEL = ""

    def get_serializer_class(self):
        return self.list_serializer_class if self.action == "list" else self.detail_serializer_class

    def destroy(self, request, *args, **kwargs):
        """2026-11-05（用户口径）：已完成的批次不允许删除；其余可删。

        删除批次会级联删掉批次内的样本行，样本因此回到上游「待处理」，可重新建批次。
        """
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response({"error": "该批次已完成，不能删除"}, status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)

    # ── 保存实验数据（body 与旧 /runs/{id}/save_* 一致）──
    def _save_data(self, request):
        batch = self.get_object()
        body = request.data or {}
        payload = body.get(self.DATA_KEY) or {}
        if not isinstance(payload, dict):
            payload = {}
        if batch.status == "COMPLETED":
            # 完成后只允许「补照片」：payload 里除照片字段外还有内容就拒绝
            extra = set(payload.keys()) - PHOTO_ONLY_KEYS
            if extra:
                return Response({"error": "批次已完成，仅可补传实验照片；如需修改其他内容请先「撤销完成」"},
                                status=status.HTTP_400_BAD_REQUEST)

        cur = dict(getattr(batch, self.DATA_KEY) or {})
        cur.update(payload)
        setattr(batch, self.DATA_KEY, cur)

        method = body.get(self.METHOD_KEY) or ""
        if not method:
            # 2026-11-05：测序页只发 {sequencing_data:{platform, chip, …}}，顶层没有 platform，
            # 结果 platform 列一直是空 → 刷新后「芯片类型」下拉因为 disabled={!platform} 变灰。
            method = str(payload.get(self.METHOD_KEY) or "")
        if method:
            setattr(batch, self.METHOD_KEY, method)
        # 芯片类型同理（JSON 里叫 chip），同步到 chip_type 列，列表/详情可直接用
        if "chip" in payload and hasattr(batch, "chip_type"):
            batch.chip_type = str(payload.get("chip") or "")[:30]
        region = body.get("region") or ""
        if region:
            batch.region = region
        if batch.status == "DRAFT":
            batch.status = "IN_PROGRESS"
        batch.save()

        # 2026-10-21：保存提取数据时就把孔板布局回写成样本孔位（不必等到完成）
        if hasattr(batch, "extraction_data"):
            self._sync_wells_from_plate_layout(batch)

        # 2026-12-08：保存只写批次 JSON（结果），不落样本行、不进下一步；
        # 行的同步与报告生成统一放到「完成本步」。
        self._apply_sample_results(batch, payload.get("sample_results") or {})
        return Response(self.detail_serializer_class(batch).data)

    def _apply_row_payload(self, batch, payload):
        """把按「样本行 id」组织的 payload 落到行上（默认不做；生信重写）。"""
        return 0

    def _apply_sample_results(self, batch, results):
        """把组件的 sample_results（按 vgId / 条码 / sample_id 索引）落到本批次样本行的 QC 上。

        只写本批次的行与 `Sample.status` 无关 → 不影响看板，也不影响旧 run。
        """
        if not results:
            return 0
        rows = list(batch.samples.select_related("sample"))
        idx = {}
        for r in rows:
            for k in (r.sample.vg_id, r.sample.sample_id, r.barcode, str(r.sample_id)):
                if k:
                    idx[k] = r
        n = 0
        for key, val in results.items():
            r = idx.get(key) or idx.get(str(key))
            if r is None or not isinstance(val, dict):
                continue
            qc = val.get("qc") or val.get("qc_status") or ""
            note = val.get("note") or val.get("qc_note") or ""
            upd = {}
            if qc:
                passed = str(qc).upper().startswith("PASS")
                upd["qc_status"] = "PASS" if passed else "FAIL"
                upd["status"] = "PASSED_QC" if passed else "FAILED_QC"
            if note:
                upd["qc_note"] = str(note)[:2000]
            if upd:
                type(r).objects.filter(id=r.id).update(processed_at=timezone.now(), **upd)
                n += 1
        # 2026-10-21：前端「通过」是默认值、不写进 sample_results，
        # 这里把仍是空白的行补写 PASS（否则文库待处理要求 PASS 会把样本漏掉）
        defaulted = batch.samples.filter(qc_status="").update(qc_status="PASS")
        n += defaulted
        return n

    # ── 电子签名（复用 workflows 的签名人/密码校验）──
    def _sign(self, request):
        batch = self.get_object()
        role = (request.data or {}).get("role", "")
        if role not in ("operator", "reviewer"):
            return Response({"error": "role must be 'operator' or 'reviewer'."},
                            status=status.HTTP_400_BAD_REQUEST)
        sig_list, err = SampleRunViewSet._resolve_workflow_signers(request.data)
        if err:
            return err
        sig_data = sig_list if len(sig_list) > 1 else sig_list[0]
        cur = dict(getattr(batch, self.DATA_KEY) or {})
        cur["operator_signature" if role == "operator" else "reviewer_signature"] = sig_data
        setattr(batch, self.DATA_KEY, cur)
        names = [s.get("username", "") for s in sig_list]
        if role == "operator":
            batch.operator_name = ",".join(names)
        else:
            batch.reviewer = ",".join(names)
        batch.save()
        return Response(cur)

    # ── 照片 ──
    @action(detail=True, methods=["post", "delete"], parser_classes=[MultiPartParser, FormParser],
            url_path="photos")
    def photos(self, request, pk=None):
        batch = self.get_object()
        module = request.query_params.get("module") or self.PHOTO_MODULE
        if request.method == "POST":
            f = request.FILES.get("file") or request.FILES.get("photo")
            if not f:
                return Response({"detail": "缺少 file"}, status=status.HTTP_400_BAD_REQUEST)
            try:
                url = store_run_photo(module, str(batch.id), f)
            except ValueError as e:
                return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
            # 2026-11-10：附带 260px 缩略图（原图保留），前端列表用它，避免按原图解内存
            rel = url.split(settings.MEDIA_URL, 1)[-1]
            try:
                thumb = ensure_thumb(rel)
            except Exception:
                thumb = ""
            return Response({"url": url, "thumb": thumb, "name": url.rsplit("/", 1)[-1]})
        name = request.query_params.get("name") or ""
        if not name:
            return Response({"detail": "缺少 name"}, status=status.HTTP_400_BAD_REQUEST)
        delete_run_photo(module, str(batch.id), name)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ── 完成 / 撤销完成 ──
    def _sync_wells_from_plate_layout(self, batch):
        """把磁棒法孔板布局（extraction_data.plate_layout）回写到样本孔位。

        2026-10-21：新提取页的排板结果只存 JSON（{"0": {"A7": "HN10176", ...}}），
        从不写 NiptExtractionSample.well_position，导致完成校验永远报「未排板」。
        这里按 vg_id / barcode 匹配回写，返回更新条数。
        """
        data = getattr(batch, "extraction_data", None) or {}
        layout = data.get("plate_layout") or {}
        if not isinstance(layout, dict) or not layout:
            return 0
        wanted = {}
        for pidx, wells in layout.items():
            if not isinstance(wells, dict):
                continue
            try:
                plate_no = int(pidx) + 1
            except (TypeError, ValueError):
                plate_no = 1
            for well, code in wells.items():
                code = str(code or "").strip()
                if not well or not code:
                    continue
                wanted[code] = (str(well).strip().upper(), plate_no)
        if not wanted:
            return 0
        updated = 0
        for sp in batch.samples.select_related("sample"):
            keys = [(getattr(sp.sample, "vg_id", "") or "").strip(), (sp.barcode or "").strip()]
            hit = next((wanted[k] for k in keys if k and k in wanted), None)
            if not hit:
                continue
            well, plate_no = hit
            if sp.well_position != well or sp.plate_number != plate_no:
                sp.well_position = well
                sp.plate_number = plate_no
                sp.save(update_fields=["well_position", "plate_number"])
                updated += 1
        return updated

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response(self.detail_serializer_class(batch).data)

        # 提取：先把孔板布局回写成样本孔位（新流程不再手填 well_position）
        has_layout = False
        if hasattr(batch, "extraction_data"):
            layout = ((batch.extraction_data or {}).get("plate_layout") or {})
            has_layout = isinstance(layout, dict) and bool(layout)
            if has_layout:
                self._sync_wells_from_plate_layout(batch)

        # 只有提取步骤需要排板；文库/Pooling/测序/生信不再受孔位限制
        if getattr(self, "COMPLETE_STATUS", "") == "EXTRACTION":
            empty = batch.samples.filter(well_position="").count()
            if empty and has_layout:
                return Response(
                    {"error": "还有 %d 个样本未在孔板布局中（无孔位），不能完成" % empty},
                    status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            # 2026-10-21：兜底 —— 未判 QC 的样本按「通过」处理（前端 pass 是默认值不落库）
            # 2026-12-08：生信不再兜底 —— 必须逐样本填 QC，由 complete 前置校验拦截
            if getattr(self, "COMPLETE_STATUS", "") != "BIOINFORMATICS":
                batch.samples.filter(qc_status="").update(qc_status="PASS")
            batch.status = "COMPLETED"
            batch.save(update_fields=["status", "updated_at"])
            moved = _advance_sample_status(
                list(batch.samples.values_list("sample_id", flat=True)), self.COMPLETE_STATUS)
            reports_created, reports_skipped, report_sample_ids = 0, [], []
            if self.COMPLETE_STATUS == "BIOINFORMATICS":
                # 2026-11-10：生信完成 → 自动生成报告草稿，样本进报告模块
                reports_created, reports_skipped, report_sample_ids = \
                    _create_reports_for_bioinformatics(batch, request.user, request=request)
                # 只有真正出了报告的样本推进到 COMPLETED；QC/生信失败样本保持原状态
                if report_sample_ids:
                    Sample.objects.filter(id__in=report_sample_ids).update(
                        status="COMPLETED", updated_at=timezone.now())
        return Response({"id": str(batch.id), "status": batch.status,
                         "samples_advanced": moved,
                         "reports_created": reports_created,
                         "reports_skipped": reports_skipped})

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        batch = self.get_object()
        batch.status = "IN_PROGRESS"
        batch.save(update_fields=["status", "updated_at"])
        return Response({"id": str(batch.id), "status": batch.status})


class NiptExtractionViewSet(_StepBatchViewSet):
    """提取批次 /api/v1/nipt/extraction/"""

    queryset = NiptExtractionBatch.objects.all()
    list_serializer_class = NiptExtractionBatchListSerializer
    detail_serializer_class = NiptExtractionBatchDetailSerializer
    DATA_KEY = "extraction_data"
    METHOD_KEY = "extraction_method"
    PHOTO_MODULE = "extraction"
    COMPLETE_STATUS = "EXTRACTION"

    def create(self, request, *args, **kwargs):
        ser = CreateExtractionBatchSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        sample_ids = ser.validated_data["sample_ids"]
        samples = list(Sample.objects.filter(id__in=sample_ids, panel__code__in=NIPT_PANELS))
        if len(samples) != len(set(sample_ids)):
            return Response({"error": "部分样本不存在或不属于 NIPT panel"},
                            status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            batch = NiptExtractionBatch.objects.create(
                batch_number=NiptExtractionBatch.generate_batch_number(),
                status="DRAFT",
                created_by=request.user if request.user.is_authenticated else None,
            )
            for s in samples:
                NiptExtractionSample.objects.create(
                    batch=batch, sample=s, patient_name=s.patient_name or "",
                    sample_source=s.sample_source or "", status="QUEUED", plate_number=1,
                )
        return Response(self.detail_serializer_class(batch).data, status=status.HTTP_201_CREATED)

    def pending_queryset(self):
        """待提取：NIPT* 样本，状态在血浆已分离~提取之间，且尚未进入任何提取批次。

        2026-12-08：重做样本放行 —— 若「最近一次重做（RETEST）」晚于该样本最后一次提取行，
        说明它正在等待重新提取 → 不当作「已用过」，重新进入待提取清单；
        一旦新的提取行建出来，就恢复正常排除（不会重复排队）。
        """
        from django.utils.dateparse import parse_datetime
        latest = {}          # sid -> (qc, created_at)
        for sid, qc, created in (NiptExtractionSample.objects
                                 .values_list("sample_id", "qc_status", "created_at")
                                 .order_by("sample_id", "-created_at")):
            latest.setdefault(sid, ((qc or "").upper(), created))
        last_retest = {}     # sid -> 最近一次 RETEST 时间
        for sid, hist in (Sample.objects.filter(id__in=list(latest.keys()))
                          .values_list("id", "experiment_history")):
            for h in (hist or []):
                if isinstance(h, dict) and h.get("action") == "RETEST":
                    ts = parse_datetime(str(h.get("timestamp") or ""))
                    if ts and (sid not in last_retest or ts > last_retest[sid]):
                        last_retest[sid] = ts
        used = []
        for sid, (_qc, created) in latest.items():
            waiting_retest = sid in last_retest and created and last_retest[sid] > created
            if not waiting_retest:
                used.append(sid)
        return (Sample.objects.filter(panel__code__in=NIPT_PANELS,
                                      status__in=["PLASMA_SEPARATED", "EXTRACTION"])
                .exclude(id__in=used).exclude(status="REJECTED")
                .order_by("receipt_date", "sample_id"))

    @action(detail=False, methods=["get"])
    def pending(self, request):
        qs = self.pending_queryset()
        return Response({"count": qs.count(), "results": [
            {"id": str(s.id), "sample_id": s.sample_id, "patient_name": s.patient_name or "",
             "vg_id": s.vg_id or "",                       # 2026-10-26 新建批次显示 VG ID
             "sample_source": s.sample_source or "", "status": s.status,
             "plasma_remaining": s.plasma_remaining,
             "receipt_date": str(s.receipt_date or "")}
            for s in qs[:500]]})

    # ── 2026-12-08：质控样本（阳性 + 有剩余血浆的既往样本）──
    @action(detail=False, methods=["get"], url_path="qc-candidates")
    def qc_candidates(self, request):
        from lims.apps.samples.qc_utils import batch_results_map, positive_items
        q = (request.query_params.get("q") or "").strip().lower()
        batch_id = request.query_params.get("batch") or ""
        data = batch_results_map()
        ids = [k for k in data.keys()]
        samples = {str(x.id): x for x in Sample.objects.filter(id__in=ids, is_deleted=False)
                   .select_related("panel")}
        out = []
        for sid, (entry, batch_no, at) in data.items():
            s = samples.get(sid)
            if s is None:
                continue
            if (s.plasma_remaining or 0) <= 0:
                continue
            hits = positive_items(entry)
            if not hits:
                continue
            if batch_id and NiptExtractionSample.objects.filter(batch_id=batch_id, sample=s).exists():
                continue
            hay = ("%s %s %s" % (s.sample_id, s.vg_id or "", s.patient_name or "")).lower()
            if q and q not in hay:
                continue
            out.append({
                "id": str(s.id), "sample_id": s.sample_id, "vg_id": s.vg_id or "",
                "patient_name": s.patient_name or "", "sample_source": s.sample_source or "",
                "plasma_remaining": s.plasma_remaining,
                "positive": hits, "result": entry.get("result") or "",
                "all_chrom": entry.get("all_chrom") or "",
                "t21": entry.get("t21") or "", "t18": entry.get("t18") or "",
                "t13": entry.get("t13") or "",
                "qa_status": entry.get("qc_status") or "",
                "source_bio_batch": batch_no,
                "result_at": at.isoformat() if at else None,
            })
        out.sort(key=lambda x: (x["result_at"] or "", x["sample_id"]), reverse=True)
        return Response({"count": len(out), "results": out[:200]})

    @action(detail=True, methods=["post"], url_path="add-qc")
    @transaction.atomic
    def add_qc(self, request, pk=None):
        """把一个阳性既往样本作为质控样本加入本提取批次（扣 1 管血浆）。"""
        from lims.apps.samples.qc_utils import positive_items
        batch = self.get_object()
        if batch.status == "COMPLETED":
            return Response({"error": "批次已完成，不能添加质控样本"}, status=status.HTTP_400_BAD_REQUEST)
        sid = (request.data or {}).get("sample_id")
        if not sid:
            return Response({"error": "sample_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        s = Sample.objects.select_for_update().filter(id=sid).first()
        if s is None:
            return Response({"error": "样本不存在"}, status=status.HTTP_404_NOT_FOUND)
        if NiptExtractionSample.objects.filter(batch=batch, sample=s).exists():
            return Response({"error": "该样本已在本批次中"}, status=status.HTTP_400_BAD_REQUEST)
        if (s.plasma_remaining or 0) <= 0:
            return Response({"error": "该样本已无剩余血浆，不能作质控"}, status=status.HTTP_400_BAD_REQUEST)
        source_row = (NiptBioinformaticsSample.objects.filter(sample=s)
                      .exclude(result_summary={}).order_by("-created_at").first())
        hits = positive_items(source_row.result_summary) if source_row else []
        if not hits:
            return Response({"error": "该样本没有阳性结果，不能作质控"}, status=status.HTTP_400_BAD_REQUEST)

        row = NiptExtractionSample.objects.create(
            batch=batch, sample=s, patient_name=s.patient_name or "",
            sample_source=s.sample_source or "", status="QUEUED",
            plate_number=1, is_qc=True,
        )
        s.plasma_remaining = (s.plasma_remaining or 0) - 1
        hist = list(s.experiment_history or [])
        hist.append({"action": "QC_USED", "batch": batch.batch_number,
                     "positive": hits, "plasma_remaining": s.plasma_remaining,
                     "timestamp": timezone.now().isoformat()})
        s.experiment_history = hist
        s.save()
        return Response({
            "id": str(row.id), "sample_id": s.sample_id, "is_qc": True,
            "plasma_remaining": s.plasma_remaining, "positive": hits,
            "message": f"已加入质控样本 {s.sample_id}（阳性: {', '.join(hits)}），剩余血浆 {s.plasma_remaining} 份",
        })

    @action(detail=True, methods=["post"], url_path="save_extraction")
    def save_extraction(self, request, pk=None):
        return self._save_data(request)

    @action(detail=True, methods=["post"], url_path="extraction/sign")
    def sign_extraction(self, request, pk=None):
        return self._sign(request)


class NiptLibraryViewSet(_StepBatchViewSet):
    """建库批次（可汇多个提取批次的样本）/api/v1/nipt/library/"""

    queryset = NiptLibraryBatch.objects.all()
    list_serializer_class = NiptLibraryBatchListSerializer
    detail_serializer_class = NiptLibraryBatchDetailSerializer
    DATA_KEY = "library_data"
    METHOD_KEY = "library_method"
    PHOTO_MODULE = "library"
    COMPLETE_STATUS = "LIBRARY_PREP"

    def create(self, request, *args, **kwargs):
        ser = CreateLibraryBatchSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        sample_ids = list(dict.fromkeys(ser.validated_data["sample_ids"]))
        want_upstream = ser.validated_data.get("source_extraction_sample_ids") or []

        samples = list(Sample.objects.filter(id__in=sample_ids, panel__code__in=NIPT_PANELS))
        if len(samples) != len(sample_ids):
            return Response({"error": "部分样本不存在或不属于 NIPT panel"},
                            status=status.HTTP_400_BAD_REQUEST)

        # 上游指针：显式给的优先，其余自动取该样本最近一条 QC 通过的提取行（M:N 自动拼接）
        upstream = {}
        if want_upstream:
            for row in NiptExtractionSample.objects.filter(id__in=want_upstream):
                upstream[row.sample_id] = row.id
        for s in samples:
            if s.id in upstream:
                continue
            row = (NiptExtractionSample.objects.filter(sample=s, qc_status="PASS")
                   .order_by("-created_at").first()
                   or NiptExtractionSample.objects.filter(sample=s).order_by("-created_at").first())
            upstream[s.id] = row.id if row else None

        # 2026-12-08：质控样本标记逐级透传（提取 → 建库）
        qc_flag = {}
        if upstream:
            for up in NiptExtractionSample.objects.filter(id__in=[v for v in upstream.values() if v]):
                qc_flag[up.sample_id] = bool(getattr(up, "is_qc", False))

        with transaction.atomic():
            batch = NiptLibraryBatch.objects.create(
                batch_number=NiptLibraryBatch.generate_batch_number(), status="DRAFT",
                created_by=request.user if request.user.is_authenticated else None,
            )
            for s in samples:
                NiptLibrarySample.objects.create(
                    batch=batch, sample=s, patient_name=s.patient_name or "",
                    sample_source=s.sample_source or "", status="QUEUED", plate_number=1,
                    is_qc=qc_flag.get(s.id, False),
                    source_extraction_sample_id=upstream.get(s.id),
                )
            # 2026-10-27：region 从上游提取批次自动继承（全部同区时才填），避免建库批次 region 空白
            regions = set(
                NiptExtractionBatch.objects.filter(id__in=[
                    es.batch_id for es in NiptExtractionSample.objects.filter(
                        id__in=[u for u in upstream.values() if u])
                ]).exclude(region="").values_list("region", flat=True)
            )
            if len(regions) == 1:
                batch.region = regions.pop()
                batch.save(update_fields=["region"])
        return Response(self.detail_serializer_class(batch).data, status=status.HTTP_201_CREATED)

    def pending_queryset(self):
        """待建库：提取批次里 QC 通过、且尚未被任何建库批次引用的提取行（跨批次汇流）。"""
        used = [u for u in NiptLibrarySample.objects.values_list(
            "source_extraction_sample_id", flat=True) if u]
        return (NiptExtractionSample.objects
                .filter(qc_status="PASS", batch__status="COMPLETED")   # E：上游批次必须已「完成本步」
                .exclude(status="FAILED_QC").exclude(id__in=used)
                .select_related("batch", "sample")
                .order_by("batch__batch_number", "created_at"))

    @action(detail=False, methods=["get"])
    def pending(self, request):
        qs = self.pending_queryset()
        return Response({"count": qs.count(), "results": [
            {"extraction_sample_id": str(r.id), "sample_id": str(r.sample_id),
             "sample_code": r.sample.sample_id, "patient_name": r.patient_name,
             "sample_vg_id": r.sample.vg_id, "source_batch": r.batch.batch_number,
             "source_batch_id": str(r.batch_id), "well_position": r.well_position,
             "qc_status": r.qc_status}
            for r in qs[:500]]})

    @action(detail=True, methods=["post"], url_path="save_library")
    def save_library(self, request, pk=None):
        return self._save_data(request)

    @action(detail=True, methods=["post"], url_path="library/sign")
    def sign_library(self, request, pk=None):
        return self._sign(request)


# ══════════════════════════════════════════════════════════════
# 阶段 3：Pooling / 测序 / 生信（上游一律按「行」汇流）
# ══════════════════════════════════════════════════════════════

class _ChainStepMixin:
    """三步共用的 create / pending：从上游样本行勾选，指针记谱系。"""

    UPSTREAM_MODEL = None         # 上游样本行模型
    UPSTREAM_PTR = ""             # 本表指向上游的字段名
    UPSTREAM_ORDER = "created_at" # 待处理的排序

    def create(self, request, *args, **kwargs):
        ser = CreateLibraryBatchSerializer(data=request.data)   # 结构一致：sample_ids + source_*_ids
        ser.is_valid(raise_exception=True)
        sample_ids = list(dict.fromkeys(ser.validated_data["sample_ids"]))
        want_up = (ser.validated_data.get("source_extraction_sample_ids")
                   or (request.data or {}).get("source_sample_ids") or [])

        samples = list(Sample.objects.filter(id__in=sample_ids, panel__code__in=NIPT_PANELS))
        if len(samples) != len(sample_ids):
            return Response({"error": "部分样本不存在或不属于 NIPT panel"},
                            status=status.HTTP_400_BAD_REQUEST)

        ptr = {}
        if want_up:
            for row in self.UPSTREAM_MODEL.objects.filter(id__in=want_up):
                ptr[row.sample_id] = row.id
        qc_flag = {}
        for s in samples:
            if s.id in ptr:
                continue
            row = (self.UPSTREAM_MODEL.objects.filter(sample=s)
                   .order_by("-created_at").first())
            ptr[s.id] = row.id if row else None
        # 2026-12-08：is_qc 必须逐级透传，否则质控品走到下一步就丢标记
        if ptr:
            for up in self.UPSTREAM_MODEL.objects.filter(id__in=[v for v in ptr.values() if v]):
                qc_flag[up.sample_id] = bool(getattr(up, "is_qc", False))

        # 2026-11-05（用户口径）：测序批次由操作员手填 chip 号直接当批次号
        # （chip7047 → Report Code 前缀 R7047，index 表 Batch Number 也用它）。
        # 不填则沿用自动编号，其它步骤行为不变。
        manual_no = str((request.data or {}).get("batch_number") or "").strip()
        if manual_no:
            if not re.match(r"^chip\d+$", manual_no, re.I):
                return Response({"error": "批次号必须形如 chip7047（chip + 芯片序号）"},
                                status=status.HTTP_400_BAD_REQUEST)
            exists = (self.model.objects.filter(batch_number__iexact=manual_no)
                      .values_list("batch_number", flat=True).first())
            if exists:
                return Response({"error": "批次号 %s 已存在（%s），请换一个" % (manual_no, exists)},
                                status=status.HTTP_400_BAD_REQUEST)
            batch_number = manual_no
        else:
            batch_number = self.model.generate_batch_number()

        with transaction.atomic():
            batch = self.model.objects.create(
                batch_number=batch_number, status="DRAFT",
                created_by=request.user if request.user.is_authenticated else None,
            )
            for s in samples:
                self.sample_model.objects.create(
                    batch=batch, sample=s, patient_name=s.patient_name or "",
                    sample_source=s.sample_source or "", status="QUEUED", plate_number=1,
                    is_qc=qc_flag.get(s.id, False),
                    **{self.UPSTREAM_PTR: ptr.get(s.id)},
                )
        return Response(self.detail_serializer_class(batch).data, status=status.HTTP_201_CREATED)

    def pending_queryset(self):
        used = [u for u in self.sample_model.objects.values_list(self.UPSTREAM_PTR, flat=True) if u]
        return (self.UPSTREAM_MODEL.objects
                .exclude(id__in=used)
                .exclude(status="FAILED_QC")
                .filter(batch__status="COMPLETED")     # E：上游批次必须已「完成本步」
                .select_related("batch", "sample")
                .order_by("batch__batch_number", self.UPSTREAM_ORDER))

    @action(detail=False, methods=["get"])
    def pending(self, request):
        qs = self.pending_queryset()
        return Response({"count": qs.count(), "results": [
            {"extraction_sample_id": str(r.id), "sample_id": str(r.sample_id),
             "sample_code": r.sample.sample_id, "patient_name": r.patient_name,
             "sample_vg_id": r.sample.vg_id, "source_batch": r.batch.batch_number,
             "well_position": r.well_position, "qc_status": r.qc_status}
            for r in qs[:500]]})


class NiptPoolingViewSet(_ChainStepMixin, _StepBatchViewSet):
    """Pooling /api/v1/nipt/pooling/"""

    queryset = NiptPoolingBatch.objects.all()
    model = NiptPoolingBatch
    sample_model = NiptPoolingSample
    list_serializer_class = NiptPoolingBatchListSerializer
    detail_serializer_class = NiptPoolingBatchDetailSerializer
    DATA_KEY = "pooling_data"
    METHOD_KEY = "pooling_base"
    PHOTO_MODULE = "pooling"
    COMPLETE_STATUS = "POOLING"
    UPSTREAM_MODEL = NiptLibrarySample
    UPSTREAM_PTR = "source_library_sample_id"

    @action(detail=True, methods=["post"], url_path="save_pooling")
    def save_pooling(self, request, pk=None):
        return self._save_data(request)

    @action(detail=True, methods=["post"], url_path="pooling/sign")
    def sign_pooling(self, request, pk=None):
        return self._sign(request)


class NiptSequencingViewSet(_ChainStepMixin, _StepBatchViewSet):
    """上机测序 /api/v1/nipt/sequencing/"""

    queryset = NiptSequencingBatch.objects.all()
    model = NiptSequencingBatch
    sample_model = NiptSequencingSample
    list_serializer_class = NiptSequencingBatchListSerializer
    detail_serializer_class = NiptSequencingBatchDetailSerializer
    DATA_KEY = "sequencing_data"
    METHOD_KEY = "platform"
    PHOTO_MODULE = "sequencing"
    COMPLETE_STATUS = "SEQUENCING"
    UPSTREAM_MODEL = NiptPoolingSample
    UPSTREAM_PTR = "source_pooling_sample_id"

    @action(detail=True, methods=["post"], url_path="save_sequencing")
    def save_sequencing(self, request, pk=None):
        resp = self._save_data(request)
        # 2026-11-10：保存 index 表后，把 Report Code 回写到样本
        if getattr(resp, "status_code", 500) < 400:
            _sync_index_report_codes(self.get_object())
        return resp

    @action(detail=True, methods=["post"], url_path="sequencing/sign")
    def sign_sequencing(self, request, pk=None):
        return self._sign(request)


class NiptBioinformaticsViewSet(_ChainStepMixin, _StepBatchViewSet):
    """生信分析 /api/v1/nipt/bioinformatics/"""

    queryset = NiptBioinformaticsBatch.objects.all()
    model = NiptBioinformaticsBatch
    sample_model = NiptBioinformaticsSample
    list_serializer_class = NiptBioinformaticsBatchListSerializer
    detail_serializer_class = NiptBioinformaticsBatchDetailSerializer
    DATA_KEY = "bioinformatics_data"
    METHOD_KEY = "pipeline"
    PHOTO_MODULE = "bioinformatics"
    COMPLETE_STATUS = "BIOINFORMATICS"
    UPSTREAM_MODEL = NiptSequencingSample
    UPSTREAM_PTR = "source_sequencing_sample_id"

    @action(detail=True, methods=["post"], url_path="save_bioinformatics")
    def save_bioinformatics(self, request, pk=None):
        return self._save_data(request)

    def _missing_qc(self, batch):
        """返回未填 QC 的样本标识（VG ID / 样本号），空列表 = 全部已填。"""
        data = batch.bioinformatics_data or {}
        missing = []
        for r in batch.samples.select_related("sample"):
            entry = data.get(str(r.id)) or {}
            qc = str(entry.get("qc_status") or entry.get("qc") or r.qc_status or "").strip()
            if not qc:
                missing.append(r.sample.vg_id or r.sample.sample_id)
        return missing

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """2026-12-08：完成前必须每行都有 QC；完成时才把结果落到样本行。

        覆写基类 complete 必须重新加 @action：DRF 是在被装饰的方法上注册路由的，
        子类覆写却不加装饰器 → 该动作整个 404。
        """
        batch = self.get_object()
        if batch.status != "COMPLETED":
            missing = self._missing_qc(batch)
            if missing:
                return Response(
                    {"error": "还有 %d 个样本未填写 QC，不能完成：%s"
                              % (len(missing), "、".join(missing[:10])),
                     "missing": missing},
                    status=status.HTTP_400_BAD_REQUEST)
            self._apply_row_payload(batch, batch.bioinformatics_data or {})
        return super().complete(request, pk=pk)

    def _apply_row_payload(self, batch, payload):
        """2026-12-08：bioinformatics_data 按「样本行 id」存结果 → 同步到行。

        之前只写批次 JSON，行上 result_summary 永远为空、qc_status 永远 PASS，
        导致样本模块看不到生信结果与失败、报告也拿不到结果。
        """
        rows = {str(r.id): r for r in batch.samples.select_related("sample")}
        n = 0
        for rid, entry in (payload or {}).items():
            if not isinstance(entry, dict):
                continue
            r = rows.get(str(rid))
            if r is None:
                continue
            entry = dict(entry)
            # A1：QC 未填一律按默认 PASS 落行（与文库步“补写 PASS”口径一致，
            # 防止绕过 UI 的接口调用漏写，导致行上 qc_status 恒空）
            qc = str(entry.get("qc_status") or entry.get("qc") or "").strip()
            if not qc:
                qc = "PASS"
                entry["qc_status"] = "PASS"
            # B1：Test Option=Basic 的样本不参与 Plus 结果（顺带清掉历史脏值；
            # C1：只在该批次再次保存/完成时生效，不做批量迁移）
            test_option = str(getattr(r.sample, "test_option", "") or "").strip()
            if test_option in ("Basic", "NIPT"):
                entry["plus_result"] = ""
                entry["plus_highrisk_items"] = ""
            upd = {"result_summary": entry, "processed_at": timezone.now()}
            passed = qc.upper().startswith("PASS")
            upd["qc_status"] = "PASS" if passed else "FAIL"
            upd["status"] = "PASSED_QC" if passed else "FAILED_QC"
            if not passed:
                upd["qc_note"] = str(entry.get("qc_note") or qc)[:2000]
            type(r).objects.filter(id=r.id).update(**upd)
            n += 1
        return n


class NiptPendingCountsView(APIView):
    """菜单角标：一次返回 5 步的待处理数量。

    只数「本次可直接进批次」的行，口径与各步 /pending/ 完全一致（复用同一批 queryset）。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        def n(vs):
            try:
                return vs().pending_queryset().count()
            except Exception:
                return 0

        return Response({
            "extraction": n(NiptExtractionViewSet),
            "library": n(NiptLibraryViewSet),
            "pooling": n(NiptPoolingViewSet),
            "sequencing": n(NiptSequencingViewSet),
            "bioinformatics": n(NiptBioinformaticsViewSet),
        })


class NiptLineageView(APIView):
    """按样本返回实验链（提取→建库→Pooling→测序→生信），供报告页展示追溯信息。

    GET /api/v1/nipt/lineage/?sample_ids=<uuid>,<uuid>
    → { "<sample_uuid>": {"steps": [{step, batch, status, at, operator, reviewer}, ...]} }

    每一步取该样本**最新**的那一行（重做/多批次时以最后一次为准）。
    """

    permission_classes = [IsAuthenticated]

    STEPS = [
        ("extraction", NiptExtractionSample),
        ("library", NiptLibrarySample),
        ("pooling", NiptPoolingSample),
        ("sequencing", NiptSequencingSample),
        ("bioinformatics", NiptBioinformaticsSample),
    ]

    def get(self, request):
        raw = request.query_params.get("sample_ids") or ""
        ids = [x.strip() for x in raw.split(",") if x.strip()][:200]
        if not ids:
            return Response({})

        out = {sid: {"steps": []} for sid in ids}
        for step, M in self.STEPS:
            latest = {}
            for row in (M.objects.filter(sample_id__in=ids)
                        .select_related("batch").order_by("created_at")):
                latest[str(row.sample_id)] = row
            for sid, row in latest.items():
                b = row.batch
                out[sid]["steps"].append({
                    "step": step,
                    "batch": b.batch_number,
                    "status": b.status,
                    "at": row.created_at.strftime("%Y-%m-%d %H:%M") if row.created_at else "",
                    "operator": b.operator_name or "",
                    "reviewer": b.reviewer or "",
                })
        return Response(out)
