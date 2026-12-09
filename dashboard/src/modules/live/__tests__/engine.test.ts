import { describe, expect, it } from "vitest";

import { clampTime, clockAt, eventCount, feed, hourTicks, markers, MINUTE, offsetOf, openAt, prepare, presenceCurve, snapshot, tasksDoneBy, upperBound, wallMinutes } from "../engine";
import type { LivePayload } from "../types";
import { at, livePayload, ms } from "./fixture";

const room = (payload: LivePayload, t: number, branch: number) => snapshot(prepare(payload), t).rooms.find((r) => r.branch.id === branch)!;
const ids = (seats: Array<{ person: { id: number } }>) => seats.map((seat) => seat.person.id);

describe("time helpers", () => {
  it("reads the UTC offset off a timestamp", () => {
    expect(offsetOf("2026-12-10T07:00:00+05:00")).toBe(300);
    expect(offsetOf("2026-12-10T07:00:00-03:30")).toBe(-210);
    expect(offsetOf("2026-12-10T07:00:00Z")).toBe(0);
  });

  it("formats wall-clock times at the company's offset", () => {
    expect(clockAt(ms("08:41:07"), 300)).toBe("08:41");
    expect(clockAt(ms("08:41:07"), 300, true)).toBe("08:41:07");
    expect(wallMinutes(ms("00:30"), 300)).toBe(30);
    expect(wallMinutes(ms("-1 23:59"), 300)).toBe(1439);
  });

  it("finds how many sorted values are at or before x", () => {
    expect(upperBound([1, 2, 2, 5], 0)).toBe(0);
    expect(upperBound([1, 2, 2, 5], 2)).toBe(3);
    expect(upperBound([1, 2, 2, 5], 9)).toBe(4);
    expect(upperBound([], 3)).toBe(0);
  });
});

describe("prepare", () => {
  it("spans the window and stops replay at now on today", () => {
    const p = prepare(livePayload());
    expect(p.offset).toBe(300);
    expect(p.start).toBe(ms("07:00"));
    expect(p.end).toBe(ms("22:30"));
    expect(p.last).toBe(ms("10:41:12"));
    expect(clampTime(p, ms("12:00"))).toBe(ms("10:41:12"));
    expect(clampTime(p, ms("05:00"))).toBe(ms("07:00"));
  });

  it("replays a past day to the end of its window", () => {
    const p = prepare(livePayload({ is_today: false, now: "2026-12-11T09:00:00+05:00" }));
    expect(p.last).toBe(ms("22:30"));
    // Everything of that day happened: the overdue moments of the open tasks too (5503 was done late).
    expect(p.events.filter((e) => e.kind === "task_overdue").map((e) => e.task!.id)).toEqual([5503, 5504, 5505, 5506]);
  });

  it("stretches today's axis when the clock runs past the window", () => {
    const p = prepare(livePayload({ now: at("23:10") }));
    expect(p.end).toBe(Date.parse("2026-12-11T00:00:00+05:00"));
    expect(p.last).toBe(ms("23:10"));
  });

  it("keeps nothing that hasn't happened yet", () => {
    const p = prepare(livePayload());
    expect(p.events.every((e) => e.at <= ms("10:41:12"))).toBe(true);
    // Due at 12:00 and 18:00: not overdue yet.
    expect(p.events.some((e) => e.key === "overdue:5505" || e.key === "overdue:5506")).toBe(false);
  });

  it("puts hour ticks on whole local hours", () => {
    const ticks = hourTicks(prepare(livePayload()));
    expect(clockAt(ticks[0]!, 300)).toBe("07:00");
    expect(clockAt(ticks.at(-1)!, 300)).toBe("22:00");
    expect(ticks).toHaveLength(16);
  });
});

