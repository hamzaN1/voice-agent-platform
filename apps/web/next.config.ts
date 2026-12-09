import type { NextConfig } from "next";

// The browser only ever talks to this origin. /api/* is proxied to the
// FastAPI control plane, so the session cookie stays first-party and no CORS
// is needed; /voice/* goes to the voice runtime (browser test calls).
const API_ORIGIN = process.env.API_ORIGIN ?? "http://127.0.0.1:8700";
const VOICE_ORIGIN = process.env.VOICE_ORIGIN ?? "http://127.0.0.1:8701";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  // Docker builds set NEXT_STANDALONE=1; `next start` (CI e2e) needs the regular output.
  output: process.env.NEXT_STANDALONE ? "standalone" : undefined,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` },
      { source: "/voice/:path*", destination: `${VOICE_ORIGIN}/voice/:path*` },
    ];
  },
};

export default nextConfig;
