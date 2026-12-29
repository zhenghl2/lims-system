import { useEffect, useState, useCallback, useRef } from "react";
import { Table, Button, Tag, Modal, Form, Input, DatePicker, Select, InputNumber, Space, Typography, message, Popconfirm, Switch, Popover, Checkbox, Image, Tooltip, Alert } from "antd";
import { PlusOutlined, DeleteOutlined, ReloadOutlined, UploadOutlined, SettingOutlined, DownloadOutlined } from "@ant-design/icons";
import { Upload } from "antd";
import * as XLSX from "xlsx";
import dayjs from "dayjs";
import { samplesApi } from "../api";
import SampleTimelineModal from "../components/SampleTimelineModal";
import { useTranslation } from "../i18n/useTranslation";

const { Title, Text } = Typography;
const { TextArea } = Input;

const STATUS_MAP: Record<string, string> = {
  DRAFT: "default",
  REGISTERED: "default", RECEIVING: "blue", RECEIVED: "blue",
  IN_PROCESS: "orange", ACCEPTED: "blue", PLASMA_SEPARATED: "lime",
  EXTRACTION: "cyan", LIBRARY_PREP: "blue", POOLING: "geekblue",
  SEQUENCING: "purple", BIOINFORMATICS: "magenta",
  TESTING: "orange", ANALYZING: "orange",
  COMPLETED: "green", REPORTED: "purple",
  REJECTED: "red",
};

// 2026-12-08：派生阶段（后端 derived_stage）→ 既有状态键，复用翻译与配色
const DERIVED_TO_STATUS: Record<string, string> = {
  PLASMA_SEPARATED: "PLASMA_SEPARATED",
  EXTRACTION: "EXTRACTION",
  LIBRARY: "LIBRARY_PREP",
  POOLING: "POOLING",
  SEQUENCING: "SEQUENCING",
  BIOINFO: "BIOINFORMATICS",
  COMPLETED: "COMPLETED",
  REPORTED: "REPORTED",
  REJECTED: "REJECTED",
};

// Module-level (kept for reference, use STATUS_LABEL_TL in component)

// 档位口径：与后端 samples/views.py(388-395) 及巴西导入 xlsx_extract.py 对齐
//   Basic     → panel NIPT      （NIPT Basic      基础版）
//   Plus      → panel NIPT_PLUS （NIPT Plus       增强版；Pooling 投入量 ×2.5，见 utils/badge.ts）
//   Basic All → panel NIPT_FULL （NIPT Basic-All  全项版）
const TEST_OPTIONS = [
  { label: "NIPT Basic", value: "Basic" },
  { label: "NIPT Basic-All", value: "Basic All" },
  { label: "NIPT Plus", value: "Plus" },
];
const TEST_OPTION_PANEL: Record<string, string> = {
  Basic: "NIPT", Plus: "NIPT_PLUS", "Basic All": "NIPT_FULL",
};
// 列表显示用：兼容 label 形式与历史 code 形式（NIPT/NIPT_PLUS/NIPT_FULL）
const TEST_OPTION_LABELS: Record<string, string> = {
  Basic: "NIPT Basic", NIPT: "NIPT Basic",
  Plus: "NIPT Plus", NIPT_PLUS: "NIPT Plus",
  "Basic All": "NIPT Basic-All", NIPT_FULL: "NIPT Basic-All",
};

const SOURCE_OPTIONS = [
  { label: "中国香港", value: "中国香港" },
  { label: "BCC (泰国)", value: "BCC" },
  { label: "巴西万基", value: "巴西万基" },
  { label: "韩国", value: "韩国" },
  { label: "西班牙代理", value: "西班牙代理" },
  { label: "西班牙巴塞罗那经销商", value: "西班牙巴塞罗那经销商" },
  { label: "CYJ印度", value: "CYJ印度" },
  { label: "CYJ澳洲", value: "CYJ澳洲" },
  { label: "CYJ秘鲁", value: "CYJ秘鲁" },
  { label: "CYJ美国", value: "CYJ美国" },
  { label: "CYJ西班牙", value: "CYJ西班牙" },
  { label: "CYJ加纳", value: "CYJ加纳" },
  { label: "CYJ马来西亚", value: "CYJ马来西亚" },
  { label: "CYJ德语", value: "CYJ德语" },
  { label: "CYJ法语", value: "CYJ法语" },
  { label: "CYJ意大利语", value: "CYJ意大利语" },
  { label: "英文", value: "英文" },
  { label: "YLH西班牙bygens", value: "YLH西班牙bygens" },
  { label: "YLH西班牙LABGENETICS", value: "YLH西班牙LABGENETICS" },
  { label: "YLH墨西哥经销商", value: "YLH墨西哥经销商" },
  { label: "YLH新加坡经销商", value: "YLH新加坡经销商" },
  { label: "Other (custom)", value: "" },
];

