# -*- coding: utf-8 -*-
"""NIPT 样本「阶段 / 失败」派生（2026-12-08）

设计前提（用户 2026-12-08 确认）：
- **不写 Sample.status**：CRM 通知、报告筛选、血浆分离都读它，新增失败枚举牵连太大。
- 失败与进度全部**实时派生**：每步取「最新一次尝试」的行；重做后新批次产生新行 → 自动恢复，
  旧失败行不用删。
- 生信口径：qc_status 不是 PASS（含 No Call / 未判 / 空）且已处理过 → 算失败。
"""
from __future__ import annotations

STEP_LABELS = {
    "PLASMA_SEPARATED": "血浆已分离",
    "EXTRACTION": "提取",
    "LIBRARY": "建库",
    "POOLING": "Pooling",
    "SEQUENCING": "测序",
    "BIOINFO": "生信",
    "REPORTED": "已出报告",
}


def _step_defs():
    from lims.apps.nipt_workflow.models import (
        NiptExtractionSample, NiptLibrarySample, NiptPoolingSample,
        NiptSequencingSample, NiptBioinformaticsSample)
    return [
        ("EXTRACTION", NiptExtractionSample),
        ("LIBRARY", NiptLibrarySample),
        ("POOLING", NiptPoolingSample),
        ("SEQUENCING", NiptSequencingSample),
        ("BIOINFO", NiptBioinformaticsSample),
    ]


def derive_for_samples(sample_ids) -> dict:
    """批量派生（一页样本 = 每步 1 条 SQL）。

    返回 {str(sample_id): {
        current_stage, stage_label, batch_number,
        failed_step, failed_step_label, failure_note, failure_at,
    }}
    未参与实验的样本不在返回里（前端回退 Sample.status）。
    """
    ids = [i for i in sample_ids if i]
    if not ids:
        return {}
    out: dict = {}

    def _slot(sid):
        return out.setdefault(str(sid), {
            "current_stage": "", "stage_label": "", "batch_number": "",
            "failed_step": "", "failed_step_label": "", "failure_note": "",
            "failure_at": None,
        })

    for code, M in _step_defs():
        rows = (M.objects.filter(sample_id__in=ids)
                .values("sample_id", "qc_status", "qc_note", "processed_at", "created_at",
                        "batch__batch_number")
                .order_by("sample_id", "-created_at"))
        seen = set()
        for r in rows:
            sid = str(r["sample_id"])
            if sid in seen:          # 只看该步「最新一次尝试」
                continue
            seen.add(sid)
            d = _slot(sid)
            d["current_stage"] = code
            d["stage_label"] = STEP_LABELS.get(code, code)
            d["batch_number"] = r["batch__batch_number"] or ""
            qc = (r["qc_status"] or "").upper()
            failed = qc == "FAIL"
            if code == "BIOINFO" and not failed and r["processed_at"] and qc != "PASS":
                failed = True
            if failed and not d["failed_step"]:      # 最早失败的那一步
                d["failed_step"] = code
                d["failed_step_label"] = STEP_LABELS.get(code, code)
                d["failure_note"] = r["qc_note"] or ""
                d["failure_at"] = (r["processed_at"] or r["created_at"])

    # 只有血浆分离记录、没有后续步骤 → 血浆已分离
    try:
        from lims.apps.plasma_separation.models import PlasmaSeparationSample
        sids = (PlasmaSeparationSample.objects.filter(sample_id__in=ids)
                .values_list("sample_id", flat=True).distinct())
        for sid in (str(x) for x in sids):
            d = _slot(sid)
            if not d["current_stage"]:
                d["current_stage"] = "PLASMA_SEPARATED"
                d["stage_label"] = STEP_LABELS["PLASMA_SEPARATED"]
    except Exception:            # noqa: BLE001
        pass

    return out
