import api from "./client";
import type {
  User, AuthTokens, Site, Sample, SampleStats,
  Run, RunStats, Report, TestPanel,
  Instrument, ReagentLot, Pageable,
  QCControlMaterial, QCRun, QCChart, QCEvent,
  PanelStats as _PanelStats, CaseItem, CaseDetail, CaseSample as _cs, CaseDashboard, UrgentSample,
  CaseCreatePayload, ConfirmReceiptPayload, DeleteSamplePayload, WorkflowStep, SampleRun as _sr,
} from "./types";

// ── Auth ─────────────────────────────────────────────────────
export const authApi = {
  login: (username: string, password: string) =>
    api.post<AuthTokens>("/login/", { username, password }),
  logout: (refresh: string) =>
    api.post("/logout/", { refresh }),
  refresh: (refresh: string) =>
    api.post<AuthTokens>("/refresh/", { refresh }),
  mfaSetup: () => api.post<{ secret: string; qr_code_url: string }>("/mfa/setup/"),
  verifyMfa: (code: string) => api.post<AuthTokens>("/mfa/verify/", { code }),
  changePassword: (current: string, password: string, confirm: string) =>
    api.post("/change-password/", {
      current_password: current, new_password: password, confirm_password: confirm,
    }),
  me: () => api.get<User>("/me/"),
};

// ── Sites ─────────────────────────────────────────────────────
export const sitesApi = {
  list: () => api.get<Site[]>("/sites/sites/"),
};

// ── Samples ───────────────────────────────────────────────────
export const samplesApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<Sample>>("/samples/", { params }),
  get: (id: string) => api.get<Sample>(`/samples/${id}/`),
  create: (data: Record<string, unknown>) =>
    api.post<Sample>("/samples/", data),
  update: (id: string, data: Record<string, unknown>) =>
    api.patch<Sample>(`/samples/${id}/`, data),
  reject: (id: string, reason: string, note?: string) =>
    api.post(`/samples/${id}/reject/`, {
      rejection_reason: reason, rejection_note: note,
    }),
  accept: (id: string, data?: Record<string, unknown>) =>
    api.post(`/samples/${id}/accept/`, data || {}),
  uploadImage: (id: string, file: File) => {
    const formData = new FormData();
    formData.append("image", file);
    return api.post(`/samples/${id}/upload-image/`, formData);
  },
  statsByPanel: () => api.get("/samples/stats_by_panel/"),
  urgent: (params?: { days?: number }) =>
    api.get<UrgentSample[]>("/samples/urgent/", { params }),
  delete: (id: string) => api.delete(`/samples/${id}/`),
  stats: () => api.get<SampleStats>("/samples/stats/"),
  batchCreate: (data: { samples: Record<string, unknown>[] }) =>
    api.post("/samples/batch_create/", data),
  registerFromPdf: (formData: FormData) =>
    api.post("/samples/register-from-pdf/", formData),
  redo: (id: string, data?: Record<string, unknown>) =>
    api.post(`/samples/${id}/redo/`, data || {}),
  recollect: (id: string, data?: Record<string, unknown>) =>
    api.post(`/samples/${id}/recollect/`, data || {}),
  // 2026-12-08：样本完整实验记录（各步批次/QC/操作人 + 历史事件）
  timeline: (id: string) => api.get(`/samples/${id}/experiment-timeline/`),
  // 2026-12-08：重采一步登记（旧样本置完成 + 新建重采样本）
  recollectNew: (id: string, data?: Record<string, unknown>) =>
    api.post(`/samples/${id}/recollect-new/`, data || {}),
};

// ── Runs ──────────────────────────────────────────────────────
export const runsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<Run>>("/runs/", { params }),
  get: (id: string) => api.get<Run>(`/runs/${id}/`),
  detail: (id: string) => api.get<Run>(`/runs/${id}/run_detail/`),
  // 大 JSON 按需取（详情接口已不含它们），如 keys=["library_data","pooling_data"]
  data: (id: string, keys: string[]) =>
    api.get<Record<string, unknown>>(`/runs/${id}/data/`, { params: { keys: keys.join(",") } }),
  create: (data: Record<string, unknown>) =>
    api.post<Run>("/runs/", data),
  advanceStatus: (id: string, status: string) =>
    api.post(`/runs/${id}/advance_status/`, { status }),
  addSamples: (id: string, sample_ids: string[]) =>
    api.post(`/runs/${id}/add_samples/`, { sample_ids }),
  updateResults: (id: string, results: Record<string, Record<string, unknown>>) =>
    api.post(`/runs/${id}/update_results/`, { results }),
  delete: (id: string) => api.delete(`/runs/${id}/`),
  stats: () => api.get<RunStats>("/runs/stats/"),
};

