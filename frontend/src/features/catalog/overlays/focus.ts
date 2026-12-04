import { useUI } from "@/stores/ui-store";

/** A dialog the ASSISTANT opened must not pull the cursor out of the buyer's chat box. */
export function keepChatFocus(e: Event): void {
  const typing = document.activeElement?.matches('input[aria-label="Message to Ava"]');
  if (typing && useUI.getState().driver === "agent") e.preventDefault();
}
