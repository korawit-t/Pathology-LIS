-- Manual equivalent of Alembic revision df36c9ff35f5
-- "freeze case fields on cyto reports"
--
-- Apply only if patching a production database directly instead of running
-- `alembic upgrade head`. Afterwards run:
--     alembic stamp df36c9ff35f5
-- otherwise the next auto-upgrade (Railway deploy / start.ps1) re-runs this
-- revision and crashes on the duplicate columns.
--
-- Run it before the new backend starts. Safe to run twice: a report that
-- already has its registered_at is left alone.

ALTER TABLE gyne_cyto_reports ADD COLUMN IF NOT EXISTS specimen_type VARCHAR;
ALTER TABLE gyne_cyto_reports ADD COLUMN IF NOT EXISTS collection_site VARCHAR;
ALTER TABLE gyne_cyto_reports ADD COLUMN IF NOT EXISTS collect_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE gyne_cyto_reports ADD COLUMN IF NOT EXISTS registered_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE nongyne_cyto_reports ADD COLUMN IF NOT EXISTS collect_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE nongyne_cyto_reports ADD COLUMN IF NOT EXISTS registered_at TIMESTAMP WITHOUT TIME ZONE;

UPDATE gyne_cyto_reports r
   SET specimen_type = c.specimen_type,
       collection_site = c.collection_site,
       collect_at = c.collect_at,
       registered_at = c.registered_at
  FROM gyne_cytology_cases c
 WHERE c.id = r.case_id AND r.registered_at IS NULL;

UPDATE nongyne_cyto_reports r
   SET collect_at = c.collect_at,
       registered_at = c.registered_at,
       department_name = COALESCE(NULLIF(r.department_name, ''), d.name)
  FROM nongyne_cytology_cases c
  LEFT JOIN departments d ON d.id = c.department_id
 WHERE c.id = r.case_id AND r.registered_at IS NULL;

UPDATE gyne_cyto_reports r
   SET signers_snapshot = s.signers
  FROM (SELECT g.report_id,
               json_agg(json_build_object(
                   'user_id', u.id,
                   'full_name', u.full_name,
                   'report_name', u.report_name,
                   'role', g.role,
                   'signed_at', to_char(g.signed_at, 'DD/MM/YYYY HH24:MI')
               ) ORDER BY g.id) AS signers
          FROM gyne_report_signers g
          JOIN users u ON u.id = g.user_id
         GROUP BY g.report_id) s
 WHERE s.report_id = r.id
   AND r.status = 'published'
   AND (r.signers_snapshot IS NULL OR r.signers_snapshot::text IN ('null', '[]'));