// ── Protocols ──────────────────────────────────────────────────────
export const protocolsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<any>>("/runs/protocols/", { params }),
  get: (id: string) => api.get<any>(`/runs/protocols/${id}/`),
  create: (data: Record<string, unknown>) => api.post<any>("/runs/protocols/", data),
  update: (id: string, data: Record<string, unknown>) => api.patch<any>(`/runs/protocols/${id}/`, data),
  delete: (id: string) => api.delete(`/runs/protocols/${id}/`),
};
export const stepsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<any>>("/runs/steps/", { params }),
  start: (id: string) => api.post(`/runs/steps/${id}/start/`),
  complete: (id: string, data?: Record<string, unknown>) =>
    api.post(`/runs/steps/${id}/complete/`, data),
  skip: (id: string) => api.post(`/runs/steps/${id}/skip/`),
  update: (id: string, data: Record<string, unknown>) => api.patch(`/runs/steps/${id}/`, data),
  get: (id: string) => api.get(`/runs/steps/${id}/`),
};

// ── Reports ───────────────────────────────────────────────────
export const reportsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<Report>>("/reports/", { params }),
  get: (id: string) => api.get<Report>(`/reports/${id}/`),
  review: (id: string, data?: Record<string, unknown>) => api.post(`/reports/${id}/review/`, data),
  verify: (id: string, data?: Record<string, unknown>) => api.post(`/reports/${id}/verify/`, data),
  sign: (id: string, password: string) =>
    api.post(`/reports/${id}/sign/`, { password }),
  release: (id: string) => api.post(`/reports/${id}/release/`),
  generate: (id: string) => api.post<Report>(`/reports/${id}/generate/`),
  // 2026-12-28：巴西额外报告（Sexagem Fetal）
  generateSex: (id: string) => api.post(`/reports/${id}/sex_report/`),
  download: (id: string, params?: Record<string, string>) =>
    api.get(`/reports/${id}/download/`, { responseType: "blob", params }),
  // 2026-12-10：按生信批次组织（左栏聚合 / 批次复核验证 / 打包下载）
  bioBatches: (params?: Record<string, unknown>) =>
    api.get("/reports/bio_batches/", { params }),
  batchReview: (data: Record<string, unknown>) =>
    api.post("/reports/batch_review/", data, { timeout: 600000 }),
  batchVerify: (data: Record<string, unknown>) =>
    api.post("/reports/batch_verify/", data, { timeout: 600000 }),
  batchZip: (params: Record<string, string>) =>
    api.get("/reports/batch_zip/", { responseType: "blob", params }),
  delete: (id: string) => api.delete(`/reports/${id}/`),
};

// ── QC ────────────────────────────────────────────────────────
export const qcApi = {
  // Control Materials
  listMaterials: (params?: Record<string, unknown>) =>
    api.get<Pageable<QCControlMaterial>>("/qc/control-materials/", { params }),
  createMaterial: (data: Record<string, unknown>) =>
    api.post<QCControlMaterial>("/qc/control-materials/", data),
  deleteMaterial: (id: string) => api.delete(`/qc/control-materials/${id}/`),

  // QC Runs
  listRuns: (params?: Record<string, unknown>) =>
    api.get<Pageable<QCRun>>("/qc/runs/", { params }),
  createRun: (data: Record<string, unknown>) =>
    api.post<QCRun>("/qc/runs/", data),
  deleteRun: (id: string) => api.delete(`/qc/runs/${id}/`),

  // QC Charts (Levey-Jennings)
  listCharts: (params?: Record<string, unknown>) =>
    api.get<Pageable<QCChart>>("/qc/charts/", { params }),
  getChart: (id: string) =>
    api.get<QCChart>(`/qc/charts/${id}/`),
  deleteChart: (id: string) => api.delete(`/qc/charts/${id}/`),

  // QC Events (CAPA)
  listEvents: (params?: Record<string, unknown>) =>
    api.get<Pageable<QCEvent>>("/qc/events/", { params }),
  createEvent: (data: Record<string, unknown>) =>
    api.post<QCEvent>("/qc/events/", data),
  updateEventStatus: (id: string, status: string, extra?: Record<string, unknown>) =>
    api.post(`/qc/events/${id}/update_status/`, { status, ...extra }),
  deleteEvent: (id: string) => api.delete(`/qc/events/${id}/`),
};

