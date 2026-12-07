// Which clusters get one of the cluster colors.
//
// Colors follow the cluster, not the time range on screen: the clusters with the most events in the last
// COLOR_WINDOW_DAYS get them, whatever range the page shows, so switching ranges never repaints a cluster.
// A rolling window (not all time) lets an old incident's cluster give its color back once it stops firing.
// Among the chosen clusters, colors go in creation order (lowest id first), so two of them trading places
// in size keep their colors: a color only moves when a cluster enters or leaves the chosen set.
// Every other cluster is "Other clusters"; events in no cluster are "Not in a cluster".

export const COLOR_WINDOW_DAYS = 30;

// A cluster as the API lists it for a time range (only the fields this needs).
export interface ClusterCount {
  id: number;    // also its creation order: ids are assigned as clusters form
  count: number; // its events in the window
}

// windowClusters: the signal's clusters with their event counts in the window.
// slots: how many colors there are. Returns a Map of cluster id -> color index (0 .. slots - 1).
export function clusterColorSlots(windowClusters: readonly ClusterCount[], slots: number): Map<number, number> {
  const chosen = [...windowClusters]
    .sort((a, b) => b.count - a.count || a.id - b.id) // biggest first; equal sizes: older first
    .slice(0, slots)
    .sort((a, b) => a.id - b.id);                     // then creation order decides who gets which color
  return new Map(chosen.map((c, i) => [c.id, i]));
}
