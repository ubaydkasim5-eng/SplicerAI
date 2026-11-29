import type { FlightOffer } from "@/lib/types";

export type TicketTag = "t1" | "t2" | "one";

/** One piece of a journey: a flight, or time on the ground between flights. */
export type Step =
  | {
      kind: "flight";
      ticket: TicketTag;
      from: string;
      to: string;
      minutes: number;
      flight: string;
      departs_local: string;
      arrives_local: string;
      /** Stops inside this piece we have no detail for (old responses). */
      hiddenStops: number;
    }
  | {
      kind: "wait";
      at: string;
      minutes: number;
      /** Changing tickets: collect bags, check in again. Otherwise a normal connection. */
      selfTransfer: boolean;
    };

const mins = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 60000);

/** Every flight and every wait across one or more tickets, in order, with the door-to-door total. */
export function timeline(tickets: { flight: FlightOffer; ticket: TicketTag }[]): { steps: Step[]; total: number } {
  const steps: Step[] = [];
  let prev: FlightOffer | null = null;
  for (const { flight: f, ticket } of tickets) {
    if (prev) {
      steps.push({ kind: "wait", at: f.origin, minutes: mins(prev.arrives_at, f.departs_at), selfTransfer: true });
    }
    const segs = f.segments?.length ? f.segments : null;
    if (segs) {
      segs.forEach((s, i) => {
        if (i > 0) {
          steps.push({ kind: "wait", at: s.origin, minutes: mins(segs[i - 1].arrives_at, s.departs_at), selfTransfer: false });
        }
        steps.push({
          kind: "flight",
          ticket,
          from: s.origin,
          to: s.destination,
          minutes: s.duration_minutes,
          flight: s.flight_number,
          departs_local: s.departs_local,
          arrives_local: s.arrives_local,
          hiddenStops: 0,
        });
      });
    } else {
      steps.push({
        kind: "flight",
        ticket,
        from: f.origin,
        to: f.destination,
        minutes: f.duration_minutes,
        flight: f.flight_number,
        departs_local: f.departs_local,
        arrives_local: f.arrives_local,
        hiddenStops: f.stops,
      });
    }
    prev = f;
  }
  const first = tickets[0]?.flight;
  const last = tickets[tickets.length - 1]?.flight;
  return { steps, total: first && last ? mins(first.departs_at, last.arrives_at) : 0 };
}

/** Time in the air and time on the ground (layovers and ticket changes) across a journey's steps. */
export function airAndGround(steps: Step[]): { flying: number; ground: number } {
  let flying = 0;
  let ground = 0;
  for (const s of steps) {
    if (s.kind === "flight") flying += s.minutes;
    else ground += Math.max(0, s.minutes);
  }
  return { flying, ground };
}

/** Flying and layover time summed over several journeys (both directions of a round trip). */
export function sumAirAndGround(stepsList: (Step[] | undefined)[]): { flying: number; ground: number } {
  return stepsList.reduce<{ flying: number; ground: number }>(
    (acc, steps) => {
      const t = airAndGround(steps ?? []);
      return { flying: acc.flying + t.flying, ground: acc.ground + t.ground };
    },
    { flying: 0, ground: 0 },
  );
}
