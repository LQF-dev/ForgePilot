<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from "vue";
import RunExplorer from "./RunExplorer.vue";
import { api } from "./api";
type Req = {
  trace_id: string;
  route: string;
  method: string;
  resource: string | null;
  status: number;
  elapsed_ms: number;
  config_version: string;
  recorded_at: string;
};
type Snapshot = {
  http: { n: number; p95: number | null; errors: number; rejected: number };
  chat: {
    n: number;
    failed: number;
    p95: number | null;
    queue_p95: number | null;
    samples: number;
    tokens: number;
    metered: number;
  };
  work: { n: number; p95: number | null; failed: number };
  tools: {
    n: number;
    failed: number;
    report_done: number;
    report_failed: number;
  };
  live: {
    worker: boolean;
    queued: number;
    running: number;
    retry: number;
    checking: number;
    oldest: number;
    expired: number;
    missing: number;
    attention: number;
  };
  config: {
    version: string;
    solver: string;
    algorithm: string;
    providers: string[];
  };
  alerts: string[];
  recent: Req[];
};
type Trace = {
  request: Req | null;
  events: {
    occurred_at: string;
    origin: string;
    action: string;
    outcome: string;
    resource: string;
    trace_id: string;
    details: Record<string, unknown>;
  }[];
  jobs: {
    task_revision: number;
    strategy: string;
    status: string;
    attempt: number;
    elapsed_ms: number | null;
    operation_id: string;
  }[];
  truncated: boolean;
};
const tabs = ["会话监控", "排程监控", "模型调用", "系统指标", "原始请求"];
const tab = ref(0),
  revision = ref(0);
const data = ref<Snapshot>(),
  trace = ref<Trace>(),
  minutes = ref(60),
  error = ref(""),
  lookupError = ref(""),
  key = ref(""),
  updated = ref(""),
  busy = ref(false),
  looking = ref(false);
const ms = (v: number | null) => (v == null ? "—" : v.toLocaleString() + " ms");
const stamp = (v: string) => new Date(v).toLocaleString();
const cards = computed(() => {
  const s = data.value;
  if (!s) return [];
  return [
    [
      "接口 P95",
      ms(s.http.p95),
      s.http.n + " 次请求 · 4xx " + s.http.rejected + " / 5xx " + s.http.errors,
    ],
    [
      "聊天首字 P95",
      ms(s.chat.p95),
      s.chat.samples + " 条有首字 · 排队 P95 " + ms(s.chat.queue_p95),
    ],
    [
      "排程 P95",
      ms(s.work.p95),
      s.work.n + " 轮完成 · 含失败策略 " + s.work.failed + " 轮",
    ],
    [
      "模型 Token",
      s.chat.metered ? s.chat.tokens.toLocaleString() : "—",
      s.chat.metered +
        " 条有计量 / " +
        s.chat.n +
        " 条聊天 · 失败 " +
        s.chat.failed,
    ],
    ["AI 工具", s.tools.n, "失败或拒绝 " + s.tools.failed + " 次"],
    [
      "报告步骤",
      s.tools.report_done + " 成功",
      s.tools.report_failed + " 次失败 · 含摘要与文件",
    ],
  ];
});
async function refresh() {
  if (busy.value) return;
  busy.value = true;
  try {
    data.value = await api<Snapshot>("/monitor?minutes=" + minutes.value);
    error.value = "";
    revision.value++;
    updated.value = new Date().toLocaleTimeString();
  } catch (e) {
    error.value = e instanceof Error ? e.message : "读取失败";
    data.value = undefined;
  } finally {
    busy.value = false;
  }
}
async function lookup(id: string) {
  if (looking.value || !id.trim()) return;
  key.value = id.trim();
  lookupError.value = "";
  trace.value = undefined;
  looking.value = true;
  try {
    trace.value = await api<Trace>("/monitor/" + encodeURIComponent(key.value));
  } catch (e) {
    lookupError.value = e instanceof Error ? e.message : "追踪失败";
  } finally {
    looking.value = false;
  }
  document.getElementById("trace-form")?.scrollIntoView({ block: "start" });
}
let timer: number;
onMounted(() => {
  void refresh();
  timer = window.setInterval(() => {
    if (!document.hidden) void refresh();
  }, 15000);
});
onUnmounted(() => window.clearInterval(timer));
</script>
<template>
  <div class="monitor">
    <header>
      <h1>运行监控</h1>
      <select
        v-model="minutes"
        aria-label="统计窗口"
        :disabled="busy"
        @change="refresh"
      >
        <option :value="15">近 15 分钟</option>
        <option :value="60">近 1 小时</option>
        <option :value="1440">近 24 小时</option>
        <option :value="10080">近 7 天</option></select
      ><button @click="refresh" :disabled="busy">刷新</button>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="data">
      <small
        >{{ updated }} 更新 · 每 15 秒刷新 · 当前工作空间 · 无样本显示 —</small
      >
      <div class="health">
        <strong>Worker {{ data.live.worker ? "在线" : "心跳异常" }}</strong>
        <span>排队 {{ data.live.queued }}</span
        ><span>运行 {{ data.live.running }}</span
        ><span>待重试 {{ data.live.retry }}</span
        ><span>核查 {{ data.live.checking }}</span
        ><span>最长就绪等待 {{ data.live.oldest }} 秒</span>
      </div>
      <p v-for="alert in data.alerts" :key="alert" role="alert">{{ alert }}</p>
      <nav class="monitor-tabs">
        <button
          v-for="(name, i) in tabs"
          :key="name"
          :aria-pressed="tab === i"
          @click="tab = i"
        >
          {{ name }}
        </button>
      </nav>
      <RunExplorer
        v-if="tab < 3"
        :key="tab"
        :mode="['chat', 'plans', 'models'][tab]!"
        :minutes="minutes"
        :revision="revision"
        @lookup="
          (id) => {
            tab = 4;
            lookup(id);
          }
        "
      />
      <template v-if="tab === 3">
        <div class="cards">
          <article v-for="item in cards" :key="item[0]">
            <span>{{ item[0] }}</span><b>{{ item[1] }}</b
            ><small>{{ item[2] }}</small>
          </article>
        </div>
        <p>
          配置 {{ data.config.version }} ·
          {{ data.config.solver === "local" ? "本地排程" : "外部排程" }} · 算法
          {{ data.config.algorithm }} · {{ data.config.providers.join(" / ") }}
        </p>
      </template>
      <template v-if="tab === 4">
        <form id="trace-form" @submit.prevent="lookup(key)">
          <input
            required
            v-model="key"
            placeholder="输入请求追踪编号、聊天轮次、任务或报告编号"
            aria-label="追踪编号"
          /><button :disabled="looking">查链路</button>
        </form>
        <p v-if="lookupError" role="alert">{{ lookupError }}</p>
        <article v-if="trace">
          <button
            class="close"
            @click="
              trace = undefined;
              key = '';
            "
          >
            收起
          </button>
          <h3>链路详情</h3>
          <p v-if="trace.request">
            {{ trace.request.method }} {{ trace.request.route }} ·
            {{ trace.request.status }} · {{ ms(trace.request.elapsed_ms) }} ·
            配置
            {{ trace.request.config_version }}
          </p>
          <p v-if="trace.truncated">仅显示最近 100 条事件</p>
          <p v-if="!trace.events.length && !trace.jobs.length">
            该请求没有关联业务事件。
          </p>
          <details v-for="(e, i) in trace.events" :key="i">
            <summary>
              {{ stamp(e.occurred_at) }} · {{ e.origin }} · {{ e.action }}
              {{ e.details.tool || "" }} · {{ e.outcome }}
            </summary>
            <div>资源 {{ e.resource }}<br />追踪 {{ e.trace_id }}</div>
            <pre>{{ JSON.stringify(e.details, null, 2) }}</pre>
          </details>
          <h3 v-if="trace.jobs.length">策略作业 · 最近 60 条以内</h3>
          <p v-for="j in trace.jobs" :key="j.operation_id + j.strategy">
            r{{ j.task_revision }} · {{ j.strategy }} · 第 {{ j.attempt }} 次 ·
            {{ j.status }} · {{ ms(j.elapsed_ms) }}<br /><small>{{
              j.operation_id
            }}</small>
          </p>
        </article>
        <h2>最近请求</h2>
        <small>点击一行查看追踪详情，最多显示 30 条</small>
        <p v-if="!data.recent.length">当前时间段暂无请求。</p>
        <button
          class="request"
          v-for="r in data.recent"
          :key="r.trace_id"
          @click="lookup(r.trace_id)"
        >
          <span>{{ stamp(r.recorded_at) }}</span><strong
            >{{ r.method }} {{ r.route }}</strong
          ><span :class="{ bad: r.status >= 400 }"
            >{{ r.status }} · {{ ms(r.elapsed_ms) }}</span
          ><small>{{ r.trace_id }}</small>
        </button>
      </template>
    </template>
  </div>
