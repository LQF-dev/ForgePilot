<script setup lang="ts">
import JobNotice from "./JobNotice.vue";
import { offline, progressLabel } from "./workerHealth";
import { computed, ref, onMounted, onUnmounted } from "vue";
import { api } from "./api";
import {
  strategies,
  reportSteps,
  statusText,
  stageText,
  actions,
  stamp,
  gaps,
  type Task,
  type Entry,
  type Job,
  type Summary,
} from "./planning";
import Comparison from "./Comparison.vue";
import "./planning.css";
const emit = defineEmits<{ continue: [task: Task] }>();
const props = defineProps<{
  view: string;
  initialMonth: string;
  writable: boolean;
  username: string;
  conversation: () => Promise<string>;
}>();
const key = "fp.planning." + props.username;
const tasks = ref<Summary[]>([]),
  task = ref<Task>(),
  jobs = ref<Job[]>([]),
  entries = ref<Entry[]>([]);
const mode = ref("read"),
  month = ref("2027-01"),
  choices = ref(Object.keys(strategies)),
  error = ref(""),
  busy = ref(false),
  sync = ref(""),
  loading = ref(true);
const listMode = ref(true);
const search = ref(""),
  status = ref(""),
  filterMonth = ref("");
const listTitle = computed(() =>
  props.view === "plans"
    ? "正式生产计划"
    : props.view === "comparison"
      ? "方案对比"
      : "排程任务",
);
const filtered = computed(() =>
  tasks.value.filter(
    (t) =>
      (props.view !== "plans" ||
        ["plan_confirmed", "report_exported"].includes(t.stage)) &&
      (props.view !== "comparison" || t.stage !== "input_selection") &&
      (!filterMonth.value || filterMonth.value === t.month) &&
      (!status.value || status.value === t.status) &&
      t.id.includes(search.value.trim()),
  ),
);
async function showList() {
  stop();
  if (!listMode.value) scrollArea.value?.scrollTo(0, 0);
  listMode.value = true;
  loading.value = true;
  error.value = "";
  const n = epoch;
  try {
    const result = await api<Summary[]>("/tasks");
    if (n === epoch) {
      tasks.value = result;
      if (result.some((t) => t.status === "running"))
        timer = window.setTimeout(showList, 5000);
    }
  } catch (e) {
    if (n === epoch) error.value = message(e);
  } finally {
    if (n === epoch) loading.value = false;
  }
}
function historyBack() {
  history.replaceState(null, "", "#" + props.view);
  void showList();
}
function followHash() {
  if (location.hash.split("/")[0] !== "#" + props.view) return;
  const id = location.hash.split("/")[1];
  if (id && /^[a-f0-9-]{32,36}$/i.test(id)) void read(id);
  else void showList();
}

const reportProvider = ref("demo");
const isReport = computed(() => !!jobs.value[0]?.report_id);
const dialog = ref<HTMLDialogElement>(),
  gap = ref(false),
  replace = ref(false),
  scrollArea = ref<HTMLElement>();
const selected = computed(
  () => task.value?.candidates[task.value.state.selected_candidate_id ?? ""],
);
const done = computed(
  () =>
    jobs.value.filter((j) =>
      ["succeeded", "failed", "cancelled"].includes(j.status),
    ).length,
);
const can = (action: string) =>
  props.writable &&
  mode.value === "read" &&
  !!task.value?.allowed_actions.includes(action);
let stream: EventSource | undefined,
  timer: number,
  epoch = 0,
  disposed = false;
