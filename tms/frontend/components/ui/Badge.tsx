import { cn } from "@/lib/utils";

export type Tone = "green" | "red" | "blue" | "gray" | "neutral" | "amber";

const toneCls: Record<Tone, string> = {
  green: "bg-emerald-500/15 text-emerald-300 border-emerald-500/25",
  red: "bg-red-500/15 text-red-400 border-red-500/25",
  blue: "bg-[#0285ff]/15 text-[#7cb8ff] border-[#0285ff]/25",
  amber: "bg-amber-500/15 text-amber-300 border-amber-500/25",
  gray: "bg-white/[0.06] text-muted border-white/10",
  neutral: "bg-white/[0.04] text-muted border-line",
};

const dotCls: Record<Tone, string> = {
  green: "bg-emerald-400",
  red: "bg-red-400",
  blue: "bg-[#7cb8ff]",
  amber: "bg-amber-400",
  gray: "bg-white/30",
  neutral: "bg-white/20",
};

export function Badge({
  tone = "neutral",
  children,
  dot = false,
  className,
}: {
  tone?: Tone;
  children: React.ReactNode;
  dot?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium",
        toneCls[tone],
        className,
      )}
    >
      {dot && <span className={cn("h-1.5 w-1.5 rounded-full", dotCls[tone])} />}
      {children}
    </span>
  );
}