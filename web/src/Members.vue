<script setup lang="ts">
import { ref, onMounted } from "vue";
import Monitor from "./Monitor.vue";

import Audit from "./Audit.vue";

import { api, type Identity } from "./api";
defineProps<{ me: Identity; view: string }>();

type Member = {
  id: string;
  username: string;
  roles: string[];
  enabled: boolean;
};
const labels: Record<string, string> = {
  admin: "管理员",
  planner: "计划员",
  viewer: "查看者",
};
const users = ref<Member[]>([]),
  matrix = ref<Record<string, string[]>>({}),
  busy = ref(false),
  error = ref(""),
  notice = ref("");
const create = () => ({
  username: "",
  password: "",
  roles: ["viewer"],
  enabled: true,
});
const form = ref(create());
async function refresh() {
  const data = await api<{ users: Member[]; roles: Record<string, string[]> }>(
    "/members",
  );
  users.value = data.users;
  matrix.value = data.roles;
}
async function run(action: () => Promise<void>) {
  busy.value = true;
  error.value = notice.value = "";
  try {
    await action();
  } catch (e) {
    error.value = e instanceof Error ? e.message : "操作失败";
  } finally {
    busy.value = false;
  }
}
function save(user?: Member) {
  void run(async () => {
    if (user) {
      await api("/members/" + user.id, "PATCH", {
        roles: user.roles,
        enabled: user.enabled,
      });
    } else {
      await api("/members", "POST", form.value);
      form.value = create();
    }
    notice.value = user ? "已更新 " + user.username + " 的权限" : "已添加成员";
    await refresh();
  });
}
onMounted(() => run(refresh));
</script>
<template>
  <div class="access">
    <section :class="{ monitoring: view === 'monitor' }">
      <Monitor
        v-if="view === 'monitor' && me.permissions.includes('monitor.read')"
      />
      <Audit
        v-else-if="view === 'audit' && me.permissions.includes('audit.read')"
        :users="users"
      />
      <template v-else>
        <h1>成员与权限</h1>
        <p>
          同一空间共享生产基础数据。聊天、排程和报告仅本人可见。多个角色的权限相加。
        </p>
        <div class="roles">
          <article v-for="(grants, role) in matrix" :key="role">
            <b>{{ labels[role] }}</b>
            <p>
              {{
                role === "admin"
                  ? "添加成员、分配角色和停用账号"
                  : role === "viewer"
                    ? "查询数据、查看本人任务和阅读已有报告"
                    : "包含查看权限，可维护数据、确认计划、生成报告"
              }}
            </p>
            <small>{{ grants.join(" · ") }}</small>
          </article>
        </div>
        <h2>添加成员</h2>
        <form @submit.prevent="save()">
          <input
            placeholder="用户名"
            aria-label="用户名"
            v-model.trim="form.username"
            required
            minlength="2"
            maxlength="36"
            autocomplete="off"
          />
          <input
            placeholder="初始密码（至少 10 位）"
            aria-label="初始密码"
            v-model="form.password"
            type="password"
            required
            minlength="10"
            maxlength="128"
            autocomplete="new-password"
          />
          <label v-for="(label, key) in labels" :key="key"
            ><input type="checkbox" v-model="form.roles" :value="key" />{{
              label
            }}</label
          >
          <button :disabled="busy || !form.roles.length">添加</button>
        </form>
        <h2>空间成员 · {{ users.length }}</h2>
        <p>每行单独保存。停用会立即注销该成员的登录会话。</p>
        <p role="alert" v-if="error">{{ error }}</p>
        <p role="status">{{ notice }}</p>
        <fieldset
          v-for="u in users"
          :key="u.id"
          :disabled="busy || me.id === u.id"
        >
          <b>{{ u.username }}{{ me.id === u.id ? "（我）" : "" }}</b>
          <label v-for="(label, key) in labels" :key="key"
            ><input type="checkbox" v-model="u.roles" :value="key" />{{
              label
            }}</label
          >
          <label><input type="checkbox" v-model="u.enabled" />启用</label>
          <button :disabled="!u.roles.length" @click="save(u)">保存</button>
        </fieldset>
      </template>
    </section>
  </div>
</template>
<style scoped>
.access {
  height: 100dvh;
  overflow: auto;
  background: #f3f7f6;
  color: #173c38;
}
section.monitoring {
  max-width: 1660px;
  padding: 18px 2vw;
}
section {
  max-width: 1080px;
  margin: auto;
  padding: 32px 5vw;
}
header,
fieldset,
form,
.roles {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}
header {
  justify-content: space-between;
  overflow-wrap: anywhere;
}
h1 {
  margin-top: 40px;
}
h2 {
  font-size: 18px;
  margin-top: 32px;
}
p,
small {
  color: #516966;
  line-height: 1.6;
}
.roles {
  align-items: stretch;
}
article,
fieldset,
form {
  padding: 18px;
  border: 1px solid #dce6e3;
  background: white;
  border-radius: 12px;
  margin: 0 0 8px;
  min-width: 0;
}
article {
  flex: 1 1 210px;
}
fieldset b {
  flex: 1 1 140px;
  overflow-wrap: anywhere;
}
input:not([type="checkbox"]) {
  border: 1px solid #bdceca;
  padding: 10px;
  border-radius: 6px;
  width: 215px;
  max-width: 100%;
}
input[type="checkbox"] {
  accent-color: #007a68;
  width: auto;
}
button {
  background: #006d60;
  color: white;
  padding: 9px 16px;
  border-radius: 8px;
}
button:disabled {
  opacity: 0.45;
}
a,
[role="status"] {
  color: #006d60;
}
[role="alert"] {
  color: #ad391f;
}
</style>