const ALL_COLUMNS: Array<{key:string;title:string;dataIndex:string;width:number;visible:boolean;ellipsis?:boolean;render?:(v:any, r?:any)=>React.ReactNode}> = [
  { key: "source", title: "Sample Source",dataIndex: "sample_source", visible: true, width: 100, render: (v: string) => v === "巴西" ? "巴西万基" : (v || "-") },
  { key: "test_option", title: "Test Option", dataIndex: "test_option", visible: true, width: 100, render: (v: string) => TEST_OPTION_LABELS[v] || v || "-" },
  { key: "external_id", title: "Accessioning ID", dataIndex: "external_id", visible: true, width: 140, ellipsis: true, render: (v: string) => v ? <Tooltip title={v}><span style={{ cursor: "default" }}>{v}</span></Tooltip> : "-" },
  // 2026-11-12：加急（送检表 WD/Remarks 写 10/11 DIAS ÚTEIS）
  { key: "urgent", title: "加急", dataIndex: "is_urgent", visible: true, width: 60, render: (v: boolean) => v ? <Tag color="red" style={{fontSize:11}}>加急</Tag> : "-" },
  { key: "collection_date", title: "Collection Date", dataIndex: "collection_date", visible: true, width: 110, render: (v: string) => v || "-" },
  { key: "acceptance_date", title: "Acceptance Date", dataIndex: "acceptance_date", visible: true, width: 110, render: (v: string) => v || "-" },
  { key: "physician", title: "Physician", dataIndex: "physician", visible: true, width: 100, render: (v: string, r: any) => r?.ordering_physician || v || "-" },
  { key: "patient_id", title: "Patient ID", dataIndex: "id_card", visible: true, width: 160, render: (v: string) => v || "-" },
  { key: "patient_name", title: "Name", dataIndex: "patient_name", visible: true, width: 100, ellipsis: true, render: (v: string) => v ? <Tooltip title={v}><span style={{ cursor: "default" }}>{v}</span></Tooltip> : "-" },
  { key: "patient_dob", title: "DOB", dataIndex: "patient_dob", visible: true, width: 100, render: (v: string) => v || "-" },
  { key: "age", title: "Age", dataIndex: "age", visible: true, width: 60 },
  { key: "gestational_weeks", title: "Gest. Weeks", dataIndex: "gestational_weeks", visible: true, width: 80, render: (v: number) => v || "-" },
  { key: "report_code", title: "Report Code", dataIndex: "report_code", visible: true, width: 140, render: (v: string) => v || "-" },
  { key: "send_report_id", title: "Send Report ID", dataIndex: "send_report_id", visible: true, width: 120, render: (v: string) => v || "-" },
  { key: "lmp", title: "Last Menstrual Period", dataIndex: "last_menstrual_period", visible: true, width: 130, render: (v: string) => v || "-" },
  { key: "hospital", title: "Hospital/Clinic", dataIndex: "ordering_facility", visible: true, width: 130, render: (v: string) => v || "-" },
  { key: "plasma_count", title: "Plasma", dataIndex: "plasma_count", visible: true, width: 55, render: (v: number) => v ?? "-" },
  { key: "plasma_remaining", title: "Remain", dataIndex: "plasma_remaining", visible: true, width: 55, render: (v: number) => v ?? "-" },
  { key: "retest_flag", title: "Retest", dataIndex: "retest_flag", visible: true, width: 55, render: (v: string) => v ? <Tag color="orange" style={{ fontSize: 11 }}>{v}</Tag> : "-" },
  { key: "retest_reason", title: "Retest Reason", dataIndex: "retest_reason", visible: true, width: 120, render: (v: string) => v || "-" },
  { key: "recollected_from", title: "Recollected From", dataIndex: "recollected_from_vg_id", visible: true, width: 110, render: (v: string) => v ? <Tag color="purple" style={{ fontSize: 11 }}>← {v}</Tag> : "-" },
  { key: "twins", title: "Twin", dataIndex: "multiple_gestation", visible: true, width: 60, render: (v: boolean) => v ? <Tag color="orange">Twin</Tag> : <Tag color="green">Single</Tag> },
  { key: "ivf", title: "IVF", dataIndex: "ivf_status", visible: true, width: 60, render: (v: boolean) => v ? <Tag color="purple">IVF</Tag> : "No" },
  { key: "preg_history", title: "Preg. History", dataIndex: "pregnancy_history", visible: true, width: 100, render: (_v: string, r: any) => r.pregnancy_history || r.clinical_diagnosis || "-" },
  { key: "diagnosis", title: "Diagnosis", dataIndex: "clinical_diagnosis", visible: true, width: 130, render: (v: string) => v || "-" },
  { key: "extra_info", title: "额外信息", dataIndex: "extra_info", visible: true, width: 160, ellipsis: true, render: (v: string) => v ? <Tooltip title={v}><span style={{ cursor: "default" }}>{v}</span></Tooltip> : "-" },
  { key: "registration_time", title: "Registration Time", dataIndex: "created_at", visible: true, width: 150, render: (v: string) => v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "-" },
  { key: "image", title: "Image", dataIndex: "image", visible: true, width: 70, render: (v: string) => v ? <Image src={v} width={50} height={50} style={{ objectFit: "cover", borderRadius: 4 }} preview /> : "-" },
  { key: "fedex", title: "FedEx No.", dataIndex: "fedex_no", visible: true, width: 120, render: (v: string) => v || "-" },
  { key: "price", title: "Price", dataIndex: "price", visible: true, width: 80, render: (v: string) => v || "-" },
  { key: "sinal", title: "Sinal", dataIndex: "sinal", visible: true, width: 80, render: (v: string) => v || "-" },
  { key: "balance", title: "Balance", dataIndex: "balance", visible: true, width: 80, render: (v: string) => v || "-" },
  { key: "gender_info", title: "Gender Info", dataIndex: "gender_info", visible: true, width: 100, render: (v: string) => v || "-" },
  { key: "report_due_date", title: "Report Due Date", dataIndex: "report_due_date", visible: true, width: 120, render: (v: string) => v || "-" },
  { key: "report_date", title: "Report Date", dataIndex: "report_date", visible: true, width: 110, render: (v: string) => v || "-" },
  { key: "zscore_21", title: "Z21", dataIndex: "zscore_21", visible: true, width: 70, render: (v: number) => v?.toFixed(3) || "-" },
  { key: "zscore_18", title: "Z18", dataIndex: "zscore_18", visible: true, width: 70, render: (v: number) => v?.toFixed(3) || "-" },
  { key: "zscore_13", title: "Z13", dataIndex: "zscore_13", visible: true, width: 70, render: (v: number) => v?.toFixed(3) || "-" },
  { key: "t21", title: "T21", dataIndex: "t21", visible: true, width: 60 },
  { key: "t18", title: "T18", dataIndex: "t18", visible: true, width: 60 },
  { key: "t13", title: "T13", dataIndex: "t13", visible: true, width: 60 },
  { key: "xo", title: "XO", dataIndex: "xo", visible: true, width: 55 },
  { key: "xxx", title: "XXX", dataIndex: "xxx", visible: true, width: 55 },
  { key: "xxy", title: "XXY", dataIndex: "xxy", visible: true, width: 55 },
  { key: "xyy", title: "XYY", dataIndex: "xyy", visible: true, width: 55 },
  { key: "all_chrom", title: "All Chrom", dataIndex: "all_chrom", visible: true, width: 55 },
  { key: "fetal_fraction", title: "FF%", dataIndex: "fetal_fraction", visible: true, width: 55, render: (v: number) => v ? `${v}%` : "-" },
  { key: "experiment_history", title: "Exp. History", dataIndex: "experiment_history", visible: true, width: 90,
    render: (v: any[]) => {
      if (!v || v.length === 0) return "-";
      const popoverContent = <div style={{ maxWidth: 380, maxHeight: 300, overflow: "auto", fontSize: 12 }}>
        {v.map((h: any, i: number) => (
          <div key={i} style={{ marginBottom: 6, padding: "4px 6px", background: h.action === "RETEST" ? "#fff7e6" : h.action === "RECOLLECTED" ? "#f9f0ff" : "#fff1f0", borderRadius: 4, border: "1px solid #f0f0f0" }}>
            {h.action === "RETEST" && <Tag color="orange" style={{ fontSize: 10, marginRight: 4 }}>{h.retest_flag}</Tag>}
            {h.action === "RECOLLECTED" && <Tag color="purple" style={{ fontSize: 10, marginRight: 4 }}>重采</Tag>}
            {!h.action && <Tag color="red" style={{ fontSize: 10, marginRight: 4 }}>FAIL</Tag>}
            <span style={{ fontWeight: 500 }}>{h.rejection_reason || h.reason || h.retest_reason || h.action}</span>
            {h.run_number && <div style={{ color: "#888", fontSize: 10 }}>Run: {h.run_number}</div>}
            {h.timestamp && <div style={{ color: "#aaa", fontSize: 10 }}>{dayjs(h.timestamp).format("MM-DD HH:mm")}</div>}
          </div>
        ))}
      </div>;
      return <Popover content={popoverContent} trigger="hover"><Tag color="blue" style={{ cursor: "pointer" }}>{v.length} 🔍</Tag></Popover>;
    },
  },
  { key: "gender", title: "Sex", dataIndex: "gender", visible: true, width: 55 },
  { key: "other", title: "Other", dataIndex: "other", visible: true, width: 100, render: (v: string) => v || "-" },
];

