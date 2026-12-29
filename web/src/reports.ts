import type { Job } from "./planning";
export const outcomes: Record<string, string> = {
  running: "生成中",
  completed: "已完成",
  partial: "部分失败",
  failed: "生成失败",
};
export interface Item {
  id: string;
  task_id: string;
  revision: number;
  version: number;
  month: string;
  created_at: string;
  status: string;
  outcome: string;
  current_plan: boolean;
  formats: string[];
  kind: string;
}
export interface Index {
  items: Item[];
  total: number;
  counts: Record<string, number>;
}
interface Statement {
  text: string;
  references: string[];
}
interface Source {
  plan_id: string | null;
  input_id: string;
  generation: number;
  revision: number;
  month: string;
  plan_version: number | null;
  simulation: boolean;
  strategies: string[];
}
export interface Detail extends Item {
  source: Source;
  baseline: Source | null;
  summary: Record<string, number | null>;
  delta: Record<string, number | null> | null;
  steps: (Job & { step: string; size: number | null })[];
  analysis: null | {
    mode: string;
    model: string | null;
    fallback_reason: string | null;
    summary: Statement;
    findings: Statement[];
    recommendations: Statement[];
    comparison: Statement | null;
    evidence: Record<
      string,
      { path: string; value: string | number | null; unit: string }
    >;
  };
  history: {
    revision: number;
    action: string;
    created_at: string;
    error: string | null;
  }[];
  versions: Pick<
    Item,
    "id" | "version" | "current_plan" | "created_at" | "status"
  >[];
  tables: {
    title: string;
    headers: string[];
    rows: (string | number | null)[][];
  }[];
}
export function dateLabel(s: string) {
  return new Date(s).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}
export function size(n: number | null) {
  return n ? (n / 1024).toFixed(1) + " KB" : "";
}

export async function fileUrl(id: string, fmt: string) {
  const response = await fetch("/api/v1/reports/" + id + "/files/" + fmt);
  if (response.status === 401) window.dispatchEvent(new Event("fp-expired"));
  if (!response.ok)
    throw new Error("无法读取文件，请刷新并检查报告状态与登录账号。");
  const blob = await response.blob();
  if (
    !blob.size ||
    !blob.type.includes(fmt === "pdf" ? "application/pdf" : "spreadsheetml")
  )
    throw new Error("文件内容无效，请刷新后重试。");
  return URL.createObjectURL(blob);
}
