import { Storefront } from "@/features/Storefront";

/** Server component: static shell only. All interactive/real-time behaviour is client-side (ADR-0027). */
export default function Home() {
  return <Storefront />;
}
