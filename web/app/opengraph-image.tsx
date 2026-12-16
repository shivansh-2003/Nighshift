import { ImageResponse } from "next/og";

export const size = { width: 1200, height: 630 };
export const contentType = "image/png";
export const alt = "NightShift: a safer journey starts with a check-in.";

export default function Image() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: "center", padding: 90, background: "linear-gradient(180deg,#120a16,#2c1b32)", color: "#fbf6fc" }}>
        <div style={{ fontSize: 36, color: "#ff8fa3" }}>NightShift</div>
        <div style={{ fontSize: 80, lineHeight: 1.1, marginTop: 24 }}>A safer journey starts with a check-in.</div>
      </div>
    ),
    size,
  );
}
