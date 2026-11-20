-- Phase 4: AI coach usage / quota (docs/design/coach.md §6).
-- One row per chat message sent to the LLM. The API reserves a row (status 'running') under a
-- per-user advisory lock before calling the provider and fills tokens / status afterwards.

create table coach_usage (
    id            bigserial primary key,
    user_id       uuid not null references profiles (user_id) on delete cascade,
    match_id      uuid references matches (match_id) on delete set null,
    provider      text not null,
    model         text not null,
    status        text not null default 'running'
                  check (status in ('running', 'done', 'failed', 'timeout')),
    input_tokens  int not null default 0,
    output_tokens int not null default 0,
    tool_calls    int not null default 0,
    error_code    text,
    latency_ms    int,
    created_at    timestamptz not null default now(),
    finished_at   timestamptz
);
create index coach_usage_user on coach_usage (user_id, created_at desc);

-- Supabase hands new public tables to anon / authenticated by default: take that back.
revoke all on coach_usage from public, anon, authenticated;
revoke all on sequence coach_usage_id_seq from public, anon, authenticated;

grant select, insert, update on coach_usage to api_role;
grant usage, select on sequence coach_usage_id_seq to api_role;

-- RLS (backend.md §2.3): no policy for anon / authenticated; the API checks the user in code.
alter table coach_usage enable row level security;
create policy api_role_all on coach_usage for all to api_role using (true) with check (true);
