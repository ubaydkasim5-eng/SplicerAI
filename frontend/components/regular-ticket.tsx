import { CheckCircle2, ExternalLink, ShieldCheck, XCircle } from "lucide-react";
import { AirlineLogos } from "@/components/airline-logo";
import { FlightRow } from "@/components/flight-row";
import { carrierLabel } from "@/lib/carriers";
import { cn, duration, localTime, money } from "@/lib/utils";
import type { BookingLink, FlightOffer, RegularOption } from "@/lib/types";

export function BookButtons({ links, dark }: { links: BookingLink[]; dark?: boolean }) {
  if (!links.length) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {links.map((l, i) => (
        <a
          key={l.url}
          href={l.url}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(
            "inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-semibold transition-colors",
            i === 0
              ? "bg-cta text-white hover:brightness-110"
              : dark
                ? "border border-white/20 text-white hover:bg-white/10"
                : "border bg-card hover:bg-muted",
          )}
        >
          Book on {l.provider_name} <ExternalLink className="h-3.5 w-3.5" aria-hidden />
        </a>
      ))}
    </div>
  );
}

function Alternative({ option }: { option: RegularOption }) {
  const f = option.flight;
  const dep = localTime(f.departs_local);
  const arr = localTime(f.arrives_local);
  return (
    <li className="grid grid-cols-[auto_1fr_auto] items-center gap-3 rounded-2xl border bg-card px-3.5 py-2.5">
      <AirlineLogos flight={f} size={24} />
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 text-sm">
          <span className="rounded-full bg-muted px-2 py-px text-[11px] font-semibold">{option.tag}</span>
          <span className="truncate font-medium">{carrierLabel(f)}</span>
        </div>
        <div className="text-xs text-muted-foreground">
          <span className="font-mono">
            {dep.time}–{arr.time}
          </span>{" "}
          · {duration(f.duration_minutes)} ·{" "}
          {f.stops === 0 ? "nonstop" : `${f.stops} stop${f.stops > 1 ? "s" : ""}${f.via?.length ? ` via ${f.via.join(", ")}` : ""}`}
        </div>
      </div>
      <div className="font-mono font-semibold tabular-nums">{money(f.price, f.currency)}</div>
    </li>
  );
}

/** Red strip: no splice for this trip, said before anything else. */
export function NoSpliceBanner({ text, className }: { text: string; className?: string }) {
  return (
    <div
      role="status"
      className={cn(
        "flex items-center gap-2 bg-destructive/10 px-5 py-3 text-sm font-semibold text-destructive sm:px-6",
        className,
      )}
    >
      <XCircle className="h-5 w-5 shrink-0" aria-hidden />
      {text}
    </div>
  );
}

/**
 * Shown when no split beats the regular fare: say so plainly and hand the
 * traveller the cheapest normal ticket, ready to book.
 */
export function RegularTicketCard({
  flight,
  links,
  alternatives = [],
  title = "Book the regular flight",
  reason,
  checked,
  banner = "No splice found: splitting this trip wouldn't save you money",
}: {
  flight: FlightOffer;
  links: BookingLink[];
  alternatives?: RegularOption[];
  title?: string;
  reason: string;
  /** Airports we tried as split points, for the "what we checked" note. */
  checked?: string[];
  banner?: string;
}) {
  return (
    <section className="rise overflow-hidden rounded-3xl border-2 border-destructive/30 bg-card shadow-lift">
      <NoSpliceBanner text={banner} />
      <div className="space-y-4 p-5 sm:p-6">
        <div>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-risk-low/10 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-[0.12em] text-risk-low">
            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> Best price we found
          </span>
          <h3 className="mt-2 font-display text-2xl font-bold tracking-tight">{title}</h3>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{reason}</p>
        </div>

        <div className="grid gap-4 rounded-2xl bg-muted/50 p-4 sm:grid-cols-[1fr_auto] sm:items-center">
          <FlightRow flight={flight} />
          <div className="sm:pl-4 sm:text-right">
            <div className="font-mono text-3xl font-bold tabular-nums">{money(flight.price, flight.currency)}</div>
            <div className="text-xs text-muted-foreground">one ticket{flight.stops === 0 ? ", nonstop" : ""}</div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <BookButtons links={links} />
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <ShieldCheck className="h-4 w-4 text-risk-low" aria-hidden />
            One booking: if a flight is late, the airline rebooks you.
          </p>
        </div>

        {alternatives.length > 0 && (
          <div className="space-y-2">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">
              Other regular options
            </p>
            <ul className="space-y-2">
              {alternatives.map((o) => (
                <Alternative key={o.flight.id} option={o} />
              ))}
            </ul>
          </div>
        )}

        {checked && checked.length > 0 && (
          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer font-semibold hover:text-foreground">What we checked</summary>
            <p className="mt-1.5">
              We tried splitting the trip at {checked.length} airport{checked.length > 1 ? "s" : ""} along the way (
              {checked.join(", ")}). None of them made two tickets cheaper than this one, so splitting isn&apos;t worth
              the extra risk on this date. Try nearby dates: prices for each ticket change day to day.
            </p>
          </details>
        )}
      </div>
    </section>
  );
}
