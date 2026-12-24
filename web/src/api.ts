export type Kind = "demand" | "capacity" | "calendar" | "priority";
export type Pages = Record<
  Kind,
  {
    id: string;
    title: string;
    key: string;
    fields: Record<string, string>;
    actions: string[];
    route: string;
    field_types: Record<string, string>;
    editable: string[];
  }
>;
export type PageContext = {
  kind: Kind;
  month: string;
  version: number;
  row_id: string | null;
  form: "closed" | "edit" | "create" | "delete";
  dirty: boolean;
};
export type CurrentPage = PageContext & {
  target?: string;
  historical: boolean;
};
export type Identity = {
  id: string;
  workspace_id: string;
  roles: string[];
  permissions: string[];
  pages: Pages;
  username: string;
  models: Record<string, string>;
};
export type Conversation = { id: string; title: string; updated_at: string };
type Value = string | string[] | number | boolean;
export type Plan = {
  message: string;
  steps: {
    label: string;
    args: { month: string };
    status: "pending" | "waiting" | "done" | "confirm" | "failed" | "skipped";
    result?: string;
  }[];
};
export type Draft = {
  tool_events?: ToolEvent[];
  plan?: Plan;
  id: string;
  month: string;
  base_version: number;
  applied_version: number | null;
  expires_at: string;
  status: "pending" | "applied" | "cancelled" | "conflict" | "expired";
  changes: {
    kind: string;
    target: string;
    revision: number;
    before: Record<string, Value>;
    after: Record<string, Value>;
  }[];
};
export type ToolEvent = {
  id: string;
  name?: string | null;
  args?: Record<string, Value>;
  result?: Record<string, unknown>;
  batch_ms?: number;
};
export type InputAction = {
  id: string;
  args: {
    edit?: boolean;
    draft_field?: string;
    base_version?: number;
    revision?: number;
    quantity?: number;
    daily_capacity?: number;
    products?: string[];
    priority?: "high" | "medium" | "low";
    is_working?: boolean;
    products_only?: boolean;
    kind: Kind;
    month: string;
    target?: string;
    keyword?: string;
  };
};
export type PageAction =
  | InputAction
  | {
      id: string;
      args: { destination: "planning" | "reports" };
    };
export type PageResult = {
  outcome: "ok" | "missing" | "ambiguous" | "busy" | "failed" | "changed";
  count: number;
};
export type Schedule = {
  action: string;
  month: string;
  version: number;
  task_id: string | null;
  revision: number;
  parent_revision?: number;
  handled: boolean;
  candidate?: string;
  decision?: string;
};
export type ReportProposal = {
  action: "create" | "inspect" | "retry" | "download";
  target?: string | null;
  baseline?: string | null;
  rid: string | null;
  month: string | null;
  provider?: "demo" | "deepseek";
  comparison: boolean;
  format: "xlsx" | "pdf" | "both";
};
export type Turn = {
  report?: ReportProposal | null;
  schedule?: Schedule | null;
  plan?: Plan;
  pending_action?: PageAction | null;
  page_context?: Omit<PageContext, "row_id"> & {
    title: string;
    historical: boolean;
    record: Record<string, Value> | null;
  };
  tool_events: ToolEvent[];
  draft?: Draft | null;
  id: string;
  status: string;
  question: string;
  answer: string;
  model: string;
  provider: string;
  error?: string;
  first_ms?: number;
  tokens?: number;
  feedback?: number;
  seq: number;
};

export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  key?: string,
): Promise<T> {
  const r = await fetch("/api/v1" + path, {
    method,
    headers: {
      "X-ForgePilot": "web",
      "Content-Type": "application/json",
      ...(key ? { "Idempotency-Key": key } : {}),
    },
    body: JSON.stringify(body),
  });
  const data = await r.json();
  if (!r.ok) {
    if (r.status === 403 && path !== "/me")
      window.dispatchEvent(new Event("fp-recheck"));
    if (r.status === 401 && !path.startsWith("/auth/"))
      window.dispatchEvent(new Event("fp-expired"));
    throw new Error(data.detail || "请求失败");
  }
  return data;
}

export function subscribe(
  turn: Turn,
  onText: () => void,
  onError: (msg: string) => void,
  onAction?: (action: PageAction) => void,
) {
  const source = new EventSource(
    "/api/v1/turns/" + turn.id + "/events?after=" + turn.seq,
  );
  source.onopen = () => onError("");
  source.onerror = () =>
    onError(
      source.readyState === 2
        ? "连接已关闭，请重新打开会话"
        : "连接中断，正在续读…",
    );
  source.addEventListener("revoked", () => {
    source.close();
    window.dispatchEvent(new Event("fp-expired"));
  });
  for (const kind of [
    "status",
    "delta",
    "plan.state",
    "page.action",
    "tool.start",
    "tool.result",
    "turn.done",
  ]) {
    source.addEventListener(kind, (e: MessageEvent) => {
      const seq = Number(e.lastEventId);
      if (seq <= turn.seq) return;
      if (seq !== turn.seq + 1) {
        source.close();
        onError("消息序号不连续，请重新打开会话");
        return;
      }
      turn.seq = seq;
      const data = JSON.parse(e.data);
      if (kind === "delta") turn.answer += data.text;
      else if (kind === "plan.state") turn.plan = data;
      else if (kind === "page.action") {
        if (data) onAction?.(data);
      } else if (kind.startsWith("tool.")) turn.tool_events.push(data);
      else Object.assign(turn, data);
      if (kind === "turn.done") source.close();
      onText();
    });
  }
  return source;
}
