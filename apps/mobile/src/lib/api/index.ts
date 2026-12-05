import { liveApi } from "./live";
import { mockApi } from "./mock";
import type { Api } from "./types";

/**
 * The one API object every screen imports.
 *
 * EXPO_PUBLIC_API_MODE=mock  sample data on the device, no backend needed (default)
 * EXPO_PUBLIC_API_MODE=live  real requests to core-api at EXPO_PUBLIC_API_URL
 */
export const api: Api = process.env.EXPO_PUBLIC_API_MODE === "live" ? liveApi : mockApi;

export * from "./types";
