<script setup lang="ts">
import JobNotice from "./JobNotice.vue";
import { offline, progressLabel } from "./workerHealth";
import { computed, onMounted, onUnmounted, ref } from "vue";
import { api } from "./api";
import { reportSteps, statusText, stamp } from "./planning";
import { dateLabel, size, outcomes, type Index, type Detail } from "./reports";
import ReportPreview from "./ReportPreview.vue";
import "./reports.css";
const props = defineProps<{
  writable: boolean;
  username: string;
  conversation: () => Promise<string>;
}>();
const month = ref(""),
  filter = ref(""),
  offset = ref(0),
  limit = 10;
const index = ref<Index>({ items: [], total: 0, counts: {} }),
  detail = ref<Detail>();
const selected = ref(""),
  error = ref(""),
  busy = ref(false),
  loading = ref(false);
const pageCount = computed(() => Math.ceil(index.value.total / limit));
const emit = defineEmits<{ ask: [text: string] }>();
const viewing = ref(false);
const modes: Record<string, string> = {
  ai: "AI 摘要",
  fallback: "降级为本地摘要",
  rules: "本地摘要",
};
const labels: Record<string, string> = {
  FONT_UNAVAILABLE: "中文字体不可用，请检查 Worker 字体配置",
  LEASE_EXPIRED: "租约已过期",
  ANALYSIS_FAILED: "等待恢复摘要",
  RENDER_ERROR: "文件生成异常",
  ANALYSIS_ERROR: "摘要生成异常",
};
let epoch = 0,
  timer: number,
  stream: EventSource | undefined,
  ended = false;
let receipt = { data: "", key: "" };
const msg = (e: unknown) =>
  e instanceof Error ? e.message : "网络连接异常，请重试";
