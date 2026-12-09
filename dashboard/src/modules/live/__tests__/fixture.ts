/**
 * A hand-written day of a small pharmacy chain, following the `GET live/` contract: two pharmacies
 * (one open round the clock) and a warehouse, a night shift that crosses midnight, a late arrival,
 * someone who left, someone not in yet, someone absent, a later shift, tasks done / overdue / open,
 * one fridge out of range and sales in two branches. "Now" is 10:41:12 in Tashkent (+05:00).
 */
import type { LivePayload } from "../types";

export const DAY = "2026-12-10";
/** "08:00" → "2026-12-10T08:00:00+05:00"; "-1 20:00" is the day before. */
export const at = (time: string): string => {
  if (time.startsWith("-1 ")) return `2026-12-09T${time.slice(3)}:00+05:00`;
  return `${DAY}T${time.length === 5 ? `${time}:00` : time}+05:00`;
};
export const ms = (time: string): number => Date.parse(at(time));

export function livePayload(overrides: Partial<LivePayload> = {}): LivePayload {
  return {
    date: DAY,
    is_today: true,
    now: at("10:41:12"),
    timezone: "Asia/Tashkent",
    window: { start: at("07:00"), end: at("22:30") },
    company: { id: 1, name: "Shifo Dorixona" },
    branches: [
      { id: 1, name: "Asosiy", code: "A1", kind: "pharmacy", opens_at: "08:00", closes_at: "22:00", open_24h: false, open_today: true, address: "Amir Temur 12", lat: 41.311, lng: 69.279 },
      { id: 2, name: "Chilonzor", code: "C2", kind: "pharmacy", opens_at: null, closes_at: null, open_24h: true, open_today: true, address: "Bunyodkor 5", lat: null, lng: null },
      { id: 3, name: "Ombor", code: "W1", kind: "warehouse", opens_at: "09:00", closes_at: "18:00", open_24h: false, open_today: true, address: "Sergeli 3", lat: null, lng: null },
    ],
    people: [
      { id: 11, name: "Dilnoza Karimova", short: "Dilnoza K.", initials: "DK", position: "Provizor", pharmacist: true, avatar: null },
      { id: 12, name: "Muslima Rahimova", short: "Muslima R.", initials: "MR", position: "Farmatsevt", pharmacist: true, avatar: null },
      { id: 13, name: "Sardor Aliyev", short: "Sardor A.", initials: "SA", position: "Kassir", pharmacist: false, avatar: null },
      { id: 14, name: "Jasur Tursunov", short: "Jasur T.", initials: "JT", position: "Omborchi", pharmacist: false, avatar: null },
      { id: 15, name: "Nodira Xasanova", short: "Nodira X.", initials: "NX", position: "Farmatsevt", pharmacist: true, avatar: null },
      { id: 16, name: "Bekzod Ergashev", short: "Bekzod E.", initials: "BE", position: "Farmatsevt", pharmacist: true, avatar: null },
      { id: 17, name: "Malika Yusupova", short: "Malika Y.", initials: "MY", position: "Kassir", pharmacist: false, avatar: null },
      { id: 18, name: "Otabek Nazarov", short: "Otabek N.", initials: "ON", position: "Omborchi", pharmacist: false, avatar: null },
      { id: 19, name: "Zarina Qodirova", short: "Zarina Q.", initials: "ZQ", position: "Farmatsevt", pharmacist: true, avatar: null },
    ],
    attendance: {
      expected: [
        { person: 15, branch: 2, start: at("-1 20:00"), end: at("08:00") },
        { person: 11, branch: 1, start: at("08:00"), end: at("20:00") },
        { person: 12, branch: 1, start: at("08:00"), end: at("20:00") },
        { person: 13, branch: 1, start: at("08:00"), end: at("17:00") },
        { person: 16, branch: 2, start: at("08:00"), end: at("20:00") },
        { person: 17, branch: 1, start: at("09:00"), end: at("18:00") },
        { person: 14, branch: 3, start: at("09:00"), end: at("18:00") },
        { person: 18, branch: 3, start: at("09:00"), end: at("18:00") },
        { person: 19, branch: 1, start: at("14:00"), end: at("22:00") },
      ],
      stays: [
        { id: 904, person: 15, branch: 2, in: at("-1 19:52"), out: at("08:05"), source: "face", late_min: 0, status: "closed" },
        { id: 901, person: 11, branch: 1, in: at("07:56:10"), out: null, source: "face", late_min: 0, status: "open" },
        { id: 902, person: 12, branch: 1, in: at("08:03"), out: null, source: "face", late_min: 3, status: "open" },
        { id: 905, person: 16, branch: 2, in: at("08:12"), out: null, source: "face", late_min: 12, status: "open" },
        { id: 903, person: 13, branch: 1, in: at("08:20"), out: at("10:15"), source: "bot", late_min: 20, status: "closed" },
        { id: 906, person: 14, branch: 3, in: at("08:55"), out: null, source: "face", late_min: 0, status: "open" },
      ],
      absent: [{ person: 18, branch: 3, status: "absent" }],
    },
    tasks: {
      items: [
        { id: 5502, title: "Kassani ochish", branch: 1, person: 13, due: at("08:30"), done: at("08:24"), status: "done", late: false, proof: "photo" },
        { id: 5503, title: "Muzlatgich haroratini yozish", branch: 1, person: 11, due: at("09:00"), done: at("09:02"), status: "done", late: true, proof: "reading" },
        { id: 5501, title: "Polkalar hisoboti", branch: 1, person: 12, due: at("10:00"), done: at("09:41"), status: "done", late: false, proof: "photo" },
        { id: 5504, title: "Muddati yaqin dorilarni ajratish", branch: 2, person: 16, due: at("10:00"), done: null, status: "in_progress", late: true, proof: null },
        { id: 5505, title: "Kirim hujjatlarini tekshirish", branch: 3, person: 14, due: at("12:00"), done: null, status: "new", late: false, proof: null },
        { id: 5506, title: "Tozalik tekshiruvi", branch: 2, person: 16, due: at("18:00"), done: null, status: "new", late: false, proof: null },
      ],
    },
    readings: {
      points: [
        { id: 7, name: "Muzlatgich 1", branch: 1, unit: "°C", min: 2, max: 8 },
        { id: 8, name: "Muzlatgich 2", branch: 2, unit: "°C", min: 2, max: 8 },
        { id: 9, name: "Xona harorati", branch: 3, unit: "°C", min: 15, max: 25 },
      ],
      items: [
        { point: 7, at: at("09:00"), value: 5.1, ok: true, person: 11 },
        { point: 8, at: at("09:10"), value: 9.4, ok: false, person: 16 },
        { point: 9, at: at("09:30"), value: 21, ok: true, person: 14 },
        { point: 8, at: at("10:10"), value: 7.2, ok: true, person: 16 },
      ],
    },
    sales: {
      currency: "UZS",
      buckets: [
        { branch: 2, at: at("07:00"), amount: "180000.00", count: 2 },
        { branch: 1, at: at("08:15"), amount: "320000.00", count: 4 },
        { branch: 1, at: at("08:30"), amount: "540000.00", count: 6 },
        { branch: 2, at: at("09:00"), amount: "1250000.00", count: 14 },
        { branch: 1, at: at("09:45"), amount: "800000.00", count: 9 },
        { branch: 2, at: at("10:30"), amount: "410000.00", count: 3 },
      ],
    },
    ...overrides,
  };
}
