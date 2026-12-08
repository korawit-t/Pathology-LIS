import React, { useState } from "react";
import {
  Image,
  Empty,
  Button,
  Space,
  Typography,
  Popconfirm,
  Spin,
  message,
  Switch,
} from "antd";
import {
  CameraOutlined,
  DeleteOutlined,
  EditOutlined,
} from "@ant-design/icons";
import { MicroscopicImage } from "../../../../types/image";
import MicroscopicImageService from "../../../../services/microscopicImageService";
import logger from "../../../../utils/logger";
import { getErrorDetail } from "../../../../utils/errorHandler";
import { useSecureSrc } from "../../../../components/SecureImage";

const { Text } = Typography;

interface ImageItemProps {
  img: MicroscopicImage;
  isLocked: boolean;
  deletingId: number | null;
  onEdit?: (img: MicroscopicImage) => void;
  onDelete: (id: number) => void;
  onRefresh?: () => void;
  ensureImageEditable?: () => Promise<boolean>;
}

const MicroscopicImageItem: React.FC<ImageItemProps> = ({
  img, isLocked, deletingId, onEdit, onDelete, onRefresh, ensureImageEditable,
}) => {
  const blobSrc = useSecureSrc(MicroscopicImageService.getSecureImageUrl(img.image_url));

  return (
    <div style={{ position: "relative" }}>
      <Image
        width="100%"
        height={90}
        style={{ objectFit: "cover", borderRadius: "4px", border: "1px solid #f0f0f0" }}
        src={blobSrc}
        fallback="/placeholder-image.png"
        preview={blobSrc ? { src: blobSrc } : false}
      />
      <div
        style={{ marginTop: 4, textAlign: "left", cursor: !isLocked ? "pointer" : "default" }}
        onClick={() => !isLocked && onEdit && onEdit(img)}
      >
        <Space size={4}>
          {!isLocked && <EditOutlined style={{ fontSize: "10px", color: "#1890ff" }} />}
          <Text
            style={{ fontSize: "11px", display: "block" }}
            ellipsis={{ tooltip: img.description || `${img.magnification} ${img.stain}` }}
          >
            {img.description || `${img.magnification} ${img.stain}`}
          </Text>
        </Space>
      </div>
      {!isLocked && (
        <div style={{ marginTop: 4, textAlign: "left" }} onClick={(e) => e.stopPropagation()}>
          <Switch
            size="small"
            checkedChildren="Show"
            unCheckedChildren="Hide"
            checked={img.show_in_report !== false}
            onChange={async (checked) => {
              try {
                if (ensureImageEditable && !(await ensureImageEditable())) return;
                await MicroscopicImageService.updateImage(img.id, { show_in_report: checked });
                if (onRefresh) onRefresh();
              } catch (error) {
                message.error(getErrorDetail(error) ?? "Save failed");
              }
            }}
          />
        </div>
      )}
      {!isLocked && (
        <Popconfirm title="Delete image?" onConfirm={() => onDelete(img.id)}>
          <Button
            type="primary" danger shape="circle" size="small"
            icon={deletingId === img.id ? <Spin size="small" /> : <DeleteOutlined />}
            style={{ position: "absolute", top: -8, right: -8, width: "22px", height: "22px", fontSize: "10px", zIndex: 10 }}
          />
        </Popconfirm>
      )}
    </div>
  );
};

interface MicroscopicImageGalleryProps {
  specimenId: number;
  images?: MicroscopicImage[];
  isLocked: boolean;
  onRefresh?: () => void;
  onOpenCapture?: () => void;
  onEditImage?: (image: MicroscopicImage) => void;
  /** Runs before any image change; false means don't make it (already explained). */
  ensureImageEditable?: () => Promise<boolean>;
}

const MicroscopicImageGallery: React.FC<MicroscopicImageGalleryProps> = ({
  specimenId,
  images = [],
  isLocked,
  onRefresh,
  onOpenCapture,
  onEditImage,
  ensureImageEditable,
}) => {
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [updatingId, setUpdatingId] = useState<number | null>(null);

  const handleUpdateCaption = async (id: number, newCaption: string) => {
    setUpdatingId(id);
    try {
      await MicroscopicImageService.updateImage(id, {
        description: newCaption,
      });
      message.success("Caption updated successfully");
      if (onRefresh) onRefresh();
    } catch (error) {
      message.error("Save failed");
    } finally {
      setUpdatingId(null);
    }
  };

  const handleDelete = async (id: number) => {
    setDeletingId(id);
    try {
      if (ensureImageEditable && !(await ensureImageEditable())) return;
      await MicroscopicImageService.deleteImage(id);
      if (onRefresh) onRefresh();
    } catch (error) {
      // Was log-only, so a refused delete (423 on a locked case) left the
      // image in place without a word.
      message.error(getErrorDetail(error) ?? "Delete failed");
      logger.error("Delete failed", error);
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div style={{ padding: "8px 0" }}>
      <div
        style={{
          marginBottom: 16,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <Text type="secondary">{images.length} Image(s) available</Text>
        {!isLocked && (
          <Button
            type="primary"
            ghost
            size="small"
            icon={<CameraOutlined />}
            onClick={onOpenCapture}
          >
            Capture / Upload
          </Button>
        )}
      </div>

      {images.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="No microscopic images"
          style={{ margin: "20px 0" }}
        />
      ) : (
        <Image.PreviewGroup>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(120px, 1fr))",
              gap: "16px",
            }}
          >
            {images.map((img) => (
              <MicroscopicImageItem
                key={img.id}
                img={img}
                isLocked={isLocked}
                deletingId={deletingId}
                onEdit={onEditImage}
                onDelete={handleDelete}
                onRefresh={onRefresh}
                ensureImageEditable={ensureImageEditable}
              />
            ))}
          </div>
        </Image.PreviewGroup>
      )}
    </div>
  );
};

export default MicroscopicImageGallery;