// ── Panels, Instruments, Reagents ─────────────────────────────
export const panelsApi = {
  list: () => api.get<TestPanel[]>("/samples/panels/"),
};

export const instrumentsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<Instrument>>("/instruments/", { params }),
  create: (data: Record<string, unknown>) =>
    api.post<Instrument>("/instruments/", data),
  delete: (id: string) => api.delete(`/instruments/${id}/`),
};

export const reagentsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<ReagentLot>>("/reagents/lots/", { params }),
  create: (data: Record<string, unknown>) =>
    api.post<ReagentLot>("/reagents/lots/", data),
  delete: (id: string) => api.delete(`/reagents/lots/${id}/`),
  expiring: (days = 30) =>
    api.get<ReagentLot[]>(`/reagents/lots/expiring/?days=${days}`),
};

// ── Users ────────────────────────────────────────────────────
export const usersApi = {
  list: (params?: Record<string, unknown>) =>
    api.get("/users/", { params }),
};

// ── Cases (NIPPT) ─────────────────────────────────────────────
export const casesApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<CaseItem>>("/cases/", { params }),
  get: (id: string) => api.get<CaseDetail>(`/cases/${id}/`),
  create: (data: CaseCreatePayload) =>
    api.post<CaseDetail>("/cases/", data),
  batchImportNippt: (data: Record<string, unknown>) =>
    api.post("/cases/batch_import_nippt/", data),
  parseNipptDocs: (formData: FormData, config?: Record<string, unknown>) =>
    api.post("/cases/parse_nippt_docs/", formData, config),
  parseCnDocs: (formData: FormData, config?: Record<string, unknown>) =>
    api.post("/cases/parse_cn_docs/", formData, config),
  batchImportCn: (data: Record<string, unknown>) =>
    api.post("/cases/batch_import_cn/", data),
  parseVnDocs: (formData: FormData, config?: Record<string, unknown>) =>
    api.post("/cases/parse_vn_docs/", formData, config),
  batchImportVn: (data: Record<string, unknown>) =>
    api.post("/cases/batch_import_vn/", data),
  latestPt: () => api.get("/cases/latest_pt/"),
  update: (id: string, data: Record<string, unknown>) =>
    api.patch<CaseDetail>(`/cases/${id}/`, data),
  confirmReceipt: (id: string, data: ConfirmReceiptPayload) =>
    api.post(`/cases/${id}/confirm_receipt/`, data),
  // 签收时补录「实收比登记多出」的样本类型（按补样建档并直接计为已签收）
  receiptSupplement: (id: string, data: { case_sample_id: string; sample_types: string[]; pt_number?: string; received_by_name: string; receipt_location: string; allow_repeat?: boolean; is_backup?: boolean }) =>
    api.post(`/cases/${id}/receipt-supplement/`, data),
  // 2026-11-20 备用样本：案例管理里启用 → 进入前处理待处理（原样本不动）
  releaseBackup: (id: string, data: { case_sample_id: string }) =>
    api.post(`/cases/${id}/release-backup/`, data),
  dashboard: () => api.get<CaseDashboard>("/cases/dashboard/"),
  stats: (params?: Record<string, unknown>) =>
    api.get("/cases/stats/", { params }),
  generateToken: (id: string) => api.post(`/cases/${id}/generate_token/`),
  supplement: (id: string, data: { role: string; patient_name: string; sample_source?: string; arrival_date?: string; external_id?: string; ethnicity?: string; relationship_to_mother?: string }) => api.post(`/cases/${id}/supplement/`, data),
  // 2026-12-01：一次补多份（多个人），事务内全成功或全回滚
  supplementBatch: (id: string, items: any[]) => api.post(`/cases/${id}/supplement-batch/`, { items }),
  deleteCase: (id: string) => api.post(`/cases/${id}/delete_case/`),
  deleteSample: (id: string, data: DeleteSamplePayload) =>
    api.post(`/cases/${id}/delete_sample/`, data),
  consumeToken: (token: string) => api.get(`/cases/public/info/${token}/`),
  receive: (id: string, data: { sample_id: string; condition?: string }) =>
    api.post(`/cases/${id}/confirm_receipt/`, data),
  reject: (id: string, data: { sample_id: string; rejection_reason: string; rejection_note?: string }) =>
    api.post(`/cases/${id}/reject/`, data),
  resample: (id: string, data: { case_sample_id: string; patient_name?: string; sample_source?: string }) =>
    api.post(`/cases/${id}/resample/`, data),
  // NIPPT Pre-Processing
  listPreprocessingBatches: (params?: Record<string, unknown>) =>
    api.get("/cases/preprocessing/", { params }),
  getPreprocessingBatch: (id: string) =>
    api.get(`/cases/preprocessing/${id}/`),
  createPreprocessingBatch: (data: Record<string, unknown>) =>
    api.post("/cases/preprocessing/", data),
  pendingPreprocessing: () =>
    api.get("/cases/preprocessing/pending/"),
  /** 前处理离心机：按地区上次选择（厦门/香港） */
  preprocessingDeviceDefaults: () =>
    api.get("/cases/preprocessing/device_defaults/"),
  savePreprocessing: (id: string, data: Record<string, unknown>) =>
    api.post(`/cases/preprocessing/${id}/save_processing/`, data),
  deletePreprocessingBatch: (id: string) => api.delete(`/cases/preprocessing/${id}/`),
  completePreprocessing: (id: string) =>
    api.post(`/cases/preprocessing/${id}/complete/`),

  listExtractionBatches: (params?: Record<string, unknown>) => api.get("/cases/extraction/", { params }),
  getExtractionBatch: (id: string) => api.get(`/cases/extraction/${id}/`),
  createExtractionBatch: (data: { case_sample_ids: string[] }) => api.post("/cases/extraction/", data),
  pendingExtraction: () => api.get("/cases/extraction/pending/"),
  getQCandidates: (search: string) => api.get(`/cases/extraction/qc_candidates/?search=${encodeURIComponent(search)}`),
  /** 每种试剂盒「全系统最近一次保存」的批号/有效期（提取页自动带入） */
  extractionKitLots: () => api.get("/cases/extraction/kit_lots/"),
  /** 最近一次保存的各设备编号（金属浴 / Qubit定量仪 / 设备号） */
  extractionDeviceNos: () => api.get("/cases/extraction/device_nos/"),
  deleteExtractionBatch: (id: string) => api.delete(`/cases/extraction/${id}/`),
  saveExtraction: (id: string, data: any) => api.post(`/cases/extraction/${id}/save_processing/`, data),
  completeExtraction: (id: string) => api.post(`/cases/extraction/${id}/complete/`),

  listLibraryBatches: (params?: Record<string, unknown>) => api.get("/cases/library/", { params }),
  getLibraryBatch: (id: string) => api.get(`/cases/library/${id}/`),
  /** 文库构建设备：按地区上次选择（厦门/香港） */
  libraryDeviceDefaults: () => api.get("/cases/library/device_defaults/"),
  /** 文库纯化磁珠/定量试剂：按地区上次填过的批号+有效期 */
  libraryReagentDefaults: () => api.get("/cases/library/reagent_defaults/"),
  // 2026-10-30：按提取板列顺序列出本建库批次样本（含 SKIP 孔位），供「提取顺序填入」
  libraryExtractionOrder: (id: string) => api.get(`/cases/library/${id}/extraction-order/`),
  createLibraryBatch: (data: { case_sample_ids: string[] }) => api.post("/cases/library/", data),
  pendingLibrary: () => api.get("/cases/library/pending/"),
  // ⚠️ 文库保存的请求体内联了 base64 照片（可达数 MB），跨境/慢网上传常超过默认 30s
  // 超时会导致请求体截断（nginx 400）→ 前端误报"保存失败"。故单独放宽到 180s。
  saveLibrary: (id: string, data: any) => api.post(`/cases/library/${id}/save_processing/`, data, { timeout: 180000 }),
  // NIPPT 实验照片独立上传 / 删除（避免 base64 内联导致保存请求体过大）
  // 单张照片压缩后约 300KB，跨境弱网下仍可能超过默认 30s，故单独放宽到 120s
  uploadNipptPhoto: (module: string, batchId: string, side: string, file: File) => {
    const fd = new FormData();
    fd.append("side", side);
    fd.append("file", file);
    return api.post<{ url: string; side: string }>(`/cases/${module}/${batchId}/photos/`, fd, { timeout: 120000 });
  },
  deleteNipptPhoto: (module: string, batchId: string, side: string, name: string) =>
    api.delete(`/cases/${module}/${batchId}/photos/?side=${side}&name=${encodeURIComponent(name)}`),
  completeLibrary: (id: string) => api.post(`/cases/library/${id}/complete/`),
  deleteLibraryBatch: (id: string) => api.delete(`/cases/library/${id}/`),

  listPoolingBatches: (params?: Record<string, unknown>) => api.get("/cases/pooling/", { params }),
  getPoolingBatch: (id: string) => api.get(`/cases/pooling/${id}/`),
  /** 文库定量/Pooling：上次用过的浓缩仪（不区分地区） */
  poolingDeviceDefaults: () => api.get("/cases/pooling/device_defaults/"),
  createPoolingBatch: (data: { case_sample_ids: string[] }) => api.post("/cases/pooling/", data),
  pendingPooling: () => api.get("/cases/pooling/pending/"),
  savePooling: (id: string, data: any) => api.post(`/cases/pooling/${id}/save_processing/`, data),
  completePooling: (id: string) => api.post(`/cases/pooling/${id}/complete/`),
  deletePoolingBatch: (id: string) => api.delete(`/cases/pooling/${id}/`),

  listHybSeqBatches: (params?: Record<string, unknown>) => api.get("/cases/hybseq/", { params }),
  getHybSeqBatch: (id: string) => api.get(`/cases/hybseq/${id}/`),
  /** 杂交及测序：上一批填过的试剂/批号/有效期 */
  hybSeqReagentDefaults: () => api.get("/cases/hybseq/reagent_defaults/"),
  createHybSeqBatch: (data: { case_sample_ids: string[] }) => api.post("/cases/hybseq/", data),
  pendingHybSeqMixes: () => api.get("/cases/hybseq/pending_mixes/"),
  saveHybSeq: (id: string, data: any) => api.post(`/cases/hybseq/${id}/save_processing/`, data),
  completeHybSeq: (id: string) => api.post(`/cases/hybseq/${id}/complete/`),
  deleteHybSeqBatch: (id: string) => api.delete(`/cases/hybseq/${id}/`),

  listBioinfoBatches: (params?: Record<string, unknown>) => api.get("/cases/bioinformatics/", { params }),
  getBioinfoBatch: (id: string) => api.get(`/cases/bioinformatics/${id}/`),
  createBioinfoBatch: (data: { case_sample_ids: string[] }) => api.post("/cases/bioinformatics/", data),
  pendingBioinfo: () => api.get("/cases/bioinformatics/pending/"),
  saveBioinfo: (id: string, data: any) => api.post(`/cases/bioinformatics/${id}/save_processing/`, data),
  completeBioinfo: (id: string) => api.post(`/cases/bioinformatics/${id}/complete/`),

  redo: (id: string, data: { original_case_sample_id: string; target_stage: string; sample_source: string }) =>
    api.post(`/cases/${id}/redo/`, data),
  sampleHistory: (id: string) =>
    api.get<Record<string, any>>(`/cases/${id}/sample_history/`),

  // 2026-10-30：手机照片 5~10MB，默认 30s 超时在慢网下必然失败（实测 nginx 30s 后返回 400/499）；
  // 这里单独放宽到 3 分钟，配合 SampleReceiving 的上传前压缩。
  uploadReceiptPhoto: (id: string, formData: FormData) =>
    api.post(`/cases/${id}/upload-receipt-photo/`, formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 180000,
    }),
};

