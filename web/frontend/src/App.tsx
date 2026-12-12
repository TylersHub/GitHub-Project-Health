import * as Tabs from "@radix-ui/react-tabs";
import { useEffect, useRef, useState } from "react";
import { api, streamCheck, type HealthReport, type ServerHealth, type Study } from "@/lib/api";
import { AskForm } from "@/components/AskForm";
import { CheckProgress } from "@/components/CheckProgress";
import { ResultView } from "@/components/ResultView";
import { StudyExplorer } from "@/components/StudyExplorer";
import { ModelResults } from "@/components/ModelResults";
import { ThemeToggle } from "@/components/ThemeToggle";
import { cn } from "@/lib/utils";

const tabClass = "relative shrink-0 whitespace-nowrap pb-3 text-[15px] font-medium text-muted transition-colors hover:text-ink " +
  "data-[state=active]:text-ink after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 after:rounded-full after:bg-transparent " +
  "data-[state=active]:after:bg-brand";

type Check =
  | { state: "idle" }
  | { state: "running"; repository: string; lines: string[]; started: number }
  | { state: "done"; report: HealthReport }
  | { state: "failed"; repository: string; message: string };

export default function App() {
  const [server, setServer] = useState<ServerHealth | null>(null);
  const [serverDown, setServerDown] = useState(false);
  const [study, setStudy] = useState<Study | null>(null);
  const [check, setCheck] = useState<Check>({ state: "idle" });
  const [error, setError] = useState("");
  const [tab, setTab] = useState("check");
  const [now, setNow] = useState(Date.now());
  const abort = useRef<AbortController>();
  const results = useRef<HTMLDivElement>(null);
  const reveal = () => window.setTimeout(() => results.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);

  useEffect(() => {
    api.health().then(setServer).catch(() => setServerDown(true));
    api.study().then(setStudy).catch(() => setStudy(null));
    return () => abort.current?.abort();
  }, []);

  const busy = check.state === "running";
  useEffect(() => {
    if (!busy) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [busy]);

  const run = async (repository: string) => {
    setError("");
    setTab("check");
    abort.current?.abort();
    abort.current = new AbortController();
    const started = Date.now();
    setNow(started);
    setCheck({ state: "running", repository, lines: [], started });
    history.replaceState(null, "", `#${repository}`);
    reveal();
    try {
      await streamCheck(repository, (event) => {
        if (event.type === "progress")
          setCheck((c) => (c.state === "running" ? { ...c, lines: [...c.lines, event.text] } : c));
        if (event.type === "result") { setCheck({ state: "done", report: event.report }); reveal(); }
        if (event.type === "error") setCheck({ state: "failed", repository, message: event.message });
      }, abort.current.signal);
    } catch (e) {
      if ((e as Error).name === "AbortError") return;
      setCheck({ state: "idle" });
      setError((e as Error).message);
    }
  };

  const initial = decodeURIComponent(location.hash.slice(1));
  const status = serverDown ? "Offline" : !server ? "Connecting" : server.github_token ? "Ready" : "No GitHub token";

  return (
    <div className="relative min-h-screen overflow-x-hidden">
      <div aria-hidden className="pointer-events-none absolute -top-56 left-1/2 h-[520px] w-[1100px] -translate-x-1/2 rounded-full bg-brand/10 blur-[120px]" />

      <div className="relative mx-auto max-w-[960px] px-6 sm:px-10">
        <header className="flex items-center justify-between py-7">
          <div className="flex items-center gap-2.5">
            <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden>
              <circle cx="11" cy="16" r="6" className="fill-answered" />
              <circle cx="21" cy="16" r="6" className="fill-waiting mix-blend-screen" />
            </svg>
            <span className="text-[15px] font-semibold tracking-tight">Project Health</span>
          </div>
          <div className="flex items-center gap-3 text-[13px] text-muted">
            <span className="inline-flex items-center gap-2" title="Checker status">
              <i className={cn("h-1.5 w-1.5 rounded-full", serverDown ? "bg-waiting" : server?.github_token ? "bg-answered" : "bg-muted")} />
              {status}
            </span>
            <ThemeToggle />
          </div>
        </header>

        <section className="pb-20 pt-16 sm:pb-28 sm:pt-28">
          <AskForm busy={busy} onCheck={run} initial={initial} />
          {error && <p role="alert" className="mt-4 text-[15px] font-semibold text-waiting">{error}</p>}
        </section>

        <div ref={results} className="scroll-mt-6" />
        <Tabs.Root value={tab} onValueChange={setTab}>
          <Tabs.List aria-label="Views" className="flex gap-7 overflow-x-auto border-b border-rule/70">
            <Tabs.Trigger value="check" className={tabClass}>Result</Tabs.Trigger>
            <Tabs.Trigger value="study" className={tabClass}>Study repositories</Tabs.Trigger>
            <Tabs.Trigger value="models" className={tabClass}>Model results</Tabs.Trigger>
          </Tabs.List>

          <Tabs.Content value="check" className="py-10 focus-visible:outline-none">
            {check.state === "idle" && (
              <p className="text-[15px] text-muted">Check a repository above and the result appears here.</p>
            )}
            {check.state === "running" && (
              <CheckProgress repository={check.repository} lines={check.lines} elapsed={Math.round((now - check.started) / 1000)} />
            )}
            {check.state === "failed" && (
              <div role="alert" className="max-w-[62ch] rounded-3xl border border-waiting/30 bg-waiting/5 px-7 py-6 text-[15px]">
                <p className="font-semibold text-waiting">The check for {check.repository} stopped.</p>
                <p className="mt-1.5 text-ink/90">{check.message}</p>
                {/rate limit/i.test(check.message) && (
                  <p className="mt-3 text-muted">
                    The server needs a GitHub token. Set <code className="rounded bg-rule/60 px-1.5 py-0.5">GITHUB_TOKEN</code> in
                    the <code className="rounded bg-rule/60 px-1.5 py-0.5">.env</code> file (Docker) or the project's environment variables (Vercel).
                  </p>
                )}
              </div>
            )}
            {check.state === "done" && <ResultView report={check.report} studyRepos={study?.repositories ?? []} />}
          </Tabs.Content>

          <Tabs.Content value="study" className="py-10 focus-visible:outline-none">
            {study ? <StudyExplorer repos={study.repositories} /> : <p className="text-muted">Loading the study repositories.</p>}
          </Tabs.Content>

          <Tabs.Content value="models" className="py-10 focus-visible:outline-none">
            {study ? <ModelResults study={study} /> : <p className="text-muted">Loading model results.</p>}
          </Tabs.Content>
        </Tabs.Root>

        <footer className="mt-16 border-t border-rule/70 py-10 text-[13px] leading-relaxed text-muted">
          <p className="max-w-[72ch]">
            Scores rank risk and are not probabilities. Models are logistic regressions trained on 12 months of activity before
            November 1, 2024. CSC 46000, Team 4345. Components adapted from{" "}
            <a className="underline underline-offset-2 hover:text-ink" href="https://github.com/magicuidesign/magicui">Magic UI</a> (MIT) and
            the bento skill in <a className="underline underline-offset-2 hover:text-ink" href="https://github.com/bergside/awesome-design-skills">awesome-design-skills</a>.
          </p>
        </footer>
      </div>
    </div>
  );
}
