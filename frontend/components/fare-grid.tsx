import Link from "next/link";
import { CalendarRange, Info } from "lucide-react";
import { cn, money } from "@/lib/utils";
import type { FareGrid, GridCell, SearchParams } from "@/lib/types";

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function label(iso: string) {
  const d = new Date(`${iso}T12:00:00Z`);
  return { day: DAYS[d.getUTCDay()], date: `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}` };
}

/** The same search, on other dates: what a grid cell links to. */
function hrefFor(q: SearchParams, dep: string, ret: string | null) {
  const qs = new URLSearchParams({
    origin: q.origin,
    destination: q.destination,
    departure_date: dep,
    passengers: String(q.passengers),
  });
  if (ret) qs.set("return_date", ret);
  if (q.stop_nights?.length === 1) qs.set("stop", String(q.stop_nights[0]));
  if (q.nationality) qs.set("nationality", q.nationality);
  if (q.checked_bag) qs.set("bag", "1");
  if (q.flex_days) qs.set("flex", String(q.flex_days));
  if (q.nearby) qs.set("nearby", "1");
  return `/?${qs.toString()}`;
}

function Cell({
  cell,
  query,
  cheapest,
  selected,
}: {
  cell: GridCell | undefined;
  query: SearchParams;
  cheapest: boolean;
  selected: boolean;
}) {
  if (!cell || cell.price == null) {
    return <span className="grid h-12 place-items-center rounded-xl text-xs text-muted-foreground/60">—</span>;
  }
  return (
    <Link
      href={hrefFor(query, cell.departure_date, cell.return_date)}
      scroll={false}
      aria-current={selected ? "true" : undefined}
      title={selected ? "Your dates" : "Search splits for these dates"}
      className={cn(
        "grid h-12 place-items-center rounded-xl border font-mono text-sm font-semibold tabular-nums transition-colors",
        cheapest ? "border-brand bg-brand/15 text-foreground" : "bg-card hover:border-foreground/30 hover:bg-muted",
        selected && "ring-2 ring-ink ring-offset-1 ring-offset-background",
      )}
    >
      {money(Math.round(cell.price), cell.currency).replace(/\.00$/, "")}
    </Link>
  );
}

/**
 * Flexible dates, like a flight site's date grid: the regular fare for every nearby date
 * (or date pair), cheapest highlighted, your dates outlined. Clicking a date runs the full
 * split search for it.
 */
export function FareGridView({ grid, query }: { grid: FareGrid; query: SearchParams }) {
  const find = (dep: string, ret: string | null) =>
    grid.cells.find((c) => c.departure_date === dep && (c.return_date ?? null) === ret);
  const isCheapest = (c?: GridCell) =>
    !!c && !!grid.cheapest && c.departure_date === grid.cheapest.departure_date && c.return_date === grid.cheapest.return_date;
  const isSelected = (dep: string, ret: string | null) =>
    dep === query.departure_date && (ret ?? null) === (query.return_date ?? null);
  const roundTrip = grid.return_dates.length > 0;
  const mine = find(query.departure_date, query.return_date ?? null);
  const cheaper = mine?.price != null && grid.cheapest?.price != null ? mine.price - grid.cheapest.price : 0;

  return (
    <section aria-labelledby="fare-grid" className="rise space-y-3 rounded-3xl border bg-card p-4 shadow-lift sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="fare-grid" className="flex items-center gap-2 font-display text-xl font-bold tracking-tight">
            <CalendarRange className="h-5 w-5 text-brand" aria-hidden /> Flexible dates
          </h2>
          <p className="text-sm text-muted-foreground">
            Regular one-ticket fares{roundTrip ? " for each pair of dates" : " by departure date"}.{" "}
            {cheaper > 1 && grid.cheapest ? (
              <span className="font-semibold text-foreground">
                Moving your dates could save {money(Math.round(cheaper), grid.cheapest.currency).replace(/\.00$/, "")} before
                any split.
              </span>
            ) : (
              "Your dates are already among the cheapest."
            )}
          </p>
        </div>
      </div>

      <div className="-mx-1 overflow-x-auto px-1 pb-1">
        {roundTrip ? (
          <table className="w-full min-w-[30rem] border-separate border-spacing-1 text-center">
            <thead>
              <tr>
                <th className="w-24 text-left text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
                  Leave ↓ / Return →
                </th>
                {grid.return_dates.map((r) => {
                  const l = label(r);
                  return (
                    <th key={r} className={cn("text-xs font-medium", r === query.return_date ? "text-foreground" : "text-muted-foreground")}>
                      <span className="block">{l.day}</span>
                      <span className="block font-semibold">{l.date}</span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {grid.departure_dates.map((d) => {
                const l = label(d);
                return (
                  <tr key={d}>
                    <th
                      scope="row"
                      className={cn("text-left text-xs font-medium", d === query.departure_date ? "text-foreground" : "text-muted-foreground")}
                    >
                      <span className="block">{l.day}</span>
                      <span className="block font-semibold">{l.date}</span>
                    </th>
                    {grid.return_dates.map((r) => {
                      const c = find(d, r);
                      return (
                        <td key={r}>
                          <Cell cell={c} query={query} cheapest={isCheapest(c)} selected={isSelected(d, r)} />
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        ) : (
          <div className="grid min-w-[24rem] gap-1" style={{ gridTemplateColumns: `repeat(${grid.departure_dates.length}, minmax(0, 1fr))` }}>
            {grid.departure_dates.map((d) => {
              const l = label(d);
              const c = find(d, null);
              return (
                <div key={d} className="space-y-1 text-center">
                  <div className={cn("text-xs font-medium", d === query.departure_date ? "text-foreground" : "text-muted-foreground")}>
                    <span className="block">{l.day}</span>
                    <span className="block font-semibold">{l.date}</span>
                  </div>
                  <Cell cell={c} query={query} cheapest={isCheapest(c)} selected={isSelected(d, null)} />
                </div>
              );
            })}
          </div>
        )}
      </div>

      <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
        <span>
          <span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm border border-brand bg-brand/15 align-middle" /> cheapest ·{" "}
          <span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm ring-2 ring-ink align-middle" /> your dates. Click any
          date to search splits for it. Grid prices can be a few hours old; they&apos;re checked live when you search.
        </span>
      </p>
    </section>
  );
}

/** Placeholder while the grid loads (a few seconds). */
export function FareGridLoading({ roundTrip }: { roundTrip: boolean }) {
  return (
    <section className="space-y-3 rounded-3xl border bg-card p-4 sm:p-6" aria-busy>
      <div className="h-6 w-40 animate-pulse rounded-lg bg-muted" />
      <div className={cn("grid gap-1", roundTrip ? "grid-cols-6" : "grid-cols-5")}>
        {Array.from({ length: roundTrip ? 18 : 5 }).map((_, i) => (
          <div key={i} className="h-12 animate-pulse rounded-xl bg-muted" />
        ))}
      </div>
      <p className="text-xs text-muted-foreground">Loading fares for nearby dates…</p>
    </section>
  );
}
