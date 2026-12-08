import { useState, useEffect } from "react";
import dayjs from "dayjs";
import { AutoComplete,
  Card, Table, Tag, Typography, Button, Input, Select, Space, Progress, Drawer, message, Badge, Popconfirm, DatePicker, Collapse, Descriptions, Modal, Timeline, Tooltip, Image, Spin, Empty, InputNumber, Switch, Alert, Radio } from "antd";
import {
  EyeOutlined, LinkOutlined, RedoOutlined,
  CloseCircleOutlined, DeleteOutlined,
  CopyOutlined, EditOutlined } from "@ant-design/icons";
import { casesApi } from "../api";
import { REPORT_VERSION_PRESETS, fetchReportVersions } from "../utils/reportVersions";

import api from "../api/client";
import { useSourceOptions } from "../hooks/useSourceOptions";
import type { CaseDetail } from "../api/types";
import { REJECTION_REASONS, SAMPLE_STATUS_DISPLAY } from "../api/types";

/** 样本类型代码 → 中文标签（统一一份：主列表「登记 → 实际收到」对比、重做弹框共用）。
 *  改类型时只改这里即可。 */
const SAMPLE_TYPE_LABELS: Record<string, string> = {
  BLOOD: "血液", DBS: "血痕", HAIR: "毛发", SWAB: "口拭子", NAIL: "指甲",
  SEMEN: "精液", TOOTHBRUSH: "牙刷", CIGARETTE: "烟头", BOTTLE: "水瓶",
  BEARD: "胡须", FLOSS: "牙线", SEMSTAIN: "精斑", GUM: "口香糖",
};

const { Text, Title } = Typography;
const { TextArea } = Input;

// 案例管理可编辑的 Case 级字段（与后端 CASE_EDITABLE_FIELDS 保持一致）
const CASE_EDIT_FIELDS = [
  "gestational_age_weeks", "gestational_age_days", "multiple_gestation",
  "clinic_name", "clinic_contact", "sales_person",
  "applicant", "phone", "email", "report_version",
  "collection_method", "application_signed", "expected_completion",
  "registration_type", "is_urgent", "risk_warnings",
] as const;

// 2026-10-26：风险提示项（与登记页同一口径；week5 为历史键，仅展示）
const RISK_EDIT_ITEMS: [string, string][] = [
  ["transfusion", "是否接受过异体输血（一年内）"],
  ["transplant", "是否做过骨髓或器官移植（一年内）"],
  ["immunotherapy", "是否做过免疫治疗/干细胞治疗等引入外源DNA的治疗（一个月内）"],
  ["miscarriage", "是否有流产史（三个月内）"],
  ["reduction", "是否减胎"],
  ["surrogacy", "是否代孕"],
  ["ivf", "是否试管婴儿"],
  ["week5_under", "是否孕期未满5周"],
];

/** 把 DRF 的校验错误格式化成一句人话（兜底：任何字段名都能显示出来）。
 *  ⚠️ 2026-10-15 修复：原来只读 case_samples / edited_by / detail 三个键 ——
 *  凡是别的字段名报错（如 external_id、non_field_errors）都会退化成
 *  没头没尾的 "AxiosError: Request failed with status code 400"，用户完全看不出原因。 */
const FIELD_LABELS: Record<string, string> = {
  external_id: "外部编号", case_samples: "样本", edited_by: "编辑人",
  non_field_errors: "", detail: "", notes: "备注", expected_completion: "报告截止日期",
  application_signed: "申请单签字",
};
const fmtApiError = (e: any): string => {
  const d = e?.response?.data;
  if (!d) return String(e?.message || e);
  if (typeof d === "string") return d;
  const flat = (v: any): string =>
    Array.isArray(v) ? v.map(flat).join("；")
      : (v && typeof v === "object")
        ? Object.entries(v).map(([k, x]) => `${FIELD_LABELS[k] ?? k}：${flat(x)}`).join("；")
        : String(v ?? "");
  const parts = Object.entries(d).map(([k, v]) => {
    const lb = FIELD_LABELS[k] ?? k;
    return lb ? `${lb}：${flat(v)}` : flat(v);
  }).filter(Boolean);
  return parts.join(" ｜ ") || String(e?.message || e);
};

const STATUS_COLORS: Record<string, string> = {
  REGISTERED: "default", RECEIVING: "blue", RECEIVED: "blue",
  PRE_PROCESSING: "orange", EXTRACTION: "gold", LIBRARY_PREP: "purple",
  POOLING: "magenta", HYB_SEQ: "cyan", BIOINFO: "geekblue",
  REPORT_DRAFT: "lime", IN_PROCESS: "orange", COMPLETED: "green",
  REPORTED: "cyan", REJECTED: "red", HAS_FAILURE: "red", HAS_RESAMPLE: "orange",
};
const STATUS_DISPLAY: Record<string, string> = {
  REGISTERED: "已登记", RECEIVING: "接收中", RECEIVED: "已签收",
  PRE_PROCESSING: "前处理", EXTRACTION: "提取中", LIBRARY_PREP: "建库中",
  POOLING: "Pooling", HYB_SEQ: "测序中", BIOINFO: "生信中",
  REPORT_DRAFT: "报告草稿", IN_PROCESS: "处理中", COMPLETED: "已完成",
  REPORTED: "已报告", HAS_FAILURE: "有失败", HAS_RESAMPLE: "有重采", REJECTED: "已拒收",
};

const WORKFLOW_ORDER_UI = [
  "REGISTERED", "RECEIVED", "PRE_PROCESSING", "EXTRACTION",
  "LIBRARY_PREP", "POOLING", "HYB_SEQ", "BIOINFO",
  "REPORT_DRAFT", "COMPLETED",
];

/** 2026-11-21：与后端 progress_groups 同口径 —— 组内取最快、组间取最靠后；整组失败 → 有失败。
 *  列表与详情抽屉共用，保证两处显示一致。 */
const caseAgg = (r: any) => {
  const gs: any[] = r?.progress_groups || [];
  if (!gs.length) return { stage: r?.status || "REGISTERED", percent: r?.progress || 0 };
  const top = gs.reduce(
    (a: any, b: any) =>
      WORKFLOW_ORDER_UI.indexOf(b.stage) > WORKFLOW_ORDER_UI.indexOf(a.stage) ? b : a,
    gs[0],
  );
  return {
    stage: gs.some((g: any) => g.failed) ? "HAS_FAILURE" : top.stage,
    percent: Math.max(...gs.map((g: any) => g.percent || 0)),
  };
};
const aggStage = (r: any) =>
  r?.status === "HAS_RESAMPLE" || r?.status === "REJECTED" ? r.status : caseAgg(r).stage;

/** 时间统一北京时间（2026-10-16 修正）：接口返回 UTC(ISO, 带 Z)，
 *  原实现直接切字符串 → 显示 UTC，比北京时间少 8 小时；凌晨数据日期还可能差一天。
 *  改用 dayjs 按本地时区换算（与本文件 439 行现成写法一致）；非法值退回原行为。 */
const fmtDate = (v: string | null | undefined) => {
  if (!v) return "-";
  const d = dayjs(v);
  return d.isValid() ? d.format("YYYY-MM-DD") : v.slice(0, 10);
};
const fmtDT = (v: string | null | undefined) => {
  if (!v) return "-";
  const d = dayjs(v);
  return d.isValid() ? d.format("MM-DD HH:mm") : `${v.slice(5, 10)} ${v.slice(11, 16)}`;
};
const rejectionLabel = (reason: string) =>
  reason === "REJECTED" ? "拒收" : (REJECTION_REASONS[reason || ""] || reason || "");

(casesApi as any).redo = (caseId: string, data: any) => api.post(`/cases/${caseId}/redo/`, data);
(casesApi as any).sampleHistory = (caseId: string) => api.get(`/cases/${caseId}/sample_history/`);
(casesApi as any).auditLogs = (caseId: string) => api.get(`/cases/${caseId}/audit_logs/`);
(casesApi as any).editableState = (caseId: string) => api.get(`/cases/${caseId}/editable_state/`);
(casesApi as any).editCase = (caseId: string, data: any) => api.patch(`/cases/${caseId}/`, data);
(casesApi as any).notesSummary = (caseId: string) => api.get(`/cases/${caseId}/notes_summary/`);

