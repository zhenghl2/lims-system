import { Button, Card, Space, Typography, message } from "antd";
import { HomeOutlined, LockOutlined, ReloadOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { usePermStore } from "../store/permissions";

/**
 * 独立 403 页：无权访问某模块时展示（不静默跳首页，避免用户困惑）。
 * 放在 layout 内容区渲染，侧边栏保持可见。
 */
export default function NoAccess({ module }: { module?: string | null }) {
  const navigate = useNavigate();
  const load = usePermStore((s) => s.load);

  const refresh = async () => {
    await load(true);
    message.success("权限已刷新，若仍无权限请联系管理员");
  };

  return (
    <div style={{
      display: "flex", justifyContent: "center", alignItems: "center",
      minHeight: "55vh", padding: 24,
    }}>
      <Card style={{ maxWidth: 560, width: "100%", textAlign: "center" }}>
        <LockOutlined style={{ fontSize: 46, color: "#faad14" }} />
        <Typography.Title level={4} style={{ marginTop: 14, marginBottom: 6 }}>
          无访问权限
        </Typography.Title>
        <Typography.Paragraph type="secondary" style={{ marginBottom: 6 }}>
          当前账号未被授予该模块的查看权限。如需使用，请联系管理员在
          <b> 用户管理 → 角色权限 </b>中为你的角色勾选对应模块。
        </Typography.Paragraph>
        {module ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            模块代码：{module}
          </Typography.Text>
        ) : null}
        <div style={{ marginTop: 20 }}>
          <Space>
            <Button
              type="primary"
              icon={<HomeOutlined />}
              onClick={() => navigate("/")}
              style={{
                background: "linear-gradient(135deg, #0066ff, #4d94ff)",
                borderColor: "#0066ff",
              }}
            >
              返回首页
            </Button>
            <Button icon={<ReloadOutlined />} onClick={refresh}>
              刷新权限
            </Button>
          </Space>
        </div>
      </Card>
    </div>
  );
}