describe("who is in", () => {
  it("counts a stay from its first second and not at its last", () => {
    const payload = livePayload();
    expect(ids(room(payload, ms("08:02:59"), 1).present)).toEqual([11]);
    expect(ids(room(payload, ms("08:03"), 1).present)).toEqual([11, 12]);
    expect(ids(room(payload, ms("10:14:59"), 1).present)).toEqual([11, 12, 13]);
    expect(ids(room(payload, ms("10:15"), 1).present)).toEqual([11, 12]);
  });

  it("keeps an open stay until now", () => {
    const r = room(livePayload(), ms("10:41:12"), 1);
    expect(r.present.map((seat) => seat.stay?.id)).toEqual([901, 902]);
    expect(r.present[0]!.since).toBe(ms("07:56:10"));
  });

  it("shows a night shift that crossed midnight until it ends", () => {
    const payload = livePayload();
    expect(ids(room(payload, ms("07:00"), 2).present)).toEqual([15]);
    expect(ids(room(payload, ms("08:04:59"), 2).present)).toEqual([15]);
    expect(ids(room(payload, ms("08:05"), 2).present)).toEqual([]);
    expect(room(payload, ms("08:05"), 2).left).toBe(1);
  });

  it("marks late arrivals and counts them once", () => {
    const s = snapshot(prepare(livePayload()), ms("10:41"));
    expect(s.totals.late).toBe(3);
    expect(s.rooms[0]!.late).toBe(2);
    expect(s.rooms[0]!.present.find((seat) => seat.person.id === 12)!.lateMin).toBe(3);
  });

  it("seats the expected who are not in: late first, then later shifts; never the absent", () => {
    const payload = livePayload();
    const early = room(payload, ms("08:30"), 1);
    // Malika starts at 09:00: a seat. Zarina's 14:00 shift is further than two hours: a line.
    expect(early.waiting.map((seat) => [seat.person.id, seat.state])).toEqual([[17, "upcoming"]]);
    expect(early.later).toEqual({ count: 1, first: ms("14:00") });
    const later = room(payload, ms("10:41"), 1);
    expect(later.waiting.map((seat) => [seat.person.id, seat.state])).toEqual([[17, "missing"]]);
    expect(later.waiting[0]!.lateMin).toBe(101);
    const noon = room(payload, ms("12:00"), 1);
    expect(noon.waiting.map((seat) => [seat.person.id, seat.state])).toEqual([
      [17, "missing"],
      [19, "upcoming"],
    ]);
    expect(noon.later).toBeNull();
    // Otabek is absent: no empty seat in the warehouse, a faded one instead.
    const warehouse = room(payload, ms("10:41"), 3);
    expect(warehouse.waiting).toEqual([]);
    expect(warehouse.absent.map((seat) => [seat.person.id, seat.state])).toEqual([[18, "absent"]]);
    expect(warehouse.expected).toBe(2);
    expect(room(payload, ms("10:41"), 1).absent).toEqual([]);
  });

  it("doesn't seat someone who came and left as missing", () => {
    // Sardor's shift runs to 17:00; he left at 10:15.
    const r = room(livePayload(), ms("10:30"), 1);
    expect(ids(r.waiting)).not.toContain(13);
    expect(r.left).toBe(1);
  });

  it("counts present over everyone expected or in", () => {
    const s = snapshot(prepare(livePayload()), ms("10:41"));
    expect(s.totals.present).toBe(4);
    // 9 people have shifts today (the night one included).
    expect(s.totals.expected).toBe(9);
    expect(s.totals.missing).toBe(1);
    expect(s.totals.absent).toBe(1);
  });
});

describe("presence curve", () => {
  it("counts who was in at every ten minutes of the axis", () => {
    const curve = presenceCurve(prepare(livePayload()));
    const at = (time: string) => curve.find((point) => point.at === ms(time))!.present;
    expect(curve[0]).toEqual({ at: ms("07:00"), present: 1 });
    expect(at("08:00")).toBe(2);
    expect(at("08:10")).toBe(2);
    expect(at("09:00")).toBe(5);
    expect(at("10:20")).toBe(4);
    expect(curve.at(-1)!.at).toBe(ms("22:30"));
  });
});

describe("absences", () => {
  it("seats the excused too, in the room of their shift, else of their record", () => {
    const base = livePayload();
    const payload = livePayload({
      attendance: { ...base.attendance!, absent: [{ person: 18, branch: 3, status: "absent" }, { person: 19, branch: null, status: "excused" }, { person: 99, branch: 2, status: "absent" }] },
      people: [...base.people, { id: 99, name: "Aziz Qosimov", short: "Aziz Q.", initials: "AQ", position: "Kassir", pharmacist: false, avatar: null }],
    });
    // Zarina's shift is at Asosiy; Aziz has no shift, his record says Chilonzor.
    expect(room(payload, ms("10:41"), 1).absent.map((seat) => [seat.person.id, seat.state])).toEqual([[19, "excused"]]);
    expect(room(payload, ms("10:41"), 2).absent.map((seat) => seat.person.id)).toEqual([99]);
    expect(room(payload, ms("10:41"), 2).expected).toBe(3);
    expect(room(payload, ms("10:41"), 1).later).toBeNull();
  });
});

