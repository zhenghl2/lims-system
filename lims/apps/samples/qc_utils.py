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
    "COMPLETED": "已完成",
    "PLASMA_SEPARATED": "血浆已分离",
    "EXTRACTION": "提取",
    "LIBRARY": "建库",
    "POOLING": "Pooling",
    "SEQUENCING": "测序",
    "BIOINFO": "生信",
    "REPORTED": "已出报告",
}


# 终态：派生阶段直接用 Sample.status（筛选/显示同口径）
TERMINAL_STAGES = {"COMPLETED", "REPORTED", "REJECTED", "ARCHIVED", "DISPOSED"}

# 派生阶段 code（前端下拉与后端筛选共用；注意是派生口径的 LIBRARY / BIOINFO 写法）
STAGE_CODES = {
    "PLASMA_SEPARATED", "EXTRACTION", "LIBRARY", "POOLING", "SEQUENCING", "BIOINFO",
    "COMPLETED", "REPORTED", "REJECTED",
}


def sample_ids_by_stage(stages, candidate_ids=None):
    """返回「当前派生阶段」属于 stages 的 sample_id 列表（与列表状态列同一口径）。

    E1：当前量级（NIPT 百级）先取候选 id → derive → 集合过滤，实现简单、易核对；
    将来单素材量上万时可在此换成 SQL UNION 子查询，调用方(views.get_queryset)无需改动。
    candidate_ids 为 None 时只计算显式传入的阶段，不做全表扫描。
    """
    want = {(s or "").strip().upper() for s in (stages or []) if (s or "").strip()}
    if not want or candidate_ids is None:
        return []
    derived = derive_for_samples(list(candidate_ids))
    return [sid for sid, d in derived.items()
            if (d.get("current_stage") or "").upper() in want]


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

    # 2026-12-10（A1）：终态优先。
    # Sample.status 只在「完成本步」时写入，而派生是「建出批次行即推进」——天然领先一格，
    # 于是「筛已完成」的行会显示成「生物信息分析」。这里用业务终态覆盖派生阶段，让筛选与显示同源。
    # 只改 current_stage/stage_label，failed_step 判定保持不变（redo/recollect 依赖它）。
    try:
        from lims.apps.samples.models import Sample as _Sample
        for sid, st in (_Sample.objects.filter(id__in=ids)
                        .values_list("id", "status")):
            st = (st or "").strip().upper()
            if st in TERMINAL_STAGES:
                d = _slot(str(sid))
                d["current_stage"] = st
                d["stage_label"] = STEP_LABELS.get(st, st)
    except Exception:            # noqa: BLE001
        pass

    return out


