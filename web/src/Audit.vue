<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "./api";
defineProps<{ users: { id: string; username: string }[] }>();
type Entry = {
  id: string;
  occurred_at: string;
  username: string;
  actor_id: string;
  origin: string;
  action: string;
  outcome: string;
  trace_id: string;
  resource: string;
  details: Record<string, unknown>;
};
type Page = { items: Entry[]; next: string | null };
const kinds: Record<string, string> = {
  auth: "登录与注册",
  member: "成员权限",
  chat: "对话",
  tool: "工具",
  draft: "草稿",
  input: "基础数据",
  task: "排程",
  report: "报告",
  request: "接口拒绝与失败",
};
const results: Record<string, string> = {
  success: "成功",
  failed: "失败",
  denied: "拒绝",
  pending: "处理中",
  conflict: "冲突",
};
const sources: Record<string, string> = {
  agent: "AI",
  worker: "后台任务",
  user: "用户",
  system: "系统",
};
const labels: Record<string, string> = {
  roles: "当前角色",
  previous_roles: "原角色",
  enabled: "当前启用",
  previous_enabled: "原启用",
  month: "月份",
  version: "新版本",
  base_version: "原版本",
  revision: "修订号",
  tool: "工具",
  call_id: "调用编号",
  fields: "字段",
  matched: "匹配数",
  count: "条数",
  http_status: "响应码",
  method: "方法",
  stage: "阶段",
  status: "状态",
  step: "步骤",
  attempt: "累计尝试",
  task_id: "任务编号",
  draft_id: "草稿编号",
  kind: "类型",
  provider: "模型服务",
  tokens: "Token 数",
  format: "格式",
};
const empty = () => ({
  actor: "",
  category: "",
  outcome: "",
  ref: "",
  since: "",
  until: "",
});
const filters = ref(empty()),
  rows = ref<Entry[]>([]),
  busy = ref(false),
  error = ref(""),
  next = ref<string | null>(null);
let saved = "";
async function load(more = false) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    if (!more) {
      rows.value = [];
      next.value = null;
      const params = new URLSearchParams();
      for (const [k, v] of Object.entries(filters.value)) {
        if (v)
          params.set(
            k,
            k === "since" || k === "until"
              ? new Date(v).toISOString()
              : v.trim(),
          );
      }
      saved = params.toString();
    }
    const p = await api<Page>(
      "/audit?" + saved + (more ? "&before=" + next.value : ""),
    );
    rows.value.push(...p.items);
    next.value = p.next;
  } catch (e) {
    error.value = e instanceof Error ? e.message : "读取失败";
  } finally {
    busy.value = false;
  }
}
function follow(id = "") {
  filters.value = { ...empty(), ref: id };
  void load();
  document.querySelector(".access")?.scrollTo(0, 0);
}
onMounted(() => load());
</script>
<template>
  <div class="journal">
    <h1>操作审计</h1>
    <p>
      仅显示当前工作空间的记录，时间按本机时区显示。点击编号可查看关联操作。
    </p>
    <form @submit.prevent="load()">
      <select v-model="filters.actor" aria-label="成员">
        <option value="">全部成员</option>
        <option v-for="u in users" :key="u.id" :value="u.id">
          {{ u.username }}
        </option>
      </select>
      <select v-model="filters.category" aria-label="事件">
        <option value="">全部事件</option>
        <option v-for="(name, key) in kinds" :key="key" :value="key">
          {{ name }}
        </option>
      </select>
      <select v-model="filters.outcome" aria-label="结果">
        <option value="">全部结果</option>
        <option v-for="(name, key) in results" :key="key" :value="key">
          {{ name }}
        </option>
      </select>
      <input
        v-model="filters.ref"
        placeholder="资源、调用或追踪编号"
        maxlength="160"
      />
      <label>从 <input type="datetime-local" v-model="filters.since" /></label>
      <label
        >至（不含）<input type="datetime-local" v-model="filters.until"
      /></label>
      <button class="go" :disabled="busy">查询</button
      ><button type="button" :disabled="busy" @click="follow()">重置</button>
    </form>
    <p role="alert" v-if="error">{{ error }}</p>
    <p v-else-if="!rows.length && !busy">没有符合条件的审计记录。</p>
    <details v-for="r in rows" :key="r.id">
      <summary>
        <span>{{ new Date(r.occurred_at).toLocaleString() }}</span><strong
          >{{ r.username || r.actor_id }} · {{ sources[r.origin] }}</strong
        ><span>{{ kinds[r.action.split(".")[0]] }} · {{ r.action }}</span
        ><b :class="r.outcome">{{ results[r.outcome] }}</b>
      </summary>
      <div>
        资源 <button @click="follow(r.resource)">{{ r.resource }}</button>
      </div>
      <div>
        追踪编号 <button @click="follow(r.trace_id)">{{ r.trace_id }}</button>
      </div>
      <div v-for="(v, k) in r.details" :key="k">
        {{ labels[k] || k }}　<button
          v-if="k.endsWith('_id')"
          @click="follow(String(v))"
        >
          {{ v }}</button
        ><span v-else>{{ Array.isArray(v) ? v.join("、") : v }}</span>
      </div>
    </details>
    <button v-if="next" class="go" :disabled="busy" @click="load(true)">
      加载更早的记录
    </button>
    <p v-if="busy">正在查询…</p>
  </div>
</template>
<style scoped>
form,
summary {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  align-items: center;
}
form,
details {
  background: white;
  border: 1px solid #dae5e1;
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 10px;
}
input,
select {
  width: auto;
  max-width: 100%;
  padding: 8px;
}
summary {
  cursor: pointer;
  font-size: 14px;
}
summary:before {
  content: "▸";
  color: #066958;
}
details[open] summary:before {
  content: "▾";
}
summary span:first-child {
  color: #59736f;
}
summary b {
  margin-left: auto;
}
details {
  overflow-wrap: anywhere;
}
details div {
  margin-top: 6px;
  font-size: 14px;
}
button,
.success {
  color: #006a59;
}
button {
  overflow-wrap: anywhere;
  text-align: left;
  padding: 3px 6px;
}
.go {
  background: #006a59;
  color: white;
  padding: 8px 16px;
}
.failed,
.denied,
[role="alert"] {
  color: #af3525;
}
.pending,
.conflict {
  color: #935800;
}
</style>