// ── Public Registration (NIPPT) ───────────────────────────────
// ── Extensions (NIPT 拓展功能) ────────────────────────────────
export const extensionsApi = {
  thaiReport: {
    list: () => api.get("/extensions/thai-report/batches/"),
    get: (id: string) => api.get(`/extensions/thai-report/batches/${id}/`),
    create: (fd: FormData) =>
      api.post("/extensions/thai-report/batches/", fd, { timeout: 600000 }),
    remove: (id: string) => api.delete(`/extensions/thai-report/batches/${id}/`),
    download: (id: string) =>
      api.get(`/extensions/thai-report/batches/${id}/download/`, {
        responseType: "blob", timeout: 300000,
      }),
    reportFile: (id: string, itemId: number) =>
      api.get(`/extensions/thai-report/batches/${id}/items/${itemId}/report/`, {
        responseType: "blob", timeout: 120000,
      }),
    sourceFile: (id: string, which: "patient" | "result") =>
      api.get(`/extensions/thai-report/batches/${id}/source/${which}/`, {
        responseType: "blob", timeout: 120000,
      }),
  },
};

export const publicRegisterApi = {
  info: (token: string) =>
    api.get<{ case_number: string; panel: string; panel_name: string; expires: string }>(`/cases/public/info/${token}/`),
  submit: (token: string, data: { roles: string[]; patient_names: string[]; dob?: string[] }) =>
    api.post<{ case_number: string; message: string; sample_count: number }>(`/cases/public/register/${token}/`, data),
};