describe("pharmacist coverage and hours", () => {
  it("flags an open pharmacy with nobody qualified in", () => {
    const payload = livePayload();
    // 08:05–08:12 Chilonzor (24 h) has nobody: the night pharmacist left, the day one is late.
    expect(room(payload, ms("08:06"), 2).covered).toBe(false);
    expect(room(payload, ms("08:12"), 2).covered).toBe(true);
    expect(snapshot(prepare(payload), ms("08:06")).totals.uncovered).toBe(1);
  });

  it("doesn't judge a closed pharmacy, a warehouse, or a company without pharmacist data", () => {
    const payload = livePayload();
    expect(room(payload, ms("07:30"), 1).covered).toBeNull();
    expect(room(payload, ms("10:00"), 3).covered).toBeNull();
    const noHr = livePayload({ people: livePayload().people.map((p) => ({ ...p, pharmacist: false })) });
    expect(room(noHr, ms("08:06"), 2).covered).toBeNull();
  });

  it("knows opening hours, overnight hours and round-the-clock branches", () => {
    const base = livePayload().branches[0]!;
    expect(openAt(base, ms("07:59"), 300)).toBe(false);
    expect(openAt(base, ms("08:00"), 300)).toBe(true);
    expect(openAt(base, ms("21:59"), 300)).toBe(true);
    expect(openAt(base, ms("22:00"), 300)).toBe(false);
    const night = { ...base, opens_at: "20:00", closes_at: "08:00" };
    expect(openAt(night, ms("23:00"), 300)).toBe(true);
    expect(openAt(night, ms("07:00"), 300)).toBe(true);
    expect(openAt(night, ms("12:00"), 300)).toBe(false);
    expect(openAt({ ...base, open_24h: true }, ms("03:00"), 300)).toBe(true);
    expect(openAt({ ...base, open_today: false }, ms("12:00"), 300)).toBe(false);
    expect(openAt({ ...base, opens_at: null }, ms("12:00"), 300)).toBeNull();
  });
});

describe("tasks", () => {
  it("turns overdue exactly at the due time", () => {
    const p = prepare(livePayload());
    const before = snapshot(p, ms("09:59:59")).rooms[1]!.tasks;
    const due = snapshot(p, ms("10:00")).rooms[1]!.tasks;
    expect(before).toEqual({ done: 0, open: 2, overdue: 0, total: 2 });
    expect(due).toEqual({ done: 0, open: 1, overdue: 1, total: 2 });
    expect(feed(p, ms("09:59:59")).some((e) => e.key === "overdue:5504")).toBe(false);
    expect(feed(p, ms("10:00"))[0]).toMatchObject({ kind: "task_overdue", key: "overdue:5504", bad: true });
  });

  it("counts a task finished late as overdue until it is done", () => {
    const p = prepare(livePayload());
    expect(snapshot(p, ms("09:01")).rooms[0]!.tasks).toMatchObject({ done: 1, overdue: 1 });
    expect(snapshot(p, ms("09:02")).rooms[0]!.tasks).toMatchObject({ done: 2, overdue: 0 });
    expect(snapshot(p, ms("10:41")).totals.tasks).toEqual({ done: 3, open: 2, overdue: 1, total: 6 });
  });

  it("counts what one person finished by a moment", () => {
    const p = prepare(livePayload());
    expect(tasksDoneBy(p, 12, ms("09:40"))).toBe(0);
    expect(tasksDoneBy(p, 12, ms("09:41"))).toBe(1);
  });
});

describe("readings and sales", () => {
  it("shows the latest reading per point and whether it is out of range", () => {
    const p = prepare(livePayload());
    const point = (t: number) => snapshot(p, t).rooms[1]!.readings[0]!;
    expect(point(ms("09:00")).reading).toBeNull();
    expect(point(ms("09:15"))).toMatchObject({ bad: true, reading: { value: 9.4 } });
    expect(point(ms("10:15"))).toMatchObject({ bad: false, reading: { value: 7.2 } });
    expect(snapshot(p, ms("09:15")).totals).toMatchObject({ readingsBad: 1, readingsTaken: 2, readingsTotal: 3 });
  });

  it("sums sales up to a moment and cuts the 15-minute series there", () => {
    const p = prepare(livePayload());
    const s = snapshot(p, ms("08:40"));
    expect(s.totals.salesSum).toBe(180000 + 320000 + 540000);
    expect(s.totals.salesCount).toBe(12);
    const asosiy = s.rooms[0]!.sales!;
    expect(asosiy.sum).toBe(860000);
    // 07:00, 07:15 … 08:30: seven slots so far, the last two with sales.
    expect(asosiy.series).toHaveLength(7);
    expect(asosiy.series.slice(-2)).toEqual([320000, 540000]);
  });

  it("announces each branch's first sale once", () => {
    const sales = prepare(livePayload()).events.filter((e) => e.kind === "first_sale");
    expect(sales.map((e) => [e.branch, clockAt(e.at, 300)])).toEqual([
      [2, "07:00"],
      [1, "08:15"],
    ]);
  });
});

