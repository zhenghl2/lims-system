// NipptPreProcessing.tsx — NIPPT 前处理模块
import { useState, useEffect, useCallback, useRef } from "react";
import {
  ConfigProvider, Card, Table, Button, Tag, Tabs, Modal, message, Typography,
  Input, Select, InputNumber, Space, Popconfirm,
  Checkbox, Divider, Upload, Image, DatePicker, TimePicker, Tooltip } from "antd";
import {
  PlusOutlined, ReloadOutlined,
  MenuFoldOutlined, MenuUnfoldOutlined,
  CameraOutlined, LoadingOutlined,
  UndoOutlined } from "@ant-design/icons";
import { casesApi } from "../api";
import apiClient from "../api/client";
import { uploadNipptPhoto, deleteNipptPhoto, migrateLegacyNipptPhotos, isRemotePhoto } from "../utils/nipptPhoto";
import dayjs from "dayjs";
import { confirmBatchDelete } from "../utils/batchDelete";

const { Text, Title } = Typography;

const SAMPLE_TYPE_OPTIONS = [
  { value: "BLOOD", label: "血液" },
  { value: "DBS", label: "血痕" },
  { value: "HAIR", label: "毛发" },
  { value: "NAIL", label: "指甲" },
  { value: "SWAB", label: "口拭子" },
  { value: "SEMEN", label: "精液" },
  { value: "TOOTHBRUSH", label: "牙刷" },
  { value: "CIGARETTE", label: "烟头" },
  { value: "BOTTLE", label: "水瓶" },
  { value: "BEARD", label: "胡须" },
  { value: "FLOSS", label: "牙线" },
  { value: "SEMSTAIN", label: "精斑" },
  { value: "GUM", label: "口香糖" },
];

/** 实验/剩余样本类型的可选项：只能从该样本「收到样本类型」里选（母亲也是血液，同样受限）。
 *  收到类型为空（旧数据）时回退全量，避免下拉为空无法操作。 */
/** 前处理设备（2026-11-09）：按签收地给设备号；高速离心机可多选（厦门两台）
 *  · 厦门 低速 YSFH-EI-003、高速 YSFH-EI-020-01 / YSFH-EI-020-02
 *  · 香港 低速 VBL-TLD-01、高速 VBL-TG-01
 */
const PP_DEVICE_BY_REGION: Record<"XIAMEN" | "HONGKONG", { low: string[]; high: string[] }> = {
  XIAMEN: {
    low: ["YSFH-EI-003（低速）"],
    high: ["YSFH-EI-020-01（高速）", "YSFH-EI-020-02（高速）"],
  },
  HONGKONG: {
    low: ["VBL-TLD-01（低速）"],
    high: ["VBL-TG-01（高速）"],
  },
};
const ppSplitDev = (v: any): string[] =>
  Array.isArray(v) ? v.filter(Boolean) : String(v || "").split("、").map((x) => x.trim()).filter(Boolean);
const ppJoinDev = (arr?: string[] | null): string => (arr || []).filter(Boolean).join("、");
/** 批次签收地 → 设备配置 key；混地区/未知 → ""（两地并集、不设默认） */
const ppRegionKey = (loc?: string): "XIAMEN" | "HONGKONG" | "" => {
  const t = String(loc || "");
  if (!t || t.includes("/")) return "";
  if (t.includes("香港") || t.toUpperCase().includes("HONGKONG")) return "HONGKONG";
  if (t.includes("厦门") || t.toUpperCase().includes("XIAMEN")) return "XIAMEN";
  return "";
};

const typeOptionsFor = (r: { received_sample_types?: string[]; experiment_sample_type?: string }) => {
  const received = (r.received_sample_types || []).filter(Boolean);
  if (!received.length) return SAMPLE_TYPE_OPTIONS;
  const opts = SAMPLE_TYPE_OPTIONS.filter(o => received.includes(o.value));
  // 兼容：选项里没有的（历史/新类型）也列出，避免值无法显示
  received.forEach(t => { if (!opts.find(o => o.value === t)) opts.push({ value: t, label: t }); });
  // 2026-10-21：当前「实验样本类型」也要在选项里 —— 更正后的类型可能不在收到类型中，
  // 否则下拉会直接显示原始代码（如 SEMSTAIN）而不是中文名。
  const cur = (r.experiment_sample_type || "").trim();
  if (cur && !opts.find(o => o.value === cur)) {
    const known = SAMPLE_TYPE_OPTIONS.find(o => o.value === cur);
    opts.push(known || { value: cur, label: cur });
  }
  return opts;
};

const CONDITION_OPTIONS = [
  { value: "OK", label: "合格" },
  { value: "HEMOLYZED", label: "融血" },
  { value: "LOW_VOLUME", label: "体积不足" },
  { value: "OTHER", label: "其他" },
];

interface PendingEntry {
  case_id: string;
  case_number: string;
  patient_name: string;
  role: string;
  category: string;
  sample_types: string[];
  case_sample_ids: string[];
  test_sample_id: string | null;
  receipt_location?: string;
}

interface PreSample {
  id: string;
  patient_name: string;
  role: string;
  category: string;
  case_sample_ids: string[];
  sample_condition: string;
  aliquot_tubes: number;
  plasma_volume: number | null;
  experiment_sample_type: string;
  elution_volume: number | null;
  dna_concentration: number | null;
  qc_status: string;
  qc_note: string;
  test_sample_id: string | null;
  received_sample_types: string[];
  remaining_sample_types: string[];
  /** 2026-11-30：这个人在案例里已有的样本类型（含阶段），下拉用来置灰 */
  owned_sample_types?: { value: string; test_id: string; stage: string; stage_label: string; in_batch: boolean }[];
  /** 服务端已有的手动覆盖值（有值=之前人工改过） */
  remaining_override?: string[] | null;
  /** 本次是否人工改过「剩余样本类型」：改过才提交 override，否则交回服务端算默认 */
  remaining_edited?: boolean;
}

interface BatchItem {
  id: string;
  batch_number: string;
  status: string;
  status_display: string;
  sample_count: number;
  female_count: number;
  male_blood_count: number;
  male_other_count: number;
  created_at: string;
  receipt_location?: string;
}

interface BatchDetail extends BatchItem {
  female_samples: PreSample[];
  male_blood_samples: PreSample[];
  male_other_samples: PreSample[];
  processing_data: any;
  operator?: string; reviewer?: string; experiment_time?: string;
}

export default function NipptPreProcessing() {
  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedBatch, setSelectedBatch] = useState<BatchDetail | null>(null);
  const [batchLoading, setBatchLoading] = useState(false);
  const [ppDate, setPpDate] = useState<string>("");      // 女性日期
  const [ppTime, setPpTime] = useState<string>("");      // 女性时间
  const [ppDateM, setPpDateM] = useState<string>("");    // 男性日期
  const [ppTimeM, setPpTimeM] = useState<string>("");    // 男性时间
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  // New batch modal
  const [modalOpen, setModalOpen] = useState(false);
  const [pendingData, setPendingData] = useState<{
    female_count: number; male_blood_count: number; male_other_count: number;
    total_pending: number; entries: PendingEntry[];
  } | null>(null);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [pendingSearch, setPendingSearch] = useState("");
  const [pendingLoc, setPendingLoc] = useState<string | undefined>(undefined);
  const [batchNumberPreview, setBatchNumberPreview] = useState("");

  // Active tab
  const [activeTab, setActiveTab] = useState("female");

  // Photo upload（男女独立）
  const [photosF, setPhotosF] = useState<string[]>([]);
  const [photosM, setPhotosM] = useState<string[]>([]);
  const [uploading, setUploading] = useState(0);
  const pendingUploads = useRef<Promise<void>[]>([]);
  // 待删除的照片（保存成功后才真正删文件）
  const pendingPhotoDeletes = useRef<{ side: "f" | "m"; url: string }[]>([]);
  const draftSkipRef = useRef(false);
const PERSONS = ["吴书凌","叶丽婷","何家宇","胡煜敏","付慧珠","杜兴琼","龙雨青","张斯栋","郭爽洁","林琦","林洋鸿","杨思婷","李彩娟"];

/** 操作人/审核人：多选（数组）↔ 存储文本（顿号分隔；兼容历史单值） */
const joinPersons = (v?: string[] | string | null): string =>
  Array.isArray(v) ? v.filter(Boolean).join("、") : (v || "");
const splitPersons = (v?: string | string[] | null): string[] =>
  Array.isArray(v) ? v.filter(Boolean)
    : (v || "").split("、").map((x: string) => x.trim()).filter(Boolean);


