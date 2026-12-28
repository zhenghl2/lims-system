// NipptPooling.tsx — Library QC & Pooling (NIPT-style + grouping)
import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import React from "react";
import {ConfigProvider, Card, Table, Button, Tag, Modal, message, Typography, Input, InputNumber,
  Space, Select, Checkbox, DatePicker, TimePicker, Tooltip} from "antd";
import * as XLSX from "xlsx";
import { PlusOutlined, ReloadOutlined, CheckOutlined, MenuFoldOutlined, MenuUnfoldOutlined, DeleteOutlined, DownloadOutlined } from "@ant-design/icons";
import { casesApi } from "../api";
import api from "../api/client";
import dayjs from "dayjs";
import { confirmBatchDelete } from "../utils/batchDelete";
const { Text, Title } = Typography;

const SAMPLE_TYPE_LABELS:Record<string,string>={BLOOD:"血液",BLOODSTAIN:"血痕",DBS:"血痕",HAIR:"毛发",NAIL:"指甲",SWAB:"口拭子",SEMEN:"精液",TOOTHBRUSH:"牙刷",CIGARETTE:"烟头",BOTTLE:"水瓶",BEARD:"胡须",FLOSS:"牙线",SEMSTAIN:"精斑",GUM:"口香糖"};
const DEFAULT_POOLING_AMOUNT=0;
const YIELD_THRESHOLD=300;   // 淘汰阈值(ng)：产量 = 浓度 × 洗脱体积，低于此值判为淘汰
const DEFAULT_ELUTION=40;    // 2026-11-09 用户要求：默认洗脱体积 40 μL（原 30）
const HK_ELUTION=35;         // 点「香港翻倍」后：投入量翻倍、洗脱统一 35 μL
/** 淘汰判定：仅当浓度有值(>0)时按产量判定（浓度未填不淘汰）*/
const computeEliminated = (conc: number | null, elution: number) =>
  (typeof conc === "number" && conc > 0) ? (conc * elution) < YIELD_THRESHOLD : false;
/** 2026-12-28：产量淘汰（eliminated）的行 QC 默认留空 → 要人工选 PASS/FAIL 才能完成批次；
 *  非淘汰行默认 PASS。qcManual=true 表示操作员手动选过，重算产量时不覆盖。 */
const qcAfterElim = (r:{qc?:string; qcManual?:boolean}, eliminated:boolean):string =>
  r.qcManual ? (r.qc || "") : (eliminated ? "" : "PASS");
const MAX_PER_GROUP=34;
const AMOUNT_MAP:Record<string,number>={DBS:250,BLOODSTAIN:250,HAIR:300,NAIL:160,SWAB:120,TOOTHBRUSH:450,CIGARETTE:120,BEARD:230};
const getDefaultAmount=(category:string,sampleType:string):number=>{
  if(category==="FEMALE_BLOOD")return 200;
  if(category==="MALE_BLOOD")return 120;
  return AMOUNT_MAP[sampleType]??120;
};

type PoolRow = { id:string; ptId:string; index:string; sampleType:string; category:string;
  concentration:number|null; elutionVolume:number; yield:number;
  poolingAmount:number; poolingVolume:number; eliminated:boolean; qc:string; qcManual?:boolean; mixOverride?:number;
  /** 2026-11-06：浓度是否来自建库「浓度板」（Pooling 自己没填过时才带入） */
  concFromLib?: boolean };
type PoolGroup = { name:string; rows:PoolRow[]; totalMass:number; totalVol:number; theoryConc:number; dataAmount:number;
  countedCount:number; failedCount:number; totalCount:number; femaleCount:number; maleCount:number };
interface SampleItem { id:string; patient_name:string; category:string; test_sample_id:string|null; experiment_sample_type?:string; }
interface BatchItem { id:string; batch_number:string; status:string; status_display:string; sample_count:number; female_count:number; male_blood_count:number; male_other_count:number; receipt_location?:string; }
interface BatchDetail extends BatchItem { female_samples:SampleItem[]; male_blood_samples:SampleItem[]; male_other_samples:SampleItem[]; pooling_data:any; }

export default function NipptPooling() {
  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedBatch, setSelectedBatch] = useState<BatchDetail|null>(null);
  const [batchLoading, setBatchLoading] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [sortMode, setSortMode] = useState<"PT" | "DUE">("PT");  // 新建弹窗排序：PT=按 PT 编号（默认）/ DUE=按到期时间
  const [pendingData, setPendingData] = useState<any>(null);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  // QC 质控样本单独记录（用上游行 id 建行，避免与母亲样本合并）
  const [selectedQCSrc, setSelectedQCSrc] = useState<Set<string>>(new Set());
  const [batchNumberPreview, setBatchNumberPreview] = useState("");
  const [saving, setSaving] = useState(false);
  const [pendingLoc, setPendingLoc] = useState<string | undefined>(undefined);
  const [poolDate, setPoolDate] = useState<string>("");
  const [poolTime, setPoolTime] = useState<string>("");
  const [quantKit, setQuantKit] = useState("EQ121-02");
  // 浓缩仪（2026-11-09）：整批一套，多选值用「、」拼接
  const [concentrator, setConcentrator] = useState<string>("");

  // Pooling state
  const [poolingBase, setPoolingBase] = useState(DEFAULT_POOLING_AMOUNT);
  const [globalElutionVol, setGlobalElutionVol] = useState(DEFAULT_ELUTION);
  const [groupBases, setGroupBases] = useState<Record<number,number>>({});
  const [groupElutions, setGroupElutions] = useState<Record<number,number>>({});
  const [rows, setRows] = useState<PoolRow[]>([]);
/** 按 PT 编号排序（仅显示层）：与后端 Length(pt_number) 规则一致 —— 先按编号长度，再按序号。
 *  只复制数组、不动对象；用于 mix 表显示顺序，不参与 mix 分配。 */
/** 先女后男；男女内部按 PT 编号排序（兼容 ptId / test_sample_id 两种字段）
 *  2026-11-06（用户要求）：排序**忽略重采/重做后缀**（_R1 / _T2 / _R1_T2），
 *  例如 PT72301W_R1 按 PT72301W 的位置排；显示仍是原编号，不做任何改写。
 *  同一编号的原样本排在重采之前（PT72250W → PT72250W_R1 → PT72250W_R2）。 */
/** PT 编号排序键（2026-11-18 抽出为模块级：弹窗与表格共用同一口径）
 *  忽略重采/重做后缀（_R1 / _T2 / _R1_T2）后比较主编号。 */
const ptKeyOf = (raw: string) => {
  const base = String(raw || "").replace(/^PT/i, "").replace(/(?:_(?:R|T)\d+)+$/i, "");
  const m = /^(\d+)(.*)$/.exec(base);
  return {
    numLen: m ? m[1].length : Number.MAX_SAFE_INTEGER,
    num: m ? parseInt(m[1], 10) : Number.MAX_SAFE_INTEGER,
    rest: (m ? m[2] : base).toUpperCase(),
    full: String(raw || ""),
    hasSuffix: /_(?:R|T)\d+/i.test(String(raw || "")),
  };
};

/** 两个 PT 编号比较（不含性别维度）：位数 → 数值 → W/H → 原样本优先于 _R1/_R2 */
const cmpPt = (a?: string | null, b?: string | null): number => {
  const ka = ptKeyOf(String(a || "")), kb = ptKeyOf(String(b || ""));
  if (ka.numLen !== kb.numLen) return ka.numLen - kb.numLen;
  if (ka.num !== kb.num) return ka.num - kb.num;
  if (ka.rest !== kb.rest) return ka.rest.localeCompare(kb.rest, "en");
  if (ka.hasSuffix !== kb.hasSuffix) return ka.hasSuffix ? 1 : -1;
  return ka.full.localeCompare(kb.full, "en", { numeric: true });
};

/** 只按 PT 升序（弹窗里「女性」「男性」两段各自内部用；男性不分样本类型） */
const sortByPtOnly = <T,>(arr: T[], getPt: (x: T) => string): T[] =>
  [...arr].sort((a, b) => cmpPt(getPt(a), getPt(b)));

/** 按截止日期排序（2026-11-18 用户口径，见示例板块 3）
 *  无日期（空 / "-"）排最前 → 日期升序 → 同日期按 PT 升序 */
