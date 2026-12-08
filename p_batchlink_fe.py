# -*- coding: utf-8 -*-
"""样本实验记录 → 批次深链：前端 3 个文件"""
import io

# ── ① 弹窗：批次列变链接（新标签打开，保留样本页上下文）────────────
P1 = "/opt/lims/frontend/src/components/SampleTimelineModal.tsx"
s = io.open(P1, encoding="utf-8").read()

A = 'import { ReloadOutlined } from "@ant-design/icons";'
assert s.count(A) == 1, "icon import"
s = s.replace(A, 'import { ReloadOutlined, LinkOutlined } from "@ant-design/icons";', 1)

A = '''const fmt = (v?: string) => (v ? dayjs(v).format("MM-DD HH:mm") : "-");'''
assert s.count(A) == 1, "fmt 锚点"
s = s.replace(A, '''const fmt = (v?: string) => (v ? dayjs(v).format("MM-DD HH:mm") : "-");

/** 2026-12-08：实验步骤 → 批次页路由（点批次号直接跳过去） */
const STEP_ROUTE: Record<string, string> = {
  PLASMA_SEPARATED: "/plasma-separation",
  EXTRACTION: "/nipt/extraction",
  LIBRARY: "/nipt/library",
  POOLING: "/nipt/pooling",
  SEQUENCING: "/nipt/sequencing",
  BIOINFO: "/nipt/bioinformatics",
};''', 1)

A = '''    {
      title: "批次", dataIndex: "batch", width: 220,
      render: (v: string, r: any) => v ? (
        <span>
          {v}
          {r.batch_status ? <Tag style={{ marginLeft: 4, fontSize: 10 }}>{r.batch_status}</Tag> : null}
        </span>
      ) : "-",
    },'''
assert s.count(A) == 1, "批次列锚点"
s = s.replace(A, '''    {
      title: "批次", dataIndex: "batch", width: 240,
      render: (v: string, r: any) => {
        if (!v) return "-";
        const tag = r.batch_status ? (
          <Tag style={{ marginLeft: 4, fontSize: 10 }}>{r.batch_status}</Tag>
        ) : null;
        // 没有 batch_id（历史数据/批次已删）→ 保持纯文本
        if (!r.batch_id) return <span>{v}{tag}</span>;
        const href = `${STEP_ROUTE[r.step] || "/nipt/extraction"}?batch=${r.batch_id}`;
        return (
          <span>
            <a href={href} target="_blank" rel="noopener noreferrer" title="在新标签页打开该批次">
              {v} <LinkOutlined style={{ fontSize: 11 }} />
            </a>
            {tag}
          </span>
        );
      },
    },''', 1)
io.open(P1, "w", encoding="utf-8").write(s)
print("① 弹窗：批次链接 OK")

# ── ② 分步批次页：认 ?batch= 深链 ─────────────────────────────
P2 = "/opt/lims/frontend/src/pages/NiptStepBatches.tsx"
s = io.open(P2, encoding="utf-8").read()

A = 'import { useNavigate, useParams } from "react-router-dom";'
assert s.count(A) == 1, "router import"
s = s.replace(A, 'import { useNavigate, useParams, useSearchParams } from "react-router-dom";', 1)

A = '''  // 2026-11-10：切换步骤时必须清掉选中批次（上一步的批次号在新步骤里不存在 → 加载失败）
  useEffect(() => { setSelectedId(""); }, [step]);'''
assert s.count(A) == 1, "step 清空锚点"
s = s.replace(A, '''  // 2026-11-10：切换步骤时必须清掉选中批次（上一步的批次号在新步骤里不存在 → 加载失败）
  useEffect(() => { setSelectedId(""); }, [step]);

  // 2026-12-08：支持深链「样本实验记录 → 批次」（/nipt/<step>?batch=<批次id>）
  // 直接按 id 打开右侧详情，不依赖左侧列表是否已加载到该批次
  const [searchParams] = useSearchParams();
  const deepBatch = searchParams.get("batch") || "";
  useEffect(() => {
    if (!deepBatch) return;
    setSelectedId(deepBatch);
    setSelectedStep(step);
  }, [deepBatch, step]);''', 1)
io.open(P2, "w", encoding="utf-8").write(s)
print("② 分步批次页：?batch= 深链 OK")

# ── ③ 血浆分离页：认 ?batch= 深链 ────────────────────────────
P3 = "/opt/lims/frontend/src/pages/NiptPlasmaSeparation.tsx"
s = io.open(P3, encoding="utf-8").read()

A = 'import { useState, useEffect, useCallback } from "react";'
assert s.count(A) == 1, "react import"
s = s.replace(A, 'import { useState, useEffect, useCallback, useRef } from "react";\nimport { useSearchParams } from "react-router-dom";', 1)

A = '''  const selectBatch = (batch: any) => {
    setSelectedBatch(batch);
    fetchDetail(batch.id);
  };'''
assert s.count(A) == 1, "selectBatch 锚点"
s = s.replace(A, '''  const selectBatch = (batch: any) => {
    setSelectedBatch(batch);
    fetchDetail(batch.id);
  };

  // 2026-12-08：支持深链「样本实验记录 → 批次」（/plasma-separation?batch=<批次id>）
  const [searchParams] = useSearchParams();
  const deepBatch = searchParams.get("batch") || "";
  const deepApplied = useRef(false);
  useEffect(() => {
    if (!deepBatch || deepApplied.current || !batches.length) return;
    deepApplied.current = true;
    const hit = batches.find((x: any) => x.id === deepBatch);
    if (hit) {
      selectBatch(hit);
    } else {
      // 不在前 50 条里 → 直接按 id 拉详情
      setSelectedBatch({ id: deepBatch, batch_number: "" });
      fetchDetail(deepBatch);
    }
  }, [deepBatch, batches.length]);''', 1)
io.open(P3, "w", encoding="utf-8").write(s)
print("③ 血浆分离页：?batch= 深链 OK")

# ── ④ 批次详情：404 时给明确提示 ────────────────────────────
P4 = "/opt/lims/frontend/src/pages/NiptStepDetail.tsx"
s = io.open(P4, encoding="utf-8").read()
A = '''      const res: any = await api.detail(batchId);
      setDetail(res.data);
    } catch {
      message.error("批次详情加载失败");
      setDetail(null);
    } finally {'''
assert s.count(A) == 1, "detail catch 锚点"
s = s.replace(A, '''      const res: any = await api.detail(batchId);
      setDetail(res.data);
    } catch (e: any) {
      const code = e?.response?.status;
      message.error(code === 404 ? "批次不存在或已删除" : "批次详情加载失败");
      setDetail(null);
    } finally {''', 1)
io.open(P4, "w", encoding="utf-8").write(s)
print("④ 批次详情：404 提示 OK")
