import type { VehicleCard } from "@/lib/protocol";

type Car = Pick<VehicleCard, "id" | "make" | "model">;

const TAG = /\[(?:screen|context|note|tool|system)\b[^\]]*\]\s*/gi;
const BRACKETED_IDS = /\s*\(\s*V\d{3}(?:\s*(?:,|and|&)\s*V\d{3})*\s*\)/g;
const ID_BEFORE_DESCRIPTION = /\bV\d{3},\s+(?=(?:a|an|the)\b)/g;
const ID = /\bV\d{3}\b/g;

/** A reply as the buyer should read it. The prompt forbids internal notes and ids; this is the code backstop. */
export function cleanReply(text: string, cars: readonly Car[]): string {
  return text
    .replace(TAG, "")
    .replace(BRACKETED_IDS, "")
    .replace(ID_BEFORE_DESCRIPTION, "")
    .replace(ID, (id) => {
      const car = cars.find((c) => c.id === id);
      return car ? `the ${car.make} ${car.model}` : "that car";
    })
    .replace(/\*\*/g, "")
    .trim();
}

/** Is the reply talking about one of the cars on screen? */
export function mentionsCar(text: string, cars: readonly Car[]): boolean {
  const said = text.toLowerCase();
  return cars.some((c) => said.includes(c.id.toLowerCase()) || said.includes(`${c.make} ${c.model}`.toLowerCase()));
}