function schedule(delay: number) {
  clearTimeout(timer);
  if (!ended)
    timer = window.setTimeout(() => load(selected.value, true), delay);
}
function track(d: Detail, n: number) {
  const s = new EventSource(
    "/api/v1/tasks/" + d.task_id + "/events?after=" + d.revision,
  );
  stream = s;
  const refresh = () => {
    s.close();
    if (n === epoch) schedule(100);
  };
  s.addEventListener("revision", refresh);
  s.addEventListener("revoked", refresh);
  s.onerror = () => {
    s.close();
    if (n === epoch) schedule(1800);
  };
  s.addEventListener("progress", (e) => {
    if (n !== epoch || !detail.value) return;
    const data = JSON.parse(e.data);
    if (
      data.revision !== d.revision ||
      data.status !== "running" ||
      (!d.analysis && data.jobs[0]?.status === "succeeded")
    )
      refresh();
    else detail.value.steps = data.jobs;
  });
}
async function load(id = "", quiet = false) {
  if (ended) return;
  const n = ++epoch;
  stream?.close();
  clearTimeout(timer);
  loading.value = !quiet;
  error.value = "";
  if (!id || id !== selected.value) detail.value = undefined;
  try {
    const q = new URLSearchParams({
      limit: String(limit),
      offset: String(offset.value),
    });
    if (month.value) q.set("month", month.value);
    if (filter.value) q.set("status", filter.value);
    const list = await api<Index>("/reports?" + q);
    if (n !== epoch) return;
    index.value = list;
    if (!list.items.length && offset.value > 0) {
      offset.value = 0;
      return void load();
    }
    if (!viewing.value) {
      selected.value = "";
      detail.value = undefined;
      schedule(15000);
      return;
    }
    const rid = id || list.items[0]?.id || "";
    selected.value = rid;
    history.replaceState(null, "", rid ? "#reports/" + rid : "#reports");
    if (!rid) {
      detail.value = undefined;
      schedule(15000);
      return;
    }
    if (!/^[a-f0-9]{32}$/.test(rid))
      throw new Error("报告编号无效，请重新选择。");
    if (
      quiet &&
      detail.value?.status === "completed" &&
      list.items.find((r) => r.id === rid)?.current_plan ===
        detail.value.current_plan
    ) {
      schedule(15000);
      return;
    }
    const d = await api<Detail>("/reports/" + rid);
    if (n !== epoch) return;
    detail.value = d;
    if (d.status === "running") track(d, n);
    schedule(d.status === "running" ? 10000 : 15000);
  } catch (e) {
    if (n !== epoch) return;
    error.value = msg(e);
    detail.value = undefined;
    if (quiet) schedule(5000);
  } finally {
    if (n === epoch) loading.value = false;
  }
}
function choose(id: string) {
  if (busy.value) return;
  viewing.value = true;
  if (!index.value.items.some((item) => item.id === id)) {
    filter.value = "";
    offset.value = 0;
  }
  void load(id);
  if (window.innerWidth < 850)
    document.getElementById("report-view")?.scrollIntoView();
}
function filterList(start = 0) {
  offset.value = start;
  void load();
}
async function retry(fmt?: string) {
  const d = detail.value;
  if (!d || busy.value || d.status !== "failed") return;
  busy.value = true;
  error.value = "";
  clearTimeout(timer);
  try {
    const body = {
      action: "retry",
      conversation_id: await props.conversation(),
      expected_revision: d.revision,
      format: fmt,
    };
    const data = JSON.stringify([d.id, body]);
    if (receipt.data !== data) receipt = { data, key: crypto.randomUUID() };
    await api("/tasks/" + d.task_id + "/resume", "POST", body, receipt.key);
    receipt = { data: "", key: "" };
    filter.value = "";
    await load(d.id);
  } catch (e) {
    await load(d.id);
    error.value = msg(e);
  } finally {
    busy.value = false;
  }
}
function back() {
  viewing.value = false;
  history.replaceState(null, "", "#reports");
  void load();
}
function route() {
  viewing.value = !!location.hash.split("/")[1];
  if (location.hash.split("/")[0] === "#reports")
    void load(location.hash.split("/")[1] || "");
}
function refresh() {
  if (!busy.value && !loading.value) void load(selected.value, true);
}
defineExpose({ refresh, route });
onMounted(() => {
  window.addEventListener("hashchange", route);
  route();
});
onUnmounted(() => {
  ended = true;
  epoch++;
  clearTimeout(timer);
  stream?.close();
  window.removeEventListener("hashchange", route);
});
</script>
<template>
  <div class="rc">
    <div class="rc-layout">
      <section v-show="!viewing" class="rc-rail">
        <div class="rc-line">
          <h2>排程报告</h2>
          <button :disabled="busy || loading" @click="load(selected)">
            ↻ 刷新
          </button>
        </div>
        <div class="rc-line rc-filter">
          <input
            type="month"
            aria-label="报告月份"
            v-model="month"
            :disabled="busy"
            @change="filterList()"
          /><select
            v-model="filter"
            aria-label="报告状态"
            :disabled="busy"
            @change="filterList()"
          >
            <option value="">全部状态</option>
            <option v-for="(name, key) in outcomes" :key="key" :value="key">
              {{ name }} ({{ index.counts[key] || 0 }})
            </option>
          </select>
        </div>
        <div class="rc-line rc-total">
          <small>{{ props.username }} · 共 {{ index.total }} 份</small
          ><button
            v-if="month || filter"
            :disabled="busy"
            @click="
              month = '';
              filter = '';
              filterList();
            "
          >
            清除筛选
          </button>
        </div>
        <div class="list-scroll">
          <table>
            <thead>
              <tr>
                <th>报告名称</th>
                <th>正式计划</th>
                <th>版本状态</th>
                <th>生成状态</th>
                <th>生成时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in index.items" :key="r.id" @click="choose(r.id)">
                <td>
                  {{ r.month }}
                  {{ r.kind === "COMPARISON" ? "版本对比" : "生产排程" }}报告
                </td>
                <td>V{{ r.version }}</td>
                <td>{{ r.current_plan ? "当前" : "历史" }}</td>
                <td>
                  <span class="rc-pill" :class="r.outcome">{{
                    progressLabel(outcomes[r.outcome], r.status)
                  }}</span>
                </td>
                <td>{{ dateLabel(r.created_at) }}</td>
                <td>
                  <button :disabled="busy" @click.stop="choose(r.id)">
                    阅读报告
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="rc-line" v-if="pageCount > 1">
          <button
            :disabled="!offset || busy"
            @click="filterList(offset - limit)"
          >
            上一页</button
          >{{ offset / limit + 1 }} / {{ pageCount
          }}<button
            :disabled="offset + limit >= index.total || busy"
            @click="filterList(offset + limit)"
          >
            下一页
          </button>
        </div>
      </section>
      <div id="report-view" class="rc-view">
        <button
          v-if="viewing"
          class="return-list"
          @click="back"
          :disabled="busy"
        >
          ← 返回报告列表
        </button>
        <div v-if="error" role="alert" class="rc-alert">
          {{ error }} <button @click="load(selected)">重新读取</button>
        </div>
        <div v-if="loading && !detail" class="rc-empty">正在读取报告…</div>
        <template v-else-if="detail">
          <section class="rc-panel">
            <div class="rc-line rc-heading">
              <div>
                <small
                  >正式计划 v{{ detail.version }}　/　{{
                    detail.current_plan ? "当前版本" : "历史版本"
                  }}　/　{{ dateLabel(detail.created_at) }}</small
                >
                <h1>
                  {{ detail.month }} 生产排程报告
                  <span class="rc-pill" :class="detail.outcome">{{
                    progressLabel(outcomes[detail.outcome], detail.status)
                  }}</span>
                </h1>
              </div>
              <div class="rc-actions">
                <button
                  v-if="writable"
                  @click="
                    emit(
                      'ask',
                      '查看' +
                        detail.month +
                        '正式计划第' +
                        detail.version +
                        '版的报告进度',
                    )
                  "
                >
                  询问 AI
                </button>
                <a :href="'#planning/' + detail.task_id">关联任务 ↗</a>
              </div>
            </div>
            <JobNotice
              v-if="detail.status === 'running'"
              :jobs="detail.steps"
              report
            />
            <div class="rc-steps" aria-live="polite">
              <div v-for="s in detail.steps" :key="s.step" :class="s.status">
                <div class="rc-line">
                  <b>{{ reportSteps[s.step] }}</b><span>{{
                    progressLabel(statusText[s.status], s.status)
                  }}</span>
                </div>
                <small
                  >{{
                    s.step === "analysis" && s.analysis_mode
                      ? modes[s.analysis_mode]
                      : size(s.size) || "累计领取 " + s.total_attempts + " 次"
                  }}
                  {{
                    s.retry_at ? " · " + stamp(s.retry_at) + " 重试" : ""
                  }}</small
                >
                <div v-if="s.error" class="rc-error">
                  {{ labels[s.error] || s.error }}
                </div>
                <button
                  v-if="
                    detail.status === 'failed' &&
                    s.status === 'failed' &&
                    s.step !== 'analysis' &&
                    detail.steps[0].status === 'succeeded'
                  "
                  :disabled="offline || busy"
                  v-show="writable"
                  @click="retry(s.step)"
                >
                  仅重试 {{ reportSteps[s.step] }}
                </button>
              </div>
            </div>
            <div v-if="detail.status === 'failed'" class="rc-line rc-alert">
              {{
                detail.outcome === "partial"
                  ? "重试会保留已完成的步骤。"
                  : "请检查失败原因，修复后重新提交失败步骤。"
              }}<button
                :disabled="offline || busy"
                v-show="writable"
                @click="retry()"
              >
                重试失败步骤
              </button>
            </div>
          </section>
          <ReportPreview :key="detail.id" :report="detail" @select="choose" />
        </template>
        <section
          v-else-if="!error && !index.items.length"
          class="rc-panel rc-empty"
        >
          <h2>
            {{ month || filter ? "没有匹配的报告" : "还没有后台生成的报告" }}
          </h2>
          <p>在排程工作台确认正式计划，再点击「后台生成报告」。</p>
          <a href="#planning">前往排程工作台 →</a>
        </section>
      </div>
    </div>
  </div>
</template>
