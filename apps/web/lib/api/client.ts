import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

/** Error thrown for any non-2xx response, with the API's `detail` message. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public detail?: unknown,
  ) {
    super(message);
  }
}

function messageFrom(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    // FastAPI validation errors: [{loc, msg}]
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => {
        const field = d.loc?.slice(1).join(".");
        return field ? `${field}: ${d.msg}` : d.msg;
      })
      .join("; ");
  }
  return `Request failed (${status})`;
}

const csrf: Middleware = {
  onRequest({ request }) {
    request.headers.set("X-Requested-With", "vap");
    return request;
  },
};

// Same origin as the page (Next proxies /api). Absolute so it also works where
// Request can't resolve relative URLs (tests).
const baseUrl = typeof window !== "undefined" ? window.location.origin : "";
export const api = createClient<paths>({
  baseUrl,
  credentials: "same-origin",
  fetch: (request) => globalThis.fetch(request), // resolved per call (stubbable in tests)
});
api.use(csrf);

/** Unwrap an openapi-fetch result: return data or throw ApiError. */
export async function unwrap<T>(
  promise: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await promise;
  if (!response.ok) {
    const detail = (error as { detail?: unknown } | undefined)?.detail;
    const err = new ApiError(response.status, messageFrom(detail, response.status), detail);
    if (response.status === 401 && typeof window !== "undefined") {
      const here = window.location.pathname + window.location.search;
      if (!["/login", "/signup"].includes(window.location.pathname)) {
        // Session expired mid-use: a full navigation also drops all cached data.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.assign(`/login?next=${encodeURIComponent(here)}`);
      }
    }
    throw err;
  }
  return data as T;
}
