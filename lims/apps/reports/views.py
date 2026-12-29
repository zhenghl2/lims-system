"""Report views."""
from django.db import transaction
from django.db.models import Count, Min, Q
from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import OrderingFilter
from django.utils import timezone
from .models import ReportTemplate, Report, ElectronicSignature
from .serializers import ReportTemplateSerializer, ReportSerializer, ReportListSerializer


def _report_audit(request, report, action, changes):
    """2026-12-15：报告模块统一审计（AuditLog 防篡改哈希链）。
    谁 / 何时 / 哪份报告 / 改了什么（old→new）→ /audit 页 & 报告「记录」抽屉。
    """
    from lims.apps.audit.utils import log_audit
    log_audit(request, action, report, changes=changes,
              entity_type="report", entity_repr=report.report_number,
              site_id=getattr(report, "site_id", None))


class ReportTemplateViewSet(viewsets.ModelViewSet):
    """Manage report templates."""
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ReportTemplateSerializer
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_fields = ["is_active"]

    def get_queryset(self):
        qs = ReportTemplate.objects.all()
        if self.request.user.site_id:
            qs = qs.filter(site=self.request.user.site)
        panel_code = self.request.query_params.get("panel_code")
        if panel_code:
            codes = [c.strip() for c in panel_code.split(",") if c.strip()]
            qs = qs.filter(sample__panel__code__in=codes)
        return qs.filter(is_active=True)


