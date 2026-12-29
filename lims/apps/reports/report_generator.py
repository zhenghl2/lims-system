"""
NIPT Report Generator — generates DOCX reports from LIMS data using docxtpl templates.

2026-12-29：按实验室新模板/V2 逻辑整体更新（依据 VG_NIPT_v2/nipt_report.py）：
- SOURCE_CONFIG：来源 → 模板 / 语言翻译(西德意法) / 小数逗号 / 巴西 / 日期格式
- 新模板：巴西 BASIC / PLUS（PLUS 增 9/16/22 三体 + Z9/Z16/Z22）、CYJ 各语种、CYJ美国、CYJ印度、英文 等
- v2 数据逻辑：normalize / fill_plus(93 项 NIPT_P) / derive(other_chr、T9/T16/T22、Basic All 全染色体) /
  validate（仅 warning）/ translate_risk / apply_decimal_comma / apply_brazil / apply_item_coloring
- 日期：新版 YYYY/M/D（不补零）+ Report Date YYYY.MM.DD；巴西 dd/mm/yyyy；BCC 保持 ISO(YYYY-MM-DD)
- 巴西 no-result 仍用旧 NIPT_no_result 模板（用户 2026-12-29 确认）
"""
import os
import re
import logging
from datetime import datetime, date
from docxtpl import DocxTemplate, RichText
from django.conf import settings

logger = logging.getLogger("lims.reports")

# ── Template paths (relative to reports/templates/) ──
TPL_DIR = os.path.join(os.path.dirname(__file__), "templates")

TEMPLATE_MAP = {
    # BCC / 通用英文（2026-12-18 更新）
    "basic": "Test_Report-Low_risk_basic_tpl.docx",
    "basic_twin": "Test_Report-Low_risk_basic_twin_tpl.docx",
    "plus": "Test_Report-Low_risk_plus_tpl.docx",
    "basic_all": "Test_Report-Low_risk_basic_all_tpl.docx",
    # 英文（新）
    "basic_en": "Test_Report-Low_risk_basic_tpl_en.docx",
    "plus_en": "Test_Report-Low_risk_plus_tpl_en.docx",
    # 巴西（2026-12 新模板：BASIC / PLUS；PLUS 含 9/16/22）
    "basic_br": "MODELO_DE_LAUDO-BASIC_tpl.docx",
    "plus_br": "MODELO_DE_LAUDO-PLUS_tpl.docx",
    "plus_br_no_result": "MODELO_DE_LAUDO-NIPT_no_result_tpl.docx",
    "br_sex": "Laudo-Sexagem-tpl.docx",
    # 西班牙代理（旧模板，保留）
    "basic_span": "Test_Report-Low_risk_basic_tpl_span.docx",
    "plus_span": "Test_Report-Low_risk_plus_tpl_span.docx",
    # 澳洲
    "basic_aus": "Test_Report-Low_risk_basic_tpl_aus.docx",
    "plus_aus": "Test_Report-Low_risk_plus_tpl_aus.docx",
    # CYJ 通用英文
    "basic_cyj": "Test_Report-Low_risk_basic_tpl_cyj.docx",
    "plus_cyj": "Test_Report-Low_risk_plus_tpl_cyj.docx",
    # CYJ 各语种 / 地区（2026-12 新增）
    "basic_cyj_in": "Test_Report-Low_risk_basic_tpl_cyj_india.docx",
    "plus_cyj_in": "Test_Report-Low_risk_plus_tpl_cyj_india.docx",
    "basic_cyj_us": "Test_Report-Low_risk_basic_tpl_cyj_en-us.docx",
    "plus_cyj_us": "Test_Report-Low_risk_plus_tpl_cyj_en-us.docx",
    "basic_cyj_sp": "Test_Report-Low_risk_basic_tpl_cyj_spanish.docx",
    "plus_cyj_sp": "Test_Report-Low_risk_plus_tpl_cyj_spanish.docx",
    "basic_cyj_de": "Test_Report-Low_risk_basic_tpl_cyj_German.docx",
    "plus_cyj_de": "Test_Report-Low_risk_plus_tpl_cyj_German.docx",
    "basic_cyj_it": "Test_Report-Low_risk_basic_tpl_cyj_italy.docx",
    "plus_cyj_it": "Test_Report-Low_risk_plus_tpl_cyj_italy.docx",
    "basic_cyj_fr": "Test_Report-Low_risk_basic_tpl_cyj_french.docx",
    "plus_cyj_fr": "Test_Report-Low_risk_plus_tpl_cyj_french.docx",
    # BCC QC failure templates
    "basic_fail": "Test_Report-Low_risk_basic_fail_tpl.docx",
    "basic_all_fail": "Test_Report-Low_risk_basicAll_fail_tpl.docx",
    "plus_fail": "Test_Report-Low_risk_plus_fail_tpl.docx",
}

