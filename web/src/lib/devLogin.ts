/**
 * The simulated login is for local development only.
 *
 * Two independent gates:
 *  1. this function (what the UI renders): `next dev` (NODE_ENV=development) AND the page is
 *     opened on a loopback hostname;
 *  2. the API's `POST /auth/dev-login`: `ENV=development` AND the request Host is loopback.
 * A production build never renders the button (`NODE_ENV` is "production"), and the API refuses
 * the call even if someone posts it by hand (tests/server/test_dev_login.py).
 */
export function devLoginAllowed(nodeEnv: string | undefined, hostname: string | undefined): boolean {
  if (nodeEnv !== "development") return false;
  const host = (hostname ?? "").toLowerCase();
  return host === "localhost" || host === "127.0.0.1" || host === "[::1]" || host === "::1";
}

export const DEV_STEAM_ID = "76561190000000099";
