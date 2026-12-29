import { computed, ref, onMounted, onUnmounted } from "vue";
import type { Job } from "./planning";

type State = "online" | "suspected" | "offline" | "unknown";
const state = ref<State>();
export const offline = computed(() => state.value === "offline");
export const unknown = computed(() => state.value === "unknown");

// One probe per signed-in workspace, shared with all cards and lists.
export function watchWorker() {
  let timer: number;
  let disposed = false;
  let controller: AbortController | undefined;
  async function refresh() {
    if (document.hidden || controller) return;
    controller = new AbortController();
    const timeout = window.setTimeout(() => controller?.abort(), 5000);
    try {
      const res = await fetch("/api/health/worker", {
        cache: "no-store",
        signal: controller.signal,
      });
      const next = res.ok ? (await res.json()).state : "unknown";
      if (!disposed) state.value = next;
    } catch {
      if (!disposed) state.value = "unknown";
    } finally {
      clearTimeout(timeout);
      controller = undefined;
    }
  }
  onMounted(() => {
    void refresh();
    timer = window.setInterval(refresh, 10000);
    document.addEventListener("visibilitychange", refresh);
  });
  onUnmounted(() => {
    disposed = true;
    clearInterval(timer);
    document.removeEventListener("visibilitychange", refresh);
    controller?.abort();
    state.value = undefined;
  });
}

export function progressLabel(label: string, status: string) {
  return status === "running" && offline.value ? "等待服务恢复" : label;
}

export function jobNotice(jobs: Job[], report = false) {
  if (offline.value) {
    if (jobs.some((j) => j.status === "unknown" || j.check_after))
      return "后台核查已中断，外部计算可能仍在执行。服务恢复后将继续核查，请勿重复提交。";
    return (
      (report ? "报告生成服务" : "后台计算服务") +
      "已中断，已完成的结果将保留。请等待服务恢复，勿重复提交。"
    );
  }
  if (state.value === "online" && jobs.some((j) => j.stale_heartbeat))
    return "后台服务在线，部分作业尚未更新进度，正在等待续租或接管。";
  return "";
}
