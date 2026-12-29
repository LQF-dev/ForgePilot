<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick } from "vue";
import {
  api,
  subscribe,
  type Identity,
  type CurrentPage,
  type PageContext,
  type PageAction,
  type PageResult,
  type Conversation,
  type Turn,
  type Draft,
} from "./api";
import PlanSteps from "./PlanSteps.vue";
import ToolTrace from "./ToolTrace.vue";
import DraftCard from "./DraftCard.vue";
import ScheduleCard from "./ScheduleCard.vue";
import ReportCard from "./ReportCard.vue";
import Planning from "./Planning.vue";
import Members from "./Members.vue";
import ComparisonReports from "./ComparisonReports.vue";
import Reports from "./Reports.vue";
import Workspace from "./Workspace.vue";
import FloatingPanel from "./FloatingPanel.vue";
import Icon from "./Icon.vue";
import type { Kind } from "./api";
import Inputs from "./Inputs.vue";
import Overview from "./Overview.vue";
import "./style.css";
import { offline } from "./workerHealth";

const allowed = (permission: string) =>
  !!me.value?.permissions.includes(permission);
async function recheck() {
  if (!me.value) return;
  try {
    const next = await api<Identity>("/me");
    if (
      me.value &&
      (next.id !== me.value.id ||
        next.workspace_id !== me.value.workspace_id ||
        next.permissions.join() !== me.value.permissions.join())
    )
      location.reload();
  } catch {
    /* api handles expired sessions */
  }
}
onMounted(() => {
  window.addEventListener("fp-recheck", recheck);
  window.addEventListener("focus", recheck);
});
onUnmounted(() => {
  window.removeEventListener("fp-recheck", recheck);
  window.removeEventListener("focus", recheck);
});
const screen = ref("inputs/demand");
const planning = computed(() =>
  ["planning", "comparison", "plans"].includes(screen.value),
);
const reports = computed(() => screen.value === "reports");
const members = computed(() =>
  ["members", "audit", "monitor"].includes(screen.value),
);
const inputsPage = computed(() => screen.value.startsWith("inputs/"));
const kind = computed(() => screen.value.split("/")[1] as Kind);
const page = ref<CurrentPage | null>(null);
const general = ref(false);
const usingPage = computed(
  () => inputsPage.value && (!general.value || blockedContext.value),
);
const assistant = ref(false),
  large = ref(false),
  showPassword = ref(false),
  repeat = ref("");
const inputMonth = ref("2027-01");
const blockedContext = computed(
  () =>
    inputsPage.value &&
    (!page.value || page.value.historical || page.value.form !== "closed"),
);
const refreshMonth = ref(""),
  refreshTick = ref(0);
function toggleAssistant() {
  assistant.value = !assistant.value;
  hidden.value = true;
  if (assistant.value) scroll(true);
}
function canLeave() {
  return !page.value?.dirty || confirm("表单尚未保存，确定放弃编辑并离开吗？");
}
function route() {
  if (!me.value) return;
  const hash = location.hash.slice(1);
  let next = hash.split("/")[0]!;
  const permissions: Record<string, string> = {
    planning: "tasks.read",
    plans: "tasks.read",
    comparison: "tasks.read",
    reports: "reports.read",
    comparisons: "reports.read",
    members: "members.manage",
    audit: "audit.read",
    monitor: "monitor.read",
    inputs: "inputs.read",
  };
  if (next !== "overview" && !allowed(permissions[next] || ""))
    next = allowed("inputs.read")
      ? "inputs"
      : allowed("members.manage")
        ? "members"
        : "overview";
  if (next === "inputs") {
    const key = hash.split("/")[1] || "demand";
    next = "inputs/" + (Object.hasOwn(me.value.pages, key) ? key : "demand");
  }
  if (screen.value !== next) general.value = false;
  if (inputsPage.value && next !== screen.value) {
    if (inputs.value?.saving || !canLeave()) {
      history.replaceState(null, "", "#" + screen.value);
      return;
    }
    inputs.value?.closeEditor();
    page.value = null;
  }
  if (
    !["reports", "planning", "comparison", "plans"].includes(next) &&
    hash !== next
  )
    history.replaceState(null, "", "#" + next);
  screen.value = next;
  overview.value = false;
  if (hash === "chat") {
    general.value = true;
    assistant.value = true;
    large.value = true;
    hidden.value = true;
  }
}
function contextChanged(p: CurrentPage | null) {
  if (!inputsPage.value) return;
  if (p && p.form !== "closed" && page.value?.form === "closed") {
    large.value = false;
    if (innerWidth < 1000) assistant.value = false;
  }
  page.value = p;
  if (p) inputMonth.value = p.month;
}
function showAssistant(text = "") {
  assistant.value = true;
  hidden.value = true;
  if (
    text &&
    !active.value &&
    !busy.value &&
    (!draft.value || confirm("替换当前未发送的问题？"))
  )
    draft.value = text;
  scroll(true);
}
const me = ref<Identity>(),
  username = ref(""),
  password = ref(""),
  register = ref(false),
  busy = ref(false),
  loading = ref(true);
