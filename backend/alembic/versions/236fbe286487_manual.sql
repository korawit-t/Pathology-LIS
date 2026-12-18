-- Manual equivalent of Alembic revision 236fbe286487
-- "nongyne case is_block_released" (cell block release on Slide / Block Release)
--
-- Apply only if patching a production database directly instead of running
-- `alembic upgrade head`. Afterwards run:
--     alembic stamp 236fbe286487
-- otherwise the next auto-upgrade (Railway deploy / start.ps1) re-runs this
-- revision and crashes on the duplicate column.
--
-- No backfill: existing non-gyne cases start as "block not released".

ALTER TABLE nongyne_cytology_cases ADD COLUMN IF NOT EXISTS is_block_released BOOLEAN NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS ix_nongyne_cytology_cases_is_block_released ON nongyne_cytology_cases (is_block_released);
