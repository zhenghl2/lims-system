import { useCallback } from "react";
import { usePermStore } from "../store/permissions";

/**
 * 权限判定 hook。
 * can(module) / canView / canEdit —— 依赖项完整，权限变化后组件会重渲染。
 *
 * 判定顺序：
 *   1. 无模块归属（仪表盘等）→ 放行
 *   2. 未加载完 或 后端开关关闭 → 放行（与旧版行为一致）
 *   3. 超级管理员 → 放行
 *   4. 查角色并集（未配置 = 无权限）
 */
export function usePermissions() {
  const loaded = usePermStore((s) => s.loaded);
  const enforce = usePermStore((s) => s.enforce);
  const isSuperuser = usePermStore((s) => s.isSuperuser);
  const perms = usePermStore((s) => s.perms);

  const can = useCallback(
    (module?: string | null, action: "view" | "edit" = "view") => {
      if (!module) return true;
      if (!loaded || !enforce) return true;
      if (isSuperuser) return true;
      return !!perms[module]?.[action];
    },
    [loaded, enforce, isSuperuser, perms]
  );

  return {
    loaded,
    enforce,
    can,
    canView: (module?: string | null) => can(module, "view"),
    canEdit: (module?: string | null) => can(module, "edit"),
  };
}