def build_timeline(sample) -> dict:
    """单个样本的完整实验记录（弹窗用）。只读，不写库。"""
    from lims.apps.plasma_separation.models import PlasmaSeparationSample

    steps = []

    # 血浆分离
    for r in (PlasmaSeparationSample.objects.filter(sample=sample)
              .select_related("batch", "batch__operator")
              .order_by("batch__experiment_date", "batch__experiment_time")):
        b = r.batch
        at = None
        try:
            from datetime import datetime
            at = datetime.combine(b.experiment_date, b.experiment_time).isoformat()
        except Exception:                    # noqa: BLE001
            at = None
        steps.append({
            "step": "PLASMA_SEPARATED", "label": STEP_LABELS["PLASMA_SEPARATED"],
            "attempt": 1, "batch": b.batch_number, "batch_id": str(b.id),
            "batch_status": b.status,
            "status": r.qc_result, "qc_status": r.qc_result,
            "qc_note": r.qc_reason or r.notes or "",
            "operator": getattr(b.operator, "username", "") or "",
            "at": at, "created_at": at,
            "is_qc": False, "is_failure": r.qc_result == "FAIL",
            "well": "", "extra": "血浆 %s 份" % r.plasma_count,
        })

    for code, M in _step_defs():
        attempt = 0
        for r in (M.objects.filter(sample=sample).select_related("batch")
                  .order_by("created_at")):
            attempt += 1
            qc = (r.qc_status or "").upper()
            failed = qc == "FAIL"
            if code == "BIOINFO" and not failed and r.processed_at and qc != "PASS":
                failed = True
            extra = ""
            if r.is_qc:
                extra = "质控样本"
            elif r.well_position:
                extra = "孔位 %s" % r.well_position
            steps.append({
                "step": code, "label": STEP_LABELS.get(code, code),
                "attempt": attempt, "batch": r.batch.batch_number if r.batch else "",
                # 2026-12-08：批次 id 供前端跳转（号码不唯一到表，必须带 id + step 区分）
                "batch_id": str(r.batch_id) if r.batch_id else "",
                "batch_status": r.batch.status if r.batch else "",
                "status": r.status, "qc_status": r.qc_status or "",
                "qc_note": r.qc_note or "", "operator": r.operator or "",
                "at": (r.processed_at or r.created_at).isoformat() if (r.processed_at or r.created_at) else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "is_qc": bool(r.is_qc), "is_failure": failed,
                "well": r.well_position or "", "extra": extra,
            })

    d = derive_for_samples([sample.id]).get(str(sample.id), {})
    failed = d.get("failed_step") or ""
    status = getattr(sample, "status", "") or ""
    rejected = status == "REJECTED"
    remaining = getattr(sample, "plasma_remaining", 0) or 0

    return {
        "sample": {
            "id": str(sample.id),
            "sample_id": sample.sample_id,
            "vg_id": sample.vg_id or "",
            "patient_name": getattr(sample, "patient_name", "") or "",
            "sample_source": getattr(sample, "sample_source", "") or "",
            "panel": getattr(getattr(sample, "panel", None), "code", "") or "",
            "status": status,
            "status_display": getattr(sample, "get_status_display", lambda: status)(),
            "derived_stage": d.get("current_stage") or "",
            "derived_stage_label": d.get("stage_label") or "",
            "failed_step": failed,
            "failed_step_label": d.get("failed_step_label") or "",
            "failure_note": d.get("failure_note") or "",
            "failure_at": d.get("failure_at").isoformat() if d.get("failure_at") else None,
            "plasma_remaining": remaining,
            "retest_flag": getattr(sample, "retest_flag", "") or "",
            "rejection_reason": getattr(sample, "rejection_reason", "") or "",
            "recollected_from_vg_id": getattr(sample, "recollected_from_vg_id", "") or "",
        },
        "steps": steps,
        "history": (getattr(sample, "experiment_history", None) or [])[::-1],
        "can_redo": bool(failed or rejected) and remaining > 0,
        "can_recollect": bool(failed or rejected),
        "redo_blocked_reason": "" if remaining > 0 else "剩余血浆为 0，无法重做，请走重采",
    }


# ── 2026-12-08：生信结果阳性判定（结构取自 chip 导入的真实 entry）──
POSITIVE_RISK_KEYS = ["t21", "t18", "t13", "xo", "xxx", "xxy", "xyy"]
POSITIVE_TEXT_KEYS = ["result", "all_chrom", "plus_result", "plus_highrisk_items"]


def positive_items(summary) -> list:
    """返回命中的阳性项（如 ['T21'] / ['RESULT']），空列表 = 阴性。

    真实 entry 形如：
      {"t21": "Low Risk", "t18": "Low Risk", "t13": "Low Risk",
       "xo"/"xxx"/"xxy"/"xyy": "Low Risk", "result": "normal/normal",
       "all_chrom": "低风险", "plus_result": "低风险", "qc_status": "PASS"}
    任一 T13/T18/T21/XO/XXX/XXY/XYY = High Risk，或 result 含 chr13/18/21，
    或 all_chrom / plus_result 含「高风险 / High Risk / 阳性」→ 阳性。
    """
    if not isinstance(summary, dict):
        return []
    hits = []
    for k in POSITIVE_RISK_KEYS:
        v = str(summary.get(k) or "")
        if v and ("high" in v.lower() or "高" in v or "阳性" in v):
            hits.append(k.upper())
    for k in POSITIVE_TEXT_KEYS:
        v = str(summary.get(k) or "")
        if not v:
            continue
        low = v.lower()
        if ("chr21" in low or "chr18" in low or "chr13" in low
                or "high risk" in low or "高风险" in v or "阳性" in v):
            hits.append(k.upper())
    return list(dict.fromkeys(hits))


def batch_results_map():
    """{sample_id: (entry, batch_number, created_at)} —— 每样本取最新一条有结果的生信行。"""
    from lims.apps.nipt_workflow.models import NiptBioinformaticsSample
    latest = {}
    qs = (NiptBioinformaticsSample.objects
          .exclude(result_summary__isnull=True).exclude(result_summary={})
          .select_related("batch", "sample").order_by("sample_id", "-created_at"))
    for r in qs:
        sid = str(r.sample_id)
        if sid in latest:
            continue
        latest[sid] = (r.result_summary or {}, r.batch.batch_number if r.batch else "",
                       r.processed_at or r.created_at)
    return latest