// ── Workflow Steps (NIPPT) ────────────────────────────────────
export const workflowStepsApi = {
  list: (params?: Record<string, unknown>) =>
    api.get<Pageable<WorkflowStep>>("/runs/steps/", { params }),
  get: (id: string) => api.get<WorkflowStep>(`/runs/steps/${id}/`),
  start: (id: string) => api.post<WorkflowStep>(`/runs/steps/${id}/start/`),
  complete: (id: string, data?: Record<string, unknown>) =>
    api.post<WorkflowStep>(`/runs/steps/${id}/complete/`, data),
  qcReview: (id: string, data: { qc_result: string; qc_notes?: string }) =>
    api.post<WorkflowStep>(`/runs/steps/${id}/qc_review/`, data),
  skip: (id: string) =>
    api.post<WorkflowStep>(`/runs/steps/${id}/skip/`),
  deleteStep: (id: string) => api.post(`/runs/steps/${id}/delete_step/`),
};

// ============ NIPPT Pre-Processing ============




// ── NIPT 分步批次（阶段2：提取 / 建库，新表 nipt_workflow）──
export const niptExtractionApi = {
  list: (params?: any) => api.get("/nipt/extraction/", { params }),
  detail: (id: string) => api.get(`/nipt/extraction/${id}/`),
  pending: () => api.get("/nipt/extraction/pending/"),
  create: (body: any) => api.post("/nipt/extraction/", body),
  remove: (id: string) => api.delete(`/nipt/extraction/${id}/`),
  complete: (id: string) => api.post(`/nipt/extraction/${id}/complete/`),
  reopen: (id: string) => api.post(`/nipt/extraction/${id}/reopen/`),
};

