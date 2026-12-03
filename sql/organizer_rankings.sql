-- PitchMind AI: organizer ranking, hackathon details and team/criteria support.
-- Apply after schema.sql and sql/organizer_aggregates.sql in the Supabase SQL editor.

-- Hackathon details used by the organizer form.
alter table public.hackathons
  add column if not exists event_date date,
  add column if not exists description text;

-- Per-criterion averages for the organizer ranking.
-- Only the owner of the hackathon receives aggregates; individual juror notes stay private.
create or replace function public.pitch_criterion_summary(h_id uuid)
returns table (pitch_id uuid, rubric_id uuid, avg_score numeric, evaluator_count int)
language sql stable security definer set search_path = public as $$
  select e.pitch_id, e.rubric_id, avg(e.score)::numeric, count(distinct e.juror_id)::int
  from public.evaluations e
  join public.pitches p on p.id = e.pitch_id
  where p.hackathon_id = h_id and public.is_hackathon_owner(h_id)
  group by e.pitch_id, e.rubric_id;
$$;

-- Final ranking validation (one row per hackathon, snapshot kept for audit).
create table if not exists public.ranking_validations (
  hackathon_id uuid primary key references public.hackathons(id) on delete cascade,
  validated_by uuid not null references auth.users(id) on delete cascade,
  validated_at timestamptz not null default now(),
  snapshot jsonb not null default '[]'::jsonb
);

alter table public.ranking_validations enable row level security;

create policy ranking_validations_owner_all on public.ranking_validations for all
  using (public.is_hackathon_owner(hackathon_id)) with check (public.is_hackathon_owner(hackathon_id));
