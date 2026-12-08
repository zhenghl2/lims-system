/**
 * 路由 → 权限模块 的唯一映射（P0-2）
 *
 * 后端 MODULES 定义在 lims/apps/users/role_modules.py，本文件只做「路径归属」。
 * 规则顺序敏感：越具体的放越前，命中即返回。
 * 未命中 = null = 不拦截（新增页面默认可见，避免上线即锁死）。
 */

const RULES: Array<[string, string]> = [
  // ── NIPPT 子系统 ──
  ["/nippt/cases", "nippt_cases"],
  ["/nippt/registration", "nippt_register"],
  ["/nippt/bioinformatics", "nippt_bioinfo"],
  ["/nippt/reports", "nippt_reports"],
  ["/nippt/extensions", "extensions"],
  ["/nippt/", "nippt_cases"], // receiving/preprocessing/extraction/library/pooling/hyb-seq/workflow 归案例流程

  // ── HPV 子系统 ──
  ["/hpv/", "hpv"],

  // ── 平台 / 资源 ──
  ["/user-management", "users"],
  ["/notifications", "notifications"],

  // ── NIPT 子系统（长前缀在前）──
  ["/plasma-separation", "nipt_plasma"],
  ["/reports-nipt", "nipt_reports"],
  ["/receiving", "nipt_receiving"],
  ["/samples", "nipt_samples"],
  ["/bioinformatics", "nipt_bioinfo"],
  ["/nipt/", "nipt_workflow"], // TODO 实验流程模块后续删除，届时重新分配
  ["/workflow", "nipt_workflow"],

  // ── 质量管理 / 资源 / 拓展 ──
  ["/qc", "qc"],
  ["/documents", "documents"],
  ["/training", "training"],
  ["/quality", "quality"],
  ["/audit", "audit"],
  ["/extensions", "extensions"],
  ["/instruments", "instruments"],
  ["/reagents", "reagents"],
];

/** 返回该路径归属的模块 key；null = 不受模块权限约束 */
export function moduleForPath(pathname: string): string | null {
  if (!pathname) return null;
  // 仪表盘一律可见（落地页，避免无权限账号登录即白屏）
  if (pathname === "/" || pathname.includes("dashboard")) return null;
  for (const [prefix, module] of RULES) {
    if (pathname.startsWith(prefix)) return module;
  }
  return null;
}
