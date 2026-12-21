import { format, formatDistanceToNow } from "date-fns";
import { zhCN } from "date-fns/locale";

export function fmtDateTime(value?: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  return format(d, "yyyy-MM-dd HH:mm");
}

export function fmtRelative(value?: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  try {
    return formatDistanceToNow(d, { addSuffix: true, locale: zhCN });
  } catch {
    return fmtDateTime(value);
  }
}