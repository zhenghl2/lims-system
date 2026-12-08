import { useEffect, useState, useMemo, useRef } from "react";
import { Form, Input, Upload, DatePicker, Select, Button, Card, Row, Col, Checkbox, Space, message, InputNumber, Typography, Popover, Radio, Tag, Table, Modal, Empty, Spin } from "antd";
import { PlusOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import api from "../api/client";
import NiptSignerModal from "./NiptSignerModal";
import { getSampleBadge, getCellBg } from "../utils/badge";
import { getSignStatus } from "../utils/sign";
import { ROWS_8, COLS_12, REGIONS, STEPS, EXTRACTION_KITS } from "../utils/constants";
import { useTranslation } from "../i18n/useTranslation";
import { registerTabSaver } from "../utils/niptTabSave";

// REGIONS imported from ../utils/constants

// KITS_BY_REGION → use EXTRACTION_KITS from ../utils/constants

// STEPS imported from ../utils/constants

// ROWS_8 imported from ../utils/constants
// COLS_12 imported from ../utils/constants

// getSignStatus imported from ../utils/sign

interface Props {
  batch: any;
  samples: any[];
  onRefresh: () => void;
}

const { Text } = Typography;

// ── SampleCell: clickable cell with Pass/Fail popover ──
function SampleCell({ label, sampleIdx, results, onChange, cellStyle, tdProps }: {
  label: string;
  sampleIdx: number;
  results: Record<string, { status: string; note: string }>;
  onChange: (key: string, status: string, note: string) => void;
  cellStyle: any;
  tdProps?: any;
}) {
  const key = String(sampleIdx);
  const result = results[key];
  const status = result?.status || "pass";
  const note = result?.note || "";
  const [open, setOpen] = useState(false);
  const [localStatus, setLocalStatus] = useState(status);
  const [localNote, setLocalNote] = useState(note);

  if (!label || label === "-") {
    return <td style={cellStyle} {...(tdProps || {})}></td>;
  }

  const bg = cellStyle?.background || (status === "fail" ? "#fff1f0" : "#f6ffed");
  const color = status === "fail" ? "#cf1322" : "#52c41a";

  const popContent = (
    <div style={{ width: 220 }}>
      <Radio.Group
        value={localStatus}
        onChange={e => { setLocalStatus(e.target.value); if (e.target.value === "pass") setLocalNote(""); }}
        style={{ marginBottom: 8 }}
      >
        <Radio value="pass" style={{ color: "#52c41a" }}>Pass ✓</Radio>
        <Radio value="fail" style={{ color: "#cf1322" }}>Fail ✗</Radio>
      </Radio.Group>
      {localStatus === "fail" && (
        <Input.TextArea
          placeholder="失败原因备注"
          value={localNote}
          onChange={e => setLocalNote(e.target.value)}
          autoSize={{ minRows: 1, maxRows: 3 }}
          style={{ fontSize: 11, marginBottom: 8 }}
        />
      )}
      <div style={{ textAlign: "right" }}>
        <Button size="small" onClick={() => {
          onChange(key, localStatus, localNote);
          setOpen(false);
        }}>
          确认
        </Button>
      </div>
    </div>
  );

  return (
    <Popover
      content={popContent}
      trigger="click"
      open={open}
      onOpenChange={v => { setOpen(v); if (v) { setLocalStatus(status); setLocalNote(note); } }}
      placement="bottomLeft"
      destroyTooltipOnHide
    >
      <td style={{ ...cellStyle, background: bg, cursor: "pointer", color }} {...(tdProps || {})}>
        {label}
      </td>
    </Popover>
  );
}

export default function NiptExtractionTab({ batch, samples, onRefresh, apiBase = "/runs" }: Props & { apiBase?: string }) {
  const { t } = useTranslation();
  // 2026-11-10：提取设备（按区域，整批一套；香港金属浴/提取仪各两台可多选）
  const EXT_DEVICES: Record<string, { metal: string[]; extractor: string[]; qubit: string[] }> = {
    XIAMEN: { metal: ["YSFH-EI-010-03"], extractor: ["YSFH-EI-061（Smart 32）"], qubit: ["YSFH-EI-021-03"] },
    HONGKONG: {
      metal: ["VBL-DB-01", "VBL-TS-01"],
      extractor: ["VBL-ANAES-01-圆底", "VBL-ANAES-02-锥底"],
      qubit: ["VBL-QB-03"],
    },
  };
  const devOpts = (kind: "metal" | "extractor" | "qubit") =>
    (EXT_DEVICES[region]?.[kind] || []).map((v) => ({ value: v, label: v }));
  const extractionMethods = [
    { value: "MANUAL", label: t("nipt.extraction.manual") },
    { value: "MAGNETIC_ROD", label: t("nipt.extraction.magneticRod") },
    { value: "AUTOMATED", label: t("nipt.extraction.automated") },
  ];
  const [form] = Form.useForm();
  const [steps, setSteps] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  const [method, setMethod] = useState(batch.extraction_method || "");
  const [devMetal, setDevMetal] = useState<String[]>([]);
  const [devExtractor, setDevExtractor] = useState<String[]>([]);
  const [devQubit, setDevQubit] = useState<String[]>([]);
  const [manualNotes, setManualNotes] = useState("");
  const [photos, setPhotos] = useState<string[]>((batch.extraction_data?.photos as string[]) || []);
  const [plateSkipCoords, setPlateSkipCoords] = useState<Record<number, string>>((batch.extraction_data?.plate_skip_coords as any) || {});
  const [plateKitTypes, setPlateKitTypes] = useState<Record<number, string>>((batch.extraction_data?.plate_kit_types as any) || {});
  // 磁棒法孔板换位覆盖：{板号: {孔位(如"A1"): vgId}}；为空则按规则推导
  const [plateLayout, setPlateLayout] = useState<Record<string, Record<string, string>>>(
    (batch.extraction_data?.plate_layout as any) || {}
  );
  const canDrag = batch.status !== "COMPLETED";
  const magneticDragRef = useRef<{ pi: number; well: string } | null>(null);
  const saveOkRef = useRef(false);   // 保存是否成功（签名前先保存用）
  const [magneticDragOver, setMagneticDragOver] = useState<{ pi: number; well: string } | null>(null);
  const [region, setRegion] = useState(batch.region || "");
  const magneticNotesRef = useRef<Record<string, string>>({});
  const edata = useMemo(() => batch.extraction_data || {}, [batch.extraction_data]);
  const defaultsFetchedRef = useRef(false);

  // sampleResults: keyed by sample index → { status, note }
  const [sampleResults, setSampleResults] = useState<Record<string, { status: string; note: string }>>({});

  // Load saved data + pre-fill from last batch
  useEffect(() => {
    form.setFieldsValue({
      extraction_date: edata.extraction_date ? dayjs(edata.extraction_date) : dayjs(),
      extraction_time: edata.extraction_time || dayjs().format("HH:mm"),

      kit_type: edata.kit_type || undefined,
      reagent_lot: edata.reagent_lot || "",
      reagent_expiry: edata.reagent_expiry ? dayjs(edata.reagent_expiry) : undefined,
      plasma_volume: edata.plasma_volume ?? 1,
      elution_volume: edata.elution_volume ?? 55,
      temperature: edata.temperature ?? undefined,
      humidity: edata.humidity ?? undefined,
    });
    { const sp = (v: any) => String(v || "").split("、").map((x) => x.trim()).filter(Boolean) as String[];
      setDevMetal(sp(edata.dev_metal));
      setDevExtractor(sp(edata.dev_extractor));
      setDevQubit(sp(edata.dev_qubit)); }
    setSteps(edata.step_confirmations || {});
    setManualNotes(edata.manual_notes || "");
    setSampleResults(edata.sample_results || {});
    if (batch.extraction_method) setMethod(batch.extraction_method);
    if (batch.region) setRegion(batch.region);

    // 🆕 Pre-fill reagent & equipment from last batch for new batches
    if (batch.id && !edata.kit_type && !edata.reagent_lot && !defaultsFetchedRef.current) {
      defaultsFetchedRef.current = true;
      api.get("/runs/last_batch_defaults/?panel=NIPT").then((res: any) => {
        const ext = res?.data?.extraction;
        if (ext) {
          form.setFieldsValue({
            kit_type: ext.kit_type || undefined,
            reagent_lot: ext.reagent_lot || "",
            reagent_expiry: ext.reagent_expiry ? dayjs(ext.reagent_expiry) : undefined,
          });
          const sp = (v: any) => String(v || "").split("、").map((x) => x.trim()).filter(Boolean);
          if (!edata.dev_metal) setDevMetal(sp(ext.dev_metal));
          if (!edata.dev_extractor) setDevExtractor(sp(ext.dev_extractor));
          if (!edata.dev_qubit) setDevQubit(sp(ext.dev_qubit));
        }
      }).catch(() => {});
    }
  }, [edata, batch, form]);

  const toggleStep = (key: string) => setSteps(prev => ({ ...prev, [key]: !prev[key] }));

  const setSampleResult = (key: string, status: string, note: string) => {
    setSampleResults(prev => {
      const next = { ...prev };
      if (status === "pass" && !note) {
        delete next[key]; // remove pass entries (default)
      } else {
        next[key] = { status, note };
      }
      return next;
    });
  };

  // Photo upload handlers
  // 照片改为「文件 + URL」上传（2026-10-13）：
  // 原先把 base64 内联进 JSON，保存时要重传全部照片（实测单张 3.9MB、合计 15MB+），
  // 弱网上传 20~40 秒且超过 Django DATA_UPLOAD_MAX_MEMORY_SIZE(2.5MB) → 400「保存失败」。
  const beforeUpload = async (file: File) => {
    const hide = message.loading("照片上传中…", 0);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("module", "extraction");
      const res = await api.post(`${apiBase}/${batch.id}/photos/`, fd, { timeout: 120000 });
      setPhotos(prev => [...prev, res.data.url as string]);
    } catch (e: any) {
      message.error(e?.response?.data?.error || "照片上传失败");
    } finally {
      hide();
    }
    return false;
  };
  const removePhoto = async (uid: string) => {
    const url = photos[Number(uid)];
    setPhotos(prev => prev.filter((_, i) => String(i) !== uid));
    // 只删本系统已落盘的文件；历史 base64 / 外链不动
    const m = typeof url === "string" ? url.match(/\/media\/nipt_workflow\/[^/]+\/[^/]+\/([^/?]+)$/) : null;
    if (m) {
      try { await api.delete(`${apiBase}/${batch.id}/photos/`, { params: { module: "extraction", name: m[1] } }); }
      catch { /* 文件删不掉不影响保存 */ }
    }
  };

  // Print table only
  const handlePrintTable = () => {
    let tableHTML = "";
    let title = "Extraction Plate";
    if (method === "MANUAL") {
      const el = document.getElementById("extraction-manual-table");
      if (el) { tableHTML = el.outerHTML; title = "Manual Extraction"; }
    } else if (method === "MAGNETIC_ROD") {
      const el = document.getElementById("extraction-magnetic-plates");
      if (el) { tableHTML = el.innerHTML; title = "Magnetic Rod Extraction"; }
    } else if (method === "AUTOMATED") {
      const el = document.getElementById("extraction-automated-table");
      if (el) { tableHTML = el.outerHTML; title = "Automated Extraction"; }
    }
    if (!tableHTML) return;
    const w = window.open("", "_blank", "width=1200,height=800");
    if (!w) return;
    w.document.write("<!DOCTYPE html><html><head><title>" + title + "</title><style>body{margin:20px;font-family:sans-serif}table{border-collapse:collapse;margin:16px auto}@media print{body{margin:0}}</style></head><body>" + tableHTML + "</body></html>");
    w.document.close();
    w.focus();
    w.print();
    w.close();
  };

  const save = async (opts?: { refresh?: boolean }) => {
    saveOkRef.current = false;
    try {
      const vals = await form.validateFields();
      setSaving(true);
      const payload = {
        extraction_method: method,
        region,
        extraction_data: {
          extraction_date: vals.extraction_date?.format("YYYY-MM-DD"),
          extraction_time: vals.extraction_time,
          dev_metal: devMetal.join("、"),
          dev_extractor: devExtractor.join("、"),
          dev_qubit: devQubit.join("、"),
          kit_type: vals.kit_type || "",
          reagent_lot: vals.reagent_lot || "",
          reagent_expiry: vals.reagent_expiry?.format("YYYY-MM") || "",
          plasma_volume: vals.plasma_volume,
          elution_volume: vals.elution_volume,
          temperature: vals.temperature,
          humidity: vals.humidity,
          step_confirmations: steps,
          manual_notes: manualNotes,
          magnetic_notes: magneticNotesRef.current,
          plate_skip_coords: plateSkipCoords,
          plate_layout: plateLayout,
          plate_kit_types: plateKitTypes,
          sample_results: sampleResults,
          photos,
        },
      };
      await api.post(`${apiBase}/${batch.id}/save_extraction/`, payload);
      message.success("核酸提取记录已保存");
      if (opts?.refresh !== false) onRefresh();
      saveOkRef.current = true;
    } catch (e: any) {
      if (e?.errorFields) { message.warning("请填写所有必填项"); return; }
      message.error(e?.response?.data?.error || "保存失败");
    } finally { setSaving(false); }
  }
  // 2026-10-21：把本页保存注册给「完成本步」（避免未保存的填写在完成时丢失）
  const saveFnRef = useRef(save);
  saveFnRef.current = save;
  useEffect(() => {
    registerTabSaver(async () => { await saveFnRef.current(); return saveOkRef.current; });
    return () => registerTabSaver(null);
  }, []);

  // 2026-10-21：签名前先保存 —— 否则签完 onRefresh 会把未保存的填写全部冲掉
  const openSign = async (role: "op" | "rv") => {
    await save({ refresh: false });
    // 已完成批次记录锁定（save 只补照片），不因未保存拦截签名
    if (batch.status !== "COMPLETED" && !saveOkRef.current) {
      message.warning("请先补全必填项并保存成功，再签名");
      return;
    }
    if (role === "op") setOpModal(true); else setRvModal(true);
  };


  // ── 2026-12-08：质控样本（既往阳性 + 有剩余血浆）──
  const [qcOpen, setQcOpen] = useState(false);
  const [qcLoading, setQcLoading] = useState(false);
  const [qcRows, setQcRows] = useState<any[]>([]);
  const [qcQuery, setQcQuery] = useState("");
  const [qcAdding, setQcAdding] = useState("");

  const loadQcCandidates = async (kw?: string) => {
    setQcLoading(true);
    try {
      const r = await api.get("/nipt/extraction/qc-candidates/", {
        params: { q: kw !== undefined ? kw : qcQuery, batch: batch.id },
      });
      setQcRows(r.data?.results || []);
    } catch (e: any) {
      message.error(e?.response?.data?.error || "加载质控候选失败");
    } finally {
      setQcLoading(false);
    }
  };

  const openQcPicker = () => { setQcOpen(true); loadQcCandidates(""); };

  const addQcSample = async (row: any) => {
    setQcAdding(row.id);
    try {
      const r = await api.post(`/nipt/extraction/${batch.id}/add-qc/`, { sample_id: row.id });
      message.success(r.data?.message || "已加入质控样本", 6);
      await loadQcCandidates();
      onRefresh?.();
    } catch (e: any) {
      message.error(e?.response?.data?.error || "加入失败");
    } finally {
      setQcAdding("");
    }
  };

  const { signed: opSigned, name: opSigner } = getSignStatus(edata, "operator");
  const { signed: rvSigned, name: rvSigner } = getSignStatus(edata, "reviewer");
  const [opModal, setOpModal] = useState(false);
  const [rvModal, setRvModal] = useState(false);
  // When no region selected, show all kits; otherwise show region-specific
  const kits = region
    ? (EXTRACTION_KITS[region] || [])
    : Object.values(EXTRACTION_KITS).flat();

  // ── Failed samples list ──
  const failedSamples = useMemo(() => {
    const list: any[] = [];
    Object.entries(sampleResults).forEach(([key, r]) => {
      if (r.status === "fail") {
        const idx = parseInt(key);
        const s = samples[idx];
        list.push({
          key,
          idx: idx + 1,
          vgId: s ? (s.sample_vg_id || s.sample_barcode || s.vg_id || s.sample_id || "-") : "-",
          patient: s?.sample_patient_id || s?.patient_name || "-",
          note: r.note || "-",
        });
      }
    });
    return list;
  }, [sampleResults, samples]);

  const failColumns = [
    { title: t("nipt.extraction.failedSampleSeq"), dataIndex: "idx", width: 60 },
    { title: t("nipt.extraction.failedSampleVgId"), dataIndex: "vgId", width: 150 },
    { title: t("nipt.extraction.failedSamplePatient"), dataIndex: "patient", width: 120 },
    { title: t("nipt.extraction.failedSampleResult"), dataIndex: "key", width: 60, render: () => <Tag color="red">Fail</Tag> },
    { title: t("nipt.extraction.failedSampleNote"), dataIndex: "note" },
  ];

  // ── Helpers ──
  const getLabel = (idx: number) => {
    const s = samples[idx];
    if (!s) return "-";
    const badge = getSampleBadgeLocal(idx);
    const vgId = s.sample_vg_id || s.sample_barcode || s.vg_id || s.sample_id || "-";
    const qcSuffix = s.is_qc ? "QC" : "";
    return badge.text ? badge.text + vgId + qcSuffix : vgId + qcSuffix;
  };
  const getSampleBadgeLocal = (idx: number) => getSampleBadge(samples[idx]);
  const getCellBgLocal = (idx?: number) => getCellBg(idx, samples);

  // ── 磁棒法孔板拖动换位 ──
  const parseSkipsOf = (s?: string) => new Set(
    String(s || "").split(",").map(x => x.trim().toUpperCase()).filter(x => /^[A-H](1[0-2]|[1-9])$/.test(x))
  );
  const sampleVgId = (idx: number) => {
    const s = samples[idx]; if (!s) return "";
    return (s.sample_vg_id || s.sample_barcode || s.vg_id || s.sample_id || "") + (s.is_qc ? "QC" : "");
  };
  const platesToLayout = (plates: { cells: { row: number; col: number; sampleIdx: number }[] }[]) => {
    const out: Record<string, Record<string, string>> = {};
    plates.forEach((p, pi) => {
      const m: Record<string, string> = {};
      p.cells.forEach(cc => {
        const vg = sampleVgId(cc.sampleIdx);
        if (vg) m[`${ROWS_8[cc.row]}${cc.col}`] = vg;
      });
      out[String(pi)] = m;
    });
    return out;
  };
  const isDropTarget = (pi: number, well: string) =>
    canDrag && !!magneticDragOver && magneticDragOver.pi === pi && magneticDragOver.well === well;
  const dragProps = (pi: number, well: string, plates: { cells: { row: number; col: number; sampleIdx: number }[] }[]) => {
    if (!canDrag) return {};
    return {
      draggable: true,
      onDragStart: (e: any) => {
        magneticDragRef.current = { pi, well };
        try { e.dataTransfer.setData("text/plain", ""); } catch {}
        e.dataTransfer.effectAllowed = "move";
      },
      onDragEnd: () => { magneticDragRef.current = null; setMagneticDragOver(null); },
      onDragOver: (e: any) => {
        const s0 = magneticDragRef.current;
        if (!s0) return;
        if (s0.pi === pi && s0.well === well) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        if (!magneticDragOver || magneticDragOver.pi !== pi || magneticDragOver.well !== well) setMagneticDragOver({ pi, well });
      },
      onDragLeave: () => setMagneticDragOver(p2 => (p2 && p2.pi === pi && p2.well === well ? null : p2)),
      onDrop: (e: any) => { e.preventDefault(); magneticDrop(pi, well, plates); },
    };
  };
  const magneticDrop = (targetPi: number, targetWell: string, plates: { cells: { row: number; col: number; sampleIdx: number }[] }[]) => {
    const srcPos = magneticDragRef.current;
    magneticDragRef.current = null;
    setMagneticDragOver(null);
    if (!srcPos) return;
    if (parseSkipsOf(plateSkipCoords[targetPi]).has(targetWell)) {
      message.warning(`${targetWell} 是跳过孔位，不能放置样本`);
      return;
    }
    if (srcPos.pi === targetPi && srcPos.well === targetWell) return;
    const base = Object.keys(plateLayout).length ? plateLayout : platesToLayout(plates);
    const next: Record<string, Record<string, string>> = {};
    Object.keys(base).forEach(k => { next[k] = { ...(base[k] || {}) }; });
    const maxPi = Math.max(srcPos.pi, targetPi);
    for (let p = 0; p <= maxPi; p++) if (!next[String(p)]) next[String(p)] = {};
    const a = next[String(srcPos.pi)][srcPos.well];
    const b = next[String(targetPi)][targetWell];
    if (!a && !b) return;
    if (b) next[String(srcPos.pi)][srcPos.well] = b; else delete next[String(srcPos.pi)][srcPos.well];
    if (a) next[String(targetPi)][targetWell] = a; else delete next[String(targetPi)][targetWell];
    setPlateLayout(next);
  };
  const resetMagneticLayout = () => {
    setPlateLayout({});
    message.success("已按规则重排孔板");
  };

  return (
    <div>
      {/* 质控样本入口（2026-12-08） */}
      {batch.status !== "COMPLETED" && (
        <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 8 }}>
          <Button onClick={openQcPicker}>＋ 质控样本</Button>
        </div>
      )}

      {/* Method & Region */}
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={8}>
          <Form.Item label={t("nipt.extraction.method")} required>
            <Select options={extractionMethods} value={method || undefined} onChange={setMethod} placeholder={t("nipt.extraction.selectMethod")} />
          </Form.Item>
        </Col>
        <Col span={8}>
          <Form.Item label={t("nipt.extraction.region")} required>
            <Select options={REGIONS} value={region || undefined} onChange={(v: string) => {
              setRegion(v);
              // 换区域 → 原设备不属于该区域，清空
              setDevMetal([]); setDevExtractor([]); setDevQubit([]);
            }} placeholder={t("nipt.extraction.selectRegion")} />
          </Form.Item>
        </Col>
      </Row>

      {/* 2026-11-10：提取设备（按区域；香港金属浴/提取仪各两台可多选） */}
      {EXT_DEVICES[region] && (
        <Row gutter={16} style={{ marginBottom: 8 }}>
          <Col span={8}>
            <Form.Item label="金属浴">
              <Select mode="multiple" allowClear placeholder="选择设备（可多选）" value={devMetal as string[]}
                onChange={(v: string[]) => setDevMetal(v)} options={devOpts("metal")} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item label="核酸提取仪">
              <Select mode="multiple" allowClear placeholder="选择设备（可多选）" value={devExtractor as string[]}
                onChange={(v: string[]) => setDevExtractor(v)} options={devOpts("extractor")} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item label="Qubit定量仪">
              <Select mode="multiple" allowClear placeholder="选择设备" value={devQubit as string[]}
                onChange={(v: string[]) => setDevQubit(v)} options={devOpts("qubit")} />
            </Form.Item>
          </Col>
        </Row>
      )}

      <Form form={form} layout="vertical">
        <Row gutter={16}>
          <Col span={6}><Form.Item name="extraction_date" label={t("nipt.extraction.experimentDate")} rules={[{ required: true }]}><DatePicker style={{ width: "100%" }} /></Form.Item></Col>
          <Col span={6}><Form.Item name="extraction_time" label={t("nipt.extraction.experimentTime")}><Input placeholder={t("nipt.extraction.timePlaceholder")} /></Form.Item></Col>
          <Col span={6}><Form.Item name="kit_type" label={t("nipt.extraction.kitType")} rules={[{ required: true }]}><Select options={kits} placeholder={t("nipt.extraction.kitPlaceholder")} showSearch optionFilterProp="label" /></Form.Item></Col>
        </Row>
        <Row gutter={16}>
          <Col span={6}><Form.Item name="reagent_lot" label={t("nipt.extraction.reagentLot")} rules={[{ required: true }]}><Input placeholder={t("nipt.extraction.lotPlaceholder")} /></Form.Item></Col>
          <Col span={6}><Form.Item name="reagent_expiry" label={t("nipt.extraction.expiry")}><Input placeholder="YYYY-MM" /></Form.Item></Col>
          <Col span={6}><Form.Item name="plasma_volume" label={t("nipt.extraction.plasmaVolume")} rules={[{ required: true }]}><InputNumber min={0} step={0.1} style={{ width: "100%" }} placeholder={t("nipt.extraction.plasmaPlaceholder")} /></Form.Item></Col>
          <Col span={6}><Form.Item name="elution_volume" label={t("nipt.extraction.elutionVolume")} rules={[{ required: true }]}><InputNumber min={0} style={{ width: "100%" }} placeholder={t("nipt.extraction.elutionPlaceholder")} /></Form.Item></Col>
        </Row>
        <Row gutter={16}>
          <Col span={6}><Form.Item name="temperature" label={t("nipt.extraction.temperature")}><InputNumber min={0} max={50} step={0.1} style={{ width: "100%" }} placeholder={t("nipt.extraction.tempPlaceholder")} /></Form.Item></Col>
          <Col span={6}><Form.Item name="humidity" label={t("nipt.extraction.humidity")}><InputNumber min={0} max={100} style={{ width: "100%" }} placeholder={t("nipt.extraction.humidityPlaceholder")} /></Form.Item></Col>
        </Row>
      </Form>

      <Card title={t("nipt.extraction.stepConfirm")} size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
          {STEPS.map(step => {
            const stepLabelMap: Record<string, string> = {
              uv_prep: t("nipt.extraction.stepUvPrep"),
              reagent_prep: t("nipt.extraction.stepReagentPrep"),
              sample_prep: t("nipt.extraction.stepSamplePrep"),
              on_machine: t("nipt.extraction.stepOnMachine"),
              cleanup: t("nipt.extraction.stepCleanup"),
            };
            const manualHide = method === "MANUAL" && (step.key === "uv_prep" || step.key === "on_machine");
            return (
              <Checkbox key={step.key} checked={!!steps[step.key]} onChange={() => toggleStep(step.key)} style={manualHide ? { opacity: 0.4 } : undefined}>
                {stepLabelMap[step.key] || step.label}{manualHide ? " " + t("nipt.extraction.manualSkip") : ""}
              </Checkbox>
            );
          })}
        </Space>
      </Card>

      {/* Color legend for test option and twin markers */}
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 12, fontSize: 12, color: "#666" }}>
        <span>{t("nipt.extraction.legend")}</span>
        <span style={{ background: "#e6f4ff", padding: "2px 8px", borderRadius: 3, border: "1px solid #91caff" }}>{t("nipt.extraction.legendPlus")}</span>
        <span style={{ background: "#f6ffed", padding: "2px 8px", borderRadius: 3, border: "1px solid #b7eb8f" }}>{t("nipt.extraction.legendBasic")}</span>
        <span style={{ background: "#e8d5f5", padding: "2px 8px", borderRadius: 3, border: "1px solid #c9a2e0" }}>{t("nipt.extraction.legendBasicAll")}</span>
        <span>{t("nipt.extraction.legendTwin")}</span>
      </div>

      {/* ═══ MANUAL ═══ */}
      {method === "MANUAL" && (() => {
        const TH = { border: "1px solid #bbb", padding: "4px 6px", textAlign: "center" as const, fontWeight: 700, background: "#e8e8e8", fontSize: 12 };
        const TD_NUM = { border: "1px solid #d9d9d9", padding: "3px 6px", textAlign: "center" as const, fontWeight: 600, color: "#595959", fontSize: 12, minWidth: 36 };
        const TD_SAMPLE = { border: "1px solid #d9d9d9", padding: "3px 6px", fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" as const, minWidth: 90, color: "#1d1d1d" };
        const totalSamples = samples.length;
        return (
          <Card
            title={`${t("nipt.extraction.manualTitle")} (${totalSamples} samples, 48 ${t("nipt.extraction.samplePositions")})`}
            extra={<div style={{display:"flex",alignItems:"flex-start",gap:8}}><Button size="small" onClick={handlePrintTable}>{t("nipt.extraction.printTable")}</Button><Input.TextArea placeholder={t("nipt.extraction.manualNotes")} value={manualNotes} onChange={e => setManualNotes(e.target.value)} autoSize={{ minRows: 1, maxRows: 3 }} style={{ width: 320, fontSize: 12 }} allowClear /></div>}
            size="small" style={{ marginBottom: 8 }} bodyStyle={{ padding: 0 }}
          >
            <table id="extraction-manual-table" style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
              <colgroup>
                <col style={{ width: "11%" }} /><col style={{ width: "22.33%" }} />
                <col style={{ width: "11%" }} /><col style={{ width: "22.33%" }} />
                <col style={{ width: "11%" }} /><col style={{ width: "22.33%" }} />
              </colgroup>
              <thead><tr style={{ background: "#e8e8e8" }}><th style={TH}>{t("nipt.extraction.manualSeq")}</th><th style={TH}>{t("nipt.extraction.manualVgId")}</th><th style={TH}>{t("nipt.extraction.manualSeq")}</th><th style={TH}>{t("nipt.extraction.manualVgId")}</th><th style={TH}>{t("nipt.extraction.manualSeq")}</th><th style={TH}>{t("nipt.extraction.manualVgId")}</th></tr></thead>
              <tbody>
                {[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15].map(row => {
                  const bg = row % 2 === 0 ? "#fff" : "#f5f5f5";
                  const c0 = row, c1 = 16+row, c2 = 32+row;
                  const l0 = getLabel(c0), l1 = getLabel(c1), l2 = getLabel(c2);
                  return (
                    <tr key={`r${row}`} style={{ background: bg }}>
                      <td style={TD_NUM}>{c0+1}</td>
                      <SampleCell label={l0} sampleIdx={c0} results={sampleResults} onChange={setSampleResult} cellStyle={{...TD_SAMPLE, background: getCellBgLocal(c0)}} />
                      <td style={TD_NUM}>{c1+1}</td>
                      <SampleCell label={l1} sampleIdx={c1} results={sampleResults} onChange={setSampleResult} cellStyle={{...TD_SAMPLE, background: getCellBgLocal(c1)}} />
                      <td style={TD_NUM}>{c2+1}</td>
                      <SampleCell label={l2} sampleIdx={c2} results={sampleResults} onChange={setSampleResult} cellStyle={{...TD_SAMPLE, background: getCellBgLocal(c2)}} />
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div style={{ textAlign: "center", padding: "4px 0" }}>
              <Text type="secondary" style={{ fontSize: 11 }}>{t("nipt.extraction.manualHint")}</Text>
            </div>
          </Card>
        );
      })()}

      {/* ═══ MAGNETIC ROD ═══ */}
      {method === "MAGNETIC_ROD" && (() => {
        // Build plates with skip-aware sample placement
        const plates: { cells: {row:number; col:number; sampleIdx:number}[] }[] = [];
        let si = 0; // sample index
        let pi = 0; // plate index
        while (si < samples.length) {
          const skips = plateSkipCoords[pi] || "";
          const skipSet = new Set(skips.split(",").map((s: string) => s.trim().toUpperCase()).filter((s: string) => /^[A-H](1[0-2]|[1-9])$/.test(s)));
          const cells: {row:number; col:number; sampleIdx:number}[] = [];
          // Col 1 rows A-H
          for (let r = 0; r < 8; r++) {
            if (skipSet.has(`${ROWS_8[r]}1`)) continue;
            if (si < samples.length) cells.push({row: r, col: 1, sampleIdx: si++});
          }
          // Col 7 rows A-H
          for (let r = 0; r < 8; r++) {
            if (skipSet.has(`${ROWS_8[r]}7`)) continue;
            if (si < samples.length) cells.push({row: r, col: 7, sampleIdx: si++});
          }
          if (cells.length > 0) { plates.push({ cells }); pi++; }
          else break;
        }
        const defaultTotalPlates = plates.length;
        // ── 位置覆盖（拖动换位后以 plateLayout 为准）──
        const vgIdOfIdx = (idx: number) => {
          const s = samples[idx]; if (!s) return "";
          return (s.sample_vg_id || s.sample_barcode || s.vg_id || s.sample_id || "") + (s.is_qc ? "QC" : "");
        };
        const idxByVgId: Record<string, number> = {};
        samples.forEach((_s: any, i: number) => { const v = vgIdOfIdx(i); if (v) idxByVgId[v] = i; });
        const layoutKeys = Object.keys(plateLayout);
        let useLayout = false;
        if (layoutKeys.length > 0) {
          const layIds = new Set<string>();
          layoutKeys.forEach(k => Object.values(plateLayout[k] || {}).forEach(v => { if (v) layIds.add(v as string); }));
          const curIds = new Set<string>(Object.keys(idxByVgId));
          useLayout = layIds.size > 0 && layIds.size === curIds.size && [...layIds].every(v => curIds.has(v));
        }
        if (useLayout) {
          const layoutMax = Math.max(...layoutKeys.map(k => parseInt(k, 10) + 1));
          const total = Math.max(layoutMax, defaultTotalPlates);
          const laidOut: { cells: {row:number; col:number; sampleIdx:number}[] }[] = [];
          for (let p = 0; p < total; p++) {
            const m = plateLayout[String(p)] || {};
            const cells: {row:number; col:number; sampleIdx:number}[] = [];
            Object.entries(m).forEach(([well, vg]) => {
              const row = ROWS_8.indexOf(String(well).charAt(0));
              const col = parseInt(String(well).slice(1), 10);
              const sx = idxByVgId[vg as string];
              if (row >= 0 && col >= 1 && sx !== undefined) cells.push({ row, col, sampleIdx: sx });
            });
            laidOut.push({ cells });
          }
          plates.length = 0;
          laidOut.forEach(p => plates.push(p));
        }
        const totalPlates = plates.length;
        return (
          <div id="extraction-magnetic-plates">
            {plates.map((plate, pIdx) => {
              const skips = plateSkipCoords[pIdx] || "";
              const skipSet = new Set(skips.split(",").map((s: string) => s.trim().toUpperCase()).filter((s: string) => /^[A-H](1[0-2]|[1-9])$/.test(s)));
              // Build lookup: "row:col" -> sampleIdx
              const cellMap = new Map<string, number>();
              plate.cells.forEach(c => cellMap.set(`${ROWS_8[c.row]}:${c.col}`, c.sampleIdx));
              const plateNo = `P${pIdx + 1}`;
              return (
                <div key={pIdx}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6, fontSize: 12 }}>
                    <span style={{ color: "#666", whiteSpace: "nowrap" }}>{plateNo} 跳过孔位:</span>
                    <Input
                      size="small"
                      placeholder="如 B1,C7"
                      value={skips}
                      onChange={e => { setPlateLayout({}); setPlateSkipCoords(prev => ({...prev, [pIdx]: e.target.value.toUpperCase()})); }}
                      style={{ width: 160 }}
                    />
                    {canDrag && <Button size="small" onClick={resetMagneticLayout}>按规则重排</Button>}
                    {canDrag && <Text type="secondary" style={{ fontSize: 11 }}>（可直接拖动样本换位，支持跨板）</Text>}
                  </div>
                <Card key={pIdx} title={<div style={{ display: "flex", alignItems: "center", gap: 12 }}><span>{plateNo} {t("nipt.extraction.magneticRod")} Plate {pIdx+1}/{totalPlates} ({plate.cells.length} samples)</span>{batch.region === "HONGKONG" && <Select size="small" style={{ width: 90 }} placeholder="试剂盒" value={plateKitTypes[pIdx] || undefined} onChange={(v: string) => setPlateKitTypes(prev => ({...prev, [pIdx]: v}))} options={[{ value: "round", label: "圆底" }, { value: "conical", label: "锥底" }]} allowClear />}</div>} size="small" style={{ marginBottom: 8 }} bodyStyle={{ padding: "4px 8px" }}
                  extra={<Input.TextArea placeholder={`${plateNo} ${t("nipt.extraction.magneticNotes")}`} defaultValue={magneticNotesRef.current[pIdx]||""} onChange={e=>{magneticNotesRef.current[pIdx]=e.target.value}} autoSize={{minRows:1,maxRows:2}} style={{width:240,fontSize:11}} allowClear />}
                >
                  <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 11 }}>
                    <colgroup><col style={{width:"3%"}} />{COLS_12.map(c=><col key={c} style={{width:c===6||c===12?"10%":"7.5%"}} />)}</colgroup>
                    <thead><tr style={{background:"#e8e8e8"}}><th style={{border:"1px solid #bbb",padding:"2px 4px",fontSize:11}}></th>{COLS_12.map(c=><th key={c} style={{border:"1px solid #bbb",padding:"2px 4px",textAlign:"center",fontSize:11,fontWeight:700,background:(c===6||c===12)?"#fff1f0":"#e8e8e8",color:(c===6||c===12)?"#cf1322":"#333"}}>{c}</th>)}</tr></thead>
                    <tbody>
                      {ROWS_8.map((r,rowIdx)=>{
                        const bg = rowIdx%2===0?"#fff":"#f5f5f5";
                        const col1Idx = cellMap.get(`${r}:1`);
                        const col7Idx = cellMap.get(`${r}:7`);
                        const s1 = col1Idx !== undefined ? getLabel(col1Idx) : "";
                        const s7 = col7Idx !== undefined ? getLabel(col7Idx) : "";
                        const skipped1 = skipSet.has(`${r}1`);
                        const skipped7 = skipSet.has(`${r}7`);
                        return (<tr key={r} style={{background:bg}}>
                          <td style={{border:"1px solid #d9d9d9",padding:"3px 4px",textAlign:"center",fontWeight:600,color:"#595959",fontSize:11}}>{r}</td>
                          {COLS_12.map(c=>{
                            const isProductCol=c===6||c===12;
                            if(isProductCol) return <td key={c} style={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,background:"#fff1f0",minHeight:28,verticalAlign:"middle"}}><span style={{color:"#cf1322",fontWeight:600}}>产物</span></td>;
                            if(c===1) {
                              if(skipped1) return <td key={c} style={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,background:"#fff2f0",minHeight:28,verticalAlign:"middle",color:"#cf1322"}}>✕</td>;
                              if(s1) return <SampleCell key={c} label={s1} sampleIdx={col1Idx!} results={sampleResults} onChange={setSampleResult} cellStyle={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,minHeight:28,verticalAlign:"middle",outline: isDropTarget(pIdx, `${r}1`) ? "2px dashed #1677ff" : undefined,outlineOffset:-2}} tdProps={dragProps(pIdx, `${r}1`, plates)} />;
                            }
                            if(c===7) {
                              if(skipped7) return <td key={c} style={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,background:"#fff2f0",minHeight:28,verticalAlign:"middle",color:"#cf1322"}}>✕</td>;
                              if(s7) return <SampleCell key={c} label={s7} sampleIdx={col7Idx!} results={sampleResults} onChange={setSampleResult} cellStyle={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,minHeight:28,verticalAlign:"middle",outline: isDropTarget(pIdx, `${r}7`) ? "2px dashed #1677ff" : undefined,outlineOffset:-2}} tdProps={dragProps(pIdx, `${r}7`, plates)} />;
                            }
                            {
                              const isSampleCol = (c === 1 || c === 7);
                              const wellStr = `${r}${c}`;
                              return <td key={c}
                                {...(isSampleCol ? dragProps(pIdx, wellStr, plates) : {})}
                                style={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,background:bg,minHeight:28,verticalAlign:"middle",outline: isDropTarget(pIdx, wellStr) ? "2px dashed #1677ff" : undefined,outlineOffset:-2}}></td>;
                            }
                          })}
                        </tr>);
                      })}
                    </tbody>
                  </table>
                </Card>
                </div>
              );
            })}
          </div>
        );
      })()}
      <div style={{textAlign:"right",marginBottom:8}}><Button size="small" onClick={handlePrintTable}>{t("nipt.extraction.printTable")}</Button></div>

      {/* ═══ AUTOMATED ═══ */}
      {method === "AUTOMATED" && (() => {
        const totalCells = 96;
        const ROWS = 8;
        const isFull = samples.length >= totalCells;
        const numCols = Math.min(Math.ceil(samples.length / ROWS), 12);
        const startCol = isFull ? 1 : Math.floor((12 - numCols) / 2) + 1;
        // Sort sample indices by VG ID ascending for left-to-right top-to-bottom filling
        const sortedIndices = samples
          .map((s: any, i: number) => ({ i, id: (s.sample_vg_id || s.sample_barcode || '').toString() }))
          .sort((a: any, b: any) => a.id.localeCompare(b.id, undefined, { numeric: true }))
          .map((x: any) => x.i);
        const cellMap: Record<string, number> = {};
        let sortedPos = 0;
        for (let c = startCol; c < startCol + numCols; c++) { for (let row=0;row<ROWS;row++) { cellMap[`${ROWS_8[row]}${c}`]=sortedIndices[sortedPos]; sortedPos++; } }
        return (
          <Card title={`${t("nipt.extraction.automatedTitle")} (${samples.length} samples, ${totalCells} ${t("nipt.extraction.wells")})`} size="small" style={{marginBottom:8}} bodyStyle={{padding:"4px 8px"}}
            extra={<div style={{display:"flex",alignItems:"flex-start",gap:8}}><Button size="small" onClick={handlePrintTable}>{t("nipt.extraction.printTable")}</Button><Input.TextArea placeholder={t("nipt.extraction.automatedNotes")} defaultValue={magneticNotesRef.current["auto"]||""} onChange={e=>{magneticNotesRef.current["auto"]=e.target.value}} autoSize={{minRows:1,maxRows:2}} style={{width:260,fontSize:11}} allowClear /></div>}
          >
            <table id="extraction-automated-table" style={{width:"100%",borderCollapse:"collapse",fontSize:11}}>
              <colgroup><col style={{width:"3%"}} />{COLS_12.map(c=><col key={c} style={{width:"8.08%"}} />)}</colgroup>
              <thead><tr style={{background:"#e8e8e8"}}><th style={{border:"1px solid #bbb",padding:"2px 4px",fontSize:11}}></th>{COLS_12.map(c=><th key={c} style={{border:"1px solid #bbb",padding:"2px 4px",textAlign:"center",fontSize:11,fontWeight:700}}>{c}</th>)}</tr></thead>
              <tbody>
                {ROWS_8.map((r,rowIdx)=>{
                  const bg=rowIdx%2===0?"#fff":"#f5f5f5";
                  return (<tr key={r} style={{background:bg}}>
                    <td style={{border:"1px solid #d9d9d9",padding:"3px 4px",textAlign:"center",fontWeight:600,color:"#595959",fontSize:11}}>{r}</td>
                    {COLS_12.map(c=>{
                      const wl=`${r}${c}`; const idx=cellMap[wl];
                      const label=idx!==undefined&&idx<samples.length?(getLabel(idx)):"";
                      if(!label) return <td key={c} style={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,background:getCellBgLocal(idx),minHeight:28,verticalAlign:"middle"}}></td>;
                      return <SampleCell key={c} label={label} sampleIdx={idx} results={sampleResults} onChange={setSampleResult} cellStyle={{border:"1px solid #d9d9d9",padding:"2px 3px",textAlign:"center",fontSize:10,minHeight:28,verticalAlign:"middle",background:getCellBgLocal(idx)}} />;
                    })}
                  </tr>);
                })}
              </tbody>
            </table>
            <div style={{textAlign:"center",padding:"4px 0"}}><Text type="secondary" style={{fontSize:11}}>{isFull?"96 孔满板，从左到右从上到下依次填充":`居中 ${numCols} 列（${startCol}-${startCol+numCols-1}），从左到右从上到下`}</Text></div>
          </Card>
        );
      })()}

      {/* ═══ FAILED SAMPLES SUMMARY ═══ */}
      {failedSamples.length > 0 && (
        <Card title={`失败样本 (${failedSamples.length})`} size="small" style={{ marginBottom: 8, border: "1px solid #ffccc7" }} bodyStyle={{ padding: "8px" }}>
          <Table dataSource={failedSamples} columns={failColumns} rowKey="key" size="small" pagination={false} />
        </Card>
      )}

      {/* ── Photos ── */}
      <Card size="small" title="实验照片" style={{ marginBottom: 16 }}>
        <Upload
          listType="picture-card"
          fileList={photos.map((url, i) => ({ uid: String(i), name: `photo-${i}.jpg`, status: "done" as const, url }))}
          beforeUpload={beforeUpload}
          onRemove={(f) => removePhoto(f.uid)}
          accept="image/*"
        >
          <div><PlusOutlined /><div style={{ marginTop: 8, fontSize: 12 }}>拍照/上传</div></div>
        </Upload>
      </Card>

      {/* Actions & Signatures */}
      <Space>
        <Button type="primary" onClick={() => save()} loading={saving}>{t("nipt.extraction.saveRecord")}</Button>
        {opSigned ? <Button style={{color:"#52c41a",borderColor:"#52c41a"}} onClick={() => openSign("op")}>{t("nipt.extraction.operatorLabel")}: {opSigner} ✓</Button> : <Button onClick={() => openSign("op")}>{t("nipt.extraction.operatorSign")}</Button>}
        {rvSigned ? <Button style={{color:"#52c41a",borderColor:"#52c41a"}} onClick={() => openSign("rv")}>{t("nipt.extraction.reviewerLabel")}: {rvSigner} ✓</Button> : <Button onClick={() => openSign("rv")}>{t("nipt.extraction.reviewerSign")}</Button>}
      </Space>
      <Modal
        open={qcOpen}
        title="添加质控样本（既往阳性 · 有剩余血浆）"
        width={900}
        footer={null}
        onCancel={() => setQcOpen(false)}
        destroyOnClose
      >
        <Space style={{ marginBottom: 10 }}>
          <Input.Search
            placeholder="样本号 / VG ID / 姓名"
            allowClear
            style={{ width: 320 }}
            value={qcQuery}
            onChange={(e) => setQcQuery(e.target.value)}
            onSearch={(v) => loadQcCandidates(v)}
          />
          <Button onClick={() => loadQcCandidates()}>刷新</Button>
          <span style={{ color: "#8c8c8c", fontSize: 12 }}>
            加入后自动扣 1 管血浆，并写审计（QC_USED）
          </span>
        </Space>
        {qcLoading ? (
          <div style={{ padding: 30, textAlign: "center" }}><Spin /></div>
        ) : qcRows.length === 0 ? (
          <Empty description="暂无阳性且有剩余血浆的样本" />
        ) : (
          <Table
            size="small"
            rowKey="id"
            dataSource={qcRows}
            pagination={{ pageSize: 8, size: "small" }}
            columns={[
              { title: "样本号", dataIndex: "sample_id", width: 150 },
              { title: "VG ID", dataIndex: "vg_id", width: 110 },
              { title: "姓名", dataIndex: "patient_name", width: 160, ellipsis: true },
              {
                title: "阳性项", dataIndex: "positive", width: 160,
                render: (v: string[]) => (v || []).map((x) => <Tag key={x} color="red">{x}</Tag>),
              },
              { title: "结果", dataIndex: "result", width: 120, render: (v: string) => v || "-" },
              {
                title: "剩余血浆", dataIndex: "plasma_remaining", width: 90,
                render: (v: number) => <b>{v} 管</b>,
              },
              { title: "来源生信批次", dataIndex: "source_bio_batch", width: 170, render: (v: string) => v || "-" },
              {
                title: "", key: "op", width: 90, fixed: "right" as const,
                render: (_: any, r: any) => (
                  <Button
                    size="small"
                    type="primary"
                    loading={qcAdding === r.id}
                    onClick={() => addQcSample(r)}
                  >
                    加入
                  </Button>
                ),
              },
            ]}
          />
        )}
      </Modal>

      <NiptSignerModal open={opModal} role="operator" roleLabel={t("nipt.extraction.operatorLabel")} batchId={batch.id} currentSigner={opSigner||null} signUrl={`${apiBase}/${batch.id}/extraction/sign/`} onDone={()=>{setOpModal(false);onRefresh()}} onCancel={()=>setOpModal(false)} />
      <NiptSignerModal open={rvModal} role="reviewer" roleLabel={t("nipt.extraction.reviewerLabel")} batchId={batch.id} currentSigner={rvSigner||null} signUrl={`${apiBase}/${batch.id}/extraction/sign/`} onDone={()=>{setRvModal(false);onRefresh()}} onCancel={()=>setRvModal(false)} />
    </div>
  );
}
