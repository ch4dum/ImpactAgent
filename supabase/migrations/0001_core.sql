-- 0001_core.sql — Phase 3 schema (docs/design/backend.md §2, §5).
--
-- Postgres keeps the summary tables the web pages query and the job/account state; the event
-- tables live in Parquet on R2 (backend.md §2.2). RLS is on for every table and no policy is
-- granted to `anon` / `authenticated`: the frontend never talks to Supabase directly in the MVP.
-- The API connects with a login role that is a member of `api_role` and issues SET ROLE;
-- the worker does the same with `worker_role`, whose only job/table rights are the functions
-- below (backend.md §2.3).

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------- enums
create type job_status as enum (
    'awaiting_upload', 'queued', 'running', 'retry_wait',
    'done', 'duplicate', 'failed', 'canceled', 'expired'
);
create type job_kind as enum ('ingest', 'recompute', 'redact');
create type job_fault as enum ('input', 'infra', 'ours');
create type artifact_layer as enum ('events', 'snapshot', 'derived', 'replay');
create type upload_status as enum (
    'awaiting_upload', 'processing', 'done', 'failed', 'canceled', 'expired'
);

-- ---------------------------------------------------------------- tables (backend.md §2)
create table profiles (
    user_id      uuid primary key references auth.users (id) on delete cascade,
    steam_id     text unique not null check (steam_id ~ '^\d{17}$'),
    persona_name text,
    avatar_url   text,
    is_admin     bool not null default false,
    created_at   timestamptz not null default now(),
    last_login_at timestamptz
);

create table pipeline_versions (
    version          text primary key,
    parse_version    text not null,
    metrics_version  text not null,
    wp_model         text,
    credit_version   text,
    impact_spec      text,
    git_sha          text,
    components       jsonb not null default '{}'::jsonb,
    is_current       bool not null default false,
    created_at       timestamptz not null default now()
);
create unique index pipeline_versions_current on pipeline_versions (is_current) where is_current;

create table matches (
    match_id         uuid primary key default gen_random_uuid(),  -- unlisted link, uuid v4
    dem_sha256       text unique not null,
    fingerprint      text,
    map              text,
    tickrate         int,
    rounds_played    int,
    score_a          int,
    score_b          int,
    winner           text check (winner in ('a', 'b', 'draw')),
    client_build     int,
    played_at        timestamptz,
    pipeline_version text references pipeline_versions (version),
    created_at       timestamptz not null default now()
);
create index matches_fingerprint on matches (fingerprint);
create index matches_map on matches (map);

create table match_players (
    match_id      uuid not null references matches (match_id) on delete cascade,
    steam_id      text not null,
    name          text,
    team          text check (team in ('a', 'b')),
    played_at     timestamptz,
    map           text,
    rounds_played int,
    kills         int,
    deaths        int,
    assists       int,
    adr           real,
    kast_pct      real,
    hs_pct        real,
    impact        real,
    metrics       jsonb not null,
    redacted      bool not null default false,
    primary key (match_id, steam_id)
);
create index match_players_steam on match_players (steam_id, played_at desc);
-- played_at is always set (upload time when the demo has no date, §13); the keyset cursor in
-- /players/{steam_id}/matches relies on it (review R115).
alter table match_players alter column played_at set not null;

create table rounds (
    match_id        uuid not null references matches (match_id) on delete cascade,
    round_no        int not null,
    winner_side     text check (winner_side in ('CT', 'T')),
    win_reason      text,
    ct_team         text check (ct_team in ('a', 'b')),
    plant_site      text,
    ct_equip_value  int,
    t_equip_value   int,
    ct_buy_type     text,
    t_buy_type      text,
    primary key (match_id, round_no)
);

create table player_rounds (
    match_id      uuid not null references matches (match_id) on delete cascade,
    round_no      int not null,
    steam_id      text not null,
    side          text check (side in ('CT', 'T')),
    kills         int,
    deaths        int,
    assists       int,
    damage        real,
    survived      bool,
    was_traded    bool,
    kast          bool,
    equip_value   int,
    rating        real,
    primary key (match_id, round_no, steam_id)
);

create table user_matches (
    user_id    uuid not null references profiles (user_id) on delete cascade,
    match_id   uuid not null references matches (match_id) on delete cascade,
    relation   text not null default 'uploader',
    created_at timestamptz not null default now(),
    primary key (user_id, match_id)
);
create index user_matches_user on user_matches (user_id, created_at desc);

