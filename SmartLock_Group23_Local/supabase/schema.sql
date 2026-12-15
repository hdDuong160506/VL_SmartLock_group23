-- Smart Lock Group 23 — Supabase Database + private Storage
-- Apply once in Supabase SQL Editor. No personal details or API keys are required.
-- This file is safe for repeated execution against the same tables (CREATE IF NOT EXISTS).

create table if not exists public.rfid_cards (
  uid text primary key check (uid ~ '^([0-9A-F]{8}|[0-9A-F]{14}|[0-9A-F]{20})$'),
  label text not null default '' check (char_length(label) <= 80),
  enabled boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists public.access_logs (
  id bigint generated always as identity primary key,
  event_key text not null unique check (char_length(event_key) <= 140),
  received_at timestamptz not null default now(),
  device_id text not null check (char_length(device_id) <= 64),
  event_type text not null check (char_length(event_type) <= 60),
  severity text not null default 'info' check (severity in ('info','warning','critical')),
  source text not null default '' check (char_length(source) <= 64),
  detail text not null default '' check (char_length(detail) <= 250),
  uid text,
  person_id text,
  door_state text,
  lock_state text,
  event_uptime_sec bigint,
  buffered boolean not null default false,
  image_path text
);

create index if not exists idx_sl23_access_logs_time on public.access_logs (received_at desc);
create index if not exists idx_sl23_access_logs_device on public.access_logs (device_id, received_at desc);
create index if not exists idx_sl23_access_logs_event on public.access_logs (event_type, received_at desc);

alter table public.rfid_cards enable row level security;
alter table public.access_logs enable row level security;
-- Deny client roles. No anon/authenticated policies are installed by this script.
revoke all on table public.rfid_cards, public.access_logs from anon, authenticated;
revoke all on sequence public.access_logs_id_seq from anon, authenticated;

-- Storage is optional. This bucket is PRIVATE, with JPG-only uploads up to 1.5 MB.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('smartlock-events','smartlock-events',false,1572864,array['image/jpeg'])
on conflict (id) do update set public=false,file_size_limit=1572864,allowed_mime_types=array['image/jpeg'];

-- Example: authorize your own card in SQL Editor after reading its UID from the Serial log.
-- INSERT INTO public.rfid_cards (uid, label, enabled)
-- VALUES ('A1B2C3D4', 'Thẻ của nhóm demo', true)
-- ON CONFLICT (uid) DO UPDATE SET label=excluded.label,enabled=excluded.enabled;
