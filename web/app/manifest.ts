import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return { name: "NightShift", short_name: "NightShift", start_url: "/dashboard", display: "standalone", background_color: "#1a0f1f", theme_color: "#1a0f1f", icons: [{ src: "/icon.svg", sizes: "any", type: "image/svg+xml" }] };
}