create table upload_requests (
    request_id      uuid primary key default gen_random_uuid(),
    user_id         uuid not null references profiles (user_id) on delete cascade,
    job_id          uuid,
    match_id        uuid references matches (match_id) on delete set null,
    filename        text not null,
    ext             text not null,
    declared_size   bigint,
    declared_sha256 text,
    status          upload_status not null default 'awaiting_upload',
    created_at      timestamptz not null default now(),
    finished_at     timestamptz
);
create index upload_requests_user on upload_requests (user_id, created_at desc);
create index upload_requests_job on upload_requests (job_id);

create table jobs (
    job_id          uuid primary key default gen_random_uuid(),
    kind            job_kind not null,
    status          job_status not null,
    stage           text,
    upload_key      text,
    ext             text,
    declared_size   bigint,
    declared_sha256 text,
    upload_sha256   text,
    dem_sha256      text,
    match_id        uuid references matches (match_id) on delete set null,
    target_version  text,
    attempts        int not null default 0,
    max_attempts    int not null default 3,
    run_after       timestamptz not null default now(),
    locked_by       text,
    locked_at       timestamptz,
    heartbeat_at    timestamptz,
    fault           job_fault,
    error_code      text,
    error_message   text,
    progress        jsonb,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now(),
    finished_at     timestamptz
);
create index jobs_ready on jobs (status, run_after) where status in ('queued', 'retry_wait');
create unique index jobs_one_active_ingest on jobs (declared_sha256)
    where kind = 'ingest' and status in ('awaiting_upload', 'queued', 'running', 'retry_wait');

alter table upload_requests
    add constraint upload_requests_job_fk foreign key (job_id) references jobs (job_id) on delete set null;

create table job_errors (
    id               bigserial primary key,
    job_id           uuid not null references jobs (job_id) on delete cascade,
    attempt          int,
    stage            text,
    worker_id        text,
    pipeline_version text,
    error_code       text,
    message          text,
    traceback        text,
    created_at       timestamptz not null default now()
);
create index job_errors_job on job_errors (job_id, created_at desc);

create table workers (
    worker_id     text primary key,
    hostname      text,
    version       text,
    started_at    timestamptz not null default now(),
    heartbeat_at  timestamptz not null default now(),
    status        text not null default 'idle',
    current_job_id uuid
);

create table match_artifacts (
    match_id   uuid not null references matches (match_id) on delete cascade,
    layer      artifact_layer not null,
    version    text not null,
    r2_prefix  text not null,
    bytes      bigint,
    files      jsonb,
    created_at timestamptz not null default now(),
    primary key (match_id, layer, version)
);

create table redactions (
    steam_id     text primary key,
    requested_by uuid references profiles (user_id) on delete set null,
    scope        text not null default 'profile',
    created_at   timestamptz not null default now(),
    applied_at   timestamptz
);

-- ---------------------------------------------------------------- roles (backend.md §2.3)
do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'api_role') then
        create role api_role nologin;
    end if;
    if not exists (select 1 from pg_roles where rolname = 'worker_role') then
        create role worker_role nologin;
    end if;
    -- The migration runs as the database owner; it may SET ROLE into both restricted roles
    -- (local `postgres`, and the user that runs `supabase db push`). Services log in with their
    -- own role that is a member of api_role / worker_role (docs/deploy/homelab.md).
    execute format('grant %I to %I', 'api_role', current_user);
    execute format('grant %I to %I', 'worker_role', current_user);
end
$$;

grant usage on schema public to api_role, worker_role;

-- api_role: DML on every table, no DDL. The API authenticates in code (backend.md §2.3).
grant select, insert, update, delete on
    profiles, matches, match_players, rounds, player_rounds, user_matches, upload_requests,
    jobs, job_errors, workers, pipeline_versions, match_artifacts, redactions
    to api_role;
grant usage, select on sequence job_errors_id_seq to api_role;

-- worker_role: jobs only through the functions below; owns its worker row, pipeline versions
-- and error log; the match summary tables are written inside finish_job (security definer).
grant select, insert, update on workers, pipeline_versions to worker_role;
grant select, insert on job_errors to worker_role;
grant usage, select on sequence job_errors_id_seq to worker_role;

