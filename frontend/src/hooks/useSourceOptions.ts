// useSourceOptions.ts — 来源筛选选项（2026-11-30）
//
// 背景：案例管理 / 样本签收的「来源」下拉原来是前端硬编码 24 个值，
// 登记时新填的来源筛不到（库里已有 31 种）。改为从后端动态取，
// 模块级缓存一次会话只请求一次；接口失败时退回旧的固定列表。
import { useEffect, useState } from "react";
import api from "../api/client";

export type SourceOption = { value: string; count: number };

/** 接口失败/未返回时的兜底（原硬编码列表，保持可用） */
const FALLBACK = [
  "国内", "中国香港", "泰国", "巴西", "巴西万基", "越南", "韩国", "阿联酋", "美国",
  "北马其顿", "马来西亚", "CYJ印度", "CYJ澳洲", "CYJ秘鲁", "CYJ美国",
  "CYJ西班牙", "CYJ加纳", "CYJ马来西亚", "西班牙代理", "西班牙巴塞罗那经销商",
  "YLH西班牙bygens", "YLH西班牙LABGENETICS", "YLH墨西哥经销商", "YLH新加坡经销商",
];

let cache: SourceOption[] | null = null;
let inflight: Promise<SourceOption[]> | null = null;

export function useSourceOptions() {
  const [list, setList] = useState<SourceOption[]>(cache || []);

  useEffect(() => {
    if (cache) return;
    if (!inflight) {
      inflight = api
        .get("/cases/source-options/")
        .then((r: any) => (cache = (r.data?.results || []) as SourceOption[]))
        .catch(() => (cache = [] as SourceOption[]))
        .finally(() => { inflight = null; });
    }
    let alive = true;
    inflight!.then((v) => { if (alive) setList(v || []); });
    return () => { alive = false; };
  }, []);

  const src = list.length ? list : FALLBACK.map((v) => ({ value: v, count: 0 }));
  return src.map((o) => ({
    value: o.value,
    label: o.value,
    title: o.count ? `${o.value}（${o.count} 个样本）` : o.value,
  }));
}

export default useSourceOptions;
