import React, { useEffect, useState } from "react";
import {
  Form,
  Typography,
  InputNumber,
  Row,
  Col,
  Space,
  Button,
  Switch,
  Select,
  Alert,
  message,
} from "antd";
import {
  ClockCircleOutlined,
  ControlOutlined,
  LockOutlined,
  SaveOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import SystemSettingService from "../../../services/systemSettingService";
import StepUpModal, { isStepUpRequired } from "../../../components/auth/StepUpModal";

const { Text, Title } = Typography;

const SettingRow = ({ title, description, children, icon }: { title: string; description?: string; children: React.ReactNode; icon?: React.ReactNode }) => (
  <Row
    gutter={[16, 16]}
    style={{ padding: "20px 0", borderBottom: "1px solid #f0f0f0" }}
  >
    <Col xs={24} md={14}>
      <Space direction="vertical" size={0}>
        <Space>
          {icon}
          <Text strong style={{ fontSize: "15px" }}>
            {title}
          </Text>
        </Space>
        <Text type="secondary" style={{ fontSize: "13px" }}>
          {description}
        </Text>
      </Space>
    </Col>
    <Col
      xs={24}
      md={10}
      style={{
        display: "flex",
        justifyContent: "flex-end",
        alignItems: "center",
      }}
    >
      {children}
    </Col>
  </Row>
);

const SecurityTab: React.FC = () => {
  // Saving settings is one of the actions behind the step-up guard, and this
  // screen owns the master MFA switch. Without a prompt here, turning MFA on
  // would make turning it off again impossible from the UI — a kill switch
  // that cannot be reached is not a kill switch.
  const [stepUpOpen, setStepUpOpen] = useState(false);
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);

  const warningMinutes = Form.useWatch("idle_warning_minutes", form) ?? 1;
  const mfaEnabled = Form.useWatch("mfa_enabled", form) ?? false;
  const trustedDays = Form.useWatch("mfa_trusted_device_days", form) ?? 14;
  const stepUpMinutes = Form.useWatch("mfa_step_up_minutes", form) ?? 0;

  const load = async () => {
    try {
      const settings = await SystemSettingService.getSettings();
      form.setFieldsValue(settings);
    } catch {
      message.error("Failed to load security settings");
    }
  };

  useEffect(() => { load(); }, []);

  const handleSave = async () => {
    setLoading(true);
    try {
      await SystemSettingService.updateSettings(form.getFieldsValue());
      message.success("Security settings saved");
      setStepUpOpen(false);
      load();
    } catch (err) {
      if (isStepUpRequired(err)) {
        setStepUpOpen(true);
        return;
      }
      message.error("Failed to save security settings");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Form form={form} layout="vertical">
      <div style={{ maxWidth: 900, margin: "0 auto", padding: "0 16px" }}>
        {/* Section: Session Security */}
        <div style={{ marginBottom: 40 }}>
          <Title level={5} style={{ marginBottom: 8 }}>
            <ControlOutlined /> Session Security
          </Title>
          <div style={{ background: "#fafafa", padding: "0 20px", borderRadius: 8 }}>
            <SettingRow
              title="Idle Timeout"
              description={`Automatically logs out when idle, also when the window was closed without logging out — a warning is shown ${warningMinutes} minutes before timeout`}
              icon={<ClockCircleOutlined style={{ color: "#faad14" }} />}
            >
              <Form.Item name="idle_timeout_minutes" noStyle>
                <InputNumber min={2} max={480} step={5} addonAfter="min" style={{ width: 160 }} />
              </Form.Item>
            </SettingRow>
            <SettingRow
              title="Warning Lead Time"
              description="Shows a warning before automatically logging out"
              icon={<ClockCircleOutlined style={{ color: "#faad14" }} />}
            >
              <Form.Item name="idle_warning_minutes" noStyle>
                <InputNumber min={1} max={10} step={1} addonAfter="min" style={{ width: 160 }} />
              </Form.Item>
            </SettingRow>
          </div>
        </div>

        {/* Password Policy */}
        <div style={{ marginBottom: 40 }}>
          <Title level={5} style={{ marginBottom: 8 }}>
            <ControlOutlined /> Password Policy
          </Title>
          <div style={{ background: "#fafafa", padding: "0 20px", borderRadius: 8 }}>
            <SettingRow
              title="Minimum Password Length"
              description="Minimum number of characters required for all user passwords, including ones set in User Management. Never below 8."
              icon={<ControlOutlined style={{ color: "#1890ff" }} />}
            >
              <Space>
                <Form.Item name="password_min_length" noStyle>
                  <InputNumber min={8} max={32} style={{ width: 100 }} />
                </Form.Item>
                <Text type="secondary">chars</Text>
              </Space>
            </SettingRow>
            <SettingRow
              title="Password Expiry"
              description="Users must change their password after this many days. Set to 0 to disable."
              icon={<ClockCircleOutlined style={{ color: "#faad14" }} />}
            >
              <Space>
                <Form.Item name="password_expiry_days" noStyle>
                  <InputNumber min={0} max={365} style={{ width: 100 }} />
                </Form.Item>
                <Text type="secondary">days</Text>
              </Space>
            </SettingRow>
          </div>
        </div>

        {/* Multi-Factor Authentication */}
        <div style={{ marginBottom: 40 }}>
          <Title level={5} style={{ marginBottom: 8 }}>
            <SafetyCertificateOutlined /> Multi-Factor Authentication
          </Title>

          {mfaEnabled && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              title="Users enrol themselves at /mfa-setup"
              description={
                "Turning this on does not enrol anybody. People who have not set up " +
                "an authenticator keep signing in with a password alone until they do. " +
                "If someone loses their device an administrator resets it for them \u2014 " +
                "there are no printed recovery codes."
              }
            />
          )}

          <div style={{ background: "#fafafa", padding: "0 20px", borderRadius: 8 }}>
            <SettingRow
              title="Require a second factor"
              description="Master switch. Off means logging in works exactly as it did before."
              icon={<SafetyCertificateOutlined style={{ color: "#52c41a" }} />}
            >
              <Form.Item name="mfa_enabled" valuePropName="checked" noStyle>
                <Switch />
              </Form.Item>
            </SettingRow>

            <SettingRow
              title="Roles that must enrol"
              description="Everyone else may still opt in. Leave empty to compel nobody."
              icon={<ControlOutlined style={{ color: "#1890ff" }} />}
            >
              <Form.Item name="mfa_required_roles" noStyle>
                <Select
                  mode="multiple"
                  allowClear
                  disabled={!mfaEnabled}
                  placeholder="No roles required"
                  style={{ width: 280 }}
                  options={[
                    { value: "admin", label: "Admin" },
                    { value: "lab_manager", label: "Lab Manager" },
                    { value: "senior_pathologist", label: "Senior Pathologist" },
                    { value: "pathologist", label: "Pathologist" },
                    { value: "cytotechnologist", label: "Cytotechnologist" },
                    { value: "histo", label: "Histotechnologist" },
                    { value: "gross", label: "Grossing" },
                    { value: "register", label: "Registration" },
                  ]}
                />
              </Form.Item>
            </SettingRow>

            <SettingRow
              title="Remember a device for"
              description={
                trustedDays === 0
                  ? "Set to 0 \u2014 a code is required at every login, on every browser."
                  : "How long a browser may skip the code after the user ticks Remember this device."
              }
              icon={<ClockCircleOutlined style={{ color: "#faad14" }} />}
            >
              <Space>
                <Form.Item name="mfa_trusted_device_days" noStyle>
                  <InputNumber min={0} max={90} disabled={!mfaEnabled} style={{ width: 100 }} />
                </Form.Item>
                <Text type="secondary">days</Text>
              </Space>
            </SettingRow>

            <SettingRow
              title="Ask again before signing out a report"
              description={
                stepUpMinutes === 0
                  ? "Never asks \u2014 the default. Signing out a report, amending an approved result and changing these settings all go straight through."
                  : "Asks for a code or password before signing out a report, amending an approved " +
                    `result, or changing these settings, then stays quiet for ${stepUpMinutes} minutes. ` +
                    "Counted per session, not per case." +
                    (stepUpMinutes < 15
                      ? " At this setting a pathologist is interrupted every case or two while signing out \u2014 30 asks about once per sitting."
                      : "")
              }
              icon={<LockOutlined style={{ color: "#faad14" }} />}
            >
              <Space>
                <Form.Item name="mfa_step_up_minutes" noStyle>
                  <InputNumber min={0} max={480} disabled={!mfaEnabled} style={{ width: 100 }} />
                </Form.Item>
                <Text type="secondary">minutes</Text>
              </Space>
            </SettingRow>

            <SettingRow
              title="Grace period before enrolment is enforced"
              description="Recorded but not yet enforced \u2014 enforcing it needs a record of when the requirement started."
              icon={<ClockCircleOutlined style={{ color: "#faad14" }} />}
            >
              <Space>
                <Form.Item name="mfa_grace_period_days" noStyle>
                  <InputNumber min={0} max={90} disabled={!mfaEnabled} style={{ width: 100 }} />
                </Form.Item>
                <Text type="secondary">days</Text>
              </Space>
            </SettingRow>
          </div>
        </div>
      </div>

      <div style={{
        position: "sticky", bottom: 0, marginTop: 32,
        marginLeft: -48, marginRight: -48, padding: "12px 48px",
        background: "rgba(255,255,255,0.95)", borderTop: "1px solid #f0f0f0",
        backdropFilter: "blur(4px)", display: "flex", justifyContent: "flex-end",
      }}>
        <Button type="primary" icon={<SaveOutlined />} size="large" loading={loading} onClick={handleSave}>
          Save Settings
        </Button>
      </div>

      <StepUpModal
        open={stepUpOpen}
        action="change security settings"
        onCancel={() => setStepUpOpen(false)}
        onVerified={handleSave}
      />
    </Form>
  );
};

export default SecurityTab;
