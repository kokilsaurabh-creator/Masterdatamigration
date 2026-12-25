-- Rollback for 001_revamp.sql. Restores the old field_mappings key so the
-- Streamlit app can save again. Where a shared structure was copied per
-- master, the Customer copy is kept (it is what the old app last saw for
-- most shared views; review if Vendor/Material edits were made after cutover).
begin;

delete from field_mappings f
using field_mappings g
where f.master_type is not null and g.master_type is not null
  and f.project_name = g.project_name and f.sap_structure = g.sap_structure and f.field_name = g.field_name
  and f.master_type <> g.master_type
  and f.master_type <> 'Customer Master';

alter table field_mappings drop constraint if exists field_mappings_project_master_struct_field_key;
drop index if exists field_mappings_project_master_idx;
alter table field_mappings drop column if exists master_type;
alter table field_mappings add constraint field_mappings_project_name_sap_structure_field_name_key
  unique (project_name, sap_structure, field_name);

drop function if exists replace_project_rules(text, text, jsonb, text);
drop function if exists add_generation_run(jsonb);
-- app_users.failed_attempts, project_fixed_rules.id, audit_log, rule_snapshots and
-- generation_runs are left in
-- place: they are harmless to the old app and keep the audit history.
commit;