// 签收地（receipt_location）：厦门 / 香港
const LOC_OPTIONS = [
  { label: "厦门", value: "XIAMEN" },
  { label: "香港", value: "HONGKONG" },
];
const LOC_LABEL: Record<string, string> = { XIAMEN: "厦门", HONGKONG: "香港" };

// 女性操作人/审核人
const [operators, setOperators] = useState<Record<string,string[]>>({});
const [reviewers, setReviewers] = useState<Record<string,string[]>>({});
// 男性操作人/审核人
const [operatorsM, setOperatorsM] = useState<Record<string,string[]>>({});
// 离心机设备（2026-11-09，男女各一套）：低速 / 高速可多选，多选用「、」拼
const [devLowF, setDevLowF] = useState<string>("");
const [devHighF, setDevHighF] = useState<string>("");
const [devLowM, setDevLowM] = useState<string>("");
const [devHighM, setDevHighM] = useState<string>("");
const ppDevRef = useRef<Record<string, Record<string, { no?: string }>>>({});
const [reviewersM, setReviewersM] = useState<Record<string,string[]>>({});
// 照片 ref 镜像：保证保存/校验时读到最新值（防闭包旧快照）
const photosFRef = useRef<string[]>([]);
const photosMRef = useRef<string[]>([]);
const setPhotosFSync = (next: string[]) => { photosFRef.current = next; setPhotosF(next); };
const setPhotosMSync = (next: string[]) => { photosMRef.current = next; setPhotosM(next); };

  // ===== Data fetching =====
  const deleteBatch = async (id: string, batchNumber: string) => {
    try {
      await (casesApi as any).deletePreprocessingBatch(id);
      message.success(`批次 ${batchNumber} 已删除`);
      setSelectedBatch(null);
      fetchBatches();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除失败");
    }
  };

  const fetchBatches = useCallback(async () => {
    setLoading(true);
    try {
      const res = await (casesApi as any).listPreprocessingBatches();
      setBatches(res.data?.results || []);
    } catch {
      // silent
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchBatches(); }, [fetchBatches]);

// 2026-11-09：拉一次离心机「按地区记住的上次选择」
useEffect(() => {
  (async () => {
    try {
      const r = await (casesApi as any).preprocessingDeviceDefaults?.();
      ppDevRef.current = (r && r.data) || {};
    } catch { /* 读不到就不带值，不影响手工选择 */ }
  })();
}, []);

/** 该批次的设备选项（混地区/未知 → 两地并集） */
const ppDevCfg = (loc?: string) => {
  const k = ppRegionKey(loc);
  if (k) return PP_DEVICE_BY_REGION[k];
  return {
    low: Array.from(new Set([...PP_DEVICE_BY_REGION.XIAMEN.low, ...PP_DEVICE_BY_REGION.HONGKONG.low])),
    high: Array.from(new Set([...PP_DEVICE_BY_REGION.XIAMEN.high, ...PP_DEVICE_BY_REGION.HONGKONG.high])),
  };
};
/** 取值顺序：本批次已存 > 该地区上次保存 > 该地区默认（只有唯一型号时才默认） */
const ppDevValue = (pd: any, key: "dev_low" | "dev_high", side: "f" | "m", loc?: string) => {
  const cfg = ppDevCfg(loc);
  const sideKey = side === "f" ? "female" : "male";
  const own = ppSplitDev(pd?.[`${key}_${sideKey}`]);
  if (own.length) return ppJoinDev(own);
  const regKey = ppRegionKey(loc);
  const mem = regKey ? ppSplitDev((ppDevRef.current?.[regKey] || {})[`${key}_${sideKey}`]?.no) : [];
  if (mem.length) return ppJoinDev(mem);
  const opts = key === "dev_low" ? cfg.low : cfg.high;
  return opts.length === 1 ? opts[0] : "";
};

  const autoFillExperimentType = (batch: any) => {
    const allSamples = [...(batch.female_samples || []), ...(batch.male_other_samples || []), ...(batch.male_blood_samples || [])];
    for (const s of allSamples) {
      if (s.experiment_sample_type) continue;
      const types = s.received_sample_types || [];
      if (types.length === 1) {
        s.experiment_sample_type = types[0];
        // 男性血液可分2-3次实验：选"血液"时血液保留在剩余中
        s.remaining_sample_types = (types[0] === "BLOOD" && s.category === "MALE_BLOOD") ? [...types] : [];
      } else if (types.length > 1 && types.includes("BLOOD")) {
        s.experiment_sample_type = "BLOOD";
        s.remaining_sample_types = s.category === "MALE_BLOOD"
          ? [...types]
          : types.filter((t: string) => t !== "BLOOD");
      }
      // other cases: leave empty for operator
    }
  };

  // ===== 草稿（sessionStorage）：照片+操作人+审核人 切页不丢 =====
  const PP_DRAFT_KEY = "nippt_pp_draft_v1";
  const loadPpDraft = (): any => {
    try { return JSON.parse(sessionStorage.getItem(PP_DRAFT_KEY) || "{}") || {}; } catch { return {}; }
  };
  const savePpDraft = (patch: any) => {
    if (!selectedBatch) return;
    try {
      const d = loadPpDraft();
      d[selectedBatch.id] = { ...(d[selectedBatch.id] || {}), ...patch, savedAt: Date.now() };
      sessionStorage.setItem(PP_DRAFT_KEY, JSON.stringify(d));
    } catch { /* ignore */ }
  };

  // ===== 草稿照片：IndexedDB（大容量，防 sessionStorage 超限丢图）=====
  const idbOpen = (): Promise<IDBDatabase> => new Promise((resolve, reject) => {
    const req = indexedDB.open("nippt_pp_big", 1);
    req.onupgradeneeded = () => { req.result.createObjectStore("kv"); };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  const idbPut = async (key: string, val: any): Promise<void> => {
    const db = await idbOpen();
    await new Promise<void>((res, rej) => {
      const tx = db.transaction("kv", "readwrite");
      tx.objectStore("kv").put(val, key);
      tx.oncomplete = () => res();
      tx.onerror = () => rej(tx.error);
    });
    db.close();
  };
  const idbGet = async (key: string): Promise<any> => {
    const db = await idbOpen();
    const val = await new Promise<any>((res, rej) => {
      const tx = db.transaction("kv", "readonly");
      const rq = tx.objectStore("kv").get(key);
      rq.onsuccess = () => res(rq.result);
      rq.onerror = () => rej(rq.error);
    });
    db.close();
    return val;
  };
  const idbDel = async (key: string): Promise<void> => {
    try {
      const db = await idbOpen();
      await new Promise<void>((res) => {
        const tx = db.transaction("kv", "readwrite");
        tx.objectStore("kv").delete(key);
        tx.oncomplete = () => res();
        tx.onerror = () => res();
      });
      db.close();
    } catch { /* ignore */ }
  };
  const clearPpDraft = (batchId: string) => {
    try { const d = loadPpDraft(); delete d[batchId]; sessionStorage.setItem(PP_DRAFT_KEY, JSON.stringify(d)); } catch { /* ignore */ }
  };

  // ── 样本类型更正（签收未发现、前处理才发现时使用；仅男性样本）──
  const [typeFixOpen, setTypeFixOpen] = useState(false);
  const [typeFixRow, setTypeFixRow] = useState<PreSample | null>(null);
  const [typeFixNew, setTypeFixNew] = useState<string | undefined>(undefined);
  const [typeFixOld, setTypeFixOld] = useState<string | undefined>(undefined);   // 被更正的「收到类型」
  const [typeFixReason, setTypeFixReason] = useState("");
  const [typeFixSaving, setTypeFixSaving] = useState(false);

  const openTypeFix = (row: PreSample) => {
    setTypeFixRow(row);
    setTypeFixNew(undefined);
    setTypeFixReason("");
    // 被更正的收到类型：优先用当前实验类型；单类型行直接锁定；多类型行让用户选
    const rec = (row.received_sample_types || []).filter(Boolean);
    const cur = (row.experiment_sample_type || "").trim();
    setTypeFixOld(cur && rec.includes(cur) ? cur : (rec.length === 1 ? rec[0] : undefined));
    setTypeFixOpen(true);
  };

  const submitTypeFix = async () => {
    if (!selectedBatch || !typeFixRow) return;
    if (!typeFixNew) { message.warning("请选择更正后的样本类型"); return; }
    if ((typeFixReason || "").trim().length < 5) { message.warning("请填写更正原因（至少 5 个字）"); return; }
    const _rec = (typeFixRow.received_sample_types || []).filter(Boolean);
    if (_rec.length > 1 && !typeFixOld) { message.warning("请选择被更正的收到样本类型（决定剩余样本如何扣减）"); return; }
    setTypeFixSaving(true);
    try {
      await apiClient.post(`/cases/preprocessing/${selectedBatch.id}/correct-sample-type/`, {
        sample_id: typeFixRow.id,
        new_type: typeFixNew,
        old_type: typeFixOld || undefined,
        reason: typeFixReason.trim(),
      });
      message.success("已更正样本类型，并记录审计日志");
      setTypeFixOpen(false);
      await fetchDetail(selectedBatch.id);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "更正失败，请稍后重试");
    } finally {
      setTypeFixSaving(false);
    }
  };

  // ── 新增样本类型（2026-11-30）：给该男性补一个还没收到的类型 ──
  const [addTypeRow, setAddTypeRow] = useState<PreSample | null>(null);
  const [addTypeValue, setAddTypeValue] = useState<string | undefined>(undefined);
  const [addTypeNote, setAddTypeNote] = useState("");
  const [addTypeSaving, setAddTypeSaving] = useState(false);

  const openAddType = (row: PreSample) => {
    setAddTypeRow(row);
    setAddTypeValue(undefined);
    setAddTypeNote("");
  };

  /** 可选类型 = 全量 − 该行「收到样本类型」；这个人别处已有的类型置灰并标出在哪条记录 */
  const addTypeOptions = () => {
    const rec = new Set((addTypeRow?.received_sample_types || []).filter(Boolean));
    const owned = new Map<string, any>();
    for (const o of (addTypeRow?.owned_sample_types || [])) {
      if (!o?.in_batch && o?.value) owned.set(String(o.value).toUpperCase(), o);
    }
    return SAMPLE_TYPE_OPTIONS
      .filter(o => !rec.has(o.value))
      .map(o => {
        const hit = owned.get(o.value);
        if (!hit) return { value: o.value, label: o.label };
        return {
          value: o.value,
          disabled: true,
          label: `${o.label}（已有 ${hit.test_id || "记录"}·${hit.stage_label || hit.stage}）`,
        };
      });
  };

  const submitAddType = async () => {
    if (!selectedBatch || !addTypeRow) return;
    if (!addTypeValue) { message.warning("请选择要新增的样本类型"); return; }
    setAddTypeSaving(true);
    try {
      await apiClient.post(`/cases/preprocessing/${selectedBatch.id}/add-sample-type/`, {
        sample_id: addTypeRow.id,
        sample_type: addTypeValue,
        note: addTypeNote.trim(),
      });
      message.success("已新增样本类型：案例已生成记录，并并入本批次");
      setAddTypeRow(null);
      await fetchDetail(selectedBatch.id);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.response?.data?.[0] || "新增失败，请稍后重试");
    } finally {
      setAddTypeSaving(false);
    }
  };

  const fetchDetail = async (id: string) => {
    setBatchLoading(true);
    try {
      const res = await (casesApi as any).getPreprocessingBatch(id);
      autoFillExperimentType(res.data);
      setSelectedBatch(res.data);
      // Load photos/persons（男女独立；兼容旧结构：旧 photos/operator_name 归女性）
      const pd = res.data?.processing_data || {};
      const legacyPhotos = Array.isArray(pd.photos) ? pd.photos : [];
      draftSkipRef.current = true;
      const _pf = Array.isArray(pd.photos_female) ? pd.photos_female : legacyPhotos;
      const _pm = Array.isArray(pd.photos_male) ? pd.photos_male : [];
      setPhotosFSync(_pf);
      setPhotosMSync(_pm);
      // 历史 base64 照片后台迁移为 URL（幂等：同内容复用同一文件；失败保持 base64）
      migrateLegacyNipptPhotos("preprocessing", id, "f", _pf, setPhotosFSync);
      migrateLegacyNipptPhotos("preprocessing", id, "m", _pm, setPhotosMSync);
      setOperators(prev => ({ ...prev, [id]: splitPersons(pd.operator_female ?? res.data?.operator_name) }));
      setReviewers(prev => ({ ...prev, [id]: splitPersons(pd.reviewer_female ?? res.data?.reviewer) }));
      setOperatorsM(prev => ({ ...prev, [id]: splitPersons(pd.operator_male) }));
      setReviewersM(prev => ({ ...prev, [id]: splitPersons(pd.reviewer_male) }));
      // 日期/时间（男女独立；旧值归女性；未完成批次空值默认当前时间）
      const _ppNotDone = res.data?.status !== "COMPLETED";
      const _ppD0 = dayjs().format("YYYY-MM-DD"), _ppT0 = dayjs().format("HH:mm");
      setPpDate((pd.pp_date_female ?? pd.pp_date) || (_ppNotDone ? _ppD0 : ""));
      setPpTime((pd.pp_time_female ?? pd.pp_time) || (_ppNotDone ? _ppT0 : ""));
      setPpDateM(pd.pp_date_male || (_ppNotDone ? _ppD0 : ""));
      setPpTimeM(pd.pp_time_male || (_ppNotDone ? _ppT0 : ""));
      // 设备（2026-11-09）：本批次 > 该地区上次值 > 地区默认
      const _ppLoc = res.data?.receipt_location;
      setDevLowF(ppDevValue(pd, "dev_low", "f", _ppLoc));
      setDevHighF(ppDevValue(pd, "dev_high", "f", _ppLoc));
      setDevLowM(ppDevValue(pd, "dev_low", "m", _ppLoc));
      setDevHighM(ppDevValue(pd, "dev_high", "m", _ppLoc));
      // 草稿恢复：人员（sessionStorage）+ 照片（IndexedDB，异步）
      const draft = loadPpDraft()[id];
      if (draft) {
        if (draft.operator_female != null) setOperators(prev => ({ ...prev, [id]: splitPersons(draft.operator_female) }));
        if (draft.reviewer_female != null) setReviewers(prev => ({ ...prev, [id]: splitPersons(draft.reviewer_female) }));
        if (draft.operator_male != null) setOperatorsM(prev => ({ ...prev, [id]: splitPersons(draft.operator_male) }));
        if (draft.reviewer_male != null) setReviewersM(prev => ({ ...prev, [id]: splitPersons(draft.reviewer_male) }));
        if (typeof draft.pp_date_female === "string") setPpDate(draft.pp_date_female);
        if (typeof draft.pp_time_female === "string") setPpTime(draft.pp_time_female);
        if (typeof draft.pp_date_male === "string") setPpDateM(draft.pp_date_male);
        if (typeof draft.pp_time_male === "string") setPpTimeM(draft.pp_time_male);
      }
      idbGet("pp_photos_" + id).then((v) => {
        if (v) {
          if (Array.isArray(v.photosF)) setPhotosFSync(v.photosF);
          if (Array.isArray(v.photosM)) setPhotosMSync(v.photosM);
        }
      }).catch(() => { /* ignore */ });
      setTimeout(() => { draftSkipRef.current = false; }, 0);
    } catch {
      message.error("加载批次详情失败");
    } finally {
      setBatchLoading(false);
    }
  };

  // 草稿写入：人员→sessionStorage；照片→IndexedDB（跳过 fetchDetail/恢复 触发的那次）
  useEffect(() => {
    if (!selectedBatch || draftSkipRef.current) return;
    savePpDraft({
      operator_female: joinPersons(operators[selectedBatch.id]),
      reviewer_female: joinPersons(reviewers[selectedBatch.id]),
      operator_male: joinPersons(operatorsM[selectedBatch.id]),
      reviewer_male: joinPersons(reviewersM[selectedBatch.id]),
      pp_date_female: ppDate, pp_time_female: ppTime,
      pp_date_male: ppDateM, pp_time_male: ppTimeM,
    });
    idbPut("pp_photos_" + selectedBatch.id, { photosF, photosM }).catch(() => { /* ignore */ });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [photosF, photosM, operators, reviewers, operatorsM, reviewersM, ppDate, ppTime, ppDateM, ppTimeM, selectedBatch]);

  // ===== New batch =====
  const openNewBatch = async () => {
    try {
      const res = await (casesApi as any).pendingPreprocessing();
      const data = res.data;
      setPendingData(data);
      // Default: select all
      const allIds = new Set<string>();
      for (const e of data.entries) {
        for (const id of e.case_sample_ids) allIds.add(id);
      }
      setSelectedKeys(allIds);
      setPendingSearch("");
      // Generate batch number preview
      const now = new Date();
      const y = now.getFullYear();
      const m = String(now.getMonth() + 1).padStart(2, "0");
      const d = String(now.getDate()).padStart(2, "0");
      const h = String(now.getHours()).padStart(2, "0");
      const prefix = `${y}${m}${d}-${h}`;
      // Count existing batches with this prefix
      try {
        const br = await (casesApi as any).listPreprocessingBatches({ search: prefix });
        const cnt = (br.data?.results || []).filter((b: any) => b.batch_number.startsWith(prefix)).length;
        setBatchNumberPreview(`${prefix}-${String(cnt + 1).padStart(3, "0")}`);
      } catch {
        setBatchNumberPreview(`${prefix}-001`);
      }
      setModalOpen(true);
    } catch {
      message.error("加载待处理样本失败");
    }
  };

  /** 2026-11-20：创建中锁（防连点建出重复批次） */
  const [creating, setCreating] = useState(false);
  const createBatch = async () => {
    if (creating) return;
    if (selectedKeys.size === 0) {
      message.warning("请至少选择一个样本");
      return;
    }
    setCreating(true);
    try {
      const res = await (casesApi as any).createPreprocessingBatch({
        case_sample_ids: Array.from(selectedKeys),
      });
      if (res.data?.idempotent) message.info(`批次 ${res.data.batch_number} 已存在，未重复创建`);
      else message.success(`批次 ${res.data.batch_number} 已创建`);
      setModalOpen(false);
      fetchBatches();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "创建失败");
    } finally {
      setCreating(false);
    }
  };

  /** 当前筛选（搜索 + 签收地）后可见的条目 */
  const visibleEntries = () => {
    if (!pendingData) return [] as PendingEntry[];
    return pendingData.entries.filter((e: PendingEntry) =>
      (!pendingSearch || e.patient_name.includes(pendingSearch) ||
        e.case_number.includes(pendingSearch) || (e.test_sample_id || "").includes(pendingSearch)) &&
      (!pendingLoc || e.receipt_location === pendingLoc)
    );
  };

  /** 顶部计数：当前筛选可见的条目数（与分组标题同口径，条目数而非样本数） */
  const visCount = (female: boolean) =>
    visibleEntries().filter((e: any) => (e.category === "FEMALE_BLOOD") === female).length;

  const toggleAll = (checked: boolean) => {
    if (!pendingData) return;
    if (checked) {
      const all = new Set<string>();
      for (const e of visibleEntries()) {
        for (const id of e.case_sample_ids) all.add(id);
      }
      setSelectedKeys(all);
    } else {
      setSelectedKeys(new Set());
    }
  };

  /** 按性别替换式全选：f=只选女性，m=只选男性（血液+其他），另一性别清掉 */
  const selectByGender = (g: "f" | "m") => {
    if (!pendingData) return;
    const next = new Set<string>();
    for (const e of visibleEntries()) {
      const isF = e.category === "FEMALE_BLOOD";
      if ((g === "f" && isF) || (g === "m" && !isF)) {
        for (const id of e.case_sample_ids) next.add(id);
      }
    }
    setSelectedKeys(next);
  };

  // ===== Save & Complete =====
  const buildSamplePayload = (samples: PreSample[]) =>
    samples.map(s => ({
      id: s.id,
      sample_condition: s.sample_condition,
      aliquot_tubes: s.aliquot_tubes,
      plasma_volume: s.plasma_volume,
      experiment_sample_type: s.experiment_sample_type,
      // 人工改过 → 提交实验室选的值（键名必须是 remaining_sample_types，接口认它，会写进 remaining_override）
      // 没改 → null，服务端按「收到 − 实验用」算默认
      remaining_sample_types: isRemEdited(s) ? (s.remaining_sample_types || []) : null,
      elution_volume: s.elution_volume,
      dna_concentration: s.dna_concentration,
      qc_status: s.qc_status,
      qc_note: s.qc_note,
    }));

  /** 保存前校验（side: f=女性 m=男性）：照片+操作人+审核人 */
  const validateBeforeSave = (side: "f" | "m"): string[] => {
    const missing: string[] = [];
    if (!selectedBatch) return missing;
    const who = side === "f" ? "女性" : "男性";
    const ph = side === "f" ? photosFRef.current : photosMRef.current;
    const opMap = side === "f" ? operators : operatorsM;
    const rvMap = side === "f" ? reviewers : reviewersM;
    if (!ph.length) missing.push(`上传${who}实验照片`);
    if (!(opMap[selectedBatch.id] || []).length) missing.push(`选择${who}操作人`);
    if (!(rvMap[selectedBatch.id] || []).length) missing.push(`选择${who}审核人`);
    return missing;
  };

  // 深度规范化（键排序 / 去 undefined）——JSONB 读回时键序会变，对比需先规范化
  const canon = (o:any):any => {
    if (o === undefined || o === null) return undefined;
    if (Array.isArray(o)) { const r = o.map(canon); return r.length === 0 ? undefined : r; }
    if (typeof o === "object") {
      if (typeof o.toJSON === "function") { try { return canon(o.toJSON()); } catch { return undefined; } }
      const acc:any = {};
      Object.keys(o).sort().forEach(k => {
        const v = o[k];
        if (v === undefined || v === null || v === "") return;
        const cv = canon(v);
        if (cv !== undefined) acc[k] = cv;
      });
      return Object.keys(acc).length === 0 ? undefined : acc;
    }
    return o === "" ? undefined : o;
  };

  // 构建与保存完全一致的 processing_data（保存 / 完成前未保存检测共用）
  const buildPpData = ():any => {
    const sid = selectedBatch?.id || "";
    return {
      ...(selectedBatch?.processing_data || {}),
      photos_female: photosFRef.current,
      photos_male: photosMRef.current,
      operator_female: joinPersons(operators[sid]),
      reviewer_female: joinPersons(reviewers[sid]),
      operator_male: joinPersons(operatorsM[sid]),
      reviewer_male: joinPersons(reviewersM[sid]),
      pp_date_female: ppDate, pp_time_female: ppTime,
      pp_date_male: ppDateM, pp_time_male: ppTimeM,
      dev_low_female: devLowF, dev_high_female: devHighF,
      dev_low_male: devLowM, dev_high_male: devHighM,
    };
  };

  /** 保存（side: f=女性 m=男性）：等待图片处理完成后校验并提交全量 */
  const doSave = async (side: "f" | "m") => {
    if (!selectedBatch) return;
    const who = side === "f" ? "女性" : "男性";
    // 竞态修复：等待所有照片读取/压缩完成再提交
    if (pendingUploads.current.length) {
      setBatchLoading(true);
      await Promise.allSettled(pendingUploads.current);
      setBatchLoading(false);
    }
    // 保存前校验：照片 + 操作人 + 审核人
    const missing = validateBeforeSave(side);
    if (missing.length) { message.warning(`保存前请先：${missing.join("、")}`); return; }
    // 保存前校验：实验样本类型必填
    const samples = side === "f"
      ? selectedBatch.female_samples
      : [...selectedBatch.male_blood_samples, ...selectedBatch.male_other_samples];
    const noType = samples.filter((s) => !s.experiment_sample_type);
    if (noType.length) {
      const names = noType.slice(0, 5).map((s) => s.patient_name).join("、");
      message.warning(`保存前请先填写实验样本类型：${names}${noType.length > 5 ? " 等" : ""}`);
      return;
    }
    try {
      // 全量合并（两边照片/人员都带上，互不覆盖）
      const pd = buildPpData();
      await (casesApi as any).savePreprocessing(selectedBatch.id, {
        samples: buildSamplePayload(samples),
        processing_data: pd,
      });
      clearPpDraft(selectedBatch.id);
      idbDel("pp_photos_" + selectedBatch.id).catch(() => { /* ignore */ });
      flushPhotoDeletes(selectedBatch.id);
      message.success(`${who}保存成功`);
      fetchDetail(selectedBatch.id);
    } catch {
      message.error(`${who}保存失败`);
    }
  };

  const saveFemaleSamples = () => doSave("f");
  const saveMaleSamples = () => doSave("m");

  const completeBatch = async () => {
    if (!selectedBatch) return;
    // ── 完成前校验：有样本的侧必须已保存（实验照片+操作人+审核人）──
    const pd = selectedBatch.processing_data || {};
    const cMissing: string[] = [];
    if ((selectedBatch.female_samples || []).length > 0) {
      if (!pd.operator_female || !pd.reviewer_female || !(pd.photos_female || []).length) cMissing.push("女性");
    }
    if (((selectedBatch.male_blood_samples || []).length + (selectedBatch.male_other_samples || []).length) > 0) {
      if (!pd.operator_male || !pd.reviewer_male || !(pd.photos_male || []).length) cMissing.push("男性");
    }
    if (cMissing.length) {
      message.warning(`完成批次前需先保存：${cMissing.join("、")}实验数据（实验照片+操作人+审核人）`);
      return;
    }
    // ── 未保存改动检测：与服务器最新数据对比，防止完成时丢失未保存修改 ──
    try {
      const fr = await (casesApi as any).getPreprocessingBatch(selectedBatch.id);
      const fresh = fr.data;
      const curSamples = buildSamplePayload([...(selectedBatch.female_samples || []), ...(selectedBatch.male_blood_samples || []), ...(selectedBatch.male_other_samples || [])]);
      // fresh 侧同样应用 autoFill（自动带出属系统行为，不算未保存修改；两侧对齐）
      const freshCopy = JSON.parse(JSON.stringify(fresh));
      autoFillExperimentType(freshCopy);
      const freshSamples = buildSamplePayload([...(freshCopy.female_samples || []), ...(freshCopy.male_blood_samples || []), ...(freshCopy.male_other_samples || [])]);
      if (JSON.stringify(canon(curSamples)) !== JSON.stringify(canon(freshSamples))
        || JSON.stringify(canon(buildPpData())) !== JSON.stringify(canon(fresh.processing_data || {}))) {
        message.warning("有未保存的修改，请先点击保存再完成");
        return;
      }
    } catch { /* 拉取失败不阻塞（原有校验仍生效） */ }
    try {
      await (casesApi as any).completePreprocessing(selectedBatch.id);
      message.success(`批次 ${selectedBatch.batch_number} 已完成`);
      setSelectedBatch(null);
      fetchBatches();
    } catch {
      message.error("操作失败");
    }
  };

  /** 默认「剩余样本类型」= 收到 − 实验用；男性血液选「血液」时血液仍保留（可分 2–3 次实验） */
  const computeRemaining = (s: { experiment_sample_type?: string; category?: string; received_sample_types?: string[] }) => {
    const received = (s.received_sample_types || []).filter(Boolean) as string[];
    const used = s.experiment_sample_type || "";
    if (!used) return received;
    if (used === "BLOOD" && s.category === "MALE_BLOOD" && received.includes("BLOOD")) return [...received];
    return received.filter((t) => t !== used);
  };
  /** 该行「剩余」是否为人工值（服务端有 override，或本次已编辑） */
  const isRemEdited = (s: any) =>
    typeof s.remaining_edited === "boolean" ? s.remaining_edited : (s.remaining_override != null);

  /** 恢复默认：重算并把人工标记清掉（保存时交回服务端算） */
  const resetRemaining = (sampleId: string) => {
    if (!selectedBatch) return;
    const upd = (samples: PreSample[]) => samples.map((s) => s.id === sampleId
      ? { ...s, remaining_sample_types: computeRemaining(s), remaining_edited: false } : s);
    setSelectedBatch({
      ...selectedBatch,
      female_samples: upd(selectedBatch.female_samples),
      male_blood_samples: upd(selectedBatch.male_blood_samples),
      male_other_samples: upd(selectedBatch.male_other_samples),
    });
  };

  // ===== Field update =====
  const updateSampleField = (sampleId: string, field: string, value: any) => {
    if (!selectedBatch) return;
    const update = (samples: PreSample[]) =>
      samples.map(s => {
        if (s.id !== sampleId) return s;
        const updated = { ...s, [field]: value };
        // 实验样本类型变化 → 剩余样本按默认规则重算，并清掉人工标记（用户流程：先填类型→自动出剩余→再人工改）
        if (field === "experiment_sample_type") {
          updated.remaining_sample_types = computeRemaining(updated);
          updated.remaining_edited = false;
        }
        // 人工改「剩余样本类型」→ 打上标记，保存时提交 remaining_override
        if (field === "remaining_sample_types") {
          updated.remaining_edited = true;
        }
        return updated;
      });
    setSelectedBatch({
      ...selectedBatch,
      female_samples: update(selectedBatch.female_samples),
      male_blood_samples: update(selectedBatch.male_blood_samples),
      male_other_samples: update(selectedBatch.male_other_samples),
    });
  };

  // ===== Photo upload（压缩 + 男女分开）=====
  /** 压缩图片：超过 1600px 或 800KB 转 JPEG 0.85 */
  const compressImage = (dataUrl: string): Promise<string> => new Promise((resolve) => {
    const img = new window.Image();
    img.onload = () => {
      const maxDim = 1600;
      const scale = Math.min(1, maxDim / Math.max(img.width, img.height));
      if (scale >= 1 && dataUrl.length < 800000) { resolve(dataUrl); return; }
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      const ctx = canvas.getContext("2d");
      if (!ctx) { resolve(dataUrl); return; }
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      resolve(canvas.toDataURL("image/jpeg", 0.85));
    };
    img.onerror = () => resolve(dataUrl);
    img.src = dataUrl;
  });

  const handlePhotoUpload = (side: "f" | "m", file: File) => {
    setUploading(c => c + 1);
    const p = new Promise<void>((resolve) => {
      const reader = new FileReader();
      reader.onload = (e) => {
        compressImage(e.target?.result as string)
          .then(async (dataUrl) => {
            try {
              // 压缩后立即上传，列表里只存 URL —— 避免把 base64 塞进批次 JSON 使保存请求体过大
              const url = await uploadNipptPhoto("preprocessing", selectedBatch?.id || "", side, dataUrl);
              if (side === "f") setPhotosFSync([...photosFRef.current, url]);
              else setPhotosMSync([...photosMRef.current, url]);
            } catch {
              message.error("照片上传失败，请重试");
            }
            resolve();
          })
          .catch(() => resolve());
      };
      reader.onerror = () => resolve();
      reader.readAsDataURL(file);
    });
    pendingUploads.current.push(p);
    p.finally(() => {
      pendingUploads.current = pendingUploads.current.filter(x => x !== p);
      setUploading(c => c - 1);
    });
    return false; // Prevent auto upload
  };

  /** 真正删除被移除照片的服务端文件 —— 只在保存成功后调用。
   *  若删除时立刻删文件，用户又不保存，库里的 URL 就会指向已删文件（裂图）。 */
  const flushPhotoDeletes = (batchId?: string) => {
    const jobs = pendingPhotoDeletes.current;
    if (!jobs.length || !batchId) return;
    pendingPhotoDeletes.current = [];
    jobs.forEach(({ side, url }) => deleteNipptPhoto("preprocessing", batchId, side, url));
  };

  const removePhoto = (side: "f" | "m", index: number) => {
    const list = side === "f" ? photosFRef.current : photosMRef.current;
    const target = list[index];
    if (side === "f") setPhotosFSync(list.filter((_, i) => i !== index));
    else setPhotosMSync(list.filter((_, i) => i !== index));
    // 只登记，不立即删文件（见 flushPhotoDeletes 注释）
    if (isRemotePhoto(target)) pendingPhotoDeletes.current.push({ side, url: target });
  };

  /** 照片区 + 操作人/审核人（男女各自一套） */
  const renderPhotosPersons = (side: "f" | "m") => {
    if (!selectedBatch) return null;
    const who = side === "f" ? "女性" : "男性";
    const ph = side === "f" ? photosF : photosM;
    const opMap = side === "f" ? operators : operatorsM;
    const setOpMap = side === "f" ? setOperators : setOperatorsM;
    const rvMap = side === "f" ? reviewers : reviewersM;
    const setRvMap = side === "f" ? setReviewers : setReviewersM;
    return (
      <Card size="small" title={`📋 ${who}实验记录`} style={{ marginTop: 8 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, flexWrap: "wrap", marginBottom: 10 }}>
          <span style={{ color: "#666" }}>日期:</span>
          <DatePicker size="small" style={{ width: 130 }} value={(side === "f" ? ppDate : ppDateM) ? dayjs(side === "f" ? ppDate : ppDateM) : null}
            onChange={(d: any) => (side === "f" ? setPpDate : setPpDateM)(d ? d.format("YYYY-MM-DD") : "")} placeholder="选择日期" format="YYYY-MM-DD" />
          <span style={{ color: "#666", marginLeft: 8 }}>时间:</span>
          <TimePicker size="small" style={{ width: 100 }} format="HH:mm" value={(side === "f" ? ppTime : ppTimeM) ? dayjs(side === "f" ? ppTime : ppTimeM, "HH:mm") : null}
            onChange={(d: any) => (side === "f" ? setPpTime : setPpTimeM)(d ? d.format("HH:mm") : "")} placeholder="选择时间" />
        </div>
        {/* 设备（2026-11-09）：低速/高速离心机，男女各一套；高速可多选（厦门两台） */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 10, fontSize: 12 }}>
          <span style={{ color: "#666" }}>低速离心机:</span>
          <Select size="small" mode="multiple" style={{ minWidth: 210 }} maxTagCount={1} allowClear
            placeholder="选择设备号"
            value={ppSplitDev(side === "f" ? devLowF : devLowM)}
            onChange={(v: string[]) => (side === "f" ? setDevLowF : setDevLowM)(ppJoinDev(v))}
            options={Array.from(new Set([
              ...ppDevCfg(selectedBatch?.receipt_location).low,
              ...ppSplitDev(side === "f" ? devLowF : devLowM),
            ])).map((o) => ({ label: o, value: o }))} />
          <span style={{ color: "#666", marginLeft: 12 }}>高速离心机:</span>
          <Select size="small" mode="multiple" style={{ minWidth: 270 }} maxTagCount={1} allowClear
            placeholder="选择设备号（可多选）"
            value={ppSplitDev(side === "f" ? devHighF : devHighM)}
            onChange={(v: string[]) => (side === "f" ? setDevHighF : setDevHighM)(ppJoinDev(v))}
            options={Array.from(new Set([
              ...ppDevCfg(selectedBatch?.receipt_location).high,
              ...ppSplitDev(side === "f" ? devHighF : devHighM),
            ])).map((o) => ({ label: o, value: o }))} />
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
          {ph.map((url, i) => (
            <div key={i} style={{ position: "relative", width: 104, height: 104 }}>
              <Image src={url} width={104} height={104} style={{ objectFit: "cover", borderRadius: 4 }} />
              <Button type="text" danger size="small"
                style={{ position: "absolute", top: -8, right: -8, background: "#fff", borderRadius: "50%" }}
                onClick={() => removePhoto(side, i)}>✕</Button>
            </div>
          ))}
          {uploading > 0 && (
            <div style={{ width: 104, height: 104, border: "1px dashed #1677ff", borderRadius: 4,
              display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", color: "#1677ff" }}>
              <LoadingOutlined style={{ fontSize: 22 }} />
              <Text style={{ fontSize: 11 }}>处理中…</Text>
            </div>
          )}
          <Upload beforeUpload={(f) => { handlePhotoUpload(side, f); return false; }}
            showUploadList={false} accept="image/*">
            <div style={{
              width: 104, height: 104, border: "1px dashed #d9d9d9", borderRadius: 4,
              display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
              cursor: "pointer",
            }}>
              <CameraOutlined style={{ fontSize: 24, color: "#999" }} />
              <Text type="secondary" style={{ fontSize: 11 }}>拍照/上传</Text>
            </div>
          </Upload>
        </div>
        <div style={{ marginTop: 12, padding: 8, background: "#fafafa", borderRadius: 4, fontSize: 12 }}>
          <Text type="secondary">操作人: </Text>
          <Select size="small" mode="multiple" maxTagCount="responsive" placeholder="可选择多个"
            style={{ width: 190, minWidth: 190 }}
            value={opMap[selectedBatch.id] || []}
            onChange={(v: string[]) => setOpMap(prev => ({...prev, [selectedBatch.id]: v}))} allowClear>
            {PERSONS.map(p => <Select.Option key={p} value={p}>{p}</Select.Option>)}
          </Select>
          <Text type="secondary" style={{ marginLeft: 16 }}>审核人: </Text>
          <Select size="small" mode="multiple" maxTagCount="responsive" placeholder="可选择多个"
            style={{ width: 190, minWidth: 190 }}
            value={rvMap[selectedBatch.id] || []}
            onChange={(v: string[]) => setRvMap(prev => ({...prev, [selectedBatch.id]: v}))} allowClear>
            {PERSONS.map(p => <Select.Option key={p} value={p}>{p}</Select.Option>)}
          </Select>
          <Button size="small" type="primary" style={{ marginLeft: 16 }}
            onClick={() => doSave(side)}>保存</Button>
        </div>
      </Card>
    );
  };

  // ===== Column builders =====
  // 按 PT 编号（test_sample_id）排序：保留女性/男性分组，只在组内排。
  // 仅未完成批次排序；已完成批次保持原顺序（历史视图/孔板不变）。
  const byPtNo = (arr: PreSample[] | undefined, status?: string) =>
    status === "COMPLETED"
      ? [...(arr || [])]
      : [...(arr || [])].sort((a, b) =>
          String(a.test_sample_id || "").localeCompare(String(b.test_sample_id || ""), "zh-CN", { numeric: true })
        );

  const femaleBloodColumns = () => [
    { title: "PT编号", dataIndex: "test_sample_id", key: "pt", width: 110,
      render: (v: string | null) => v ? <Text code>{v}</Text> : <Text type="secondary">—</Text> },
    { title: "姓名", dataIndex: "patient_name", key: "name", width: 80 },
    { title: "样本情况", dataIndex: "sample_condition", key: "cond", width: 110,
      render: (v: string, r: PreSample) => (
        <Select size="small" value={v || "OK"} style={{ width: 90 }}
          placeholder="选择" options={CONDITION_OPTIONS}
          onChange={(val: string) => updateSampleField(r.id, "sample_condition", val)} allowClear />
      ) },
    { title: "分装管数", dataIndex: "aliquot_tubes", key: "tubes", width: 80,
      render: (v: number, r: PreSample) => (
        <InputNumber size="small" min={1} max={10} value={v} style={{ width: 55 }}
          onChange={(val: number | null) => updateSampleField(r.id, "aliquot_tubes", val || 3)} />
      ) },
    { title: "QC", dataIndex: "qc_status", key: "qc", width: 80,
      render: (v: string, r: PreSample) => (
        <Select size="small" value={v || "PASS"} style={{ width: 70 }}
          onChange={(val: string) => updateSampleField(r.id, "qc_status", val)}
          options={[{ value: "PASS", label: "✅" }, { value: "FAIL", label: "❌" }]} />
      ) },
    { title: "备注", dataIndex: "qc_note", key: "note", width: 120,
      render: (v: string, r: PreSample) => (
        <Input size="small" value={v} placeholder="备注"
          onChange={(e: any) => updateSampleField(r.id, "qc_note", e.target.value)} />
      ) },
  ];

  const maleColumns = () => [
    { title: "PT编号", dataIndex: "test_sample_id", key: "pt", width: 110,
      render: (v: string | null) => v ? <Text code>{v}</Text> : <Text type="secondary">—</Text> },
    { title: "姓名", dataIndex: "patient_name", key: "name", width: 80 },
    { title: "样本情况", dataIndex: "sample_condition", key: "cond", width: 110,
      render: (v: string, r: PreSample) => (
        <Select size="small" value={v || "OK"} style={{ width: 90 }}
          placeholder="选择" options={CONDITION_OPTIONS}
          onChange={(val: string) => updateSampleField(r.id, "sample_condition", val)} allowClear />
      ) },
    { title: "收到样本类型", dataIndex: "received_sample_types", key: "rst", width: 150,
      render: (v: string[]) => (
        <Space size={2} wrap>{v.map(t => {
          const opt = SAMPLE_TYPE_OPTIONS.find(o => o.value === t);
          return <Tag key={t} color="blue">{opt?.label || t}</Tag>;
        })}</Space>
      ) },
    { title: "实验样本类型", dataIndex: "experiment_sample_type", key: "est", width: 130,
      render: (v: string, r: PreSample) => (
        <Space size={4}>
          <Select size="small" value={v || undefined} style={{ width: 100 }}
            placeholder="选择" options={typeOptionsFor(r)}
            onChange={(val: string) => updateSampleField(r.id, "experiment_sample_type", val)} allowClear />
          {r.role !== "MOTHER" && (
            <ConfigProvider componentDisabled={false}>
              <Tooltip title="签收未发现、前处理才发现类型不对时，用它更正（会写审计）">
                <Button type="link" size="small" style={{ padding: 0, fontSize: 12 }}
                  onClick={() => openTypeFix(r)}>更正</Button>
              </Tooltip>
            </ConfigProvider>
          )}
        </Space>
      ) },
    { title: "剩余样本类型", dataIndex: "remaining_sample_types", key: "rest", width: 172,
      render: (v: string[], r: PreSample) => (
        <Space size={2}>
          <Select mode="multiple" size="small" value={v || []}
            style={{ width: 124 }} placeholder="默认"
            options={typeOptionsFor(r)}
            onChange={(val: string[]) => updateSampleField(r.id, "remaining_sample_types", val)}
            allowClear maxTagCount={1} />
          {isRemEdited(r) && (
            <Tooltip title="恢复默认（收到 − 实验用）">
              <Button type="text" size="small" style={{ padding: "0 2px" }}
                icon={<UndoOutlined />} onClick={() => resetRemaining(r.id)} />
            </Tooltip>
          )}
          {/* 2026-11-30：给这个男性补一个还没收到的样本类型（案例中同步建记录） */}
          {r.role !== "MOTHER" && (
            <Tooltip title="新增样本类型（该男性还没收到的类型；案例中会新增记录并进入前处理）">
              <Button type="text" size="small" style={{ padding: "0 2px" }}
                icon={<PlusOutlined />} onClick={() => openAddType(r)} />
            </Tooltip>
          )}
        </Space>
      ) },
    { title: "QC", dataIndex: "qc_status", key: "qc", width: 80,
      render: (v: string, r: PreSample) => (
        <Select size="small" value={v || "PASS"} style={{ width: 70 }}
          onChange={(val: string) => updateSampleField(r.id, "qc_status", val)}
          options={[{ value: "PASS", label: "✅" }, { value: "FAIL", label: "❌" }]} />
      ) },
    { title: "备注", dataIndex: "qc_note", key: "note", width: 120,
      render: (v: string, r: PreSample) => (
        <Input size="small" value={v} placeholder="备注"
          onChange={(e: any) => updateSampleField(r.id, "qc_note", e.target.value)} />
      ) },
  ];

  // ===== Render =====
  return (
    <div style={{ display: "flex", height: "calc(100vh - 140px)", gap: 12 }}>
      {/* Sidebar */}
      <Card size="small" style={{
        width: sidebarCollapsed ? 50 : 380, flexShrink: 0,
        transition: "width 0.25s", overflow: "hidden",
      }}
        title={sidebarCollapsed ? undefined : "前处理批次"}
        extra={<Button type="text" size="small"
          icon={sidebarCollapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
          onClick={() => setSidebarCollapsed(!sidebarCollapsed)} />}
      >
        {!sidebarCollapsed && (
          <>
            <Button type="primary" icon={<PlusOutlined />} block onClick={openNewBatch} style={{ marginBottom: 8 }}>
              新建批次
            </Button>
            <Table dataSource={batches} rowKey="id" loading={loading} size="small"
              pagination={false} scroll={{ y: "calc(100vh - 280px)" }}
              onRow={(r: BatchItem) => ({
                onClick: () => fetchDetail(r.id),
                style: { background: selectedBatch?.id === r.id ? "#e6f4ff" : undefined, cursor: "pointer" },
              })}
              columns={[
                { title: "批次号", dataIndex: "batch_number", key: "bn", width: 140,
                  render: (v: string) => <Text code style={{ fontSize: 12 }}>{v}</Text> },
                { title: "状态", dataIndex: "status", key: "st", width: 60,
                  render: (v: string) => {
                    const c: Record<string, string> = { DRAFT: "default", IN_PROGRESS: "blue", COMPLETED: "green" };
                    const l: Record<string, string> = { DRAFT: "待处理", IN_PROGRESS: "处理中", COMPLETED: "已完成" };
                    return <Tag color={c[v] || "default"}>{l[v] || v}</Tag>;
                  } },
                { title: "样本", key: "cnt", width: 90,
                  render: (_: any, r: BatchItem) => (
                    <Text style={{ fontSize: 11 }}>👩{r.female_count} 👨{r.male_blood_count + r.male_other_count}</Text>
                  ) },
                { title: "签收地", key: "loc", width: 88,
                  render: (_: any, r: BatchItem) => (
                    r.receipt_location
                      ? <Tag color={r.receipt_location.includes("/") ? "red" : "geekblue"} style={{ fontSize: 11 }}>
                          📍{r.receipt_location}
                        </Tag>
                      : <Text type="secondary" style={{ fontSize: 11 }}>—</Text>
                  ) },
              ]}
            />
          </>
        )}
      </Card>

      {/* Main area */}
      <div style={{ flex: 1, overflow: "auto" }}>
        {selectedBatch ? (
          <ConfigProvider componentDisabled={selectedBatch.status === "COMPLETED"}>
          <Card size="small" title={
            <Space>
              <Text strong>{selectedBatch.batch_number}</Text>
              <Tag color={selectedBatch.status === "COMPLETED" ? "green" : selectedBatch.status === "IN_PROGRESS" ? "blue" : "default"}>
                {selectedBatch.status_display}
              </Tag>
              {selectedBatch.status === "COMPLETED" && <Tag color="default">🔒 只读</Tag>}
              {selectedBatch.receipt_location && (
                <Tag color={selectedBatch.receipt_location.includes("/") ? "red" : "geekblue"} style={{ fontSize: 12 }}>
                  📍{selectedBatch.receipt_location}{selectedBatch.receipt_location.includes("/") ? " ⚠️混地区" : ""}
                </Tag>
              )}
            </Space>
          } extra={
            <Space>
              <Button disabled={false} icon={<ReloadOutlined />} size="small" loading={batchLoading}
                onClick={() => fetchDetail(selectedBatch.id)}>刷新</Button>
              {selectedBatch.status !== "COMPLETED" && (<>
                <Button type="primary" size="small"
                  onClick={saveFemaleSamples} loading={batchLoading}>💾 保存女性</Button>
                <Button size="small"
                  onClick={saveMaleSamples} loading={batchLoading}>💾 保存男性</Button>
              </>)}
              {selectedBatch.status !== "COMPLETED" && (<>
                <Button type="primary" size="small" danger onClick={async () => { const r = await confirmBatchDelete("preprocessing", selectedBatch.id, async () => { await fetchBatches(); setSelectedBatch(null as any); }); if (r.ok) await deleteBatch(selectedBatch.id, selectedBatch.batch_number); }}>删除批次</Button>
                <Popconfirm title="确定完成该批次？合格样本将进入后续实验" onConfirm={completeBatch}>
                  <Button type="primary" size="small">完成批次</Button>
                </Popconfirm>
              </>)}
              {/* 2026-10-27：已完成批次 → 管理员可强制删除（需原因 + 输批次号二次确认） */}
              {selectedBatch.status === "COMPLETED" && (
                <ConfigProvider componentDisabled={false}>
                <Button danger size="small" onClick={async () => {
                  const r = await confirmBatchDelete("preprocessing", selectedBatch.id, async () => {
                    await fetchBatches(); setSelectedBatch(null as any);
                  });
                  if (r.ok) await deleteBatch(selectedBatch.id, selectedBatch.batch_number);
                }}>强制删除</Button>
                </ConfigProvider>
              )}
            </Space>
          }>
            <Tabs activeKey={activeTab} onChange={setActiveTab} items={[
              {
                key: "female",
                label: `👩 女性 (${selectedBatch.female_count})`,
                children: (
                  <>
                    <Table dataSource={byPtNo(selectedBatch.female_samples, selectedBatch.status)} rowKey="id"
                      columns={femaleBloodColumns()} size="small" pagination={false} scroll={{ x: 600 }} />
                    {renderPhotosPersons("f")}
                  </>
                ),
              },
              {
                key: "male",
                label: `👨 男性 (${selectedBatch.male_blood_count + selectedBatch.male_other_count})`,
                children: (
                  <>
                  {selectedBatch.male_blood_count + selectedBatch.male_other_count > 0 ? (
                    <Table dataSource={byPtNo([...(selectedBatch.male_blood_samples || []), ...(selectedBatch.male_other_samples || [])], selectedBatch.status)} rowKey="id"
                      columns={maleColumns()} size="small" pagination={false} scroll={{ x: 900 }} />
                  ) : (
                    <Text type="secondary">无男性样本</Text>
                  )}
                  {renderPhotosPersons("m")}
                  </>
                ),
              },
            ]} />

          </Card>
          </ConfigProvider>
        ) : (
          <div style={{ textAlign: "center", paddingTop: 100, color: "#999" }}>
            <Title level={5} type="secondary">选择左侧批次查看详情</Title>
            <Button type="primary" icon={<PlusOutlined />} onClick={openNewBatch}>
              新建前处理批次
            </Button>
          </div>
        )}
      </div>

      {/* New Batch Modal */}
      {/* 新增样本类型（男性）：补一个还没收到的类型，案例中同步新增记录 */}
      <Modal
        title={addTypeRow
          ? `新增样本类型 — ${addTypeRow.patient_name}${addTypeRow.test_sample_id ? `（${addTypeRow.test_sample_id}）` : ""}`
          : "新增样本类型"}
        open={!!addTypeRow}
        onCancel={() => setAddTypeRow(null)}
        onOk={submitAddType}
        okText="确认新增"
        cancelText="取消"
        confirmLoading={addTypeSaving}
        width={480}
      >
        {addTypeRow && (
          <>
            <div style={{ marginBottom: 10 }}>
              <Text type="secondary">当前已收到：</Text>
              {(addTypeRow.received_sample_types || []).length
                ? (addTypeRow.received_sample_types || []).map(t => (
                    <Tag key={t} color="blue" style={{ marginInlineStart: 4 }}>
                      {SAMPLE_TYPE_OPTIONS.find(o => o.value === t)?.label || t}
                    </Tag>
                  ))
                : <Text type="secondary">无</Text>}
            </div>
            <div style={{ marginBottom: 4 }}><Text type="danger">*</Text> 新增的样本类型</div>
            <Select style={{ width: "100%" }} placeholder="选择要新增的类型"
              value={addTypeValue} onChange={setAddTypeValue} options={addTypeOptions()} />
            <div style={{ margin: "12px 0 4px" }}>备注（选填）</div>
            <Input.TextArea rows={2} value={addTypeNote} placeholder="例如：客户补寄血痕"
              onChange={(e: any) => setAddTypeNote(e.target.value)} />
            <div style={{ marginTop: 12, fontSize: 12, color: "#999", lineHeight: 1.7 }}>
              确认后会：① 在案例中新增一条样本记录（PT 号沿用
              <Text code style={{ fontSize: 12 }}>{addTypeRow.test_sample_id || "该男性编号"}</Text>）；
              ② 立即并入本批次，「剩余样本类型」多出这一项；③ 进度置为「前处理」。
            </div>
          </>
        )}
      </Modal>

      <Modal
        title="更正样本类型"
        open={typeFixOpen}
        onCancel={() => setTypeFixOpen(false)}
        onOk={submitTypeFix}
        confirmLoading={typeFixSaving}
        okText="确认更正"
        cancelText="取消"
        width={460}
        destroyOnClose>
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary">样本：</Text>
          <Text strong>{typeFixRow?.patient_name || "—"}</Text>
          <Text type="secondary" style={{ marginLeft: 8 }}>
            当前：{SAMPLE_TYPE_OPTIONS.find(o => o.value === typeFixRow?.experiment_sample_type)?.label || typeFixRow?.experiment_sample_type || "—"}
          </Text>
        </div>
        {((typeFixRow?.received_sample_types || []).filter(Boolean).length > 1) && (
          <div style={{ marginBottom: 12 }}>
            <div style={{ marginBottom: 4 }}><Text type="danger">*</Text> 被更正的收到样本类型（剩余将扣减这一种）</div>
            <Select style={{ width: "100%" }} placeholder="选择被替换的类型" value={typeFixOld}
              onChange={(v) => setTypeFixOld(v)}
              options={(typeFixRow?.received_sample_types || []).filter(Boolean).map((t: string) => ({
                value: t, label: SAMPLE_TYPE_OPTIONS.find(o => o.value === t)?.label || t,
              }))} />
          </div>
        )}
        <div style={{ marginBottom: 12 }}>
          <div style={{ marginBottom: 4 }}><Text type="danger">*</Text> 更正为</div>
          <Select style={{ width: "100%" }} placeholder="选择实际样本类型" value={typeFixNew}
            onChange={(v) => {
              setTypeFixNew(v);
              // 2026-10-21：原因默认给模板，按选择的类型自动生成（仍可手动修改）
              const label = SAMPLE_TYPE_OPTIONS.find(o => o.value === v)?.label || v || "";
              setTypeFixReason(label ? `登记时未发现，前处理时发现实为${label}` : "");
            }}
            options={SAMPLE_TYPE_OPTIONS.filter(o => o.value !== typeFixRow?.experiment_sample_type)} />
        </div>
        <div style={{ marginBottom: 8 }}>
          <div style={{ marginBottom: 4 }}><Text type="danger">*</Text> 更正原因（至少 5 个字，会写入审计日志）</div>
          <Input.TextArea rows={3} value={typeFixReason} onChange={(e) => setTypeFixReason(e.target.value)}
            placeholder="例如：签收时未发现，前处理拆包发现实为口拭" maxLength={200} showCount />
        </div>
        <Text type="secondary" style={{ fontSize: 12 }}>
          更正后将同步：前处理分类（血液/其他）、血浆管数、样本的实收类型，并写审计日志与操作流水。
          已进入提取的样本不允许更正。
        </Text>
      </Modal>

      <Modal title="新建前处理批次" open={modalOpen} onOk={createBatch}
        onCancel={() => setModalOpen(false)} width={700}
        confirmLoading={creating} cancelButtonProps={{ disabled: creating }}
        okText={creating ? "创建中…" : `创建批次 (${selectedKeys.size}个样本)`}>
        {pendingData && (
          <div>
            <div style={{ marginBottom: 12, padding: "8px 12px", background: "#f6ffed", borderRadius: 6 }}>
              <Text strong>批次号：</Text>
              <Text code style={{ fontSize: 16 }}>{batchNumberPreview}</Text>
              <Text type="secondary" style={{ marginLeft: 8 }}>（自动生成）</Text>
            </div>
            <Space style={{ marginBottom: 8 }} wrap>
              <Input.Search placeholder="搜索姓名/PT号/Case号..." allowClear
                value={pendingSearch} onChange={(e: any) => setPendingSearch(e.target.value)}
                style={{ width: 300 }} />
              <Select placeholder="全部签收地" style={{ width: 140 }} value={pendingLoc} allowClear
                onChange={(v: string | undefined) => { setPendingLoc(v); setSelectedKeys(new Set()); }}
                options={LOC_OPTIONS} />
            </Space>
            <div style={{ marginBottom: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <Space>
                <Tag color="magenta">👩 女性: {visCount(true)}</Tag>
                <Tag color="blue">👨 男性: {visCount(false)}</Tag>
              </Space>
              <Space>
                <Button size="small" onClick={() => selectByGender("f")}>👩 全选女性</Button>
                <Button size="small" onClick={() => selectByGender("m")}>👨 全选男性</Button>
                <Button size="small" onClick={() => toggleAll(true)}>全选</Button>
                <Button size="small" onClick={() => toggleAll(false)}>取消全选</Button>
              </Space>
            </div>
            <Divider style={{ margin: "8px 0" }} />
            <div style={{ maxHeight: 400, overflow: "auto" }}>
              {(["FEMALE_BLOOD", "MALE"] as const).map(cat => {
                const entries = pendingData.entries.filter(e =>
                  (cat === "FEMALE_BLOOD" ? e.category === "FEMALE_BLOOD" : e.category !== "FEMALE_BLOOD") &&
                  (!pendingSearch || e.patient_name.includes(pendingSearch) ||
                   e.case_number.includes(pendingSearch) ||
                   (e.test_sample_id || "").includes(pendingSearch)) &&
                  (!pendingLoc || e.receipt_location === pendingLoc)
                );
                if (entries.length === 0) return null;
                const isMale = cat !== "FEMALE_BLOOD";
                const catLabel = isMale ? "👨 男性" : "👩 女性";

  return (
                  <div key={cat} style={{ marginBottom: 12 }}>
                    <Text strong style={{ fontSize: 13 }}>{catLabel} ({entries.length})</Text>
                    {entries.map(e => {
                      const allIn = e.case_sample_ids.every((id: string) => selectedKeys.has(id));
                      const someIn = e.case_sample_ids.some((id: string) => selectedKeys.has(id));

  return (
                        <div key={e.case_sample_ids.join(",")} style={{
                          padding: "6px 8px", borderBottom: "1px solid #f0f0f0",
                          display: "flex", alignItems: "center", gap: 8,
                        }}>
                          <Checkbox checked={allIn} indeterminate={!allIn && someIn}
                            onChange={() => {
                              setSelectedKeys(prev => {
                                const next = new Set(prev);
                                if (allIn) {
                                  e.case_sample_ids.forEach((id: string) => next.delete(id));
                                } else {
                                  e.case_sample_ids.forEach((id: string) => next.add(id));
                                }
                                return next;
                              });
                            }} />
                          <Text code style={{ fontSize: 11, width: 150 }}>{e.case_number}</Text>
                          {e.test_sample_id ? (
                            <Tag color="blue" style={{ fontSize: 11, minWidth: 90, textAlign: "center", marginRight: 0 }}>{e.test_sample_id}</Tag>
                          ) : (
                            <Text type="secondary" style={{ fontSize: 11, minWidth: 90, textAlign: "center" }}>-</Text>
                          )}
                          <Text strong>{e.patient_name}</Text>
                          {e.receipt_location && (
                            <Tag color={e.receipt_location === "HONGKONG" ? "geekblue" : "volcano"} style={{ fontSize: 10, marginRight: 0 }}>
                              📍{LOC_LABEL[e.receipt_location] || e.receipt_location}
                            </Tag>
                          )}
                          <Space size={2} wrap>
                            {e.sample_types.map((t: string) => {
                              const opt = SAMPLE_TYPE_OPTIONS.find(o => o.value === t);
                              return <Tag key={t} color="green" style={{ fontSize: 10 }}>{opt?.label || t}</Tag>;
                            })}
                          </Space>
                        </div>
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </Modal>

    </div>
  );
}