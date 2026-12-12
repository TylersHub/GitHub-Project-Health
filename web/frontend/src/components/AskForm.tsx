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
      <label htmlFor="repo" className="block font-display text-[clamp(36px,6.4vw,68px)] font-bold leading-[1.04] tracking-[-0.025em]">
        Is anyone still answering at{" "}
        <span className="inline-flex max-w-full items-baseline">
          <span className="inline-grid min-w-0 max-w-[calc(100%-0.7em)] grid-cols-[minmax(0,max-content)]"
            style={{ fontSize: value.length > 15 ? `${Math.max(0.5, 15 / value.length)}em` : undefined }}>
            <span aria-hidden className="invisible col-start-1 row-start-1 overflow-hidden whitespace-pre border-b-4 border-transparent px-1">
              {(value || "owner/repo") + " "}
            </span>
            <input id="repo" size={1} value={value} onChange={(e) => setValue(e.target.value)} autoComplete="off" spellCheck={false}
              placeholder="owner/repo" aria-describedby="repo-hint repo-error"
              className="col-start-1 row-start-1 w-full min-w-0 border-0 border-b-4 border-brand bg-transparent px-1 text-brand placeholder:text-muted/40 focus:border-ink focus:outline-none" />
          </span>
          ?
        </span>
      </label>

      <div className="mt-9 flex flex-wrap items-center gap-x-6 gap-y-3">
        <button type="submit" disabled={busy}
          className={cn("relative inline-flex h-12 items-center gap-2 overflow-hidden rounded-full px-6 text-[16px] font-semibold transition-colors",
            "bg-ink text-paper hover:bg-ink/85 disabled:cursor-progress disabled:bg-surface disabled:text-ink")}>
          {busy && <BorderBeam size={60} duration={2.2} borderWidth={2} />}
          {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null}
          {busy ? "Checking" : "Check this repository"}
          {!busy && <ArrowRight className="h-4 w-4" aria-hidden />}
        </button>
        <span className="text-[15px] text-muted">
          Try{" "}
          {EXAMPLES.map((repo, i) => (
            <span key={repo}>
              {i > 0 && " or "}
              <button type="button" disabled={busy} onClick={() => { setValue(repo); submit(repo); }}
                className="text-brand underline decoration-brand/40 underline-offset-4 hover:decoration-brand disabled:opacity-50">{repo}</button>
            </span>
          ))}
        </span>
      </div>
      <p id="repo-hint" className="mt-5 max-w-[60ch] text-[15px] text-muted">
        Pulls the last 20 months of the repository from GitHub, measures it with the same rules as our study of 250 repositories,
        and scores it with Model A and Model B. Usually 1 to 5 minutes.
      </p>
      <p id="repo-error" role="alert" className="mt-2 text-[15px] font-semibold text-waiting">{error}</p>
    </form>
  );
}
