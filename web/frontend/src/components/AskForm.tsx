import { ArrowRight, Loader2 } from "lucide-react";
import { useState } from "react";
import { BorderBeam } from "@/components/magic/BorderBeam";
import { cn } from "@/lib/utils";

const EXAMPLES = ["pydantic/pydantic-settings", "pytest-dev/pytest-xdist"];

export function AskForm({ busy, onCheck, initial = "" }: { busy: boolean; onCheck: (repo: string) => void; initial?: string }) {
  const [value, setValue] = useState(initial);
  const [error, setError] = useState("");
  const submit = (repo: string) => {
    const clean = repo.trim();
    if (!clean) { setError("Enter a repository as owner/repo."); return; }
    setError("");
    onCheck(clean);
  };
  return (
    <form noValidate onSubmit={(e) => { e.preventDefault(); submit(value); }}>
      <p className="mb-5 text-[15px] text-muted">Predicts which open source Python projects stop answering their users.</p>
      <label htmlFor="repo" className="block font-display text-[clamp(34px,5.8vw,60px)] font-bold leading-[1.06] tracking-[-0.03em]">
        Is anyone still answering at{" "}
        <span className="inline-flex max-w-full items-baseline">
          <span className="inline-grid min-w-0 max-w-[calc(100%-0.7em)] grid-cols-[minmax(0,max-content)]"
            style={{ fontSize: value.length > 15 ? `${Math.max(0.5, 15 / value.length)}em` : undefined }}>
            <span aria-hidden className="invisible col-start-1 row-start-1 overflow-hidden whitespace-pre border-b-2 border-transparent px-1">
              {(value || "owner/repo") + " "}
            </span>
            <input id="repo" size={1} value={value} onChange={(e) => setValue(e.target.value)} autoComplete="off" spellCheck={false}
              placeholder="owner/repo" aria-describedby="repo-hint repo-error"
              className="col-start-1 row-start-1 w-full min-w-0 border-0 border-b-2 border-brand/70 bg-transparent px-1 text-brand placeholder:text-muted/40 focus:border-ink focus:outline-none" />
          </span>
          ?
        </span>
      </label>

      <div className="mt-10 flex flex-wrap items-center gap-x-5 gap-y-3">
        <button type="submit" disabled={busy}
          className={cn("relative inline-flex h-12 items-center gap-2 overflow-hidden rounded-full px-6 text-[16px] font-semibold transition-colors",
            "bg-ink text-paper hover:bg-ink/85 disabled:cursor-progress disabled:bg-surface disabled:text-ink")}>
          {busy && <BorderBeam size={60} duration={2.2} borderWidth={2} />}
          {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null}
          {busy ? "Checking" : "Check this repository"}
          {!busy && <ArrowRight className="h-4 w-4" aria-hidden />}
        </button>
        <span className="flex flex-wrap items-center gap-2 text-[14px] text-muted">
          <span>Try</span>
          {EXAMPLES.map((repo) => (
            <button key={repo} type="button" disabled={busy} onClick={() => { setValue(repo); submit(repo); }}
              className="rounded-full border border-rule px-3 py-1 text-ink/80 transition-colors hover:border-brand hover:text-brand disabled:opacity-50">{repo}</button>
          ))}
        </span>
      </div>
      <p id="repo-hint" className="mt-6 text-[14px] text-muted">
        Same rules as our study of 250 repositories. Takes 1 to 5 minutes.
      </p>
      <p id="repo-error" role="alert" className="mt-2 text-[15px] font-semibold text-waiting">{error}</p>
    </form>
  );
}
