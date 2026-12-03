-- PitchMind AI: organizer aggregates. Run after schema.sql.
-- Organizers cannot read individual juror notes (RLS), so aggregated scores are
-- exposed through this function. It returns only counts and averages, and only
-- to the owner of the hackathon.

create or replace function public.pitch_score_summary(h_id uuid)
returns table (pitch_id uuid, evaluator_count bigint, avg_score numeric)
language sql stable security definer set search_path = public as $$
  select e.pitch_id,
         count(distinct e.juror_id) as evaluator_count,
         round(avg(e.score)::numeric, 2) as avg_score
  from public.evaluations e
  join public.pitches p on p.id = e.pitch_id
  where p.hackathon_id = h_id
    and public.is_hackathon_owner(h_id)
  group by e.pitch_id;
$$;

grant execute on function public.pitch_score_summary(uuid) to authenticated;
