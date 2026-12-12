import { ArrowDown, ArrowUp, Search } from "lucide-react";
import { useMemo, useState } from "react";
import type { StudyRepo } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Panel } from "@/components/ui/panel";
import { StudyStrip } from "@/components/StudyStrip";
import { cn, fixed, pct } from "@/lib/utils";

type Key = "repository" | "unanswered" | "days_since_last_commit" | "human_contributors" | "model_b";
const COLUMNS: { key: Key; label: string; render: (r: StudyRepo) => React.ReactNode; num?: boolean }[] = [
  { key: "repository", label: "Repository", render: (r) => r.repository },
  { key: "unanswered", label: "Unanswered", render: (r) => pct(r.unanswered), num: true },
  { key: "days_since_last_commit", label: "Days since code", render: (r) => fixed(r.days_since_last_commit, 0), num: true },
  { key: "human_contributors", label: "People", render: (r) => fixed(r.human_contributors, 0), num: true },
  { key: "model_b", label: "Model B score", render: (r) => (r.in_development_set ? fixed(r.model_b) : "training only"), num: true },
];

export function StudyExplorer({ repos }: { repos: StudyRepo[] }) {
  const [query, setQuery] = useState("");
  const [onlyNeglected, setOnlyNeglected] = useState(false);
  const [sort, setSort] = useState<{ key: Key; desc: boolean }>({ key: "model_b", desc: true });
  const [selected, setSelected] = useState<StudyRepo | null>(null);
  const [limit, setLimit] = useState(15);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = repos.filter((r) => (!q || r.repository.toLowerCase().includes(q)) && (!onlyNeglected || r.neglected));
    return [...filtered].sort((a, b) => {
      const av = a[sort.key] ?? -1, bv = b[sort.key] ?? -1;
      const cmp = typeof av === "string" ? String(av).localeCompare(String(bv)) : Number(av) - Number(bv);
      return sort.desc ? -cmp : cmp;
    });
  }, [repos, query, onlyNeglected, sort]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-4">
        <label className="relative flex-1 min-w-[240px]">
          <span className="sr-only">Search the study repositories</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search 250 study repositories"
            className="h-11 w-full rounded-full border border-rule bg-surface/70 pl-10 pr-4 text-[15px] placeholder:text-muted focus:border-brand focus:outline-none" />
        </label>
        <label className="inline-flex cursor-pointer items-center gap-2 text-[15px]">
          <input type="checkbox" checked={onlyNeglected} onChange={(e) => setOnlyNeglected(e.target.checked)} className="h-4 w-4 accent-[rgb(var(--waiting))]" />
          Only neglected
        </label>
        <span className="text-[14px] text-muted tabular">{rows.length} shown</span>
      </div>

      {selected && selected.unanswered !== null && (
        <Panel>
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <h3 className="font-display text-[22px] font-bold">{selected.repository}</h3>
            <Badge tone={selected.neglected ? "waiting" : "answered"}>{selected.neglected ? "Neglected" : "Not neglected"}</Badge>
          </div>
          <StudyStrip repos={repos} highlight={selected.unanswered} label={selected.repository} />
          <p className="mt-3 text-[14px] text-muted">
            Model A {selected.in_development_set ? fixed(selected.model_a) : "n/a"}, Model B {selected.in_development_set ? fixed(selected.model_b) : "n/a"}.
            {selected.in_development_set ? " Out of fold scores: the model that scored it never trained on it." : " Hand picked example, used for training only."}
          </p>
        </Panel>
      )}

      <div className="overflow-x-auto rounded-2xl border border-rule bg-surface">
        <table className="tabular w-full min-w-[640px] text-[15px]">
          <thead>
            <tr className="border-b border-rule text-left">
              {COLUMNS.map((c) => {
                const active = sort.key === c.key;
                return (
                  <th key={c.key} scope="col" aria-sort={active ? (sort.desc ? "descending" : "ascending") : "none"}
                    className={cn("px-4 py-3 font-medium text-muted", c.num && "text-right")}>
                    <button type="button" onClick={() => setSort({ key: c.key, desc: active ? !sort.desc : c.key !== "repository" })}
                      className="inline-flex items-center gap-1 hover:text-ink">
                      {c.label}
                      {active && (sort.desc ? <ArrowDown className="h-3.5 w-3.5" /> : <ArrowUp className="h-3.5 w-3.5" />)}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, limit).map((r) => (
              <tr key={r.repository} onClick={() => setSelected(r)}
                className={cn("cursor-pointer border-b border-rule/60 last:border-0 hover:bg-rule/30", selected?.repository === r.repository && "bg-focus/10")}>
                {COLUMNS.map((c) => (
                  <td key={c.key} className={cn("px-4 py-2.5", c.num && "text-right")}>
                    {c.key === "repository" ? (
                      <button type="button" className="inline-flex items-center gap-2 text-left" onClick={() => setSelected(r)}>
                        <i className={cn("inline-block h-2 w-2 rounded-full", r.neglected ? "bg-waiting" : "bg-muted/40")} aria-label={r.neglected ? "neglected" : "not neglected"} />
                        {r.repository}
                      </button>
                    ) : c.render(r)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length > limit && (
          <button type="button" onClick={() => setLimit((n) => n + 50)}
            className="w-full px-4 py-3.5 text-[14px] font-medium text-brand hover:bg-rule/30">
            Show more ({rows.length - limit} left)
          </button>
        )}
      </div>
    </div>
  );
}
