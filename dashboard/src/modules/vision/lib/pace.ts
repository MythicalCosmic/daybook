/**
 * How often the live view asks Daybook for things, in one place to tune (milliseconds). Every
 * request here also costs the pharmacy's box: a picture asked for (`frame/`) is a JPEG it has to
 * upload, a video asked for (`video/`, `videos/`) keeps it encoding and sending.
 *
 * Pictures (`frame/`, docs/KOZ.md §6.3) are asked only for pictures on screen and only while they
 * show no video. A 25-camera wall of pictures at 500 ms would be ~50 requests a second per viewer
 * and 25 JPEGs twice a second from the pharmacy's uplink, so beside a wall that plays video (a tile
 * refused for the budget, or beyond the 12/6 that play video) a picture comes every second, every
 * two on a phone. A wall where no tile can play video (a 0.3 box) keeps the 500 ms.
 */
export const PACE = {
  /** A picture alone: the camera in focus, the TV's big frame, a wall without video. */
  picture: 500,
  /** A wall tile showing pictures while other tiles of the same wall play video. */
  pictureBesideVideo: 1_000,
  pictureBesideVideoPhone: 2_000,
  /** The small pictures on the focus view's rail. */
  rail: 1_500,
  /** The TV's "All cameras" wall. */
  tvWall: 1_000,

  /** The wall's one `POST videos/` (§13.4a): its rhythm, … */
  wallAsk: 2_000,
  /** …never two closer than this, … */
  wallMinGap: 500,
  /** …pictures that come on screen together in one ask… */
  wallDebounce: 50,
  /** …every camera refused for a reason that lasts (a 0.3 box, a box offline)… */
  wallLasting: 10_000,
  /** …a failed ask, and a server without the endpoint. */
  wallError: 5_000,
  wallMissing: 30_000,

  /** The big picture's `video/?q=hd` (§13.4): while its video plays with the boxes drawn in, … */
  feed: 2_000,
  /** …for a 0.3 box's boxes, drawn over its video, … */
  feedMeta: 500,
  /** …when the budget is spent (it may free up), the box offline, no video at all, an error. */
  feedBudget: 2_000,
  feedOffline: 5_000,
  feedNone: 15_000,
  feedError: 3_000,
} as const;