-- ---------------------------------------------------------------- RLS (backend.md §2.3)
alter table profiles          enable row level security;
alter table matches           enable row level security;
alter table match_players     enable row level security;
alter table rounds            enable row level security;
alter table player_rounds     enable row level security;
alter table user_matches      enable row level security;
alter table upload_requests   enable row level security;
alter table jobs              enable row level security;
alter table job_errors        enable row level security;
alter table workers           enable row level security;
alter table pipeline_versions enable row level security;
alter table match_artifacts   enable row level security;
alter table redactions        enable row level security;

do $$
declare t text;
begin
    foreach t in array array['profiles', 'matches', 'match_players', 'rounds', 'player_rounds',
                             'user_matches', 'upload_requests', 'jobs', 'job_errors', 'workers',
                             'pipeline_versions', 'match_artifacts', 'redactions']
    loop
        execute format('create policy api_role_all on %I for all to api_role using (true) with check (true)', t);
    end loop;
end
$$;

create policy worker_role_own on workers for all to worker_role using (true) with check (true);
create policy worker_role_versions on pipeline_versions for all to worker_role using (true) with check (true);
create policy worker_role_errors on job_errors for all to worker_role using (true) with check (true);

-- ---------------------------------------------------------------- worker functions (§5.2)
create or replace function register_worker(
    p_worker_id text, p_hostname text, p_version text, p_status text default 'idle'
) returns void
language sql security definer set search_path = public
as $$
    insert into workers (worker_id, hostname, version, status, heartbeat_at)
    values (p_worker_id, p_hostname, p_version, p_status, now())
    on conflict (worker_id) do update
        set hostname = excluded.hostname, version = excluded.version,
            status = excluded.status, heartbeat_at = now();
$$;

create or replace function claim_job(p_worker_id text) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    j jobs;
begin
    update jobs
       set status = 'running', stage = 'downloading', locked_by = p_worker_id,
           locked_at = now(), heartbeat_at = now(), attempts = attempts + 1, updated_at = now()
     where job_id = (
         select job_id from jobs
          where status in ('queued', 'retry_wait') and run_after <= now()
          order by created_at
          for update skip locked
          limit 1)
    returning * into j;

    if j.job_id is not null then
        update workers set status = 'busy', current_job_id = j.job_id, heartbeat_at = now()
         where worker_id = p_worker_id;
    end if;
    return to_jsonb(j);
end
$$;

create or replace function heartbeat_job(
    p_job_id uuid, p_worker_id text, p_stage text default null, p_progress jsonb default null
) returns bool
language plpgsql security definer set search_path = public
as $$
declare
    v_owner int;
begin
    update jobs
       set heartbeat_at = now(),
           stage = coalesce(p_stage, stage),
           progress = coalesce(p_progress, progress),
           updated_at = now()
     where job_id = p_job_id and locked_by = p_worker_id and status = 'running';
    get diagnostics v_owner = row_count;
    update workers set heartbeat_at = now() where worker_id = p_worker_id;
    return v_owner > 0;
end
$$;

-- finish_job: one transaction that writes the match summary + links every requester of the job
-- (backend.md §5.3). `p_payload` is built by iaserver/core/db.py.
--   ingest done:      {"status":"done","match":{…},"players":[…],"rounds":[…],
--                      "player_rounds":[…],"artifacts":[…],"versions":{…},
--                      "upload_sha256":"…","dem_sha256":"…"}
--   ingest duplicate: {"status":"duplicate","dem_sha256":"…","upload_sha256":"…","versions":{…}}
--   recompute done:   {"targets":[{"match_id","version","versions","artifacts"}],"version":"…"}
--   redact done:      {"steam_ids":[…],"match_ids":[…]}
create or replace function finish_job(p_job_id uuid, p_worker_id text, p_payload jsonb)
returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    j jobs;
    v_status text := p_payload ->> 'status';
    v_match_id uuid;
    v_dem_sha text;
    v_versions jsonb := p_payload -> 'versions';
    r jsonb;
    v_mid jsonb;
    v_sid text;