const sortByDueThenPt = <T,>(arr: T[], getDue: (x: T) => string, getPt: (x: T) => string): T[] =>
  [...arr].sort((a, b) => {
    const da = String(getDue(a) || "").trim(), db = String(getDue(b) || "").trim();
    const ea = !da || da === "-", eb = !db || db === "-";
    if (ea !== eb) return ea ? -1 : 1;
    if (da !== db) return da < db ? -1 : 1;
    return cmpPt(getPt(a), getPt(b));
  });

const sortBySexThenPt = <T extends { ptId?: string; test_sample_id?: string; category?: string }>(arr: T[]): T[] =>
  [...arr].sort((a, b) => {
    const fa = a.category === "FEMALE_BLOOD" ? 0 : 1;
    const fb = b.category === "FEMALE_BLOOD" ? 0 : 1;
    if (fa !== fb) return fa - fb;
    return cmpPt(String(a.ptId || a.test_sample_id || ""), String(b.ptId || b.test_sample_id || ""));
  });

const PERSONS = ["吴书凌","叶丽婷","何家宇","胡煜敏","付慧珠","杜兴琼","龙雨青","张斯栋","郭爽洁","林琦","林洋鸿","杨思婷","李彩娟"];

/** 2026-11-09：文库定量 / Pooling 的设备 —— 浓缩仪（可多选）
 *  这步不区分实验室，签收地不影响设备清单，厦门/香港都显示同样两个号 */
const CONCENTRATOR_OPTIONS = ["YSFH-EI-036-01", "YSFH-EI-036-02（常用）"];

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

