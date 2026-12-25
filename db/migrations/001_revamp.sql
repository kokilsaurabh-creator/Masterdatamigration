-- =====================================================================
-- 001_revamp.sql: database changes for the React + API version.
--
-- Run ONCE in Supabase > SQL Editor, at cutover (when the new Vercel app
-- goes live). The old Streamlit app can't save mappings after this runs,
-- because the unique key on field_mappings changes.
--
-- Safe to run inside one transaction: if any statement fails, nothing changes.
-- Rollback: 001_revamp_rollback.sql
-- =====================================================================
begin;

-- ---------------------------------------------------------------------
-- 1. field_mappings: add master_type so masters stop overwriting each other
--
-- Five SAP structures are shared between masters in the old view map
-- (S_CUST_GEN, S_CUST_COMPANY, S_TAX_NUMBERS, S_WITHHOLDING_TAX_DATA: Customer
-- and Vendor; S_MLAN: Customer and Material). Today one saved row serves
-- both masters. Each such row is copied once per master, so every master
-- keeps exactly the mappings it sees today.
-- ---------------------------------------------------------------------
alter table field_mappings add column if not exists master_type text;

-- Drop the old unique key on (project_name, sap_structure, field_name), whatever it is named.
do $$
declare r record;
begin
  for r in
    select con.conname
    from pg_constraint con
    join pg_class rel on rel.oid = con.conrelid
    where rel.relname = 'field_mappings' and con.contype = 'u'
  loop
    execute format('alter table field_mappings drop constraint %I', r.conname);
  end loop;
  for r in
    select i.relname as idx
    from pg_index x
    join pg_class i on i.oid = x.indexrelid
    join pg_class t on t.oid = x.indrelid
    where t.relname = 'field_mappings' and x.indisunique and not x.indisprimary
  loop
    execute format('drop index if exists %I', r.idx);
  end loop;
end $$;

create temporary table _structure_master (sap_structure text, master_type text) on commit drop;
insert into _structure_master values
    ('S_ADDRESS_USAGES', 'Customer Master'),
    ('S_BANK_DATA', 'Customer Master'),
    ('S_BANK_DETAILS', 'Vendor Master'),
    ('S_CERTIFICATE_DETAILS', 'Customer Master'),
    ('S_COMPANY_TEXTS', 'Customer Master'),
    ('S_CONTACT_INTERNAT_ADDR_VERS', 'Customer Master'),
    ('S_CONTACT_PERSON', 'Customer Master'),
    ('S_CUST_ADDR', 'Customer Master'),
    ('S_CUST_COMPANY', 'Customer Master'),
    ('S_CUST_COMPANY', 'Vendor Master'),
    ('S_CUST_GEN', 'Customer Master'),
    ('S_CUST_GEN', 'Vendor Master'),
    ('S_CUST_SALES_DATA', 'Customer Master'),
    ('S_CUST_SALES_PARTNER', 'Customer Master'),
    ('S_CUST_TAX', 'Customer Master'),
    ('S_DEPARTMENTS', 'Customer Master'),
    ('S_GENERAL_TEXTS', 'Customer Master'),
    ('S_IDENTIFICATION_NUMBERS', 'Customer Master'),
    ('S_INDUSTRIES', 'Customer Master'),
    ('S_INTERNATIONAL_ADDRESS_VERSIONS', 'Customer Master'),
    ('S_MAKT', 'Material Master'),
    ('S_MARA', 'Material Master'),
    ('S_MARC', 'Material Master'),
    ('S_MARD', 'Material Master'),
    ('S_MARM', 'Material Master'),
    ('S_MATLWH', 'Material Master'),
    ('S_MATLWHST', 'Material Master'),
    ('S_MBEW', 'Material Master'),
    ('S_MBEW_CURR', 'Material Master'),
    ('S_MBEW_FUT', 'Material Master'),
    ('S_MEAN', 'Material Master'),
    ('S_MLAN', 'Customer Master'),
    ('S_MLAN', 'Material Master'),
    ('S_MPOP', 'Material Master'),
    ('S_MRP_AREA', 'Material Master'),
    ('S_MVKE', 'Material Master'),
    ('S_PAYMENT_CARD_DATA', 'Customer Master'),
    ('S_PRT', 'Material Master'),
    ('S_QMAT', 'Material Master'),
    ('S_RECEIVING_POINT', 'Customer Master'),
    ('S_SALES_ORGANIZATION_TEXTS', 'Customer Master'),
    ('S_TAN_AND_EXEMPTION_NUMBER', 'Customer Master'),
    ('S_TAX_NUMBERS', 'Customer Master'),
    ('S_TAX_NUMBERS', 'Vendor Master'),
    ('S_UNLOADING_POINT', 'Customer Master'),
    ('S_VEND_PARTNER', 'Vendor Master'),
    ('S_VEND_PURCHASING', 'Vendor Master'),
    ('S_WITHHOLDING_TAX_DATA', 'Customer Master'),
    ('S_WITHHOLDING_TAX_DATA', 'Vendor Master');

