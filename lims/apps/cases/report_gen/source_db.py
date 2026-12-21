#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据库数据源（服务器模式）—— 骨架

阶段二落地：脚本跑在服务器上（能 import django），直接从 LIMS 库取数，
不再需要导出 xlsx；附表 .last 从「生信模块上传后存的库/文件」里按 PT 号取。

当前状态：数据行的组装已按《docs/字段映射.md》实现；
        附表取数留 TODO（等 .last 存储方案定稿）。
"""
import os
from datetime import date as _date

# ⚠️ 只有服务器模式（gen_report.py --mode db）才会 import 本模块
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lims.config.settings.base")

import django  # noqa: E402

django.setup()

from core import strip_cycle_suffix  # noqa: E402

from lims.apps.cases.models import Case, CaseSample, NipptBioinfoPair  # noqa: E402

# 报告版本 → 渠道
def channel_of(report_version):
    rv = (report_version or "").strip()
    if rv == "国内":
        return "wj"
    if rv == "巴西":
        return "br"
    return "hk"


def _cs_of(bioinfo_sample):
    """生信样本行 → 对应的业务 CaseSample。

    ⚠️ NipptBioinfoPair 没有 case_sample_ids；配对通过 mother_sample/father_sample 两个
    NipptBioinfoSample 外键关联，业务 id 存在生信样本行的 case_sample_ids 里。
    """
    if not bioinfo_sample or not bioinfo_sample.case_sample_ids:
        return None
    return (CaseSample.objects.filter(id=bioinfo_sample.case_sample_ids[0])
            .select_related("sample").first())


def _pair_case_samples(pair):
    """配对里的母亲/疑父 CaseSample。"""
    return _cs_of(pair.mother_sample), _cs_of(pair.father_sample)


def _pt_of(cs):
    return cs.test_sample_id if cs else ""


def case_client_id(case):
    """报告里的 case_id（客户编号）：优先母亲样本的 Sample.external_id，
    没有母亲（只登记男性）时取任一有值的样本 —— 与「只登记男性」修复的口径一致。"""
    qs = CaseSample.objects.filter(case=case).select_related("sample")
    for cs in qs:
        if cs.role == "MOTHER" and (cs.sample.external_id or ""):
            return cs.sample.external_id
    for cs in qs:
        if (cs.sample.external_id or ""):
            return cs.sample.external_id
    return ""


def _father_identity(pair):
    """父方的「人」的标识：该疑父条目对应的 CaseSample 集合（重采/重做归一到根样本）。

    同一父亲在两个批次各配一次（母亲重采/补样后常见）→ 身份相同，不算多疑父；
    父方 bioinfo 条目在每批次都是新行，不能用 father_sample_id 判身份。

    2026-11-30 修：同一个人「原样本失败 + 重采」也会产生两条父方 CaseSample
    （PT72770H / PT72770H_T1，后者 redo_of 指向前者）。原来直接比 case_sample_ids
    → 判成两个疑父 → 报告文件名多出 a/b 后缀（用户报障 PT72770b）。
    现在沿 redo_of / resample_of 向上归一到根样本：同一人的多次检测 → 同一个 root；
    真正的多疑父是不同的人 → 不同 root，判定不变。

    2026-12-21 修：同一疑父「一次收样多种类型」（毛发 / 指甲 / 牙刷…）是几条互不关联的
    CaseSample（没有 redo_of/resample_of），但**共用同一个 PT 号**（PT73194H ×3）。
    原来按 root 的 CaseSample id 当身份 → 判成多个疑父 → 报告 样本编号/检案号码
    多出 a/b 后缀（用户报障 PT73194b）。现在身份 key 改为「根样本去循环后缀后的 PT 号」
    （PT73194H_R4 → PT73194H）；真多疑父是不同的 PT（PT72572H / PT72572HB）→ 仍判 multi；
    没 PT 号时才退回 CaseSample 根 id。
    """
    try:
        ids = list(pair.father_sample.case_sample_ids or [])
    except Exception:                              # noqa: BLE001
        ids = []
    if not ids:
        return ("__row__" + str(pair.father_sample_id),)

    keys = []
    for cid in ids:
        cs = CaseSample.objects.filter(id=cid).first()
        depth = 0
        while cs is not None and depth < 10:       # 防数据环
            up = getattr(cs, "redo_of", None) or getattr(cs, "resample_of", None)
            if up is None:
                break
            cs = up
            depth += 1
        if cs is None:
            keys.append("id:" + str(cid))
            continue
        pt = strip_cycle_suffix(getattr(cs, "test_sample_id", "") or "").strip().upper()
        keys.append(("pt:" + pt) if pt else ("id:" + str(cs.id)))
    return tuple(sorted(set(keys)))


def _multi_father(pair):
    """该案例是否存在「父方不同」的另一条配对（多疑父 HA/HB…）。

    2026-11-18 修：原来只查同批次（pair.batch.pairs）。母亲跨批次配对上线后，
    一个案例的两个疑父会分处不同批次 → multi_father 恒为 False，
    报告文件名与文档里的样本编号/检案号码都不带 a/b（用户报障：PT72572 的 HB 报告）。
    改为跨批次、按父亲身份去重判定。
    """
    try:
        me = _father_identity(pair)
        for q in NipptBioinfoPair.objects.filter(case_id=pair.case_id).select_related("father_sample"):
            if _father_identity(q) != me:
                return True
        return False
    except Exception:                              # noqa: BLE001
        return False


def _father_suffix(pair):
    """多疑父时文件名/文档编号里的单字母后缀。

    2026-11-18：多疑父判定已改为跨批次（见 _multi_father）；
    标签末位小写（HA→a、HB→b、裸 H→h），与历史报告一致。
    若同一案例的两个疑父标签相同（都叫 H → 都是 h，会撞名，PT72294 就是），
    退化为按案例内顺序 a/b/c —— 2026-11-03「多疑父文件名必须能区分」的初衷。
    """
    try:
        if not _multi_father(pair):
            return ""
        label = str(getattr(pair, "father_label", "") or "").strip().upper()
        mine = label[-1].lower() if label else ""
        me = _father_identity(pair)

        siblings, seen = [], {me}
        for q in (NipptBioinfoPair.objects.filter(case_id=pair.case_id)
                  .select_related("father_sample").order_by("father_label")):
            k = _father_identity(q)
            if k in seen:
                continue
            seen.add(k)
            siblings.append(q)
        taken = {str(getattr(q, "father_label", "") or "").strip().upper()[-1:].lower()
                 for q in siblings}
        taken.discard("")
        if mine and mine not in taken:
            return mine

        ordered, seen2 = [], set()
        for q in (NipptBioinfoPair.objects.filter(case_id=pair.case_id)
                  .select_related("father_sample")
                  .order_by("father_label", "father_sample__patient_name")):
            k = _father_identity(q)
            if k in seen2:
                continue
            seen2.add(k)
            ordered.append(k)
        if me in ordered:
            return chr(97 + min(ordered.index(me), 25))
        return mine
    except Exception:                              # noqa: BLE001
        return ""


def build_row(pair):
    """NipptBioinfoPair → 报告渲染所需的行字典（键名与模板一致）。"""
    case = pair.case
    mother, father = _pair_case_samples(pair)
    ms = mother.sample if mother else None
    fs = father.sample if father else None
    rv = (case.report_version or "").strip()
    vg_id = strip_cycle_suffix(_pt_of(mother))       # 2026-11-25：报告里不出现 _R/_T
    # 样本类型 = 【该配对实际使用的父方样本】的 sample_source，并按报告版本语言化
    # （2026-10-13 用户确认；此前取的是母亲 → 报告该栏恒为 血液/BLOOD，男性材质错）
    from core import localize_sample_source
    father_source = (father.sample_source if father else "") or ""
    sm_type = localize_sample_source(father_source, rv)

    # 结果：INCLUSION→支持 / EXCLUSION→不支持 / 空→''（不出报告）
    result_cn = {"INCLUSION": "支持", "EXCLUSION": "不支持"}.get(pair.result, "")
    result = result_cn

    # 胎儿浓度 FF = 母亲浓度（生信/报告模块的 M.Conc，库内存 0~1 小数）
    # 巴西模板必填、泰国等模板 {{FF}}；缺失时渲染器会显示 None / 拒出（2026-10-19）
    ff = pair.mother_concentration
    if ff is None and pair.mother_sample is not None:
        ff = getattr(pair.mother_sample, "concentration", None)

    # 胎儿性别：母亲样本的 y_ratio
    from core import fetal_sex_from_y_ratio
    sex = fetal_sex_from_y_ratio(getattr(pair, "mother_y_ratio", None))

    _report_date = case.expected_completion or _date.today()

    row = {
        # 通用
        "报告版本": rv,
        "result": result,          # 模板里判 Y/N 用（渲染器转换）
        "结果": result_cn,          # 国内模板正文/判断用中文（支持/不支持）
        "case_id": case_client_id(case),      # ✅ 已确认：母亲样本的 Sample.external_id
        "vg_id": vg_id,
        "test_id": vg_id,
        "万基编号": vg_id,
        "mother_test_id": strip_cycle_suffix(mother.test_sample_id if mother else ""),
        "father_test_id": strip_cycle_suffix(father.test_sample_id if father else ""),
        # 2026-11-03：多疑父（同案例多条配对、父方样本不同）→ 国内报告名加 a/b 区分
        "father_label": (getattr(pair, "father_label", "") or ""),
        "multi_father": _multi_father(pair),
        # 多疑父时的单字母后缀（HB→b / 裸 H→h；撞名时退化 a/b/c）
        "father_suffix": _father_suffix(pair),
        "female_name": ms.patient_name if ms else "",
        "male_name": fs.patient_name if fs else "",
        "female_name2": ms.patient_name if ms else "",
        "male_name2": fs.patient_name if fs else "",
        "孕妇姓名": ms.patient_name if ms else "",
        "疑父姓名": fs.patient_name if fs else "",
        "sm_type": sm_type,
        "样本上机类型": sm_type,
        "father_sample_source": father_source,          # 原始编码（备用/排查）
        "collection_date": ms.collection_date if ms else None,
        "received_date": fs.receipt_date if fs else None,
        "男士到样": fs.receipt_date if fs else None,
        "女士到样": ms.receipt_date if ms else None,
        # 报告日期（2026-10-21 用户确认）：统一取「登记/报告模块里可编辑的报告日期」
        # → Case.expected_completion；为空才回退生成当天。
        # 中文模板的「检测时间」与「报告日期」、海外模板的 Report Date 都用同一个值。
        "report_date": _report_date,
        "报告日期": _report_date,
        "检测日期": _report_date,
        "预计出报告时间": case.expected_completion,
        "due_date": case.expected_completion,
        "申请人": case.applicant,
        # 申请日期 = 登记时的值（用户 2026-10-12 确认）→ 案例创建（登记）日期
        "申请日期": case.created_at.date() if getattr(case, "created_at", None) else None,
        "备注": case.notes or "",
        # 代孕判定（与 Case.is_surrogacy 同口径）：渲染器优先用它，无此键时回退「备注开头」
        "is_surrogacy": bool(case.is_surrogacy()) if hasattr(case, "is_surrogacy") else ((case.notes or "")[:2] == "代孕"),
        "来源": case.origin_country() if hasattr(case, "origin_country") else "",
        "sales_department": case.origin_country() if hasattr(case, "origin_country") else "",
        "Agent": case.sales_person,
        "FF": ff,   # 胎儿浓度 = M.Conc（母亲浓度）
        "f_DOB": ms.patient_dob if ms else None,
        "m_DOB": fs.patient_dob if fs else None,
        # 2026-11-10：登记时原样输入的出生日期文本（泰国报告直接用它，保留 14 Jul 1998 / 31/12/2005 这种写法）
        "f_DOB_text": (getattr(ms, "patient_dob_text", "") or "") if ms else "",
        "m_DOB_text": (getattr(fs, "patient_dob_text", "") or "") if fs else "",
        "Date_of_Birth": ms.patient_dob if ms else None,
        "gender": sex,
        # 额外信息（2026-10-13）：案例管理基本信息里显示为 gender 的那项 → Yes 才出性别报告
        "gender_info": (case.mother_gender_info() if hasattr(case, "mother_gender_info") else ""),
        # 巴西专用
        "RG_F": getattr(ms, "id_card", "") if ms else "",
        "RG_M": getattr(fs, "id_card", "") if fs else "",
        "ID do tubo-F": getattr(ms, "tube_no", "") if ms else "",
        "ID do tubo-M": getattr(fs, "tube_no", "") if fs else "",
        "Price": getattr(ms, "price", "") if ms else "",
        "Sinal": getattr(ms, "sinal", "") if ms else "",
        "Balance": getattr(ms, "balance", "") if ms else "",
        "Client Telephone": case.phone,
        # 编号 = PT编号（用户 2026-10-12 确认）；国内模板用它判 WJ/WQ
        "编号": (case.pt_number or (ms.test_sample_id if ms else "") or case.case_number),
    }
    return row


class DbSource:
    """按案例/配对从数据库取报告行。"""

    def __init__(self, appendix_root=None):
        self.appendix_root = appendix_root  # TODO: 生信上传的 .last 存储根目录

    def rows(self, case_number=None, only_with_result=True):
        qs = NipptBioinfoPair.objects.select_related("case")
        if case_number:
            qs = qs.filter(case__case_number=case_number)
        out = []
        for pair in qs:
            if only_with_result and pair.result not in ("INCLUSION", "EXCLUSION"):
                continue  # 空白/INCONCLUSIVE 不出报告
            out.append(build_row(pair))
        return out

    def appendix(self, row):
        """按 PT 号取附表文件。

        TODO（阶段二）：改为从生信上传的存储里按 PT 号取；
        当前先在 appendix_root 下扫文件名，便于联调。
        """
        from core import find_appendix
        if not self.appendix_root:
            return None, []
        code = row.get("vg_id") or row.get("test_id") or row.get("万基编号")
        return find_appendix(code, self.appendix_root)