describe("feed", () => {
  it("lists what happened up to t, newest first", () => {
    const p = prepare(livePayload());
    const items = feed(p, ms("08:12"));
    expect(items.map((e) => e.key)).toEqual(["in:905", "out:904", "in:902", "in:901", "sale:2", "in:904"]);
    expect(items[0]).toMatchObject({ kind: "late", bad: true, person: 16 });
    expect(items[1]).toMatchObject({ kind: "left", person: 15 });
  });

  it("limits, filters by branch and counts", () => {
    const p = prepare(livePayload());
    expect(feed(p, ms("10:41"), { limit: 3 })).toHaveLength(3);
    expect(feed(p, ms("10:41"), { branch: 3 }).map((e) => e.key)).toEqual(["reading:9:" + ms("09:30"), "in:906"]);
    expect(eventCount(p, ms("10:41"))).toBe(p.events.length);
    expect(eventCount(p, ms("10:41"), 3)).toBe(2);
  });

  it("buckets the day for the heat strip, with the bad share", () => {
    const p = prepare(livePayload());
    expect(p.density).toHaveLength(93);
    const nine = p.density.find((b) => b.start === ms("09:00"))!;
    // 09:00 reading, 09:02 late task done, 09:00 overdue of 5503 (due 09:00, done 09:02).
    expect(nine.count).toBe(3);
    expect(nine.bad).toBe(1);
    const tenTen = p.density.find((b) => b.start === ms("10:10"))!;
    expect(tenTen).toMatchObject({ count: 2, bad: 0 });
    expect(markers(p).filter((m) => m.kind === "overdue")).toHaveLength(2);
  });
});

describe("sections that are off", () => {
  it("draws nothing for null sections", () => {
    const p = prepare(livePayload({ attendance: null, tasks: null, readings: null, sales: null }));
    expect(p.attendance).toBe(false);
    expect(p.tasks).toBe(false);
    expect(p.readings).toBe(false);
    expect(p.sales).toBe(false);
    expect(p.events).toEqual([]);
    const s = snapshot(p, ms("10:00"));
    expect(s.rooms).toHaveLength(3);
    expect(s.rooms.every((r) => r.present.length === 0 && r.sales === null && r.covered === null && r.readings.length === 0)).toBe(true);
    expect(s.totals).toMatchObject({ present: 0, expected: 0, salesSum: 0, readingsTotal: 0 });
  });

  it("works on an empty company", () => {
    const p = prepare(
      livePayload({
        branches: [],
        people: [],
        attendance: { expected: [], stays: [], absent: [] },
        tasks: { items: [] },
        readings: { points: [], items: [] },
        sales: { currency: "UZS", buckets: [] },
      }),
    );
    expect(snapshot(p, ms("09:00")).rooms).toEqual([]);
    expect(feed(p, ms("09:00"))).toEqual([]);
  });
});

describe("one branch", () => {
  it("keeps only that branch's rooms, people, tasks, readings, sales and events", () => {
    const p = prepare(livePayload(), { branch: 2 });
    expect(p.branches.map((b) => b.id)).toEqual([2]);
    expect(p.events.every((e) => e.branch === 2)).toBe(true);
    const s = snapshot(p, ms("10:41"));
    expect(s.totals).toMatchObject({ present: 1, late: 1, tasks: { done: 0, open: 1, overdue: 1, total: 2 }, salesSum: 1840000, readingsTotal: 1 });
  });
});

describe("speed", () => {
  it("answers a busy day's moment fast enough to scrub at 60 fps", () => {
    const base = livePayload();
    const people = Array.from({ length: 60 }, (_, i) => ({ ...base.people[0]!, id: 100 + i, name: `Xodim ${i}` }));
    const branches = Array.from({ length: 6 }, (_, i) => ({ ...base.branches[0]!, id: 10 + i, name: `Filial ${i}` }));
    const stays = people.flatMap((person, i) =>
      Array.from({ length: 5 }, (_, k) => ({
        id: i * 10 + k,
        person: person.id,
        branch: 10 + (i % 6),
        in: new Date(ms("07:30") + (i + k * 90) * MINUTE).toISOString(),
        out: k === 4 ? null : new Date(ms("07:30") + (i + k * 90 + 80) * MINUTE).toISOString(),
        source: "face",
        late_min: i % 7 === 0 ? 5 : 0,
        status: k === 4 ? "open" : "closed",
      })),
    );
    const payload = livePayload({
      people,
      branches,
      attendance: { expected: people.map((p, i) => ({ person: p.id, branch: 10 + (i % 6), start: at("08:00"), end: at("20:00") })), stays, absent: [] },
      now: at("21:00"),
    });
    const p = prepare(payload);
    const started = performance.now();
    for (let i = 0; i < 600; i++) snapshot(p, p.start + ((p.last - p.start) * i) / 600);
    // 600 frames: ten seconds of scrubbing at 60 fps. Generous bound for a slow CI box.
    expect(performance.now() - started).toBeLessThan(1500);
  });
});