begin
    select * into j from jobs where job_id = p_job_id for update;
    if j.job_id is null then
        raise exception 'job % not found', p_job_id;
    end if;
    if j.locked_by is distinct from p_worker_id or j.status <> 'running' then
        raise exception 'job % is not running under worker %', p_job_id, p_worker_id;
    end if;

    -- §5.1: an ingest job finishes as done or duplicate; recompute / redact only as done.
    if j.kind = 'ingest' then
        if v_status is null or v_status not in ('done', 'duplicate') then
            raise exception 'ingest job % cannot finish with status %', p_job_id, v_status;
        end if;
    else
        if v_status is not null and v_status <> 'done' then
            raise exception '% job % cannot finish with status %', j.kind, p_job_id, v_status;
        end if;
        v_status := 'done';
    end if;

    if v_versions is not null and v_versions ->> 'version' is not null then
        insert into pipeline_versions (version, parse_version, metrics_version, wp_model,
                                       credit_version, impact_spec, git_sha, components, is_current)
        values (v_versions ->> 'version', v_versions ->> 'parse_version',
                v_versions ->> 'metrics_version', v_versions ->> 'wp_model',
                v_versions ->> 'credit_version', v_versions ->> 'impact_spec',
                v_versions ->> 'git_sha', coalesce(v_versions -> 'components', v_versions), false)
        on conflict (version) do nothing;
    end if;

    if j.kind = 'ingest' then
        if v_status = 'duplicate' then
            v_dem_sha := p_payload ->> 'dem_sha256';
            select match_id into v_match_id from matches where dem_sha256 = v_dem_sha;
            if v_match_id is null then
                raise exception 'duplicate job % but no match for dem_sha256 %', p_job_id, v_dem_sha;
            end if;
        elsif v_status = 'done' then
            v_dem_sha := p_payload -> 'match' ->> 'dem_sha256';
            insert into matches (dem_sha256, fingerprint, map, tickrate, rounds_played, score_a,
                                 score_b, winner, client_build, played_at, pipeline_version, created_at)
            values (
                v_dem_sha, p_payload -> 'match' ->> 'fingerprint', p_payload -> 'match' ->> 'map',
                (p_payload -> 'match' ->> 'tickrate')::int,
                (p_payload -> 'match' ->> 'rounds_played')::int,
                (p_payload -> 'match' ->> 'score_a')::int,
                (p_payload -> 'match' ->> 'score_b')::int,
                p_payload -> 'match' ->> 'winner',
                (p_payload -> 'match' ->> 'client_build')::int,
                (p_payload -> 'match' ->> 'played_at')::timestamptz,
                p_payload -> 'match' ->> 'pipeline_version', now())
            on conflict (dem_sha256) do update set
                fingerprint = excluded.fingerprint, map = excluded.map,
                tickrate = excluded.tickrate, rounds_played = excluded.rounds_played,
                score_a = excluded.score_a, score_b = excluded.score_b,
                winner = excluded.winner, client_build = excluded.client_build,
                played_at = coalesce(matches.played_at, excluded.played_at),
                pipeline_version = excluded.pipeline_version
            returning match_id into v_match_id;

            -- Upserts, not delete + insert: re-ingesting a match must keep `redacted`.
            -- The per-steam-id advisory lock is the same one redact_current_user takes, so a
            -- redaction that lands during this transaction cannot slip through (R96).
            for v_sid in select e ->> 'steam_id'
                          from jsonb_array_elements(coalesce(p_payload -> 'players', '[]'::jsonb)) e
                         order by 1
            loop
                perform pg_advisory_xact_lock(hashtext(v_sid));
            end loop;
            for r in select * from jsonb_array_elements(coalesce(p_payload -> 'players', '[]'::jsonb))
            loop
                insert into match_players (match_id, steam_id, name, team, played_at, map,
                                           rounds_played, kills, deaths, assists, adr, kast_pct,
                                           hs_pct, impact, metrics, redacted)
                values (v_match_id, r ->> 'steam_id', r ->> 'name', r ->> 'team',
                        (r ->> 'played_at')::timestamptz, r ->> 'map',
                        (r ->> 'rounds_played')::int, (r ->> 'kills')::int,
                        (r ->> 'deaths')::int, (r ->> 'assists')::int,
                        (r ->> 'adr')::real, (r ->> 'kast_pct')::real,
                        (r ->> 'hs_pct')::real, (r ->> 'impact')::real,
                        r -> 'metrics',
                        -- a redaction requested before this ingest still hides the player (§9)
                        coalesce((r ->> 'redacted')::bool, false) or exists (
                            select 1 from redactions rd where rd.steam_id = r ->> 'steam_id'))
                on conflict (match_id, steam_id) do update set
                    name = excluded.name, team = excluded.team,
                    played_at = coalesce(match_players.played_at, excluded.played_at),
                    map = excluded.map, rounds_played = excluded.rounds_played,
                    kills = excluded.kills, deaths = excluded.deaths, assists = excluded.assists,
                    adr = excluded.adr, kast_pct = excluded.kast_pct, hs_pct = excluded.hs_pct,
                    impact = excluded.impact, metrics = excluded.metrics;
            end loop;

            for r in select * from jsonb_array_elements(coalesce(p_payload -> 'rounds', '[]'::jsonb))
            loop
                insert into rounds (match_id, round_no, winner_side, win_reason, ct_team, plant_site,
                                    ct_equip_value, t_equip_value, ct_buy_type, t_buy_type)
                values (v_match_id, (r ->> 'round_no')::int, r ->> 'winner_side', r ->> 'win_reason',
                        r ->> 'ct_team', r ->> 'plant_site', (r ->> 'ct_equip_value')::int,
                        (r ->> 't_equip_value')::int, r ->> 'ct_buy_type', r ->> 't_buy_type')
                on conflict (match_id, round_no) do update set
                    winner_side = excluded.winner_side, win_reason = excluded.win_reason,
                    ct_team = excluded.ct_team, plant_site = excluded.plant_site,
                    ct_equip_value = excluded.ct_equip_value,
                    t_equip_value = excluded.t_equip_value,
                    ct_buy_type = excluded.ct_buy_type, t_buy_type = excluded.t_buy_type;
            end loop;

            for r in select * from jsonb_array_elements(coalesce(p_payload -> 'player_rounds', '[]'::jsonb))
            loop
                insert into player_rounds (match_id, round_no, steam_id, side, kills, deaths, assists,
                                           damage, survived, was_traded, kast, equip_value, rating)
                values (v_match_id, (r ->> 'round_no')::int, r ->> 'steam_id', r ->> 'side',
                        (r ->> 'kills')::int, (r ->> 'deaths')::int, (r ->> 'assists')::int,
                        (r ->> 'damage')::real, (r ->> 'survived')::bool,
                        (r ->> 'was_traded')::bool, (r ->> 'kast')::bool,
                        (r ->> 'equip_value')::int, (r ->> 'rating')::real)
                on conflict (match_id, round_no, steam_id) do update set
                    side = excluded.side, kills = excluded.kills, deaths = excluded.deaths,
                    assists = excluded.assists, damage = excluded.damage,
                    survived = excluded.survived, was_traded = excluded.was_traded,
                    kast = excluded.kast, equip_value = excluded.equip_value,
                    rating = excluded.rating;
            end loop;

            for r in select * from jsonb_array_elements(coalesce(p_payload -> 'artifacts', '[]'::jsonb))
            loop
                insert into match_artifacts (match_id, layer, version, r2_prefix, bytes, files)
                values (v_match_id, (r ->> 'layer')::artifact_layer, r ->> 'version',
                        r ->> 'r2_prefix', (r ->> 'bytes')::bigint, r -> 'files')
                on conflict (match_id, layer, version) do update
                    set r2_prefix = excluded.r2_prefix, bytes = excluded.bytes,
                        files = excluded.files;
            end loop;
        else
            raise exception 'ingest job % finished with status %', p_job_id, v_status;
        end if;

        update upload_requests
           set status = 'done', match_id = v_match_id, finished_at = now()
         where job_id = p_job_id;

        insert into user_matches (user_id, match_id, relation)
        select distinct user_id, v_match_id, 'uploader' from upload_requests where job_id = p_job_id
        on conflict (user_id, match_id) do nothing;

        -- A redaction that landed between the worker's check and this transaction still needs a
        -- Parquet rewrite: queue a redact job for those ids (review R90/R95). Only a fresh
        -- ingest (`done`) may queue it; a duplicate upload already points at a redacted bundle.
        if v_status = 'done' then
            insert into jobs (kind, status, progress)
            select 'redact', 'queued', jsonb_build_object(
                       'steam_ids', jsonb_agg(distinct mp.steam_id),
                       'targets', jsonb_build_array(jsonb_build_object(
                           'match_id', v_match_id, 'dem_sha256', v_dem_sha,
                           'names', jsonb_object_agg(distinct mp.steam_id, mp.name))))
              from match_players mp
              join redactions rd on rd.steam_id = mp.steam_id
             where mp.match_id = v_match_id
               and not (mp.steam_id = any (select jsonb_array_elements_text(
                       coalesce(p_payload -> 'redacted_steam_ids', '[]'::jsonb))))
            having count(*) > 0;
        end if;

        update matches set pipeline_version = coalesce(p_payload -> 'match' ->> 'pipeline_version',
                                                       pipeline_version)
         where match_id = v_match_id;

    elsif j.kind = 'recompute' then
        -- targets: [{"match_id": …, "version": …, "versions": {…}, "artifacts": [{layer, …}]}]
        -- register every target's pipeline_version before matches.pipeline_version points at it.
        for v_mid in select * from jsonb_array_elements(coalesce(p_payload -> 'targets', '[]'::jsonb))
        loop
            if v_mid -> 'versions' ->> 'version' is not null then
                insert into pipeline_versions (version, parse_version, metrics_version, wp_model,
                                               credit_version, impact_spec, git_sha, components,
                                               is_current)
                values (v_mid -> 'versions' ->> 'version', v_mid -> 'versions' ->> 'parse_version',
                        v_mid -> 'versions' ->> 'metrics_version',
                        v_mid -> 'versions' ->> 'wp_model',
                        v_mid -> 'versions' ->> 'credit_version',
                        v_mid -> 'versions' ->> 'impact_spec',
                        v_mid -> 'versions' ->> 'git_sha',
                        coalesce(v_mid -> 'versions' -> 'components', v_mid -> 'versions'), false)
                on conflict (version) do nothing;
            end if;
            v_match_id := (v_mid ->> 'match_id')::uuid;
            if v_mid ->> 'version' is not null then
                update matches set pipeline_version = v_mid ->> 'version' where match_id = v_match_id;
            end if;
            for r in select * from jsonb_array_elements(coalesce(v_mid -> 'artifacts', '[]'::jsonb))
            loop
                insert into match_artifacts (match_id, layer, version, r2_prefix, bytes, files)
                values (v_match_id, (r ->> 'layer')::artifact_layer, r ->> 'version',
                        r ->> 'r2_prefix', (r ->> 'bytes')::bigint, r -> 'files')
                on conflict (match_id, layer, version) do update
                    set r2_prefix = excluded.r2_prefix, bytes = excluded.bytes,
                        files = excluded.files;
            end loop;
        end loop;
        -- a rollback must not move the global current version (review R76)
        if coalesce((p_payload ->> 'set_current')::bool, true)
           and p_payload ->> 'version' is not null then
            update pipeline_versions set is_current = false where is_current;
            update pipeline_versions set is_current = true where version = p_payload ->> 'version';
        end if;

    elsif j.kind = 'redact' then
        update redactions set applied_at = now()
         where steam_id in (select jsonb_array_elements_text(coalesce(p_payload -> 'steam_ids', '[]'::jsonb)));
        update match_players set redacted = true
         where steam_id in (select jsonb_array_elements_text(coalesce(p_payload -> 'steam_ids', '[]'::jsonb)))
           and match_id in (select (jsonb_array_elements_text(coalesce(p_payload -> 'match_ids', '[]'::jsonb)))::uuid);
        -- match_artifacts must describe the files that are in R2 now (review R89); a dropped
        -- derived version is deleted for its own match only (review R97).
        for v_mid in select * from jsonb_array_elements(coalesce(p_payload -> 'targets', '[]'::jsonb))
        loop
            for r in select * from jsonb_array_elements(coalesce(v_mid -> 'artifacts', '[]'::jsonb))
            loop
                insert into match_artifacts (match_id, layer, version, r2_prefix, bytes, files)
                values ((v_mid ->> 'match_id')::uuid, (r ->> 'layer')::artifact_layer,
                        r ->> 'version', r ->> 'r2_prefix', (r ->> 'bytes')::bigint, r -> 'files')
                on conflict (match_id, layer, version) do update
                    set r2_prefix = excluded.r2_prefix, bytes = excluded.bytes,
                        files = excluded.files;
            end loop;
            delete from match_artifacts
             where match_id = (v_mid ->> 'match_id')::uuid
               and layer = 'derived'
               and version in (select jsonb_array_elements_text(
                       coalesce(v_mid -> 'dropped_derived_versions', '[]'::jsonb)));
        end loop;
    else
        raise exception 'unknown job kind %', j.kind;
    end if;

    update jobs
       set status = v_status::job_status, stage = null, finished_at = now(), updated_at = now(),
           match_id = coalesce(v_match_id, match_id), progress = null,
           upload_sha256 = coalesce(p_payload ->> 'upload_sha256', upload_sha256),
           dem_sha256 = coalesce(p_payload ->> 'dem_sha256', dem_sha256)
     where job_id = p_job_id;

    update workers set status = 'idle', current_job_id = null, heartbeat_at = now()
     where worker_id = p_worker_id;

    return jsonb_build_object('job_id', p_job_id, 'status', v_status, 'match_id', v_match_id);
