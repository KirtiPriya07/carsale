/** Buyer-facing wording for the tool running right now. */
const LABELS: Record<string, string> = {
  update_search: "Searching the stock",
  get_vehicle_details: "Looking up that car",
  compare_vehicles: "Comparing",
  show_gallery: "Fetching photos",
  focus_vehicle: "Finding it on screen",
  update_buyer_profile: "Noting your preferences",
  select_vehicle: "Working out an example",
  request_human_handoff: "Opening the callback form",
  close_view: "Back to the results",
  shortlist_add: "Saving to your shortlist",
  shortlist_remove: "Updating your shortlist",
};

export const activityLabel = (name: string): string => `${LABELS[name] ?? "Working on it"}…`;
