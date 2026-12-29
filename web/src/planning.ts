export const strategies: Record<string, string> = {
  demand_first: "需求优先",
  priority_first: "优先级优先",
  balanced: "均衡生产",
};
export const reportSteps: Record<string, string> = {
  analysis: "摘要",
  xlsx: "Excel",
  pdf: "PDF",
};
export const statusText: Record<string, string> = {
  waiting: "待操作",
  running: "计算中",
  unknown: "外部结果核查中",
  completed: "已完成",
  cancelled: "已取消",
  expired: "已过期",
  failed: "失败",
  queued: "待领取",
  succeeded: "已完成",
  retry: "等待重试",
};
export const stageText: Record<string, string> = {
  input_selection: "输入选择",
  plan_comparison: "方案对比",
  plan_confirmed: "计划已确认",
  report_exported: "报告已生成",
};
export const actions: Record<string, string> = {
  start: "创建任务",
  generate: "提交计算",
  generation_ready: "候选已生成",
  select: "选中方案",
  confirm: "确认正式计划",
  regenerate: "重新计算",
  cancel: "取消任务",
  retry: "重试计算",
  retry_strategy: "补算策略",
  operation_failed: "计算失败",
  update_input: "更新输入",
  adjust_input: "调整输入",
  dismiss_error: "清除错误",
  export: "提交报告",
  export_failed: "报告未全部完成",
  retry_export: "补生成报告",
  report_ready: "报告已生成",
  finish: "结束任务",
  fork: "从历史创建",
};
export interface Summary {
  parent_revision?: number | null;
  id: string;
  month: string | null;
  status: string;
  stage: string;
  revision: number;
  updated_at: string;
}
export interface Job {
  remote_key?: string;
  remote_state?: string;
  check_after?: string;
  check_count?: number;
  attention?: boolean;
  step?: string;
  report_id?: string;
  analysis_mode?: string;
  total_attempts?: number;
  strategy?: string;
  status: string;
  attempt: number;
  error: string | null;
  heartbeat_at: string | null;
  stale_heartbeat?: boolean;
  retry_at: string | null;
  task_revision: number;
  generation: number;
}
export interface Entry {
  revision: number;
  action: string;
  created_at: string;
  status: string;
  stage: string;
}
export interface Candidate {
  strategies: string[];
  metrics: {
    produced: number;
    shortage: number;
    fulfillment_pct: number | null;
    utilization_pct: number | null;
    spread: number;
    daily: Record<string, number>;
    quantities: Record<string, number>;
    gaps: Record<string, number>;
    reasons: Record<string, string>;
  };
  rows: { day: string; line: string; product: string; quantity: number }[];
}
export interface Task extends Omit<Summary, "month"> {
  trial_draft?: (import("./api").Draft & { turn_id: string }) | null;
  parent_id?: string | null;
  state: {
    month: string | null;
    input_id: string | null;
    strategies: string[];
    generation: number;
    candidate_ids: string[];
    failed_strategies: string[];
    selected_candidate_id: string | null;
    plan_id: string | null;
    report_id: string | null;
    expected_plan_id: string | null;
    last_error: { code: string } | null;
    simulation: boolean;
  };
  candidates: Record<string, Candidate>;
  missing_candidates: string[];
  allowed_actions: string[];
  current_input_id: string | null;
  current_plan_id: string | null;
  review_token: string | null;
  last_seq: number;
  historical: boolean;
}
export function stamp(s: string) {
  return new Date(s).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}
export function gaps(c: Candidate) {
  return (
    Object.entries(c.metrics.gaps)
      .filter(([, v]) => v > 0)
      .map(([k, v]) => k + " 缺 " + v + " 件")
      .join("、") || "全部满足"
  );
}
export function pct(n: number | null) {
  return n == null ? "—" : n + "%";
}