end
$$;

-- fail_job: retry only transient infra faults, with the 1 / 5 / 30 minute backoff of §5.4.
-- `p_retry = false` closes the job as failed even when attempts are left (e.g. a parse timeout
-- gets exactly one retry, §5.4).
create or replace function fail_job(
    p_job_id uuid, p_worker_id text, p_fault job_fault, p_error_code text, p_error_message text,
    p_retry boolean default true
) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    j jobs;
    v_status job_status;
    v_wait interval;
begin
    select * into j from jobs where job_id = p_job_id for update;
    if j.job_id is null then
        raise exception 'job % not found', p_job_id;
    end if;
    -- Only the worker that currently holds the job may fail it: a worker whose job was reaped
    -- and claimed again gets {"status": "stale"} and must not touch the job or the workers row.
    if j.locked_by is distinct from p_worker_id or j.status <> 'running' then
        return jsonb_build_object('status', 'stale');
    end if;

    if p_retry and p_fault = 'infra' and j.attempts < j.max_attempts then
        v_status := 'retry_wait';
        v_wait := (array[1, 5, 30])[least(greatest(j.attempts, 1), 3)] * interval '1 minute';
    else
        v_status := 'failed';
        v_wait := interval '0';
    end if;

    update jobs
       set status = v_status, fault = p_fault, error_code = p_error_code,
           error_message = p_error_message, locked_by = null, locked_at = null, stage = null,
           run_after = now() + v_wait, updated_at = now(),
           finished_at = case when v_status = 'failed' then now() else null end
     where job_id = p_job_id;

    if v_status = 'failed' and j.kind = 'ingest' then
        update upload_requests set status = 'failed', finished_at = now() where job_id = p_job_id;
    end if;

    update workers set status = 'idle', current_job_id = null, heartbeat_at = now()
     where worker_id = p_worker_id;

    return jsonb_build_object('status', v_status, 'run_after', now() + v_wait);
