-- One-time OpenID 2.0 state nonces for the Steam login (backend.md §8).
--
-- The `ia_openid_state` cookie already binds the callback to the browser that started the flow.
-- The row here makes the state single-use on the server as well: it is deleted when the callback
-- consumes it, so replaying a captured callback (same URL, same cookie) fails even before the
-- return_to / Steam check. Expired rows are pruned on every login.

create table steam_login_nonces (
    nonce       text primary key,
    created_at  timestamptz not null default now(),
    expires_at  timestamptz not null
);

create index steam_login_nonces_expiry on steam_login_nonces (expires_at);

alter table steam_login_nonces enable row level security;

grant select, insert, delete on steam_login_nonces to api_role;
revoke all on steam_login_nonces from anon, authenticated;

create policy api_role_nonces on steam_login_nonces for all to api_role
    using (true) with check (true);
