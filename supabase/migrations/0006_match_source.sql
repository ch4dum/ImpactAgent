-- 0006: where a demo came from (upload / Valve matchmaking / FACEIT)
--
-- The Matches list draws a source icon per row (sitemap §3.3), and the only evidence is the demo
-- header's server name (pipeline/source.py). `finish_job` has an explicit column list and is not
-- redefined here: the worker stamps the value with one small function right after ingesting, so an
-- older client simply leaves the default `upload`.
alter table matches add column if not exists source text not null default 'upload';

alter table matches drop constraint if exists matches_source_check;
alter table matches add constraint matches_source_check
    check (source in ('upload', 'mm', 'faceit'));

create or replace function register_match_source(p_dem_sha256 text, p_source text)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
    if p_source not in ('upload', 'mm', 'faceit') then
        raise exception 'unknown match source: %', p_source;
    end if;
    update matches set source = p_source where dem_sha256 = p_dem_sha256;
end
$$;

revoke execute on function register_match_source(text, text) from public, anon, authenticated;
grant execute on function register_match_source(text, text) to worker_role;
