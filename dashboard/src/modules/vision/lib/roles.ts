/**
 * The role a camera's name suggests (docs/KOZ.md §4; the server's `apps/vision/roles.py`), in
 * Uzbek, Russian or English, any case: "Kassa 2" is a counter, "Kirish" the entrance, "Zal" the
 * sales floor, "Sklad" the storeroom. A word (a run of letters) matches a role when it begins with
 * one of the role's stems; the roles are tried in the order storeroom, counter, entrance, floor and
 * the first that matches wins, so "sklad kirish" (the storeroom's door) is the storeroom. The server
 * does the same for `POST cameras/suggest-roles/`; the dashboard uses it to say beforehand how many
 * cameras that would set up.
 */
import type { Camera, CameraRole } from "../types";

const STEMS: ReadonlyArray<[CameraRole, readonly string[]]> = [
  ["storeroom", ["sklad", "ombor", "склад", "storeroom", "storage", "stock", "warehouse"]],
  ["counter", ["kassa", "касс", "cash", "till", "counter", "prilavka", "прилав"]],
  ["entrance", ["kirish", "eshik", "vxod", "вход", "entr", "door"]],
  ["floor", ["zal", "sotuv", "savdo", "parf", "зал", "hall", "floor", "shop"]],
];

/** The role a name suggests, or "other". */
export function suggestRole(name: string): CameraRole {
  const words = (name.match(/[\p{L}\p{M}]+/gu) ?? []).map((word) => word.toLowerCase());
  for (const [role, stems] of STEMS) {
    if (words.some((word) => stems.some((stem) => word.startsWith(stem)))) return role;
  }
  return "other";
}

/** The cameras still without a role whose name suggests one, with that role. */
export function suggestedRoles(cameras: readonly Camera[]): Array<{ camera: Camera; role: CameraRole }> {
  return cameras.flatMap((camera) => {
    if (camera.role !== "other") return [];
    const role = suggestRole(camera.name);
    return role === "other" ? [] : [{ camera, role }];
  });
}
