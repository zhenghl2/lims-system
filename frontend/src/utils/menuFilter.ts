import { moduleForPath } from "../config/moduleRoutes";

type MenuNode = {
  key?: string;
  children?: MenuNode[];
  module?: string | null;
  type?: string;
};

type CanView = (module?: string | null) => boolean;

function resolveModule(item: MenuNode): string | null {
  if (Object.prototype.hasOwnProperty.call(item, "module")) return item.module ?? null;
  return item.key ? moduleForPath(item.key) : null;
}

/**
 * 按 view 权限过滤菜单树（支持 antd 的 type:"group" 分组）。
 * - 叶子：无权限则移除
 * - 分组：子项全被移除后，分组本身也隐藏
 * - 保持原顺序与原始对象引用（除被裁剪的分组）
 */
export function filterMenu<T extends MenuNode>(items: T[], canView: CanView): T[] {
  const out: T[] = [];
  for (const item of items) {
    if (item.children && item.children.length) {
      const children = item.children.filter((c) => canView(resolveModule(c)));
      if (children.length) out.push({ ...item, children } as T);
    } else if (canView(resolveModule(item))) {
      out.push(item);
    }
  }
  return out;
}
