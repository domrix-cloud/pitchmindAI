-- PitchMind AI: Supabase schema (MVP skeleton)
-- Apply in the Supabase SQL editor. RLS is enabled on every table.

create extension if not exists "pgcrypto";

-- Roles are stored per user in profiles (linked to auth.users).
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  role text not null check (role in ('organizer', 'juror')),
  display_name text,
  created_at timestamptz not null default now()
);

create table if not exists public.hackathons (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  owner_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now()
);

create table if not exists public.hackathon_jurors (
  hackathon_id uuid not null references public.hackathons(id) on delete cascade,
  juror_id uuid not null references auth.users(id) on delete cascade,
  primary key (hackathon_id, juror_id)
);

create table if not exists public.rubrics (
  id uuid primary key default gen_random_uuid(),
  hackathon_id uuid not null references public.hackathons(id) on delete cascade,
  name text not null,
  weight numeric not null default 1 check (weight > 0),
  max_score int not null default 5 check (max_score > 0),
  created_at timestamptz not null default now()
);

create table if not exists public.pitches (
  id uuid primary key default gen_random_uuid(),
  hackathon_id uuid not null references public.hackathons(id) on delete cascade,
  team_name text not null,
  title text not null,
  audio_path text,
  transcript text,
  summary jsonb,
  created_at timestamptz not null default now(),
  deleted_at timestamptz
);

create table if not exists public.evaluations (
  id uuid primary key default gen_random_uuid(),
  pitch_id uuid not null references public.pitches(id) on delete cascade,
  juror_id uuid not null references auth.users(id) on delete cascade,
  rubric_id uuid not null references public.rubrics(id) on delete cascade,
  score int not null check (score >= 0),
  created_at timestamptz not null default now(),
  unique (pitch_id, juror_id, rubric_id)
);

create table if not exists public.feedback (
  id uuid primary key default gen_random_uuid(),
  pitch_id uuid not null references public.pitches(id) on delete cascade,
  juror_id uuid not null references auth.users(id) on delete cascade,
  comment text not null,
  created_at timestamptz not null default now()
);

-- Helper: is the current user the organizer of the hackathon?
create or replace function public.is_hackathon_owner(h_id uuid)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.hackathons h where h.id = h_id and h.owner_id = auth.uid());
$$;

-- Helper: is the current user a juror assigned to the hackathon?
create or replace function public.is_hackathon_juror(h_id uuid)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.hackathon_jurors j where j.hackathon_id = h_id and j.juror_id = auth.uid());
$$;

alter table public.profiles enable row level security;
alter table public.hackathons enable row level security;
alter table public.hackathon_jurors enable row level security;
alter table public.rubrics enable row level security;
alter table public.pitches enable row level security;
alter table public.evaluations enable row level security;
alter table public.feedback enable row level security;

-- profiles: each user reads and updates only their own profile
create policy profiles_self_select on public.profiles for select using (id = auth.uid());
create policy profiles_self_update on public.profiles for update using (id = auth.uid());

-- hackathons: organizer manages; assigned jurors can read
create policy hackathons_owner_all on public.hackathons for all
  using (owner_id = auth.uid()) with check (owner_id = auth.uid());
create policy hackathons_juror_select on public.hackathons for select
  using (public.is_hackathon_juror(id));

-- hackathon_jurors: organizer manages; juror sees own assignments
create policy jurors_owner_all on public.hackathon_jurors for all
  using (public.is_hackathon_owner(hackathon_id)) with check (public.is_hackathon_owner(hackathon_id));
create policy jurors_self_select on public.hackathon_jurors for select
  using (juror_id = auth.uid());

-- rubrics: organizer manages; jurors read
create policy rubrics_owner_all on public.rubrics for all
  using (public.is_hackathon_owner(hackathon_id)) with check (public.is_hackathon_owner(hackathon_id));
create policy rubrics_juror_select on public.rubrics for select
  using (public.is_hackathon_juror(hackathon_id));

-- pitches: organizer manages; jurors read non-deleted pitches
create policy pitches_owner_all on public.pitches for all
  using (public.is_hackathon_owner(hackathon_id)) with check (public.is_hackathon_owner(hackathon_id));
create policy pitches_juror_select on public.pitches for select
  using (public.is_hackathon_juror(hackathon_id) and deleted_at is null);

-- evaluations: a juror reads and writes only their own notes.
-- The organizer cannot read individual juror notes (per specification).
create policy evaluations_juror_all on public.evaluations for all
  using (juror_id = auth.uid() and public.is_hackathon_juror((select p.hackathon_id from public.pitches p where p.id = pitch_id)))
  with check (juror_id = auth.uid() and public.is_hackathon_juror((select p.hackathon_id from public.pitches p where p.id = pitch_id)));

-- feedback: same rule as evaluations
create policy feedback_juror_all on public.feedback for all
  using (juror_id = auth.uid() and public.is_hackathon_juror((select p.hackathon_id from public.pitches p where p.id = pitch_id)))
  with check (juror_id = auth.uid() and public.is_hackathon_juror((select p.hackathon_id from public.pitches p where p.id = pitch_id)));
