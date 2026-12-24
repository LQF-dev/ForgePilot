<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed } from "vue";
interface Health {
  revision: string;
  worker: boolean;
  workspace: string | null;
  roles: string[];
}
const health = ref<Health | null>(null),
  live = ref(false),
  loading = ref(false),
  checked = ref("");
const checks = computed(
  () =>
    [
      ["FastAPI", "接口服务", live.value ? "在线" : "未连接", live.value],
      [
        "PostgreSQL",
        "数据连接",
        health.value ? "已连接" : "未就绪",
        !!health.value,
      ],
      [
        "Alembic",
        "数据库迁移",
        health.value ? "版本 " + health.value.revision : "待检查",
        !!health.value,
      ],
      [
        "Worker",
        "后台心跳",
        health.value?.worker ? "正常" : "未检测到",
        !!health.value?.worker,
      ],
    ] as const,
);
async function refresh() {
  if (loading.value) return;
  loading.value = true;
  const get = (path: string) =>
    fetch("/api/health/" + path, {
      signal: AbortSignal.timeout(5000),
      cache: "no-store",
    }).catch(() => null);
  const [api, db] = await Promise.all([get("live"), get("ready")]);
  live.value = !!api?.ok;
  health.value = db?.ok ? await db.json().catch(() => null) : null;
  checked.value = new Date().toLocaleTimeString("zh-CN");
  loading.value = false;
}
let timer: number;
onMounted(() => {
  refresh();
  timer = window.setInterval(refresh, 15000);
});
onUnmounted(() => clearInterval(timer));
</script>
<template>
  <main>
    <a href="/api/health/ready" target="_blank" rel="noopener"
      >查看接口响应 ↗</a
    >
    <h1>运行概览</h1>
    <p>检查从浏览器到数据库的连接，以及后台进程的心跳。</p>
    <section>
      <div class="title">
        <b>服务状态</b
        ><button @click="refresh" :disabled="loading">
          {{ loading ? "检查中…" : "重新检查" }}
        </button>
      </div>
      <div class="row" v-for="[name, label, status, ok] in checks" :key="name">
        <b>{{ name }}</b><span>{{ label }}</span
        ><em :class="{ ok }">{{ checked ? status : "检查中" }}</em>
      </div>
      <footer aria-live="polite">
        上次检查　{{ checked || "—" }}　 ·　每 15 秒自动刷新
      </footer>
    </section>
    <aside>
      <small>演示工作空间</small>
      <h2>
        {{ health?.workspace || (health ? "未启用演示数据" : "等待数据连接") }}
      </h2>
      <span class="tag" v-for="role in health?.roles" :key="role">{{
        role
      }}</span>
      <p>
        {{
          health
            ? "此处为演示角色目录，实际授权请查看成员与权限。"
            : "请检查 API、数据库和迁移日志。"
        }}
      </p>
    </aside>
  </main>
</template>
<style scoped>
* {
  box-sizing: border-box;
}
body {
  background: #f3f6f8;
  color: #162c42;
  font:
    15px system-ui,
    "Microsoft YaHei",
    sans-serif;
}
header {
  background: #122b40;
  color: white;
}
nav,
main {
  width: min(94%, 1000px);
  margin: auto;
}
nav,
.title,
.row {
  display: flex;
  align-items: center;
  gap: 20px;
}
nav {
  height: 72px;
}
strong {
  font-size: 21px;
}
i {
  background: #65e4c8;
  color: #102f42;
  border-radius: 8px;
  padding: 3px 10px;
  margin-right: 6px;
}
nav span {
  color: #c5d2de;
}
a {
  margin-left: auto;
  color: white;
  font-size: 14px;
  text-decoration: none;
}
main {
  padding: 60px 8px;
  display: grid;
  grid-template-columns: 1.8fr 1fr;
  gap: 0 24px;
  align-items: start;
}
main > small,
h1,
main > p {
  grid-column: 1/-1;
}
small {
  color: #087464;
  letter-spacing: 1px;
  font-weight: 700;
}
h1 {
  font-size: 36px;
  margin: 10px 0;
}
p,
footer,
.row span {
  color: #607388;
}
p {
  margin: 0 0 32px;
  line-height: 1.8;
}
section,
aside {
  background: white;
  border: 1px solid #dbe4eb;
  border-radius: 16px;
  padding: 24px;
  box-shadow: 0 6px 20px #15354c06;
}
.title {
  justify-content: space-between;
  font-size: 18px;
  margin-bottom: 16px;
}
button {
  background: #126b60;
  color: white;
  border: none;
  border-radius: 8px;
  padding: 10px 16px;
  cursor: pointer;
}
.row {
  padding: 21px 0;
  border-top: 1px solid #e6ebef;
}
.row b {
  width: 112px;
}
em {
  margin-left: auto;
  font: inherit;
  font-size: 13px;
  color: #974816;
}
em:before {
  content: "●";
  margin-right: 6px;
}
em.ok {
  color: #057157;
}
footer {
  font-size: 12px;
  margin-top: 15px;
}
.tag {
  display: inline-block;
  padding: 5px 9px;
  margin-right: 6px;
  background: #eef4fa;
  border-radius: 5px;
  font-size: 13px;
}
aside p {
  font-size: 14px;
  margin: 22px 0 0;
}
@media (max-width: 760px) {
  main {
    grid-template-columns: 1fr;
    padding-top: 32px;
  }
  aside {
    margin-top: 16px;
  }
  nav span {
    display: none;
  }
  .row {
    gap: 6px;
    font-size: 13px;
  }
  .row b {
    width: 85px;
  }
  section,
  aside {
    padding: 16px;
  }
}
</style>
