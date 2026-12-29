<script setup lang="ts">
import JobNotice from "./JobNotice.vue";
import { offline, progressLabel } from "./workerHealth";
import { computed, ref, onMounted, onUnmounted, watch } from "vue";
import { api, type Draft, type Turn, type Schedule } from "./api";
import {
  gaps,
  strategies,
  reportSteps,
  statusText,
  stageText,
  type Task,
  type Job,
} from "./planning";
const props = defineProps<{
  turn: Turn;
  cid: string;
  username: string;
  latest: boolean;
  blocked: boolean;
}>();
const emit = defineEmits<{
  anchor: [ref: { id: string; revision: number }];
  scroll: [];
  applied: [month: string];
  changed: [];
  open: [];
}>();
const p = computed(() => props.turn.schedule!);
const task = ref<Task>(),
  jobs = ref<Job[]>([]),
  busy = ref(false),
  error = ref(""),
  review = ref(false),
  gap = ref(false),
  replace = ref(false);
const current = computed(() => task.value);
const selected = computed(
  () => task.value?.candidates[task.value.state.selected_candidate_id ?? ""],
);
const stale = computed(
  () =>
    !p.value.handled &&
    ["change", "fork", "regenerate", "trial", "sync"].includes(
      p.value.action,
    ) &&
    !!task.value &&
    p.value.revision !== task.value.revision,
);
const draft = computed(() =>
  p.value.action === "change" && !p.value.handled
    ? props.turn.draft
    : task.value?.trial_draft,
);
const ready = computed(
  () =>
    !props.blocked &&
    !busy.value &&
    props.latest &&
    (!p.value.task_id || !!task.value),
);
const labels: Record<string, string> = {
  start: "创建并开始排程",
  trial: "开始私有试算",
  regenerate: "重新生成计划",
  sync: "用最新生效输入重算",
  fork: "从 r" + p.value.parent_revision + " 创建分支",
};
const pending = computed(
  () =>
    !p.value.handled &&
    (p.value.action === "change" || !!labels[p.value.action]),
);
const field: Record<string, string> = {
  quantity: "需求",
  daily_capacity: "日产能",
  products: "支持产品",
  priority: "优先级",
  is_working: "开工",
};
function fmt(value: unknown) {
  return (
    (
      {
        true: "是",
        false: "否",
        high: "高",
        medium: "中",
        low: "低",
      } as Record<string, string>
    )[String(value)] ?? String(value)
  );
}
function can(action: string) {
  return task.value?.allowed_actions.includes(action);
}
let stream: EventSource | undefined,
  epoch = 0,
  timer: number,
  disposed = false;