# ── 结果项 ──
BASIC_ITEMS = ["T21", "T18", "T13", "XO", "XXX", "XXY", "XYY"]
PLUS_ITEMS = ["NIPT_P%03d" % i for i in range(1, 94)]
Z_ITEMS = ["Zscore21", "Zscore18", "Zscore13", "Zscore9", "Zscore16", "Zscore22"]
EXTRA_CHROMS = ["T9", "T16", "T22"]
RESULT_COLS = BASIC_ITEMS          # 兼容旧引用

RISK_HIGH, RISK_LOW, RISK_NO = "High Risk", "Low Risk", "No Result"

# QC failure values and their report descriptions
QC_FAIL_VALUES = {"浓度低", "高GC", "数据量不足", "多条染色体临界", "其他"}
QC_FAILURE_MESSAGES = {
    "浓度低": "No results due to insufficient fetal DNA or combination with other factors "
              "in this sample. The reason may include normal variation, gestational age, "
              "maternal weight, and certain medications. Redraw is recommended.",
    "高GC": "GC values higher in experimental group compared to control. "
            "Repeat specimen recommended for confirmation.",
    "多条染色体临界": "No results due to limitations of the test algorithm. "
                     "A repeat specimen is required for further testing.",
    "数据量不足": "Insufficient data for accurate analysis. "
                  "A repeat specimen is required for further testing.",
    "其他": "Test could not be completed. A repeat specimen is recommended.",
}

# 语言翻译表（来自 v2 脚本）
RISK_TRANS = {
    "es": {RISK_HIGH: "Alto riesgo", RISK_LOW: "Bajo riesgo", RISK_NO: "Sin resultado"},
    "de": {RISK_HIGH: "Hohes Risiko", RISK_LOW: "Niedriges Risiko", RISK_NO: "Kein Ergebnis"},
    "it": {RISK_HIGH: "Alto rischio", RISK_LOW: "Basso rischio", RISK_NO: "Nessun esito"},
    "fr": {RISK_HIGH: "Risque élevé", RISK_LOW: "Faible risque", RISK_NO: "aucun résultat"},
}
OTHER_CHR_TRANS = {
    "es": {"not_detected": "No se detectaron anomalías", "trisomy": "Trisomía"},
    "de": {"not_detected": "Nicht nachgewiesen", "trisomy": "Trisomie"},
    "it": {"not_detected": "Non Rilevata", "trisomy": "Trisomia"},
    "fr": {"not_detected": "Non détectée", "trisomy": "Trisomie"},
}
GENDER_TRANS = {
    "es": {"Male": "Masculino", "Female": "Femenina"},
    "de": {"Male": "Männlich", "Female": "Weiblich"},
    "it": {"Male": "Maschio", "Female": "Femmina"},
    "fr": {"Male": "Masculin", "Female": "Féminin"},
}
BRAZIL_RISK_DISPLAY = {RISK_HIGH: "Alto risco", RISK_LOW: "Baixo risco", RISK_NO: "Sem resultado"}

DISPLAY_TO_TOKEN = {RISK_HIGH: RISK_HIGH, RISK_LOW: RISK_LOW, RISK_NO: RISK_NO}
for _d in RISK_TRANS.values():
    for _k, _v in _d.items():
        DISPLAY_TO_TOKEN[_v] = _k

ITEM_KEYS = set(BASIC_ITEMS + PLUS_ITEMS + Z_ITEMS + EXTRA_CHROMS)
RED, GREEN, BLACK = "FF0000", "00B050", "000000"
FONT_NAME = "eastAsia:Times New Roman"
FONT_SIZE = 20

# ── 来源配置 ──
# date_fmt：Collection_Date / Acceptance_Date / DOB 的输出格式
#   · 新版（英文 / CYJ 各语种 / 美国 / 印度 / 澳洲 …）：%Y/%-m/%-d → 2026/12/21、1984/4/29（不补零）
#   · 巴西：dd/mm/yyyy（2026-12-21 定）    · BCC / 默认：ISO（原样）
# report_date_fmt：Report_Date 格式（巴西 dd/mm/yyyy，其余 YYYY.MM.DD；BCC 保持 ISO）
DATE_SLASH = "%Y/%-m/%-d"

DEFAULT_TEMPLATES = {"Plus": "plus", "Basic": "basic", "Basic All": "basic_all"}
CYJ_EN = {"Plus": "plus_cyj", "Basic": "basic_cyj"}

