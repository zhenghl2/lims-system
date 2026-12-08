// NiptStepDetail.tsx — NIPT 分步批次详情（阶段3：5 步全部走新表）
// 5 个实验组件原样挂载，仅通过 apiBase 换接口地址（默认 "/runs" → 旧页面行为不变）。
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, Space, Button, Tag, Spin, Typography, message, Modal } from "antd";
import { ReloadOutlined, LeftOutlined, RightOutlined, CheckOutlined, UndoOutlined } from "@ant-design/icons";
import {
  niptExtractionApi, niptLibraryApi, niptPoolingApi, niptSequencingApi, niptBioinformaticsApi,
} from "../api";
import { NIPT_STEP_META } from "./NiptStepBatches";
import { runTabSave } from "../utils/niptTabSave";

import NiptExtractionTab from "./NiptExtractionTab";
import NiptLibraryTab from "./NiptLibraryTab";
import NiptPoolingTab from "./NiptPoolingTab";
import NiptSequencingTab from "./NiptSequencingTab";
import NiptBioinformaticsTab from "./NiptBioinformaticsTab";

const { Text, Title } = Typography;

const STEP_ORDER = ["extraction", "library", "pooling", "sequencing", "bioinformatics"];
const STEP_API: Record<string, any> = {
  extraction: niptExtractionApi,
  library: niptLibraryApi,
  pooling: niptPoolingApi,
  sequencing: niptSequencingApi,
  bioinformatics: niptBioinformaticsApi,
};

/** 2026-11-10：改成左右分栏（批次列表在左、详情在右），不再走独立路由。
 *  step / batchId 由父组件 NiptStepBatches 传入；onChanged 用于完成后刷新左侧列表。 */
export default function NiptStepDetail({ step, batchId, onChanged }: {
  step: string;
  batchId: string;
  onChanged?: () => void;
}) {
  const navigate = useNavigate();
  const meta = NIPT_STEP_META[step];
  const stepIdx = Math.max(0, STEP_ORDER.indexOf(step));
  const api = STEP_API[step];
  const apiBase = `/nipt/${step}`;

  const [detail, setDetail] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);

  const fetchDetail = useCallback(async () => {
    if (!batchId || !api) return;
    setLoading(true);
    setDetail(null);            // 2026-11-10：先清空，避免上一条批次内容残留
    try {
      const res: any = await api.detail(batchId);
      setDetail(res.data);
    } catch (e: any) {
      const code = e?.response?.status;
      message.error(code === 404 ? "批次不存在或已删除" : "批次详情加载失败");
      setDetail(null);
    } finally {
      setLoading(false);
    }
  }, [batchId, api]);

  useEffect(() => { fetchDetail(); }, [fetchDetail]);

  const samples = useMemo(() => detail?.samples || [], [detail]);

  /** 建库缺照片提示（只在「完成本步」时提醒；照片可完成后补传） */
  const photosMissingText = (): string => {
    if (step !== "library") return "";
    if (!detail?.samples?.length) return "";
    const photos = (detail?.library_data || {}).photos;
    return Array.isArray(photos) && photos.length ? "" : "本批次";
  };

  const doCompleteStep = async () => {
    if (!api) return;
    setBusy(true);
    try {
      // 2026-10-21：先保存当前页签的填写，再提交完成（否则未保存的记录会丢）
      const ok = await runTabSave();
      if (!ok) { message.warning("请先补全必填项并保存成功，再完成本步"); return; }
      await api.complete(batchId);
      message.success("本步已完成");
      fetchDetail();
      onChanged?.();
    } catch (e: any) {
      message.error(e?.response?.data?.error || "完成失败");
    } finally { setBusy(false); }
  };

  const completeStep = async () => {
    const missPh = photosMissingText();
    Modal.confirm({
      title: missPh ? "尚未上传实验照片" : "完成本步？",
      content: missPh
        ? `${missPh}尚未上传实验照片，确定完成吗？（可完成后再补传）`
        : "完成本步后该批次锁定（可撤销完成）",
      okText: missPh ? "确定完成" : "确定",
      cancelText: missPh ? "返回上传" : "取消",
      onOk: () => doCompleteStep(),
    });
  };

  const reopenStep = async () => {
    if (!api) return;
    setBusy(true);
    try {
      await api.reopen(batchId);
      message.success("已撤销完成，可继续编辑");
      fetchDetail();
      onChanged?.();
    } catch (e: any) {
      message.error(e?.response?.data?.error || "操作失败");
    } finally { setBusy(false); }
  };

  if (!meta || !api) return <Card><Text type="danger">未知步骤：{step}</Text></Card>;

  const renderTab = () => {
    if (loading || !detail) {
      return <div style={{ padding: 40, textAlign: "center" }}><Spin /></div>;
    }
    switch (step) {
      case "extraction":
        return <NiptExtractionTab batch={detail} samples={samples} onRefresh={fetchDetail} apiBase={apiBase} />;
      case "library":
        return <NiptLibraryTab batch={detail} samples={samples} onRefresh={fetchDetail} apiBase={apiBase} />;
      case "pooling":
        return <NiptPoolingTab batch={detail} onRefresh={fetchDetail} apiBase={apiBase} />;
      case "sequencing":
        return <NiptSequencingTab batch={detail} onRefresh={fetchDetail} apiBase={apiBase} />;
      case "bioinformatics":
        return <NiptBioinformaticsTab batch={detail} samples={samples} onRefresh={fetchDetail} apiBase={apiBase} />;
      default:
        return null;
    }
  };

  const prevStep = stepIdx > 0 ? STEP_ORDER[stepIdx - 1] : null;
  const nextStep = stepIdx < STEP_ORDER.length - 1 ? STEP_ORDER[stepIdx + 1] : null;
  const isCompleted = detail?.status === "COMPLETED";

  return (
    <Card
      size="small"
      title={
        <Space wrap>
          <Title level={5} style={{ margin: 0 }}>{meta.title}</Title>
          {detail?.batch_number && <Text code>{detail.batch_number}</Text>}
          {detail?.status && (
            <Tag color={isCompleted ? "green" : "blue"}>{detail.status_display || detail.status}</Tag>
          )}
          {/* 2026-11-12：生信批次显示上游测序 Chip 号 */}
          {(detail?.source_chips || []).length > 0 && (
            <Tag color="geekblue">测序 Chip {detail.source_chips.join("、")}</Tag>
          )}
          {detail?.photos_pending && <Tag color="orange">📷 待补照片</Tag>}
          {detail && <Text type="secondary" style={{ fontSize: 12 }}>{samples.length} 个样本</Text>}
        </Space>
      }
      extra={
        <Space>
          {isCompleted
            ? <Button size="small" icon={<UndoOutlined />} loading={busy} onClick={reopenStep}>撤销完成</Button>
            : <Button size="small" type="primary" icon={<CheckOutlined />} loading={busy} onClick={completeStep}>完成本步</Button>}
          {prevStep && <Button size="small" icon={<LeftOutlined />} onClick={() => navigate(`/nipt/${prevStep}`)}>上一步列表</Button>}
          {nextStep && <Button size="small" onClick={() => navigate(`/nipt/${nextStep}`)}>下一步列表<RightOutlined /></Button>}
          <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={fetchDetail}>刷新</Button>
        </Space>
      }
    >
      {renderTab()}
    </Card>
  );
}
