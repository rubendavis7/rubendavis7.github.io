import { Info } from "lucide-react";
import { DEMO_BANNER_TEXT, isDemoMode } from "@/lib/demo-mode";
import { cx } from "./ui";

/** Preview notice. Renders nothing once LIVE_INTAKE=true. Server component only. */
export function DemoBanner({ className }: { className?: string }) {
  if (!isDemoMode()) return null;
  return (
    <p
      role="note"
      data-testid="demo-banner"
      className={cx(
        "flex items-start gap-3 rounded-2xl border-2 border-amber-300 bg-amber-100 p-4 text-base font-bold text-amber-950",
        className,
      )}
    >
      <Info className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
      {DEMO_BANNER_TEXT}
    </p>
  );
}
