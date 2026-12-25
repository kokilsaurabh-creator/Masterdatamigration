-- 002_enable_rls.sql: lock the tables down to the server.
--
-- Run AFTER the new app is live and the old Streamlit app is retired.
-- With RLS on and no policies, the public "anon" key can no longer read or
-- write anything. The API uses the service-role key, which bypasses RLS.
begin;
alter table app_users                    enable row level security;
alter table migration_projects           enable row level security;
alter table user_permissions             enable row level security;
alter table field_mappings               enable row level security;
alter table project_fixed_rules          enable row level security;
alter table "PlantStorageLocationMapping" enable row level security;
alter table audit_log                    enable row level security;
alter table rule_snapshots               enable row level security;
alter table generation_runs              enable row level security;
commit;