const query = ref(""),
  draft = ref(""),
  current = ref(""),
  provider = ref("demo"),
  problem = ref(""),
  notice = ref("");
const conversations = ref<Conversation[]>([]),
  turns = ref<Turn[]>([]),
  panel = ref<HTMLElement>(),
  overview = ref(false),
  hidden = ref(true);
const active = computed(() =>
  turns.value.find((t) => ["queued", "streaming"].includes(t.status)),
);
const title = computed(
  () =>
    conversations.value.find((c) => c.id === current.value)?.title ||
    "排程助手",
);
function onFormDraft(tid: string, receipt: Draft) {
  const turn = turns.value.find((t) => t.id === tid);
  if (turn) applyReceipt(turn, receipt);
  else syncVersion(receipt);
}
function applyReceipt(turn: Turn, receipt: Draft) {
  turn.draft = receipt;
  if (receipt.plan) turn.plan = receipt.plan;
  if (receipt.tool_events) turn.tool_events = receipt.tool_events;
  syncVersion(receipt);
}
function syncVersion(receipt: Draft) {
  if (receipt.status !== "applied" || !receipt.applied_version) return;
  refreshMonth.value = receipt.month.slice(0, 7);
  refreshTick.value++;
  for (const item of turns.value) {
    const d = item.draft;
    if (
      d?.status === "pending" &&
      d.month === receipt.month &&
      d.base_version < receipt.applied_version
    )
      d.status = "conflict";
  }
}
const anchor = ref<{ id: string; revision: number }>();
const latestReport = computed(
  () =>
    [...turns.value].reverse().find((t) => t.status === "completed" && t.report)
      ?.id,
);
const latestSchedule = computed(
  () =>
    [...turns.value]
      .reverse()
      .find((t) => t.status === "completed" && t.schedule)?.id,
);
function continueTask(task: { id: string; revision: number }) {
  if (active.value || busy.value) {
    alert("当前会话正在回复，请等待结束后再切换任务。");
    return;
  }
  if (draft.value && !confirm("替换当前未发送的问题？")) return;
  if (latestSchedule.value) reset();
  anchor.value = { id: task.id, revision: task.revision };
  draft.value = "查看排程进度";
  showAssistant();
}
const suggestions = computed(() => {
  const [year, m] = inputMonth.value.split("-");
  const scope = year + "年" + Number(m) + "月";
  return [
    "生成2027年1月生产计划",
    "生成2027年1月排程报告，和上一版对比",
    "把2027年1月产品A需求改为350件再试算",
    "打开2027年1月生产能力页面，筛选支持产品B的产线并定位L2",
    "将2027年1月L1日产能调整为250件",
    "打开2027年1月生产能力页面并定位L1",
    "查询2027年1月的四类基础数据",
    "2027年1月产品A的需求是多少？",
    "把2027年1月产品A的需求改为350件",
    "2027年1月哪些天开工？",
    "查询2027年1月产品优先级",
  ].map((s) => s.replace("2027年1月", scope));
});
let source: EventSource | undefined,
  reconnect: number,
  version = 0,
  searchId = 0,
  timer: number;
