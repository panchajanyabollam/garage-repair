import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone", // small Docker image (infra/docker/web.Dockerfile)
  reactStrictMode: true,
  poweredByHeader: false,
  // The repo secret is CLERK_PUBLISHABLE_KEY; the browser bundle needs it as NEXT_PUBLIC_.
  env: {
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY:
      process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ?? process.env.CLERK_PUBLISHABLE_KEY ?? "",
  },
};

export default nextConfig;
