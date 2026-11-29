const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // A second dev server (e.g. one on mock data) can build into its own folder.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  // Browser calls to /api/* (checkout) are proxied to the FastAPI backend.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` }];
  },
};

export default nextConfig;
