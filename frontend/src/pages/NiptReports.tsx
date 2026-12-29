import { useState, useEffect } from "react";
import {
  Table, Card, Typography, Tag, Button, Modal, Select, Input, DatePicker,
  Space, message, Descriptions, Dropdown, Tooltip, Alert, Empty, Drawer, Timeline, Spin
} from "antd";
import { ReloadOutlined, CheckCircleOutlined, SafetyCertificateOutlined, DownloadOutlined,
  FileWordOutlined, FilePdfOutlined, EditOutlined, MenuFoldOutlined,
  MenuUnfoldOutlined, HistoryOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { reportsApi } from "../api";
import api from "../api/client";
import { useTranslation } from "../i18n/useTranslation";

const { Title, Text } = Typography;

const REVIEWERS = [
  { value: "叶秀清", label: "叶秀清" },
  { value: "庄云红", label: "庄云红" },
  { value: "吴梦婷", label: "吴梦婷" },
  { value: "陈宇佳", label: "陈宇佳" },
  { value: "杨澜浩", label: "杨澜浩" },
];

const STATUS_COLOR: Record<string, string> = {
  DRAFT: "default", REVIEWED: "blue", VERIFIED: "purple",
  SIGNED: "orange", RELEASED: "green",
};

// 2026-12-15：报告「操作记录」标签/颜色（AuditLog.action）
const LOG_ACTION: Record<string, { label: string; color: string }> = {
  CREATE: { label: "新建报告", color: "green" },
  UPDATE: { label: "修改", color: "blue" },
  REVIEW: { label: "审核", color: "orange" },
  VERIFY: { label: "验证", color: "geekblue" },
  SIGN: { label: "签名", color: "purple" },
  RELEASE: { label: "发布", color: "lime" },
  GENERATE: { label: "生成文件", color: "cyan" },
  DELETE: { label: "删除", color: "red" },
};

const TEST_OPTION_LETTER: Record<string, string> = {
  "Basic": "B",
  "Plus": "P",
  "Basic All": "A",
};

export default function NiptReports() {
  const { t } = useTranslation();
  const STATUS_LABEL_TL: Record<string, string> = {
    DRAFT: t("nipt.dashboard.draft"), REVIEWED: t("nipt.reports.reviewedStatus"),
    VERIFIED: t("nipt.reports.verifiedStatus"), SIGNED: t("nipt.reports.signedStatus"),
    RELEASED: t("nipt.reports.publishedStatus"),
  };
  const [reports, setReports] = useState<any[]>([]);
  // D：实验链（提取→建库→Pooling→测序→生信），按样本 id 批量取一次
  const [lineage, setLineage] = useState<Record<string, any[]>>({});
  const [chainModal, setChainModal] = useState<{ sample: string; detail: any } | null>(null);

  useEffect(() => {
    const ids = Array.from(new Set(reports.map((r: any) => r.sample).filter(Boolean))).slice(0, 200);
    if (!ids.length) { setLineage({}); return; }
    api.get("/nipt/lineage/", { params: { sample_ids: ids.join(",") } })
      .then((res: any) => {
        const map: Record<string, any[]> = {};
        Object.entries(res.data || {}).forEach(([sid, v]: any) => { map[sid] = v?.steps || []; });
        setLineage(map);
      })
      .catch(() => setLineage({}));
  }, [reports]);

  const STEP_LABEL: Record<string, string> = {
    extraction: "提取", library: "建库", pooling: "Pool", sequencing: "测序", bioinformatics: "生信",
  };
  const STEP_SHORT: Record<string, string> = {
    extraction: "提", library: "建", pooling: "P", sequencing: "序", bioinformatics: "信",
  };
  const chainOf = (sampleId: string) => {
    const steps = lineage[sampleId] || [];
    const byStep: Record<string, any> = {};
    steps.forEach((x: any) => { byStep[x.step] = x; });
    const order = ["extraction", "library", "pooling", "sequencing", "bioinformatics"];
    return order.map((k) => ({ key: k, info: byStep[k] }));
  };
  const chainCell = (sampleId: string) => {
    const chain = chainOf(sampleId);
    const tags = chain.map(({ key, info }) => {
      const done = info?.status === "COMPLETED";
      return (
        <Tooltip key={key} title={info ? `${STEP_LABEL[key]} ${info.batch}` : `${STEP_LABEL[key]} 未建批次`}>
          <Tag
            color={!info ? "default" : done ? "green" : "blue"}
            style={{ marginInlineEnd: 2, fontSize: 10, padding: "0 4px", opacity: info ? 1 : 0.45 }}
          >
            {STEP_SHORT[key]}
          </Tag>
        </Tooltip>
      );
    });
    const detail = (
      <div style={{ fontSize: 12, lineHeight: 1.9 }}>
        {chain.map(({ key, info }) => (
          <div key={key}>
            <b>{STEP_LABEL[key]}</b>{" "}
            {info ? (
              <>
                <Text code style={{ fontSize: 11 }}>{info.batch}</Text>{" "}
                <Tag color={info.status === "COMPLETED" ? "green" : "blue"} style={{ fontSize: 10 }}>
                  {info.status === "COMPLETED" ? "已完成" : "进行中"}
                </Tag>
                {info.at && <Text type="secondary" style={{ fontSize: 11 }}>{info.at}</Text>}
                {(info.operator || info.reviewer) && (
                  <div style={{ color: "#8c8c8c", fontSize: 11 }}>
                    操作人 {info.operator || "—"}　复核人 {info.reviewer || "—"}
                  </div>
                )}
              </>
            ) : (
              <Text type="secondary">未建批次</Text>
            )}
          </div>
        ))}
      </div>
    );
    return (
      <span
        style={{ cursor: "pointer" }}
        onClick={(e) => { e.stopPropagation(); setChainModal({ sample: sampleId, detail }); }}
        title="点击查看完整实验链"
      >
        {tags}
      </span>
    );
  };
  const [loading, setLoading] = useState(false);
  const [reviewModal, setReviewModal] = useState<{ open: boolean; reportId: string }>({ open: false, reportId: "" });
  const [verifyModal, setVerifyModal] = useState<{ open: boolean; reportId: string }>({ open: false, reportId: "" });
  const [reviewer, setReviewer] = useState("");
  const [verifier, setVerifier] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // Batch fill state
  const [selectedRowKeys, setSelectedRowKeys] = useState<string[]>([]);
  const [batchFillOpen, setBatchFillOpen] = useState(false);
  const [batchFillSuffix, setBatchFillSuffix] = useState("");
  // Inline edit state
  const [editingCell, setEditingCell] = useState<string>("");
  const [editingFacility, setEditingFacility] = useState<string>("");
  const [editingReportDate, setEditingReportDate] = useState<string>("");
  // 2026-12-15：报告操作记录抽屉
  const [logDrawer, setLogDrawer] = useState<{ open: boolean; report: any; logs: any[]; loading: boolean }>({
    open: false, report: null, logs: [], loading: false,
  });

  // ── 2026-12-10：按生信批次展示 + 批次复核/验证 ──
  const [batches, setBatches] = useState<any[]>([]);
  const [batchLoading, setBatchLoading] = useState(false);
  const [selectedBatchNumber, setSelectedBatchNumber] = useState<string>("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [batchReviewer, setBatchReviewer] = useState("");
  const [batchVerifier, setBatchVerifier] = useState("");
  const [batchPassword, setBatchPassword] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  // 2026-12-28：巴西额外报告（Sexagem Fetal）按行 loading
  const [sexBusy, setSexBusy] = useState<Record<string, boolean>>({});

  const fetchReports = async (batchNumber?: string) => {
    const bn = batchNumber ?? selectedBatchNumber;
    if (!bn) { setReports([]); setSelectedRowKeys([]); return; }
    setLoading(true);
    try {
      const res = await reportsApi.list({
        panel_code: "NIPT,NIPT_PLUS,NIPT_FULL",
        bio_batch: bn,
        page_size: 500,
        ordering: "created_at",
      });
      const data = (res.data as any)?.results || res.data || [];
      setReports(data);

      // 2026-12-14：所有来源的空 send_report_id 统一用接收编号(external_id)补齐（原只限巴西）
      // 只补空值，已有值不动；填完仍可在表格里内联编辑覆盖。
      const sridEmpty = data.filter((r: any) => !r.send_report_id && r.external_id);
      if (sridEmpty.length > 0) {
        const updates = sridEmpty.map((r: any) => ({
          sample_id: r.sample,
          send_report_id: r.external_id,
        }));
        api.post("/reports/batch-update-send-report-id/", { updates })
          .then(() => {
            const updateMap = new Map(updates.map((u: any) => [u.sample_id, u.send_report_id]));
            setReports((prev: any[]) => prev.map(r =>
              updateMap.has(r.sample) ? { ...r, send_report_id: updateMap.get(r.sample) } : r
            ));
          })
          .catch(() => {}); // fail silently — user can retry via refresh
      }
    } catch { message.error("Failed to load reports"); }
    finally { setLoading(false); }
  };

  const loadBatches = async (preferBatch?: string) => {
    setBatchLoading(true);
    try {
      const res = await reportsApi.bioBatches({ panel_code: "NIPT,NIPT_PLUS,NIPT_FULL" });
      const list = ((res as any)?.data || []) as any[];
      setBatches(list);
      const keep = preferBatch || selectedBatchNumber;
      const cur = list.find((b: any) => b.batch_number === keep) || list[0];
      if (cur) {
        setSelectedBatchNumber(cur.batch_number);
        await fetchReports(cur.batch_number);
      } else {
        setSelectedBatchNumber("");
        setReports([]);
      }
    } catch {
      message.error(t("nipt.reports.loadFailed") || "批次加载失败");
    } finally {
      setBatchLoading(false);
    }
  };

  const openBatch = (bn: string) => {
    setSelectedBatchNumber(bn);
    setSelectedRowKeys([]);
    fetchReports(bn);
  };

  useEffect(() => { loadBatches(); }, []);


  const handleDownload = (reportId: string, format?: string) => {
    const fmt = format || "docx";
    reportsApi.download(reportId, { type: fmt }).then((res: any) => {
      const url = window.URL.createObjectURL(new Blob([res.data]));
      const a = document.createElement("a");
      a.href = url;
      const d = res.headers?.["content-disposition"] || "";
      const m = d.match(/filename[^;=\n]*=["']?([^"'\n;]+)["']?/i);
      const ext = fmt === "pdf" ? ".pdf" : ".docx";
      a.download = m ? m[1] : "report" + ext;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    }).catch(() => message.error("Download failed"));
  };

  // 2026-12-28：生成 / 重新生成巴西额外报告（Sexagem Fetal）
  const handleGenSex = async (r: any) => {
    setSexBusy(p => ({ ...p, [r.id]: true }));
    try {
      const res: any = await reportsApi.generateSex(r.id);
      const d = res?.data || {};
      if (d.ok) {
        message.success("额外报告已生成");
        setReports(prev => prev.map(x => x.id === r.id ? { ...x, sex_report_file: d.file || x.sex_report_file } : x));
      } else {
        message.warning("未生成：" + (d.error || "未知原因"));
      }
    } catch (e: any) {
      message.error("生成额外报告失败：" + (e?.response?.data?.error || e?.message || ""));
    } finally {
      setSexBusy(p => { const n = { ...p }; delete n[r.id]; return n; });
    }
  };

  const handleReview = async () => {
    if (!reviewer) { message.warning(t("nipt.reports.selectReviewer")); return; }
    if (!password) { message.warning(t("nipt.signer.passwordRequired")); return; }
    setSubmitting(true);
    try {
      await reportsApi.review(reviewModal.reportId, {
        reviewer_name: reviewer,
        password,
      });
      message.success({ content: `${t("nipt.reports.reviewed")} - ${reviewer}`, duration: 5 });
      setReviewModal({ open: false, reportId: "" });
      setReviewer(""); setPassword("");
      loadBatches(selectedBatchNumber);
      setTimeout(() => handleDownload(reviewModal.reportId), 500);
    } catch (e: any) {
      message.error(e?.response?.data?.error || t("nipt.reports.reviewFailed"));
    } finally { setSubmitting(false); }
  };

  const handleVerify = async () => {
    if (!verifier) { message.warning(t("nipt.reports.selectVerifier")); return; }
    if (!password) { message.warning(t("nipt.signer.passwordRequired")); return; }
    setSubmitting(true);
    try {
      await reportsApi.verify(verifyModal.reportId, {
        verifier_name: verifier,
        password,
      });
      message.success(`${t("nipt.reports.published")} — ${verifier}`);
      setVerifyModal({ open: false, reportId: "" });
      setVerifier(""); setPassword("");
      loadBatches(selectedBatchNumber);
    } catch (e: any) {
      message.error(e?.response?.data?.error || t("nipt.reports.verifyFailed"));
    } finally { setSubmitting(false); }
  };

  // Save single send_report_id inline edit
  const handleSaveSendId = async (reportId: string, sampleId: string, value: string) => {
    setEditingCell("");
    const trimmed = value.trim();
    try {
      await api.post("/reports/batch-update-send-report-id/", {
        updates: [{ sample_id: sampleId, send_report_id: trimmed }]
      });
      setReports(prev => prev.map(r => r.id === reportId ? { ...r, send_report_id: trimmed } : r));
    } catch (e: any) {
      message.error(e?.response?.data?.error || "Update failed");
    }
  };

  // 2026-12-15：打开某份报告的「操作记录」抽屉
  const openLogs = async (r: any) => {
    setLogDrawer({ open: true, report: r, logs: [], loading: true });
    try {
      const res: any = await api.get(`/reports/${r.id}/logs/`);
      setLogDrawer({ open: true, report: r, logs: res.data || [], loading: false });
    } catch (e: any) {
      message.error(e?.response?.data?.error || t("nipt.reports.logsFail"));
      setLogDrawer(prev => ({ ...prev, loading: false }));
    }
  };

  // 2026-12-15：医院/诊所 内联编辑 → PATCH 样本 ordering_facility
  const handleSaveFacility = async (reportId: string, sampleId: string, value: string) => {
    setEditingFacility("");
    const trimmed = value.trim();
    try {
      await api.patch(`/samples/${sampleId}/`, { ordering_facility: trimmed });
      setReports(prev => prev.map(r => r.id === reportId ? { ...r, ordering_facility: trimmed } : r));
    } catch (e: any) {
      message.error(e?.response?.data?.error || "Update failed");
    }
  };

  // 2026-12-15：报告日期 内联编辑 → PATCH 样本 report_date（空 = 回退默认：released_at / 生成时间）
  const handleSaveReportDate = async (reportId: string, sampleId: string, value: string) => {
    setEditingReportDate("");
    const val = (value || "").trim();
    try {
      await api.patch(`/samples/${sampleId}/`, { report_date: val || null });
      setReports(prev => prev.map(r => r.id === reportId ? { ...r, report_date: val || null } : r));
    } catch (e: any) {
      message.error(e?.response?.data?.error || "Update failed");
    }
  };

  // Batch fill handler
  const handleBatchFill = async () => {
    if (!batchFillSuffix || selectedRowKeys.length === 0) return;

    const selected = reports.filter(r => selectedRowKeys.includes(r.id));
    // Only BCC
    const bcc = selected.filter(r => r.sample_source === "BCC");
    if (bcc.length === 0) {
      message.warning("No BCC samples selected");
      return;
    }

    // Parse suffix: letter + number, e.g. A250 or B008
    const match = batchFillSuffix.trim().match(/^([A-Z])(\d+)$/);
    if (!match) {
      message.warning("Invalid suffix format. Use e.g. A250 or B008");
      return;
    }
    const suffixLetter = match[1];
    let suffixNum = parseInt(match[2]);

    // Generate IDs, sorted by acceptance_date then external_id
    const sorted = [...bcc].sort((a, b) => {
      const da = a.acceptance_date || "";
      const db = b.acceptance_date || "";
      if (da !== db) return da.localeCompare(db);
      return (a.external_id || "").localeCompare(b.external_id || "");
    });

    const updates = sorted.map(r => {
      const dateStr = r.acceptance_date ? r.acceptance_date.replace(/-/g, "").slice(2) : "000000";
      const letter = TEST_OPTION_LETTER[r.test_option] || "X";
      const sid = `VGNPT${letter}TLBCC${dateStr}${suffixLetter}${suffixNum++}`;
      return { sample_id: r.sample, send_report_id: sid };
    });

    try {
      const res = await api.post("/reports/batch-update-send-report-id/", { updates });
      message.success(`Updated ${res.data.updated_count} samples`);
      // Update local state
      const updateMap = new Map(updates.map(u => [u.sample_id, u.send_report_id]));
      setReports(prev => prev.map(r => updateMap.has(r.sample) ? { ...r, send_report_id: updateMap.get(r.sample) } : r));
      setBatchFillOpen(false);
      setBatchFillSuffix("");
      setSelectedRowKeys([]);
    } catch (e: any) {
      message.error(e?.response?.data?.error || "Batch update failed");
    }
  };

  // Brazil fill: copy external_id -> send_report_id for 巴西万基/巴西 samples
  const selectedBcc = reports.filter(r => selectedRowKeys.includes(r.id) && r.sample_source === "BCC");
  const selectedNonBcc = selectedRowKeys.filter(id => {
    const r = reports.find(r => r.id === id);
    return r && r.sample_source !== "BCC";
  });

  // Bio data column helpers
  const formatNum = (v: any) => v != null ? (typeof v === 'number' ? v.toLocaleString() : String(v)) : "—";
  const formatFloat = (v: any, decimals = 2) => v != null ? Number(v).toFixed(decimals) : "—";

  const getBio = (record: any, field: string) => record.bio_data?.[field];

  const makeBioCol = (title: string, field: string, width: number, fmt?: (v: any) => string) => ({
    title, key: field, width, align: "center" as const,
    render: (_: any, r: any) => {
      const v = getBio(r, field);
      return fmt ? fmt(v) : (v != null && v !== "" ? String(v) : "—");
    },
  });

  // ── 批次视图：统计 / 列表列 / 打包下载 / 批次复核验证 ──
  const curBatch = batches.find((b: any) => b.batch_number === selectedBatchNumber) || null;
  const batchCounts = {
    draft: reports.filter((r: any) => r.status === "DRAFT").length,
    reviewed: reports.filter((r: any) => r.status === "REVIEWED").length,
    released: reports.filter((r: any) => r.status === "RELEASED").length,
  };

  const batchColumns = [
    { title: "批次号 / Chip", dataIndex: "batch_number", width: 178,
      render: (v: string, r: any) => (
        <div style={{ lineHeight: 1.35 }}>
          <Text code style={{ fontSize: 11 }}>{v}</Text>
          <div>
            {(r.chips && r.chips.length)
              ? r.chips.map((c: string) => (
                  <Tag key={c} color="geekblue" style={{ fontSize: 10, marginTop: 2, marginInlineEnd: 4 }}>{c}</Tag>
                ))
              : <Text type="secondary" style={{ fontSize: 10 }}>chip —</Text>}
          </div>
        </div>
      ) },
    { title: "日期", dataIndex: "report_date", width: 82,
      render: (v: string) => v ? new Date(v).toLocaleDateString() : "—" },
    { title: "份数", dataIndex: "total", width: 52, align: "center" as const },
    { title: "待复核", dataIndex: "draft", width: 62, align: "center" as const,
      render: (v: number) => v ? <Tag color="orange" style={{ fontSize: 10 }}>{v}</Tag> : <Text type="secondary">0</Text> },
    { title: "待验证", dataIndex: "reviewed", width: 62, align: "center" as const,
      render: (v: number) => v ? <Tag color="blue" style={{ fontSize: 10 }}>{v}</Tag> : <Text type="secondary">0</Text> },
    { title: "已发布", dataIndex: "released", width: 62, align: "center" as const,
      render: (v: number) => v ? <Tag color="green" style={{ fontSize: 10 }}>{v}</Tag> : <Text type="secondary">0</Text> },
    { title: "缺报告", dataIndex: "missing", width: 62, align: "center" as const,
      render: (v: number) => v && v > 0
        ? <Tooltip title="应出报告但库里没有报告的样本数（生信 QC 失败/已拒收 不算）"><Tag color="red" style={{ fontSize: 10 }}>{v}</Tag></Tooltip>
        : "—" },
  ];

  const downloadBatchZip = () => {
    if (!selectedBatchNumber) return;
    reportsApi.batchZip({ batch_number: selectedBatchNumber }).then((res: any) => {
      const url = window.URL.createObjectURL(new Blob([res.data]));
      const a = document.createElement("a");
      a.href = url;
      a.download = `reports_${selectedBatchNumber}.zip`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    }).catch(() => message.warning("打包下载失败：该批次可能还没有已生成的报告文件（复核后才会生成）"));
  };

  // 批量复核/验证：勾选优先，未勾选＝整批；宽松口径（状态不符后端跳过并返清单）
  const doBatch = (kind: "review" | "verify") => {
    if (!selectedBatchNumber) return;
    const who = kind === "review" ? batchReviewer : batchVerifier;
    if (!who) { message.warning(kind === "review" ? "请选择复核人" : "请选择验证人"); return; }
    if (!batchPassword) { message.warning(t("nipt.signer.passwordRequired") || "请输入密码"); return; }
    const pool = selectedRowKeys.length
      ? reports.filter((r: any) => selectedRowKeys.includes(r.id))
      : reports;
    const want = kind === "review" ? "DRAFT" : "REVIEWED";
    const target = pool.filter((r: any) => r.status === want);
    if (target.length === 0) {
      message.warning(kind === "review" ? "没有待复核（DRAFT）的报告" : "没有待验证（REVIEWED）的报告");
      return;
    }
    Modal.confirm({
      title: kind === "review" ? "确认批次复核" : "确认批次验证",
      content: (
        <div style={{ fontSize: 12, lineHeight: 1.9 }}>
          <div>批次：<Text code>{selectedBatchNumber}</Text></div>
          <div>本次处理：<b>{target.length}</b> 份{selectedRowKeys.length ? "（仅勾选行）" : "（整批）"}</div>
          <div>{kind === "review" ? "复核人" : "验证人"}：<b>{who}</b></div>
          <div style={{ color: "#8c8c8c" }}>
            {kind === "review"
              ? "复核后自动逐份生成 DOCX 报告，然后打包下载；巴西且「额外信息=是」的样本同时生成额外报告（Sexagem Fetal）。"
              : "验证后报告发布（RELEASED），对应样本状态变为「已报告」。"}
          </div>
        </div>
      ),
      okText: kind === "review" ? "确认复核" : "确认验证",
      onOk: async () => {
        setBatchBusy(true);
        try {
          const body: any = { password: batchPassword, report_ids: target.map((r: any) => r.id) };
          const res: any = kind === "review"
            ? (body.reviewer_name = who, await reportsApi.batchReview(body))
            : (body.verifier_name = who, await reportsApi.batchVerify(body));
          const d = res?.data || {};
          const okN = kind === "review" ? (d.reviewed || 0) : (d.verified || 0);
          const fail = d.failed || [];
          const skip = d.skipped || [];
          const docxBad = (d.items || []).filter((x: any) => x.docx === false);
          const sexN = (d.items || []).filter((x: any) => x.sex_report).length;
          const sexBad = (d.items || []).filter((x: any) => x.sex_report_error);
          if (fail.length) {
            message.error(`${kind === "review" ? "复核" : "验证"}成功 ${okN} 份，失败 ${fail.length} 份：` +
              fail.slice(0, 2).map((x: any) => `${x.report_number}(${x.error})`).join("；"), 10);
          } else {
            message.success(`${kind === "review" ? "复核" : "验证"}完成 ${okN} 份` +
              (skip.length ? `，跳过 ${skip.length} 份（状态不符）` : "") +
              (sexN ? `，额外报告 ${sexN} 份` : ""));
          }
          if (docxBad.length) {
            message.warning(`${docxBad.length} 份 DOCX 生成失败：` +
              docxBad.slice(0, 2).map((x: any) => `${x.report_number}(${x.docx_error})`).join("；"), 10);
          }
          if (sexBad.length) {
            message.warning(`${sexBad.length} 份额外报告生成失败：` +
              sexBad.slice(0, 2).map((x: any) => `${x.report_number}(${x.sex_report_error})`).join("；"), 10);
          }
          setBatchPassword("");
          await loadBatches(selectedBatchNumber);
          if (kind === "review" && okN > 0 && docxBad.length < okN) setTimeout(downloadBatchZip, 300);
        } catch (e: any) {
          message.error(e?.response?.data?.error || (kind === "review" ? "复核失败" : "验证失败"));
        } finally {
          setBatchBusy(false);
        }
      },
    });
  };

  const columns = [
    { title: t("nipt.reports.reportNumber"), dataIndex: "report_number", width: 150, fixed: "left" as const,
      render: (v: string) => <Text code style={{ fontSize: 11 }}>{v}</Text> },
    { title: t("nipt.samples.vgId"), dataIndex: "sample_vg_id", width: 85, fixed: "left" as const,
      render: (v: string) => v || "—" },
    { title: t("nipt.samples.name"), dataIndex: "patient_name", width: 110, ellipsis: true },
    { title: t("nipt.samples.sampleSource"),dataIndex: "sample_source", width: 110, ellipsis: true, render: (v: any) => v || "—" },
    { title: t("nipt.samples.testOption"), dataIndex: "test_option", width: 85, render: (v: any) => { if (!v) return "—"; const colors: Record<string, string> = { "basic": "blue", "plus": "purple", "basic_all": "green" }; const key = (v || "").toLowerCase().replace(/ /g, "_"); return <Tag color={colors[key] || "default"} style={{ fontSize: 10 }}>{v}</Tag>; } },
    { title: t("nipt.reports.accessioningId"), dataIndex: "external_id", width: 150, ellipsis: true,
      render: (v: any) => v
        ? <Tooltip title={v} placement="topLeft"><span style={{ cursor: "default" }}>{v}</span></Tooltip>
        : "—" },
    // ── send_report_id: inline editable, right after accessioningId ──
    {
      title: t("nipt.samples.sendReportId"), dataIndex: "send_report_id", width: 200,
      render: (v: any, r: any) => {
        if (editingCell === r.id) {
          return (
            <Input
              size="small"
              autoFocus
              defaultValue={v || ""}
              onPressEnter={(e: any) => handleSaveSendId(r.id, r.sample, e.target.value)}
              onBlur={(e: any) => handleSaveSendId(r.id, r.sample, e.target.value)}
              style={{ width: 185 }}
              onKeyDown={(e: any) => { if (e.key === "Escape") setEditingCell(""); }}
            />
          );
        }
        return (
          <span onClick={() => setEditingCell(r.id)} style={{ cursor: "pointer", whiteSpace: "nowrap" }}>
            {v || <Text type="secondary">—</Text>}
            <EditOutlined style={{ marginLeft: 4, fontSize: 10, color: "#999" }} />
          </span>
        );
      }
    },
    { title: t("nipt.samples.collectionDate"), dataIndex: "collection_date", width: 90, render: (v: any) => v || "—" },
    { title: t("nipt.samples.acceptanceDate"), dataIndex: "acceptance_date", width: 90, render: (v: any) => v || "—" },
    { title: t("nipt.samples.physician"), dataIndex: "physician", width: 100, ellipsis: true, render: (v: any) => v || "—" },
    { title: t("nipt.samples.patientId"), dataIndex: "id_card", width: 130, ellipsis: true, render: (v: any) => v || "—" },
    { title: t("nipt.samples.dob"), dataIndex: "patient_dob", width: 85, render: (v: any) => v || "—" },
    { title: t("nipt.samples.lastMenstrualPeriod"), dataIndex: "last_menstrual_period", width: 90, render: (v: any) => v || "—" },
    {
      title: t("nipt.samples.hospital"), dataIndex: "ordering_facility", width: 150, ellipsis: true,
      render: (v: any, r: any) => {
        if (editingFacility === r.id) {
          return (
            <Input
              size="small"
              autoFocus
              defaultValue={v || ""}
              onPressEnter={(e: any) => handleSaveFacility(r.id, r.sample, e.target.value)}
              onBlur={(e: any) => handleSaveFacility(r.id, r.sample, e.target.value)}
              style={{ width: 130 }}
              onKeyDown={(e: any) => { if (e.key === "Escape") setEditingFacility(""); }}
            />
          );
        }
        return (
          <Tooltip title={v || ""} placement="topLeft">
            <span onClick={() => setEditingFacility(r.id)} style={{ cursor: "pointer", whiteSpace: "nowrap" }}>
              {v || <Text type="secondary">—</Text>}
              <EditOutlined style={{ marginLeft: 4, fontSize: 10, color: "#999" }} />
            </span>
          </Tooltip>
        );
      }
    },
    {
      // 2026-12-15：报告日期（Date of Report）—— 内联可编辑；空 = 走原逻辑（released_at / 生成时间）
      title: t("nipt.reports.reportDate"), dataIndex: "report_date", width: 120,
      render: (v: any, r: any) => {
        if (editingReportDate === r.id) {
          return (
            <DatePicker
              size="small"
              autoFocus
              defaultOpen
              allowClear
              format="YYYY-MM-DD"
              defaultValue={v ? dayjs(v) : null}
              style={{ width: 118 }}
              onChange={(d: any) => handleSaveReportDate(r.id, r.sample, d ? d.format("YYYY-MM-DD") : "")}
              onBlur={() => { if (editingReportDate === r.id) setEditingReportDate(""); }}
              onKeyDown={(e: any) => { if (e.key === "Escape") setEditingReportDate(""); }}
            />
          );
        }
        return (
          <span onClick={() => setEditingReportDate(r.id)} style={{ cursor: "pointer", whiteSpace: "nowrap" }}>
            {v || <Text type="secondary">—</Text>}
            <EditOutlined style={{ marginLeft: 4, fontSize: 10, color: "#999" }} />
          </span>
        );
      }
    },
    { title: t("nipt.samples.gestWeeks"), dataIndex: "gestational_weeks", width: 75, align: "center" as const, render: (v: any) => v != null ? `${v}w` : "—" },
    { title: t("nipt.samples.reportCode"), dataIndex: "report_code", width: 100, ellipsis: true, render: (v: any) => v || "—" },
    { title: t("nipt.samples.age"), dataIndex: "age", width: 50, align: "center" as const, render: (v: any) => v != null ? String(v) : "—" },
    { title: t("nipt.samples.twin"), dataIndex: "multiple_gestation", width: 50, align: "center" as const, render: (v: any) => v ? "👶👶" : "—" },
    { title: t("nipt.samples.ivf"), dataIndex: "ivf_status", width: 50, align: "center" as const, render: (v: any) => v ? <Tag color="orange" style={{ fontSize: 10 }}>{t("nipt.samples.ivf")}</Tag> : "—" },
    { title: t("nipt.samples.pregHistory"), dataIndex: "pregnancy_history", width: 100, ellipsis: true, render: (v: any) => v || "—" },
    { title: t("nipt.samples.diagnosis"), dataIndex: "clinical_diagnosis", width: 120, ellipsis: true, render: (v: any) => v || "—" },
    makeBioCol("All Chrom", "all_chrom", 80),
    makeBioCol("Plus Result", "plus_result", 90),
    makeBioCol("Plus HighRisk", "plus_highrisk_items", 110),
    makeBioCol("raw-reads", "raw_reads", 90, (v: any) => v != null ? (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : String(v)) : "—"),
    makeBioCol("uniq-reads", "uniq_reads", 90, formatNum),
    makeBioCol("GC (%)", "gc", 70, formatFloat),
    makeBioCol("Dup (%)", "dup", 70, formatFloat),
    { title: "QC", key: "qc_status", width: 80, align: "center" as const,
      render: (_: any, r: any) => {
        const v = getBio(r, "qc_status") || "PASS";
        if (v === "PASS") return <Tag color="green" style={{fontSize:10}}>PASS</Tag>;
        const colors: Record<string,string> = {"浓度低":"orange","高GC":"red","数据量不足":"volcano","多条染色体临界":"purple","其他":"default"};
        return <Tag color={colors[v]||"red"} style={{fontSize:10}}>{v}</Tag>;
      },
    },
    makeBioCol("Result", "result", 100),
    makeBioCol("Z21", "z21", 65, formatFloat),
    makeBioCol("Z18", "z18", 65, formatFloat),
    makeBioCol("Z13", "z13", 65, formatFloat),
    makeBioCol("T21", "t21", 70),
    makeBioCol("T18", "t18", 70),
    makeBioCol("T13", "t13", 70),
    makeBioCol("XO", "xo", 60),
    makeBioCol("XXX", "xxx", 60),
    makeBioCol("XXY", "xxy", 60),
    makeBioCol("XYY", "xyy", 60),
    makeBioCol("FF (%)", "ff_percent", 65, formatFloat),
    makeBioCol("Sex", "sex", 55),
    {
      title: "", key: "download", width: 60, align: "center" as const,
      render: (_: any, r: any) => {
        if (r.pdf_file_path) {
          const items = [
            { key: 'docx', icon: <FileWordOutlined />, label: 'Word' },
            { key: 'pdf', icon: <FilePdfOutlined />, label: 'PDF' },
          ];
          return (
            <Dropdown menu={{
              items: items.map(it => ({ ...it, onClick: () => handleDownload(r.id, it.key) })),
            }} trigger={['click']}>
              <Button size="small" type="link" icon={<DownloadOutlined />} />
            </Dropdown>
          );
        }
        return null;
      },
    },
    {
      // 2026-12-28：巴西额外报告（Sexagem Fetal / 胎儿性别）
      title: "额外报告", key: "sex_report", width: 108, align: "center" as const,
      render: (_: any, r: any) => {
        const isBr = ["巴西", "巴西万基"].includes(String(r.sample_source || "").trim());
        if (!isBr && !r.sex_report_file && !r.sex_report_ready) return <Text type="secondary">—</Text>;
        if (r.sex_report_file) {
          return (
            <Space size={2}>
              <Tooltip title="下载额外报告（Sexagem Fetal）">
                <Button size="small" type="link" icon={<FileWordOutlined />} onClick={() => handleDownload(r.id, "sex")} />
              </Tooltip>
              {r.sex_report_ready ? (
                <Tooltip title="重新生成额外报告">
                  <Button size="small" type="link" icon={<ReloadOutlined />} loading={!!sexBusy[r.id]} onClick={() => handleGenSex(r)} />
                </Tooltip>
              ) : null}
            </Space>
          );
        }
        if (r.sex_report_ready) {
          return (
            <Tooltip title="巴西 + 额外信息=是 → 生成 Sexagem Fetal 额外报告">
              <Button size="small" type="primary" ghost loading={!!sexBusy[r.id]} onClick={() => handleGenSex(r)}>生成</Button>
            </Tooltip>
          );
        }
        return (
          <Tooltip title={r.sex_report_hint || "不满足生成条件"}>
            <span><Button size="small" disabled>生成</Button></span>
          </Tooltip>
        );
      },
    },
    {
      title: t("nipt.reports.logsTitle"), key: "logs", width: 78, align: "center" as const,
      render: (_: any, r: any) => (
        <Button size="small" type="link" icon={<HistoryOutlined />} onClick={() => openLogs(r)} style={{ padding: 0 }}>
          {t("nipt.reports.logsBtn")}
        </Button>
      ),
    },
    {
      title: t("nipt.reports.reviewedBy"), key: "review", width: 160,
      render: (_: any, r: any) => {
        if (r.reviewed_by_name) {
          return (
            <Space size={4} direction="vertical" style={{ gap: 0 }}>
              <Text style={{ color: "#52c41a", fontSize: 12 }}>✓ {r.reviewed_by_name}</Text>
              <Text type="secondary" style={{ fontSize: 10 }}>
                {r.reviewed_at ? new Date(r.reviewed_at).toLocaleDateString() : ""}
              </Text>
            </Space>
          );
        }
        const canReview = r.status === "DRAFT" || r.status === "REVIEWED";
        return (
          <Button
            size="small"
            type="primary"
            ghost
            icon={<CheckCircleOutlined />}
            disabled={!canReview && r.status !== "DRAFT"}
            onClick={() => setReviewModal({ open: true, reportId: r.id })}
          >
              {t("nipt.reports.review")}
          </Button>
        );
      },
    },
    {
      title: t("nipt.reports.verifiedBy"), key: "verify", width: 160,
      render: (_: any, r: any) => {
        if (r.verified_by_name) {
          return (
            <Space size={4} direction="vertical" style={{ gap: 0 }}>
              <Text style={{ color: "#1677ff", fontSize: 12 }}>✓ {r.verified_by_name}</Text>
              <Text type="secondary" style={{ fontSize: 10 }}>
                {r.verified_at ? new Date(r.verified_at).toLocaleDateString() : ""}
              </Text>
            </Space>
          );
        }
        const canVerify = r.status === "REVIEWED";
        return canVerify ? (
          <Button
            size="small"
            type="primary"
            ghost
            icon={<SafetyCertificateOutlined />}
            onClick={() => setVerifyModal({ open: true, reportId: r.id })}
          >
              {t("nipt.reports.verify")}
          </Button>
        ) : (
          <Text type="secondary" style={{ fontSize: 11 }}>{t("nipt.reports.pendingReview")}</Text>
        );
      },
    },
    {
      title: "实验链", key: "lineage", width: 118, fixed: "right" as const,
      render: (_: any, r: any) => (r.sample ? chainCell(r.sample) : "—") },
    { title: t("nipt.samples.status"), dataIndex: "status", width: 80, fixed: "right" as const,
      render: (v: string) => <Tag color={STATUS_COLOR[v] || "default"}>{STATUS_LABEL_TL[v] || v}</Tag>,
    },
  ];

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
        <Title level={4} style={{ margin: 0 }}>{t("nipt.reports.title")}</Title>
        <Space>
          <Text type="secondary">
            批次 {batches.length} · 报告 {batches.reduce((a: number, b: any) => a + (b.total || 0), 0)}
            {" "}| {t("nipt.reports.reviewedCount")}: {batches.reduce((a: number, b: any) => a + (b.reviewed || 0) + (b.released || 0), 0)}
            {" "}| {t("nipt.reports.publishedCount")}: {batches.reduce((a: number, b: any) => a + (b.released || 0), 0)}
          </Text>
          <Button icon={<ReloadOutlined />} onClick={() => loadBatches(selectedBatchNumber)} loading={batchLoading || loading}>{t("nipt.reports.refresh")}</Button>
        </Space>
      </div>

      <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
        {/* 左：生信批次（只列有报告的批次） */}
        <Card size="small"
          title={sidebarCollapsed ? undefined : `报告批次（${batches.length}）`}
          extra={<Button type="text" size="small"
            title={sidebarCollapsed ? "展开批次列表" : "收起批次列表"}
            icon={sidebarCollapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setSidebarCollapsed(!sidebarCollapsed)} />}
          style={{ width: sidebarCollapsed ? 48 : 470, flexShrink: 0, transition: "width 0.25s", overflow: "hidden" }}
          bodyStyle={{ padding: 0, maxHeight: "calc(100vh - 230px)", overflowY: "auto" }}>
          {!sidebarCollapsed && (
            <Table size="small" rowKey="batch_number" columns={batchColumns} dataSource={batches}
              loading={batchLoading} pagination={false} bordered
              locale={{ emptyText: "暂无有报告的生信批次（生信批次「完成本步」后自动建报告）" }}
              onRow={(r: any) => ({
                onClick: () => openBatch(r.batch_number),
                style: { cursor: "pointer", background: selectedBatchNumber === r.batch_number ? "#e6f4ff" : undefined },
              })} />
          )}
        </Card>

        {/* 右：该批次报告 + 批次复核/验证 */}
        <div style={{ flex: 1, minWidth: 0 }}>
          <Card size="small"
            title={<Space wrap>
              <FileWordOutlined /> 报告批次 <Text code>{selectedBatchNumber || "—"}</Text>
              {curBatch && (curBatch.chips || []).map((c: string) => (
                <Tag key={c} color="geekblue">chip {c}</Tag>
              ))}
              {curBatch ? <Tag color="blue">共 {curBatch.total} 份</Tag> : null}
            </Space>}
            extra={<Space wrap>
              <Button size="small" icon={<DownloadOutlined />} onClick={downloadBatchZip} disabled={!selectedBatchNumber}>
                打包下载
              </Button>
              {selectedRowKeys.length > 0 && (
                <Button type="primary" size="small" onClick={() => setBatchFillOpen(true)} disabled={selectedBcc.length === 0}>
                  {t("nipt.reports.batchFillSendId")} ({selectedBcc.length} BCC)
                </Button>
              )}
            </Space>}>
            {!selectedBatchNumber ? (
              <Empty description="请选择左侧批次" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              <>
                {curBatch && curBatch.missing > 0 && (
                  <Alert type="warning" showIcon style={{ marginBottom: 8 }}
                    message={`本批次缺报告 ${curBatch.missing} 份（应出 ${curBatch.eligible} 份，库里有 ${curBatch.total} 份）`}
                    description="生信 QC 失败 / 已拒收的样本不会出报告。如需补建，请到生信分析批次页处理后重新「完成本步」。"
                    action={<Button size="small" onClick={() => { window.location.href = "/nipt/bioinformatics"; }}>去生信分析</Button>} />
                )}

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8, flexWrap: "wrap", gap: 8 }}>
                  <Space wrap>
                    <Text>报告: <b>{reports.length}</b></Text>
                    <Text type="secondary">待复核: <b>{batchCounts.draft}</b></Text>
                    <Text>待验证: <b>{batchCounts.reviewed}</b></Text>
                    <Text>已发布: <b>{batchCounts.released}</b></Text>
                    {selectedRowKeys.length > 0 && <Tag color="blue">已选 {selectedRowKeys.length}</Tag>}
                    {selectedNonBcc.length > 0 && (
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        {selectedNonBcc.length} non-BCC sample(s) will be skipped during send-id fill
                      </Text>
                    )}
                  </Space>
                  <Card size="small" style={{ background: "#fafafa" }} bodyStyle={{ padding: "4px 8px" }}>
                    <Descriptions size="small" column={3}>
                      <Descriptions.Item label={t("nipt.reports.workflowGuide")}>
                        <Tag color="blue">{t("nipt.reports.reviewGuide1")}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label={t("nipt.reports.verifyGuide")}>
                        <Tag color="purple">{t("nipt.reports.reviewGuide2")}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label={t("nipt.reports.reviewer")}>
                        <Text code>{t("nipt.reports.reviewerList")}</Text>
                      </Descriptions.Item>
                    </Descriptions>
                  </Card>
                </div>

                <Table
                  rowKey="id"
                  rowSelection={{
                    selectedRowKeys,
                    onChange: (keys: any) => setSelectedRowKeys(keys as string[]),
                  }}
                  dataSource={reports}
                  columns={columns}
                  loading={loading}
                  size="small"
                  scroll={{ x: 5200 }}
                  pagination={{ pageSize: 30, showTotal: t => `Total ${t}` }}
                  bordered
                  components={{
                    header: {
                      cell: (props: any) => (
                        <th {...props} style={{ ...props.style, background: "#fafafa", fontWeight: 600, fontSize: 11, padding: "4px 6px", whiteSpace: "nowrap" }} />
                      ),
                    },
                  }}
                />

                {/* 批次签名栏：勾选优先，未勾选＝整批 */}
                <Card size="small" style={{ marginTop: 12, background: "#f6ffed", borderColor: "#b7eb8f" }} bodyStyle={{ padding: 10 }}>
                  <Space wrap size={14} align="center">
                    <Text strong>批次操作</Text>
                    <Space size={4}>
                      <Text type="secondary">复核人</Text>
                      <Select size="small" style={{ width: 118 }} placeholder="复核人"
                        value={batchReviewer || undefined} onChange={setBatchReviewer} options={REVIEWERS} />
                    </Space>
                    <Space size={4}>
                      <Text type="secondary">验证人</Text>
                      <Select size="small" style={{ width: 118 }} placeholder="验证人"
                        value={batchVerifier || undefined} onChange={setBatchVerifier} options={REVIEWERS} />
                    </Space>
                    <Input.Password size="small" style={{ width: 160 }} placeholder={t("nipt.reports.enterPassword")}
                      value={batchPassword} onChange={e => setBatchPassword(e.target.value)} />
                    <Button type="primary" size="small" icon={<CheckCircleOutlined />} loading={batchBusy}
                      onClick={() => doBatch("review")}>复核{selectedRowKeys.length ? `(${selectedRowKeys.length})` : "整批"}</Button>
                    <Button size="small" icon={<SafetyCertificateOutlined />} loading={batchBusy}
                      onClick={() => doBatch("verify")}>验证{selectedRowKeys.length ? `(${selectedRowKeys.length})` : "整批"}</Button>
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      勾选行＝只处理勾选、不勾选＝整批；复核只处理 DRAFT，验证只处理 REVIEWED（其余跳过并列清单）
                    </Text>
                  </Space>
                </Card>
              </>
            )}
          </Card>
        </div>
      </div>

      {/* Review Modal */}
      <Modal
        title={t("nipt.reports.reviewTitle")}
        open={reviewModal.open}
        onOk={handleReview}
        onCancel={() => { setReviewModal({ open: false, reportId: "" }); setReviewer(""); setPassword(""); }}
        confirmLoading={submitting}
        okText={t("nipt.reports.confirmReview")}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <div>
            <Text strong>{t("nipt.reports.reviewer")}</Text>
            <Select
              style={{ width: "100%", marginTop: 4 }}
              placeholder={t("nipt.reports.selectReviewer")}
              options={REVIEWERS}
              value={reviewer || undefined}
              onChange={setReviewer}
            />
          </div>
          <div>
            <Text strong>{t("nipt.reports.password")}</Text>
            <Input.Password
              style={{ marginTop: 4 }}
              placeholder={t("nipt.reports.enterPassword")}
              value={password}
              onChange={e => setPassword(e.target.value)}
              onPressEnter={handleReview}
            />
          </div>
        </Space>
      </Modal>

      {/* Verify Modal */}
      <Modal
        title={t("nipt.reports.verifyTitle")}
        open={verifyModal.open}
        onOk={handleVerify}
        onCancel={() => { setVerifyModal({ open: false, reportId: "" }); setVerifier(""); setPassword(""); }}
        confirmLoading={submitting}
        okText={t("nipt.reports.confirmVerify")}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <div>
            <Text strong>{t("nipt.reports.verifier")}</Text>
            <Select
              style={{ width: "100%", marginTop: 4 }}
              placeholder={t("nipt.reports.selectVerifier")}
              options={REVIEWERS}
              value={verifier || undefined}
              onChange={setVerifier}
            />
          </div>
          <div>
            <Text strong>{t("nipt.reports.password")}</Text>
            <Input.Password
              style={{ marginTop: 4 }}
              placeholder={t("nipt.reports.enterPassword")}
              value={password}
              onChange={e => setPassword(e.target.value)}
              onPressEnter={handleVerify}
            />
          </div>
        </Space>
      </Modal>

      {/* Batch Fill Modal */}
      <Modal
        title={t("nipt.reports.batchFillSendId")}
        open={batchFillOpen}
        onOk={handleBatchFill}
        onCancel={() => { setBatchFillOpen(false); setBatchFillSuffix(""); }}
        okText={t("nipt.reports.fillGenerate")}
        width={650}
      >
        <div style={{ marginBottom: 12 }}>
          <Text strong>{t("nipt.reports.selectedBccSamples")}: {selectedBcc.length}</Text>
        </div>
        {/* Preview list */}
        <div style={{ maxHeight: 260, overflow: "auto", marginBottom: 16, background: "#fafafa", padding: 8, borderRadius: 4 }}>
          <table style={{ width: "100%", fontSize: 12 }}>
            <thead>
              <tr>
                <th style={{ textAlign: "left", padding: "2px 6px" }}>VG ID</th>
                <th style={{ textAlign: "left", padding: "2px 6px" }}>{t("nipt.samples.name")}</th>
              </tr>
            </thead>
            <tbody>
              {selectedBcc.map(r => (
                <tr key={r.id}>
                  <td style={{ padding: "2px 6px" }}><Text code style={{ fontSize: 11 }}>{r.sample_vg_id || "—"}</Text></td>
                  <td style={{ padding: "2px 6px" }}>{r.patient_name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <Text strong>{t("nipt.reports.suffixFormat")}</Text>
          <Text type="secondary" style={{ display: "block", marginBottom: 8, fontSize: 11 }}>
            VGNPT&#123;A/B/P&#125;TLBCC&#123;YYMMDD&#125;<b>[suffix]</b> {" "}
            e.g. A250 → A250, A251, A252...
          </Text>
        </div>
        <Input
          placeholder="e.g. A250 or B008"
          value={batchFillSuffix}
          onChange={e => setBatchFillSuffix(e.target.value)}
          onPressEnter={handleBatchFill}
          style={{ width: 280 }}
          autoFocus
        />
      </Modal>

      <Modal
        open={!!chainModal}
        onCancel={() => setChainModal(null)}
        footer={null}
        width={620}
        title="实验链（按样本追溯）"
      >
        {chainModal && chainModal.detail}
      </Modal>

      {/* 2026-12-15：报告操作记录（谁 / 何时 / 改了什么） */}
      <Drawer
        title={`${t("nipt.reports.logsTitle")} — ${logDrawer.report?.report_number || ""}`}
        width={560}
        open={logDrawer.open}
        onClose={() => setLogDrawer({ open: false, report: null, logs: [], loading: false })}
      >
        {logDrawer.loading ? (
          <div style={{ textAlign: "center", padding: 40 }}><Spin /></div>
        ) : logDrawer.logs.length === 0 ? (
          <Empty description={t("nipt.reports.logsEmpty")} />
        ) : (
          <Timeline
            items={logDrawer.logs.map((lg: any) => {
              const meta = LOG_ACTION[lg.action] || { label: lg.action, color: "gray" };
              const changes = lg.changes || {};
              const keys = Object.keys(changes);
              return {
                color: meta.color,
                children: (
                  <div style={{ marginBottom: 4 }}>
                    <Space size={8} wrap>
                      <Tag color={meta.color}>{meta.label}</Tag>
                      <Text style={{ fontSize: 12 }}>{dayjs(lg.timestamp).format("YYYY-MM-DD HH:mm:ss")}</Text>
                    </Space>
                    <div style={{ fontSize: 12, marginTop: 2 }}>
                      <Text strong>{lg.user_email || t("nipt.reports.logsSystem")}</Text>
                    </div>
                    {keys.length > 0 && (
                      <div style={{ marginTop: 4 }}>
                        {(Object.entries(changes) as [string, any][]).map(([field, v]) => (
                          <div key={field} style={{ fontSize: 12, lineHeight: "20px" }}>
                            <Text code style={{ fontSize: 11 }}>{field}</Text>
                            {" : "}
                            <Text type="secondary" delete={!!v?.old}>{String(v?.old ?? "") || "—"}</Text>
                            {" → "}
                            <Text strong>{String(v?.new ?? "") || "—"}</Text>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ),
              };
            })}
          />
        )}
      </Drawer>
    </div>
  );
}