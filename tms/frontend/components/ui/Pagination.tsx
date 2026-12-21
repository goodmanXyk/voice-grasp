import { ChevronLeft, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";

export function Pagination({
  page,
  totalPages,
  total,
  pageSize,
  onChange,
}: {
  page: number;
  totalPages: number;
  total: number;
  pageSize: number;
  onChange: (page: number) => void;
}) {
  if (totalPages <= 1) {
    return (
      <div className="flex items-center justify-between px-5 py-3.5 text-xs text-muted">
        <span>共 {total} 条</span>
      </div>
    );
  }
  const pages: number[] = [];
  for (let i = 1; i <= totalPages; i++) {
    if (i === 1 || i === totalPages || Math.abs(i - page) <= 1) pages.push(i);
  }
  const items: (number | "...")[] = [];
  pages.forEach((p, idx) => {
    if (idx > 0 && p - pages[idx - 1] > 1) items.push("...");
    items.push(p);
  });
  return (
    <div className="flex items-center justify-between px-5 py-3.5 text-xs">
      <span className="text-muted">共 {total} 条 · 第 {page}/{totalPages} 页</span>
      <div className="flex items-center gap-1.5">
        <button
          disabled={page <= 1}
          onClick={() => onChange(page - 1)}
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/10 text-muted transition-colors hover:bg-white/5 disabled:opacity-40"
        >
          <ChevronLeft className="h-4 w-4" />
        </button>
        {items.map((it, i) =>
          it === "..." ? (
            <span key={`e${i}`} className="px-1 text-muted">…</span>
          ) : (
            <button
              key={it}
              onClick={() => onChange(it)}
              className={cn(
                "h-8 min-w-8 rounded-lg border px-2 text-[13px] font-medium transition-colors",
                it === page
                  ? "border-white/20 bg-white text-black"
                  : "border-white/10 text-muted hover:bg-white/5",
              )}
            >
              {it}
            </button>
          ),
        )}
        <button
          disabled={page >= totalPages}
          onClick={() => onChange(page + 1)}
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/10 text-muted transition-colors hover:bg-white/5 disabled:opacity-40"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}