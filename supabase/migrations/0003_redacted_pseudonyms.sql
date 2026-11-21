-- A redact job rewrites a bundle's ids to `pseudonym(steam_id, REDACTION_SALT)`
-- (pipeline/redact.py). The API must keep showing the hidden player in the replay / kill feed
-- (as a P-label without a name), but it deliberately does not hold the salt (review R74). So the
-- worker records the one-way mapping here: the API only ever sees hash strings, never the salt,
-- and cannot turn a pseudonym back into a steam id (review R161).

create table redacted_pseudonyms (
    steam_id    text primary key,
    pseudonym   text not null,
    created_at  timestamptz not null default now()
);

alter table redacted_pseudonyms enable row level security;

grant select on redacted_pseudonyms to api_role;
grant select, insert, update, delete on redacted_pseudonyms to worker_role;
revoke all on redacted_pseudonyms from anon, authenticated;

create policy api_role_read on redacted_pseudonyms for select to api_role using (true);
create policy worker_role_all on redacted_pseudonyms for all to worker_role
    using (true) with check (true);

-- The worker writes the mapping right after it rewrote the bundle (both the ingest path and a
-- redact job). Idempotent: the same id always hashes to the same pseudonym.
create or replace function register_redacted_pseudonyms(p_pairs jsonb) returns integer
language plpgsql security definer set search_path = public
as $$
declare
    n integer := 0;
begin
    insert into redacted_pseudonyms (steam_id, pseudonym)
    select key, value from jsonb_each_text(coalesce(p_pairs, '{}'::jsonb))
    where key <> '' and value <> ''
    on conflict (steam_id) do update set pseudonym = excluded.pseudonym
    where redacted_pseudonyms.pseudonym is distinct from excluded.pseudonym;
    get diagnostics n = row_count;
    return n;
end
$$;

revoke execute on function register_redacted_pseudonyms(jsonb) from public, anon, authenticated;
grant execute on function register_redacted_pseudonyms(jsonb) to worker_role;
