import type { NextConfig } from "next";

// /health, /api/metrics, and /api/v1/* are served by dynamic App Router route
// handlers so KIMIKO_API_URL is evaluated at runtime rather than build time.
const nextConfig: NextConfig = {};

export default nextConfig;
