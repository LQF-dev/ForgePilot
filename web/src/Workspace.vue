<script setup lang="ts">
import { ref, computed, watch, nextTick, onUnmounted } from "vue";
import type { Identity } from "./api";
import Icon from "./Icon.vue";
import { watchWorker, offline, unknown } from "./workerHealth";
watchWorker();
const roles: Record<string, string> = {
  admin: "管理员",
  planner: "计划员",
  viewer: "查看者",
};
const props = defineProps<{ me: Identity; route: string }>();
defineEmits<{ logout: [] }>();
const groups = computed(() =>
  [
    {
      label: "基础数据",
      icon: "database",
      items: Object.entries(props.me.pages).map(([key, p]) => [
        "inputs/" + key,
        p.title,
        "inputs.read",
      ]),
    },
    {
      label: "排程管理",
      icon: "calendar-range",
      items: [
        ["planning", "排程任务", "tasks.read"],
        ["comparison", "方案对比", "tasks.read"],
        ["plans", "正式生产计划", "tasks.read"],
      ],
    },
    {
      label: "报告中心",
      icon: "chart-no-axes-combined",
      items: [
        ["reports", "排程报告", "reports.read"],
        ["comparisons", "版本对比报告", "reports.read"],
      ],
    },
    {
      label: "系统管理",
      icon: "user-round",
      items: [
        ["members", "成员与权限", "members.manage"],
        ["audit", "操作审计", "audit.read"],
        ["monitor", "运行监控", "monitor.read"],
        ["overview", "运行概览", ""],
      ],
    },
  ]
    .map((g) => ({
      ...g,
      items: g.items.filter(
        ([, , permission]) =>
          !permission || props.me.permissions.includes(permission),
      ),
    }))
    .filter((g) => g.items.length),
);
const section = computed(() =>
  groups.value.find((g) => g.items.some(([id]) => id === props.route)),
);
const name = (key: string) =>
  groups.value.flatMap((g) => g.items).find(([id]) => id === key)?.[1];
const workspaceName = computed(() =>
  props.me.workspace_id.startsWith("personal-")
    ? "个人工作空间"
    : props.me.workspace_id,
);
const tabs = ref<string[]>([]),
  expanded = ref(""),
  collapsed = ref(innerWidth < 801),
  profile = ref(false);
const narrow = window.matchMedia("(max-width: 800px)");
function resizeMenu() {
  collapsed.value = narrow.matches;
}
narrow.addEventListener("change", resizeMenu);
onUnmounted(() => narrow.removeEventListener("change", resizeMenu));
let pendingClose = "";
const business = ref<HTMLElement>();
watch(
  () => props.route,
  (key) => {
    if (pendingClose && pendingClose !== key)
      tabs.value = tabs.value.filter((x) => x !== pendingClose);
    pendingClose = "";
    if (business.value) business.value.scrollTop = 0;
    void nextTick(() =>
      document
        .querySelector(".work-tabs .here")
        ?.scrollIntoView({ block: "nearest", inline: "nearest" }),
    );
    if (!tabs.value.includes(key)) tabs.value.push(key);
    expanded.value = section.value?.label || "";
    profile.value = false;
    if (innerWidth < 801) collapsed.value = true;
  },
  { immediate: true },
);
function closeMobile() {
  if (innerWidth < 801) collapsed.value = true;
}
function close(key: string) {
  if (key === props.route) {
    if (!tabs.value.some((x) => x !== key)) return;
    pendingClose = key;
    location.hash = tabs.value.filter((x) => x !== key).at(-1)!;
    return;
  }
  tabs.value = tabs.value.filter((x) => x !== key);
}
</script>
<template>
  <div class="studio" :class="{ collapsed }" @click="profile = false">
    <button
      v-if="!collapsed"
      class="mobile-shade"
      aria-label="关闭导航"
      @click="collapsed = true"
    />
    <nav class="side">
      <div class="fp-logo">
        <img src="./logo.svg" alt="" /><span>ForgePilot</span>
      </div>
      <div v-for="g in groups" :key="g.label">
        <button
          :title="g.label"
          class="parent"
          :class="{ on: collapsed && section === g }"
          @click="
            expanded = expanded === g.label && !collapsed ? '' : g.label;
            collapsed = false;
          "
        >
          <Icon :name="g.icon" /><span>{{ g.label }}</span
          ><Icon
            :name="expanded === g.label ? 'chevron-down' : 'chevron-right'"
          />
        </button>
        <template v-if="expanded === g.label && !collapsed">
          <a
            v-for="[id, label] in g.items"
            :key="id"
            :href="'#' + id"
            @click="closeMobile"
            :class="{ on: route === id }"
            >{{ label }}</a
          >
        </template>
      </div>
      <button class="fold" @click="collapsed = !collapsed" title="切换导航">
        <Icon name="panel-left-close" /><span>收起导航</span>
      </button>
    </nav>
    <div class="desk-area">
      <header class="topline">
        <button title="切换导航" @click="collapsed = !collapsed">
          <Icon name="menu" /></button
        ><span>{{ section?.label }}　/</span><b>{{ name(route) }}</b>
        <div class="spacer" />
        <small v-if="!me.permissions.includes('inputs.write')">业务只读</small>
        <span class="space-id" :title="me.workspace_id"
          ><Icon name="building-2" />{{ workspaceName }}</span
        >
        <button @click.stop="profile = !profile" aria-label="账号菜单">
          <strong>{{ me.username.slice(0, 1).toUpperCase() }}</strong>{{
            me.username.slice(0, 14)
          }}<Icon name="chevron-down" />
        </button>
        <div class="account" v-if="profile">
          <b>{{ me.username }}</b><small>{{
            me.roles.map((r) => roles[r] || r).join(" · ")
          }}</small
          ><button @click="$emit('logout')">退出登录</button>
        </div>
      </header>
      <div v-if="offline || unknown" role="status" class="service-warning">
        {{
          offline
            ? "后台处理服务暂不可用，已暂停提交新的生成和计算任务。历史记录仍可查看。"
            : "暂时无法确认后台服务状态，正在重新连接…"
        }}
      </div>
      <div class="work-tabs" v-if="tabs.length > 1">
        <div v-for="key in tabs" :key="key" :class="{ here: route === key }">
          <a :href="'#' + key">{{ name(key) }}</a><button
            v-if="key !== 'inputs/demand'"
            :title="'关闭' + name(key)"
            @click="close(key)"
          >
            <Icon name="x" />
          </button>
        </div>
      </div>
      <div class="business" ref="business"><slot /></div>
    </div>
  </div>
</template>

<style scoped>
.service-warning {
  padding: 8px 18px;
  background: #fff4da;
  color: #804800;
  font-size: 14px;
}
</style>