let retry = { data: "", key: "" };
function stop() {
  epoch++;
  stream?.close();
  clearTimeout(timer);
  sync.value = "";
  dialog.value?.close();
}
function message(e: unknown) {
  return e instanceof Error ? e.message : "请求失败，请检查连接";
}
function listen(t: Task, n: number) {
  const s = new EventSource(
    "/api/v1/tasks/" + t.id + "/events?after=" + t.last_seq,
  );
  stream = s;
  s.onopen = () => {
    sync.value = "实时同步";
  };
  s.onerror = () => {
    s.close();
    if (n !== epoch) return;
    sync.value = "连接中断，正在重读";
    timer = window.setTimeout(() => read(t.id), 1800);
  };
  s.addEventListener("revoked", () => {
    s.close();
    if (n === epoch) void read(t.id);
  });
  function refresh() {
    if (n === epoch && !busy.value) void read(t.id);
  }
  s.addEventListener("revision", (e) => {
    if (Number(e.data) > t.revision) refresh();
  });
  s.addEventListener("progress", (e) => {
    if (n !== epoch) return;
    const snap = JSON.parse(e.data);
    if (snap.revision !== t.revision || snap.status !== "running") refresh();
    else jobs.value = snap.jobs;
  });
}
async function read(id?: string, rev?: number) {
  stop();
  if (listMode.value) scrollArea.value?.scrollTo(0, 0);
  listMode.value = false;
  const n = epoch;
  error.value = "";
  loading.value = true;
  mode.value = "read";
  try {
    const list = await api<Summary[]>("/tasks");
    if (n !== epoch) return;
    tasks.value = list;
    const tid =
      id ||
      list.find((t) => t.id === localStorage.getItem(key))?.id ||
      list[0]?.id;
    if (!tid) {
      task.value = undefined;
      if (props.writable) edit();
      return;
    }
    const path = "/tasks/" + tid;
    const [t, h, j] = await Promise.all([
      api<Task>(path + (rev ? "?revision=" + rev : "")),
      api<Entry[]>(path + "/history"),
      rev ? [] : api<Job[]>(path + "/jobs"),
    ]);
    if (n !== epoch) return;
    if (task.value?.id !== t.id) {
      reportProvider.value = "demo";
    }
    if (!rev) history.replaceState(null, "", "#" + props.view + "/" + tid);
    task.value = t;
    entries.value = h;
    jobs.value = j;
    localStorage.setItem(key, tid);
    if (!rev && t.status === "running") listen(t, n);
  } catch (e) {
    if (n === epoch) {
      error.value = message(e);
      if (
        id &&
        task.value?.id === id &&
        task.value.status === "running" &&
        !rev &&
        !task.value.historical
      ) {
        sync.value = "暂时离线，正在重试";
        timer = window.setTimeout(() => read(id), 3000);
      } else task.value = undefined;
    }
  } finally {
    if (n === epoch) loading.value = false;
  }
}
function edit(action = "start") {
  listMode.value = false;
  stop();
  loading.value = false;
  error.value = "";
  mode.value = action;
  month.value =
    action === "start"
      ? filterMonth.value || props.initialMonth
      : task.value?.state.month || props.initialMonth;
  choices.value =
    action === "start"
      ? Object.keys(strategies)
      : [...(task.value?.state.strategies || [])];
  scrollArea.value?.scrollTo(0, 0);
}
async function checkRemote(job: Job) {
  const t = task.value;
  if (!t || busy.value || !props.writable) return;
  busy.value = true;
  try {
    await api("/tasks/" + t.id + "/checks/" + job.remote_key, "POST");
    await read(t.id);
  } catch (e) {
    error.value = e instanceof Error ? e.message : "核查请求失败";
  } finally {
    busy.value = false;
  }
}
async function submit(action: string, extra: Record<string, unknown> = {}) {
  if (busy.value || loading.value) return;
  if (
    action === "cancel" &&
    !confirm("取消这项排程？已提交的后台作业将停止写回。")
  )
    return;
  if (
    action === "adjust_input" &&
    !confirm("调整输入会清空当前候选和选择。历史版本仍可查阅。继续吗？")
  )
    return;
  const t = task.value;
  const start = action === "start";
  if (
    !start &&
    (!t ||
      (!(action === "fork" && t.historical) &&
        !t.allowed_actions.includes(action)))
  )
    return;
  dialog.value?.close();
  busy.value = true;
  error.value = "";
  try {
    const conversation_id = await props.conversation();
    if (disposed) return;
    const path = start ? "/tasks" : "/tasks/" + t!.id + "/resume";
    const body = {
      conversation_id,
      ...(start ? {} : { action, expected_revision: t!.revision }),
      ...extra,
    };
    const data = JSON.stringify([path, body]);
    if (data !== retry.data) retry = { data, key: crypto.randomUUID() };
    const result = await api<Task>(path, "POST", body, retry.key);
    retry = { data: "", key: "" };
    if (disposed) return;
    await read(result.id);
    if (start || action === "generate" || action === "confirm")
      scrollArea.value?.scrollTo(0, 0);
  } catch (e) {
    const msg = message(e);
    if (!disposed && !start && t) await read(t.id);
    error.value = msg;
    scrollArea.value?.scrollTo(0, 0);
  } finally {
    busy.value = false;
  }
}
function review() {
  gap.value = false;
  replace.value = false;
  dialog.value?.showModal();
}
function confirmPlan() {
  const t = task.value;
  if (!t || !selected.value || !can("confirm")) return;
  void submit("confirm", {
    candidate_id: t.state.selected_candidate_id,
    confirmed: true,
    review_token: t.review_token,
    accept_gap: gap.value,
    accept_replacement: replace.value,
  });
}
function refresh() {
  if (busy.value || loading.value || dialog.value?.open) return;
  if (listMode.value) void showList();
  else if (mode.value === "read" && task.value && !task.value.historical)
    void read(task.value.id);
}
defineExpose({ refresh, followHash });
onMounted(() => {
  followHash();
  window.addEventListener("hashchange", followHash);
});
onUnmounted(() => {
  window.removeEventListener("hashchange", followHash);
  disposed = true;
  stop();
});
</script>
<template>
  <div class="planner">
    <div class="desk" ref="scrollArea">
      <section v-if="listMode" class="listing">
        <div class="rowline">
          <h1>{{ listTitle }}</h1>
          <span class="badge">{{ filtered.length }} 条</span>
          <div class="spacer" />
          <button
            v-if="writable"
            class="primary"
            :disabled="busy || loading"
            @click="
              task = undefined;
              edit();
            "
          >
            ＋ 新建排程
          </button>
        </div>
        <div class="box">
          <div class="rowline">
            <label>计划月份 <input type="month" v-model="filterMonth" /></label>
            <select v-model="status" aria-label="任务状态">
              <option value="">全部状态</option>
              <option
                v-for="s in [...new Set(tasks.map((t) => t.status))]"
                :key="s"
                :value="s"
              >
                {{ statusText[s] }}
              </option>
            </select>
            <input type="search" placeholder="搜索任务编号" v-model="search" />
            <button
              @click="
                filterMonth = '';
                status = '';
                search = '';
              "
            >
              重置</button
            ><button @click="showList" :disabled="loading">刷新</button>
          </div>
          <p v-if="error" role="alert" class="warn">{{ error }}</p>
          <div class="list-scroll">
            <table>
              <thead>
                <tr>
                  <th>任务编号</th>
                  <th>计划月份</th>
                  <th>任务版本</th>
                  <th>业务阶段</th>
                  <th>状态</th>
                  <th>更新时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="t in filtered" :key="t.id" @click="read(t.id)">
                  <td :title="t.id">#{{ t.id.slice(0, 8) }}</td>
                  <td>{{ t.month || "待选月份" }}</td>
                  <td>r{{ t.revision }}</td>
                  <td>{{ stageText[t.stage] }}</td>
                  <td>
                    <em :class="t.status">{{
                      progressLabel(statusText[t.status], t.status)
                    }}</em>
                  </td>
                  <td>{{ stamp(t.updated_at) }}</td>
                  <td><button @click.stop="read(t.id)">查看详情</button></td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-if="!filtered.length" class="no-data">
            {{ loading ? "正在读取排程…" : "暂无匹配记录" }}
          </p>
        </div>
      </section>
      <template v-else>
        <button class="return-list" :disabled="busy" @click="historyBack">
          ← 返回{{ listTitle }}
        </button>
        <div class="canvas">
          <div v-if="error" class="warn" role="alert">
            {{ error }}
            <button @click="read()" :disabled="busy">重新读取</button>
          </div>
          <div v-if="loading && !task" class="box">正在读取排程…</div>
          <form
            v-else-if="mode !== 'read'"
            class="box creator"
            @submit.prevent="submit(mode, { month, strategies: choices })"
          >
            <small>生产计划　/　输入选择</small>
            <h1>{{ mode === "start" ? "新建排程任务" : "调整排程输入" }}</h1>
            <p>
              先确定月份和计算策略。保存时将绑定该月最新的需求、优先级、产能与工作日历。
            </p>
            <label
              >计划月份<input required type="month" v-model="month"
            /></label>
            <h3>
              计算策略 <small>可多选 · 已选 {{ choices.length }} 项</small>
            </h3>
            <label class="option" v-for="(name, id) in strategies" :key="id">
              <input type="checkbox" :value="id" v-model="choices" /><span
                ><b>{{ name }}</b
                ><br />{{
                  id === "balanced"
                    ? "尽量减小不同开工日之间的产量波动"
                    : id === "priority_first"
                      ? "优先满足高优先级产品的生产需求"
                      : "先排可用产线少的产品，再优先安排需求量大的产品"
                }}</span
              ></label
            >
            <div class="tools">
              <button
                class="primary"
                :disabled="busy || !month || !choices.length"
              >
                {{ mode === "start" ? "创建任务" : "保存输入" }}
              </button>
              <button
                type="button"
                v-if="task"
                :disabled="busy"
                @click="read(task.id)"
              >
                返回当前任务
              </button>
            </div>
          </form>
          <div v-else-if="!task && !writable" class="box">
            暂无本人排程任务，当前角色仅可查看。
          </div>
          <template v-else-if="task">
            <JobNotice
              v-if="task.status === 'running' && !task.historical"
              :jobs="jobs"
              :report="isReport"
            />
            <div class="titleline">
              <div>
                <small
                  >生产计划　/　#{{ task.id.slice(0, 8) }}　·　r{{
                    task.revision
                  }}</small
                >
                <h1>
                  {{ task.state.month || "待选月份" }} 排程
                  <em :class="task.status">{{
                    task.status === "running" && offline && !task.historical
                      ? "等待服务恢复"
                      : task.status === "running" && task.state.plan_id
                        ? "生成报告中"
                        : statusText[task.status]
                  }}</em>
                </h1>
              </div>
              <div class="tools">
                <button
                  v-if="!task.historical"
                  :disabled="busy || loading"
                  @click="emit('continue', task)"
                >
                  询问 AI
                </button>
                <button
                  v-else-if="writable"
                  class="primary"
                  :disabled="busy || loading"
                  @click="submit('fork')"
                >
                  从 r{{ task.revision }} 创建分支
                </button>
                <button :disabled="busy || loading" @click="read(task.id)">
                  {{ task.historical ? "返回最新版本" : "刷新状态" }}
                </button>
                <button
                  v-if="can('cancel')"
                  :disabled="busy || loading"
                  @click="submit('cancel')"
                >
                  取消任务
                </button>
              </div>
            </div>
            <div class="warn" v-if="task.historical">
              正在查看历史版本 r{{ task.revision }}，仅供阅读。<button
                @click="read(task.id)"
              >
                返回最新版本
              </button>
            </div>
            <div class="box" v-if="task.parent_id">
              分支来源 #{{ task.parent_id.slice(0, 8) }} · r{{
                tasks.find((t) => t.id === task?.id)?.parent_revision
              }}
              <button @click="read(task.parent_id)" :disabled="busy || loading">
                查看原任务
              </button>
            </div>
            <div class="warn" v-if="task.state.simulation">
              这是私有试算，不能直接确认正式计划。可询问 AI
              核对草稿，或调整输入改用生效版本。
            </div>
            <div class="steps">
              <span
                v-for="(text, id, i) in stageText"
                :key="id"
                :class="{
                  here: task.stage === id,
                  past: Object.keys(stageText).indexOf(task.stage) > i,
                }"
                >{{ i + 1 }}　{{ text }}</span
              >
            </div>
            <div class="box context">
              <div>
                <small>输入快照</small
                ><b>{{ task.state.input_id || "待绑定" }}</b>
              </div>
              <div>
                <small>参与策略</small
                ><b>{{
                  task.state.strategies.map((s) => strategies[s]).join(" · ")
                }}</b>
              </div>
              <div>
                <small>业务阶段</small><b>{{ stageText[task.stage] }}</b>
              </div>
              <div class="tools">
                <button
                  v-if="can('update_input') || can('adjust_input')"
                  :disabled="busy || loading"
                  @click="
                    edit(can('update_input') ? 'update_input' : 'adjust_input')
                  "
                >
                  调整输入
                </button>
                <button
                  v-if="can('generate')"
                  class="primary"
                  :disabled="offline || busy || loading"
                  @click="submit('generate', { confirmed: true })"
                >
                  开始排程
                </button>
                <button
                  v-if="can('regenerate')"
                  :disabled="offline || busy || loading"
                  @click="submit('regenerate', { confirmed: true })"
                >
                  重新计算
                </button>
              </div>
            </div>
            <div
              v-if="
                task.state.input_id !== task.current_input_id &&
                !task.historical &&
                !task.state.plan_id
              "
              class="warn"
            >
              输入已变化或尚未绑定，请调整输入后再计算。当前版本
              {{ task.current_input_id || "待选择" }}。
            </div>
            <div
              v-if="
                can('update_input') &&
                !can('generate') &&
                task.state.input_id &&
                task.state.input_id === task.current_input_id
              "
              class="warn"
            >
              此版本没有可排产的需求、开工日或可用产能。请检查基础数据，再调整输入。
            </div>
            <div v-if="task.state.last_error" class="warn">
              {{
                task.state.last_error.code === "REPORT_PARTIAL"
                  ? "部分步骤失败，已生成的内容保留。"
                  : task.state.last_error.code === "REPORT_FAILED"
                    ? "报告生成失败，请检查下方步骤。"
                    : "计算失败 · " +
                      task.state.last_error.code +
                      "，请检查作业和基础数据。"
              }}
              <button
                v-if="can('retry')"
                :disabled="offline || busy"
                @click="submit('retry')"
              >
                {{ isReport ? "重试失败步骤" : "重试" }}</button><button
                v-if="can('dismiss_error')"
                :disabled="busy"
                @click="submit('dismiss_error')"
              >
                清除错误
              </button>
            </div>
            <section
              v-if="jobs.length"
              class="box progressbox"
              aria-live="polite"
            >
              <div class="titleline">
                <h3>
                  <template v-if="isReport">报告生成进度</template
                  ><template v-else
                    >第 {{ jobs[0].generation }} 轮 · 作业进度</template
                  >
                  <small> · 发起于 r{{ jobs[0].task_revision }}</small>
                </h3>
                <b>{{ sync }}　{{ done }} / {{ jobs.length }} 已结束</b>
              </div>
              <a v-if="isReport" :href="'#reports/' + jobs[0].report_id"
                >在报告中心查看 →</a
              >
              <progress :value="done" :max="jobs.length"></progress>
              <div class="jobgrid">
                <div v-for="job in jobs" :key="job.step || job.strategy">
                  <b>{{
                    job.step
                      ? reportSteps[job.step]
                      : strategies[job.strategy ?? ""]
                  }}</b>
                  <em :class="job.status">{{
                    progressLabel(statusText[job.status], job.status)
                  }}</em>
                  <div v-if="job.check_after" style="overflow-wrap: anywhere">
                    <strong
                      v-if="job.attention"
                      role="alert"
                      style="color: #a13e1d"
                      >需人工核对，请联系引擎管理员</strong
                    >
                    <p>
                      {{
                        job.status === "cancelled"
                          ? "已取消，仅追踪迟到结果"
                          : job.remote_state === "pending"
                            ? "已受理，等待外部计算"
                            : "尚未确认结果，禁止重复下发"
                      }}
                    </p>
                    <small
                      >核查 {{ job.check_count }} 次 · 下次
                      {{ stamp(job.check_after) }}<br />操作键
                      {{ job.remote_key }}</small
                    >
                    <button
                      v-if="
                        writable &&
                        (job.attention || job.remote_state === 'unknown')
                      "
                      :disabled="busy"
                      @click="checkRemote(job)"
                    >
                      立即核查（只查询）
                    </button>
                  </div>
                  <small
                    >{{
                      job.attempt ? "第 " + job.attempt + " 次" : "等待领取"
                    }}
                    {{
                      job.retry_at
                        ? " · 重试 " + stamp(job.retry_at)
                        : job.status === "running" && job.heartbeat_at
                          ? " · 心跳 " + stamp(job.heartbeat_at)
                          : ""
                    }}
                    {{ job.error ? " · " + job.error : "" }}
                    {{
                      job.analysis_mode === "ai"
                        ? " · AI 分析"
                        : job.analysis_mode === "fallback"
                          ? " · 已降级为本地规则"
                          : job.analysis_mode === "rules"
                            ? " · 本地规则"
                            : ""
                    }}</small
                  >
                  <template v-if="job.step && job.step !== 'analysis'">
                    <button
                      v-if="
                        job.status === 'failed' &&
                        can('retry') &&
                        jobs[0].status === 'succeeded'
                      "
                      :disabled="offline || busy"
                      @click="submit('retry', { format: job.step })"
                    >
                      仅重试 {{ reportSteps[job.step] }}
                    </button>
                  </template>
                </div>
              </div>
            </section>
            <div v-if="task.state.failed_strategies.length" class="warn">
              部分策略未通过计算
              <button
                v-for="s in task.state.failed_strategies"
                :key="s"
                :disabled="offline || busy || !can('retry_strategy')"
                @click="submit('retry_strategy', { strategy: s })"
              >
                补算{{ strategies[s] }}
              </button>
            </div>
            <div class="box successnote" v-if="task.state.plan_id">
              <b
                >{{
                  task.state.plan_id === task.current_plan_id
                    ? "当月正式计划"
                    : "历史正式计划"
                }}
                · {{ task.state.plan_id }}</b
              >
              <button
                v-if="can('finish')"
                :disabled="busy"
                @click="submit('finish')"
              >
                结束任务
              </button>
            </div>
            <div class="box successnote" v-if="can('export')">
              <b>正式计划报告</b>
              <select v-model="reportProvider" aria-label="摘要方式">
                <option value="demo">本地摘要</option>
                <option value="deepseek">DeepSeek（外发业务摘要）</option>
              </select>
              <button
                class="primary"
                :disabled="offline || busy || loading"
                @click="
                  submit('export', {
                    format: 'pdf',
                    provider: reportProvider,
                  })
                "
              >
                后台生成报告
              </button>
            </div>
            <div class="warn" v-if="task.missing_candidates.length">
              部分候选明细缺失，请重新计算。
            </div>
            <Comparison
              v-if="task.state.candidate_ids.length"
              :task="task"
              :key="task.id + task.state.generation"
              :disabled="!writable || busy || loading"
              @choose="submit('select', { candidate_id: $event })"
              @review="review"
            />
            <section class="box">
              <h3>操作时间线 <small>点击版本只读回看</small></h3>
              <div class="timeline">
                <button
                  v-for="entry in entries"
                  :key="entry.revision"
                  :class="{ current: entry.revision === task.revision }"
                  :disabled="busy || loading"
                  @click="
                    read(task.id, entry.revision);
                    scrollArea?.scrollTo(0, 0);
                  "
                >
                  <b
                    >r{{ entry.revision }} ·
                    {{ actions[entry.action] || entry.action }}</b
                  ><small>{{ stamp(entry.created_at) }}</small>
                </button>
              </div>
            </section>
            <dialog ref="dialog" aria-labelledby="review-title">
              <template v-if="selected">
                <h2 id="review-title">核对正式生产计划</h2>
                <p>
                  {{ task.state.month }} · r{{ task.revision }} ·
                  {{
                    selected.strategies.map((s) => strategies[s]).join(" / ")
                  }}
                </p>
                <b
                  >排产 {{ selected.metrics.produced }} 件 ·
                  {{ gaps(selected) }}</b
                >
                <label v-if="selected.metrics.shortage" class="option"
                  ><input type="checkbox" v-model="gap" />我接受
                  {{ selected.metrics.shortage }} 件未满足需求</label
                >
                <label v-if="task.state.expected_plan_id" class="option"
                  ><input
                    type="checkbox"
                    v-model="replace"
                  />我同意替换本月现行计划 #{{
                    task.state.expected_plan_id.slice(0, 8)
                  }}，原计划保留为历史版本</label
                >
                <p>确认后将写入正式计划，不能在本任务内改选。</p>
                <div class="tools">
                  <button @click="dialog?.close()">返回检查</button
                  ><button
                    class="primary"
                    :disabled="
                      busy ||
                      (!!selected.metrics.shortage && !gap) ||
                      (!!task.state.expected_plan_id && !replace)
                    "
                    @click="confirmPlan"
                  >
                    确认写入正式计划
                  </button>
                </div>
              </template>
            </dialog>
          </template>
        </div>
      </template>
    </div>
  </div>
</template>
