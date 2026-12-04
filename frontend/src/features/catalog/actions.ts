"use client";

/**
 * Manual (user) actions. Each updates the local store immediately (instant, works with no AI at all) AND, when a
 * voice session is live, tells the server via ui.event so the model's [screen] note stays truthful and manual
 * actions win over in-flight agent actions (UI Protocol rule 5).
 */
import { useUI } from "@/stores/ui-store";
import { assistant } from "@/features/assistant/controller";
import type { SearchDelta } from "./search";

const ui = () => useUI.getState();

export const openDetail = (id: string) => {
  ui().openDetail(id);
  assistant.uiEvent("click_vehicle", { id });
};
export const closeOverlay = () => {
  ui().closeOverlay();
  assistant.uiEvent("close_overlay");
};
export const openCompare = (ids: string[]) => {
  ui().openCompare(ids);
  assistant.uiEvent("open_compare", { ids });
};
export const openGallery = (id: string, tab: "interior" | "exterior" = "interior") => {
  ui().openGallery(id, tab);
  assistant.uiEvent("open_gallery", { id, tab });
};
export const toggleShortlist = (id: string) => {
  ui().toggleShortlist(id);
  assistant.uiEvent("shortlist_toggle", { id });
};
export const acceptSuggestion = () => {
  const accepted = ui().acceptSuggestion();
  if (!accepted) return;
  assistant.uiEvent("suggestion_accept");
  // an offer made here (the focus veto) is unknown to the server: report what is now open as well
  const { kind, ids, tab } = ui().overlay;
  if (accepted.local && kind === "detail") assistant.uiEvent("click_vehicle", { id: ids[0] });
  if (accepted.local && kind === "compare") assistant.uiEvent("open_compare", { ids });
  if (accepted.local && kind === "gallery") assistant.uiEvent("open_gallery", { id: ids[0], tab: tab ?? "interior" });
};
export const dismissSuggestion = () => {
  ui().dismissSuggestion();
  assistant.uiEvent("suggestion_dismiss");
};

/** A filter control was used. Live: the server searches. Otherwise the catalogue query follows the store. */
export function changeSearch(delta: SearchDelta) {
  ui().changeSearch(delta, assistant.search(delta));
}
