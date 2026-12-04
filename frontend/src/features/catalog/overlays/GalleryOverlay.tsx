"use client";

import { useQuery } from "@tanstack/react-query";
import { Armchair, Car } from "lucide-react";
import Lightbox from "yet-another-react-lightbox";
import Captions from "yet-another-react-lightbox/plugins/captions";
import Thumbnails from "yet-another-react-lightbox/plugins/thumbnails";
import "yet-another-react-lightbox/styles.css";
import "yet-another-react-lightbox/plugins/captions.css";
import "yet-another-react-lightbox/plugins/thumbnails.css";

import { fetchVehicle } from "@/lib/api";
import { useUI } from "@/stores/ui-store";
import { closeOverlay, openGallery } from "../actions";

/** Photo gallery on `yet-another-react-lightbox` (library-first). Interior/exterior toggle lives in its toolbar. */
export function GalleryOverlay() {
  const overlay = useUI((s) => s.overlay);
  const open = overlay.kind === "gallery";
  const id = open ? overlay.ids[0] : undefined;
  const tab = overlay.tab ?? "interior";
  const { data: v } = useQuery({ queryKey: ["vehicle", id], queryFn: () => fetchVehicle(id!), enabled: !!id });

  const mine = (v?.images ?? []).filter((i) => i.kind === tab);
  const real = mine.filter((i) => i.source !== "placeholder");
  const slides = (real.length ? real : mine).map((i) => ({
    src: i.url,
    title: i.source === "placeholder" ? `No ${tab} photos for this model yet` : `${v?.make} ${v?.model} · ${tab}`,
    description:
      i.source === "placeholder"
        ? "Ask Ava about the exterior photos or request a callback."
        : `Representative image of this model · Photo: ${i.author ?? "unknown"}${i.licence ? ` · ${i.licence}` : ""}`,
  }));
  const other = tab === "interior" ? "exterior" : "interior";

  return (
    <Lightbox
      open={open}
      close={closeOverlay}
      slides={slides}
      plugins={[Captions, Thumbnails]}
      captions={{ descriptionTextAlign: "center" }}
      carousel={{ finite: slides.length <= 1 }}
      styles={{ container: { backgroundColor: "rgba(6, 14, 13, 0.94)" } }}
      toolbar={{
        buttons: [
          <button
            key="tab"
            type="button"
            className="yarl__button inline-flex items-center gap-2 !px-3 text-sm"
            onClick={() => id && openGallery(id, other)}
            aria-label={`Show ${other} photos`}
          >
            {other === "interior" ? <Armchair className="h-4 w-4" /> : <Car className="h-4 w-4" />}
            {other === "interior" ? "Interior" : "Exterior"}
          </button>,
          "close",
        ],
      }}
    />
  );
}
