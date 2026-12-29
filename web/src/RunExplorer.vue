<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "./api";
type Info = Record<string, unknown>;
type Item = {
  id: string;
  username: string;
  activity: string;
  title?: string;
  n?: number;
  failed?: number;
  tokens?: number;
  tasks?: number;
  chat_ms?: number;
  month?: string;
  status?: string;
  revision?: number;
  generation?: number;
  resource?: string;
  details?: Info;
  outcome?: string;
};
type Span = {
  id: string;
  parent: string;
  name: string;
  kind: string;
  start: number | null;
  end: number | null;
  status: string;
  info: Info;
};
const props = defineProps<{
  mode: string;
  minutes: number;
  revision: number;
}>();
defineEmits<{ lookup: [id: string] }>();
const list = ref<Item[]>([]),
  nodes = ref<Span[]>([]),
  chosen = ref(""),
  focus = ref(""),
  search = ref(""),
  query = ref(""),
  offset = ref(0),
  more = ref(false),
  error = ref(""),
  busy = ref(false),
  now = ref(Date.now()),
  closed = ref(new Set<string>()),
  http = ref(false),
  scope = ref(""),
  filter = ref("all");
const names: Record<string, string> = {
  completed: "已完成",
  succeeded: "成功",
  success: "成功",
  failed: "失败",
  running: "运行中",
  pending: "待处理",
  waiting: "等待",
  queued: "排队",
  retry: "待重试",
  cancelled: "已取消",
  unknown: "待核查",
  streaming: "回复中",
  interrupted: "中断",
  denied: "拒绝",
  conflict: "冲突",
};
const kinds: Record<string, string> = {
  http: "接口",
  model: "模型",
  tool: "工具",
  wait: "等待",
  attempt: "尝试",
  step: "步骤",
  queue: "排队",
  report: "报告",
  action: "状态流转",
  turn: "聊天",
  task: "任务",
  worker: "Worker",
  operation: "排程",
  strategy: "策略",
  event: "事件",
};
const label: Record<string, string> = {
  answer: "回答",
  first_ms: "首字 ms",
  provider: "服务商",
  model: "模型",
  tokens: "Token",
  input_tokens: "输入 Token",
  output_tokens: "输出 Token",
  elapsed_ms: "耗时 ms",
  task: "任务",
  task_id: "任务",
  operation_id: "操作",
  generation: "计算轮次",
  attempt: "尝试次数",
  owner: "执行者",
  source: "源码入口",
  kind: "类型",
  error: "错误",
  status: "状态",
  stage: "阶段",
  input_id: "输入快照",
  simulation: "试算",
  plan_id: "正式计划",
  revision: "修订",
  candidate_ids: "候选",
  conversation: "会话",
  matched: "命中",
  bytes: "文件字节",
  mode: "摘要模式",
  action: "动作",
  proposal: "提议",
  operation: "操作",
  strategy: "策略",
  step: "步骤",
  error_code: "错误码",
  started_ms: "调用开始 ms",
  batch_ms: "整批 ms",
  count: "数量",
  page: "页面",
  saved_ms: "状态保存耗时 ms",
};
const titles: Record<string, string> = {
  "task.card.run": "已发起首次计算",
  "task.card.apply": "已保存并重算",
  "task.card.trial": "已提交私有试算",
  "draft.pending": "创建待确认草稿",
  "draft.applied": "草稿已生效",
  "input.apply": "保存输入版本",
  query_production_demand: "查询生产需求",
  query_production_capacity: "查询生产能力",
  query_working_calendar: "查询工作日历",
  query_product_priority: "查询产品优先级",
  navigate_page: "页面定位",
  propose_schedule: "生成排程卡片",
  propose_report: "生成报告卡片",
};
function display(n: Span) {
  if (n.kind === "operation") {
    const a = nodes.value.find((x) => x.id === n.parent);
    const type = a?.info.simulation
      ? "私有试算"
      : n.name.startsWith("第 1 轮")
        ? "首次计算"
        : a?.info.input_id &&
            nodes.value.some(
              (x) =>
                x.kind === "action" &&
                x.info.action === "adjust_input" &&
                x.info.input_id === a.info.input_id,
            )
          ? "保存重算"
          : "重算";
    return n.name.replace("策略并行", type + " · 并行策略");
  }
  return titles[n.name] || n.name;
}
const state = (s?: string) => (s ? names[s] || s : "—");
const bad = (s?: string) =>
  ["failed", "denied", "conflict", "interrupted", "unknown", "retry"].includes(
    s || "",
  );