class ReportViewSet(viewsets.ModelViewSet):
    """Manage reports with 21 CFR Part 11 workflow."""
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_fields = ["status"]
    ordering_fields = ["created_at", "updated_at", "verified_at"]

    def get_queryset(self):
        qs = Report.objects.all()
        if self.request.user.site_id:
            qs = qs.filter(site=self.request.user.site)
        panel_code = self.request.query_params.get("panel_code")
        if panel_code:
            codes = [c.strip() for c in panel_code.split(",") if c.strip()]
            qs = qs.filter(sample__panel__code__in=codes)
        # 2026-12-10：按生信批次筛（左栏选中批次后只取该批报告）
        bio_batch = self.request.query_params.get("bio_batch")
        if bio_batch:
            qs = qs.filter(content__batch_number=bio_batch)
        return qs

    def get_serializer_class(self):
        if self.action == "list":
            return ReportListSerializer
        return ReportSerializer

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        """Review bioinformatics results — requires reviewer name + password."""
        report = self.get_object()
        reviewer_name = request.data.get("reviewer_name", "").strip()
        password = request.data.get("password", "").strip()

        if not reviewer_name or not password:
            return Response({"error": "请选择审核人员并输入密码"}, status=400)

        # Find the reviewer user by first_name
        from lims.apps.users.models import User
        reviewer = User.objects.filter(first_name=reviewer_name, is_active=True).first()
        if not reviewer:
            return Response({"error": f"未找到审核人员: {reviewer_name}"}, status=400)
        if not reviewer.check_password(password):
            return Response({"error": "密码错误"}, status=400)

        old_status = report.status
        old_reviewer = report.reviewed_by.first_name if report.reviewed_by else ""
        report.status = "REVIEWED"
        report.reviewed_by = reviewer
        report.reviewed_at = timezone.now()
        report.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        _report_audit(request, report, "REVIEW", {
            "status": {"old": old_status, "new": "REVIEWED"},
            "reviewed_by": {"old": old_reviewer, "new": reviewer.first_name or reviewer.username},
            "reviewed_at": {"old": "", "new": report.reviewed_at.isoformat()},
        })

        # Generate report DOCX after review
        try:
            from .report_generator import generate_report, generate_gender_report
            generate_report(report, request=request)
            generate_gender_report(report, request=request)
        except Exception as e:
            import logging
            logging.getLogger("lims.reports").warning(f"Report generation skipped: {e}")

        return Response(ReportListSerializer(report).data)

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        """Verify report — requires verifier name + password. Sets RELEASED."""
        report = self.get_object()
        verifier_name = request.data.get("verifier_name", "").strip()
        password = request.data.get("password", "").strip()

        if not verifier_name or not password:
            return Response({"error": "请选择验证人员并输入密码"}, status=400)

        from lims.apps.users.models import User
        verifier = User.objects.filter(first_name=verifier_name, is_active=True).first()
        if not verifier:
            return Response({"error": f"未找到验证人员: {verifier_name}"}, status=400)
        if not verifier.check_password(password):
            return Response({"error": "密码错误"}, status=400)

        old_status = report.status
        old_verifier = report.verified_by.first_name if report.verified_by else ""
        old_sample_status = report.sample.status
        report.status = "RELEASED"
        report.verified_by = verifier
        report.verified_at = timezone.now()
        report.released_at = timezone.now()
        report.save(update_fields=["status", "verified_by", "verified_at", "released_at", "updated_at"])

        # Mark sample as REPORTED
        report.sample.status = "REPORTED"
        report.sample.save(update_fields=["status", "updated_at"])
        _report_audit(request, report, "VERIFY", {
            "status": {"old": old_status, "new": "RELEASED"},
            "verified_by": {"old": old_verifier, "new": verifier.first_name or verifier.username},
            "released_at": {"old": "", "new": report.released_at.isoformat()},
            "sample_status": {"old": old_sample_status, "new": "REPORTED"},
        })
        return Response(ReportListSerializer(report).data)

    @action(detail=True, methods=["post"])
    def sign(self, request, pk=None):
        report = self.get_object()
        password = request.data.get("password", "")
        if not password or not request.user.check_password(password):
            return Response({"error": "密码错误"}, status=400)
        old_status = report.status
        report.status = "SIGNED"
        report.signed_by = request.user
        report.signed_at = timezone.now()
        report.save(update_fields=["status", "signed_by", "signed_at"])
        _report_audit(request, report, "SIGN", {
            "status": {"old": old_status, "new": "SIGNED"},
            "signed_by": {"old": "", "new": request.user.first_name or request.user.username},
            "signed_at": {"old": "", "new": report.signed_at.isoformat()},
        })
        return Response({"status": "SIGNED"})

    @action(detail=True, methods=["post"], url_path="sex_report")
    def sex_report(self, request, pk=None):
        """生成 / 重新生成巴西额外报告（Sexagem Fetal 胎儿性别）→ 写 report.sex_report_file。

        条件（与复核自动生成同一口径）：巴西（巴西/巴西万基）+ 额外信息=Yes + 性别可判定（Male/Female）。
        """
        report = self.get_object()
        from .report_generator import generate_gender_report
        path, why = generate_gender_report(report, request=request)
        if not path:
            return Response({"ok": False, "error": why or "生成失败"}, status=400)
        return Response({"ok": True, "file": report.sex_report_file,
                         "name": str(path).rsplit("/", 1)[-1]})

    @action(detail=True, methods=["post"])
    def generate(self, request, pk=None):
        """Generate / re-generate report content from linked sample & run."""
        report = self.get_object()
        sample = report.sample
        run = report.run_sample.run if report.run_sample else None
        # Pull result_summary from run_sample if available
        results_data = report.run_sample.result_summary if report.run_sample else {}

        # Also collect completed step observations from the run
        if report.run_sample and report.run_sample.run:
            steps = report.run_sample.run.steps.filter(
                sample=report.sample, status="COMPLETED"
            ).order_by("step_order")
            if steps.exists():
                step_results = {}
                for step in steps:
                    step_results[step.step_name or step.step_id] = {
                        "status": step.status,
                        "observations": step.observations or "",
                        "completed_at": str(step.completed_at) if step.completed_at else None,
                    }
                # Merge step results into result summary (step results take priority)
                results_data = {**results_data, "workflow_steps": step_results}

        content = {
            "report_number": report.report_number,
            "panel": sample.panel.code if sample.panel else "",
            "sample_barcode": sample.sample_id,
            "patient_id": sample.patient_id,
            "patient_name": sample.patient_name,
            "patient_dob": str(sample.patient_dob) if sample.patient_dob else None,
            "patient_sex": sample.patient_sex,
            "collection_date": str(sample.collection_date) if sample.collection_date else None,
            "receipt_date": str(sample.receipt_date) if sample.receipt_date else None,
            "ordering_physician": sample.ordering_physician,
            "ordering_facility": sample.ordering_facility,
            "run_number": run.run_number if run else None,
            "sequencer": run.sequencer.name if run and run.sequencer else None,
            "results": results_data,
            "status": report.status,
            "version": report.version_number,
            "generated_at": timezone.now().isoformat(),
            "generated_by": f"{request.user.first_name} {request.user.last_name}".strip() or request.user.username,
        }
        old_gen = str((report.content or {}).get("generated_at") or "")
        report.content = content
        report.save(update_fields=["content", "updated_at"])
        _report_audit(request, report, "GENERATE", {
            "content.generated_at": {"old": old_gen, "new": str(content.get("generated_at") or "")},
        })
        return Response(ReportSerializer(report).data)

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        """Download generated report. Use ?format=pdf for PDF, default DOCX."""
        import os, subprocess
        from django.http import FileResponse
        from django.conf import settings
        report = self.get_object()
        fmt = request.query_params.get("type", "docx").lower()
        # 2026-12-28：额外报告（巴西 Sexagem Fetal，Word）—— ?type=sex
        if fmt == "sex":
            if not report.sex_report_file:
                return Response({"error": "尚未生成额外报告"}, status=404)
            sex_path = os.path.join(settings.MEDIA_ROOT, report.sex_report_file)
            if not os.path.exists(sex_path):
                return Response({"error": "额外报告文件不存在"}, status=404)
            sfilename = os.path.basename(sex_path)
            sex_resp = FileResponse(open(sex_path, "rb"),
                                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            sex_resp["Content-Disposition"] = f'attachment; filename="{sfilename}"'
            return sex_resp
        if report.pdf_file_path:
            docx_path = os.path.join(settings.MEDIA_ROOT, report.pdf_file_path)
            if fmt == "pdf":
                pdf_path = docx_path.replace('.docx', '.pdf')
                if os.path.exists(pdf_path):
                    filename = os.path.basename(pdf_path)
                    response = FileResponse(open(pdf_path, 'rb'), content_type='application/pdf')
                    response['Content-Disposition'] = f'inline; filename="{filename}"'
                    return response
                return Response({"error": "PDF conversion failed"}, status=500)
            # Default: DOCX
            if os.path.exists(docx_path):
                filename = os.path.basename(docx_path)
                response = FileResponse(open(docx_path, 'rb'), content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
                response['Content-Disposition'] = f'attachment; filename="{filename}"'
                return response
        if not report.content:
            return Response({"error": "Report not generated yet. Review the report first."}, status=400)
        response = Response(report.content)
        response["Content-Disposition"] = f'attachment; filename="{report.report_number}.json"'
        return response

    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        report = self.get_object()
        old_status = report.status
        report.status = "RELEASED"
        report.released_at = timezone.now()
        report.save(update_fields=["status", "released_at"])
        # Mark sample as REPORTED when report is released
        report.sample.status = "REPORTED"
        report.sample.save(update_fields=["status", "updated_at"])
        _report_audit(request, report, "RELEASE", {
            "status": {"old": old_status, "new": "RELEASED"},
            "released_at": {"old": "", "new": report.released_at.isoformat()},
        })
        return Response({"status": "RELEASED"})

    # ── 2026-12-10：报告模块按生信批次组织 ─────────────────────────────
    # 用户确认口径：左栏列「有报告的批次」，右侧看该批报告；
    # 复核/验证支持批次操作（签名人+密码只填一次），宽松口径（状态不符跳过并返清单）。
    def _resolve_signer(self, name, password, label):
        """校验签名人姓名+密码，返回 (user, error_response)。"""
        if not name or not password:
            return None, Response({"error": f"请选择{label}人员并输入密码"}, status=400)
        from lims.apps.users.models import User
        user = User.objects.filter(first_name=name, is_active=True).first()
        if not user:
            return None, Response({"error": f"未找到{label}人员: {name}"}, status=400)
        if not user.check_password(password):
            return None, Response({"error": "密码错误"}, status=400)
        return user, None

    def _batch_scope(self, report_ids, batch_number):
        """批次操作的目标报告；限定在本 queryset 内，防越权。"""
        qs = self.get_queryset()
        if report_ids:
            return qs.filter(id__in=report_ids).order_by("report_number")
        if batch_number:
            return qs.filter(content__batch_number=batch_number).order_by("report_number")
        return None

    # ── 2026-12-15：报告操作记录（审计）────────────────────────────────
    @action(detail=True, methods=["get"])
    def logs(self, request, pk=None):
        """GET /api/v1/reports/{id}/logs/ → 该报告的操作记录（审计日志，时间倒序）"""
        report = self.get_object()
        from lims.apps.audit.models import AuditLog
        from lims.apps.audit.serializers import AuditLogSerializer
        qs = AuditLog.objects.filter(entity_type="report", entity_id=report.id).order_by("-timestamp", "-id")[:200]
        return Response(AuditLogSerializer(qs, many=True).data)

    def perform_update(self, serializer):
        """PATCH/PUT /reports/{id}/ 直接改报告也要留痕（此前可绕过审核流程）。"""
        report = self.get_object()
        old_content = report.content if isinstance(report.content, dict) else {}
        before = {f: getattr(report, f, None) for f in
                  ("status", "amendment_reason", "pdf_file_path", "version_number")}
        instance = serializer.save()
        changes = {}
        for f, old in before.items():
            new = getattr(instance, f, None)
            if str(old) != str(new):
                changes[f] = {"old": old, "new": new}
        new_content = instance.content if isinstance(instance.content, dict) else {}
        diff_keys = sorted(k for k in set(old_content) | set(new_content)
                           if old_content.get(k) != new_content.get(k))
        if diff_keys:
            changes["content.keys"] = {"old": "", "new": ", ".join(diff_keys)[:300]}
        if changes:
            _report_audit(self.request, instance, "UPDATE", changes)

    def perform_destroy(self, instance):
        """DELETE /reports/{id}/ 删除报告留痕（含报告号/状态/样本号快照）。"""
        _report_audit(self.request, instance, "DELETE", {
            "report_number": {"old": instance.report_number, "new": ""},
            "status": {"old": instance.status, "new": ""},
            "sample": {"old": getattr(instance.sample, "sample_id", ""), "new": ""},
        })
        instance.delete()

    @action(detail=False, methods=["get"], url_path="bio_batches")
    def bio_batches(self, request):
        """GET /reports/bio_batches/ → 按生信批次聚合（只列有报告的批次）。

        每批返回：报告数、各状态数、应出报告数(eligible)、缺报告数(missing)。
        """
        from lims.apps.nipt_workflow.models import (
            NiptBioinformaticsBatch, NiptBioinformaticsSample, NiptSequencingSample)
        qs = self.get_queryset().exclude(content__batch_number="")
        agg = list(qs.values("content__batch_number").annotate(
            total=Count("id"),
            draft=Count("id", filter=Q(status="DRAFT")),
            reviewed=Count("id", filter=Q(status="REVIEWED")),
            released=Count("id", filter=Q(status="RELEASED")),
            first_at=Min("created_at"),
        ).order_by("-first_at"))

        numbers = [a["content__batch_number"] for a in agg]
        batches = {b.batch_number: b for b in
                   NiptBioinformaticsBatch.objects.filter(batch_number__in=numbers)}
        covered = {}
        for bn, sid in qs.values_list("content__batch_number", "sample_id"):
            covered.setdefault(bn, set()).add(str(sid))

        # 2026-12-10（用户口径）：批次信息带「生信分析的 chip 编号」。
        # chip 号 = 上游测序批次的 batch_number（测序批次号就是 chip 号），
        # 与生信批次页 serializer.get_source_chips 同口径；一个生信批次可能汇入多个 chip。
        chip_rows = list(
            NiptBioinformaticsSample.objects
            .filter(batch_id__in=[b.id for b in batches.values()],
                    source_sequencing_sample_id__isnull=False)
            .values_list("batch_id", "source_sequencing_sample_id"))
        seq_batch_of = dict(NiptSequencingSample.objects
                            .filter(id__in=[sid for _, sid in chip_rows])
                            .values_list("id", "batch__batch_number"))
        chip_map = {}
        for bid, sid in chip_rows:
            chip_no = seq_batch_of.get(sid)
            if chip_no:
                chip_map.setdefault(str(bid), set()).add(chip_no)

        out = []
        for a in agg:
            bn = a["content__batch_number"]
            b = batches.get(bn)
            eligible = 0
            if b:
                for bs in b.samples.select_related("sample"):
                    s = bs.sample
                    # 与生信「完成本步」建报告口径一致：QC 样本 / 生信失败 / 已拒收 不出报告
                    if (bs.is_qc
                            or str(bs.qc_status or "").upper() == "FAIL"
                            or str(bs.status or "") == "FAILED_QC"
                            or str(s.status or "") == "REJECTED"):
                        continue
                    eligible += 1
            out.append({
                "batch_number": bn,
                "batch_id": str(b.id) if b else None,
                "batch_status": b.status if b else None,
                "batch_date": b.created_at.isoformat() if b else None,
                "report_date": a["first_at"].isoformat() if a["first_at"] else None,
                "total": a["total"],
                "draft": a["draft"],
                "reviewed": a["reviewed"],
                "released": a["released"],
                "eligible": eligible,
                "missing": max(eligible - len(covered.get(bn, ())), 0) if b else 0,
                "chips": sorted(chip_map.get(str(b.id), [])) if b else [],
            })
        return Response(out)

    @action(detail=False, methods=["post"], url_path="batch_review")
    def batch_review(self, request):
        """POST /reports/batch_review/ {batch_number|report_ids, reviewer_name, password}

        宽松口径：只复核 DRAFT，其它状态跳过并返回清单；逐份生成 DOCX（失败不影响已复核状态）。
        """
        reviewer, err = self._resolve_signer(
            (request.data.get("reviewer_name") or "").strip(),
            (request.data.get("password") or "").strip(), "审核")
        if err:
            return err
        qs = self._batch_scope(request.data.get("report_ids"),
                               (request.data.get("batch_number") or "").strip())
        if qs is None:
            return Response({"error": "请提供 batch_number 或 report_ids"}, status=400)

        reviewed, skipped, failed = [], [], []
        for rep in qs:
            if rep.status != "DRAFT":
                skipped.append({"report_number": rep.report_number, "status": rep.status})
                continue
            try:
                old_status = rep.status
                rep.status = "REVIEWED"
                rep.reviewed_by = reviewer
                rep.reviewed_at = timezone.now()
                rep.save(update_fields=["status", "reviewed_by", "reviewed_at", "updated_at"])
                _report_audit(request, rep, "REVIEW", {
                    "status": {"old": old_status, "new": "REVIEWED"},
                    "reviewed_by": {"old": "", "new": reviewer.first_name or reviewer.username},
                    "reviewed_at": {"old": "", "new": rep.reviewed_at.isoformat()},
                })
                docx_ok, docx_err = True, ""
                sex_ok, sex_err = False, ""
                try:
                    from .report_generator import (generate_report, generate_gender_report,
                                                   sex_report_eligibility)
                    generate_report(rep, request=request)
                    # 2026-12-28：巴西额外报告（Sexagem Fetal）—— 仅 巴西 + 额外信息=是 + 性别可判定 才出
                    _elig, _hint = sex_report_eligibility(rep)
                    if _elig:
                        _sp, _sw = generate_gender_report(rep, request=request)
                        sex_ok, sex_err = bool(_sp), ("" if _sp else str(_sw or ""))
                except Exception as e:      # DOCX 失败不回滚复核状态，但必须报出来
                    docx_ok, docx_err = False, str(e)[:200]
                reviewed.append({"id": str(rep.id), "report_number": rep.report_number,
                                 "docx": docx_ok, "docx_error": docx_err,
                                 "sex_report": sex_ok, "sex_report_error": sex_err})
            except Exception as e:
                failed.append({"report_number": rep.report_number, "error": str(e)[:200]})
        return Response({"reviewed": len(reviewed), "items": reviewed,
                         "skipped": skipped, "failed": failed})

    @action(detail=False, methods=["post"], url_path="batch_verify")
    def batch_verify(self, request):
        """POST /reports/batch_verify/ {batch_number|report_ids, verifier_name, password}

        宽松口径：只验证 REVIEWED；通过后置 RELEASED 并把样本置 REPORTED。
        """
        verifier, err = self._resolve_signer(
            (request.data.get("verifier_name") or "").strip(),
            (request.data.get("password") or "").strip(), "验证")
        if err:
            return err
        qs = self._batch_scope(request.data.get("report_ids"),
                               (request.data.get("batch_number") or "").strip())
        if qs is None:
            return Response({"error": "请提供 batch_number 或 report_ids"}, status=400)

        verified, skipped, failed = [], [], []
        for rep in qs:
            if rep.status != "REVIEWED":
                skipped.append({"report_number": rep.report_number, "status": rep.status})
                continue
            try:
                now = timezone.now()
                old_status = rep.status
                old_sample_status = rep.sample.status
                rep.status = "RELEASED"
                rep.verified_by = verifier
                rep.verified_at = now
                rep.released_at = now
                rep.save(update_fields=["status", "verified_by", "verified_at",
                                        "released_at", "updated_at"])
                rep.sample.status = "REPORTED"
                rep.sample.save(update_fields=["status", "updated_at"])
                _report_audit(request, rep, "VERIFY", {
                    "status": {"old": old_status, "new": "RELEASED"},
                    "verified_by": {"old": "", "new": verifier.first_name or verifier.username},
                    "released_at": {"old": "", "new": now.isoformat()},
                    "sample_status": {"old": old_sample_status, "new": "REPORTED"},
                })
                verified.append({"id": str(rep.id), "report_number": rep.report_number})
            except Exception as e:
                failed.append({"report_number": rep.report_number, "error": str(e)[:200]})
        return Response({"verified": len(verified), "items": verified,
                         "skipped": skipped, "failed": failed})

    @action(detail=False, methods=["get"], url_path="batch_zip")
    def batch_zip(self, request):
        """GET /reports/batch_zip/?batch_number=XXX → 该批次已生成 DOCX 打包下载。"""
        import io as _io
        import os
        import zipfile
        from django.conf import settings as dj_settings
        from django.http import HttpResponse

        bn = (request.query_params.get("batch_number") or "").strip()
        qs = self._batch_scope(None, bn)
        if qs is None:
            return Response({"error": "请提供 batch_number"}, status=400)
        buf = _io.BytesIO()
        n = 0
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for rep in qs:
                if not rep.pdf_file_path:
                    continue
                path = os.path.join(dj_settings.MEDIA_ROOT, rep.pdf_file_path)
                if os.path.exists(path):
                    z.write(path, arcname=os.path.basename(path))
                    n += 1
        if n == 0:
            return Response({"error": "该批次还没有已生成的报告文件"}, status=400)
        buf.seek(0)
        resp = HttpResponse(buf.getvalue(), content_type="application/zip")
        resp["Content-Disposition"] = f'attachment; filename="reports_{bn}.zip"'
        return resp

    @action(detail=False, methods=["post"], url_path="batch-update-send-report-id")
    def batch_update_send_report_id(self, request):
        """Batch update send_report_id on Sample records.
        
        POST /api/v1/reports/batch-update-send-report-id/
        Body: { "updates": [{"sample_id": "xxx", "send_report_id": "VGNPT..."}, ...] }
        """
        updates = request.data.get("updates", [])
        if not updates:
            return Response({"error": "No updates provided"}, status=400)
        
        from lims.apps.samples.models import Sample
        updated = []
        errors = []
        for item in updates:
            sample_id = item.get("sample_id")
            send_id = item.get("send_report_id", "")
            if not sample_id:
                errors.append({"item": item, "error": "sample_id required"})
                continue
            try:
                sample = Sample.objects.get(id=sample_id, is_deleted=False)
                old_send = sample.send_report_id or ""
                sample.send_report_id = send_id
                sample.save(update_fields=["send_report_id", "updated_at"])
                if (send_id or "") != old_send:
                    for _rep in Report.objects.filter(sample=sample):
                        _report_audit(request, _rep, "UPDATE", {
                            "send_report_id": {"old": old_send, "new": send_id},
                        })
                updated.append({"sample_id": sample_id, "send_report_id": send_id})
            except Sample.DoesNotExist:
                errors.append({"sample_id": sample_id, "error": "Sample not found"})
        
        return Response({
            "updated_count": len(updated),
            "error_count": len(errors),
            "updated": updated,
            "errors": errors,
        })