let retry:
  | {
      cid: string;
      text: string;
      provider: string;
      key: string;
      context: string;
    }
  | undefined;

function reset() {
  clearTimeout(reconnect);
  creating = undefined;
  general.value = false;
  source?.close();
  version++;
  turns.value = [];
  current.value = "";
  anchor.value = undefined;
  draft.value = "";
  notice.value = "";
  problem.value = "";
  retry = undefined;
}
function expire() {
  clearTimeout(timer);
  reset();
  searchId++;
  page.value = null;
  me.value = undefined;
  conversations.value = [];
  query.value = "";
  provider.value = "demo";
  overview.value = false;
  assistant.value = false;
  large.value = false;
  hidden.value = true;
  repeat.value = "";
  showPassword.value = false;
  inputMonth.value = "2027-01";
  screen.value = "inputs/demand";
}
async function attempt(action: () => Promise<void>) {
  problem.value = "";
  try {
    await action();
  } catch (e) {
    problem.value = e instanceof Error ? e.message : "请求失败";
  }
}
async function list() {
  const id = ++searchId;
  const result = await api<Conversation[]>(
    "/conversations?q=" + encodeURIComponent(query.value),
  );
  if (id === searchId) conversations.value = result;
}
function search() {
  clearTimeout(timer);
  timer = window.setTimeout(() => attempt(list), 250);
}
let creating: Promise<Conversation> | undefined;
async function ensureConversation(title: string) {
  if (current.value) return current.value;
  const request = (creating ??= api<Conversation>("/conversations", "POST", {
    title,
  }));
  const generation = version;
  try {
    const chat = await request;
    if (generation !== version || !me.value)
      throw new Error("会话已切换，请重试");
    current.value = chat.id;
    return chat.id;
  } finally {
    if (creating === request) creating = undefined;
  }
}
async function planningConversation() {
  const cid = await ensureConversation("生产排程");
  await list();
  if (!me.value || current.value !== cid) throw new Error("会话已切换，请重试");
  return cid;
}
async function boot() {
  me.value = await api<Identity>("/me");
  route();
  if (!allowed("chat.use")) return;
  await list();
  if (conversations.value.length) {
    await openChat(conversations.value[0].id);
    if (assistant.value && large.value && inputsPage.value)
      general.value = true;
  }
}
async function auth() {
  if (busy.value) return;
  busy.value = true;
  await attempt(async () => {
    const data = { username: username.value.trim(), password: password.value };
    if (register.value) {
      if (password.value !== repeat.value)
        throw new Error("两次输入的密码不一致");
      await api("/auth/register", "POST", data);
      register.value = false;
    }
    await api("/auth/login", "POST", data);
    password.value = "";
    repeat.value = "";
    showPassword.value = false;
    await boot();
  });
  busy.value = false;
}
async function logout() {
  if (inputs.value?.saving || !canLeave()) return;
  await api("/auth/logout", "POST");
  history.replaceState(null, "", location.pathname);
  expire();
}
function scroll(force = false) {
  const el = panel.value;
  if (el && (force || el.scrollHeight - el.scrollTop - el.clientHeight < 110))
    void nextTick(() => (el.scrollTop = el.scrollHeight));
}
const inputs = ref<InstanceType<typeof Inputs>>();
const planner = ref<InstanceType<typeof Planning>>();
const archive = ref<InstanceType<typeof Reports>>();
function refreshActiveView() {
  planner.value?.refresh();
  archive.value?.refresh();
}
function changedMonth(month: string) {
  refreshMonth.value = month;
  refreshTick.value++;
}

