import React, { useEffect, useState } from "react";
import { Alert, Typography } from "antd";
import VersionService from "../../services/versionService";

const { Text } = Typography;

interface Props {
  // The status endpoint is admin only; nobody else asks for it.
  isAdmin: boolean;
}

/**
 * Banner for admins when the server was updated but `alembic upgrade head`
 * wasn't run: pages that need the missing columns fail with error 500, one
 * button at a time, and nothing on them says why.
 */
const PendingMigrationsAlert: React.FC<Props> = ({ isAdmin }) => {
  const [pending, setPending] = useState<string[]>([]);

  useEffect(() => {
    if (!isAdmin) return;
    let cancelled = false;
    VersionService.getDatabaseStatus()
      .then((s) => {
        if (!cancelled) setPending(s.pending_migrations);
      })
      // An older backend without the endpoint, or no network: stay quiet.
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isAdmin]);

  if (!isAdmin || pending.length === 0) return null;

  return (
    <Alert
      banner
      type="error"
      title={`ฐานข้อมูลยังไม่ได้อัปเดต ขาด migration ${pending.length} รายการ บางหน้าจะขึ้น error 500`}
      description={
        <>
          <div>
            รัน <Text code>alembic upgrade head</Text> ในโฟลเดอร์ backend แล้วโหลดหน้านี้ใหม่
          </div>
          {pending.map((migration) => (
            <div key={migration}>
              <Text type="secondary">{migration}</Text>
            </div>
          ))}
        </>
      }
    />
  );
};

export default PendingMigrationsAlert;