function stop() {
  epoch++;
  stream?.close();
  clearTimeout(timer);
}
function open() {
  emit("open");
  if (p.value.task_id)
    localStorage.setItem("fp.planning." + props.username, p.value.task_id);
  location.hash = "planning/" + (p.value.task_id || "");
}
async function load() {
  stop();
  const n = epoch;
  const id = p.value.task_id;
  if (!id || !props.latest || disposed) return;
  try {
    const t = await api<Task>("/tasks/" + id);
    if (n !== epoch) return;
    task.value = t;
    review.value = false;
    gap.value = replace.value = false;
    emit("anchor", { id: t.id, revision: t.revision });
    if (t.status === "running") {
      const s = new EventSource(
        "/api/v1/tasks/" + id + "/events?after=" + t.last_seq,
      );
      stream = s;
      s.addEventListener("progress", (e) => {
        if (n !== epoch) return;
        const frame = JSON.parse(e.data);
        jobs.value = frame.jobs;
        if (frame.revision !== t.revision) void load();
      });
      s.addEventListener("revision", () => {
        if (n === epoch) void load();
      });
      s.onerror = () => {
        s.close();
        if (n === epoch) timer = window.setTimeout(load, 1800);
      };
    }
    emit("scroll");
  } catch (e) {
    error.value = (e as Error).message;
    if (n === epoch && task.value?.status === "running")
      timer = window.setTimeout(load, 3000);
  }
}
async function act(
  action: string,
  source?: Draft & { turn_id?: string },
  candidate_id?: string,
) {
  if (!ready.value) return;
  if (
    action === "apply" &&
    !confirm("保存所列约束到当月生效版本，并重新计算？原候选仍可在时间线查看。")
  )
    return;
  if (action === "discard" && !confirm("放弃这份约束草稿？不会修改基础数据。"))
    return;
  busy.value = true;
  error.value = "";
  stop();
  try {
    const t = task.value;
    if (action === "select" || action === "confirm") {
      if (!t) return;
      await api(
        "/tasks/" + t.id + "/resume",
        "POST",
        {
          conversation_id: props.cid,
          expected_revision: t.revision,
          action,
          candidate_id,
          ...(action === "confirm"
            ? {
                confirmed: true,
                review_token: t.review_token,
                accept_gap: gap.value,
                accept_replacement: replace.value,
              }
            : {}),
        },
        crypto.randomUUID(),
      );
    } else {
      const tid = source?.turn_id || props.turn.id;
      const result = await api<Schedule>(
        "/turns/" + tid + "/schedule",
        "POST",
        {
          action,
          expected_revision: source?.turn_id ? t?.revision : p.value.revision,
        },
      );
      if (tid === props.turn.id) props.turn.schedule = result;
      if (action === "apply") emit("applied", p.value.month.slice(0, 7));
      if (action === "apply" || action === "discard") {
        if (source)
          source.status = action === "apply" ? "applied" : "cancelled";
      }
    }
    emit("changed");
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    if (!disposed) await load();
    busy.value = false;
  }
}
onMounted(load);
watch(
  () => props.latest,
  (v) => {
    if (v) void load();
    else stop();
  },
);
onUnmounted(() => {
  disposed = true;
  stop();
});
</script>
<template>
  <section class="scard">
    <div class="srow">
      <b>{{ p.month }} · 排程助手</b
      ><button v-if="p.task_id" @click="open">查看工作台 ↗</button>
    </div>
    <small v-if="!latest"
      >历史提议 · {{ p.handled ? "已处理" : "只读" }}
      {{ p.task_id ? "#" + p.task_id.slice(0, 8) : "" }}</small
    >
    <template v-else>
      <div v-if="current" class="srow">
        <span
          >#{{ current.id.slice(0, 8) }} · r{{ current.revision }} ·
          {{ stageText[current.stage] }} ·
          {{ progressLabel(statusText[current.status], current.status) }}</span
        ><button
          :disabled="busy"
          @click="
            error = '';
            load();
          "
        >
          刷新
        </button>
      </div>
      <div v-else-if="!p.handled">生效输入 v{{ p.version }} · 尚未开始</div>
      <p v-if="blocked">
        请核对操作权限、当前版本和表单状态，等待本轮回复结束。
      </p>
      <p role="alert" v-if="error" class="err">{{ error }}</p>
      <p v-if="stale" class="warning">
        提议基于 r{{ p.revision }}，任务已更新。请根据下方最新状态重新提问。
      </p>
      <template v-if="current?.status === 'running'">
        <JobNotice :jobs="jobs" :report="!!jobs[0]?.step" />
        <div v-for="job in jobs" :key="job.step || job.strategy">
          {{
            job.step ? reportSteps[job.step] : strategies[job.strategy ?? ""]
          }}
          · {{ progressLabel(statusText[job.status], job.status) }} · 第
          {{ job.attempt }} 次
          <strong v-if="job.attention">请到排程工作台核对外部结果</strong>
        </div>
      </template>
      <div v-if="current?.state.simulation" class="warning">
        私有试算 · 未修改生效数据，不能直接确认正式计划。<span
          v-if="!draft || draft.status !== 'pending'"
          >发送「刷新约束并重算」可切回生效输入。</span
        >
      </div>
      <div v-if="draft" class="delta">
        <b>约束草稿 · 基于 v{{ draft.base_version }}</b>
        <div v-for="c in draft.changes" :key="c.target + c.kind">
          <template v-for="(v, k) in c.after" :key="k"
            ><div v-if="fmt(c.before[k]) !== fmt(v)">
              {{ c.target }} · {{ field[k] }}　{{ fmt(c.before[k]) }} →
              <b>{{ fmt(v) }}</b>
            </div></template
          >
        </div>
        <div
          class="srow"
          v-if="
            draft.status === 'pending' &&
            !stale &&
            current?.status !== 'running'
          "
        >
          <button
            v-if="!p.handled && p.action === 'change'"
            class="primary"
            :disabled="offline || !ready"
            @click="act('trial')"
          >
            仅试算
          </button>
          <button :disabled="offline || !ready" @click="act('apply', draft)">
            保存约束并重算
          </button>
          <button :disabled="!ready" @click="act('discard', draft)">
            放弃草稿
          </button>
        </div>
        <small v-else-if="draft.status !== 'pending'">{{
          draft.status === "applied"
            ? "已保存"
            : draft.status === "cancelled"
              ? "已放弃"
              : "草稿已过期或版本冲突，请重新提议。"
        }}</small>
      </div>
      <p v-if="p.decision === 'discard'">草稿已放弃，生效输入没有改变。</p>
      <button
        v-if="!p.handled && labels[p.action] && !stale"
        class="primary"
        :disabled="offline || !ready"
        @click="act('run')"
      >
        {{ labels[p.action] }}
      </button>
      <template v-if="current">
        <p v-if="pending && current.state.candidate_ids.length" class="warning">
          下方是操作前的方案，尚未按本次提议重算。
        </p>
        <p
          v-if="
            !pending &&
            selected &&
            can('select') &&
            !can('confirm') &&
            !current.state.simulation
          "
          class="warning"
        >
          确认凭证失效或现行计划已变化，请重新核对方案。
        </p>
        <p v-if="current.parent_id">
          分支来源 #{{ current.parent_id.slice(0, 8) }} ·
          发送「重新生成计划」继续。
        </p>
        <p
          v-if="
            !current.state.simulation &&
            current.state.input_id !== current.current_input_id &&
            !current.state.plan_id
          "
          class="warning"
        >
          输入已变化。请发送「刷新约束并重算」。
        </p>
        <p v-if="current.state.last_error" class="warning">
          计算失败，请到工作台查看作业并重试。
        </p>
        <template v-for="(id, i) in current.state.candidate_ids" :key="id">
          <div
            class="srow candidate"
            v-if="current.candidates[id]"
            :class="{ chosen: id === current.state.selected_candidate_id }"
          >
            <div>
              <b
                >方案 {{ String.fromCharCode(65 + i) }} ·
                {{
                  current.candidates[id].strategies
                    .map((s) => strategies[s])
                    .join(" / ")
                }}</b
              >
              <br />排产 {{ current.candidates[id].metrics.produced }} 件 ·
              {{ gaps(current.candidates[id]) }}
              <small v-if="!stale && p.candidate === id"> · 本轮指定</small>
            </div>
            <button
              v-if="!pending && can('select')"
              :disabled="!ready"
              @click="act('select', undefined, id)"
            >
              {{
                current.state.selected_candidate_id === id
                  ? "重新核对"
                  : "选择方案 " + String.fromCharCode(65 + i)
              }}
            </button>
            <b v-if="current.state.selected_candidate_id === id">✓ 已选</b>
          </div></template
        >
        <p v-if="current.state.plan_id">
          已确认正式计划 #{{ current.state.plan_id.slice(0, 8) }}。
        </p>
        <template v-if="!pending && can('confirm') && selected">
          <button
            v-if="!review"
            class="primary"
            :disabled="!ready"
            @click="
              review = true;
              gap = replace = false;
              emit('scroll');
            "
          >
            核对正式计划
          </button>
          <div v-else class="delta">
            <b
              >{{ current.state.month }} ·
              {{ selected.strategies.map((s) => strategies[s]).join(" / ") }} ·
              {{ gaps(selected) }}</b
            >
            <label v-if="selected.metrics.shortage"
              ><input type="checkbox" v-model="gap" />接受
              {{ selected.metrics.shortage }} 件未满足需求</label
            >
            <label v-if="current.state.expected_plan_id"
              ><input type="checkbox" v-model="replace" />替换本月现行计划 #{{
                current.state.expected_plan_id.slice(0, 8)
              }}</label
            >
            <button
              class="primary"
              :disabled="
                !ready ||
                (!!selected.metrics.shortage && !gap) ||
                (!!current.state.expected_plan_id && !replace)
              "
              @click="
                act('confirm', undefined, current.state.selected_candidate_id!)
              "
            >
              确认写入正式计划
            </button>
            <button @click="review = false">返回</button>
          </div>
        </template>
      </template></template
    >
  </section>
</template>
<style scoped>
.scard {
  margin-top: 14px;
  padding: 16px;
  display: grid;
  gap: 12px;
  border: 1px solid #b6ded5;
  border-radius: 15px;
  background: #f6fcfa;
  overflow-wrap: anywhere;
  font-size: 14px;
}
.srow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
button:not(.primary) {
  color: #086f61;
  border: 1px solid #c1dfda;
  background: white;
}
.candidate,
.delta {
  padding: 12px;
  background: white;
  border: 1px solid #d7e5e2;
  border-radius: 10px;
}
.chosen {
  border-color: #087765;
  background: #dcf6ed;
}
.delta {
  display: grid;
  gap: 9px;
}
.scard input {
  width: auto;
  margin-right: 9px;
  accent-color: #087765;
}
.scard p {
  margin: 0;
}
.warning {
  color: #8b460a;
}
</style>
