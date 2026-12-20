-- Manual equivalent of Alembic revision 9c41e7b05da2
-- "add failed_channel_names to critical_notification_logs"
--
-- Apply only if patching a production database directly instead of running
-- `alembic upgrade head`. Afterwards run:
--     alembic stamp 9c41e7b05da2
-- otherwise the next auto-upgrade (Railway deploy / start.ps1) re-runs this
-- revision and crashes on the duplicate column.

ALTER TABLE critical_notification_logs ADD COLUMN IF NOT EXISTS failed_channel_names JSON;