SOURCE_CONFIG = {
    "BCC": {
        "templates": DEFAULT_TEMPLATES,
        "date_fmt": "%Y-%m-%d", "report_date_fmt": "%Y-%m-%d",
    },
    "巴西万基": {
        "templates": {"Plus": "plus_br", "Basic": "basic_br", "Basic All": "basic_br"},
        "brazil": True, "no_result_template": "plus_br_no_result",
        "date_fmt": "%d/%m/%Y", "report_date_fmt": "%d/%m/%Y",
    },
    "巴西": {
        "templates": {"Plus": "plus_br", "Basic": "basic_br", "Basic All": "basic_br"},
        "brazil": True, "no_result_template": "plus_br_no_result",
        "date_fmt": "%d/%m/%Y", "report_date_fmt": "%d/%m/%Y",
    },
    "西班牙代理": {
        "templates": {"Plus": "plus_span", "Basic": "basic_span"},
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "澳洲": {
        "templates": {"Plus": "plus_aus", "Basic": "basic_aus"},
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ澳洲": {
        "templates": {"Plus": "plus_aus", "Basic": "basic_aus"},
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ印度": {
        "templates": {"Plus": "plus_cyj_in", "Basic": "basic_cyj_in"},
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ美国": {
        "templates": {"Plus": "plus_cyj_us", "Basic": "basic_cyj_us"},
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ西班牙": {
        "templates": {"Plus": "plus_cyj_sp", "Basic": "basic_cyj_sp"},
        "lang": "es", "decimal_comma": True,
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ德语": {
        "templates": {"Plus": "plus_cyj_de", "Basic": "basic_cyj_de"},
        "lang": "de", "decimal_comma": True,
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ意大利语": {
        "templates": {"Plus": "plus_cyj_it", "Basic": "basic_cyj_it"},
        "lang": "it",
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "CYJ法语": {
        "templates": {"Plus": "plus_cyj_fr", "Basic": "basic_cyj_fr"},
        "lang": "fr", "decimal_comma": True,
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    "英文": {
        "templates": {"Plus": "plus_en", "Basic": "basic_en"},
        "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d",
    },
    # CYJ 通用英文（无单独语种模板的来源）
    "CYJ": {"templates": CYJ_EN, "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d"},
    "CYJ英文": {"templates": CYJ_EN, "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d"},
    "CYJ秘鲁": {"templates": CYJ_EN, "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d"},
    "CYJ加纳": {"templates": CYJ_EN, "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d"},
    "CYJ马来西亚": {"templates": CYJ_EN, "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d"},
    "CYJ澳洲经销商": {"templates": CYJ_EN, "date_fmt": DATE_SLASH, "report_date_fmt": "%Y.%m.%d"},
}

BV_BR_SOURCES = ("巴西", "巴西万基")


def _get_template_path(name):
    return os.path.join(TPL_DIR, name)


def config_of(sample_source):
    """来源配置；未配置的来源走 BCC 通用配置（2026-12-29 确认）。"""
    src = (sample_source or "").strip()
    return SOURCE_CONFIG.get(src), src


# ═══════════════════════════════════════════════════════════════════════
#  v2 数据逻辑（移植自 VG_NIPT_v2/nipt_report.py）
# ═══════════════════════════════════════════════════════════════════════
def normalize_risk(value):
    """中文/英文风险结果 → 标准 token（High Risk / Low Risk / No Result）。"""
    s = str(value or "").strip()
    low = s.lower()
    if "高风险" in s or low in ("high risk", "high_risk", "highrisk"):
        return RISK_HIGH
    if "低风险" in s or low in ("low risk", "low_risk", "lowrisk", "normal", "正常"):
        return RISK_LOW
    if "无结果" in s or low in ("no result", "no_result", "no call", "nocall"):
        return RISK_NO
    return s


def compute_total_result(items):
    """有高风险→High；全低风险→Low；其余→No Result。"""
    if any(v == RISK_HIGH for v in items):
        return RISK_HIGH
    if all(v == RISK_LOW for v in items):
        return RISK_LOW
    return RISK_NO


def normalize_ctx(ctx):
    """基础 7 项 → token；总结果；性别 男/女→Male/Female；Gender_report→bool；Test_Option 归一。"""
    for r in BASIC_ITEMS:
        ctx[r] = normalize_risk(ctx.get(r, ""))
    ctx["result"] = compute_total_result([ctx[r] for r in BASIC_ITEMS])
    if ctx.get("Gender") == "男":
        ctx["Gender"] = "Male"
    elif ctx.get("Gender") == "女":
        ctx["Gender"] = "Female"
    ctx["Gender_report"] = str(ctx.get("Gender_report", "")).strip().lower() == "yes"
    opt = str(ctx.get("Test_Option", "")).strip().lower()
    ctx["Test_Option"] = {"plus": "Plus", "basic": "Basic", "basic all": "Basic All"}.get(
        opt, ctx.get("Test_Option", ""))


def _plus_high_raw(ctx):
    raw = str(ctx.get("plus_highrisk_items", "") or "").strip()
    # LIMS 里空值/正常被写成 "normal" → 视为没有高风险项
    if raw.lower() in ("normal", "低风险", "low risk", "正常", "no", "无", "none"):
        return ""
    return raw


def fill_plus(ctx):
    """Plus 套餐：把 plus_result / plus_highrisk_items 展开填充到 93 个 Plus 项（仅数据）。"""
    plus_result = normalize_risk(ctx.get("plus_result", ""))
    high_raw = _plus_high_raw(ctx)
    if plus_result == RISK_NO:
        ctx.update({it: RISK_NO for it in PLUS_ITEMS})
    elif plus_result == RISK_LOW:
        ctx.update({it: RISK_LOW for it in PLUS_ITEMS})
    elif plus_result == RISK_HIGH:
        ctx.update({it: RISK_LOW for it in PLUS_ITEMS})
        for it in [x.strip().upper() for x in re.split(r"[,，]", high_raw) if x.strip()]:
            ctx[it] = RISK_HIGH


def is_twin(ctx):
    s = str(ctx.get("Single/Twin", ""))
    return ("twin" in s) or ("Twin" in s)


def parse_all_chrom(ctx):
    """解析 All_chrom → (原始串, status, high_items)。

    status: low / no_result_cn / no_result_en / high / empty / unknown
    """
    ac = str(ctx.get("All_chrom", "") or "").strip()
    if ac == "":
        return ac, "empty", []
    if ac in ("低风险", "正常") or ac.lower() in ("normal", "low risk"):
        return ac, "low", []
    if ac in ("无结果", "No Call"):
        return ac, "no_result_cn", []
    if ac.lower() in ("no result", "no_result"):
        return ac, "no_result_en", []
    if ac in ("高风险",):                      # 只有汇总、没有具体染色体 → 当作 high（无明细）
        return ac, "high", []
    if ac[0] == "T":
        return ac, "high", [x.strip() for x in re.split(r"[,，]", ac) if x.strip()]
    return ac, "unknown", []


NO_RESULT_STATES = ("no_result_cn", "no_result_en")


def derive(ctx):
    """派生展示值：Z 显示、浓度(ff 已格式化)、T9/T16/T22、other_chr、twin y_detected、Basic All 全染色体。"""
    for z in Z_ITEMS:
        v = str(ctx.get(z, "") if ctx.get(z) is not None else "").strip()
        ctx[z] = "N/A" if v in ("", "nan", "None", "N/A") else format(float(v), ".2f")

    option = ctx["Test_Option"]
    ac, ac_state, ac_highs = parse_all_chrom(ctx)

    # 巴西新模板的 9/16/22：由 All_chrom 派生（LIMS 生信无 z9/z16/z22 → N/A）
    if option in ("Basic", "Plus"):
        if ac_state in ("low", "empty"):
            for it in EXTRA_CHROMS:
                ctx[it] = RISK_LOW
        elif ac_state in NO_RESULT_STATES:
            for it in EXTRA_CHROMS:
                ctx[it] = RISK_NO
        elif ac_state == "high":
            for it in EXTRA_CHROMS:
                ctx[it] = RISK_HIGH if it in ac_highs else RISK_LOW

    if option == "Plus":
        if ac_state in NO_RESULT_STATES:
            ctx["other_chr"] = RISK_NO
        elif ac_state in ("low", "empty"):
            ctx["other_chr"] = "Not Detected"
        elif ac_state == "high":
            names = [("Trisomy %s" % it[1:]) if it.startswith("T") else it for it in ac_highs]
            ctx["other_chr"] = (",".join(names) + " High Risk") if names else RISK_HIGH
    elif option == "Basic" and is_twin(ctx):
        ctx["y_detected"] = "Detected" if ctx["Gender"] == "Male" else "Not Detected"
    elif option == "Basic All":
        all_chrom_items = ["T%d" % i for i in range(1, 23) if i not in (13, 18, 21)]
        if ac_state == "low":
            for it in all_chrom_items:
                ctx[it] = RISK_LOW
            ctx["All_chrom_result"] = RISK_LOW
        elif ac_state == "high":
            for it in all_chrom_items:
                ctx[it] = RISK_LOW
            for it in ac_highs:
                if it in all_chrom_items:
                    ctx[it] = RISK_HIGH
            ctx["All_chrom_result"] = RISK_HIGH
            ctx["All_chrom_highrisk"] = "、".join(
                [it.replace("T", "chromosome ") for it in ac_highs]) if ac_highs else ""
        elif ac_state == "no_result_cn":
            for it in all_chrom_items:
                ctx[it] = RISK_NO
            ctx["All_chrom_result"] = RISK_NO


def validate_plus(ctx):
    """Plus 一致性校验（返回错误串或 None）。"""
    plus_result = normalize_risk(ctx.get("plus_result", ""))
    high_raw = _plus_high_raw(ctx)
    if plus_result not in (RISK_NO, RISK_LOW, RISK_HIGH):
        return "unknown plus_result='%s'" % plus_result
    if plus_result == RISK_LOW and high_raw:
        return "plus_result is Low Risk but plus_highrisk_items='%s'" % high_raw
    if plus_result == RISK_HIGH and not high_raw:
        return "plus_result is High Risk but plus_highrisk_items is empty"
    if plus_result == RISK_HIGH:
        highs = [x.strip().upper() for x in re.split(r"[,，]", high_raw) if x.strip()]
        unknown = [x for x in highs if x not in PLUS_ITEMS]
        if unknown:
            return "unknown plus_highrisk_items: %s" % ",".join(unknown)
    return None


def validate(ctx):
    """v2 校验（Z 与结果一致性 / 9,16,22 / Plus 一致性）。返回错误串或 None；LIMS 只记 warning。"""
    msgs = []
    for z_item, chrom in (("Zscore21", "T21"), ("Zscore18", "T18"), ("Zscore13", "T13")):
        raw = str(ctx.get(z_item, "")).strip()
        na = raw == "N/A"
        no_res = str(ctx.get(chrom, "")).strip() == RISK_NO
        if na != no_res:
            msgs.append("%s='%s' but %s='%s'" % (z_item, raw, chrom, ctx.get(chrom)))
    for z_item, chrom in (("Zscore21", "T21"), ("Zscore18", "T18"), ("Zscore13", "T13")):
        raw = str(ctx.get(z_item, "")).strip()
        if raw == "N/A":
            continue
        try:
            z = float(raw)
        except ValueError:
            msgs.append("%s='%s' is not a number" % (z_item, raw))
            continue
        res = str(ctx.get(chrom, "")).strip()
        if res == RISK_LOW and abs(z) >= 3:
            msgs.append("%s is Low Risk but %s=%s" % (chrom, z_item, z))
        elif res == RISK_HIGH and abs(z) < 3:
            msgs.append("%s is High Risk but %s=%s" % (chrom, z_item, z))
    ac_raw, _st, ac_highs = parse_all_chrom(ctx)
    for z_item, chrom in (("Zscore9", "T9"), ("Zscore16", "T16"), ("Zscore22", "T22")):
        raw = str(ctx.get(z_item, "")).strip()
        if raw in ("", "nan", "N/A"):
            continue
        try:
            z = float(raw)
        except ValueError:
            msgs.append("%s='%s' is not a number" % (z_item, raw))
            continue
        if abs(z) >= 3 and chrom not in set(ac_highs):
            msgs.append("%s=%s (|Z|>=3) but All_chrom='%s' has no %s" % (z_item, z, ac_raw, chrom))
    if str(ctx.get("Test_Option", "")).strip() == "Plus":
        perr = validate_plus(ctx)
        if perr:
            msgs.append(perr)
    return "; ".join(msgs) if msgs else None


def translate_risk(ctx, lang):
    """西/德/意/法：单项、总结果、性别、other_chr 本地化（No Result 总结果留空）。"""
    trans = RISK_TRANS[lang]
    total = ctx["result"]
    ctx["result"] = "" if total == RISK_NO else trans.get(total, total)
    for r in BASIC_ITEMS + PLUS_ITEMS:
        if r in ctx:
            ctx[r] = trans.get(ctx[r], ctx[r])
    ctx["Gender"] = GENDER_TRANS[lang].get(ctx["Gender"], ctx["Gender"])
    oc = ctx.get("other_chr")
    if isinstance(oc, str) and oc:
        octrans = OTHER_CHR_TRANS[lang]
        if oc == RISK_NO:
            ctx["other_chr"] = trans[RISK_NO]
        elif oc == "Not Detected":
            ctx["other_chr"] = octrans["not_detected"]
        elif "Trisomy" in oc:
            out = re.sub(r"Trisomy\s+(\d+)", octrans["trisomy"] + r" \1", oc)
            out = out.replace("High Risk", trans[RISK_HIGH])
            ctx["other_chr"] = out


def apply_decimal_comma(ctx):
    """欧语小数位用逗号：Z 值与 ff。"""
    for key in Z_ITEMS + ["ff"]:
        v = ctx.get(key)
        if v not in (None, "N/A"):
            ctx[key] = str(v).replace(".", ",")


def apply_brazil(ctx):
    """巴西：总结果 token → 葡语（任一项 No Result → Sem resultado）。"""
    if any(ctx.get(it) == RISK_NO for it in BASIC_ITEMS + PLUS_ITEMS + EXTRA_CHROMS):
        ctx["result"] = "Sem resultado"
        return
    total = ctx.get("result")
    if total == RISK_HIGH:
        ctx["result"] = "Alto risco"
    elif total == RISK_LOW:
        ctx["result"] = "Baixo risco"
    else:
        ctx["result"] = "Sem resultado"


def _item_richtext(ctx, key, is_brazil, font, size):
    s = str(ctx.get(key, "")).strip()
    if key in Z_ITEMS:
        is_na = (s == "N/A")
        try:
            out = abs(float(s.replace(",", "."))) >= 3
        except ValueError:
            out = False
        if is_na:
            color = BLACK
        elif out:
            color = RED
        else:
            color = GREEN if is_brazil else BLACK
        display = s
    else:
        token = DISPLAY_TO_TOKEN.get(s, s)
        if token == RISK_HIGH:
            color = RED
        elif is_brazil and token == RISK_LOW:
            color = GREEN
        else:
            color = BLACK
        display = BRAZIL_RISK_DISPLAY.get(token, s) if is_brazil else s
    return RichText(display, color=color, bold=is_brazil, font=font, size=size)


def apply_item_coloring(ctx, is_brazil, font=FONT_NAME, size=FONT_SIZE):
    """风险项 → RichText（模板 {{r KEY}} 用）；巴西 Z 不着色（模板用普通 {{ ZscoreXX }}）。"""
    keys = ITEM_KEYS if not is_brazil else ITEM_KEYS - set(Z_ITEMS)
    for key in keys:
        if key in ctx:
            ctx[key] = _item_richtext(ctx, key, is_brazil, font, size)


# ═══════════════════════════════════════════════════════════════════════
#  LIMS 数据 → context
# ═══════════════════════════════════════════════════════════════════════
def _bio_results(report):
    """生信结果 dict：旧 Run 流程取 run.bioinformatics_data；NIPT 分步流程取 content['results']。"""
    if report.run_sample and report.run_sample.run:
        run = report.run_sample.run
        bio = run.bioinformatics_data or {}
        got = bio.get(str(report.run_sample.id), {})
        if got:
            return got
    return (report.content or {}).get("results") or {}


def sex_report_eligibility(report):
    """能否生成「额外报告（Sexagem Fetal）」→ (ok, reason)。

    口径（2026-12-28 用户确认）：仅巴西（巴西 / 巴西万基）＋「额外信息」(Sample.gender_info)=Yes
    ＋ 生信性别可判定（Male/Female）。
    """
    sample = report.sample
    src = (sample.sample_source or "").strip()
    if src not in BV_BR_SOURCES:
        return False, "仅巴西样本（巴西 / 巴西万基）出额外报告"
    if str(getattr(sample, "gender_info", "") or "").strip() != "Yes":
        return False, "额外信息不是「是」"
    sex = str(_bio_results(report).get("sex", "") or "").strip()
    if sex not in ("Male", "Female"):
        return False, "性别无法判定（%s）" % (sex or "空")
    return True, ""


def build_context(report):
    """Report + Sample → 模板 context（原值；后续 normalize/derive 等处理）。"""
    sample = report.sample
    ctx = {}

    # ── Basic info from Sample ──
    ctx["Sample_source"] = sample.sample_source or ""
    ctx["Test_Option"] = sample.test_option or ""
    ctx["Accessioning_ID"] = sample.external_id or ""
    ctx["Patient_ID"] = sample.id_card or ""
    ctx["Name"] = sample.patient_name or ""
    ctx["Age"] = sample.age or ""
    ctx["Gestational_Week"] = str(sample.gestational_weeks or "") if sample.gestational_weeks else ""
    ctx["Report_code"] = sample.report_code or sample.vg_id or ""
    ctx["send_report_id"] = sample.send_report_id or ""
    ctx["Hospital_or_Clinic"] = sample.ordering_facility or ""
    ctx["Physician"] = sample.physician or ""
    ctx["Pregnancy_History"] = sample.pregnancy_history or ""
    ctx["Previous_Medical_History"] = sample.clinical_diagnosis or ""
    ctx["FedEx_No."] = sample.fedex_no or ""
    ctx["IVF"] = "IVF" if sample.ivf_status else "否"
    ctx["Single/Twin"] = "Twin" if sample.multiple_gestation else "Single"
    # 2026-12-28：额外信息（gender_info=Yes）→ Gender_report（模板按此显示/隐藏性别行）
    ctx["Gender_report"] = "YES" if str(getattr(sample, "gender_info", "") or "").strip() == "Yes" else ""

    # ── Dates（原始 date/datetime，按来源 config 在 generate_report 里格式化）──
    ctx["Collection_Date"] = sample.collection_date
    ctx["Acceptance_Date"] = sample.acceptance_date
    ctx["DOB"] = sample.patient_dob
    ctx["Last_Menstrual_Period"] = sample.last_menstrual_period
    _rdate = getattr(sample, "report_date", None)
    ctx["Report_Date"] = _rdate or report.released_at or datetime.now()
    ctx["Actua_Report_Date"] = ctx["Report_Date"]

    # ── Bioinformatics data ──
    bio = _bio_results(report)
    # 缺值统一给 ""（validate 会把 ""/N/A 跳过；derive 再格式化为 N/A）
    for _zk, _bk in (("Zscore21", "z21"), ("Zscore18", "z18"), ("Zscore13", "z13"),
                     ("Zscore9", "z9"), ("Zscore16", "z16"), ("Zscore22", "z22")):
        _zv = bio.get(_bk)
        ctx[_zk] = _zv if _zv is not None else ""

    qc_status = str(bio.get("qc_status", "") or "").strip()
    ctx["failure_reason"] = QC_FAILURE_MESSAGES.get(qc_status, "")
    ctx["_qc_status"] = qc_status
    ctx["T21"] = bio.get("t21", "")
    ctx["T18"] = bio.get("t18", "")
    ctx["T13"] = bio.get("t13", "")
    ctx["XO"] = bio.get("xo", "")
    ctx["XXX"] = bio.get("xxx", "")
    ctx["XXY"] = bio.get("xxy", "")
    ctx["XYY"] = bio.get("xyy", "")
    ctx["All_chrom"] = bio.get("all_chrom", "")
    ctx["Gender"] = bio.get("sex", "")
    ctx["plus_result"] = bio.get("plus_result", "")
    ctx["plus_highrisk_items"] = bio.get("plus_highrisk_items", "")

    # ff：百分比（13.41%），来自 ff_percent（数值 13.41）
    ff_val = bio.get("ff_percent")
    try:
        ctx["ff"] = ("%.2f%%" % float(ff_val)) if ff_val is not None else "0.00%"
    except (TypeError, ValueError):
        ctx["ff"] = "0.00%"

    return ctx


def _apply_dates(ctx, cfg):
    """Collection_Date / Acceptance_Date / DOB 按来源 date_fmt 格式化（date 对象也能格式化）。"""
    fmt = cfg.get("date_fmt", "%Y-%m-%d")
    for f in ("Collection_Date", "Acceptance_Date", "DOB"):
        t = ctx.get(f)
        if isinstance(t, (datetime, date)):
            ctx[f] = t.strftime(fmt)
    rd = ctx.get("Report_Date")
    if isinstance(rd, (datetime, date)):
        s = rd.strftime(cfg.get("report_date_fmt", "%Y.%m.%d"))
        ctx["Report_Date"] = s
        ctx["Actua_Report_Date"] = s


def _select_template(report, ctx, cfg, is_default_cfg, is_qc_fail):
    """选模板：返回 (template_path, tpl_key)。"""
    option = ctx["Test_Option"]
    has_no_result = any(ctx.get(r) == RISK_NO for r in BASIC_ITEMS)

    # 巴西 no-result → 旧 NIPT_no_result 模板（2026-12-29 用户确认保留）
    if cfg.get("brazil") and has_no_result:
        key = cfg.get("no_result_template", "plus_br_no_result")
        return _get_template_path(TEMPLATE_MAP[key]), key

    # BCC/通用来源 QC 失败 → 旧 *_fail 模板
    if is_default_cfg and is_qc_fail:
        key = {"Plus": "plus_fail", "Basic All": "basic_all_fail"}.get(option, "basic_fail")
        return _get_template_path(TEMPLATE_MAP[key]), key

    tpls = cfg.get("templates") or {}
    key = tpls.get(option) or DEFAULT_TEMPLATES.get(option) or "basic"
    if key == "basic" and option == "Basic" and is_twin(ctx):
        key = "basic_twin"
    return _get_template_path(TEMPLATE_MAP[key]), key


def generate_report(report, request=None):
    """生成 / 重生成 NIPT 主报告 DOCX（+ PDF）。返回输出路径或 None。"""
    sample = report.sample
    old_pdf_path = report.pdf_file_path or ""
    sample_source = (sample.sample_source or "").strip()
    test_option = (sample.test_option or "").strip()

    ctx = build_context(report)
    normalize_ctx(ctx)
    if ctx["Test_Option"] == "Plus":
        fill_plus(ctx)
    err = validate(ctx)                  # 2026-12-29：校验失败只记 warning，仍生成（用户确认）
    if err:
        logger.warning("NIPT report validate warning [%s]: %s", report.report_number, err)
    derive(ctx)

    cfg, _src = config_of(sample_source)
    is_default_cfg = cfg is None
    if cfg is None:
        cfg = SOURCE_CONFIG["BCC"]
    is_qc_fail = str(ctx.get("_qc_status", "") or "").strip() in QC_FAIL_VALUES

    template_path, tpl_key = _select_template(report, ctx, cfg, is_default_cfg, is_qc_fail)
    is_fail_tpl = tpl_key.endswith("_fail")
    logger.info("Generating report for %s: source=%s test=%s twin=%s template=%s",
                report.report_number, sample_source, test_option, is_twin(ctx), os.path.basename(template_path))

    # ── 表现层 ──
    if cfg.get("lang"):
        translate_risk(ctx, cfg["lang"])
    if cfg.get("decimal_comma"):
        apply_decimal_comma(ctx)
    if cfg.get("brazil"):
        apply_brazil(ctx)
    _apply_dates(ctx, cfg)
    if is_fail_tpl:
        # 旧 fail 模板用普通 {{T21}} 占位，不能塞 RichText（会输出 XML）
        if ctx["Test_Option"] == "Basic All":
            ctx["All_chrom_result"] = (ctx.get("All_chrom_result") or "").replace(" ", "_")
    else:
        apply_item_coloring(ctx, bool(cfg.get("brazil")))

    try:
        tpl = DocxTemplate(template_path)
        tpl.render(ctx)

        output_dir = os.path.join(settings.MEDIA_ROOT, "reports")
        os.makedirs(output_dir, exist_ok=True)
        vg = (sample.vg_id or "").strip()
        srid = (sample.send_report_id or "").strip()
        name_parts = [p for p in [vg, srid] if p]
        base_name = "_".join(name_parts) if name_parts else report.report_number
        report_file_name = f"{base_name}.docx"
        output_path = os.path.join(output_dir, report_file_name)
        tpl.save(output_path)

        report.pdf_file_path = f"reports/{report_file_name}"
        report.save(update_fields=["pdf_file_path"])

        # PDF via LibreOffice
        pdf_name = f"{base_name}.pdf"
        pdf_path = os.path.join(output_dir, pdf_name)
        try:
            import subprocess
            subprocess.run([
                "libreoffice", "--headless", "--convert-to", "pdf",
                "--outdir", output_dir, output_path
            ], timeout=60, check=False, capture_output=True)
            if os.path.exists(pdf_path):
                logger.info("PDF generated: %s", pdf_path)
            else:
                logger.warning("PDF conversion failed for %s", report_file_name)
        except Exception as e:      # noqa: BLE001
            logger.warning("PDF conversion error: %s", e)

        logger.info("Report generated: %s", output_path)
        try:
            from lims.apps.audit.utils import log_audit
            log_audit(request, "GENERATE", report,
                      changes={"pdf_file_path": {"old": old_pdf_path, "new": report.pdf_file_path}},
                      entity_type="report", entity_repr=report.report_number,
                      site_id=getattr(report, "site_id", None))
        except Exception as _e:      # 审计失败不影响出报告
            logger.warning("report generate audit failed: %s", _e)
        return output_path

    except Exception as e:      # noqa: BLE001
        logger.error("Failed to generate report %s: %s", report.report_number, e, exc_info=True)
        return None


def generate_gender_report(report, request=None):
    """生成巴西「额外报告」（Sexagem Fetal / 胎儿性别）→ (output_path|None, 原因)。"""
    ok, why = sex_report_eligibility(report)
    if not ok:
        logger.info("gender report skipped: %s (%s)", report.report_number, why)
        return None, why

    sample = report.sample
    ctx = build_context(report)
    normalize_ctx(ctx)
    ctx["Gender"] = str(ctx.get("Gender", "") or "").strip()
    match = re.search(r"\d.*", ctx.get("Accessioning_ID", "") or "")
    ctx["tubo_ID"] = (match.group() + "-F") if match else ""
    cfg = SOURCE_CONFIG.get((sample.sample_source or "").strip()) or SOURCE_CONFIG["BCC"]
    _apply_dates(ctx, cfg)

    try:
        tpl_path = _get_template_path(TEMPLATE_MAP["br_sex"])
        tpl = DocxTemplate(tpl_path)
        tpl.render(ctx)

        output_dir = os.path.join(settings.MEDIA_ROOT, "reports")
        os.makedirs(output_dir, exist_ok=True)
        vg = (sample.vg_id or "").strip()
        srid = (sample.send_report_id or "").strip()
        name_parts = [p for p in [vg, srid] if p]
        base_name = "_".join(name_parts) if name_parts else report.report_number
        file_name = f"{base_name}_SexagemFetal.docx"
        output_path = os.path.join(output_dir, file_name)
        tpl.save(output_path)

        old_rel = report.sex_report_file or ""
        rel_path = "reports/%s" % file_name
        report.sex_report_file = rel_path
        report.save(update_fields=["sex_report_file", "updated_at"])
        logger.info("Gender report generated: %s", output_path)
        try:
            from lims.apps.audit.utils import log_audit
            log_audit(request, "GENERATE", report,
                      changes={"sex_report_file": {"old": old_rel, "new": rel_path}},
                      entity_type="report", entity_repr=report.report_number,
                      site_id=getattr(report, "site_id", None))
        except Exception as _e:      # noqa: BLE001
            logger.warning("gender report audit failed: %s", _e)
        return output_path, ""
    except Exception as e:      # noqa: BLE001
        logger.error("Failed to generate gender report: %s", e, exc_info=True)
        return None, "生成失败: %s" % e