end
$$;

-- reaper (§5.2): silent running jobs go back to the queue (or fail once attempts are used up);
-- uploads that never complete expire after one hour.
create or replace function reap_jobs() returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    v_running int;
    v_expired int;
begin
    with dead as (
        update jobs
           set status = case when attempts >= max_attempts then 'failed'::job_status
                             else 'retry_wait'::job_status end,
               fault = 'infra',
               error_code = 'reaped',
               error_message = 'worker heartbeat stopped',
               locked_by = null, locked_at = null, stage = null, updated_at = now(),
               finished_at = case when attempts >= max_attempts then now() else null end
         where status = 'running' and heartbeat_at < now() - interval '5 minutes'
        returning kind, status, job_id
    )
    select count(*) into v_running from dead;

    update upload_requests r set status = 'failed', finished_at = now()
      from jobs j
     where r.job_id = j.job_id and j.status = 'failed' and j.fault = 'infra'
       and r.status in ('awaiting_upload', 'processing');

    with old as (
        update jobs set status = 'expired', updated_at = now(), finished_at = now()
         where status = 'awaiting_upload' and created_at < now() - interval '1 hour'
        returning job_id
    )
    select count(*) into v_expired from old;

    update upload_requests r set status = 'expired', finished_at = now()
      from jobs j
     where r.job_id = j.job_id and j.status = 'expired'
       and r.status in ('awaiting_upload', 'processing');

    return jsonb_build_object('requeued', v_running, 'expired', v_expired);
