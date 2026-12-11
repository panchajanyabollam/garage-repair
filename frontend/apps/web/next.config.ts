import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone", // small Docker image (infra/docker/web.Dockerfile)
  reactStrictMode: true,
  poweredByHeader: false,
};

export default nextConfig;