export default function NiptSamples() {
  const { t } = useTranslation();
  const STATUS_LABEL_TL: Record<string, string> = {
    DRAFT: t("nipt.dashboard.draft"),
    PRE_PROCESSING: t("nipt.common.preProcessing"),
    REGISTERED: t("nipt.dashboard.registered"),
    RECEIVING: t("nipt.dashboard.registered"),
    RECEIVED: t("nipt.dashboard.received"),
    IN_PROCESS: t("nipt.common.plasmaSeparatedStatus"),
    ACCEPTED: t("nipt.dashboard.registered"),
    PLASMA_SEPARATED: t("nipt.common.plasmaSeparatedStatus"),
    EXTRACTION: t("nipt.common.extractionStatus"),
    LIBRARY_PREP: t("nipt.common.libraryPrepStatus"),
    POOLING: t("nipt.common.poolingStatus"),
    SEQUENCING: t("nipt.common.sequencingStatus"),
    BIOINFORMATICS: t("nipt.common.bioinformaticsStatus"),
    TESTING: t("nipt.dashboard.registered"),
    ANALYZING: t("nipt.dashboard.registered"),
    COMPLETED: t("nipt.dashboard.completed"),
    REPORTED: t("nipt.dashboard.reported"),
    REJECTED: t("nipt.dashboard.rejected"),
  };
  // D1：状态下拉 = 派生阶段（与状态列同口径）；已登记等未进实验的样本仍按业务状态筛。
  // value 用派生口径的 code（LIBRARY / BIOINFO），后端 STAGE_CODES 与之对齐。
  const STATUS_FILTER_OPTIONS = [
    { value: "", label: "All Statuses" },
    { value: "PLASMA_SEPARATED", label: t("nipt.common.plasmaSeparatedStatus") },
    { value: "EXTRACTION", label: t("nipt.common.extractionStatus") },
    { value: "LIBRARY", label: t("nipt.common.libraryPrepStatus") },
    { value: "POOLING", label: t("nipt.common.poolingStatus") },
    { value: "SEQUENCING", label: t("nipt.common.sequencingStatus") },
    { value: "BIOINFO", label: t("nipt.common.bioinformaticsStatus") },
    { value: "COMPLETED", label: t("nipt.dashboard.completed") },
    { value: "REPORTED", label: t("nipt.dashboard.reported") },
    { value: "REJECTED", label: t("nipt.dashboard.rejected") },
    { value: "REGISTERED", label: t("nipt.dashboard.registered") },
  ];
  const [data, setData] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [vgIdFilter, setVgIdFilter] = useState("");
  const [acceptanceDateFilter, setAcceptanceDateFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(() => {
    const saved = localStorage.getItem('nipt_samples_pageSize');
    return saved ? parseInt(saved) : 20;
  });
  const [modalOpen, setModalOpen] = useState(false);
  const [batchMode, setBatchMode] = useState(false);
  const [batchText, setBatchText] = useState("");
  const [batchUploadMode, setBatchUploadMode] = useState<"paste" | "upload">("paste");
  const [fileModalOpen, setFileModalOpen] = useState(false);
  const [fileSource, setFileSource] = useState("泰国");
  const [fileList, setFileList] = useState<any[]>([]);
  const [fileMsg, setFileMsg] = useState("");
  const [fedexNo, setFedexNo] = useState("");
  const [importing, setImporting] = useState(false);
  const [resultModalOpen, setResultModalOpen] = useState(false);
  const [importResult, setImportResult] = useState<any>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [colConfig, setColConfig] = useState(ALL_COLUMNS.map(c => ({...c})));
  const [form] = Form.useForm();
  const [editingKey, setEditingKey] = useState<string>("");

  const columnKeyMap: Record<string, string> = {
    source: "sampleSource", test_option: "testOption", external_id: "accessioningId",
    collection_date: "collectionDate", acceptance_date: "acceptanceDate",
    physician: "physician", patient_id: "patientId", patient_name: "name",
    patient_dob: "dob", age: "age", gestational_weeks: "gestWeeks",
    report_code: "reportCode", send_report_id: "sendReportId",
    lmp: "lastMenstrualPeriod", hospital: "hospital", twins: "twin",
    ivf: "ivf", pregnancy_history: "pregHistory", diagnosis: "diagnosis",
    fedex: "fedexNo", price: "price", sinal: "sinal", balance: "balance", gender_info: "genderInfo", report_due_date: "reportDueDate", report_date: "reportDate", all_chrom: "allChrom", fetal_fraction: "ffPercent",
    gender: "sex", other: "other", registration_time: "registrationTime", image: "image",
  };
  const visibleCols = colConfig.filter(c => c.visible).map(c => ({
    ...c,
    title: columnKeyMap[c.key] ? t(`nipt.samples.${columnKeyMap[c.key]}`) : c.title,
    // Override preg_history render for i18n
    ...(c.key === "preg_history" ? { render: (_v: string, r: any) => r.pregnancy_history || t("nipt.samples.none") } : {}),
  }));
  const columns = [
    { key: "sample_id", title: t("nipt.samples.sampleId"), dataIndex: "sample_id", visible: true, width: 170, ellipsis: true, render: (v: string) => v ? <Tooltip title={v}><span style={{ cursor: "default" }}>{v}</span></Tooltip> : "-" },
    { key: "vg_id", title: t("nipt.samples.vgId"), dataIndex: "vg_id", visible: true, width: 100, render: (v: string) => v || <Text type="secondary">-</Text> },
    ...visibleCols,
    { key: "status", title: t("nipt.samples.status"), dataIndex: "status", visible: true, width: 200, fixed: "right" as const, render: (v: string, r: any) => {
      const reason = r.rejection_reason || "";
      return (
        <span>
          {(() => {
            // 2026-12-08：优先显示「派生真实阶段」（只读派生，不写 Sample.status）
            const ds: string = r.derived_stage || "";
            const vk = ds ? (DERIVED_TO_STATUS[ds] || ds) : v;
            const label = STATUS_LABEL_TL[vk] || r.derived_stage_label || vk;
            return <Tag color={STATUS_MAP[vk] || "default"}>{label}</Tag>;
          })()}
          {r.failed_step ? (
            <Tooltip title={r.failure_note || "该步骤 QC 未通过"}>
              <Tag color="red" style={{ fontSize: 10 }}>
                失败·{r.failed_step_label || r.failed_step}
              </Tag>
            </Tooltip>
          ) : null}
          {v === "REJECTED" && reason ? <Tag color="red" style={{ fontSize: 10, maxWidth: 150 }} title={reason}>{reason}</Tag> : null}
        </span>
      );
    } },


    { key: "actions", title: "", width: 290, fixed: "right" as const,
      render: (_: any, record: any) => (
        <Space size={2} wrap>
          {/* 🆕 重做：有剩余血浆 → 复用血浆重新排队 */}
          {(record.status === "REJECTED" || !!record.failed_step) && record.plasma_remaining > 0 && (
            <Popconfirm
              title={<div style={{ maxWidth: 300 }}><div>确认重做此样本？</div><div style={{ fontSize: 12, color: "#666", marginTop: 6 }}>
                {record.failed_step ? <><span>失败步骤: <b>{record.failed_step_label || record.failed_step}</b></span><br/><span>原因: {record.failure_note || "-"}</span><br/></> : null}
                剩余血浆: <b>{record.plasma_remaining}</b> 份 → 重做后 <b>{record.plasma_remaining - 1}</b> 份<br/>
                样本回到「血浆已分离」，需重新提取
              </div></div>}
              onConfirm={() => handleRedo(record.id)}
              okText="重做"
            >
              <Button size="small" type="primary" ghost icon={<ReloadOutlined />}>重做</Button>
            </Popconfirm>
          )}
          {/* 🆕 重采 */}
          {(record.status === "REJECTED" || !!record.failed_step) && (
            <Button
              size="small"
              style={{ borderColor: "#722ed1", color: "#722ed1" }}
              onClick={() => setRecollectTarget(record)}
            >
              🩸 重采
            </Button>
          )}

          {/* 🆕 实验记录：各步批次/QC/操作人 + 失败时重做/重采（2026-12-08） */}
          <Button
            size="small"
            danger={!!record.failed_step}
            type={record.failed_step ? "primary" : "default"}
            onClick={() => setTimelineId(record.id)}
          >
            📋 {record.failed_step ? `实验记录 · ${record.failed_step_label || record.failed_step}失败` : "实验记录"}
          </Button>

          <Popconfirm title={t("nipt.samples.delete")} onConfirm={() => handleDelete(record.id)}>
            <Button size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  // Override Diagnosis render to translate "否" → None/Nenhum
  const diagCol = columns.find((c: any) => c.key === "diagnosis");
  if (diagCol) diagCol.render = (v: string) => v === "否" ? t("nipt.samples.none") : (v || "-");

  // Patch send_report_id for inline editing (double-click row to edit)
  const sendReportCol = columns.find((c: any) => c.key === "send_report_id");
  if (sendReportCol) {
    // @ts-ignore — override render with record-aware inline editor
    sendReportCol.render = (v: string, record: any) =>
      record.id === editingKey
        ? <Input size="small" defaultValue={v} autoFocus
            onPressEnter={(e: any) => saveCell(record.id, "send_report_id", e.target.value)}
            onBlur={(e: any) => saveCell(record.id, "send_report_id", e.target.value)}
            style={{ width: 100 }} />
        : (v || "-");
  }

  // Patch acceptance_date for inline editing
  const acceptDateCol = columns.find((c: any) => c.key === "acceptance_date");
  if (acceptDateCol) {
    // @ts-ignore
    acceptDateCol.render = (v: string, record: any) =>
      record.id === editingKey
        ? <DatePicker size="small" defaultValue={v ? dayjs(v) : dayjs()} autoFocus
            onChange={(d: any) => {
            if (d) {
              const dateStr = d.format("YYYY-MM-DD");
              saveCell(record.id, "acceptance_date", dateStr);
              // Auto-compute report_due_date for BCC: acceptance + 10 days
              if (record.sample_source === "BCC") {
                const dueStr = d.add(10, "day").format("YYYY-MM-DD");
                setData(prev => prev.map(item => item.id === record.id ? { ...item, report_due_date: dueStr } : item));
                samplesApi.update(record.id, { report_due_date: dueStr }).catch(() => {});
              }
            }
          }}
            style={{ width: 110 }} format="YYYY-MM-DD" />
        : (v || <Text type="secondary">-</Text>);
  }

  const toggleCol = (key: string) => {
    setColConfig(prev => prev.map(c => c.key === key ? { ...c, visible: !c.visible } : c));
  };

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const params: Record<string, unknown> = { page, page_size: pageSize, panel: "NIPT,NIPT_PLUS,NIPT_FULL" };
      if (search) params.search = search;
      if (statusFilter) params.status = statusFilter;
      if (vgIdFilter) params.vg_id = vgIdFilter;
      if (acceptanceDateFilter) params.acceptance_date = acceptanceDateFilter;
      if (sourceFilter) params.sample_source = sourceFilter;
      const res = await samplesApi.list(params);
      setData((res.data as any).results || res.data || []);
      setTotal((res.data as any).count || 0);
    } catch { message.error(t("nipt.common.failed")); } finally { setLoading(false); }
  }, [page, pageSize, search, statusFilter, vgIdFilter, acceptanceDateFilter, sourceFilter]);

  useEffect(() => { fetchData(); }, [fetchData]);

  const buildPayload = (values: any) => ({
    sample_type_code: "BLOOD",
    panel_code: values.panel || TEST_OPTION_PANEL[values.test_option] || "NIPT",
    test_option: values.test_option || "Basic",
    sample_source: values.source === "" ? values.source_other : values.source,
    external_id: values.external_id || "",
    vg_id: values.vg_id || "",
    collection_date: values.collection_date ? dayjs(values.collection_date).format("YYYY-MM-DD") : undefined,
    acceptance_date: values.acceptance_date ? dayjs(values.acceptance_date).format("YYYY-MM-DD") : undefined,
    physician: values.physician || "",
    id_card: values.id_card || "",
    patient_name: values.patient_name || "",
    patient_dob: values.patient_dob ? dayjs(values.patient_dob).format("YYYY-MM-DD") : undefined,
    age: values.age,
    gestational_weeks: values.gestational_weeks,
    report_code: values.vg_id || values.report_code || "",
    send_report_id: values.send_report_id || "",
    last_menstrual_period: values.last_menstrual_period ? dayjs(values.last_menstrual_period).format("YYYY-MM-DD") : undefined,
    ordering_facility: values.ordering_facility || "",
    multiple_gestation: values.multiple_gestation || false,
    ivf_status: values.ivf_status || false,
    pregnancy_history: values.pregnancy_history || "",
    clinical_diagnosis: values.clinical_diagnosis || "",
    extra_info: values.extra_info || "",
    fedex_no: values.fedex_no || "",
    price: values.price || "",
    sinal: values.sinal || "",
    balance: values.balance || "",
    gender_info: values.gender_info || "",
    report_due_date: values.report_due_date || "",
    report_date: values.report_date ? dayjs(values.report_date).format("YYYY-MM-DD") : undefined,
    recollected_from_vg_id: values.recollected_from_vg_id || "",
  });

  // 导入遇到重号：列出明细，由操作者决定「继续录入（重采）」或「保持跳过」
  const askImportDuplicates = (dups: any[], files: File[], source: string, fedex: string) => {
    if (!dups?.length) return;
    const preview = dups.slice(0, 8);
    Modal.confirm({
      title: `发现 ${dups.length} 条编号重复`,
      width: 560,
      content: (
        <div style={{ fontSize: 13 }}>
          <p style={{ marginBottom: 6 }}>以下编号已存在，<Text strong>默认跳过</Text>。要继续录入吗？</p>
          <ul style={{ paddingLeft: 18, marginBottom: 6 }}>
            {preview.map((d: any, i: number) => (
              <li key={i}>
                <Text code>{d.external_id}</Text>（{d.patient_name || "-"}）→ 已有 {d.existing?.sample_id || "-"} {d.existing?.patient_name || ""}
              </li>
            ))}
          </ul>
          {dups.length > preview.length && <p>…等共 {dups.length} 条</p>}
          <p style={{ color: "#d46b08", marginBottom: 0 }}>继续录入的将标记为「重采」样本（收样填 HN 编号时自动加 R1/R2）。</p>
        </div>
      ),
      okText: "继续录入（重采）",
      cancelText: "保持跳过",
      onOk: async () => {
        try {
          const fd = new FormData();
          fd.append("source", source);
          if (fedex.trim()) fd.append("fedex_no", fedex.trim());
          fd.append("allow_duplicates", "true");
          // 只补录用户选择继续的那几条（按外部编号），避免把第一遍已建好的再建一遍
          fd.append("force_external_ids", JSON.stringify(dups.map((x: any) => x.external_id).filter(Boolean)));
          files.forEach((f: File) => fd.append("files", f));
          const res = await samplesApi.registerFromPdf(fd);
          const dd: any = res.data || {};
          message.success(`已按重采录入 ${dd.created_count ?? 0} 条`);
          setImportResult(dd); setResultModalOpen(true);
          fetchData();
        } catch (err: any) {
          message.error(String(err?.response?.data?.error || err?.message || "继续录入失败"));
        }
      },
    });
  };

  const handleFileImport = async () => {
    if (fileList.length === 0) return;
    setImporting(true);
    try {
      const formData = new FormData();
      formData.append("source", fileSource);
      if (fedexNo.trim()) formData.append("fedex_no", fedexNo.trim());
      fileList.forEach((f: File) => formData.append("files", f));
      const result = await samplesApi.registerFromPdf(formData);
      const _filesSnapshot = [...fileList];   // 供「继续录入（重采）」重发
      setImportResult(result.data);
      setResultModalOpen(true);
      setFileModalOpen(false);
      setFileList([]);
      setFedexNo("");
      setFileMsg("");
      message.success(`Imported ${result.data.created_count} samples`);
      if (result.data.skipped_rows?.length > 0) {
        message.info(`已跳过 ${result.data.skipped_rows.length} 行 NIPPT（亲子样本，请在 NIPPT 登记页导入）`);
      }
      if (result.data.duplicates?.length > 0) {
        askImportDuplicates(result.data.duplicates, _filesSnapshot, fileSource, fedexNo);
      }
      // Trigger Excel download if provided
      if (result.data.excel_b64) {
        try {
          const byteChars = atob(result.data.excel_b64);
          const byteNums = new Array(byteChars.length);
          for (let i = 0; i < byteChars.length; i++) byteNums[i] = byteChars.charCodeAt(i);
          const blob = new Blob([new Uint8Array(byteNums)], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = fileSource === '巴西万基' ? 'baxi_NIPPT.xlsx' : 'taiguoNIPT.xlsx';
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          URL.revokeObjectURL(url);
        } catch (dlErr) {
          console.error('Excel download failed:', dlErr);
        }
      }
    } catch (err: any) {
      const detail = err?.response?.data || {};
      // If some samples were created despite errors, show success first
      if (detail.created_count > 0) {
        message.success(`Imported ${detail.created_count} samples`);
        if (detail.skipped_duplicates > 0) {
          message.warning(`${detail.skipped_duplicates} duplicates skipped`);
        }
      } else if (detail.duplicates?.length > 0) {
        // 整个文件都是重号（服务端 400）：同样给「继续录入」的选择
        message.warning(`发现 ${detail.duplicates.length} 条编号重复`);
        askImportDuplicates(detail.duplicates, [...fileList], fileSource, fedexNo);
      } else if (detail.skipped_duplicates > 0) {
        message.warning(
          `无新样本：${detail.skipped_duplicates} 条已存在（重复跳过）`
          + (detail.skipped_rows?.length ? `，另跳过 ${detail.skipped_rows.length} 行 NIPPT` : "")
          + (detail.error_count ? `，${detail.error_count} 条失败` : "")
        );
      } else if (detail.skipped_rows?.length > 0) {
        message.warning(`无可登记的无创样本：该文件 ${detail.skipped_rows.length} 行均为 NIPPT（亲子样本），请在 NIPPT 登记页导入`);
      } else {
        const errMsg = typeof detail?.error === 'object' ? JSON.stringify(detail.error) : (String(detail?.error || detail?.detail || "Import failed"));
        message.error(errMsg);
      }
    } finally {
      setImporting(false);
    }
  };

  // 重号询问（2026-10-15）：不阻断、先提醒，由操作者决定是否继续录入为「重采」样本
  const confirmDuplicate = (d: any, onContinue: () => Promise<void>) => {
    const ex = d?.existing || {};
    Modal.confirm({
      title: "编号重复",
      width: 480,
      content: (
        <div style={{ fontSize: 13 }}>
          <p><Text strong>{d?.message || "编号重复"}</Text></p>
          <p style={{ marginBottom: 4 }}>已有样本：<Text code>{ex.sample_id || "-"}</Text> {ex.patient_name || ""}</p>
          <p style={{ marginBottom: 4 }}>来源：{ex.sample_source || "-"}｜档位：{ex.test_option || "-"}｜登记时间：{ex.created_at || "-"}</p>
          <p style={{ color: "#d46b08", marginBottom: 0 }}>
            是否仍要录入？继续将标记为「重采」样本（收样填 HN 编号时自动加 R1/R2 区分）。
          </p>
        </div>
      ),
      okText: "继续录入（重采）",
      cancelText: "取消",
      onOk: async () => { await onContinue(); },
    });
  };

  const handleRegister = async () => {
    try {
      const values = await form.validateFields();
      await samplesApi.create(buildPayload(values));
      message.success("Registered");
      setModalOpen(false); form.resetFields(); fetchData();
    } catch (e: any) {
      if (e?.errorFields) return;
      const d = e?.response?.data;
      if (e?.response?.status === 409 && d?.duplicate) {
        confirmDuplicate(d, async () => {
          const values = form.getFieldsValue();
          await samplesApi.create({ ...buildPayload(values), allow_duplicates: true });
          message.success("已按重采录入");
          setModalOpen(false); form.resetFields(); fetchData();
        });
        return;
      }
      message.error(t("nipt.common.failed"));
    }
  };

  // Parse one CSV line handling quotes
  const parseCSVLine = (line: string): string[] => {
    const result: string[] = [];
    let current = "", inQuotes = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (inQuotes) {
        if (ch === '"') { inQuotes = false; }
        else { current += ch; }
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ',') {
        result.push(current); current = "";
      } else {
        current += ch;
      }
    }
    result.push(current);
    return result;
  };

  const handleBatchRegister = async () => {
    const lines = batchText.trim().split("\n").filter(l => l.trim());
    if (lines.length === 0) { message.warning("No data"); return; }
    const samples = lines.map(line => {
      const p = parseCSVLine(line);
      const getNum = (i: number) => { const v = p[i]?.trim(); return v ? parseInt(v) || null : null; };
      const getBool = (i: number) => { const v = p[i]?.trim().toUpperCase(); return v === "Y" || v === "YES" || v === "TRUE"; };
      return {
        patient_name: p[0]?.trim() || "", age: getNum(1), gestational_weeks: getNum(2),
        panel_code: p[3]?.trim() || undefined, sample_source: p[4]?.trim() || undefined,
        id_card: p[5]?.trim() || undefined, external_id: p[6]?.trim() || undefined,
        collection_date: p[7]?.trim() || undefined, acceptance_date: p[8]?.trim() || undefined,
        physician: p[9]?.trim() || undefined, patient_dob: p[10]?.trim() || undefined,
        report_code: p[11]?.trim() || undefined, send_report_id: p[12]?.trim() || undefined,
        last_menstrual_period: p[13]?.trim() || undefined,
        ordering_facility: p[14]?.trim() || undefined,
        multiple_gestation: getBool(15), ivf_status: getBool(16),
        pregnancy_history: p[17]?.trim() || undefined,
        clinical_diagnosis: p[18]?.trim() || undefined,
        fedex_no: p[19]?.trim() || undefined, price: p[20]?.trim() || undefined, sinal: p[21]?.trim() || undefined, balance: p[22]?.trim() || undefined, gender_info: p[23]?.trim() || undefined, report_due_date: p[24]?.trim() || undefined, test_option: p[25]?.trim() || undefined,
      };
    });
    try {
      await samplesApi.batchCreate({ samples });
      message.success(`Registered ${samples.length}`);
      setBatchText(""); setBatchMode(false); fetchData();
    } catch { message.error(t("nipt.common.failed")); }
  };

  // Download CSV template
  const handleDownloadTemplate = () => {
    const headers = [
      "Name", "Age", "GestWeeks", "Panel", "Source", "IDCard", "ExtID",
      "CollDate", "AcptDate", "Physician", "DOB", "RptCode", "SendID", "LMP", "Hospital",
      "Twin(Y/N)", "IVF(Y/N)", "PregHist", "Diagnosis", "FedEx", "Price", "Sinal", "Balance", "GenderInfo", "ReportDueDate", "TestOpt",
    ];
    const example = [
      "Zhang Li", "28", "12", "NIPT", "Bangkok Hospital", "440101199801012345",
      "BCC-2026001", "2026-06-01", "2026-06-03", "Dr.Somchai", "1998-05-15",
      "RPT-BCC-001", "SND001", "2026-03-01", "N", "N", "G1P0", "Normal",
      "FX1234567890", "NIPT",
    ];
    // Generate CSV content
    const csvContent = [headers, example]
      .map(row => row.map(cell => cell.includes(",") ? `"${cell}"` : cell).join(","))
      .join("\n");
    // Trigger download
    const blob = new Blob(["\uFEFF" + csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = "NIPT_Batch_Import_Template.csv";
    a.click(); URL.revokeObjectURL(url);
  };

  // Handle Excel/CSV file upload
  const handleUploadExcel = (file: File) => {
    const reader = new FileReader();
    reader.onload = (e) => {
      try {
        const data = new Uint8Array(e.target?.result as ArrayBuffer);
        const workbook = XLSX.read(data, { type: "array" });
        const sheet = workbook.Sheets[workbook.SheetNames[0]];
        const rows: string[][] = XLSX.utils.sheet_to_json(sheet, { header: 1, defval: "" });
        if (rows.length < 2) { message.warning("Excel file must have header + at least one data row"); return; }
        // Convert rows to CSV text in textarea
        const csvLines = rows.slice(1).map(row => {
          return row.map((cell: any) => {
            const s = String(cell ?? "").trim();
            return s.includes(",") ? `"${s}"` : s;
          }).join(",");
        }).join("\n");
        setBatchText(csvLines);
        setBatchUploadMode("paste");
        message.success(`Parsed ${csvLines.split("\n").length} rows from Excel`);
      } catch {
        message.error("Failed to parse Excel file. Make sure it's .xlsx or .csv format.");
      }
    };
    reader.readAsArrayBuffer(file);
    return false; // prevent auto-upload
  };

  const saveCell = async (id: string, field: string, value: string) => {
    if (!id || !value) return;
    setEditingKey("");
    setData(prev => prev.map(item => item.id === id ? { ...item, [field]: value } : item));
    try { await samplesApi.update(id, { [field]: value }); } catch { message.error("Save failed"); }
  };

  // 2026-12-08：实验记录弹窗
  const [timelineId, setTimelineId] = useState("");

  const handleRedo = async (id: string) => {
    try {
      const res = await samplesApi.redo(id, {});
      message.success(res.data.message || "重做成功");
      fetchData();
    } catch (err: any) {
      message.error(err?.response?.data?.error || "重做失败");
    }
  };

  // 2026-12-08：重采一步登记（旧样本置完成 + 自动新建样本）
  const [recollectTarget, setRecollectTarget] = useState<any>(null);
  const [recollecting, setRecollecting] = useState(false);
  const [recollectForm] = Form.useForm();

  const submitRecollect = async () => {
    let v: any;
    try { v = await recollectForm.validateFields(); } catch { return; }
    setRecollecting(true);
    try {
      const res = await samplesApi.recollectNew(recollectTarget.id, {
        collection_date: v.collection_date ? v.collection_date.format("YYYY-MM-DD") : undefined,
        receipt_date: v.receipt_date ? v.receipt_date.format("YYYY-MM-DD") : undefined,
        reason: v.reason || "",
      });
      message.success(res.data.message || "已重采", 6);
      setRecollectTarget(null);
      recollectForm.resetFields();
      fetchData();
    } catch (err: any) {
      message.error(err?.response?.data?.error || "重采失败");
    } finally {
      setRecollecting(false);
    }
  };

  const handleDelete = async (id: string) => {
    try { await samplesApi.delete(id); message.success(t("nipt.common.deleted")); fetchData(); } catch { message.error(t("nipt.common.failed")); }
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <Title level={4} style={{ margin: 0 }}>{t("nipt.samples.title")}</Title>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={fetchData}>{t("nipt.reports.refresh")}</Button>
          <Popover trigger="click" title={t("nipt.samples.columnDisplay")} content={
              <div style={{ maxHeight: 400, overflow: "auto", minWidth: 200 }}>
                {colConfig.map(c => (
                  <div key={c.key} style={{ marginBottom: 4 }}>
                    <Checkbox checked={c.visible} onChange={() => toggleCol(c.key)}>{columnKeyMap[c.key] ? t(`nipt.samples.${columnKeyMap[c.key]}`) : c.title}</Checkbox>
                  </div>
                ))}
              </div>
            }>
              <Button icon={<SettingOutlined />}>{t("nipt.samples.columns")}</Button>
            </Popover>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setModalOpen(true); }}>{t("nipt.samples.register")}</Button>
          <Button icon={<PlusOutlined />} onClick={() => setBatchMode(true)}>{t("nipt.samples.batchImport")}</Button>
          <Button icon={<UploadOutlined />} onClick={() => { setFileModalOpen(true); setFileList([]); }}>{t("nipt.samples.registerFromFile")}</Button>
        </Space>
      </div>
      <div style={{ marginBottom: 16, display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
        <Input.Search placeholder={t("nipt.samples.searchPlaceholder")} allowClear onSearch={(v) => { setSearch(v); setPage(1); }} style={{ width: 260 }} />
        <Input placeholder={t("nipt.sequencing.vgId")} allowClear value={vgIdFilter} onChange={e => { setVgIdFilter(e.target.value); setPage(1); }} style={{ width: 110 }} />
        <DatePicker placeholder={t("nipt.samples.acceptanceDate")} allowClear value={acceptanceDateFilter ? dayjs(acceptanceDateFilter) : null} onChange={d => { setAcceptanceDateFilter(d?.format("YYYY-MM-DD") || ""); setPage(1); }} style={{ width: 140 }} format="YYYY-MM-DD" />
        <Select placeholder={t("nipt.samples.sampleSource")} allowClear style={{ width: 150 }} value={sourceFilter || undefined}
          onChange={(v) => { setSourceFilter(v || ""); setPage(1); }}
          options={["BCC", "巴西万基", "韩国", "CYJ印度", "CYJ澳洲", "CYJ秘鲁", "CYJ美国", "CYJ西班牙", "CYJ加纳", "CYJ马来西亚", "CYJ德语", "CYJ法语", "CYJ意大利语", "英文", "西班牙代理", "西班牙巴塞罗那经销商", "YLH西班牙bygens", "YLH西班牙LABGENETICS", "YLH墨西哥经销商", "YLH新加坡经销商"].map(v => ({ label: v, value: v }))} />
        <Select placeholder={t("nipt.samples.status")} allowClear style={{ width: 170 }} value={statusFilter || undefined}
          onChange={(v) => { setStatusFilter(v || ""); setPage(1); }}
          options={STATUS_FILTER_OPTIONS} />
      </div>
      <Table rowKey="id" dataSource={data} columns={columns} loading={loading} size="small" onRow={(record) => ({ onDoubleClick: () => { if (record.id) setEditingKey(record.id); } })}
        scroll={{ x: 4500, y: "calc(100vh - 280px)" }}
        pagination={{ current: page, pageSize, total, showTotal: t => `Total ${t}`, showSizeChanger: true, pageSizeOptions: ['10', '20', '50', '100'], onChange: (p, ps) => { setPage(p); if (ps !== pageSize) { setPageSize(ps); localStorage.setItem('nipt_samples_pageSize', String(ps)); } } }} />

      {/* Register Modal */}
      <Modal title={t("nipt.samples.registerModalTitle")} open={modalOpen} onOk={handleRegister} onCancel={() => setModalOpen(false)} width={700} destroyOnClose>
        <Form form={form} layout="vertical" size="small">
          <Space style={{ display: "flex" }} wrap>
            <Form.Item name="source" label={t("nipt.samples.sourceLabel")}><Select options={SOURCE_OPTIONS} style={{ width: 160 }} /></Form.Item>
            <Form.Item name="source_other" label={t("nipt.receiving.rejectionReasons.other")}><Input style={{ width: 160 }} /></Form.Item>
            <Form.Item name="test_option" label={t("nipt.samples.testOptionLabel")} initialValue="Basic"><Select options={TEST_OPTIONS} style={{ width: 160 }} /></Form.Item>
            <Form.Item name="external_id" label={t("nipt.samples.accessioningId")}><Input style={{ width: 160 }} /></Form.Item>
          </Space>
          <Space style={{ display: "flex" }} wrap>
            <Form.Item name="collection_date" label={t("nipt.samples.collectionDateLabel")}><DatePicker style={{ width: 160 }} /></Form.Item>
            <Form.Item name="acceptance_date" label={t("nipt.samples.acceptanceDateLabel")} initialValue={dayjs()}><DatePicker style={{ width: 160 }} /></Form.Item>
            <Form.Item name="report_date" label={t("nipt.samples.reportDate")}><DatePicker style={{ width: 160 }} /></Form.Item>
            <Form.Item name="physician" label={t("nipt.samples.physicianLabel")}><Input style={{ width: 160 }} /></Form.Item>
          </Space>
          <Space style={{ display: "flex" }} wrap>
            <Form.Item name="vg_id" label={t("nipt.sequencing.vgId")}><Input style={{ width: 160 }} /></Form.Item>
            {/* 🆕 重采来源 */}
            <Form.Item name="recollected_from_vg_id" label="Recollected From">
              <Input placeholder="重采时填写原样本 VG-ID（如 HN1111）" style={{ width: 200 }} />
            </Form.Item>
            <Form.Item name="id_card" label={t("nipt.samples.patientIdLabel")}><Input style={{ width: 200 }} /></Form.Item>
            <Form.Item name="patient_name" label={t("nipt.samples.nameLabel")} rules={[{ required: true }]}><Input style={{ width: 160 }} /></Form.Item>
            <Form.Item name="patient_dob" label={t("nipt.samples.dobLabel")}><DatePicker style={{ width: 160 }} /></Form.Item>
            <Form.Item name="age" label={t("nipt.samples.ageLabel")}><InputNumber min={1} max={100} style={{ width: 80 }} /></Form.Item>
          </Space>
          <Space style={{ display: "flex" }} wrap>
            <Form.Item name="gestational_weeks" label={t("nipt.samples.gestWeeksLabel")}><InputNumber min={1} max={45} style={{ width: 100 }} /></Form.Item>
            <Form.Item name="report_code" label={t("nipt.samples.reportCodeLabel")}><Input style={{ width: 140 }} disabled placeholder={t("nipt.samples.vgIdPlaceholder")} /></Form.Item>
            <Form.Item name="send_report_id" label={t("nipt.samples.sendReportIdLabel")}><Input style={{ width: 140 }} /></Form.Item>
            <Form.Item name="last_menstrual_period" label={t("nipt.samples.lmpLabel")}><DatePicker style={{ width: 160 }} /></Form.Item>
            <Form.Item name="ordering_facility" label={t("nipt.samples.hospitalLabel")}><Input style={{ width: 160 }} placeholder={t("nipt.samples.hospitalPlaceholder")} /></Form.Item>
          </Space>
          <Space style={{ display: "flex" }} wrap>
            <Form.Item name="multiple_gestation" label={t("nipt.samples.twinLabel")} valuePropName="checked"><Switch /></Form.Item>
            <Form.Item name="ivf_status" label={t("nipt.samples.ivfLabel")} valuePropName="checked"><Switch /></Form.Item>
            <Form.Item name="pregnancy_history" label={t("nipt.samples.pregHistoryLabel")}><Input placeholder={t("nipt.samples.gpPlaceholder")} style={{ width: 120 }} /></Form.Item>
            <Form.Item name="clinical_diagnosis" label={t("nipt.samples.diagnosisLabel")}><Input style={{ width: 200 }} /></Form.Item>
            <Form.Item name="extra_info" label="额外信息" style={{ flexBasis: "100%" }}>
              <TextArea rows={2} placeholder="补充说明（会记录到列表的「额外信息」列）" maxLength={500} showCount />
            </Form.Item>
            <Form.Item name="fedex_no" label={t("nipt.samples.fedexLabel")}><Input style={{ width: 160 }} /></Form.Item>
          </Space>
        </Form>
      </Modal>

      {/* Batch Import Modal */}
      <Modal title={t("nipt.samples.batchImportTitle")} open={batchMode}
        onOk={batchUploadMode === "paste" ? handleBatchRegister : undefined}
        onCancel={() => { setBatchMode(false); setBatchText(""); setBatchUploadMode("paste"); }}
        width={850}
        footer={[
          <Button key="cancel" onClick={() => { setBatchMode(false); setBatchText(""); setBatchUploadMode("paste"); }}>
            Cancel
          </Button>,
          batchUploadMode === "paste" ? (
            <Button key="submit" type="primary" onClick={handleBatchRegister}>
              Import ({batchText.trim().split("\n").filter(l => l.trim()).length} rows)
            </Button>
          ) : null,
        ]}
      >
        <Space style={{ marginBottom: 12 }}>
          <Button
            icon={<DownloadOutlined />}
            onClick={handleDownloadTemplate}
          >
            Download Excel Template
          </Button>
          <Upload
            accept=".xlsx,.xls,.csv"
            showUploadList={false}
            beforeUpload={handleUploadExcel}
          >
            <Button icon={<UploadOutlined />}>{t("nipt.samples.uploadExcel")}</Button>
          </Upload>
        </Space>

        <div style={{ marginBottom: 8 }}>
          <Text type="secondary">
            Paste CSV (comma-separated). 26 columns: Name,Age,GestWeeks,Panel,Source,IDCard,ExtID,CollDate,AcptDate,Physician,DOB,RptCode,SendID,LMP,Hospital,Twin(Y/N),IVF(Y/N),PregHist,Diagnosis,FedEx,Price,Sinal,Balance,GenderInfo,ReportDueDate,TestOpt
          </Text>
          <Text code style={{ display: "block", marginTop: 4, fontSize: 11, whiteSpace: "pre-wrap" }}>
            Name,Age,GestWeeks,Panel,Source,IDCard,ExtID,CollDate,AcptDate,Physician,DOB,RptCode,SendID,LMP,Hospital,Twin(Y/N),IVF(Y/N),PregHist,Diagnosis,FedEx,Price,Sinal,Balance,GenderInfo,ReportDueDate,TestOpt
          </Text>
        </div>
        <TextArea rows={12} value={batchText} onChange={e => setBatchText(e.target.value)}
          placeholder={`Zhang Li,28,12,NIPT,Bangkok Hospital,440101199801012345,BCC-2026001,2026-06-01,2026-06-03,Dr.Somchai,1998-05-15,RPT-BCC-001,SND001,2026-03-01,Bangkok Hospital,N,N,G1P0,Normal,FX1234567890,NIPT`}
          style={{ fontFamily: "monospace", fontSize: 12 }}
        />
      </Modal>

      {/* Register from File Modal */}
      <Modal title={t("nipt.samples.registerFromFile")} open={fileModalOpen} onCancel={() => { setFileModalOpen(false); setFileList([]); setFedexNo(""); }} width={600}
        footer={[
          <Button key="cancel" onClick={() => { setFileModalOpen(false); setFileList([]); setFedexNo(""); }}>{t("nipt.samples.cancel")}</Button>,
          <Button key="submit" type="primary" loading={importing} disabled={fileList.length === 0} onClick={handleFileImport}>
            {t("nipt.samples.importRegister")}
          </Button>,
        ]}>
        <Form layout="vertical">
          <Form.Item label={t("nipt.samples.sourceLabel")} required>
            <Select value={fileSource} onChange={setFileSource}
              options={[{ label: t("nipt.samples.thailand"), value: "泰国" }, { label: t("nipt.samples.brazil"), value: "巴西万基" }]}
              style={{ width: 200 }} />
          </Form.Item>
          <Form.Item label={t("nipt.samples.fedexNo")}>
            <Input value={fedexNo} onChange={e => setFedexNo(e.target.value)}
              placeholder="FX1234567890" style={{ width: 280 }} />
          </Form.Item>
          <Form.Item label={fileSource === "泰国" ? t("nipt.samples.selectPdfFolder") : t("nipt.samples.selectFile")}>
            {fileSource === "泰国" ? (
              <>
                <input
                  type="file"
                  ref={folderInputRef}
                  style={{ display: "none" }}
                  {...{ webkitdirectory: "", directory: "" } as any}
                  multiple
                  accept=".pdf"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || []);
                    const pdfs = files.filter(f => f.name.toLowerCase().endsWith(".pdf"));
                    if (pdfs.length === 0) {
                      message.warning("No PDF files found in the selected folder");
                    } else {
                      setFileList(pdfs);
                      setFileMsg(`Selected ${pdfs.length} PDF file(s) from folder`);
                    }
                  }}
                />
                <input
                  type="file"
                  ref={fileInputRef}
                  style={{ display: "none" }}
                  multiple
                  accept=".pdf"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || []);
                    const pdfs = files.filter(f => f.name.toLowerCase().endsWith(".pdf"));
                    if (pdfs.length === 0) {
                      message.warning("No PDF files selected");
                    } else {
                      setFileList(pdfs);
                      setFileMsg(`Selected ${pdfs.length} PDF file(s)`);
                    }
                  }}
                />
                <Button icon={<UploadOutlined />} onClick={() => folderInputRef.current?.click()}>
                  {t("nipt.samples.chooseFolder")}
                </Button>
                <Button icon={<UploadOutlined />} style={{ marginLeft: 8 }} onClick={() => fileInputRef.current?.click()}>
                  {t("nipt.samples.chooseFiles")}
                </Button>
                {fileMsg && <Text type="secondary" style={{ marginLeft: 12 }}>{fileMsg}</Text>}
              </>
            ) : (
              <>
                <input
                  type="file"
                  ref={fileInputRef}
                  style={{ display: "none" }}
                  multiple
                  accept=".docx,.xlsx"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || []);
                    const picked = files.filter(f => {
                      const n = f.name.toLowerCase();
                      return n.endsWith(".docx") || n.endsWith(".xlsx");
                    });
                    if (picked.length === 0) {
                      message.warning("No .docx / .xlsx files selected");
                    } else {
                      setFileList(picked);
                      setFileMsg("Selected " + picked.length + " file(s)");
                    }
                  }}
                />
                <input
                  type="file"
                  ref={folderInputRef}
                  style={{ display: "none" }}
                  {...{ webkitdirectory: "", directory: "" } as any}
                  multiple
                  accept=".docx,.xlsx"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || []);
                    const picked = files.filter(f => {
                      const n = f.name.toLowerCase();
                      return (n.endsWith(".docx") || n.endsWith(".xlsx")) && !n.startsWith("~$");
                    });
                    if (picked.length === 0) {
                      message.warning("No .docx / .xlsx files found in folder");
                    } else {
                      setFileList(picked);
                      setFileMsg("Selected " + picked.length + " file(s) from folder");
                    }
                  }}
                />
                <Button icon={<UploadOutlined />} onClick={() => fileInputRef.current?.click()}>
                  {t("nipt.samples.chooseFiles")}
                </Button>
                <Button icon={<UploadOutlined />} style={{ marginLeft: 8 }} onClick={() => folderInputRef.current?.click()}>
                  {t("nipt.samples.chooseFolder")}
                </Button>
                {fileMsg && <Text type="secondary" style={{ marginLeft: 12 }}>{fileMsg}</Text>}
              </>
            )}
          </Form.Item>
          <Text type="secondary">
            {fileSource === "泰国"
              ? "Select a folder containing Thai NIPT registration PDF forms."
              : "Brazil: select .docx registration forms, or a PLANILHA DE ENVIO .xlsx sheet (NIPPT rows inside are skipped automatically)."}
          </Text>
        </Form>
      </Modal>

      {/* Import Result Modal */}
      <Modal
        title="Import Results"
        open={resultModalOpen}
        onCancel={() => setResultModalOpen(false)}
        footer={[
          <Button key="ok" type="primary" onClick={() => { setResultModalOpen(false); fetchData(); }}>
            Done
          </Button>,
        ]}
        width={550}
      >
        {importResult && (
          <div>
            <p><Text strong>Created:</Text> <Tag color="green">{importResult.created_count}</Tag> samples</p>
            {importResult.skipped_duplicates > 0 && (
              <p><Text strong>Skipped (duplicates):</Text> <Tag color="orange">{importResult.skipped_duplicates}</Tag></p>
            )}
            {importResult.skipped_rows?.length > 0 && (
              <p><Text strong>Skipped (NIPPT 亲子行):</Text> <Tag color="blue">{importResult.skipped_rows.length}</Tag></p>
            )}
            {importResult.error_count > 0 && (
              <p><Text strong>Errors:</Text> <Tag color="red">{importResult.error_count}</Tag></p>
            )}
            {importResult.row_errors?.length > 0 && (
              <div style={{ marginTop: 6 }}>
                <Text strong type="warning">未识别行（未登记）:</Text>
                <div style={{ maxHeight: 120, overflow: "auto", marginTop: 4 }}>
                  {importResult.row_errors.map((e: any, i: number) => (
                    <div key={i} style={{ fontSize: 12, color: "#d46b08" }}>
                      第 {e.row} 行：{e.test_item || "(empty)"} — {e.reason}
                    </div>
                  ))}
                </div>
              </div>
            )}
            {importResult.excel_path && (
              <p><Text strong>Excel export:</Text> <Text code>{importResult.excel_path.split("/").pop()}</Text></p>
            )}
            {importResult.created?.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <Text strong>{t("nipt.samples.createdSamples")}</Text>
                <div style={{ maxHeight: 200, overflow: "auto", marginTop: 4 }}>
                  {importResult.created.map((s: any, i: number) => (
                    <div key={i} style={{ fontSize: 12, padding: "2px 0" }}>
                      <Tag>{s.sample_id}</Tag> {s.patient_name} | {s.panel_info || "-"}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </Modal>

      <SampleTimelineModal
        open={!!timelineId}
        sampleId={timelineId}
        onClose={() => setTimelineId("")}
        onRedo={(id) => { setTimelineId(""); handleRedo(id); }}
        onRecollect={(id) => {
          setTimelineId("");
          setRecollectTarget(data.find((x: any) => String(x.id) === String(id)) || { id });
        }}
      />

      <Modal
        open={!!recollectTarget}
        title={recollectTarget ? `重采登记 · ${recollectTarget.sample_id || ""}` : "重采登记"}
        onCancel={() => setRecollectTarget(null)}
        onOk={submitRecollect}
        confirmLoading={recollecting}
        okText="确认重采并新建样本"
        width={520}
        destroyOnClose
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={`旧样本将标记为「已完成」；系统自动新建重采样本并关联来源 ${recollectTarget?.vg_id || recollectTarget?.sample_id || ""}`}
        />
        <Form
          form={recollectForm}
          layout="vertical"
          initialValues={{ collection_date: dayjs(), receipt_date: dayjs() }}
        >
          <Form.Item name="collection_date" label="采样日期">
            <DatePicker style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="receipt_date" label="到样日期">
            <DatePicker style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="reason" label="重采原因">
            <Input.TextArea rows={2} placeholder={recollectTarget?.failure_note || recollectTarget?.rejection_reason || "如：血浆不足 / 浓度低"} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}