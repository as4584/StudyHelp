import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The sandbox builds into its own folder so it never overwrites a build under test (scripts/sandbox).
  distDir: process.env.NEXT_DIST_DIR || ".next",
  // Browser protections: no framing (clickjacking), no MIME sniffing, camera/mic only for our own calls.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // HTTPS only, for two years, on every subdomain (browsers ignore it over plain http).
          { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" },
          {
            key: "Permissions-Policy",
            value: "camera=(self), microphone=(self), display-capture=(self), geolocation=()",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
