<script setup lang="ts">
import { ref } from "vue";
import { api, type Draft } from "./api";
const props = defineProps<{ draft: Draft; blocked?: boolean }>();
const emit = defineEmits<{ changed: [draft: Draft] }>();
const busy = ref(false),
  error = ref("");
const labels: Record<string, string> = {
  quantity: "生产需求（件）",
  daily_capacity: "日产能（件）",
  products: "支持产品",
  priority: "产品优先级",
  is_working: "工作日历",
  high: "高",
  medium: "中",
  low: "低",
};
const states = {
  pending: "待确认",
  applied: "已保存",
  cancelled: "已取消",
  expired: "已过期，请重新提出修改",
  conflict: "数据已变更，请重新提出修改",
};
function formatValue(value: unknown) {
  if (Array.isArray(value)) return value.join("、");
  if (typeof value === "boolean") return value ? "开工" : "休息";
  return labels[String(value)] ?? String(value);
}
async function decide(action: "confirm" | "cancel") {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const d = props.draft;
    emit(
      "changed",
      await api<Draft>("/input-drafts/" + d.id + "/decision", "POST", {
        action,
        base_version: d.base_version,
      }),
    );
  } catch (e) {
    error.value = (e as Error).message + "。请重新打开会话核对状态。";
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <section class="proposal" aria-live="polite">
    <strong
      >{{ draft.month.slice(0, 7) }} · 修改草稿 · v{{ draft.base_version }}
      <span v-if="draft.applied_version"
        >→ v{{ draft.applied_version }}</span
      ></strong
    >
    <div v-for="c in draft.changes" :key="c.kind + c.target" class="line">
      <b>{{ c.target }}</b> <small>行版本 {{ c.revision }}</small>
      <template v-for="(v, k) in c.after" :key="k">
        <div v-if="formatValue(v) !== formatValue(c.before[k])">
          {{ labels[k] }}　<del>{{ formatValue(c.before[k]) }}</del> →
          <strong>{{ formatValue(v) }}</strong>
        </div>
      </template>
    </div>
    <b>{{ states[draft.status] }}</b>
    <template v-if="draft.status === 'pending'">
      <small> · 有效至 {{ new Date(draft.expires_at).toLocaleString() }}</small>
      <p v-if="blocked">请先关闭编辑表单并返回当前版本，再处理草稿。</p>
      <div v-else class="controls">
        <button class="primary" :disabled="busy" @click="decide('confirm')">
          确认修改（{{ draft.changes.length }} 项）
        </button>
        <button :disabled="busy" @click="decide('cancel')">取消修改</button>
      </div>
    </template>
    <div role="alert" v-if="error">{{ error }}</div>
  </section>
</template>
<style scoped>
.proposal {
  margin: 12px 0;
  padding: 16px;
  border: 1px solid #98cfc3;
  border-radius: 12px;
  background: #f5fcfa;
  color: #21433f;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: normal;
}
.line {
  margin: 10px 0;
  padding: 8px 0;
  border-top: 1px solid #d8e7e4;
}
small,
del {
  color: #586d70;
}
strong {
  color: #006958;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}
[role="alert"] {
  color: #a23227;
}
</style>
