/** @type {import('next').NextConfig} */
const BACKEND_ORIGIN = (process.env.BACKEND_INTERNAL_URL || "http://localhost:8000").replace(/\/+$/, "");

const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${BACKEND_ORIGIN}/api/:path*`,
      },
      {
        source: "/healthz",
        destination: `${BACKEND_ORIGIN}/healthz`,
      },
      {
        source: "/readyz",
        destination: `${BACKEND_ORIGIN}/readyz`,
      },
    ];
  },
};

module.exports = nextConfig;