-- Copy every existing row once per master that uses its structure.
do $$
declare cols text;
begin
  select string_agg(quote_ident(column_name), ', ' order by ordinal_position) into cols
  from information_schema.columns
  where table_schema = 'public' and table_name = 'field_mappings'
    and column_name not in ('id', 'master_type')
    and is_generated = 'NEVER' and is_identity = 'NO'
    and coalesce(column_default, '') not like 'nextval(%'
    and coalesce(column_default, '') not like 'gen_random_uuid()%';

  execute format(
    'insert into field_mappings (%1$s, master_type)
     select %2$s, s.master_type
     from field_mappings f
     join _structure_master s on s.sap_structure = f.sap_structure
     where f.master_type is null',
    cols, (select string_agg('f.' || c, ', ') from unnest(string_to_array(cols, ', ')) c));
end $$;

-- Remove the originals that were copied (rows for unknown structures are kept, untouched).
delete from field_mappings
where master_type is null
  and sap_structure in (select sap_structure from _structure_master);

alter table field_mappings
  add constraint field_mappings_project_master_struct_field_key
  unique (project_name, master_type, sap_structure, field_name);

create index if not exists field_mappings_project_master_idx on field_mappings (project_name, master_type);

-- ---------------------------------------------------------------------
-- 2. app_users: lockout counter; usernames unique
-- ---------------------------------------------------------------------
alter table app_users add column if not exists failed_attempts integer not null default 0;
create unique index if not exists app_users_username_key on app_users (username);

-- ---------------------------------------------------------------------
-- 3. project_fixed_rules: stable order + atomic replace
-- Rules are matched first-match-wins, so their order matters. An identity
-- column keeps the upload order.
-- ---------------------------------------------------------------------
do $$
begin
  if not exists (select 1 from information_schema.columns
                 where table_schema = 'public' and table_name = 'project_fixed_rules' and column_name = 'id') then
    alter table project_fixed_rules add column id bigint generated by default as identity;
  end if;
end $$;

create index if not exists project_fixed_rules_project_master_idx on project_fixed_rules (project_name, master_type);

-- Previous rule sets (last 10 per project/master) so a wrong upload can be undone.
create table if not exists rule_snapshots (
  id           bigint generated by default as identity primary key,
  at           timestamptz not null default now(),
  username     text,
  project_name text not null,
  master_type  text not null,
  row_count    integer not null,
  rules        jsonb not null
);
create index if not exists rule_snapshots_project_master_idx on rule_snapshots (project_name, master_type, id desc);

-- Replaces all rules of one project/master in a single transaction,
-- keeping the previous set as a snapshot.
drop function if exists replace_project_rules(text, text, jsonb);
create or replace function replace_project_rules(p_project text, p_master text, p_rules jsonb, p_username text default null)
returns integer
language plpgsql
as $$
declare n integer;
begin
  insert into rule_snapshots (username, project_name, master_type, row_count, rules)
  select p_username, p_project, p_master, count(*), jsonb_agg(rule_data order by id)
  from project_fixed_rules
  where project_name = p_project and master_type = p_master
  having count(*) > 0;

  delete from rule_snapshots
  where project_name = p_project and master_type = p_master
    and id not in (select id from rule_snapshots
                   where project_name = p_project and master_type = p_master
                   order by id desc limit 10);

  delete from project_fixed_rules where project_name = p_project and master_type = p_master;
  insert into project_fixed_rules (project_name, master_type, rule_data)
  select p_project, p_master, r.value
  from jsonb_array_elements(coalesce(p_rules, '[]'::jsonb)) with ordinality as r(value, ord)
  order by r.ord;
  get diagnostics n = row_count;
  return n;
end $$;

-- ---------------------------------------------------------------------
-- 3b. generation_runs: history of generated payloads (last 20 per project/master)
-- The XML is stored gzip-compressed and base64-encoded.
-- ---------------------------------------------------------------------
create table if not exists generation_runs (
  id             bigint generated by default as identity primary key,
  at             timestamptz not null default now(),
  username       text,
  project_name   text not null,
  master_type    text not null,
  filename       text not null,
  source_file    text,
  source_records integer not null default 0,
  total_rows     integer not null default 0,
  warnings       integer not null default 0,
  report         jsonb not null default '{}'::jsonb,
  xml_gz         text not null
);
create index if not exists generation_runs_project_master_idx on generation_runs (project_name, master_type, id desc);

create or replace function add_generation_run(p_run jsonb)
returns bigint
language plpgsql
as $$
declare new_id bigint;
begin
  insert into generation_runs (username, project_name, master_type, filename, source_file,
                               source_records, total_rows, warnings, report, xml_gz)
  values (p_run->>'username', p_run->>'project_name', p_run->>'master_type', p_run->>'filename',
          p_run->>'source_file', coalesce((p_run->>'source_records')::int, 0),
          coalesce((p_run->>'total_rows')::int, 0), coalesce((p_run->>'warnings')::int, 0),
          coalesce(p_run->'report', '{}'::jsonb), p_run->>'xml_gz')
  returning id into new_id;

  delete from generation_runs
  where project_name = p_run->>'project_name' and master_type = p_run->>'master_type'
    and id not in (select id from generation_runs
                   where project_name = p_run->>'project_name' and master_type = p_run->>'master_type'
                   order by id desc limit 20);
  return new_id;
end $$;

-- ---------------------------------------------------------------------
-- 4. audit_log: who changed what, when
-- ---------------------------------------------------------------------
create table if not exists audit_log (
  id           bigint generated by default as identity primary key,
  at           timestamptz not null default now(),
  username     text,
  action       text not null,
  project_name text,
  master_type  text,
  details      jsonb not null default '{}'::jsonb
);
create index if not exists audit_log_at_idx on audit_log (at desc);

commit;
