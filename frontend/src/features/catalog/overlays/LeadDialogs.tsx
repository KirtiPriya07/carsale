"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, Phone } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { keepChatFocus } from "./focus";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { assistant } from "@/features/assistant/controller";
import { type LeadInput, fetchVehicle, money, postLead } from "@/lib/api";
import { useUI } from "@/stores/ui-store";
import { closeOverlay } from "../actions";

function LeadForm({ kind, vehicleId, cta }: { kind: LeadInput["kind"]; vehicleId?: string; cta: string }) {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [when, setWhen] = useState("Any time");
  const [consent, setConsent] = useState(false);
  const m = useMutation({
    mutationFn: async () => {
      const s = assistant.session;
      if (!s) throw new Error("Start a conversation with Ava first so the team has the context.");
      await postLead(s.id, s.token, { kind, vehicle_id: vehicleId, name: name.trim(), phone: phone.trim(), preferred_time: when, consent });
    },
  });
  const valid = name.trim().length > 0 && /^[+0-9 ()-]{7,20}$/.test(phone.trim()) && consent;

  if (m.isSuccess)
    return (
      <div className="flex items-center gap-3 rounded-2xl bg-brand/15 p-4 text-ink" role="status">
        <Check className="h-5 w-5 text-brand" />
        Thanks {name.split(" ")[0]}! Our team will call you{when === "Any time" ? "" : ` (${when.toLowerCase()})`}.
      </div>
    );
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (valid) m.mutate();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${kind}-name`}>Your name</Label>
          <Input id={`${kind}-name`} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} className="rounded-xl border-line bg-surface" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${kind}-phone`}>Phone</Label>
          <Input id={`${kind}-phone`} value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel" autoComplete="tel" maxLength={20} className="rounded-xl border-line bg-surface" />
        </div>
      </div>
      <div className="space-y-1.5">
        <Label>Best time to call</Label>
        <Select value={when} onValueChange={setWhen}>
          <SelectTrigger className="rounded-xl border-line bg-surface">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {["Any time", "Morning", "Afternoon", "Evening"].map((t) => (
              <SelectItem key={t} value={t}>
                {t}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <label className="flex items-start gap-2 text-sm text-ink-2">
        <Checkbox checked={consent} onCheckedChange={(c) => setConsent(c === true)} className="mt-0.5" />
        I agree to Ava Motors contacting me about this enquiry and storing my details for 30 days.
      </label>
      {m.isError && <p className="text-sm text-red-600" role="alert">{(m.error as Error).message}</p>}
      <Button type="submit" disabled={!valid || m.isPending} className="w-full rounded-full bg-brand text-brand-ink hover:bg-brand/90">
        <Phone /> {m.isPending ? "Sending…" : cta}
      </Button>
    </form>
  );
}

export function SelectionDialog() {
  const overlay = useUI((s) => s.overlay);
  const open = overlay.kind === "selection";
  const id = open ? overlay.ids[0] : undefined;
  const { data: v } = useQuery({ queryKey: ["vehicle", id], queryFn: () => fetchVehicle(id!), enabled: !!id });
  const f = overlay.finance;
  return (
    <Dialog open={open} onOpenChange={(o) => !o && closeOverlay()}>
      <DialogContent onOpenAutoFocus={keepChatFocus} className="max-h-[92dvh] max-w-xl overflow-y-auto rounded-[22px] border-line bg-bg p-6 text-ink">
        <DialogTitle className="font-display text-2xl">{v ? `Great choice: ${v.make} ${v.model}` : "Your choice"}</DialogTitle>
        <DialogDescription className="text-ink-2">{v?.variant}</DialogDescription>
        {f && (
          <div className="rounded-2xl border border-line bg-surface p-4">
            <p className="text-xs uppercase tracking-wide text-ink-3">{f.label}</p>
            <p className="font-display text-3xl tabular-nums">{money(f.monthly_gbp)}<span className="text-base text-ink-2"> / month</span></p>
            <p className="mt-1 text-sm text-ink-2">
              {money(f.deposit_gbp)} deposit · {f.term_months} months · {f.apr_percent}% APR · {money(f.total_payable_gbp)} total payable
            </p>
            <p className="mt-2 text-xs text-ink-3">{f.disclaimer}</p>
          </div>
        )}
        <LeadForm kind="reserve" vehicleId={id} cta="Request a callback to reserve" />
      </DialogContent>
    </Dialog>
  );
}

export function HandoffDialog() {
  const overlay = useUI((s) => s.overlay);
  const open = overlay.kind === "handoff";
  return (
    <Dialog open={open} onOpenChange={(o) => !o && closeOverlay()}>
      <DialogContent onOpenAutoFocus={keepChatFocus} className="max-w-lg rounded-[22px] border-line bg-bg p-6 text-ink">
        <DialogTitle className="font-display text-2xl">Talk to our team</DialogTitle>
        <DialogDescription className="text-ink-2">{overlay.reason ?? "Leave your number and someone will call you back."}</DialogDescription>
        <LeadForm kind="handoff" vehicleId={overlay.ids[0]} cta="Request a callback" />
      </DialogContent>
    </Dialog>
  );
}
