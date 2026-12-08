import { create } from "zustand";
import userManagementApi from "../api/userManagement";

type ModulePerm = { view: boolean; edit: boolean };

interface PermStore {
  /** 是否已完成一次加载（成功或降级） */
  loaded: boolean;
  /** 后端开关：false 时前端不做任何拦截（默认，行为与旧版一致） */
  enforce: boolean;
  isSuperuser: boolean;
  perms: Record<string, ModulePerm>;
  load: (force?: boolean) => Promise<void>;
  reset: () => void;
}

let inflight: Promise<void> | null = null;

export const usePermStore = create<PermStore>((set) => ({
  loaded: false,
  enforce: false,
  isSuperuser: false,
  perms: {},

  load: async (force = false) => {
    if (inflight && !force) return inflight;
    inflight = (async () => {
      try {
        const { data } = await userManagementApi.myPermissions();
        set({
          loaded: true,
          enforce: !!data?.enforce_ui,
          isSuperuser: !!data?.is_superuser,
          perms: data?.permissions || {},
        });
      } catch (e) {
        // fail-open：权限接口不可用时不锁界面（菜单是可用性问题，不是安全边界）
        // eslint-disable-next-line no-console
        console.warn("[permissions] 加载失败，界面保持全开", e);
        set({ loaded: true, enforce: false, isSuperuser: false, perms: {} });
      } finally {
        inflight = null;
      }
    })();
    return inflight;
  },

  reset: () => set({ loaded: false, enforce: false, isSuperuser: false, perms: {} }),
}));
