import * as Tabs from "@radix-ui/react-tabs";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Job, type ServerHealth, type Study } from "@/lib/api";
import { AskForm } from "@/components/AskForm";
import { CheckProgress } from "@/components/CheckProgress";
import { ResultView } from "@/components/ResultView";
import { StudyExplorer } from "@/components/StudyExplorer";
import { ModelResults } from "@/components/ModelResults";
import { ThemeToggle } from "@/components/ThemeToggle";
import { AnimatedGridPattern } from "@/components/magic/AnimatedGridPattern";
import { cn } from "@/lib/utils";

const tabClass = "relative shrink-0 whitespace-nowrap rounded-full px-4 py-2 text-[15px] font-medium text-muted transition-colors " +
  "hover:text-ink data-[state=active]:bg-surface data-[state=active]:text-ink data-[state=active]:shadow-[inset_0_0_0_1px_rgb(var(--rule))]";

export default function App() {
  const [server, setServer] = useState<ServerHealth | null>(null);
  const [serverDown, setServerDown] = useState(false);
  const [study, setStudy] = useState<Study | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("check");
  const timer = useRef<number>();

  useEffect(() => {
    api.health().then(setServer).catch(() => setServerDown(true));
    api.study().then(setStudy).catch(() => setStudy(null));
    return () => window.clearTimeout(timer.current);
  }, []);

  const follow = useCallback((id: string) => {
    window.clearTimeout(timer.current);
    const tick = async () => {
      try {
        const next = await api.job(id);
        setJob(next);
        if (next.status === "queued" || next.status === "running") timer.current = window.setTimeout(tick, 2000);
        if (next.status === "done") api.study().then(setStudy).catch(() => undefined);
      } catch (e) {
        setError((e as Error).message);
      }
    };
    tick();
  }, []);

  const check = async (repository: string) => {
    setError("");
    setTab("check");
    try {
      const started = await api.start(repository);
      setJob(started);
      history.replaceState(null, "", `#${started.repository}`);
      follow(started.id);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const busy = job?.status === "queued" || job?.status === "running";
  const initial = decodeURIComponent(location.hash.slice(1));

  return (
    <>
    <div className="relative overflow-hidden">
      <AnimatedGridPattern className="[mask-image:radial-gradient(ellipse_70%_60%_at_50%_35%,black,transparent)]" />
      <div aria-hidden className="pointer-events-none absolute -top-40 left-1/2 h-[480px] w-[900px] -translate-x-1/2 rounded-full bg-brand/15 blur-3xl" />
    <main className="relative mx-auto max-w-[1040px] px-5 pb-16 pt-8 sm:px-8 sm:pt-10">
      <header className="mb-16 flex items-center justify-between sm:mb-24">
        <div className="flex items-center gap-2.5">
          <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden>
            <rect width="32" height="32" rx="8" className="fill-surface stroke-rule" />
            <circle cx="11" cy="16" r="4" className="fill-answered" />
            <circle cx="21" cy="16" r="4" className="fill-waiting" />
          </svg>
          <span className="font-display text-[19px] font-bold">GitHub Project Health</span>
        </div>
        <div className="flex items-center gap-2 text-[14px] text-muted">
          <span className="hidden items-center gap-2 sm:inline-flex">
            <i className={cn("inline-block h-2 w-2 rounded-full", serverDown ? "bg-waiting" : server?.github_token ? "bg-answered" : "bg-muted")} />
            {serverDown ? "Checker offline" : !server ? "Connecting" : server.github_token ? "Checker ready" : "Ready, no GitHub token set"}
          </span>
          <ThemeToggle />
        </div>
      </header>

      <div className="max-w-[880px]">
        <AskForm busy={busy} onCheck={check} initial={initial} />
        {error && <p role="alert" className="mt-4 text-[15px] font-semibold text-waiting">{error}</p>}
      </div>
    </main>
    </div>

    <main className="mx-auto max-w-[1040px] px-5 pb-24 sm:px-8">
      <Tabs.Root value={tab} onValueChange={setTab}>
        <Tabs.List aria-label="Views" className="-mx-5 flex gap-2 overflow-x-auto px-5 sm:mx-0 sm:px-0">
          <Tabs.Trigger value="check" className={tabClass}>Your check</Tabs.Trigger>
          <Tabs.Trigger value="study" className={tabClass}>The 250 study repositories</Tabs.Trigger>
          <Tabs.Trigger value="models" className={tabClass}>How the models did</Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="check" className="pt-8 focus-visible:outline-none">
          {!job && (
            <p className="max-w-[60ch] text-muted">
              Results show here. While you wait for a check, browse the 250 repositories from the study, or see how the
              models performed.
            </p>
          )}
          {job && busy && <CheckProgress job={job} />}
          {job?.status === "failed" && (
            <p role="alert" className="max-w-[62ch] text-[16px]">
              <strong className="text-waiting">The check for {job.repository} stopped.</strong> {job.error}
              {/rate limit/i.test(job.error ?? "") && (
                <span className="mt-2 block text-[15px] text-muted">
                  Add <code className="rounded bg-rule/60 px-1.5 py-0.5">GITHUB_TOKEN=…</code> to the <code className="rounded bg-rule/60 px-1.5 py-0.5">.env</code> file
                  in the project folder, then restart with <code className="rounded bg-rule/60 px-1.5 py-0.5">docker compose up -d web</code>.
                </span>
              )}
            </p>
          )}
          {job?.status === "done" && job.result && <ResultView report={job.result} studyRepos={study?.repositories ?? []} />}
        </Tabs.Content>

        <Tabs.Content value="study" className="pt-8 focus-visible:outline-none">
          {study ? <StudyExplorer repos={study.repositories} /> : <p className="text-muted">Loading the study repositories.</p>}
        </Tabs.Content>

        <Tabs.Content value="models" className="pt-8 focus-visible:outline-none">
          {study ? <ModelResults study={study} /> : <p className="text-muted">Loading model results.</p>}
        </Tabs.Content>
      </Tabs.Root>

      <footer className="mt-24 max-w-[70ch] space-y-2 text-[14px] text-muted">
        <p>Scores rank risk; they are not probabilities, and performance on new repositories is unverified. Data from the GitHub API.
          Models are scikit-learn logistic regressions trained on 12 months of activity before November 1, 2024. CSC 46000, Team 4345.</p>
        <p>Interface built with components adapted from <a className="underline underline-offset-2 hover:text-ink" href="https://github.com/magicuidesign/magicui">Magic UI</a> (MIT)
          and the bento design skill from <a className="underline underline-offset-2 hover:text-ink" href="https://github.com/bergside/awesome-design-skills">awesome-design-skills</a>.</p>
      </footer>
    </main>
    </>
  );
}