const stamp = (t: string | number | null) =>
  t == null
    ? "—"
    : new Date(t).toLocaleString("zh-CN", {
        hour12: false,
        year: "numeric",
        month: "numeric",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        fractionalSecondDigits: 3,
      });
const duration = (v?: number | null) =>
  v == null
    ? "—"
    : v < 1000
      ? v + " ms"
      : v < 60000
        ? (v / 1000).toFixed(2) + " s"
        : (v / 60000).toFixed(1) + " 分";
const elapsed = (n: Span) =>
  n.start == null
    ? null
    : n.end != null
      ? Math.max(0, n.end - n.start)
      : ["running", "streaming", "queued", "retry"].includes(n.status)
        ? Math.max(0, now.value - n.start)
        : null;
const active = computed(() => list.value.find((x) => x.id === chosen.value));
const selected = computed(() => nodes.value.find((x) => x.id === focus.value));
const info = computed<Info>(() => ({
  ...selected.value?.info,
  ...((selected.value?.info.details as Info) || {}),
  details: undefined,
}));
const visible = computed(() =>
  nodes.value.filter((x) => http.value || x.kind !== "http"),
);
const groups = computed(() => {
  const children = new Map<string, Span[]>();
  for (const n of visible.value) {
    const arr = children.get(n.parent) || [];
    arr.push(n);
    children.set(n.parent, arr);
  }
  return children;
});
const roots = computed(() => groups.value.get("") || []);
const tree = computed(() => {
  const out: { n: Span; level: number; branch: boolean }[] = [];
  function walk(n: Span, level: number) {
    const sub = groups.value.get(n.id) || [];
    out.push({ n, level, branch: !!sub.length });
    if (!closed.value.has(n.id))
      for (const child of sub) walk(child, level + 1);
  }
  for (const n of roots.value)
    if (!scope.value || scope.value === n.id) walk(n, 0);
  return out;
});
const scoped = computed(() => {
  if (!scope.value) return visible.value;
  const selectedRoot = roots.value.find((n) => n.id === scope.value);
  const items = selectedRoot ? [selectedRoot] : [];
  for (const n of items) items.push(...(groups.value.get(n.id) || []));
  return items;
});
const bounds = computed(() => {
  let start = Infinity,
    end = 0;
  for (const n of scoped.value)
    if (n.start != null) {
      start = Math.min(start, n.start);
      end = Math.max(end, n.start + (elapsed(n) || 0));
    }
  return { start, range: Math.max(1, end - start) };
});
function bar(n: Span) {
  const { start, range } = bounds.value;
  return {
    left: (100 * ((n.start ?? start) - start)) / range + "%",
    width: (100 * (elapsed(n) || 0)) / range + "%",
  };
}
function toggle(id: string) {
  if (closed.value.has(id)) closed.value.delete(id);
  else closed.value.add(id);
}
function unionMillis(items: Span[]) {
  const times = items
    .filter(
      (n) =>
        n.start != null &&
        elapsed(n) != null &&
        n.kind !== "wait" &&
        n.kind !== "http",
    )
    .map((n) => [n.start!, n.start! + elapsed(n)!] as const)
    .sort((a, b) => a[0] - b[0]);
  let total = 0,
    last = 0;
  for (const [a, b] of times) {
    total += Math.max(0, b - Math.max(last, a));
    last = Math.max(last, b);
  }
  return total;
}
const summaries = computed(() => {
  const result = new Map<string, string>();
  for (const root of roots.value) {
    const all: Span[] = [root];
    for (const item of all) all.push(...(groups.value.get(item.id) || []));
    const jobs = all.filter(
      (n) => n.kind === "operation" || n.kind === "report",
    );
    const errors = all.some((n) => bad(n.status));
    const parts = jobs.map(
      (n) =>
        display(n).replace(/第 .*?轮 · | · 并行策略/g, "") +
        " " +
        duration(elapsed(n)),
    );
    if (root.kind === "task") {
      const actions = all.filter((n) =>
        ["select", "confirm"].includes(String(n.info.action)),
      );
      parts.push(...actions.map((n) => n.name));
    }
    if (jobs.length) parts.push("合计 " + duration(unionMillis(all)));
    if (errors) parts.push("有异常");
    result.set(root.id, parts.join(" · "));
  }
  return result;
});
function zoom() {
  focus.value = scope.value || roots.value[0]?.id || "";
  if (scope.value) closed.value.delete(scope.value);
}
function inspect(n: Span) {
  focus.value = n.id;
  if (!n.parent) closed.value.delete(n.id);
}
const top = computed(() => {
  const items = scoped.value,
    models = items.filter((n) => n.kind === "model");
  return [
    ["已记录处理", duration(unionMillis(items))],
    ["模型调用", models.length],
    [
      "实测 Token",
      models.some(
        (n) => n.info.details && (n.info.details as Info).tokens != null,
      )
        ? models
            .reduce(
              (sum, n) => sum + Number((n.info.details as Info).tokens || 0),
              0,
            )
            .toLocaleString()
        : "—",
    ],
    ["工具", items.filter((n) => n.kind === "tool").length],
    ["排程", items.filter((n) => n.kind === "operation").length],
    ["异常节点", items.filter((n) => bad(n.status)).length],
  ];
});
let epoch = 0;
const root = "/monitor/explorer/view?";
async function load(reset = false) {
  const ticket = ++epoch;
  if (reset) {
    nodes.value = [];
    chosen.value = "";
    scope.value = "";
    focus.value = "";
    closed.value.clear();
  }
  busy.value = true;
  error.value = "";
  try {
    const res = await api<{ items: Item[]; more: boolean }>(
      root +
        new URLSearchParams({
          mode: props.mode,
          q: query.value,
          offset: String(offset.value),
          minutes: String(props.minutes),
        }),
    );
    if (ticket !== epoch) return;
    list.value = res.items;
    more.value = res.more;
    if (props.mode === "models") return;
    const id =
      filtered.value.find((i) => i.id === chosen.value)?.id ||
      filtered.value[0]?.id;
    if (!id) {
      nodes.value = [];
      chosen.value = "";
      return;
    }
    await pick(id, ticket);
  } catch (e) {
    if (ticket === epoch) {
      error.value = (e as Error).message;
      nodes.value = [];
      list.value = [];
    }
  } finally {
    if (ticket === epoch) busy.value = false;
  }
}
async function pick(id: string, ticket = ++epoch) {
  if (chosen.value !== id) {
    chosen.value = id;
    nodes.value = [];
    closed.value.clear();
    scope.value = "";
    focus.value = "";
  }
  busy.value = true;
  error.value = "";
  try {
    const res = await api<{ nodes: Span[]; now: number }>(
      root +
        (props.mode === "chat" ? "conversation=" : "task=") +
        encodeURIComponent(id),
    );
    if (ticket !== epoch) return;
    const initial = !nodes.value.length;
    nodes.value = res.nodes;
    if (initial && props.mode === "chat")
      closed.value = new Set(roots.value.map((n) => n.id));
    now.value = res.now;
    if (!selected.value) focus.value = roots.value[0]?.id || "";
  } catch (e) {
    if (ticket === epoch) {
      error.value = (e as Error).message;
      nodes.value = [];
    }
  } finally {
    if (ticket === epoch) busy.value = false;
  }
}
function page(n: number) {
  offset.value = n;
  query.value = search.value;
  void load(true);
}
watch(
  () => props.revision,
  () => load(),
  { immediate: true },
);
watch(
  () => props.minutes,
  () => page(0),
);
const filtered = computed(() =>
  list.value.filter(
    (i) => filter.value === "all" || bad(i.status || i.outcome) || i.failed,
  ),
);
watch(filter, () => {
  const first = filtered.value[0];
  if (
    props.mode !== "models" &&
    first &&
    !filtered.value.includes(active.value!)
  )
    void pick(first.id);
});
</script>
<template>
  <section class="explorer">
    <form class="controls" @submit.prevent="page(0)">
      <input
        type="search"
        v-model="search"
        :placeholder="
          mode === 'chat'
            ? '会话标题、用户、会话或任务编号'
            : mode === 'plans'
              ? '用户、月份或任务编号'
              : '用户、模型或来源编号'
        "
      />
      <button class="primary">搜索</button>
      <select v-model="filter" aria-label="筛选本页">
        <option value="all">本页全部</option>
        <option value="bad">
          {{ mode === "chat" ? "聊天失败" : "异常记录" }}
        </option>
      </select>
      <span class="space"></span
      ><small>{{
        busy ? "正在同步…" : "第 " + (offset / 30 + 1) + " 页"
      }}</small>
      <button type="button" :disabled="!offset" @click="page(offset - 30)">
        上一页</button
      ><button type="button" :disabled="!more" @click="page(offset + 30)">
        下一页
      </button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="empty" v-else-if="!filtered.length && !busy">
      当前范围没有匹配记录。可扩大时间范围或清除筛选。{{
        mode === "models" ? "本地规则不会产生模型调用。" : ""
      }}
    </div>
    <div v-if="mode === 'models' && filtered.length" class="models">
      <table>
        <thead>
          <tr>
            <th>调用时间 / 用户</th>
            <th>场景 · 模型</th>
            <th>输入 / 输出</th>
            <th>总 Token</th>
            <th>耗时</th>
            <th>结果</th>
            <th>来源</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="m in filtered" :key="m.id">
            <td>{{ stamp(m.activity) }}<br />{{ m.username }}</td>
            <td>{{ m.details?.kind }}<br />{{ m.details?.model }}</td>
            <td>
              {{ m.details?.input_tokens ?? "—" }} /
              {{ m.details?.output_tokens ?? "—" }}
            </td>
            <td>{{ m.details?.tokens ?? "—" }}</td>
            <td>{{ duration(Number(m.details?.elapsed_ms)) }}</td>
            <td :class="{ bad: bad(m.outcome) }">{{ state(m.outcome) }}</td>
            <td>
              <button @click="$emit('lookup', m.resource!)">
                {{ m.resource?.slice(0, 8) }} ↗
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else-if="mode !== 'models' && filtered.length" class="run-workspace">
      <div class="runs">
        <strong
          >{{ mode === "chat" ? "会话列表" : "排程任务" }} ·
          {{ filtered.length }}</strong
        >
        <button
          v-for="i in filtered"
          :key="i.id"
          :class="{ chosen: i.id === chosen }"
          @click="pick(i.id)"
        >
          <b>{{ i.title || i.month + " · " + i.id.slice(0, 8) }}</b>
          <small>{{ i.username }} · {{ stamp(i.activity) }}</small>
          <template v-if="mode === 'chat'"
            ><span
              >{{ i.n }} 轮对话 · {{ i.tasks }} 任务 ·
              {{ duration(i.chat_ms) }}</span
            ><small
              >{{ i.tokens ?? "—" }} 聊天 Token
              <em v-if="i.failed">{{ i.failed }} 失败</em></small
            ></template
          >
          <span v-else
            >r{{ i.revision }} · 第 {{ i.generation }} 轮 ·
            {{ state(i.status) }}</span
          >
        </button>
      </div>
      <div class="run-main" v-if="active && filtered.includes(active)">
        <div class="headline">
          <div>
            <h3>{{ active.title || active.month + " 排程" }}</h3>
            <small>{{ active.id }}</small>
          </div>
          <button @click="$emit('lookup', active.id)" v-if="mode === 'plans'">
            查原始链路 ↗
          </button>
        </div>
        <div class="run-metrics">
          <div v-for="[name, value] in top" :key="name">
            <small>{{ name }}</small><b>{{ value }}</b>
          </div>
        </div>
        <div class="controls">
          <select v-model="scope" @change="zoom" aria-label="缩放时间轴">
            <option value="">完整时间轴</option>
            <option v-for="n in roots" :value="n.id" :key="n.id">
              {{ n.name.slice(0, 32) }}
            </option>
          </select>
          <button @click="closed.clear()">展开全部</button
          ><button @click="closed = new Set(nodes.map((n) => n.id))">
            收起全部
          </button>
          <label><input type="checkbox" v-model="http" /> HTTP</label>
        </div>
        <div class="body">
          <div class="timeline">
            <div class="line header">
              <b>执行链路 · {{ tree.length }}</b
              ><small>0 → {{ duration(bounds.range) }}</small
              ><small>耗时</small>
            </div>
            <div class="scroll">
              <div
                v-for="{ n, level, branch } in tree"
                :key="n.id"
                class="line"
                :class="{
                  picked: n.id === focus,
                  bad: bad(n.status),
                  wait: n.kind === 'wait',
                }"
                :data-kind="n.kind"
              >
                <div class="title" :style="{ paddingLeft: level * 13 + 'px' }">
                  <button
                    v-if="branch"
                    class="arrow"
                    :aria-label="closed.has(n.id) ? '展开' : '收起'"
                    @click="toggle(n.id)"
                  >
                    {{ closed.has(n.id) ? "▸" : "▾" }}</button><span
                    class="spacer"
                    v-else
                  ></span>
                  <button class="txt" :title="n.name" @click="inspect(n)">
                    {{ display(n)
                    }}<small
                      >{{ n.kind === "action" ? "当时状态 · " : ""
                      }}{{ state(n.status)
                      }}{{
                        n.kind === "turn"
                          ? " · " + (n.info.tokens ?? "—") + " Token"
                          : ""
                      }}</small
                    ><small class="linked" v-if="summaries.get(n.id)">{{
                      summaries.get(n.id)
                    }}</small>
                  </button>
                </div>
                <div class="track" :title="stamp(n.start)">
                  <span v-if="n.start != null" :style="bar(n)"></span>
                </div>
                <button class="elapsed" @click="inspect(n)">
                  {{
                    n.start === n.end &&
                    ["action", "event", "task"].includes(n.kind)
                      ? "时点"
                      : duration(elapsed(n))
                  }}
                </button>
              </div>
              <p v-if="!tree.length" class="empty">
                {{ busy ? "正在读取链路…" : "尚无执行记录" }}
              </p>
            </div>
          </div>
          <div class="details" v-if="selected">
            <small
              >{{ kinds[selected.kind] }} · {{ state(selected.status) }}</small
            >
            <h4>{{ display(selected) }}</h4>
            <b>{{
              ["event", "task", "action"].includes(selected.kind) &&
              selected.start === selected.end
                ? "事件时点"
                : duration(elapsed(selected))
            }}</b>
            <dl>
              <dt>开始</dt>
              <dd>{{ stamp(selected.start) }}</dd>
              <dt>结束</dt>
              <dd>{{ stamp(selected.end) }}</dd>
              <template v-if="titles[selected.name]"
                ><dt>事件标识</dt>
                <dd>{{ selected.name }}</dd></template
              >
              <dt>节点编号</dt>
              <dd>{{ selected.id }}</dd>
              <template v-for="(value, k) in info" :key="k"
                ><template v-if="value != null"
                  ><dt>{{ label[k] || k }}</dt>
                  <dd>
                    {{
                      typeof value === "object"
                        ? JSON.stringify(value, null, 2)
                        : value
                    }}
                  </dd></template
                ></template
              >
            </dl>
            <button
              v-if="['task', 'report', 'turn', 'http'].includes(selected.kind)"
              @click="$emit('lookup', selected.id)"
            >
              查原始链路 ↗
            </button>
          </div>
        </div>
        <small class="hint"
          >上方指标随时间轴选择变化。每轮右侧为聊天耗时，合计包含关联排程与报告。处理时长取已记录的聊天、作业等区间并集，排除操作之间的空档。灰色表示等待，竖线表示时点。选择单轮可放大时间轴。仅本人可见对话正文，旧数据未采集的指标显示
          —。</small
        >
      </div>
    </div>
  </section>
