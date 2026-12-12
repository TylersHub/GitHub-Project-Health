import { MagicCard } from "@/components/magic/MagicCard";
import { cn } from "@/lib/utils";

export function Panel({ className, children }: { className?: string; children: React.ReactNode }) {
  return <MagicCard className={cn("h-full", className)}><div className="p-5 sm:p-6">{children}</div></MagicCard>;
}

export function SectionTitle({ title, note }: { title: string; note?: React.ReactNode }) {
  return (
    <div className="mb-4">
      <h3 className="text-[17px] font-semibold leading-snug">{title}</h3>
      {note && <p className="mt-1 max-w-[62ch] text-[14px] text-muted">{note}</p>}
    </div>
  );
}