export default function Cases() {
    const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [sourceFilter, setSourceFilter] = useState<string>("");
  // 2026-11-30：来源下拉改为动态（新登记的来源立刻可选）
  const sourceOptions = useSourceOptions();
  const [dateRange, setDateRange] = useState<[any, any] | null>(null);
  const [dateType, setDateType] = useState<string>("created");
  const [data, setData] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedCase, setSelectedCase] = useState<CaseDetail | null>(null);
  const [drawerLoading, setDrawerLoading] = useState(false);
  const [redoOpen, setRedoOpen] = useState(false);
  const [redoTarget, setRedoTarget] = useState<any>(null);
  // 2026-11-20 备用样本：启用（进入前处理待处理，原样本一律不动）
  const [backupTarget, setBackupTarget] = useState<any>(null);
  const [backupSaving, setBackupSaving] = useState(false);
  const [sampleHistory, setSampleHistory] = useState<any>({});
  const [historyOpen, setHistoryOpen] = useState<Set<string>>(new Set());
  const [caseAudit, setCaseAudit] = useState<any[] | null>(null);   // null=未加载
  const [auditLoading, setAuditLoading] = useState(false);
  // ── 案例编辑 ──
  const [editMode, setEditMode] = useState(false);
  const [editForm, setEditForm] = useState<any>({});
  const [editSamples, setEditSamples] = useState<any>({});     // { [csId]: {patient_name, collection_date, collection_notes, locked, lock_reason} }
  const [editState, setEditState] = useState<any>(null);
  const [editorModal, setEditorModal] = useState(false);
  const [caseReportVersionOpts, setCaseReportVersionOpts] = useState<string[]>(REPORT_VERSION_PRESETS);
  const [editedBy, setEditedBy] = useState("");
  const [saving, setSaving] = useState(false);
  const [stageNotes, setStageNotes] = useState<any[]>([]);      // 工序备注聚合（只读）

  const loadData = async (p: number = page) => {
    setLoading(true);
    try {
      const params: any = { page: p, page_size: pageSize };
      if (search) params.search = search;
      if (statusFilter) {
        if (statusFilter === "has_resample") params.has_resample = "true";
        else params.workflow_status = statusFilter;
      }
      if (sourceFilter) params.applicant = sourceFilter;
      if (dateRange && dateRange[0]) {
        const k1 = dateType === "received" ? "received_after" : "created_after";
        params[k1] = dayjs(dateRange[0]).format("YYYY-MM-DD");
      }
      if (dateRange && dateRange[1]) {
        const k2 = dateType === "received" ? "received_before" : "created_before";
        params[k2] = dayjs(dateRange[1]).format("YYYY-MM-DD");
      }
      const r = await casesApi.list(params);
      setData(r.data?.results || []);
      setTotal(r.data?.count || 0);
    } catch { message.error("加载失败"); }
    finally { setLoading(false); }
  };

  useEffect(() => { loadData(page); }, [search, statusFilter, sourceFilter, dateRange, dateType, page, pageSize]);

  // 报告版本候选（预设 + 库里已用过的值）
  useEffect(() => { fetchReportVersions().then(setCaseReportVersionOpts).catch(() => {}); }, []);

  const doRedo = async () => {
    if (!redoTarget) return;
    try {
      await (casesApi as any).redo(redoTarget.caseId, {
        original_case_sample_id: redoTarget.csId,
        // 2026-12-08：不再写死 target_stage —— 后端按原样本已完成步骤推导
        // （已前处理 → 提取；未前处理 → 前处理）
        sample_source: redoTarget.sampleSource,
      });
      message.success(redoTarget.targetStage === "EXTRACTION"
        ? "重做已创建，请到「提取」待处理列表查看"
        : "重做已创建，请到前处理待处理列表查看");
      setRedoOpen(false);
      if (selectedCase) { const r = await casesApi.get(selectedCase.id); setSelectedCase(r.data); }
    } catch (e: any) { message.error(e?.response?.data?.detail || "重做失败"); }
  };

  // 方式二：用其他样本做 —— 激活目标样本进入前处理待做
  const doRedoUse = async (useCsId: string) => {
    if (!redoTarget) return;
    try {
      await (casesApi as any).redo(redoTarget.caseId, {
        original_case_sample_id: redoTarget.csId,
        use_case_sample_id: useCsId,
      });
      message.success("已激活该样本，进入前处理待处理列表");
      setRedoOpen(false);
      if (selectedCase) { const r = await casesApi.get(selectedCase.id); setSelectedCase(r.data); }
    } catch (e: any) { message.error(e?.response?.data?.detail || "激活失败"); }
  };

  /** 进入编辑态：拉取可编辑状态，初始化表单 */
  const startEdit = async () => {
    if (!selectedCase) return;
    try {
      const r = await (casesApi as any).editableState(selectedCase.id);
      const st = r.data || {};
      setEditState(st);
      const fm: any = {};
      CASE_EDIT_FIELDS.forEach((f) => { fm[f] = (selectedCase as any)[f] ?? null; });
      fm.notes = (selectedCase as any).notes ?? "";
      fm.external_id = (st as any).external_id ?? "";   // 外部编号（案例级，写在样本上）
      // 2026-11-18：gender（额外信息）= 母亲样本 gender_info；报告模块该列同一字段
      fm.gender_info = (st as any).gender_info ?? "";
      setEditForm(fm);
      const sm: any = {};
      (st.samples || []).forEach((s: any) => {
        sm[s.id] = {
          patient_name: s.patient_name, collection_date: s.collection_date,
          collection_notes: s.collection_notes || "",
          locked: s.locked, lock_reason: s.lock_reason || "",
        };
      });
      setEditSamples(sm);
      setEditMode(true);
    } catch (e: any) {
      message.error("获取编辑状态失败：" + String(e?.response?.data?.detail || e));
    }
  };

  const cancelEdit = () => {
    setEditMode(false); setEditForm({}); setEditSamples({}); setEditState(null);
  };

  /** 点保存 → 弹编辑人 */
  const requestSave = () => { setEditedBy(""); setEditorModal(true); };

  const doSave = async () => {
    if (!selectedCase) return;
    if (!editedBy.trim()) { message.warning("请填写编辑人"); return; }
    setSaving(true);
    try {
      const payload: any = { edited_by: editedBy.trim() };
      CASE_EDIT_FIELDS.forEach((f) => { payload[f] = editForm[f]; });
      payload.notes = editForm.notes ?? "";
      payload.external_id = editForm.external_id ?? "";   // 外部编号
      payload.gender_info = editForm.gender_info ?? "";   // gender（额外信息 Yes/No）
      payload.case_samples = Object.keys(editSamples).map((csId) => {
        const s = editSamples[csId];
        const out: any = { id: csId, collection_notes: s.collection_notes ?? "" };
        if (!s.locked) {
          out.patient_name = s.patient_name;
          out.collection_date = s.collection_date || null;
        }
        return out;
      });
      const r = await (casesApi as any).editCase(selectedCase.id, payload);
      message.success(`已保存（${r.data?.updated ?? 0} 项变更）`);
      setEditorModal(false); setEditMode(false);
      const fresh = await casesApi.get(selectedCase.id);
      setSelectedCase(fresh.data);
      loadData();
    } catch (e: any) {
      message.error("保存失败：" + fmtApiError(e), 8);
    } finally { setSaving(false); }
  };

  /** 加载当前案例的审计日志（点展开面板时调用一次；切换案例后重置） */
  const loadCaseAudit = async (caseId: string) => {
    setAuditLoading(true);
    try {
      const r = await (casesApi as any).auditLogs(caseId);
      setCaseAudit(r.data?.results || []);
    } catch {
      setCaseAudit([]);
    } finally { setAuditLoading(false); }
  };

  const toggleHistory = async (csId: string) => {
    const next = new Set(historyOpen);
    if (next.has(csId)) { next.delete(csId); }
    else {
      next.add(csId);
      if (!sampleHistory[csId] && selectedCase) {
        try {
          const r = await (casesApi as any).sampleHistory(selectedCase.id);
          setSampleHistory((prev: any) => ({ ...prev, ...r.data }));
        } catch {}
      }
    }
    setHistoryOpen(next);
  };

  const openDetail = async (id: string) => {
    setDrawerOpen(true);
    setDrawerLoading(true);
    setCaseAudit(null);   // 切换案例 → 清空审计缓存（展开时再拉）
    setEditMode(false); setEditForm({}); setEditSamples({}); setEditState(null);   // 退出编辑态
    setStageNotes([]);
    try {
      const nr = await (casesApi as any).notesSummary(id);
      setStageNotes(nr.data?.results || []);
    } catch { setStageNotes([]); }
    try {
      const r = await casesApi.get(id);
      setSelectedCase(r.data);
    } catch { message.error("加载失败"); }
    finally { setDrawerLoading(false); }
  };

  const handleDeleteCase = async (id: string) => {
    try {
      await (casesApi as any).deleteCase(id);
      message.success("Case deleted");
      loadData();
    } catch (e: any) {
      message.error(String(e?.response?.data?.detail || "Delete failed"));
    }
  };

  const toggleUrgent = async () => {
    if (!selectedCase) return;
    const next = !selectedCase.is_urgent;
    try {
      await casesApi.update(selectedCase.id, { is_urgent: next });
      message.success(next ? "已标记加急" : "已取消加急");
      const r = await casesApi.get(selectedCase.id);
      setSelectedCase(r.data);
      loadData();
    } catch (e: any) {
      message.error(String(e?.response?.data?.detail || "操作失败"));
    }
  };

  /** 2026-11-20：启用备用样本 → 进入前处理待处理列表（原样本不删除/不作废/不改阶段） */
  const doReleaseBackup = async () => {
    if (!backupTarget) return;
    setBackupSaving(true);
    try {
      await (casesApi as any).releaseBackup(backupTarget.caseId, {
        case_sample_id: backupTarget.csId,
      });
      message.success(`备用样本 ${backupTarget.testSampleId} 已启用，已进入前处理待处理列表`);
      const r = await casesApi.get(backupTarget.caseId);
      setSelectedCase(r.data);
      setBackupTarget(null);
    } catch (e: any) {
      const d = e?.response?.data;
      message.error((Array.isArray(d) ? d[0] : d?.detail) || "启用失败");
    } finally {
      setBackupSaving(false);
    }
  };

  const doResample = async (caseId: string, csId: string) => {
    try {
      await casesApi.resample(caseId, { case_sample_id: csId });
      message.success("已创建重采样本");
      const r = await casesApi.get(caseId);
      setSelectedCase(r.data);
    } catch { message.error("重采失败"); }
  };

  /** 删除未签收样本（2026-12-02）：签收后不显示按钮，后端同样会拒绝 */
  const confirmDeleteSample = (cs: any) => {
    Modal.confirm({
      title: "删除样本",
      width: 540,
      okText: "删除",
      okButtonProps: { danger: true },
      cancelText: "取消",
      content: (
        <div style={{ fontSize: 13, lineHeight: 1.9 }}>
          确认删除 <Text code>{cs.test_sample_id || cs.sample_id}</Text>
          （{cs.patient_name || "—"}）？<br />
          只有「已登记、未签收」的样本能删；删除会写备份 + 审计，
          删后该 PT 号可能被后续登记复用。
        </div>
      ),
      onOk: async () => {
        try {
          const r = await (casesApi as any).deleteSample(selectedCase!.id, { case_sample_id: cs.id });
          message.success(r?.data?.message || "已删除");
          const fresh = await casesApi.get(selectedCase!.id);
          setSelectedCase(fresh.data);
          loadData(page);
        } catch (e: any) {
          const d = e?.response?.data;
          message.error(Array.isArray(d) ? d[0] : (d?.detail || "删除失败"));
        }
      },
    });
  };

  const copyLink = (token: string) => {
    const url = `${window.location.origin}/register/${token}`;
    navigator.clipboard.writeText(url).then(() => message.success("链接已复制"));
  };

  const generateLink = async (caseId: string) => {
    try {
      await casesApi.generateToken(caseId);
      const r = await casesApi.get(caseId);
      setSelectedCase(r.data);
      message.success("已生成注册链接");
    } catch { message.error("生成失败"); }
  };

  const columns = [
    {
      title: "Case 编号", dataIndex: "case_number", width: 170,
      render: (v: string) => <Text code>{v}</Text>,
    },
    {
      title: "PT 编号", dataIndex: "pt_number", width: 100,
      render: (v: string) => v ? <Tag color="blue">{v}</Tag> : "-",
    },
    {
      title: "母亲", dataIndex: "mother_name", width: 180, ellipsis: true,
      render: (v: string) => v
        ? <Tooltip title={v}><span style={{ cursor: "default" }}>{v}</span></Tooltip>
        : "-",
    },
    {
      title: "样本", width: 80, align: "center" as const,
      render: (_: any, r: any) => (
        <Text><Text type="success" strong>{r.received_count}</Text>/{r.sample_count}</Text>
      ),
    },
    {
      title: "外部编号", width: 140, responsive: ["md" as const], ellipsis: true,
        render: (_: any, r: any) => {
          const cs = r.case_samples?.find((s: any) => s.role === "MOTHER") || r.case_samples?.[0];
          return cs?.external_id
            ? <Tooltip title={cs.external_id}><span style={{ fontSize: 12, cursor: "default" }}>{cs.external_id}</span></Tooltip>
            : <Text type="secondary">-</Text>;
        },
      },
      { title: "来源", dataIndex: "case_source", width: 110, responsive: ["md" as const],
      render: (v: string) => v || "-",
    },
    {
      title: "销售/代理", width: 100, responsive: ["md" as const],
      render: (_: any, r: any) =>
        r.sales_person ? <Text style={{ fontSize: 12 }}>{r.sales_person}</Text> : <Text type="secondary">-</Text>,
    },
    {
      // 2026-11-21：列表状态改用后端 workflow_status —— 按「人」分组，组内取最快的样本类型，
      // 组间取最靠后的组（同一人寄了血液+血痕只用了一份时，不再被没做的那份压住）。
      // 双疑父（HA/HB）分别显示各自状态；单疑父仍是案例聚合状态。
      title: "状态", dataIndex: "workflow_status", width: 160,
      render: (_v: string, r: any) => {
        const fathers = (r.progress_groups || []).filter((g: any) => g.role === "ALLEGED_FATHER");
        if (fathers.length > 1) {
          return (
            <Space size={2} wrap>
              {fathers.map((g: any) => (
                <Tag key={g.key} color={STATUS_COLORS[g.stage] || "default"}
                     style={{ margin: 0, fontSize: 11 }}>
                  {g.label} {STATUS_DISPLAY[g.stage] || g.stage}
                </Tag>
              ))}
            </Space>
          );
        }
        const st = r.workflow_status || r.status;
        return (
          <Tag color={STATUS_COLORS[st] || "default"}>
            {STATUS_DISPLAY[st] || r.status_display || st}
          </Tag>
        );
      },
    },
    {
      title: "报告截止", dataIndex: "expected_completion", width: 90, align: "center" as const,
      render: (v: string | null) => v
        ? <Text style={{ fontSize: 12 }}>{v.slice(5)}</Text>
        : <Text type="secondary">-</Text>,
    },
    {
      title: "备注", key: "evts", width: 180,
      render: (_: any, r: any) => {
        const evts: { label: string; color: string; tip: string }[] = [];
        if (r.notes) {
          evts.push({ label: "登记备注", color: "purple", tip: r.notes });
        }
        for (const cs of r.case_samples || []) {
          const who = cs.patient_name ? `${cs.patient_name} · ` : "";
          if (cs.sample_status === "REJECTED") {
            const reason = rejectionLabel(cs.rejection_reason);
            const note = cs.rejection_note ? `: ${cs.rejection_note}` : "";
            evts.push({ label: "拒收", color: "red", tip: `${reason}${note} · ${who}${fmtDT(cs.received_at)}` });
          }
          if (cs.resample_of) {
            evts.push({ label: `重采R${cs.resample_number || ""}`, color: "orange", tip: `重采样本 · ${who}${fmtDT(cs.created_at)}` });
          }
          if (cs.redo_count) {
            evts.push({ label: `重做T${cs.redo_count}`, color: "cyan", tip: `重做样本 · ${who}${fmtDT(cs.created_at)}` });
          }
          if (cs.collection_notes) {
            evts.push({ label: "备注", color: "gold", tip: cs.collection_notes });
          }
          if (cs.receipt_note) {
            evts.push({ label: "签收备注", color: "volcano", tip: cs.receipt_note });
          }
        }
        if (!evts.length) return <Text type="secondary">-</Text>;
        return (
          <Space size={2} wrap>
            {evts.map((e, i) => (
              <Tooltip key={i} title={e.tip}>
                <Tag color={e.color} style={{ fontSize: 11, margin: 0 }}>{e.label}</Tag>
              </Tooltip>
            ))}
          </Space>
        );
      },
    },
    {
      title: "加急", dataIndex: "is_urgent", width: 60, align: "center" as const,
      render: (v: boolean) => v ? <Tag color="red">加急</Tag> : null,
    },
    {
      // 2026-11-21：双疑父时每个疑父一条进度条（母亲不单独占行）；单疑父保持一条（案例总进度 = 最靠后那一组）
      title: "进度", dataIndex: "progress", width: 150, responsive: ["lg" as const],
      render: (v: number, r: any) => {
        const fathers = (r.progress_groups || []).filter((g: any) => g.role === "ALLEGED_FATHER");
        if (fathers.length > 1) {
          return (
            <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
              {fathers.map((g: any) => (
                <div key={g.key} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span style={{ fontSize: 11, width: 20, color: "#999" }}>{g.label}</span>
                  <Progress percent={g.percent || 0} size="small" style={{ margin: 0, flex: 1 }} />
                </div>
              ))}
            </div>
          );
        }
        return <Progress percent={v || 0} size="small" />;
      },
    },
    {
      title: "签收时间", width: 100, responsive: ["lg" as const],
        render: (_: any, r: any) => {
          const cs = r.case_samples?.find((s: any) => s.received_at);
          if (cs?.received_at) return dayjs(cs.received_at).format("MM-DD HH:mm");
          return <Text type="secondary">-</Text>;
        },
      },
      { title: "创建时间", dataIndex: "created_at", width: 100, responsive: ["lg" as const],
      render: (v: string) => <Text style={{ fontSize: 12 }}>{fmtDate(v)}</Text>,
    },
    {
      title: "操作", width: 120, align: "center" as const, fixed: "right" as const,
      render: (_: any, r: any) => (
        <Space size={0}>
          <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => openDetail(r.id)} />
          <Popconfirm
            title="Delete this case?"
            description="All associated samples will also be deleted."
            onConfirm={() => handleDeleteCase(r.id)}
            okText="Delete"
            okType="danger"
            cancelText="Cancel"
          >
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div style={{ padding: 16 }}>
      <Title level={4}><EyeOutlined style={{ marginRight: 8, color: "#1677ff" }} />案例管理</Title>

      <Space style={{ marginBottom: 16 }} wrap>
        <Input.Search
          placeholder="Case / PT / 姓名 / 外部编号 / 销售 / 代理..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onSearch={(value) => { setSearch(value); setPage(1); }}
          style={{ width: 240 }}
        />
        <Select
          placeholder="全部来源"
          value={sourceFilter || undefined}
          onChange={(v) => { setSourceFilter(v || ""); setPage(1); }}
          style={{ width: 170 }}
          allowClear
          showSearch
          optionFilterProp="label"
          options={sourceOptions}
        />
        <Select
          placeholder="全部状态"
          value={statusFilter || undefined}
          onChange={(v) => { setStatusFilter(v || ""); setPage(1); }}
          style={{ width: 110 }}
          allowClear
        >
          <Select.Option value="REGISTERED">已登记</Select.Option>
          <Select.Option value="RECEIVED">已签收</Select.Option>
          <Select.Option value="PRE_PROCESSING">前处理</Select.Option>
          <Select.Option value="EXTRACTION">提取中</Select.Option>
          <Select.Option value="LIBRARY_PREP">建库中</Select.Option>
          <Select.Option value="POOLING">Pooling</Select.Option>
          <Select.Option value="HYB_SEQ">测序中</Select.Option>
          <Select.Option value="BIOINFO">生信中</Select.Option>
          <Select.Option value="REPORT_DRAFT">报告草稿</Select.Option>
          <Select.Option value="COMPLETED">已完成</Select.Option>
          <Select.Option value="REPORTED">已报告</Select.Option>
          <Select.Option value="REJECTED">已拒收</Select.Option>
          <Select.Option value="HAS_FAILURE">有失败</Select.Option>
          <Select.Option value="CANCELLED">已取消</Select.Option>
          <Select.Option value="has_resample">有重采</Select.Option>
        </Select>
        <Select
          value={dateType}
          onChange={(v) => { setDateType(v); setDateRange(null); setPage(1); }}
          style={{ width: 100 }}
          size="middle"
        >
          <Select.Option value="created">创建时间</Select.Option>
          <Select.Option value="received">签收时间</Select.Option>
        </Select>
        <DatePicker.RangePicker
          placeholder={["开始日期", "结束日期"]}
          value={dateRange as any}
          onChange={(v) => { setDateRange(v as any); setPage(1); }}
          style={{ width: 240 }}
          allowEmpty={[true, true]}
        />
      </Space>

      <Table
        columns={columns}
        dataSource={data}
        rowKey="id"
        loading={loading}
        size="small"
        scroll={{ x: 1770, y: "calc(100vh - 280px)" }}
        pagination={{
          current: page, total, pageSize,
          showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100],
          onChange: (p: number, ps?: number) => {
            if (ps && ps !== pageSize) {
              setPage(1);
              setPageSize(ps);
            } else {
              setPage(p);
            }
          },
          showTotal: (t) => `共 ${t} 个案例`,
        }}
      />

      {/* Detail Drawer */}
      <Drawer
        title={selectedCase ? (
          <Space>
            <Text strong code>{selectedCase.case_number}</Text>
            {selectedCase.pt_number && <Tag color="blue">{selectedCase.pt_number}</Tag>}
            <Tag color={STATUS_COLORS[aggStage(selectedCase)]}>
              {STATUS_DISPLAY[aggStage(selectedCase)] || aggStage(selectedCase)}
            </Tag>
            {selectedCase.is_urgent && <Tag color="red">加急</Tag>}
            <Button
              size="small"
              type={selectedCase.is_urgent ? "default" : "primary"}
              danger={selectedCase.is_urgent}
              onClick={toggleUrgent}
            >
              {selectedCase.is_urgent ? "取消加急" : "标记加急"}
            </Button>
          </Space>
        ) : "案例详情"}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        width={800}
        loading={drawerLoading}
      >
        {selectedCase && (
          <>
            {/* 与列表同口径：最靠后那一组的百分比（不再对全部样本求平均） */}
            <Progress percent={caseAgg(selectedCase).percent} style={{ marginBottom: 16 }} />

            <Collapse defaultActiveKey={["basic", "samples"]} size="small" style={{ marginBottom: 12 }}
              onChange={(keys: any) => {
                const open = Array.isArray(keys) ? keys : [keys];
                if (open.includes("audit") && caseAudit === null && selectedCase) loadCaseAudit(selectedCase.id);
              }}>
              <Collapse.Panel key="basic" header="基本信息"
                extra={!editMode ? (
                  <Button size="small" type="primary" ghost icon={<EditOutlined />}
                    onClick={(e) => { e.stopPropagation(); startEdit(); }}>编辑</Button>
                ) : (
                  <Space size={6}>
                    <Button size="small" onClick={(e) => { e.stopPropagation(); cancelEdit(); }}>取消</Button>
                    <Button size="small" type="primary" onClick={(e) => { e.stopPropagation(); requestSave(); }}>保存</Button>
                  </Space>
                )}>
                {(() => {
                  const mother = selectedCase.case_samples?.find((s: any) => s.role === "MOTHER");
                  const g = mother?.gender_info;
                  const cm: Record<string, string> = { "1": "1. 本室采集", "2": "2. 申请人送来", "3": "3. 邮寄样本" };
                  const sg: Record<string, string> = { YES: "是", NO: "否", WECHAT: "微信授权" };
                  const rt: Record<string, string> = { FIRST: "首次检测", SUPPLEMENT: "补充样本", RESAMPLE: "重采样本" };
                  const mgv = (selectedCase as any).multiple_gestation;
                  const mg = mgv === null || mgv === undefined ? "-" : mgv ? "双胎" : "单胎";
                  const show = (v: any) => (v === null || v === undefined || v === "") ? "-" : String(v);
                  const items: [string, any][] = [
                    ["母亲", (selectedCase as any).mother_name],
                    ["Panel", selectedCase.panel_name || selectedCase.panel_code],
                    ["孕周", `${selectedCase.gestational_age_weeks ?? "-"}周${selectedCase.gestational_age_days ?? ""}天`],
                    ["单双胎", mg],
                    ["gender", g ? (g === "Yes" ? "是" : g === "No" ? "否" : g) : "-"],
                    ["母亲生日", mother?.patient_dob],
                    ["末次月经", mother?.last_menstrual_period],
                    ["采集方式", cm[(selectedCase as any).collection_method] || "-"],
                    ["申请单签字", sg[(selectedCase as any).application_signed] || "-"],
                    ["快递", mother?.fedex_no],
                    ["采集地点", mother?.collection_site],
                    ["民族", mother?.ethnicity],
                    ["诊所", selectedCase.clinic_name],
                    ["销售", selectedCase.sales_person],
                    ["联系方式", selectedCase.clinic_contact],
                    ["电话", (selectedCase as any).phone],
                    ["邮箱", (selectedCase as any).email],
                    ["来源", (selectedCase as any).case_source],
                    ["申请方", (selectedCase as any).applicant],
                    ...((String(selectedCase.case_number || "").startsWith("NIPPT")
                      ? [["报告版本", (selectedCase as any).report_version || "-"]] : []) as any),
                    ["登记类型", rt[(selectedCase as any).registration_type] || "-"],
                    ["创建时间", fmtDate(selectedCase.created_at)],
                    ["报告截止", selectedCase.expected_completion || "-"],
                  ];
                  return (
                    <>
                    <Descriptions bordered size="small" column={2}>
                      {items.map(([k, v]) => (
                        <Descriptions.Item key={k} label={k} span={1}>{show(v)}</Descriptions.Item>
                      ))}
                      <Descriptions.Item label="备注" span={2}>{show((selectedCase as any).notes)}</Descriptions.Item>

                      {/* 2026-10-26：登记时的「风险提示」搬进基本信息；勾选「是」的项标红 */}
                      <Descriptions.Item label="风险提示" span={2}>
                        {(() => {
                          const RISK: [string, string][] = [
                            ["transfusion", "异体输血(1年内)"],
                            ["transplant", "骨髓/器官移植(1年内)"],
                            ["immunotherapy", "免疫/干细胞治疗(1月内)"],
                            ["miscarriage", "流产史(3月内)"],
                            ["reduction", "减胎"],
                            ["surrogacy", "代孕"],
                            ["ivf", "试管婴儿"],
                            ["week5_under", "孕期未满5周"],
                          ];
                          const rw: string[] = ((selectedCase as any).risk_warnings || []) as string[];
                          const yes = RISK.filter(([k]) => rw.includes(k));
                          const legacy = rw.filter(k => k === "week5");
                          if (!yes.length && !legacy.length) return <Text type="secondary">无</Text>;
                          return (
                            <Space size={4} wrap>
                              {yes.map(([k, l]) => (
                                <Tag key={k} color="red" style={{ fontWeight: 700, marginInlineEnd: 0 }}>{l}</Tag>
                              ))}
                              {legacy.length > 0 && (
                                <Tag color="default" style={{ color: "#8c8c8c", marginInlineEnd: 0 }}>孕期已满5周（旧记录）</Tag>
                              )}
                            </Space>
                          );
                        })()}
                      </Descriptions.Item>
                    </Descriptions>

                    {editMode && (
                      <div style={{ marginTop: 12, padding: 10, background: "#f6ffed", border: "1px solid #b7eb8f", borderRadius: 4 }}>
                        <Text strong style={{ fontSize: 13 }}>✏️ 可编辑字段</Text>
                        <div style={{ marginTop: 8 }}>
                          <Descriptions bordered size="small" column={2}>
                            <Descriptions.Item label="外部编号" span={2}>
                              <Space size={6}>
                                <Input size="small" style={{ width: 240 }} placeholder="客户/机构给的外部编号"
                                  value={editForm.external_id ?? ""}
                                  disabled={!!(editState as any)?.external_id_locked}
                                  onChange={(e) => setEditForm({ ...editForm, external_id: e.target.value })} />
                                {(editState as any)?.external_id_locked
                                  ? <Tooltip title={(editState as any)?.external_id_lock_reason}>
                                      <Tag color="orange" style={{ fontSize: 11 }}>已锁定</Tag>
                                    </Tooltip>
                                  : <Text type="secondary" style={{ fontSize: 11 }}>
                                      写入样本 {(editState as any)?.external_id_target || "-"}
                                    </Text>}
                              </Space>
                            </Descriptions.Item>
                            <Descriptions.Item label="gender（额外信息）" span={2}>
                              <Space size={10} wrap>
                                <Radio.Group size="small" value={editForm.gender_info ?? ""}
                                  disabled={!(editState as any)?.gender_editable}
                                  onChange={(e: any) => setEditForm({ ...editForm, gender_info: e.target.value })}>
                                  <Radio value="Yes">是</Radio>
                                  <Radio value="No">否</Radio>
                                  <Radio value="">未填</Radio>
                                </Radio.Group>
                                <Text type="secondary" style={{ fontSize: 11 }}>
                                  {(editState as any)?.gender_editable
                                    ? `写入母亲样本 ${(editState as any)?.gender_target}；报告模块「额外信息」列同一字段，选「是」才会出性别报告`
                                    : "该案例没有母亲样本，额外信息不可改"}
                                </Text>
                              </Space>
                            </Descriptions.Item>
                            <Descriptions.Item label="孕周(周)">
                              <InputNumber size="small" min={0} max={45} style={{ width: "100%" }}
                                value={editForm.gestational_age_weeks}
                                onChange={(v) => setEditForm({ ...editForm, gestational_age_weeks: v })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="孕周(天)">
                              <InputNumber size="small" min={0} max={6} style={{ width: "100%" }}
                                value={editForm.gestational_age_days}
                                onChange={(v) => setEditForm({ ...editForm, gestational_age_days: v })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="单双胎">
                              <Select size="small" allowClear style={{ width: "100%" }} placeholder="未填"
                                value={editForm.multiple_gestation === null || editForm.multiple_gestation === undefined ? undefined : (editForm.multiple_gestation ? "true" : "false")}
                                onChange={(v) => setEditForm({ ...editForm, multiple_gestation: v === undefined ? null : v === "true" })}
                                options={[{ value: "false", label: "单胎" }, { value: "true", label: "双胎" }]} />
                            </Descriptions.Item>
                            <Descriptions.Item label="风险提示" span={2}>
                              <Space direction="vertical" size={4} style={{ width: "100%" }}>
                                {RISK_EDIT_ITEMS.map(([k, l]) => {
                                  const cur: string[] = Array.isArray(editForm.risk_warnings) ? editForm.risk_warnings : [];
                                  return (
                                    <div key={k} style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                      <Text style={{ flex: 1, fontSize: 12 }}>{l}</Text>
                                      <Radio.Group size="small" value={cur.includes(k)}
                                        onChange={(e: any) => {
                                          const set = new Set(cur);
                                          if (e.target.value) set.add(k); else set.delete(k);
                                          setEditForm({ ...editForm, risk_warnings: Array.from(set) });
                                        }}>
                                        <Radio value={true}>是</Radio>
                                        <Radio value={false}>否</Radio>
                                      </Radio.Group>
                                    </div>
                                  );
                                })}
                                {Array.isArray(editForm.risk_warnings) && editForm.risk_warnings.includes("week5") && (
                                  <Text type="secondary" style={{ fontSize: 11 }}>
                                    历史记录：孕期已满5周（旧口径，不支持修改）
                                  </Text>
                                )}
                              </Space>
                            </Descriptions.Item>
                            <Descriptions.Item label="采集方式">
                              <Select size="small" allowClear style={{ width: "100%" }}
                                value={editForm.collection_method || undefined}
                                onChange={(v) => setEditForm({ ...editForm, collection_method: v || "" })}
                                options={[{ value: "1", label: "1. 本室采集" }, { value: "2", label: "2. 申请人送来" }, { value: "3", label: "3. 邮寄样本" }]} />
                            </Descriptions.Item>
                            <Descriptions.Item label="申请单签字">
                              <Select size="small" allowClear style={{ width: "100%" }}
                                value={editForm.application_signed || undefined}
                                onChange={(v) => setEditForm({ ...editForm, application_signed: v || "" })}
                                options={[{ value: "YES", label: "是" }, { value: "NO", label: "否" }, { value: "WECHAT", label: "微信授权" }]} />
                            </Descriptions.Item>
                            <Descriptions.Item label="登记类型">
                              <Select size="small" style={{ width: "100%" }}
                                value={editForm.registration_type || "FIRST"}
                                onChange={(v) => setEditForm({ ...editForm, registration_type: v })}
                                options={[{ value: "FIRST", label: "首次检测" }, { value: "SUPPLEMENT", label: "补充样本" }, { value: "RESAMPLE", label: "重采样本" }]} />
                            </Descriptions.Item>
                            <Descriptions.Item label="诊所">
                              <Input size="small" value={editForm.clinic_name ?? ""}
                                onChange={(e) => setEditForm({ ...editForm, clinic_name: e.target.value })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="联系方式">
                              <Input size="small" value={editForm.clinic_contact ?? ""}
                                onChange={(e) => setEditForm({ ...editForm, clinic_contact: e.target.value })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="销售">
                              <Input size="small" value={editForm.sales_person ?? ""}
                                onChange={(e) => setEditForm({ ...editForm, sales_person: e.target.value })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="申请方">
                              <Input size="small" value={editForm.applicant ?? ""}
                                onChange={(e) => setEditForm({ ...editForm, applicant: e.target.value })} />
                            </Descriptions.Item>
                            {String(selectedCase.case_number || "").startsWith("NIPPT") && (
                              <Descriptions.Item label="报告版本">
                                <AutoComplete size="small" style={{ width: "100%" }}
                                  value={editForm.report_version ?? ""}
                                  onChange={(v: string) => setEditForm({ ...editForm, report_version: v })}
                                  options={caseReportVersionOpts.map((v: string) => ({ value: v }))}
                                  filterOption={(input, option) =>
                                    String((option as any)?.value ?? "").toLowerCase().includes(String(input).toLowerCase())}
                                  allowClear />
                              </Descriptions.Item>
                            )}
                            <Descriptions.Item label="电话">
                              <Input size="small" value={editForm.phone ?? ""}
                                onChange={(e) => setEditForm({ ...editForm, phone: e.target.value })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="邮箱">
                              <Input size="small" value={editForm.email ?? ""}
                                onChange={(e) => setEditForm({ ...editForm, email: e.target.value })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="报告截止">
                              <DatePicker size="small" style={{ width: "100%" }}
                                value={editForm.expected_completion ? dayjs(editForm.expected_completion) : null}
                                onChange={(d) => setEditForm({ ...editForm, expected_completion: d ? d.format("YYYY-MM-DD") : null })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="加急">
                              <Switch size="small" checked={!!editForm.is_urgent}
                                onChange={(v) => setEditForm({ ...editForm, is_urgent: v })} />
                            </Descriptions.Item>
                            <Descriptions.Item label="案例备注" span={2}>
                              <TextArea rows={2} value={editForm.notes ?? ""}
                                onChange={(e: any) => setEditForm({ ...editForm, notes: e.target.value })}
                                placeholder="案例级备注（任何状态都可修改）" />
                            </Descriptions.Item>
                          </Descriptions>
                        </div>

                        <div style={{ marginTop: 10 }}>
                          <Text strong style={{ fontSize: 13 }}>👥 样本姓名 / 采集日期 / 备注</Text>
                          <div style={{ marginTop: 6 }}>
                            {(editState?.samples || []).map((s: any) => {
                              const cur = editSamples[s.id] || {};
                              const lockTxt = s.locked ? `已锁定：${s.lock_reason}` : "";
                              return (
                                <div key={s.id} style={{ marginBottom: 6, padding: 6, background: s.locked ? "#fff1f0" : "#fff", border: "1px solid " + (s.locked ? "#ffa39e" : "#d9d9d9"), borderRadius: 4 }}>
                                  <Space size={6} wrap style={{ fontSize: 12 }}>
                                    <Text strong style={{ fontSize: 12 }}>{s.role === "MOTHER" ? "👩" : "👨"} {s.sample_id}</Text>
                                    <Tooltip title={lockTxt}>
                                      <Input size="small" style={{ width: 190 }} placeholder="姓名"
                                        disabled={s.locked}
                                        value={cur.patient_name ?? ""}
                                        onChange={(e) => setEditSamples({ ...editSamples, [s.id]: { ...cur, patient_name: e.target.value } })} />
                                    </Tooltip>
                                    <Tooltip title={lockTxt}>
                                      <DatePicker size="small" placeholder="采集日期" disabled={s.locked}
                                        value={cur.collection_date ? dayjs(cur.collection_date) : null}
                                        onChange={(d) => setEditSamples({ ...editSamples, [s.id]: { ...cur, collection_date: d ? d.format("YYYY-MM-DD") : null } })} />
                                    </Tooltip>
                                    <Input size="small" style={{ width: 200 }} placeholder="备注（始终可改）"
                                      value={cur.collection_notes ?? ""}
                                      onChange={(e) => setEditSamples({ ...editSamples, [s.id]: { ...cur, collection_notes: e.target.value } })} />
                                    {s.locked && <Tag color="red" style={{ fontSize: 11 }}>🔒 {s.lock_reason}</Tag>}
                                  </Space>
                                </div>
                              );
                            })}
                          </div>
                        </div>

                        <Alert type="warning" showIcon style={{ marginTop: 10, fontSize: 12 }}
                          message="改名提示：案例编号 / PT编号 / 检测编号不会变化；但国内导入的查重按「孕妇名+疑父名」，改名后再次导入可能无法识别为重复。" />
                      </div>
                    )}
                    <div style={{ marginTop: 8, padding: 8, background: "#f0f5ff", border: "1px solid #adc6ff", borderRadius: 4 }}>
                      <Text strong style={{ fontSize: 12 }}>📝 工序备注（自动汇总，共 {stageNotes.length} 条）</Text>
                      {stageNotes.length === 0 ? (
                        <div style={{ color: "#888", fontSize: 11, marginTop: 4 }}>
                          各工序填写的备注会自动汇总到这里（实时读取，无需回填）
                        </div>
                      ) : (
                        <div style={{ marginTop: 4 }}>
                          {stageNotes.map((n: any, i: number) => (
                            <div key={i} style={{ fontSize: 11, lineHeight: "19px" }}>
                              <Tag color="blue" style={{ fontSize: 10, marginRight: 4 }}>{n.stage}</Tag>
                              <Text type="secondary" style={{ fontSize: 11 }}>{n.time}</Text>
                              {n.operator ? <Text style={{ fontSize: 11 }}> · {n.operator}</Text> : null}
                              <Text style={{ fontSize: 11, marginLeft: 6 }}>{n.note}</Text>
                              <Text type="secondary" style={{ fontSize: 10, marginLeft: 6 }}>({n.sample_ids})</Text>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    {((selectedCase as any).plasma_tube_logs || []).length > 0 && (
                      <div style={{ marginTop: 8, padding: 8, background: "#fff7e6", border: "1px solid #ffd591", borderRadius: 4, fontSize: 12 }}>
                        <Text strong>🩸 孕妇血浆管数：{(selectedCase as any).plasma_tube_logs.slice(-1)[0]?.after ?? "-"} 管</Text>
                        <div style={{ marginTop: 4, color: "#888", fontSize: 11, lineHeight: "18px" }}>
                          {(selectedCase as any).plasma_tube_logs.map((l: any, i: number) => (
                            <div key={i}>
                              {l.time} {l.reason}：{l.before} → {l.after} 管
                              {l.batch_number ? `（${l.batch_number}）` : ""}
                              {l.operator ? ` · ${l.operator}` : ""}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                    </>
                  );
                })()}
              </Collapse.Panel>
              <Collapse.Panel key="samples" header={`样本列表 (${selectedCase.case_samples?.length || 0})`}>

            <div style={{ marginBottom: 12 }}>
              {selectedCase.registration_token ? (
                <Button size="small" icon={<CopyOutlined />} onClick={() => copyLink(selectedCase.registration_token!)}>
                  复制注册链接
                </Button>
              ) : (
                <Button size="small" icon={<LinkOutlined />} onClick={() => generateLink(selectedCase.id)}>
                  生成注册链接
                </Button>
              )}
            </div>

            {selectedCase.case_samples.map((cs: any) => (
              <Card key={cs.id} size="small" style={{ marginBottom: 8 }}
                bodyStyle={{
                  background: cs.sample_status === "REJECTED" ? "#fff2f0" : "#fafafa",
                  borderLeft: `3px solid ${cs.workflow_stage === "REJECTED" ? "#ff4d4f" : "#d9d9d9"}`,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                  <Space>
                    <Text code style={{ color: "#1677ff" }}>{cs.test_sample_id || cs.sample_id}</Text>
                    <Tag color={cs.role === "MOTHER" ? "pink" : "blue"}>{cs.role === "MOTHER" ? "母亲" : "疑父"}</Tag>
                    {(() => {
                      const st = cs.workflow_stage;
                      if (!st || st === "REGISTERED") return null;
                      const mp: Record<string, [string, string]> = {
                        RECEIVED: ["签收", "blue"], REJECTED: ["拒收", "red"],
                        PRE_PROCESSING: ["前处理", "orange"], EXTRACTION: ["提取", "gold"],
                        LIBRARY_PREP: ["建库", "purple"], POOLING: ["Pooling", "magenta"],
                        HYB_SEQ: ["测序", "cyan"], BIOINFO: ["生信", "geekblue"],
                        REPORT_DRAFT: ["报告", "lime"], COMPLETED: ["完成", "green"],
                      };
                      // 失败阶段显示「模块 FAIL」（用户 2026-10-13）
                      const _isFail = st.endsWith("_FAILED");
                      const _baseSt = _isFail ? st.replace(/_FAILED$/, "") : st;
                      const [l, c] = _isFail
                        ? [`${(mp[_baseSt] || [_baseSt])[0]} FAIL`, "red"]
                        : (mp[st] || [st, "default"]);
                      return <Tag color={c} style={{fontSize:11}}>{l}</Tag>;
                    })()}
                    {cs.resample_of && <Badge count={`R${cs.resample_number}`} color="orange" />}
                    {cs.redo_count && <Badge count={`T${cs.redo_count}`} color="cyan" />}
                    {(cs.workflow_stage || "").endsWith("_FAILED") && (
                      <Space size={4}>
                        <Button size="small" danger onClick={() => {
                          setRedoTarget({
                            caseId: selectedCase!.id, csId: cs.id,
                            testSampleId: cs.test_sample_id || cs.sample_id,
                            patientName: cs.patient_name,
                            role: cs.role,
                            failedStage: cs.workflow_stage,
                            // 已过前处理（阶段不在 登记/签收/前处理）→ 重做从提取开始
                            targetStage: ["", "REGISTERED", "RECEIVED", "PRE_PROCESSING"]
                              .includes(cs.workflow_stage || "") ? "PRE_PROCESSING" : "EXTRACTION",
                            sampleSource: cs.sample_source === "DBS" ? "DBS" : (cs.sample_source || "BLOOD")
                          });
                          setRedoOpen(true);
                        }}>重做</Button>
                        <Button size="small" danger onClick={() => doResample(selectedCase!.id, cs.id)}>重采</Button>
                      </Space>
                    )}
                    {cs.is_backup && (
                      <Tag color={cs.backup_released ? "green" : "orange"} style={{fontSize:11}}>
                        {cs.backup_released ? "备用·已启用" : "🅿️ 备用·未启用"}
                      </Tag>
                    )}
                    {cs.is_backup && !cs.backup_released && cs.sample_status === "RECEIVED" && (
                      <Button size="small" type="primary" ghost onClick={() => setBackupTarget({
                        caseId: selectedCase!.id, csId: cs.id,
                        testSampleId: cs.test_sample_id || cs.sample_id,
                        patientName: cs.patient_name,
                      })}>启用备用</Button>
                    )}
                    {cs.plasma_tubes != null && (
                      <Tag color="red" style={{fontSize:11}}>🩸 血浆 {cs.plasma_tubes} 管</Tag>
                    )}
                  </Space>
                  {String(selectedCase.case_number || "").startsWith("NIPPT") && (
                    <div style={{ fontSize: 11, color: "#595959", marginBottom: 4 }}>
                      <Space size={14}>
                        <span>证件号：
                          <Text code style={{ fontSize: 11 }}>{cs.id_card || "—"}</Text>
                        </span>
                        <span>管号：
                          <Text code style={{ fontSize: 11 }}>{cs.tube_no || "—"}</Text>
                        </span>
                      </Space>
                    </div>
                  )}
                  <Tag color={STATUS_COLORS[cs.sample_status]}>
                    {SAMPLE_STATUS_DISPLAY[cs.sample_status] || cs.sample_status}
                  </Tag>
                </div>

                <div style={{ display: "flex", gap: 2, marginBottom: 4 }}>
                  {[..."REGISTERED,RECEIVED,PRE_PROCESSING,EXTRACTION,LIBRARY_PREP,POOLING,HYB_SEQ,BIOINFO,REPORT_DRAFT,COMPLETED".split(",")].map((s: string, i: number) => {
                    const workflowOrder = "REGISTERED,RECEIVED,PRE_PROCESSING,EXTRACTION,LIBRARY_PREP,POOLING,HYB_SEQ,BIOINFO,REPORT_DRAFT,COMPLETED".split(",");
                    const _stRaw = cs.workflow_stage || "REGISTERED";
                    const _stFailed = _stRaw.endsWith("_FAILED");
                    // ⚠️ 失败阶段不在 workflowOrder 里，直接 indexOf 会得 -1 → 整条进度条变灰
                    const idx = workflowOrder.indexOf(_stFailed ? _stRaw.replace(/_FAILED$/, "") : _stRaw);
                    const isActive = i <= idx;
                    const _failSeg = _stFailed && i === idx;
                    const colorMap: Record<string, string> = {
                      REGISTERED: "#d9d9d9", RECEIVED: "#1677ff", PRE_PROCESSING: "#faad14",
                      EXTRACTION: "#faad14", LIBRARY_PREP: "#722ed1", POOLING: "#722ed1",
                      HYB_SEQ: "#2f54eb", BIOINFO: "#2f54eb", REPORT_DRAFT: "#52c41a",
                      COMPLETED: "#52c41a",
                    };
                    return (
                      <div key={s} style={{
                        flex: 1, height: 6, borderRadius: 3,
                        background: cs.sample_status === "REJECTED" ? "#ff4d4f"
                          : _failSeg ? "#ff4d4f"
                          : isActive ? colorMap[s] : "#f0f0f0",
                      }} title={SAMPLE_STATUS_DISPLAY[s]} />
                    );
                  })}
                </div>

                <Space size={8}>
                  <Tooltip title={cs.patient_name || cs.sample_id}>
                    <Text style={{
                      fontSize: 12, display: "inline-block", maxWidth: 240,
                      overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                      verticalAlign: "bottom",
                    }}>{cs.patient_name || cs.sample_id}</Text>
                  </Tooltip>
                  {(() => {
                    // 登记样本类型 vs 签收「实际收到」：不一致时显示 "登记 → 实际"，hover 看完整
                    const regLabel = cs.source_display || SAMPLE_TYPE_LABELS[cs.sample_source] || cs.sample_source || "";
                    const actCode = cs.actual_sample_type || "";
                    const actLabel = actCode ? (SAMPLE_TYPE_LABELS[actCode] || actCode) : "";
                    const changed = !!actLabel && actCode !== cs.sample_source;
                    if (!changed) {
                      return <Text type="secondary" style={{ fontSize: 11 }}>{regLabel}</Text>;
                    }
                    return (
                      <Tooltip title={`登记: ${regLabel} / 实际收到: ${actLabel}`}>
                        <Text type="secondary" style={{ fontSize: 11, cursor: "help" }}>
                          {regLabel} <span style={{ color: "#fa8c16", fontWeight: 600 }}>→</span> {actLabel}
                        </Text>
                      </Tooltip>
                    );
                  })()}
                  {cs.received_at && <Text type="secondary" style={{ fontSize: 11 }}>接收: {fmtDate(cs.received_at)}</Text>}
                  {cs.collection_notes && <Tag color="orange" style={{ fontSize: 11, margin: 0 }}>备注: {cs.collection_notes}</Tag>}
                  {cs.report_exempt && (
                    <Tooltip title={`不出报告：${cs.report_exempt_reason || "（未填原因）"}（报告模块标记，审计历史可查）`}>
                      <Tag color="default" style={{ fontSize: 11, margin: 0 }}>🚫 不出报告</Tag>
                    </Tooltip>
                  )}
                  <Button size="small" type="link" onClick={() => toggleHistory(cs.id)}>
                    {historyOpen.has(cs.id) ? "收起历史" : "实验历史"}
                  </Button>
                  {cs.sample_status === "REGISTERED"
                    && (!cs.workflow_stage || cs.workflow_stage === "REGISTERED") && (
                    <Button size="small" type="link" danger icon={<DeleteOutlined />}
                      onClick={() => confirmDeleteSample(cs)}>删除</Button>
                  )}
                </Space>
                {historyOpen.has(cs.id) && sampleHistory[cs.id] && (
                  <Timeline style={{ marginTop: 8 }} items={
                    sampleHistory[cs.id].stages.map((s: any) => {
                      if (s.stage === "RECEIVED") {
                        return {
                          color: s.condition === "OK" ? "green" : "red",
                          children: <div style={{ fontSize: 12 }}>
                            <Space size={4}>
                              {s.pt_number && <Tag color="blue" style={{ fontSize: 11 }}>{s.pt_number}</Tag>}
                              <Text strong>签收</Text>
                              <Tag color={s.condition === "OK" ? "green" : "red"} style={{ fontSize: 11 }}>
                                {s.condition === "OK" ? "通过" : s.condition}
                              </Tag>
                            </Space>
                            <br />
                            <Text type="secondary">时间: {s.timestamp?.slice(0, 19)}</Text>
                            {s.received_by && <Text type="secondary"> | 签收人: {s.received_by}</Text>}
                            {s.receipt_location && <Text type="secondary"> | 签收地: {s.receipt_location}</Text>}
                            {s.receipt_note && <><br /><Text type="secondary">签收备注: {s.receipt_note}</Text></>}
                            {s.receipt_photo_url && (
                              <div style={{ marginTop: 4 }}>
                                <Image
                                  src={s.receipt_photo_url}
                                  alt="签收照片"
                                  width={120}
                                  height={80}
                                  style={{ borderRadius: 4, objectFit: "cover" }}
                                  preview={{ maskClosable: true }}
                                />
                              </div>
                            )}
                          </div>
                        };
                      }
                      return {
                        color: s.action === "COMPLETE" ? "green" : s.action === "FAIL" ? "red" : "blue",
                        children: <div style={{ fontSize: 12 }}>
                          <Space size={4}>
                            <Text strong>{s.stage}</Text>
                            <Text>— {s.action}</Text>
                            {s.batch_number && <Text type="secondary"> ({s.batch_number})</Text>}
                            {s.repeat_count > 1 && (
                              <Tooltip title={`同一批次重复进入 ${s.repeat_count} 次，首次 ${(s.first_timestamp || "").slice(0, 19)}，末次 ${(s.timestamp || "").slice(0, 19)}`}>
                                <Tag color="purple" style={{ fontSize: 11, margin: 0 }}>×{s.repeat_count}</Tag>
                              </Tooltip>
                            )}
                            {s.batch_deleted && (
                              <Tooltip title="该批次已被删除，因此无法取到实验人/审核人等批次信息（操作历史仍保留）">
                                <Tag color="orange" style={{ fontSize: 11, margin: 0 }}>批次已删除</Tag>
                              </Tooltip>
                            )}
                            {s.qc_status ? (
                              <Tag color={s.qc_status === "PASS" ? "green" : s.qc_status === "FAIL" ? "red" : "default"} style={{ fontSize: 11, margin: 0 }}>
                                质控:{s.qc_status === "PASS" ? "通过" : s.qc_status === "FAIL" ? "失败" : s.qc_status}
                              </Tag>
                            ) : (
                              <Text type="secondary" style={{ fontSize: 11 }}>质控: -</Text>
                            )}
                          </Space>
                          <br /><Text type="secondary" style={{ fontSize: 11 }}>
                            {s.timestamp?.slice(0, 19)}
                            {s.repeat_count > 1 && s.first_timestamp && ` （首次 ${s.first_timestamp.slice(0, 19)}）`}
                          </Text>
                          <br />{s.batch_deleted && !s.operator && !s.reviewer ? (
                            <Text type="secondary" style={{ fontSize: 11 }}>实验人/审核人: 批次已删除，无记录</Text>
                          ) : (
                            <Text type="secondary" style={{ fontSize: 11 }}>实验人: {s.operator || "-"} | 审核人: {s.reviewer || "-"}</Text>
                          )}
                          <br /><Text type="secondary" style={{ fontSize: 11 }}>备注: {s.qc_note || "-"}</Text>
                          {Array.isArray(s.photos) && s.photos.length > 0 && (
                            <div style={{ marginTop: 4, display: "flex", gap: 4, flexWrap: "wrap" }}>
                              {s.photos.map((url: string, i: number) => (
                                <Image key={i} src={url} alt={`实验照片${i + 1}`}
                                  width={120} height={80}
                                  style={{ borderRadius: 4, border: "1px solid #eee", objectFit: "cover" }}
                                  preview={{ maskClosable: true }} />
                              ))}
                            </div>
                          )}
                        </div>
                      };
                    })
                  } />
                )}

                {cs.sample_status === "REJECTED" && (
                  <div style={{ marginTop: 6, padding: "4px 8px", background: "#fff2f0", borderRadius: 4, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <Text type="danger" style={{ fontSize: 11 }}>
                      <CloseCircleOutlined /> {REJECTION_REASONS[cs.rejection_reason || ""] || cs.rejection_reason}
                      {cs.rejection_note && `: ${cs.rejection_note}`}
                    </Text>
                    <Button size="small" danger onClick={() => doResample(selectedCase.id, cs.id)}>
                      <RedoOutlined /> 重采
                    </Button>
                  </div>
                )}
              </Card>
            ))}
              </Collapse.Panel>

              <Collapse.Panel key="audit" header={`修改/审计历史${caseAudit ? ` (${caseAudit.length})` : ""}`}>
                {auditLoading ? (
                  <div style={{ textAlign: "center", padding: 16 }}><Spin size="small" /></div>
                ) : !caseAudit ? (
                  <Text type="secondary" style={{ fontSize: 12 }}>展开后自动加载…</Text>
                ) : caseAudit.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无审计记录" />
                ) : (
                  <Timeline
                    items={caseAudit.map((a: any) => ({
                      color: a.action === "CREATE" ? "blue"
                        : a.action === "RECEIVE" ? "green"
                        : a.action === "REJECT" ? "red" : "gray",
                      children: (
                        <div style={{ fontSize: 12 }}>
                          <Space size={6} wrap>
                            <Tag color={a.action === "REJECT" ? "red" : a.action === "RECEIVE" ? "green" : "blue"}
                              style={{ fontSize: 11, margin: 0 }}>{a.action_display}</Tag>
                            <Text type="secondary">{dayjs(a.timestamp).format("MM-DD HH:mm:ss")}</Text>
                            <Text>操作人: {a.user || "系统"}</Text>
                          </Space>
                          {a.entity_repr && (
                            <div style={{ color: "#888", fontSize: 11, marginTop: 2 }}>对象: {a.entity_repr}</div>
                          )}
                          {(a.changes || []).length > 0 && (
                            <div style={{ marginTop: 4 }}>
                              {a.changes.map((ch: any, i: number) => (
                                <div key={i} style={{ color: "#555", fontSize: 11, lineHeight: "18px" }}>
                                  <Text code style={{ fontSize: 11 }}>{ch.field}</Text>
                                  {" "}
                                  <Text type="secondary" style={{ fontSize: 11 }}>
                                    {ch.old === "" ? "(空)" : ch.old}
                                  </Text>
                                  {" → "}
                                  <Text strong style={{ fontSize: 11 }}>{ch.new === "" ? "(空)" : ch.new}</Text>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      ),
                    }))}
                  />
                )}
              </Collapse.Panel>
            </Collapse>
          </>
        )}
        <Modal
          title="请输入编辑人"
          open={editorModal}
          onCancel={() => setEditorModal(false)}
          onOk={doSave}
          confirmLoading={saving}
          okText="确定"
          cancelText="取消"
          destroyOnClose
        >
          <div style={{ marginBottom: 8, color: "#888", fontSize: 12 }}>
            审核留痕用：本次修改将记录「编辑人 + 登录账号 + 时间 + 逐字段新旧值」
          </div>
          <Input placeholder="编辑人姓名（必填）" value={editedBy}
            onChange={(e) => setEditedBy(e.target.value)}
            onPressEnter={doSave} autoFocus />
        </Modal>
      </Drawer>

      {/* 启用备用样本（2026-11-20） */}
      <Modal
        title="启用备用样本"
        open={!!backupTarget}
        onCancel={() => setBackupTarget(null)}
        onOk={doReleaseBackup}
        confirmLoading={backupSaving}
        okText="确认启用"
        cancelText="取消"
        destroyOnClose
      >
        {backupTarget && (
          <div style={{ fontSize: 13, lineHeight: 1.9 }}>
            <div style={{ marginBottom: 8 }}>
              备用样本：<Text code>{backupTarget.testSampleId}</Text>
              （{backupTarget.patientName}）
            </div>
            <ul style={{ paddingLeft: 18, marginBottom: 8 }}>
              <li>启用后进入 <b>前处理 → 新建批次</b> 的待处理列表</li>
              <li>原样本 <b>一律不动</b>（不删除、不作废、阶段不变），原样本可继续做/重做复核</li>
              <li>同一人同一时刻只允许启用一份备用</li>
            </ul>
            <div style={{ background: "#fffbe6", border: "1px solid #ffe58f", borderRadius: 4,
                          padding: "6px 10px", fontSize: 12, color: "#874d00" }}>
              请确认原样本确实需要这条备用（原样本正常出结果时本不必启用）。
            </div>
          </div>
        )}
      </Modal>

      {/* Redo Modal */}
      <Modal title="重做样本" open={redoOpen} onCancel={() => setRedoOpen(false)} onOk={doRedo} okText="确认重做" width={560}>
        {redoTarget && (() => {
          const siblings = (selectedCase?.case_samples || []).filter((c: any) =>
            c.id !== redoTarget.csId &&
            c.role === redoTarget.role &&
            c.patient_name === redoTarget.patientName &&
            c.sample_status !== "REJECTED" &&
            c.workflow_stage !== "COMPLETED"
          );
          // 2026-12-08：预览与后端一致 —— 案例内第一个未被占用的 _Tn（不是只看本条链）
          const _ptBase = (redoTarget.testSampleId || "").replace(/(_R\d+|_T\d+)$/, "");
          const _ptUsed = new Set(
            ((selectedCase?.case_samples || []) as any[]).map((c) => c.test_sample_id).filter(Boolean) as string[]
          );
          let _ptN = 1;
          while (_ptUsed.has(`${_ptBase}_T${_ptN}`)) _ptN += 1;
          const ptPreview = `${_ptBase}_T${_ptN}`;

          const stageLabels: Record<string, string> = {
            REGISTERED: "已登记", RECEIVED: "已签收", PRE_PROCESSING: "前处理",
            EXTRACTION: "提取", LIBRARY_PREP: "建库", POOLING: "Pooling",
            HYB_SEQ: "测序", BIOINFO: "生信", PRE_PROCESSED: "已前处理",
          };
          return (
            <>
              <p>原样本: <Text code>{redoTarget.testSampleId}</Text> ({redoTarget.patientName})</p>
              <p>失败环节: <Tag color="red">{redoTarget.failedStage}</Tag></p>
              <p>重做目标:{" "}
                {redoTarget.targetStage === "EXTRACTION" ? (
                  <>
                    <Tag color="geekblue">提取（提 DNA）</Tag>
                    <Text type="secondary">（原样本已过前处理，直接进入提取待处理列表）</Text>
                  </>
                ) : (
                  <>
                    <Tag color="blue">前处理</Tag>
                    <Text type="secondary">（原样本还没过前处理，重新进入前处理待处理列表）</Text>
                  </>
                )}
              </p>
              <p>样本类型:{" "}
                <Select value={redoTarget.sampleSource} style={{width:200}}
                  onChange={(v) => setRedoTarget({...redoTarget, sampleSource: v})}
                  options={[
                    {label:"血液 BLOOD",value:"BLOOD"},
                    {label:"毛发 HAIR",value:"HAIR"},
                    {label:"口拭子 SWAB",value:"SWAB"},
                    {label:"血痕 DBS",value:"DBS"},
                    {label:"指甲 NAIL",value:"NAIL"},
                    {label:"精液 SEMEN",value:"SEMEN"},
                    {label:"胡须 BEARD",value:"BEARD"},
                    {label:"牙线 FLOSS",value:"FLOSS"},
                    {label:"精斑 SEMSTAIN",value:"SEMSTAIN"},
                    {label:"口香糖 GUM",value:"GUM"},
                    {label:"牙刷 TOOTHBRUSH",value:"TOOTHBRUSH"},
                    {label:"烟头 CIGARETTE",value:"CIGARETTE"},
                    {label:"水瓶 BOTTLE",value:"BOTTLE"},
                  ]} />
              </p>
              <p>新PT编号预览: <Text code>{ptPreview}</Text>{" "}
                <Text type="secondary" style={{ fontSize: 11 }}>（案例内自动避开已占用编号）</Text>
              </p>
              {siblings.length > 0 && (
                <div style={{ marginTop: 8, padding: 8, background: "#f6ffed", border: "1px solid #b7eb8f", borderRadius: 4 }}>
                  <Text strong style={{ fontSize: 12 }}>或用该男性的其他样本做（点击"激活"进入前处理待做）：</Text>
                  <div style={{ marginTop: 6 }}>
                    {siblings.map((c: any) => (
                      <div key={c.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "4px 0", borderBottom: "1px dashed #eee" }}>
                        <Space size={6}>
                          <Tag color="blue" style={{ fontSize: 11 }}>{SAMPLE_TYPE_LABELS[c.sample_source] || c.sample_source || "?"}</Tag>
                          <Text code style={{ fontSize: 11 }}>{c.test_sample_id || c.sample_id}</Text>
                          <Text type="secondary" style={{ fontSize: 11 }}>{(c.workflow_stage || "").endsWith("_FAILED")
                            ? `${(stageLabels as any)[(c.workflow_stage || "").replace(/_FAILED$/, "")] || (c.workflow_stage || "").replace(/_FAILED$/, "")} FAIL`
                            : (stageLabels[c.workflow_stage] || c.workflow_stage)}</Text>
                        </Space>
                        <Button size="small" type="primary" ghost onClick={() => doRedoUse(c.id)}>激活</Button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          );
        })()}
      </Modal>
    </div>
  );
}