</template>

<style scoped>
.explorer {
  container-type: inline-size;
  color: #153e45;
  font-size: 14px;
}
.explorer :is(input, select, button) {
  font: inherit;
  color: inherit;
  min-width: 0;
}
.explorer button,
.controls select,
.controls input[type="search"] {
  background: white;
  border: 1px solid #c8dfda;
  border-radius: 8px;
  padding: 8px 11px;
  cursor: pointer;
}
.explorer button:hover,
.explorer .chosen {
  background: #def5ed;
  border-color: #139182;
}
.explorer button:disabled {
  opacity: 0.45;
  cursor: default;
}
.controls,
.headline {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.space {
  flex: 1;
}
.controls select {
  max-width: 46%;
}
.controls input[type="search"] {
  width: min(320px, 100%);
  cursor: text;
}
.controls .primary {
  background: #006f65;
  color: white;
}
.controls .primary:hover {
  background: #005e56;
}
.run-workspace {
  display: grid;
  grid-template-columns: 218px minmax(0, 1fr);
  gap: 16px;
}
.runs,
.run-main,
.details,
.timeline,
.models {
  min-width: 0;
  background: white;
  border: 1px solid #d5e5e1;
  border-radius: 14px;
  padding: 14px;
}
.runs {
  max-height: 820px;
  overflow: auto;
}
.runs button {
  display: grid;
  gap: 5px;
  text-align: left;
  width: 100%;
  margin-top: 10px;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.explorer small,
.hint,
dt {
  font-size: 12px;
  color: #567378;
}
.headline {
  justify-content: space-between;
}
.headline h3,
.details h4 {
  margin: 4px 0;
  overflow-wrap: anywhere;
}
.run-metrics {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 6px;
  margin: 12px 0;
}
.run-metrics > div {
  background: #f0f8f6;
  padding: 10px;
  border-radius: 9px;
}
.run-metrics b {
  display: block;
  font-size: 17px;
  margin-top: 5px;
}
.body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 210px;
  gap: 10px;
}
.timeline {
  padding: 0;
  overflow: hidden;
}
.line {
  display: grid;
  grid-template-columns: 53% 1fr 74px;
  align-items: center;
  border-bottom: 1px solid #eaf2f0;
  padding: 5px 8px;
  min-height: 43px;
}
.header {
  background: #edf6f4;
}
.header small:last-child {
  text-align: right;
}
.scroll,
.details {
  max-height: 600px;
  overflow: auto;
}
.title {
  display: flex;
  align-items: center;
  min-width: 0;
}
.line button {
  padding: 0;
  border: 0;
  background: transparent;
}
.line .arrow,
.title .spacer {
  flex: 0 0 18px;
}
.line .txt {
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 13px;
}
.txt small {
  display: block;
  font-weight: 400;
}
.elapsed {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.track {
  position: relative;
  height: 24px;
  background: repeating-linear-gradient(
    90deg,
    #e2eeec 0 1px,
    transparent 1px 25%
  );
}
.track span {
  position: absolute;
  top: 7px;
  min-width: 3px;
  height: 10px;
  border-radius: 3px;
  background: #188e81;
}
[data-kind="turn"],
[data-kind="task"] {
  font-weight: 700;
  background: #f6faf9;
}
[data-kind="model"] span {
  background: #7763c6;
}
[data-kind="strategy"] span,
[data-kind="operation"] span {
  background: #3882bf;
}
.wait span,
[data-kind="queue"] span {
  background: #92a6ac;
}
.bad span {
  background: #bd3939;
}
.line:hover,
.line.picked {
  background: #e0f6ef;
}
.picked {
  box-shadow: inset 3px 0 #007569;
}
.details {
  background: #f8fbfb;
  overflow-wrap: anywhere;
}
.details b {
  color: #087469;
  font-size: 20px;
}
dd {
  margin: 3px 0 12px;
  white-space: pre-wrap;
  font-size: 13px;
}
.hint {
  display: block;
  margin-top: 12px;
}
.bad,
.bad small,
em,
[role="alert"] {
  color: #ad3328;
}
.models {
  overflow: auto;
}
.models table {
  width: 100%;
  white-space: nowrap;
  text-align: left;
  border-collapse: collapse;
}
.models :is(td, th) {
  border-bottom: 1px solid #dfedeb;
  padding: 12px;
}
@container (max-width:990px) {
  .run-workspace {
    grid-template-columns: 1fr;
  }
  .runs {
    max-height: 160px;
  }
}
@container (max-width:755px) {
  .body {
    grid-template-columns: 1fr;
  }
  .run-metrics {
    grid-template-columns: repeat(3, 1fr);
  }
  .controls select {
    max-width: 100%;
  }
  .line {
    grid-template-columns: 60% 1fr 60px;
  }
  .run-main {
    padding: 7px;
  }
  .details {
    max-height: none;
  }
  .scroll {
    max-height: 410px;
  }
}
.explorer .controls label {
  display: flex;
  align-items: center;
  gap: 4px;
}
.explorer .controls input[type="checkbox"] {
  width: auto;
}
.explorer .details {
  width: auto;
  display: block;
  max-width: 100%;
  box-sizing: border-box;
}
.explorer .details h4 {
  font-size: 15px;
  line-height: 1.6;
  margin: 8px 0;
}
.explorer .details dt {
  margin-top: 8px;
}
.explorer .details dd {
  max-height: 270px;
  overflow: auto;
}
.explorer .line .txt {
  display: block;
  text-align: left;
}
.explorer .line .txt small {
  line-height: 1.5;
}
.explorer form.controls {
  width: 100%;
  max-width: none;
  padding: 0;
  background: none;
  display: flex;
  box-shadow: none;
}
.explorer form.controls button {
  width: auto;
}
.explorer .txt .linked {
  color: #166a9a;
  font-weight: 500;
}
</style>