</template>
<style scoped>
.monitor-tabs {
  display: flex;
  gap: 16px;
  border-bottom: 1px solid #d8e6e2;
  overflow: auto;
  margin: 16px 0;
}
.monitor-tabs button {
  background: none;
  color: #476760;
  white-space: nowrap;
  border: 0;
  border-bottom: 3px solid transparent;
  border-radius: 0;
  padding: 12px 6px;
}
.monitor-tabs button[aria-pressed="true"] {
  color: #006b5e;
  font-weight: 700;
  border-color: #008678;
}

.monitor {
  overflow-wrap: anywhere;
}
header,
form,
.health {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
h1 {
  margin-right: auto;
}
h2 {
  font-size: 20px;
  margin-bottom: 0;
}
small {
  color: #536c68;
}
.cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(245px, 100%), 1fr));
  gap: 12px;
}
article,
.health,
.request {
  padding: 16px;
  border-radius: 12px;
  background: white;
  border: 1px solid #d9e5e2;
}
.health {
  background: #dff4eb;
  margin: 16px 0;
  justify-content: space-between;
}
b {
  display: block;
  font-size: 26px;
  letter-spacing: -0.5px;
}
button {
  background: #006b5e;
  color: white;
  padding: 9px 16px;
}
button:hover {
  background: #07544b;
  color: white;
}
form {
  margin: 20px 0;
}
input {
  flex: 1;
  min-width: 165px;
}
.request {
  width: 100%;
  display: flex;
  flex-wrap: wrap;
  gap: 5px 16px;
  text-align: left;
  color: #163e38;
  margin: 8px 0;
}
.request strong {
  flex: 1 1 260px;
}
.request:hover {
  color: #07544b;
  background: #e2f4ed;
}
.request small {
  width: 100%;
}
.bad,
[role="alert"] {
  color: #a23619;
}
[role="alert"] {
  background: #fff1e5;
  padding: 12px;
  border-radius: 10px;
}
summary {
  cursor: pointer;
  padding: 8px 0;
}
pre {
  white-space: pre-wrap;
}
details {
  border-top: 1px solid #e0ebe7;
}
.close {
  float: right;
}
</style>
