import { Inbox } from "lucide-react";

export function EmptyState({
  title = "暂无数据",
  description = "创建第一条数据后，将在这里展示",
}: {
  title?: string;
  description?: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center py-16 text-center">
      <div className="flex h-14 w-14 items-center justify-center rounded-full bg-white/[0.06] text-muted">
        <Inbox className="h-6 w-6" />
      </div>
      <p className="mt-4 text-sm font-medium text-ink">{title}</p>
      <p className="mt-1 text-[13px] text-muted">{description}</p>
    </div>
  );
}