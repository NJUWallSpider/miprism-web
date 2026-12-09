import type { NextConfig } from "next";

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  devIndicators: false,
  async rewrites() {
    const api = process.env.INTERNAL_API_URL || "http://127.0.0.1:18081";
    return [{ source: "/api/v1/:path*", destination: api + "/api/v1/:path*" }];
  },
};
export default config;