const [operators, setOperators] = useState<Record<string,string[]>>({});
const [reviewers, setReviewers] = useState<Record<string,string[]>>({});
  const [manualAlloc, setManualAlloc] = useState<{female:number;male:number}[]>([]);
  const [pendingAlloc, setPendingAlloc] = useState<{female:number;male:number}[]>([]);
  const [showAllocInputs, setShowAllocInputs] = useState(false);
  const [customAmounts, setCustomAmounts] = useState<Record<string,number>>({});
  const [hkDoubled, setHkDoubled] = useState(false);
  const [useManualAlloc, setUseManualAlloc] = useState(false);
  const [savedIndexes, setSavedIndexes] = useState<Record<string,string>>({});
  // ── 未保存改动检测（完成批次守卫用）
  const baselineRef = useRef<string>("");
  // 是否已保存过（导出按钮据此启用）：fetch 时按后端已存数据判定，保存成功后置 true
  const [hasSaved, setHasSaved] = useState(false);
  const [loadStamp, setLoadStamp] = useState(0);

  // ── Computed females/males for allocation UI
  const females = rows.filter(r=>r.category==="FEMALE_BLOOD");
  const males = rows.filter(r=>r.category!=="FEMALE_BLOOD");

  // ── Grouping ──
  const groups = useMemo(():PoolGroup[]=>{
    const active = rows;
    const result:PoolGroup[] = [];
    
    // Use manual allocation if enabled
    const alloc = useManualAlloc && manualAlloc.length>0 ? manualAlloc : null;
    
    
    // Auto: distribute female/male evenly (default)
    const total = active.length;
    const numGroups = alloc ? alloc.length : (total > MAX_PER_GROUP ? Math.ceil(total / MAX_PER_GROUP) : 1);

    // Initialize mix arrays
    const mixArrays: PoolRow[][] = Array.from({length: numGroups}, () => []);
    const assigned = active.filter(r => r.mixOverride != null && r.mixOverride >= 1 && r.mixOverride <= numGroups);
    const unassigned = active.filter(r => !(r.mixOverride != null && r.mixOverride >= 1 && r.mixOverride <= numGroups));

    // Place assigned rows first
    for (const r of assigned) {
      mixArrays[(r.mixOverride || 1) - 1].push(r);
    }

    // Distribute unassigned
    let uf = unassigned.filter(r => r.category === "FEMALE_BLOOD");
    let um = unassigned.filter(r => r.category !== "FEMALE_BLOOD");
    if (alloc) {
      let fi = 0, mi = 0;
      for (let g = 0; g < alloc.length; g++) {
        const fTake = Math.min(alloc[g].female, uf.length - fi);
        const mTake = Math.min(alloc[g].male, um.length - mi);
        const fSlice = uf.slice(fi, fi + fTake);
        const mSlice = um.slice(mi, mi + mTake);
        fi += fTake; mi += mTake;
        mixArrays[g].push(...fSlice, ...mSlice);
      }
    } else {
      let fi = 0, mi = 0;
      for (let g = 0; g < numGroups; g++) {
        const fRemain = uf.length - fi;
        const mRemain = um.length - mi;
        const gRemain = numGroups - g;
        const fPerGroup = Math.ceil(fRemain / gRemain);
        const mPerGroup = Math.ceil(mRemain / gRemain);
        const fSlice = uf.slice(fi, fi + fPerGroup);
        const mSlice = um.slice(mi, mi + mPerGroup);
        fi += fPerGroup; mi += mPerGroup;
        mixArrays[g].push(...fSlice, ...mSlice);
      }
    }

    for (let g = 0; g < numGroups; g++) {
      const groupRows = mixArrays[g];
      // 显示顺序：统一「先女后男 + 男女内部按 PT 编号」——编辑中 / 已完成都一样。
      // 2026-11-06（同事反馈）：原来已完成批次直接用分配顺序（=后端 created_at 顺序），
      // 于是保存/完成之后同一张表的行序跟编辑时不一样。排序只是显示层，不动分配结果，
      // 也不写回 pooling_data.rows（保存的数据顺序不变，下游不受影响）。
      const dispRows = sortBySexThenPt(groupRows);
      // QC=FAIL 不参与汇总（与后端 nippt_pool_mix_groups 只取 PASS 的口径一致）
      const counted = groupRows.filter(r => (r.qc || "") !== "FAIL");
      const failedCount = groupRows.length - counted.length;
      const fCount = counted.filter(r => r.category === "FEMALE_BLOOD").length;
      const mCount = counted.filter(r => r.category !== "FEMALE_BLOOD").length;
      const dataAmt = fCount * 2 + mCount * 1;
      const totalMass = counted.reduce((s, r) => s + (r.poolingAmount || 0), 0);
      const totalVol = counted.reduce((s, r) => s + (r.poolingVolume || 0), 0);
      result.push({
        name: `mix${g + 1}`,
        rows: dispRows,
        totalMass: Math.round(totalMass * 100) / 100,
        totalVol: Math.round(totalVol * 100) / 100,
        theoryConc: totalVol > 0 ? Math.round(totalMass / totalVol * 100) / 100 : 0,
        dataAmount: dataAmt,
        countedCount: counted.length,      // 参与计算的样本数
        failedCount,                      // 未参与（QC FAIL）的样本数
        totalCount: groupRows.length,     // 该 mix 样本总数
        femaleCount: fCount,
        maleCount: mCount,
      });
    }
    return result;
  }, [rows, useManualAlloc, manualAlloc]);

  // 视觉顺序（按 mix 分组渲染后的行序）：用于行号显示与回车跳格
  const visualOrder = useMemo(() => groups.flatMap(g => g.rows.map(r => r.id)), [groups]);

  // ── Fetch ──
  const fetchBatches = useCallback(async()=>{setLoading(true);try{const r=await(casesApi as any).listPoolingBatches();setBatches(r.data?.results||[])}catch{}finally{setLoading(false)}},[]);
  useEffect(()=>{fetchBatches()},[fetchBatches]);

  /** 上次用过的浓缩仪（无地区区分） */
  const poolDevRef = useRef<Record<string, { no?: string }>>({});
  useEffect(() => {
    (async () => {
      try {
        const r = await (casesApi as any).poolingDeviceDefaults?.();
        poolDevRef.current = (r && r.data) || {};
      } catch { /* 读不到就不带值 */ }
    })();
  }, []);

  const fetchDetail = async(id:string)=>{
    setBatchLoading(true);
    try{
      const r=await(casesApi as any).getPoolingBatch(id);
      const d=r.data;setSelectedBatch(d);
      const pd=d.pooling_data||{};
      setHasSaved(Array.isArray(pd.rows) && pd.rows.length > 0);
      setPoolingBase(pd.poolingBase??DEFAULT_POOLING_AMOUNT);
      setGlobalElutionVol(pd.globalElutionVol??DEFAULT_ELUTION);
      // 日期/时间（未完成批次空值默认当前时间）
      const _plNotDone = d.status !== "COMPLETED";
      setPoolDate(pd.pool_date || (_plNotDone ? dayjs().format("YYYY-MM-DD") : ""));
      setPoolTime(pd.pool_time || (_plNotDone ? dayjs().format("HH:mm") : ""));
      setQuantKit(pd.quant_kit||"EQ121-02");
      // 浓缩仪：本批次已存 > 上次用过的 > 空
      setConcentrator(pd.dev_concentrator || poolDevRef.current?.concentrator?.no || "");
      setGroupBases(pd.groupBases||{});
      setGroupElutions(pd.groupElutions||{});
      const allSamplesRaw = [...(d.female_samples||[]),...(d.male_blood_samples||[]),...(d.male_other_samples||[])];
      // 2026-11-18（用户口径）：新建/未保存批次默认「先女后男 + PT 升序」，mix 分配即按此顺序切片
      //   → mix1 拿最小 PT，mix2 接着；男性不分血液/其他。已保存批次按 pooling_data.rows 的样本顺序还原，
      //   保证历史批次的 mix 编号不因排序规则变化而改变。
      const _savedOrder: Record<string, number> = {};
      ((pd.rows||[]) as any[]).forEach((sr:any, i:number)=>{ if (sr && sr.id) _savedOrder[String(sr.id)] = i; });
      const allSamples: any[] = ((pd.rows||[]) as any[]).length
        ? [...allSamplesRaw].sort((a:any, b:any)=>{
            const ia = _savedOrder[String(a.id)] ?? Number.MAX_SAFE_INTEGER;
            const ib = _savedOrder[String(b.id)] ?? Number.MAX_SAFE_INTEGER;
            return ia - ib;
          })
        : sortBySexThenPt(allSamplesRaw as any[]);
      // Init manual alloc from saved or default
      const savedAlloc = pd.manual_alloc;
      if (savedAlloc && savedAlloc.length > 0) {
        setManualAlloc(savedAlloc); setUseManualAlloc(true);
      } else {
        setManualAlloc([]); setUseManualAlloc(false);
      }
      setCustomAmounts(pd.customAmounts||{});
      setHkDoubled(pd.hk_doubled ?? false);
      const savedRows = pd.rows||[];
      // 2026-11-18：已存行按「样本 id」匹配（原来按下标 savedRows[i]，行序一变就串数据）
      const savedById: Record<string, any> = {};
      savedRows.forEach((sr:any)=>{ if (sr && sr.id) savedById[String(sr.id)] = sr; });
      // 2026-11-06：建库「浓度板」填的浓度 → Pooling 浓度默认值（Pooling 已填过则以 Pooling 为准）
      const libConc: Record<string, number | number[]> = (d as any).library_conc_map || {};
      const stripSfx = (v: string) => String(v || "").replace(/_(?:R|T)\d+$/i, "");
      // 2026-11-09：同一 PT 可能有多条（同一人不同类型样本）→ 后端给列表，这里按行顺序依次取
      const concQueue: Record<string, number[]> = {};
      Object.entries(libConc).forEach(([k, v]) => { concQueue[k] = Array.isArray(v) ? [...v] : [v as number]; });
      const libConcOf = (pt: string): number | null => {
        if (!pt) return null;
        const take = (key: string): number | null => {
          const q = concQueue[key];
          if (!q || !q.length) return null;
          return q.length > 1 ? (q.shift() as number) : (q[0] as number);
        };
        const v = take(pt);
        if (v !== null) return v;
        return take(stripSfx(pt));
      };
      // Index from library plate or saved data
      let savedIdx:Record<string,string> = pd.indexes||{};
      const idxMap:Record<string,string|string[]> = d.library_index_map || {};
      const idxQueue:Record<string,string[]> = {};
      Object.entries(idxMap).forEach(([k,v]) => { idxQueue[k] = Array.isArray(v) ? [...v] : [v]; });
      if (Object.keys(savedIdx).length === 0 && Object.keys(idxQueue).length > 0) {
        const autoIdx:Record<string,string> = {};
        allSamples.forEach((s:SampleItem)=>{
          const q = idxQueue[s.test_sample_id||''];
          autoIdx[s.id] = !q || !q.length ? '' : (q.length > 1 ? (q.shift() as string) : q[0]);
        });
        setSavedIndexes(autoIdx); savedIdx = autoIdx;
      } else {
        setSavedIndexes(savedIdx);
      }
      const poolRows:PoolRow[] = allSamples.map((s:SampleItem)=>{
        const sr = savedById[String(s.id)] || {};
        const _libC = libConcOf(s.test_sample_id||"");   // 总是消费一次，避免同 PT 队列错位
        const _fromLib = sr.concentration == null ? _libC : null;
        const conc = sr.concentration ?? _fromLib ?? null;
        const elution = sr.elutionVolume??globalElutionVol??DEFAULT_ELUTION;
        const y = (conc??0)*elution;
        const sampleTp=s.experiment_sample_type||(s.category==="MALE_BLOOD"?"BLOOD":s.category==="FEMALE_BLOOD"?"BLOOD":"");const defaultPa=getDefaultAmount(s.category,sampleTp);const pa=sr.poolingAmount??defaultPa;
        const pv = (conc??0)>0?pa/conc:0;
        const sampleType2 = s.experiment_sample_type||(s.category==="FEMALE_BLOOD"||s.category==="MALE_BLOOD"?"BLOOD":"");
        const _elim = computeEliminated(conc??null, elution);
        const _hasSavedQc = sr.qc === "PASS" || sr.qc === "FAIL";
        return {
          id:s.id, ptId:s.test_sample_id||"?", index:savedIdx[s.id]||"", sampleType:sampleType2, category:s.category,
          concentration:conc, concFromLib: _fromLib != null, elutionVolume:elution, yield:Math.round(y*10)/10,
          poolingAmount:pa, poolingVolume:Math.round(pv*100)/100,
          // 2026-12-28：淘汰行 QC 默认留空（手选 PASS/FAIL）；已存过 QC 的沿用（视为已手选）
          eliminated:_elim, qc:_hasSavedQc ? sr.qc : (_elim ? "" : "PASS"), qcManual:_hasSavedQc ? (sr.qcManual ?? true) : false,
          mixOverride: (typeof sr.mixOverride === "number" && sr.mixOverride >= 1) ? sr.mixOverride : undefined,
        };
      });
      setRows(poolRows);
      setLoadStamp(x=>x+1);
    }catch{message.error("加载失败")}finally{setBatchLoading(false)}
  };

  /** 当前筛选（签收地）后可见的条目 —— 渲染与全选共用同一出口，避免逻辑漂移 */
  const visibleEntries = () => {
    if (!pendingData) return [] as any[];
    return pendingData.entries.filter((e: any) => !pendingLoc || e.receipt_location === pendingLoc);
  };

  /** 顶部计数：当前筛选可见的条目数（与分组标题同口径，条目数而非样本数） */
  const visCount = (female: boolean) =>
    visibleEntries().filter((e: any) => (e.category === "FEMALE_BLOOD") === female).length;

  /** 全选 / 取消全选：只作用于当前筛选可见样本（切到香港后全选 = 只选香港那批） */
  const toggleAll = (checked: boolean) => {
    if (!pendingData) return;
    if (checked) {
      const all = new Set<string>(); const qcAll = new Set<string>();
      for (const e of visibleEntries()) { if (e.is_qc) qcAll.add(e.qc_source_id); else for (const id of e.case_sample_ids) all.add(id); }
      setSelectedKeys(all); setSelectedQCSrc(qcAll);
    } else { setSelectedKeys(new Set()); setSelectedQCSrc(new Set()); }
  };

  const openNewBatch = async()=>{
    try{
      const r=await(casesApi as any).pendingPooling();const d=r.data;setPendingData(d);
      const all=new Set<string>();const qcAll=new Set<string>();d.entries.filter((e:any)=>!pendingLoc||e.receipt_location===pendingLoc).forEach((e:any)=>{ if(e.is_qc) qcAll.add(e.qc_source_id); else e.case_sample_ids.forEach((id:string)=>all.add(id)); });setSelectedKeys(all);setSelectedQCSrc(qcAll);
      const now=new Date();const pfx=`${now.getFullYear()}${String(now.getMonth()+1).padStart(2,"0")}${String(now.getDate()).padStart(2,"0")}-${String(now.getHours()).padStart(2,"0")}`;
      try{const br=await(casesApi as any).listPoolingBatches({search:pfx});const c=(br.data?.results||[]).filter((b:any)=>b.batch_number.startsWith(pfx)).length;setBatchNumberPreview(`${pfx}-${String(c+1).padStart(3,"0")}`)}
      catch{setBatchNumberPreview(`${pfx}-001`)}
      setModalOpen(true);
    }catch{message.error("加载失败")}
  };

  /** 2026-11-20：创建中锁（防连点建出重复批次） */
  const [creating, setCreating] = useState(false);
  const createBatch = async()=>{
    if(creating) return;
    if(selectedKeys.size===0 && selectedQCSrc.size===0){message.warning("请选择样本");return}
    setCreating(true);
    try{
      const r=await(casesApi as any).createPoolingBatch({case_sample_ids:Array.from(selectedKeys), qc_source_ids:Array.from(selectedQCSrc)});
      if(r.data?.idempotent) message.info(`批次 ${r.data.batch_number} 已存在，未重复创建`);
      else message.success(`批次 ${r.data.batch_number} 已创建`);
      setModalOpen(false);fetchBatches();
    }
    catch(e:any){message.error(e?.response?.data?.detail||"创建失败")}
    finally{setCreating(false)}
  };

  /** 回车跳本列下一格（Mix 表：浓度/洗脱/投入；跨组自动衔接，到底停住） */
  const focusNextPoolCell = (ri:number, field:string) => {
    const el = document.querySelector(`[data-pool-cell="${ri+1}_${field}"]`) as HTMLElement|null;
    if (!el) return;
    const inp = (el.tagName === "INPUT" ? el : el.querySelector("input")) as HTMLInputElement|null;
    if (inp) { inp.focus(); inp.select(); }
  };

  const updateCell = (i:number, field:string, val:any)=>{
    setRows(prev=>{
      const next=[...prev];const r={...next[i]};
      (r as any)[field]=val;
      if(field==="qc"){ r.qcManual = true; }      // 2026-12-28：手动选的 QC 不再被淘汰重算覆盖
      if(field==="concentration"||field==="elutionVolume"){
        const conc=field==="concentration"?val:r.concentration;
        const ev=field==="elutionVolume"?val:r.elutionVolume;
        r.yield=Math.round((conc??0)*ev*10)/10;
        r.eliminated=computeEliminated(conc??null, ev);
        r.qc=qcAfterElim(r, r.eliminated);        // 淘汰 → QC 留空（未手选时）
      }
      if(field==="poolingAmount"||field==="concentration"){
        const pa=field==="poolingAmount"?val:r.poolingAmount;
        const conc=field==="concentration"?val:r.concentration;
        r.poolingVolume=(conc??0)>0?Math.round(pa/(conc)*100)/100:0;
      }
      next[i]=r;return next;
    });
  };

  /** 导出 Excel：日期/时间/操作人/审核人 + Mix 整个表（保持网页版式，按 mix 分组 + 每组汇总） */
  const exportExcel = () => {
    if (!selectedBatch) return;
    if (!hasSaved) { message.warning("请先保存后再导出"); return; }
    const sid = selectedBatch.id;
    const opName = joinPersons(operators[sid]) || (selectedBatch as any).operator_name || "";
    const rvName = joinPersons(reviewers[sid]) || (selectedBatch as any).reviewer || "";

    const aoa: any[][] = [];
    aoa.push([`${selectedBatch.batch_number} — 文库定量及 Pooling 记录`]);
    aoa.push([]);
    aoa.push(["日期", poolDate || "", "时间", poolTime || ""]);
    aoa.push(["浓缩仪", concentrator || ""]);
    aoa.push(["操作人", opName, "审核人", rvName]);
    aoa.push([]);

    // 与网页表头一致（11 列）
    const HEAD = ["#", "mix", "PT编号", "Index", "类型", "浓度", "洗脱 μL", "产量 ng", "投入 ng", "体积 μL", "QC"];

    groups.forEach((g: any, gi: number) => {
      const elu = groupElutions[gi] ?? globalElutionVol;
      aoa.push([`${g.name}（洗脱 ${elu} μL）`]);
      aoa.push(HEAD);
      g.rows.forEach((r: any) => {
        aoa.push([
          visualOrder.indexOf(r.id) + 1,
          g.name,
          r.ptId,
          savedIndexes[r.id] || "",
          SAMPLE_TYPE_LABELS[r.sampleType] || r.sampleType || (r.category.includes("BLOOD") ? "血液" : "—"),
          r.concentration ?? "",
          r.elutionVolume ?? "",
          r.yield > 0 ? r.yield.toFixed(1) : "-",
          r.poolingAmount ?? "",
          r.poolingVolume > 0 ? r.poolingVolume.toFixed(2) : "-",
          r.qc || "",
        ]);
      });
      // 汇总行（对齐 11 列：# 空 + mix + 标签占 5 格 + 4 项）
      aoa.push([
        "", g.name,
        `📊 ${g.name} 汇总（参与计算 ${g.countedCount}/${g.totalCount} 例${g.failedCount ? `，FAIL ${g.failedCount} 例未参与` : "，无 FAIL"}）`, "", "", "", "",
        `投入: ${g.totalMass} ng`,
        `总体积: ${g.totalVol.toFixed(2)} μL`,
        `理论浓度: ${g.theoryConc.toFixed(2)} ng/μL`,
        `总数据量: ${g.dataAmount}M (${g.femaleCount}女/${g.maleCount}男)`,
        "",
      ]);
      aoa.push([]);
    });

    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(aoa), "文库定量及Pooling");
    XLSX.writeFile(wb, `${selectedBatch.batch_number}_文库定量及Pooling.xlsx`);
    message.success("已导出Excel");
  };

  /** 当前数据快照（用于检测未保存的改动） */
  const snap = () => JSON.stringify({
    quantKit, poolingBase, globalElutionVol, groupBases, groupElutions, manualAlloc,
    customAmounts, hkDoubled, savedIndexes, poolDate, poolTime,
    rows: rows.map(r=>({id:r.id,concentration:r.concentration,elutionVolume:r.elutionVolume,poolingAmount:r.poolingAmount,eliminated:r.eliminated,qc:r.qc,mixOverride:r.mixOverride??null})),
    persons: {op: selectedBatch ? joinPersons(operators[selectedBatch.id]) : "", rv: selectedBatch ? joinPersons(reviewers[selectedBatch.id]) : ""},
  });

  /** 数据加载完成（切换批次/刷新）后重置基线 */
  useEffect(() => { if (loadStamp > 0) baselineRef.current = snap(); }, [loadStamp]); // eslint-disable-line

  /** 保存前校验：返回缺失项列表（操作人+审核人） */
  const validateBeforeSave = (): string[] => {
    const missing: string[] = [];
    if (!selectedBatch) return missing;
    if (!(operators[selectedBatch.id] || []).length && !(selectedBatch as any).operator_name) missing.push("选择操作人");
    if (!(reviewers[selectedBatch.id] || []).length && !(selectedBatch as any).reviewer) missing.push("选择审核人");
    return missing;
  };

  /** 保存操作人/审核人（主保存同步调用；独立保存按钮复用；走 axios 自动刷新 token） */
  const savePersons = async (): Promise<boolean> => {
    if (!selectedBatch) return false;
    try {
      await api.patch("/cases/pooling/" + selectedBatch.id + "/", {
        operator_name: joinPersons(operators[selectedBatch.id]) || (selectedBatch as any).operator_name || "",
        reviewer: joinPersons(reviewers[selectedBatch.id]) || (selectedBatch as any).reviewer || "",
      });
      return true;
    } catch { return false; }
  };

  const save = async()=>{
    if(!selectedBatch)return;
    // 保存前校验：操作人 + 审核人
    const missing = validateBeforeSave();
    if (missing.length) { message.warning(`保存前请先：${missing.join("、")}`); return; }
    // 一并保存操作人/审核人
    if (!(await savePersons())) { message.error("操作人/审核人保存失败"); return; }
    setSaving(true);
    try{
      const samples = rows.map(r=>({id:r.id,qc_status:r.qc,qc_note:""}));
      const pd = {
        quant_kit:quantKit,poolingBase,globalElutionVol,groupBases,groupElutions,manual_alloc:manualAlloc,customAmounts,hk_doubled:hkDoubled,
        dev_concentrator: concentrator,
        rows:rows.map(r=>({id:r.id,concentration:r.concentration,elutionVolume:r.elutionVolume,yield:r.yield,poolingAmount:r.poolingAmount,poolingVolume:r.poolingVolume,eliminated:r.eliminated,qc:r.qc,qcManual:!!r.qcManual,mixOverride:r.mixOverride??null})),
        indexes:savedIndexes,
        pool_date:poolDate,pool_time:poolTime,
      };
      await(casesApi as any).savePooling(selectedBatch.id,{pooling_data:pd,samples});
      baselineRef.current = snap();  // 保存成功即为新基线（不重拉，避免覆盖本地）
      setHasSaved(true);             // 保存过即可导出
      message.success("保存成功");
    }catch{message.error("保存失败")}finally{setSaving(false)}
  };

  /** 点“完成”：① 有未保存改动→拦截 ② 每个未淘汰样本需浓度+Index→缺则拦截 ③ 通过后出确认 */
  const onCompleteClick = () => {
    if(!selectedBatch) return;
    if (snap() !== baselineRef.current) { message.warning("有未保存的修改，请先点击「保存」"); return; }
    const noConc = rows.filter(r=>!r.eliminated && (r.concentration==null || r.concentration<=0));
    const noIdx = rows.filter(r=>!r.eliminated && !(savedIndexes[r.id]||"").trim());
    // 2026-12-28：淘汰行 QC 默认留空 → 必须人工选 PASS/FAIL，否则不能完成批次
    const noQc = rows.filter(r=>r.qc!=="PASS" && r.qc!=="FAIL");
    if (noConc.length || noIdx.length || noQc.length) {
      const parts:string[] = [];
      if (noQc.length) parts.push(`${noQc.length} 个样本未选择 QC（产量淘汰的请手动选 PASS/FAIL，${noQc.slice(0,3).map(r=>r.ptId).join("、")}${noQc.length>3?"…":""}）`);
      if (noConc.length) parts.push(`${noConc.length} 个样本未填浓度（${noConc.slice(0,3).map(r=>r.ptId).join("、")}${noConc.length>3?"…":""}）`);
      if (noIdx.length) parts.push(`${noIdx.length} 个样本未选 Index（${noIdx.slice(0,3).map(r=>r.ptId).join("、")}${noIdx.length>3?"…":""}）`);
      message.warning("完成前请先补全：" + parts.join("；")); return;
    }
    const valid = rows.filter(r=>!r.eliminated).length;
    Modal.confirm({
      title: "完成批次？",
      content: `共 ${valid} 个有效样本，完成后不可再修改。`,
      okText: "完成", cancelText: "取消",
      onOk: async () => {
        try{
          await(casesApi as any).completePooling(selectedBatch.id);
          message.success("已完成"); setSelectedBatch(null); fetchBatches();
        }catch{ message.error("失败") }
      },
    });
  };
  const deleteBatch = async(id:string)=>{try{await(casesApi as any).deletePoolingBatch(id);message.success("已删除");setSelectedBatch(null);fetchBatches()}catch(e:any){message.error(e?.response?.data?.detail||"删除失败")}};

  const batchColumns=[
    {title:"批次号",dataIndex:"batch_number",width:140,render:(v:string)=><Text code style={{fontSize:12}}>{v}</Text>},
    {title:"状态",dataIndex:"status",width:60,render:(v:string)=>{const c:Record<string,string>={DRAFT:"default",IN_PROGRESS:"blue",COMPLETED:"green"},l:Record<string,string>={DRAFT:"待处理",IN_PROGRESS:"处理中",COMPLETED:"已完成"};return<Tag color={c[v]||"default"}>{l[v]||v}</Tag>}},
    {title:"样本",width:90,render:(_:any,r:BatchItem)=><Text style={{fontSize:11}}>👩{r.female_count} 👨{r.male_blood_count+r.male_other_count}</Text>},
    {title:"签收地",width:88,render:(_:any,r:BatchItem)=>r.receipt_location?<Tag color={r.receipt_location.includes("/")?"red":"geekblue"} style={{fontSize:11}}>📍{r.receipt_location}</Tag>:<Text type="secondary" style={{fontSize:11}}>—</Text>},
  ];

  const th:React.CSSProperties={border:"1px solid #bbb",padding:"4px 8px",textAlign:"center",fontWeight:700,background:"#d5e8d4",fontSize:12};
  const td:React.CSSProperties={border:"1px solid #d9d9d9",padding:"4px 6px",textAlign:"center",fontSize:12};

  return (
    <div style={{display:"flex",height:"calc(100vh - 140px)",gap:12}}>
      <Card size="small" style={{width:sidebarCollapsed?50:380,flexShrink:0,transition:"width 0.25s",overflow:"hidden"}}
        title={sidebarCollapsed?undefined:"文库定量及Pooling"}
        extra={<Button type="text" size="small" icon={sidebarCollapsed?<MenuUnfoldOutlined/>:<MenuFoldOutlined/>} onClick={()=>setSidebarCollapsed(!sidebarCollapsed)}/>}>
        {!sidebarCollapsed&&(<>
          <Button type="primary" icon={<PlusOutlined/>} block onClick={openNewBatch} style={{marginBottom:8}}>新建Pooling批次</Button>
          <Table dataSource={batches} rowKey="id" loading={loading} size="small" pagination={false} scroll={{y:"calc(100vh - 280px)"}}
            onRow={(r:BatchItem)=>({onClick:()=>fetchDetail(r.id),style:{background:selectedBatch?.id===r.id?"#e6f4ff":undefined,cursor:"pointer"}})} columns={batchColumns}/>
        </>)}
      </Card>
      <div style={{flex:1,overflow:"auto"}}>
        {selectedBatch?(
          <ConfigProvider componentDisabled={selectedBatch.status === "COMPLETED"}>
          <Card size="small" title={<Space><Text strong>{selectedBatch.batch_number}</Text><Tag color={selectedBatch.status==="COMPLETED"?"green":selectedBatch.status==="IN_PROGRESS"?"blue":"default"}>{selectedBatch.status_display}</Tag>{selectedBatch.status==="COMPLETED"&&<Tag color="default">🔒 只读</Tag>}{selectedBatch.receipt_location&&<Tag color={selectedBatch.receipt_location.includes("/")?"red":"geekblue"} style={{fontSize:12}}>📍{selectedBatch.receipt_location}{selectedBatch.receipt_location.includes("/")?" ⚠️混地区":""}</Tag>}</Space>}
            extra={<Space>
              {<ConfigProvider componentDisabled={false}><Button size="small" danger icon={<DeleteOutlined/>} onClick={async()=>{ const r = await confirmBatchDelete("pooling", selectedBatch.id, async () => { fetchBatches(); setSelectedBatch(null as any); }); if (r.ok) await deleteBatch(selectedBatch.id); }}>删除</Button></ConfigProvider>}
              <Button disabled={false} icon={<ReloadOutlined/>} size="small" loading={batchLoading} onClick={()=>fetchDetail(selectedBatch.id)}>刷新</Button>
              <Button disabled={false} icon={<DownloadOutlined/>} size="small" onClick={exportExcel}
                title={hasSaved ? "" : "请先保存后再导出"}>导出Excel</Button>
              {selectedBatch.status!=="COMPLETED"&&<>
                <Button type="primary" icon={<CheckOutlined/>} size="small" loading={saving} onClick={save}>保存</Button>
                <Button type="primary" size="small" danger onClick={onCompleteClick}>完成</Button>
              </>}
            </Space>}>
            {/* 实验日期 & 试剂 */}
            <div style={{display:"flex",alignItems:"center",gap:12,marginBottom:8,fontSize:12,flexWrap:"wrap"}}>
              <span style={{color:"#666"}}>日期:</span>
              <DatePicker size="small" style={{width:130}} value={poolDate?dayjs(poolDate):null} onChange={(d:any)=>setPoolDate(d?d.format("YYYY-MM-DD"):"")} placeholder="选择日期" format="YYYY-MM-DD"/>
              <span style={{color:"#666",marginLeft:16}}>时间:</span>
              <TimePicker size="small" style={{width:100}} format="HH:mm" value={poolTime?dayjs(poolTime,"HH:mm"):null} onChange={(d:any)=>setPoolTime(d?d.format("HH:mm"):"")} placeholder="选择时间"/>
              <span style={{color:"#666",marginLeft:16}}>🧪 试剂:</span>
              <Select size="small" style={{width:300}} value={quantKit} onChange={setQuantKit}
                options={[{value:"EQ121-02",label:"VAHTS 1×dsDNA HS Assay Kit (EQ121-02)"}]} />
            </div>

            {/* Global info */}
            <div style={{display:"flex",alignItems:"center",gap:16,marginBottom:10,fontSize:12,flexWrap:"wrap"}}>
              <span style={{color:"#666"}}>样本数: {rows.length} | 淘汰阈值: &lt;{YIELD_THRESHOLD} ng | 组数: {groups.length}</span>
            </div>

            {/* Manual allocation table */}
            {rows.length > 0 && (
              <div style={{marginBottom:12,padding:"6px 10px",border:"1px solid #e8e8e8",borderRadius:6,background:"#fafafa"}}>
                <div style={{display:"flex",alignItems:"center",justifyContent:"space-between",marginBottom:6}}>
                  <Text strong style={{fontSize:12}}>📋 分组方案 <Text type="secondary" style={{fontSize:11}}>（可手动调整，留空=自动均分）</Text></Text>
                  <Space size={4}>
                    {!showAllocInputs && <Button size="small" onClick={()=>{const d=(_g:any)=>groups.map(g=>({female:g.rows.filter(r=>r.category==="FEMALE_BLOOD").length,male:g.rows.filter(r=>r.category!=="FEMALE_BLOOD").length}));setPendingAlloc(useManualAlloc&&manualAlloc.length>0?[...manualAlloc]:d(groups));setShowAllocInputs(true)}}>手动调整</Button>}
                    {showAllocInputs && <>
                      <Button size="small" onClick={()=>{setPendingAlloc(p=>[...p,{female:0,male:0}])}}>+组</Button>
                      <Button size="small" type="primary" onClick={()=>{if(pendingAlloc.length>0){setManualAlloc([...pendingAlloc]);setUseManualAlloc(true)}setShowAllocInputs(false)}}>✓ 确定</Button>
                      <Button size="small" onClick={()=>{setShowAllocInputs(false);setPendingAlloc([])}}>取消</Button>
                      <Button size="small" onClick={()=>{setManualAlloc([]);setUseManualAlloc(false);setShowAllocInputs(false);setPendingAlloc([])}}>重置</Button>
                    </>}
                  </Space>
                </div>
                {(showAllocInputs||useManualAlloc) && (
                <table style={{borderCollapse:"collapse",width:"100%",fontSize:12}}>
                  <thead><tr>
                    <th style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",background:"#f5f5f5",fontSize:11}}>分组</th>
                    <th style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",background:"#fff0f6",fontSize:11}}>👩 女</th>
                    <th style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",background:"#e6f4ff",fontSize:11}}>👨 男</th>
                    <th style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",background:"#f5f5f5",fontSize:11,width:40}}></th>
                  </tr></thead>
                  <tbody>
                    {(showAllocInputs ? pendingAlloc : manualAlloc).map((a:{female:number;male:number},i:number)=>{
                      const fVal = a.female ?? 0;
                      const mVal = a.male ?? 0;

  return (
                        <tr key={i}>
                          <td style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",fontSize:12,fontWeight:600}}>mix{i+1}</td>
                          <td style={{border:"1px solid #ddd",padding:1,textAlign:"center"}}>
                            <InputNumber size="small" min={0} style={{width:60}} value={fVal}
                              onChange={v=>{const na=[...pendingAlloc];na[i]={...na[i],female:v??0};setPendingAlloc(na)}}/>
                          </td>
                          <td style={{border:"1px solid #ddd",padding:1,textAlign:"center"}}>
                            <InputNumber size="small" min={0} style={{width:60}} value={mVal}
                              onChange={v=>{const na=[...pendingAlloc];na[i]={...na[i],male:v??0};setPendingAlloc(na)}}/>
                          </td>
                          <td style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center"}}>
                            {pendingAlloc.length>1 && <Button size="small" danger type="text" style={{fontSize:11,padding:0,minWidth:16}} onClick={()=>{const na=pendingAlloc.filter((_,j)=>j!==i);setPendingAlloc(na.length===0?[]:na)}}>×</Button>}
                          </td>
                        </tr>
                      );
                    })}
                    <tr style={{fontWeight:600,background:"#f6ffed",fontSize:11}}>
                      <td style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center"}}>合计</td>
                      <td style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",color:pendingAlloc.reduce((s,a)=>s+a.female,0)!==females.length?"#ff4d4f":undefined}}>
                        {pendingAlloc.reduce((s,a)=>s+a.female,0)}/{females.length}
                      </td>
                      <td style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center",color:pendingAlloc.reduce((s,a)=>s+a.male,0)!==males.length?"#ff4d4f":undefined}}>
                        {pendingAlloc.reduce((s,a)=>s+a.male,0)}/{males.length}
                      </td>
                      <td style={{border:"1px solid #ddd",padding:"2px 6px",textAlign:"center"}}></td>
                    </tr>
                  </tbody>
                </table>
                )}
              </div>
            )}

            {/* Grouped tables */}            {/* Grouped tables */}
            {groups.map((g,gi)=>(
              <div key={gi} style={{marginBottom:24}}>
                <div style={{display:"flex",alignItems:"center",justifyContent:"space-between",marginBottom:8,flexWrap:"wrap",gap:8}}>
                  <div style={{display:"flex",alignItems:"center",gap:12}}>
                    <Tag color="blue" style={{fontSize:14,padding:"4px 16px"}}>{g.name}</Tag>
                    <Text type="secondary">女:{g.rows.filter(r=>r.category==="FEMALE_BLOOD").length} 男:{g.rows.filter(r=>r.category!=="FEMALE_BLOOD").length} 数据量:{g.dataAmount}</Text>
                  </div>
                  <Space size={2} style={{flexWrap:"wrap"}}>
                    <Text style={{fontSize:11,color:"#999"}}>投入:</Text>
                    <Text style={{color:"#ff4d8f",fontSize:11}}>♀</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["FEMALE_BLOOD"]??200} onChange={v=>{const val=v??200;setCustomAmounts(p=>({...p,FEMALE_BLOOD:val}));setRows(prev=>prev.map(r=>r.category==="FEMALE_BLOOD"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#1677ff",fontSize:11}}>♂</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["MALE_BLOOD"]??120} onChange={v=>{const val=v??120;setCustomAmounts(p=>({...p,MALE_BLOOD:val}));setRows(prev=>prev.map(r=>r.category==="MALE_BLOOD"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>血痕</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["BLOODSTAIN"]??250} onChange={v=>{const val=v??250;setCustomAmounts(p=>({...p,BLOODSTAIN:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&(r.sampleType==="DBS"||r.sampleType==="BLOODSTAIN")?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>毛</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["HAIR"]??300} onChange={v=>{const val=v??300;setCustomAmounts(p=>({...p,HAIR:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&r.sampleType==="HAIR"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>甲</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["NAIL"]??160} onChange={v=>{const val=v??160;setCustomAmounts(p=>({...p,NAIL:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&r.sampleType==="NAIL"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>口拭子</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["SWAB"]??120} onChange={v=>{const val=v??120;setCustomAmounts(p=>({...p,SWAB:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&r.sampleType==="SWAB"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>牙刷</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["TOOTHBRUSH"]??450} onChange={v=>{const val=v??450;setCustomAmounts(p=>({...p,TOOTHBRUSH:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&r.sampleType==="TOOTHBRUSH"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>烟头</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["CIGARETTE"]??120} onChange={v=>{const val=v??120;setCustomAmounts(p=>({...p,CIGARETTE:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&r.sampleType==="CIGARETTE"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Text style={{color:"#666",fontSize:11}}>胡须</Text><InputNumber size="small" min={1} style={{width:42,fontSize:11}} value={customAmounts["BEARD"]??230} onChange={v=>{const val=v??230;setCustomAmounts(p=>({...p,BEARD:val}));setRows(prev=>prev.map(r=>r.category==="MALE_OTHER"&&r.sampleType==="BEARD"?{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0}:r))}}/>
                    <Button size="small" style={{fontSize:11,padding:"0 4px"}} disabled={hkDoubled} onClick={()=>{if(hkDoubled)return;const keys:Record<string,number>={FEMALE_BLOOD:(customAmounts["FEMALE_BLOOD"]??200)*2,MALE_BLOOD:(customAmounts["MALE_BLOOD"]??120)*2,BLOODSTAIN:(customAmounts["BLOODSTAIN"]??250)*2,DBS:(customAmounts["BLOODSTAIN"]??250)*2,HAIR:(customAmounts["HAIR"]??300)*2,NAIL:(customAmounts["NAIL"]??160)*2,SWAB:(customAmounts["SWAB"]??120)*2,TOOTHBRUSH:(customAmounts["TOOTHBRUSH"]??450)*2,CIGARETTE:(customAmounts["CIGARETTE"]??120)*2,BEARD:(customAmounts["BEARD"]??230)*2};setCustomAmounts(p=>({...p,...keys}));setRows(prev=>prev.map(r=>{const k=r.category==="FEMALE_BLOOD"?"FEMALE_BLOOD":r.category==="MALE_BLOOD"?"MALE_BLOOD":r.sampleType;const val=keys[k as string];if(val===undefined)return r;return{...r,poolingAmount:val,poolingVolume:(r.concentration??0)>0?Math.round(val/(r.concentration??1)*100)/100:0,elutionVolume:HK_ELUTION,yield:Math.round((r.concentration??0)*HK_ELUTION*10)/10,eliminated:computeEliminated(r.concentration??null,HK_ELUTION),qc:qcAfterElim(r,computeEliminated(r.concentration??null,HK_ELUTION))}}));setHkDoubled(true);setGlobalElutionVol(HK_ELUTION);setGroupElutions({});}}>香港翻倍</Button>
                    <Button size="small" style={{fontSize:11,padding:"0 4px"}} onClick={()=>{setHkDoubled(false);setCustomAmounts({});setGlobalElutionVol(DEFAULT_ELUTION);setGroupElutions({});setRows(prev=>prev.map(r=>{const da=getDefaultAmount(r.category,r.sampleType);return{...r,poolingAmount:da,poolingVolume:(r.concentration??0)>0?Math.round(da/(r.concentration??1)*100)/100:0,elutionVolume:DEFAULT_ELUTION,yield:Math.round((r.concentration??0)*DEFAULT_ELUTION*10)/10,eliminated:computeEliminated(r.concentration??null,DEFAULT_ELUTION),qc:qcAfterElim(r,computeEliminated(r.concentration??null,DEFAULT_ELUTION))}}))}}>重置</Button>
                    <Text style={{fontSize:11,color:"#999",marginLeft:4}}>洗脱:</Text>
                    <InputNumber size="small" min={1} step={1} style={{width:50}} value={groupElutions[gi]??globalElutionVol} onChange={v=>{if(v!==null){setGroupElutions(p=>({...p,[gi]:v}));setRows(prev=>prev.map(r=>{if(g.rows.find(gr=>gr.id===r.id)){r.elutionVolume=v;r.yield=Math.round((r.concentration??0)*v*10)/10;r.eliminated=computeEliminated(r.concentration??null, v);r.qc=qcAfterElim(r,r.eliminated);}return r}))}}}/>μL
                  </Space>
                </div>
                <div style={{overflowX:"auto"}}>
                  <table style={{borderCollapse:"collapse",width:"100%",fontSize:12,tableLayout:"auto"}}>
                    <thead><tr>
                      <th style={{...th,width:36}}>#</th><th style={{...th,width:95}}>mix</th><th style={{...th,width:90}}>PT编号</th><th style={{...th,width:55}}>Index</th><th style={{...th,width:55}}>类型</th>
                      <th style={{...th,width:85}}>
                        浓度
                        {!!(selectedBatch?.pooling_data?.conc_log || []).length && (
                          <Tooltip title={<div style={{fontSize:12}}>
                            {(((selectedBatch?.pooling_data?.conc_log)||[]).slice(-5) as any[]).map((x:any,i:number)=>(
                              <div key={i}>{x.pt}：{x.old} → {x.new}（{String(x.at||"").slice(0,16).replace("T"," ")} {x.by||""}）</div>
                            ))}
                            <div style={{marginTop:4,color:"#999"}}>以 Pooling 已填的浓度为准，这里只记录建库侧改动</div>
                          </div>}>
                            <span style={{marginLeft:4,cursor:"help",color:"#faad14"}}>⚠️</span>
                          </Tooltip>
                        )}
                      </th><th style={{...th,width:65}}>洗脱 μL</th><th style={{...th,width:70}}>产量 ng</th>
                      <th style={{...th,width:75}}>投入 ng</th><th style={{...th,width:75}}>体积 μL</th><th style={{...th,width:90}}>QC</th>
                    </tr></thead>
                    <tbody>
                      {g.rows.map((r)=>{
                        const ri = rows.findIndex(rr=>rr.id===r.id);
                        const vri = visualOrder.indexOf(r.id);
                        const stLabel = SAMPLE_TYPE_LABELS[r.sampleType]||r.sampleType||(r.category.includes("BLOOD")?"血液":"—");

  return (
                          <tr key={r.id} style={{background:r.qc==="FAIL"?"#fff1f0":r.eliminated?"#fffbe6":"#e8f5e9"}}>
                            <td style={td}>{vri+1}</td>
                            <td style={td}>
                              <Select size="small" value={r.mixOverride ?? (gi + 1)}
                                style={{width:85}}
                                onChange={v => {
                                  const target = v ?? (gi + 1);
                                  setRows(prev => {
                                    // 手动改某个样本的 mix 时，先把当前所有行的 mix 归属冻结成显式值，
                                    // 这样未指派的行不会再被「自动均匀分配」重新洗牌（2026-10-19 用户要求）
                                    const frozen = new Map<string, number>();
                                    groups.forEach((g, idx) => g.rows.forEach(rr => frozen.set(rr.id, idx + 1)));
                                    return prev.map(rr => {
                                      if (rr.id === r.id) return { ...rr, mixOverride: target };
                                      const f = frozen.get(rr.id);
                                      return (f && rr.mixOverride == null) ? { ...rr, mixOverride: f } : rr;
                                    });
                                  });
                                }}
                                options={groups.map((_, i) => ({ value: i + 1, label: `mix${i + 1}` }))}
                              />
                            </td>
                            <td style={td}><Text strong style={{fontSize:13}}>{r.ptId}</Text></td>
                            <td style={td}><Input size="small" style={{width:60}} value={savedIndexes[r.id]||""} onChange={e=>setSavedIndexes(p=>({...p,[r.id]:e.target.value}))} placeholder="ix"/></td>
                            <td style={td}>{stLabel}</td>
                            <td style={td}><InputNumber size="small" min={0} step={0.1} value={r.concentration} style={r.concFromLib?{width:70,background:"#e6f4ff"}:{width:70}} title={r.concFromLib?"来自建库「浓度板」（Pooling 未填，自动带入）":undefined} data-pool-cell={vri+"_conc"} onKeyDown={(e:any)=>{if(e.key==="Enter"){e.preventDefault();focusNextPoolCell(vri,"conc");}}} onChange={v=>updateCell(ri,"concentration",v)} placeholder="0"/></td>
                            <td style={td}><InputNumber size="small" min={0} step={1} value={r.elutionVolume} data-pool-cell={vri+"_elu"} onKeyDown={(e:any)=>{if(e.key==="Enter"){e.preventDefault();focusNextPoolCell(vri,"elu");}}} onChange={v=>updateCell(ri,"elutionVolume",v)} style={{width:60}}/></td>
                            <td style={{...td,fontWeight:r.yield>0?600:400,color:r.eliminated?"#faad14":"#333"}}>{r.yield>0?r.yield.toFixed(1):"-"}{r.eliminated&&<Tag color="gold" style={{marginLeft:4,fontSize:10}}>淘汰</Tag>}</td>
                            <td style={td}><InputNumber size="small" min={0} step={1} value={r.poolingAmount} data-pool-cell={vri+"_amt"} onKeyDown={(e:any)=>{if(e.key==="Enter"){e.preventDefault();focusNextPoolCell(vri,"amt");}}} onChange={v=>updateCell(ri,"poolingAmount",v)} style={{width:70}}/></td>
                            <td style={{...td,fontFamily:"monospace"}}>{r.poolingVolume>0?r.poolingVolume.toFixed(2):"-"}</td>
                            <td style={td}><Select size="small" value={r.qc||undefined} placeholder="请选择" status={!r.qc?"warning":undefined} onChange={v=>updateCell(ri,"qc",v)} style={{width:90}} options={[{value:"PASS",label:"PASS"},{value:"FAIL",label:"FAIL"}]}/>
                              {r.qc === "FAIL" && <div style={{fontSize:10,color:"#ff4d4f",lineHeight:1.2}}>未参与计算</div>}</td>
                          </tr>
                        );
                      })}
                      {/* Group summary */}
                      <tr style={{background:"#e6f7ff",fontWeight:700}}>
                        <td style={td}></td>
                        <td style={{...td,fontWeight:700}}>{g.name}</td>
                        <td style={{...td,textAlign:"left",paddingLeft:12}} colSpan={5}>
                          📊 {g.name} 汇总
                          <span style={{marginLeft:10,fontWeight:400,color:"#555"}}>
                            参与计算 <b>{g.countedCount}</b>/{g.totalCount} 例
                          </span>
                          {g.failedCount > 0
                            ? <Tag color="red" style={{marginLeft:6,fontWeight:400}}>FAIL {g.failedCount} 例未参与</Tag>
                            : <span style={{marginLeft:6,fontWeight:400,color:"#52c41a"}}>无 FAIL</span>}
                        </td>
                        <td style={td}>投入: {g.totalMass} ng</td>
                        <td style={td}>总体积: {g.totalVol.toFixed(2)} μL</td>
                        <td style={td}>理论浓度: {g.theoryConc.toFixed(2)} ng/μL</td>
                        <td style={td}>总数据量: {g.dataAmount}M ({g.femaleCount}×2M+{g.maleCount}×1M)</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
            <div style={{ marginTop: 12, padding: 8, background: "#fafafa", borderRadius: 4, fontSize: 12 }}>
              <Text type="secondary">浓缩仪: </Text>
              <Select size="small" mode="multiple" maxTagCount={1} allowClear
                style={{ width: 250, minWidth: 250, marginRight: 12 }}
                placeholder="选择设备号（可多选）"
                value={concentrator.split("、").map(x=>x.trim()).filter(Boolean)}
                onChange={(v: string[]) => setConcentrator(v.filter(Boolean).join("、"))}
                options={Array.from(new Set([...CONCENTRATOR_OPTIONS, ...concentrator.split("、").map(x=>x.trim()).filter(Boolean)]))
                  .map(o => ({ label: o, value: o }))} />
              <Text type="secondary">操作人: </Text>
              <Select size="small" mode="multiple" maxTagCount="responsive" placeholder="可选择多个"
                style={{ width: 190, minWidth: 190 }}
                value={operators[selectedBatch.id] || splitPersons((selectedBatch as any).operator_name)}
                onChange={(v: string[]) => setOperators(prev => ({...prev, [selectedBatch.id]: v}))} allowClear>
                {PERSONS.map(p => <Select.Option key={p} value={p}>{p}</Select.Option>)}
              </Select>
              <Text type="secondary" style={{ marginLeft: 16 }}>审核人: </Text>
              <Select size="small" mode="multiple" maxTagCount="responsive" placeholder="可选择多个"
                style={{ width: 190, minWidth: 190 }}
                value={reviewers[selectedBatch.id] || splitPersons((selectedBatch as any).reviewer)}
                onChange={(v: string[]) => setReviewers(prev => ({...prev, [selectedBatch.id]: v}))} allowClear>
                {PERSONS.map(p => <Select.Option key={p} value={p}>{p}</Select.Option>)}
              </Select>

              <Button size="small" style={{ marginLeft: 12 }}
                onClick={() => {
                  setRows(prev => prev.map(rr => ({ ...rr, mixOverride: undefined })));
                  message.info("已清除手动分配，恢复自动均匀分配（需保存才生效）");
                }}>重新配平</Button>
              <Button size="small" type="primary" style={{ marginLeft: 16 }} loading={saving}
                onClick={save}>保存</Button>
            </div>
          </Card>
          </ConfigProvider>
        ):(
          <div style={{textAlign:"center",paddingTop:100,color:"#999"}}><Title level={5} type="secondary">选择批次查看详情</Title><Button type="primary" icon={<PlusOutlined/>} onClick={openNewBatch}>新建Pooling批次</Button></div>
        )}
      </div>
      <Modal title="新建文库定量及Pooling批次" open={modalOpen} onOk={createBatch} onCancel={()=>setModalOpen(false)} width={700}
        confirmLoading={creating} cancelButtonProps={{disabled:creating}}
        okText={creating ? "创建中…" : `创建批次 (${selectedKeys.size}个样本)`}>
        {pendingData&&(<div>
          <div style={{marginBottom:12,padding:"8px 12px",background:"#f6ffed",borderRadius:6}}><Text strong>批次号：</Text><Text code style={{fontSize:16}}>{batchNumberPreview}</Text></div>
          <Space style={{marginBottom:8}} wrap><Tag color="magenta">👩 {visCount(true)}</Tag><Tag color="blue">👨 {visCount(false)}</Tag>
            {/* 2026-11-18（用户口径）：排序二选一，默认按 PT 编号 */}
            <Button size="small" type={sortMode==="PT"?"primary":"default"} onClick={()=>setSortMode("PT")}>按 PT 编号</Button>
            <Button size="small" type={sortMode==="DUE"?"primary":"default"} onClick={()=>setSortMode("DUE")}>按到期时间</Button>
            <Select placeholder="全部签收地" style={{ width: 140 }} value={pendingLoc} allowClear
              onChange={(v: string | undefined) => { setPendingLoc(v); setSelectedKeys(new Set()); }} options={LOC_OPTIONS} />
            <Button size="small" onClick={() => toggleAll(true)}>全选</Button>
            <Button size="small" onClick={() => toggleAll(false)}>取消全选</Button></Space>
          <div style={{maxHeight:350,overflow:"auto"}}>
            {(([["FEMALE_BLOOD","👩 女性"],["MALE","👨 男性"]]) as [string,string][]).map(([sec,label])=>{
              // 2026-11-18（用户口径）：男性不分样本类型（血液/口拭/血痕一起按 PT 排），不再拆两段
              const rawEntries = pendingData.entries.filter((e:any)=>(sec==="FEMALE_BLOOD" ? e.category==="FEMALE_BLOOD" : e.category!=="FEMALE_BLOOD") && (!pendingLoc || e.receipt_location === pendingLoc));
              const entries = sortMode==="DUE"
                ? sortByDueThenPt(rawEntries, (e:any)=>e.expected_completion, (e:any)=>e.test_sample_id)
                : sortByPtOnly(rawEntries, (e:any)=>e.test_sample_id);
              if(!entries.length)return null;

  return (<div key={sec}><Text strong style={{fontSize:13}}>{label} ({entries.length})</Text>
                {entries.map((e:any)=>{const allIn=e.is_qc?selectedQCSrc.has(e.qc_source_id):e.case_sample_ids.every((id:string)=>selectedKeys.has(id)),someIn=e.is_qc?selectedQCSrc.has(e.qc_source_id):e.case_sample_ids.some((id:string)=>selectedKeys.has(id));

  return (<div key={e.is_qc ? ("qc_"+e.qc_source_id) : e.case_sample_ids.join(",")} style={{padding:"4px 8px",borderBottom:"1px solid #f0f0f0",display:"flex",alignItems:"center",gap:8}}>
                    <Checkbox checked={allIn} indeterminate={!allIn&&someIn} onChange={()=>{ if(e.is_qc){ setSelectedQCSrc(prev=>{const n=new Set(prev); if(n.has(e.qc_source_id)) n.delete(e.qc_source_id); else n.add(e.qc_source_id); return n;}); return; } setSelectedKeys(prev=>{const n=new Set(prev);if(allIn)e.case_sample_ids.forEach((id:string)=>n.delete(id));else e.case_sample_ids.forEach((id:string)=>n.add(id));return n})}}/>
                    <Text code style={{fontSize:11,width:150,flexShrink:0,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{e.case_number}</Text><div style={{width:104,flexShrink:0}}>{e.test_sample_id&&<Tag color="blue" style={{fontSize:11,maxWidth:104,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",verticalAlign:"middle"}}>{e.test_sample_id}</Tag>}</div><Tooltip title={e.patient_name}><div style={{flex:1,minWidth:0,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",fontWeight:600}}>{e.patient_name}</div></Tooltip>{sec!=="FEMALE_BLOOD"&&(e.sample_types||[]).length>0&&<Tag color="purple" style={{fontSize:10,marginRight:0,flexShrink:0}}>{(e.sample_types||[]).map((t:string)=>SAMPLE_TYPE_LABELS[t]||t).join("/")}</Tag>}{e.receipt_location&&<Tag color={e.receipt_location==="HONGKONG"?"geekblue":"volcano"} style={{fontSize:10,marginRight:0,flexShrink:0}}>📍{LOC_LABEL[e.receipt_location]||e.receipt_location}</Tag>}<Tooltip title={e.expected_completion||""}><div style={{width:84,flexShrink:0,textAlign:"right",fontSize:11,color:"rgba(0,0,0,0.45)",overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{e.expected_completion||""}</div></Tooltip></div>)})}</div>)
            })}
          </div>
        </div>)}
      </Modal>

    </div>
  );
}