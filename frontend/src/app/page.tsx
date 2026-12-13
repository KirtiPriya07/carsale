import { Storefront } from "@/features/Storefront";
import { WakeGate } from "@/features/wake/WakeGate";

/** Server component: static shell only. All interactive/real-time behaviour is client-side (ADR-0027). */
export default function Home() {
  return (
    <WakeGate>
      <Storefront />
    </WakeGate>
  );
}
