<script setup lang="ts">
import { computed } from "vue";
import type { Draft, Plan } from "./api";
const props = defineProps<{
  plan: Plan;
  draft?: Draft | null;
  turnStatus: string;
}>();
const stopped = computed(
  () =>
    ["failed", "cancelled"].includes(props.turnStatus) ||
    ["expired", "conflict", "cancelled"].includes(props.draft?.status ?? ""),
);
const labels = {
  pending: "待执行",
  waiting: "执行中",
  done: "已完成",
  confirm: "待确认",
  failed: "已停止",
  skipped: "已跳过",
};
const done = computed(
  () => props.plan.steps.filter((s) => s.status === "done").length,
);
</script>
<template>
  <section class="steps" aria-label="任务计划" aria-live="polite">
    <header>
      <b>任务计划</b><span>{{ done }} / {{ plan.steps.length }} 步完成</span>
    </header>
    <ol>
      <li v-for="(s, i) in plan.steps" :key="i" :class="s.status">
        <div>
          <b>{{ i + 1 }}. {{ s.label }}</b
          ><small>{{
            stopped && s.status === "pending"
              ? "已跳过"
              : stopped && ["waiting", "confirm"].includes(s.status)
                ? "已停止"
                : labels[s.status]
          }}</small>
        </div>
        <small>{{ s.args.month }}</small>
        <p v-if="s.result && s.status !== 'confirm'">{{ s.result }}</p>
      </li>
    </ol>
    <p v-if="stopped">任务已停止，后续步骤不会执行。</p>
    <p v-else-if="plan.steps.some((s) => s.status === 'confirm')">
      {{
        draft
          ? "确认草稿后继续。"
          : "请在表单中核对。若已关闭且未生成草稿，请重新发起。"
      }}
    </p>
    <p v-else-if="draft?.status === 'applied'">{{ plan.message }}</p>
  </section>
</template>
<style scoped>
.steps {
  margin: 12px 0;
  padding: 14px 16px;
  border: 1px solid #cbdce4;
  border-radius: 12px;
  background: #f8fbfd;
  color: #173954;
  font-size: 14px;
  line-height: 1.55;
}
header,
li div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
ol {
  list-style: none;
  padding: 0;
  margin: 10px 0 0;
}
li {
  padding: 7px 0 7px 10px;
  border-left: 3px solid #d6e1e8;
  margin-top: 5px;
}
small,
header span {
  font-size: 12px;
  color: #547083;
  white-space: nowrap;
}
.done {
  border-color: #0c967e;
}
.done div small {
  color: #087560;
}
.waiting,
.confirm {
  border-color: #cb810d;
}
.waiting div small,
.confirm div small {
  color: #905500;
}
.failed {
  border-color: #bd4242;
}
.failed div small {
  color: #a23434;
}
p {
  margin: 4px 0 0;
  white-space: pre-line;
  overflow-wrap: anywhere;
}
</style>
