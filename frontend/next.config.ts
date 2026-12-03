import type { NextConfig } from "next";

const API = process.env.NEXUS_API_URL ?? "http://127.0.0.1:8000";
// Pages may not be framed, except by origins listed here at build time (e.g. a hosting page that shows the
// app in an iframe, such as https://huggingface.co for a Hugging Face Space).
const FRAME_ANCESTORS = (process.env.NEXUS_FRAME_ANCESTORS ?? "").trim();

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  ...(FRAME_ANCESTORS ? [] : [{ key: "X-Frame-Options", value: "DENY" }]),
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  {
    key: "Content-Security-Policy",
    value: [
      "default-src 'self'",
      "script-src 'self' 'unsafe-inline'",
      "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data: blob:",
      "font-src 'self' data:",
      "connect-src 'self' ws: wss:",
      FRAME_ANCESTORS ? `frame-ancestors 'self' ${FRAME_ANCESTORS}` : "frame-ancestors 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ].join("; "),
  },
];

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // a small hosting plan can take longer than the 30 s default to answer a simulation (the pre-trade gate)
  experimental: { proxyTimeout: 120_000 },
  reactStrictMode: true,
  async rewrites() {
    // Same-origin API: cookies and CSRF tokens work without CORS (ADR-010).
    return [{ source: "/api/:path*", destination: `${API}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default config;
