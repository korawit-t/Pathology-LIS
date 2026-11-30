import React from "react";
import { Tag, Typography } from "antd";

const { Text } = Typography;

export const AccessionNoText: React.FC<{ text?: string | null }> = ({ text }) => (
  <Text strong style={{ color: "#1890ff" }}>{text}</Text>
);

/** Stands in for the block on a non-gyne slide, which has none. */
export const NongyneTag: React.FC = () => <Tag color="magenta">Non-gyne</Tag>;

/** The block, or the Non-gyne tag for a non-gyne slide (caseType "nongyne"). */
export const BlockTag: React.FC<{ text?: string | null; caseType?: string | null }> = ({ text, caseType }) =>
  caseType === "nongyne" ? <NongyneTag /> : <Tag color="cyan">{text || "-"}</Tag>;

export const StainTag: React.FC<{ text?: string | null; fallback?: string }> = ({
  text,
  fallback = "Unknown",
}) => (
  <Tag color="purple">{text || fallback}</Tag>
);