async function perform(
  action: PageAction,
  turn: Turn,
  key: string,
  request: number,
  origin: { startPage: string },
) {
  const valid = () => request === version && active.value?.id === turn.id;
  if (!valid()) return;
  let result: PageResult = { outcome: "failed", count: 0 };
  try {
    if (page.value && page.value.form !== "closed") result.outcome = "busy";
    else if (origin.startPage !== JSON.stringify([location.hash, page.value]))
      result.outcome = "changed";
    else if ("destination" in action.args) {
      large.value = false;
      const target = action.args.destination;
      const permission = target === "planning" ? "tasks.read" : "reports.read";
      if (
        (target === "planning" || target === "reports") &&
        me.value?.permissions.includes(permission) &&
        !members.value
      ) {
        const previous = screen.value;
        history.pushState(null, "", "#" + target);
        route();
        if (previous === target) {
          planner.value?.followHash();
          archive.value?.route();
        }

        await nextTick();
        if (valid() && (target === "planning" ? planning.value : reports.value))
          result.outcome = "ok";
      }
    } else if (
      me.value?.pages[action.args.kind]?.route === "#inputs" &&
      !members.value
    ) {
      general.value = false;
      const target = "inputs/" + action.args.kind;
      if (screen.value !== target) {
        history.pushState(null, "", "#" + target);
        route();
      }
      large.value = false;
      hidden.value = true;
      await nextTick();
      if (valid() && inputs.value && screen.value === target)
        result = await inputs.value.navigate(
          { id: action.id, args: action.args },
          turn.id,
          valid,
        );
    } else result.outcome = "changed";
  } catch {
    result = { outcome: "failed", count: 0 };
  }
  if (!valid()) return;
  if (result.outcome === "ok")
    origin.startPage = JSON.stringify([location.hash, page.value]);
  try {
    await api(
      "/turns/" + turn.id + "/page-actions/" + action.id + "/result",
      "POST",
      result,
      key,
    );
  } catch {
    if (valid()) notice.value = "回执发送失败，请核对页面。";
  }
}
async function read(
  cid: string,
  origin?: { tid: string; key: string; startPage: string },
) {
  clearTimeout(reconnect);
  source?.close();
  const request = ++version;
  const data = await api<Turn[]>("/conversations/" + cid + "/turns");
  if (request !== version) return;
  turns.value = data;
  notice.value = "";
  scroll(true);
  const turn = active.value;
  if (turn) {
    // Only a live submitter holds this in-memory key. History is display only.
    const handled = new Set<string>();
    const run = (action: PageAction) => {
      if (handled.has(action.id) || origin?.tid !== turn.id) return;
      handled.add(action.id);
      void perform(action, turn, origin.key, request, origin);
    };
    source = subscribe(
      turn,
      () => scroll(),
      (msg) => {
        if (request !== version) return;
        notice.value = msg;
        // EventSource retries transient disconnects itself. HTTP failures may
        // close it permanently, so re-read durable history before subscribing.
        if (msg && source?.readyState === EventSource.CLOSED) {
          notice.value = "连接中断，正在重新读取会话…";
          clearTimeout(reconnect);
          reconnect = window.setTimeout(async () => {
            if (request !== version || current.value !== cid) return;
            try {
              await read(cid);
            } catch {
              if (current.value === cid)
                notice.value = "连接中断，请重新打开会话";
            }
          }, 3000);
        }
      },
      run,
    );
    if (turn.pending_action) run(turn.pending_action);
  }
}
async function openChat(cid: string) {
  if (busy.value && current.value) return;
  reset();
  current.value = cid;
  hidden.value = true;
  await read(cid);
}
async function regenerate(turn: Turn) {
  if (busy.value || active.value || offline.value || !me.value) return;
  if (draft.value && !confirm("替换当前未发送的问题？")) return;
  if (!Object.hasOwn(me.value.models, turn.provider)) {
    problem.value = "原模型已不可用，请选择其他模型后重新发送";
    draft.value = turn.question;
    return;
  }
  if (!confirm("将使用当前页面和任务上下文重新发送原问题。请先确认操作对象。"))
    return;
  provider.value = turn.provider;
  draft.value = turn.question;
  await send();
}
async function send() {
  if (offline.value) return;
  const text = draft.value.trim();
  if (!text || active.value || busy.value) return;
  const p = page.value;
  const startPage = JSON.stringify([location.hash, p]);
  const page_context: PageContext | null =
    usingPage.value && p
      ? {
          kind: p.kind,
          month: p.month,
          version: p.version,
          row_id: p.row_id,
          form: p.form,
          dirty: p.dirty,
        }
      : null;
  const schedule_ref = usingPage.value ? undefined : anchor.value;
  const context = JSON.stringify([page_context, schedule_ref]);
  if (usingPage.value && !page_context) return;
  busy.value = true;
  await attempt(async () => {
    const cid = await ensureConversation(text.slice(0, 36));
    if (
      !retry ||
      retry.cid !== cid ||
      retry.text !== text ||
      retry.context !== context ||
      retry.provider !== provider.value
    )
      retry = {
        cid,
        text,
        context,
        provider: provider.value,
        key: crypto.randomUUID(),
      };
    const key = retry.key;
    const submitted = await api<{ id: string }>(
      "/conversations/" + cid + "/turns",
      "POST",
      { question: text, provider: provider.value, page_context, schedule_ref },
      retry.key,
    );
    if (!me.value || current.value !== cid) return;
    draft.value = "";
    retry = undefined;
    query.value = "";
    await Promise.all([
      list(),
      read(cid, { tid: submitted.id, key, startPage }),
    ]);
  });
  busy.value = false;
}
async function rename(c: Conversation) {
  const name = prompt("修改会话名称", c.title)?.trim();
  if (!name) return;
  await api("/conversations/" + c.id, "PATCH", { title: name });
  await list();
}
async function remove(c: Conversation) {
  if (!confirm("永久删除「" + c.title + "」和全部消息？")) return;
  await api("/conversations/" + c.id, "DELETE");
  if (c.id === current.value) reset();
  await list();
}
async function rate(t: Turn, value: number) {
  await api("/turns/" + t.id + "/feedback", "POST", { feedback: value });
  t.feedback = value;
}
async function cancel() {
  if (active.value) await api("/turns/" + active.value.id + "/cancel", "POST");
}
onMounted(async () => {
  window.addEventListener("hashchange", route);
  window.addEventListener("fp-expired", expire);

  try {
    await boot();
  } catch (e) {
    if (e instanceof Error && e.message !== "请先登录")
      problem.value = e.message;
  }
  loading.value = false;
});
onUnmounted(() => {
  window.removeEventListener("hashchange", route);
  window.removeEventListener("fp-expired", expire);

  source?.close();
  clearTimeout(reconnect);
  clearTimeout(timer);
});
</script>
<template>
  <div v-if="loading" class="center">正在连接 ForgePilot…</div>
  <div v-else-if="!me && overview">
    <button class="back" @click="overview = false">返回登录</button><Overview />
  </div>
  <div v-else-if="!me" class="auth">
    <section class="hero">
      <div class="fp-logo"><img src="./logo.svg" alt="" />ForgePilot</div>
      <div>
        <small>ADVANCED PLANNING &amp; SCHEDULING</small>
        <h1>智能生产排程系统</h1>
        <p>生产计划　 /　 智能排程　 /　 决策分析</p>
      </div>
      <img class="art" src="./factory.svg" alt="智能装配生产线" />
      <small>FORGEPILOT　 /　 APS　 01</small>
    </section>
    <div class="center">
      <form @submit.prevent="auth">
        <h2>{{ register ? "创建账号" : "欢迎回来" }}</h2>
        <p>
          {{
            register
              ? "注册后进入个人工作空间"
              : "登录 ForgePilot 生产排程工作空间"
          }}
        </p>
        <label
          >用户名<input
            required
            minlength="2"
            maxlength="36"
            v-model="username"
            autocomplete="username"
            placeholder="至少 2 个字符，不含空格"
        /></label>
        <label
          >密码<input
            required
            minlength="10"
            maxlength="128"
            :type="showPassword ? 'text' : 'password'"
            :autocomplete="register ? 'new-password' : 'current-password'"
            v-model="password"
            placeholder="至少 10 个字符"
        /></label>
        <button
          type="button"
          class="eye"
          @click="showPassword = !showPassword"
          title="显示或隐藏密码"
        >
          <Icon name="eye" />
        </button>
        <label v-if="register"
          >确认密码<input
            type="password"
            required
            autocomplete="new-password"
            v-model="repeat"
            placeholder="再次输入密码"
        /></label>
        <p class="err" role="alert" v-if="problem">{{ problem }}</p>
        <button class="primary" :disabled="busy">
          {{ busy ? "连接中…" : register ? "注册并进入" : "登录" }}
        </button>
        <button
          type="button"
          class="switch"
          @click="
            register = !register;
            repeat = '';
            password = '';
            showPassword = false;
            problem = '';
          "
          :disabled="busy"
        >
          {{ register ? "已有账号？返回登录" : "第一次使用？创建账号" }}
        </button>
        <button type="button" class="switch muted" @click="overview = true">
          查看运行概览 ↗
        </button>
      </form>
    </div>
  </div>
  <template v-else>
    <Workspace :me="me" :route="screen" @logout="attempt(logout)">
      <Members v-if="members" :me="me" :view="screen" />
      <Overview v-else-if="screen === 'overview'" />
      <Reports
        ref="archive"
        v-else-if="reports"
        :writable="allowed('reports.generate')"
        :conversation="planningConversation"
        :username="me.username"
        @ask="showAssistant"
      />
      <ComparisonReports
        v-else-if="screen === 'comparisons'"
        :writable="allowed('reports.generate')"
        @ask="showAssistant"
      />
      <Planning
        ref="planner"
        v-else-if="planning"
        :key="screen"
        :view="screen"
        :initial-month="inputMonth"
        :writable="allowed('tasks.write')"
        :username="me.username"
        :conversation="planningConversation"
        @continue="continueTask"
      />
      <Inputs
        v-else-if="inputsPage"
        ref="inputs"
        :initial-month="inputMonth"
        :view="kind"
        :pages="me.pages"
        :writable="allowed('inputs.write')"
        :refresh-month="refreshMonth"
        :refresh-tick="refreshTick"
        @context="contextChanged"
        @form-draft="onFormDraft"
      />
    </Workspace>
    <FloatingPanel
      v-if="allowed('chat.use')"
      :open="assistant"
      :large="large"
      @show="showAssistant()"
    >
      <aside v-show="!hidden">
        <button @click="hidden = true">返回对话</button>
        <button
          class="primary"
          :disabled="busy || !!active"
          @click="
            reset();
            hidden = true;
          "
        >
          ＋　新建会话
        </button>
        <input
          v-model="query"
          @input="search"
          placeholder="搜索标题或消息"
          aria-label="搜索会话"
        />
        <small>历史会话</small>
        <div class="history">
          <div
            v-for="c in conversations"
            :key="c.id"
            :class="{ chosen: current === c.id }"
          >
            <button
              :disabled="busy"
              class="name"
              @click="attempt(() => openChat(c.id))"
            >
              {{ c.title }}
            </button>
            <button
              title="改名"
              :disabled="busy"
              @click="attempt(() => rename(c))"
            >
              ✎</button
            ><button
              title="删除"
              :disabled="busy"
              @click="attempt(() => remove(c))"
            >
              ×
            </button>
          </div>
          <p v-if="!conversations.length">暂无会话</p>
        </div>
      </aside>
      <button
        v-if="!hidden"
        class="shade"
        aria-label="收起会话"
        @click="hidden = true"
      ></button>
      <main class="chat">
        <header class="grip">
          <img src="./robot.svg" alt="" draggable="false" /><b :title="title"
            >ForgePilot AI</b
          >
          <button :disabled="busy || !!active" title="新建会话" @click="reset">
            <Icon name="plus" />
          </button>
          <button title="历史会话" @click="hidden = !hidden">
            <Icon name="history" />
          </button>
          <button title="切换最大化" @click="large = !large">
            <Icon :name="large ? 'minimize-2' : 'maximize-2'" />
          </button>
          <button aria-label="关闭助手" @click="toggleAssistant">
            <Icon name="minus" />
          </button>
        </header>
        <div class="modelbar">
          <small>{{ title }}</small>
          <select
            v-model="provider"
            aria-label="模型"
            :disabled="busy || !!active"
          >
            <option v-for="(m, key) in me.models" :key="key" :value="key">
              {{ key === "demo" ? m : key + " · " + m }}
            </option>
          </select>
        </div>
        <div v-if="inputsPage" class="pageInfo">
          <button
            class="ctxMode"
            :disabled="!!active || busy || blockedContext"
            @click="general = !general"
          >
            {{ usingPage ? "通用对话" : "关联页面" }}
          </button>
          <template v-if="!usingPage">通用对话 · 未附加页面数据</template>
          <template v-else-if="page">
            <b>{{ me.pages[page.kind].title }}</b> · {{ page.month }} · v{{
              page.version
            }}
            {{ page.historical ? "历史只读" : "" }}
            <div>
              {{ page.target ? "已选 " + page.target : "未选记录" }} ·
              {{
                {
                  closed: "浏览中",
                  create: "新增中",
                  edit: "编辑中",
                  delete: "待删除",
                }[page.form]
              }}
              <strong v-if="page.dirty"> · 有未保存修改</strong>
            </div> </template
          ><template v-else>等待页面数据就绪</template>
        </div>
        <section class="thread" ref="panel">
          <div class="column">
            <div v-if="!turns.length" class="empty">
              <h2>{{ usingPage ? "从当前页面提问" : "今天想讨论什么？" }}</h2>
              <p>
                {{
                  usingPage
                    ? "点击表格中的一行，助手会结合该记录回答。"
                    : "从一条生产需求或一个产能问题开始。"
                }}
              </p>
              <div class="quick-links" v-if="!page || page.form === 'closed'">
                <a
                  v-if="allowed('tasks.read')"
                  href="#planning"
                  @click="large = false"
                  >排程管理 ↗</a
                >
                <a
                  v-if="allowed('reports.read')"
                  href="#reports"
                  @click="large = false"
                  >报告中心 ↗</a
                >
              </div>
              <button
                v-for="s in usingPage
                  ? [
                      '查询L1的日产能',
                      '切换到生产能力并定位L1',
                      '我现在在哪个页面？',
                      '我选中了哪条记录？',
                      '有未保存的修改吗？',
                    ]
                  : suggestions"
                :key="s"
                @click="draft = s"
              >
                {{ s }}　↗
              </button>
            </div>
            <article v-for="t in turns" :key="t.id">
              <div class="question">{{ t.question }}</div>
              <small v-if="t.page_context" class="sentPage"
                >{{ t.page_context.title }} · {{ t.page_context.month }} · v{{
                  t.page_context.version
                }}
                {{
                  t.page_context.record
                    ? " · " +
                      t.page_context.record[me.pages[t.page_context.kind].key]
                    : ""
                }}
                {{ t.page_context.historical ? "历史只读" : "" }}
                {{ t.page_context.dirty ? "有未保存修改" : "" }}</small
              >
              <strong><i>F</i> {{ t.model }}</strong>
              <PlanSteps
                v-if="t.plan"
                :plan="t.plan"
                :draft="t.draft"
                :turn-status="t.status"
              />
              <ToolTrace
                v-if="t.tool_events?.length"
                :events="t.tool_events"
                :status="t.status"
              />
              <div
                v-if="t.schedule || !t.draft || t.draft.status === 'pending'"
                class="answer"
              >
                {{ t.answer
                }}<span v-if="active?.id === t.id" class="pulse">{{
                  t.answer
                    ? "▍"
                    : t.status === "queued"
                      ? "等待 Worker…"
                      : "正在生成…"
                }}</span>
              </div>
              <p v-if="t.error" class="err">{{ t.error }}</p>
              <button
                v-if="t.status === 'failed'"
                :disabled="busy || !!active || offline || blockedContext"
                @click="regenerate(t)"
              >
                重新生成
              </button>
              <ReportCard
                v-if="t.status === 'completed' && t.report"
                :key="'report' + t.id"
                :tid="t.id"
                :card="t.report"
                :latest="latestReport === t.id"
                @bound="
                  t.report.rid = $event;
                  refreshActiveView();
                "
                @open="
                  assistant = false;
                  large = false;
                "
                :blocked="
                  !allowed('reports.generate') ||
                  !!active ||
                  busy ||
                  blockedContext
                "
                @scroll="scroll(true)"
              />
              <ScheduleCard
                v-if="t.status === 'completed' && t.schedule"
                :key="t.id"
                :turn="t"
                :cid="current"
                :username="me.username"
                :latest="latestSchedule === t.id"
                :blocked="
                  !allowed('tasks.write') || !!active || busy || blockedContext
                "
                @anchor="anchor = $event"
                @applied="changedMonth"
                @open="
                  assistant = false;
                  large = false;
                "
                @changed="refreshActiveView"
                @scroll="scroll(true)"
              />
              <DraftCard
                v-if="
                  t.status === 'completed' &&
                  !t.schedule &&
                  t.draft &&
                  t.draft.id !== inputs?.reviewId
                "
                :draft="t.draft"
                :blocked="
                  !allowed('inputs.confirm') ||
                  (inputsPage &&
                    (!page || page.historical || page.form !== 'closed'))
                "
                @changed="applyReceipt(t, $event)"
              />
              <small v-if="t.status === 'cancelled'">已停止生成</small>
              <div v-if="t.status === 'completed'" class="metrics">
                首字 {{ t.first_ms }} ms
                {{ t.tokens ? " · " + t.tokens + " tokens" : ""
                }}<button
                  v-for="v in [1, -1]"
                  :key="v"
                  :class="{ rated: t.feedback === v }"
                  @click="attempt(() => rate(t, v))"
                >
                  {{ v === 1 ? "有帮助" : "需改进" }}
                </button>
              </div>
            </article>
          </div>
        </section>
        <div class="column bottom">
          <p role="status" v-if="offline">后台服务已中断，恢复后可重新发送。</p>
          <p role="alert" class="err" v-if="problem || notice">
            {{ problem || notice }}
          </p>
          <small v-if="anchor && !usingPage"
            >当前排程 #{{ anchor.id.slice(0, 8) }} · r{{
              anchor.revision
            }}　<button
              @click="
                draft = '查看排程进度';
                anchor = undefined;
              "
            >
              读取会话最新任务
            </button></small
          >
          <div class="composer">
            <textarea
              v-model="draft"
              rows="2"
              maxlength="4000"
              placeholder="输入问题，Shift + Enter 换行"
              :disabled="busy"
              @keydown.enter.exact="
                (e) => {
                  if (!e.isComposing) {
                    e.preventDefault();
                    send();
                  }
                }
              "
            ></textarea>
            <button v-if="active" @click="attempt(cancel)">■ 停止</button
            ><button
              v-else
              class="primary"
              :disabled="
                offline || busy || !draft.trim() || (inputsPage && !page)
              "
              @click="send"
            >
              发送 ↑
            </button>
          </div>
          <small>{{
            provider === "demo"
              ? "离线模式按规则识别问题，支持查询和修改预览，确认后生效。"
              : "问题、页面上下文、近期对话和工具查询结果将发送给所选模型服务商，请勿使用敏感数据。"
          }}</small>
        </div>
      </main>
    </FloatingPanel>
  </template>
</template>
