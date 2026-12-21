import { cn } from "@/lib/utils";

export type StatTone = "blue" | "green" | "red" | "amber" | "violet" | "neutral";

const tones: Record<StatTone, { chip: string; value: string }> = {
  blue: { chip: "bg-[#0285ff]/15 text-[#7cb8ff]", value: "text-[#7cb8ff]" },
  green: { chip: "bg-emerald-500/15 text-emerald-400", value: "text-emerald-400" },
  red: { chip: "bg-red-500/15 text-red-400", value: "text-red-400" },
  amber: { chip: "bg-amber-500/15 text-amber-300", value: "text-amber-300" },
  violet: { chip: "bg-violet-500/15 text-violet-300", value: "text-violet-300" },
  neutral: { chip: "bg-white/[0.06] text-muted", value: "text-ink" },
};

export function StatCard({
  label,
  value,
  hint,
  icon,
  tone = "neutral",
  onClick,
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon: React.ReactNode;
  tone?: StatTone;
  onClick?: () => void;
}) {
  const t = tones[tone];
  return (
    <div
      onClick={onClick}
      className={cn(
        "group rounded-card border border-line bg-surface p-5 transition-shadow duration-150",
        onClick && "cursor-pointer hover:shadow-soft",
      )}
    >
      <div className="flex items-start justify-between">
        <div className="min-w-0">
          <p className="truncate text-sm text-muted">{label}</p>
          <p className={cn("mt-2 text-3xl font-semibold leading-none tracking-tight", t.value)}>
            {value}
          </p>
          {hint && <p className="mt-2 text-xs text-muted">{hint}</p>}
        </div>
        <div className={cn("flex h-10 w-10 shrink-0 items-center justify-center rounded-full transition-transform duration-200 group-hover:scale-110", t.chip)}>
          {icon}
        </div>
      </div>
    </div>
  );
}