export const niptLibraryApi = {
  list: (params?: any) => api.get("/nipt/library/", { params }),
  detail: (id: string) => api.get(`/nipt/library/${id}/`),
  pending: () => api.get("/nipt/library/pending/"),
  create: (body: any) => api.post("/nipt/library/", body),
  remove: (id: string) => api.delete(`/nipt/library/${id}/`),
  complete: (id: string) => api.post(`/nipt/library/${id}/complete/`),
  reopen: (id: string) => api.post(`/nipt/library/${id}/reopen/`),
};

// ── NIPT 分步批次（阶段3：Pooling / 测序 / 生信）──
const _mkNiptStep = (seg: string) => ({
  list: (params?: any) => api.get(`/nipt/${seg}/`, { params }),
  detail: (id: string) => api.get(`/nipt/${seg}/${id}/`),
  pending: () => api.get(`/nipt/${seg}/pending/`),
  create: (body: any) => api.post(`/nipt/${seg}/`, body),
  remove: (id: string) => api.delete(`/nipt/${seg}/${id}/`),
  complete: (id: string) => api.post(`/nipt/${seg}/${id}/complete/`),
  reopen: (id: string) => api.post(`/nipt/${seg}/${id}/reopen/`),
});

export const niptPoolingApi = _mkNiptStep("pooling");
export const niptSequencingApi = _mkNiptStep("sequencing");
export const niptBioinformaticsApi = _mkNiptStep("bioinformatics");

// 菜单角标：5 步待处理数量（一次取全）
export const niptPendingApi = {
  counts: () => api.get("/nipt/pending-counts/"),
};