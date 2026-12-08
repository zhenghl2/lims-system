import { useEffect, useState } from "react";
import { Modal, Descriptions, Table, Tag, Button, Space, Alert, Spin, Empty } from "antd";
import { ReloadOutlined, LinkOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { samplesApi } from "../api";

const QC_COLOR: Record<string, string> = { PASS: "green", FAIL: "red" };
const ROW_COLOR: Record<string, string> = {
  QUEUED: "default", PROCESSING: "processing", COMPLETED: "green",
  PASSED_QC: "green", FAILED_QC: "red", PENDING: "default", IN_PROGRESS: "processing",
};
const ACTION_LABEL: Record<string, string> = {
  RETEST: "重做", RECOLLECTED: "重采", RECOLLECT: "重采", REJECTED: "拒收",
  QC_USED: "作质控使用", BACKFILL_STATUS: "状态回填", STEP_FAILED: "步骤失败",
  REDO: "重做", RESAMPLE: "重采",
};

const fmt = (v?: string) => (v ? dayjs(v).format("MM-DD HH:mm") : "-");

/** 2026-12-08：实验步骤 → 批次页路由（点批次号直接跳过去） */
const STEP_ROUTE: Record<string, string> = {
  PLASMA_SEPARATED: "/plasma-separation",
  EXTRACTION: "/nipt/extraction",
  LIBRARY: "/nipt/library",
  POOLING: "/nipt/pooling",
  SEQUENCING: "/nipt/sequencing",
  BIOINFO: "/nipt/bioinformatics",
};

/**
 * 样本实验记录弹窗 —— 2026-12-08
 * 只读展示：每步批次 / 行状态 / QC / 操作人 / 时间 / 备注 + 历史事件；
 * 失败步骤高亮，并在底部给出「重做 / 重采」入口。
 */
export default function SampleTimelineModal({
  open, sampleId, onClose, onRedo, onRecollect,
}: {
  open: boolean;
  sampleId?: string;
  onClose: () => void;
  onRedo?: (id: string) => void;
  onRecollect?: (id: string) => void;
}) {
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!open || !sampleId) return;
    setLoading(true); setErr(""); setData(null);
    samplesApi.timeline(sampleId)
      .then((r: any) => setData(r.data))
      .catch(() => setErr("加载实验记录失败"))
      .finally(() => setLoading(false));
  }, [open, sampleId]);

  const s = data?.sample || {};
  const steps: any[] = data?.steps || [];
  const history: any[] = data?.history || [];

  const columns: any[] = [
    {
      title: "步骤", dataIndex: "label", width: 120,
      render: (v: string, r: any) => (
        <Space size={4}>
          <Tag color={r.is_failure ? "red" : "blue"}>{v}</Tag>
          {r.attempt > 1 ? <Tag color="orange">第{r.attempt}次</Tag> : null}
          {r.is_qc ? <Tag color="green">QC</Tag> : null}
        </Space>
      ),
    },
    {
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
    },
    {
      title: "行状态", dataIndex: "status", width: 110,
      render: (v: string) => (v ? <Tag color={ROW_COLOR[v] || "default"}>{v}</Tag> : "-"),
    },
    {
      title: "QC", dataIndex: "qc_status", width: 80,
      render: (v: string) => (v ? <Tag color={QC_COLOR[v] || "default"}>{v}</Tag> : "-"),
    },
    { title: "操作人", dataIndex: "operator", width: 90, render: (v: string) => v || "-" },
    { title: "时间", dataIndex: "at", width: 110, render: (v: string) => fmt(v) },
    {
      title: "备注", dataIndex: "qc_note",
      render: (v: string, r: any) => (
        <span style={{ color: r.is_failure ? "#cf1322" : undefined }}>{v || r.extra || "-"}</span>
      ),
    },
  ];

  return (
    <Modal
      open={open}
      onCancel={onClose}
      width={980}
      title={s.sample_id ? `实验记录 · ${s.sample_id}` : "实验记录"}
      footer={
        <Space>
          <Button onClick={onClose}>关闭</Button>
          {data?.can_recollect ? (
            <Button style={{ borderColor: "#722ed1", color: "#722ed1" }} onClick={() => onRecollect?.(s.id)}>
              🩸 重采
            </Button>
          ) : null}
          {data?.can_redo ? (
            <Button type="primary" icon={<ReloadOutlined />} onClick={() => onRedo?.(s.id)}>
              重做（从提取重来）
            </Button>
          ) : null}
        </Space>
      }
    >
      {loading ? (
        <div style={{ padding: 40, textAlign: "center" }}><Spin /></div>
      ) : err ? (
        <Alert type="error" message={err} />
      ) : !data ? (
        <Empty />
      ) : (
        <>
          {s.failed_step ? (
            <Alert
              type="error"
              style={{ marginBottom: 12 }}
              message={`${s.failed_step_label || s.failed_step} 步骤未通过${s.failure_at ? "（" + fmt(s.failure_at) + "）" : ""}`}
              description={s.failure_note || "QC 未通过，可重做或重采"}
            />
          ) : s.status === "REJECTED" ? (
            <Alert type="warning" style={{ marginBottom: 12 }} message="样本已拒收" description={s.rejection_reason || ""} />
          ) : null}

          <Descriptions size="small" column={4} bordered style={{ marginBottom: 12 }}>
            <Descriptions.Item label="样本号">{s.sample_id || "-"}</Descriptions.Item>
            <Descriptions.Item label="VG ID">{s.vg_id || "-"}</Descriptions.Item>
            <Descriptions.Item label="姓名">{s.patient_name || "-"}</Descriptions.Item>
            <Descriptions.Item label="来源">{s.sample_source || "-"}</Descriptions.Item>
            <Descriptions.Item label="当前阶段">
              <Tag color="magenta">{s.derived_stage_label || s.status_display || s.status}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="剩余血浆">{s.plasma_remaining ?? "-"} 份</Descriptions.Item>
            <Descriptions.Item label="重采次数">{s.retest_flag || "-"}</Descriptions.Item>
            <Descriptions.Item label="重采自">{s.recollected_from_vg_id || "-"}</Descriptions.Item>
          </Descriptions>

          <Table
            size="small"
            rowKey={(r: any, i?: number) => `${r.step}-${r.batch}-${i}`}
            dataSource={steps}
            columns={columns}
            pagination={false}
            scroll={{ y: 320 }}
            onRow={(r: any) => (r.is_failure ? { style: { background: "#fff1f0" } } : {})}
          />

          {history.length ? (
            <div style={{ marginTop: 12 }}>
              <div style={{ fontWeight: 600, marginBottom: 4 }}>操作历史</div>
              {history.map((h: any, i: number) => (
                <div key={i} style={{ fontSize: 12, color: "#595959" }}>
                  · [{fmt(h.timestamp)}] {ACTION_LABEL[h.action] || h.action}
                  {h.reason ? ` — ${h.reason}` : ""}
                </div>
              ))}
            </div>
          ) : null}

          {!data.can_redo && data.redo_blocked_reason && (data.can_recollect || s.failed_step) ? (
            <Alert style={{ marginTop: 12 }} type="info" showIcon message={data.redo_blocked_reason} />
          ) : null}
        </>
      )}
    </Modal>
  );
}