end
$$;

-- admin retry (§5.6): only after the worker put the demo back into incoming/.
create or replace function retry_job(p_job_id uuid) returns jsonb
language plpgsql security definer set search_path = public
as $$
declare
    j jobs;
begin
    select * into j from jobs where job_id = p_job_id for update;
    if j.job_id is null then
        raise exception 'job % not found', p_job_id;
    end if;
    if j.status not in ('failed', 'canceled', 'expired') then
        raise exception 'job % is %: only failed / canceled / expired jobs can be retried', p_job_id, j.status;
    end if;

    update jobs
       set status = 'queued', attempts = 0, fault = null, error_code = null, error_message = null,
           locked_by = null, locked_at = null, heartbeat_at = null, stage = null, progress = null,
           run_after = now(), updated_at = now(), finished_at = null
     where job_id = p_job_id;

    update upload_requests set status = 'processing', finished_at = null, match_id = null
     where job_id = p_job_id and status = 'failed';

    return jsonb_build_object('job_id', p_job_id, 'status', 'queued');
end
$$;

-- Token bucket per user for POST /uploads (10 requests / 24 h, backend.md §4).
create or replace function upload_quota_left(p_user_id uuid, p_limit int) returns int
language sql security definer set search_path = public
as $$
    select greatest(p_limit - count(*), 0)
      from upload_requests
     where user_id = p_user_id
       and created_at > now() - interval '24 hours'
       and status not in ('canceled', 'expired');
