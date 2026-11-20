import type { Airport } from "@/lib/types";

function km(a: Airport, b: Airport) {
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLon = (b.lon - a.lon) * rad;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLon / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h));
}

const W = 600;
const H = 150;
const P0 = { x: 36, y: 118 };
const P1 = { x: W / 2, y: -34 };
const P2 = { x: W - 36, y: 118 };

function at(t: number) {
  const u = 1 - t;
  // Rounded so the server and the browser print identical coordinates.
  const r = (n: number) => Math.round(n * 10) / 10;
  return {
    x: r(u * u * P0.x + 2 * u * t * P1.x + t * t * P2.x),
    y: r(u * u * P0.y + 2 * u * t * P1.y + t * t * P2.y),
  };
}

/**
 * Schematic of the trip: one arc from origin to destination, with each split
 * point placed where it falls along the way. Not a map projection.
 */
export function RouteArc({
  origin,
  destination,
  stops,
  className,
}: {
  origin: Airport;
  destination: Airport;
  /** Split points, best first. All are labelled; the first is highlighted. */
  stops: Airport[];
  className?: string;
}) {
  const placed = stops.slice(0, 5).map((s) => {
    const a = km(origin, s);
    const b = km(s, destination);
    const t = Math.round(Math.min(0.88, Math.max(0.12, a / (a + b || 1))) * 1000) / 1000;
    return { airport: s, ...at(t) };
  });
  const best = placed[0];

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className={className} role="img" aria-label={`Route from ${origin.city} to ${destination.city}${best ? ` with a stop in ${best.airport.city}` : ""}`}>
      <path
        d={`M${P0.x} ${P0.y} Q${P1.x} ${P1.y} ${P2.x} ${P2.y}`}
        fill="none"
        stroke="hsl(var(--brand))"
        strokeWidth="2"
        strokeLinecap="round"
        className="dash-fly"
      />
      {placed
        .slice(1)
        .reverse()
        .map((p) => (
          <g key={p.airport.iata}>
            <circle cx={p.x} cy={p.y} r="4" fill="hsl(var(--ink))" stroke="white" strokeOpacity="0.7" strokeWidth="1.5" />
            <text
              x={p.x}
              y={p.y - 12}
              textAnchor="middle"
              fill="white"
              fillOpacity="0.7"
              fontSize="11"
              style={{ fontFamily: "var(--font-mono)" }}
            >
              {p.airport.iata}
            </text>
          </g>
        ))}
      {best && (
        <g>
          <circle cx={best.x} cy={best.y} r="11" fill="hsl(var(--brand))" fillOpacity="0.25" />
          <circle cx={best.x} cy={best.y} r="5.5" fill="hsl(var(--brand))" />
          <text
            x={best.x}
            y={best.y + 28}
            textAnchor="middle"
            fill="white"
            fontSize="13"
            fontWeight="600"
            style={{ fontFamily: "var(--font-mono)" }}
          >
            {best.airport.iata}
          </text>
        </g>
      )}
      {[P0, P2].map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r="6" fill="white" />
      ))}
    </svg>
  );
}
