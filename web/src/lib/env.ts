/**
 * The only place the product / coach names and the API URL are read.
 * Names come from `NEXT_PUBLIC_PRODUCT_NAME` / `NEXT_PUBLIC_COACH_NAME` (see `.env.example`);
 * never hardcode them in a component, and never put the game's trademark in the product name.
 */
export const PRODUCT_NAME = process.env.NEXT_PUBLIC_PRODUCT_NAME?.trim() || "ImpactAgent";
export const COACH_NAME = process.env.NEXT_PUBLIC_COACH_NAME?.trim() || "Agent";
export const API_URL = (process.env.NEXT_PUBLIC_API_URL?.trim() || "http://localhost:8010").replace(
  /\/+$/,
  "",
);
/** True in `next dev`; false in `next build` / `next start`. */
export const IS_DEV = process.env.NODE_ENV === "development";
