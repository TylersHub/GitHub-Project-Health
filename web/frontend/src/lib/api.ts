export type ModelScore = { score: number; flagged: boolean };
export type HealthReport = {
  repository: string; url: string; language: string | null; current_stars: number; cutoff: string; status: string;
  reason?: string;
  health: {
    status: string; label: string; eligible_requests: number | null; neglected_requests: number | null;
    neglected_rate: number | null; minimum_eligible_requests: number; neglect_threshold_percent: number; reason?: string;
  };
  metrics: Record<string, number | null>;
  model: {
    status: string; reasons?: string[]; decision_threshold?: number; previously_seen_repo?: boolean;
    scores?: Record<string, ModelScore>;
  };
};
export type Job = {
  id: string; repository: string; status: "queued" | "running" | "done" | "failed";
  progress: string | null; error: string | null; result: HealthReport | null; elapsed_seconds: number;
};
export type StudyRepo = {
  repository: string; neglected: boolean; unanswered: number | null; days_since_last_commit: number | null;
  human_contributors: number | null; human_commits: number | null; open_issues: number | null; bf80: number | null;
  top_contributor_share: number | null; model_a?: number | null; model_b?: number | null; in_development_set?: boolean;
};
export type ModelRow = { accuracy: string; recall: string; precision: string; roc_auc: string;
  true_positive: string; false_positive: string; false_negative: string };
export type Study = { repositories: StudyRepo[]; models: Record<string, ModelRow> | null; training_run: string | null };
export type ServerHealth = { ok: boolean; trained_run: string | null; github_token: boolean };

async function json<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(body.detail) ? String(body.detail[0]?.msg ?? "").replace(/^Value error, /, "") : body.detail;
    throw new Error(detail || `The server answered ${response.status}.`);
  }
  return body as T;
}

export type StreamEvent =
  | { type: "progress"; text: string }
  | { type: "heartbeat"; elapsed: number }
  | { type: "result"; report: HealthReport }
  | { type: "error"; message: string };

/** Run one check in a single streaming request; calls onEvent for each line the server sends. */
export async function streamCheck(repository: string, onEvent: (e: StreamEvent) => void, signal?: AbortSignal) {
  const response = await fetch("/api/check", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ repository }), signal,
  });
  if (!response.ok || !response.body) await json(response);
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "", finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, cut).trim();
      buffer = buffer.slice(cut + 1);
      if (!line) continue;
      const event = JSON.parse(line) as StreamEvent;
      if (event.type === "result" || event.type === "error") finished = true;
      onEvent(event);
    }
  }
  if (!finished) onEvent({ type: "error", message: "The connection closed before the check finished. Busy repositories can take longer than the host allows; try again or use a smaller repository." });
}

export const api = {
  health: () => fetch("/api/health").then((r) => json<ServerHealth>(r)),
  study: () => fetch("/api/study").then((r) => json<Study>(r)),
  start: (repository: string) =>
    fetch("/api/checks", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ repository }) })
      .then((r) => json<Job>(r)),
  job: (id: string) => fetch(`/api/checks/${id}`).then((r) => json<Job>(r)),
  recent: () => fetch("/api/checks").then((r) => json<Job[]>(r)),
};
