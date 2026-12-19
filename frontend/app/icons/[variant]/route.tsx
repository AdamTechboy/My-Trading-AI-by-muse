import { ImageResponse } from "next/og";

// PWA icons, generated as real PNGs from this text source.
//
// Why generated instead of committed .png files: the GitHub
// snapshot-push mechanism used for this repo creates/updates UTF-8
// files only — it cannot push binary contents. Generating the icons
// at request time (Next.js ImageResponse) keeps the repo text-only
// while the deployed app serves genuine 192/512/maskable PNGs, which
// is what Android Chrome installability checks.
//
// The mark is the same "M" as the app header (app/page.tsx brand
// lockup), white on deep navy with the electric-cyan tick, so the
// home-screen icon matches the installed app.

const VARIANTS: Record<string, { size: number; markScale: number }> = {
  "192": { size: 192, markScale: 0.68 },
  "512": { size: 512, markScale: 0.68 },
  // Maskable: keep the mark inside the central safe zone so Android
  // shape masks (circle, squircle, …) never clip it.
  "maskable-512": { size: 512, markScale: 0.52 },
  // apple-touch-icon
  "180": { size: 180, markScale: 0.68 },
};

export async function GET(
  _request: Request,
  context: { params: Promise<{ variant: string }> },
) {
  const { variant } = await context.params;
  const spec = VARIANTS[variant];
  if (!spec) {
    return new Response("Unknown icon variant", { status: 404 });
  }
  const { size, markScale } = spec;
  const mark = Math.round(size * markScale);

  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background:
            "radial-gradient(circle at 78% 8%, rgba(47,123,255,0.55), rgba(4,7,13,0) 58%), linear-gradient(145deg, #0a1220 0%, #04070d 72%)",
        }}
      >
        <svg
          width={mark}
          height={mark}
          viewBox="0 0 40 40"
          fill="none"
        >
          <path
            d="M7 29V11h5l8 10 8-10h5v18h-5V19l-8 9-8-9v10H7Z"
            fill="#f4f8fc"
          />
          <path
            d="M29 8h5"
            stroke="#22d3ee"
            strokeWidth="2.5"
            strokeLinecap="round"
          />
        </svg>
      </div>
    ),
    {
      width: size,
      height: size,
      headers: {
        "Cache-Control": "public, max-age=604800, stale-while-revalidate=86400",
      },
    },
  );
}
