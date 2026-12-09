/**
 * Every lazily loaded piece of Jonli behind one import, so the registry (part of the first bundle)
 * carries a single `import("./lazy")` instead of each chunk's preload list.
 */
export const pages = {
  board: () => import("./pages/LivePage.vue"),
};
