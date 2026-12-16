import type { NextConfig } from "next";

// The browser talks to /api on this origin; Next forwards it to FastAPI. Cookies stay first-party,
// so there's no CORS or cross-site cookie setup. The voice websocket connects to the API directly.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/api/:path*` }];
  },
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"], as: "*.css" },
    },
  },
};

export default nextConfig;