$$;

-- The worker may not read `matches` (§2.3), but it must know whether a .dem is already in the
-- library before parsing it (§5.3 match layer). -> the match row as jsonb, or null.
create or replace function match_by_dem(p_dem_sha256 text) returns jsonb
language sql security definer set search_path = public
as $$
    select to_jsonb(m)
      from (select match_id, dem_sha256, map, rounds_played, pipeline_version
              from matches where dem_sha256 = p_dem_sha256) m;
$$;

-- Files recorded for one match_artifacts row: a rollback checks the target version against its
-- own file list, not the current one (review R115).
create or replace function derived_artifact_files(p_match_id uuid, p_version text) returns jsonb
language sql security definer set search_path = public
as $$
    select files from match_artifacts
     where match_id = p_match_id and layer = 'derived' and version = p_version;
$$;

-- Which of these steam ids were already redacted (§9): a new ingest must redact its Parquet
-- before it is uploaded (review R80).
create or replace function redacted_ids(p_steam_ids text[]) returns jsonb
language sql security definer set search_path = public
as $$
    select coalesce(jsonb_agg(steam_id), '[]'::jsonb)
      from redactions
     where steam_id = any(p_steam_ids);
$$;

-- Function privileges (backend.md §2.3). These functions are SECURITY DEFINER, so EXECUTE is a
-- data-access right: Postgres grants it to PUBLIC by default and Supabase's default privileges
-- also hand it to anon / authenticated. Revoke all of it, then grant per role.
revoke execute on function
    public.register_worker(text, text, text, text),
    public.claim_job(text),
    public.heartbeat_job(uuid, text, text, jsonb),
    public.finish_job(uuid, text, jsonb),
    public.fail_job(uuid, text, job_fault, text, text, boolean),
    public.reap_jobs(),
    public.retry_job(uuid),
    public.upload_quota_left(uuid, int),
    public.match_by_dem(text),
    public.redacted_ids(text[]),
    public.derived_artifact_files(uuid, text)
  from public, anon, authenticated;

grant execute on function
    public.register_worker(text, text, text, text),
    public.claim_job(text),
    public.heartbeat_job(uuid, text, text, jsonb),
    public.finish_job(uuid, text, jsonb),
    public.fail_job(uuid, text, job_fault, text, text, boolean),
    public.match_by_dem(text),
    public.redacted_ids(text[]),
    public.derived_artifact_files(uuid, text)
  to worker_role;

grant execute on function
    public.reap_jobs(),
    public.retry_job(uuid),
    public.upload_quota_left(uuid, int)
  to api_role;

-- Keep later migrations from re-opening the same hole. A per-schema default privilege can only
-- add to the global default (Postgres: "you cannot revoke privileges per-schema if they are
-- granted globally"), and EXECUTE on functions comes from the global default, so the PUBLIC
-- revoke has to be global; the anon / authenticated defaults are revoked per schema. The
-- migrations run as `postgres` (local CLI and `supabase db push`), hence `for role postgres`.
alter default privileges for role postgres
    revoke execute on functions from public;
alter default privileges for role postgres in schema public
    revoke execute on functions from anon, authenticated;

-- pg_cron is available on Supabase (local + hosted); keep migration usable without it.
do $$
begin
    create extension if not exists pg_cron;
    perform cron.schedule('ia_reap_jobs', '* * * * *', 'select public.reap_jobs()');
exception when others then
    raise notice 'pg_cron not available (%); run reap_jobs() from the API instead', sqlerrm;
end
$$;
