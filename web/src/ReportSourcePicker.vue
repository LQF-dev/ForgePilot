<script lang="ts">
export interface ReportChoice {
  key: string;
  ref: Record<string, unknown>;
  month: string;
  version: number | null;
  current: boolean;
  main: boolean;
  simulation: boolean;
  strategies: string[];
  head: number;
  generation: number;
  position: number;
  created_at: string;
  overview: {
    daily_capacity: Record<string, number>;
    working_days: number;
    demand: number;
    produced: number;
    shortage: number;
    gaps: Record<string, number>;
  } | null;
}
</script>
<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { strategies, stamp } from "./planning";
const props = defineProps<{
  label: string;
  options: ReportChoice[];
  disabled: boolean;
}>();
const model = defineModel<string>({ required: true });
const open = ref(false);
const trigger = ref<HTMLButtonElement>();
const id = useId();
const selected = computed(() =>
  props.options.find((s) => s.key === model.value),
);
const visible = computed(() =>
  open.value ? props.options : selected.value ? [selected.value] : [],
);
function close() {
  open.value = false;
  trigger.value?.focus();
}
watch(
  () => props.disabled,
  (disabled) => {
    if (disabled) open.value = false;
  },
);
function pick(s: ReportChoice) {
  if (!open.value) {
    open.value = true;
    return;
  }
  model.value = s.key;
  close();
}
function title(s: ReportChoice) {
  if (s.version)
    return (
      "正式计划第 " + s.version + " 版" + (s.current ? "（当前）" : "（历史）")
    );
  return (
    (s.simulation ? "私有试算" : "候选试算") +
    " · 第 " +
    s.generation +
    " 轮方案 " +
    String.fromCharCode(65 + s.position)
  );
}
function strategy(s: ReportChoice) {
  const names = s.strategies.map((k) => strategies[k] || k).join("、");
  return names + (s.strategies.length > 1 ? " 得到相同排程" : "");
}
const count = (n: number) => n.toLocaleString("zh-CN");
</script>
<template>
  <div class="source-picker" @keydown.esc="close">
    <button
      ref="trigger"
      type="button"
      class="toggle"
      :disabled="disabled || !options.length"
      :aria-expanded="open"
      :aria-controls="id"
      @click="open = !open"
    >
      <b>{{ label }}</b><span>{{
        open
          ? "收起 ▴"
          : selected
            ? "更换 ▾"
            : options.length
              ? "请选择 ▾"
              : "暂无其他来源"
      }}</span>
    </button>
    <div
      :id="id"
      class="choices"
      :class="{ expanded: open }"
      role="group"
      :aria-label="label"
    >
      <button
        v-for="s in visible"
        :key="s.key"
        type="button"
        class="choice"
        :class="{ active: model === s.key }"
        :disabled="disabled"
        @click="pick(s)"
      >
        <span class="heading"
          ><b>{{ s.month }} · {{ title(s) }}</b
          ><small
            >{{ open && model === s.key ? "已选 · " : ""
            }}{{ stamp(s.created_at) }}</small
          ></span
        >
        <span>{{ strategy(s) }}</span>
        <template v-if="s.overview">
          <span class="totals"
            >需求 {{ count(s.overview.demand) }} 件 · 已排
            {{ count(s.overview.produced) }} 件
            <b :class="{ gap: s.overview.shortage }">{{
              s.overview.shortage
                ? "缺 " + count(s.overview.shortage) + " 件"
                : "无缺口"
            }}</b></span
          >
          <span v-if="s.overview.shortage" class="gap">{{
            Object.entries(s.overview.gaps)
              .map(([code, n]) => "产品 " + code + " 缺 " + count(n) + " 件")
              .join("、")
          }}</span>
          <span
            >开工 {{ s.overview.working_days }} 天 · 日产能
            {{
              Object.entries(s.overview.daily_capacity)
                .map(([code, n]) => code + " " + count(n) + " 件")
                .join("、")
            }}</span
          >
        </template>
        <span v-else class="gap">历史排程明细暂不可用</span>
      </button>
    </div>
  </div>
</template>
<style scoped>
.source-picker {
  min-width: 0;
  margin: 8px 0;
}
.source-picker button {
  display: block;
  width: 100%;
  height: auto;
  white-space: normal;
  text-align: left;
  cursor: pointer;
  line-height: 1.55;
  font-size: 13px;
  overflow-wrap: anywhere;
  box-shadow: none;
}
.source-picker .toggle,
.heading,
.totals {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px 10px;
  flex-wrap: wrap;
}
.source-picker .toggle {
  background: transparent;
  border: none;
  padding: 4px 0 7px;
  color: #183d39;
  font-size: 14px;
}
.toggle span,
.totals b {
  color: #087765;
}
.choices {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 6px;
}
.expanded {
  max-height: 340px;
  overflow: auto;
  padding: 3px;
}
.source-picker .choice {
  background: white;
  border: 1px solid #d3e1df;
  border-radius: 9px;
  padding: 10px 12px;
  color: #506565;
  font-weight: 400;
  display: grid;
  gap: 3px;
}
.source-picker .choice.active {
  border-color: #74b7ac;
}
.source-picker .choice:hover:not(:disabled),
.expanded .choice.active {
  background: #effaf6;
  border-color: #078270;
}
.heading,
.totals {
  color: #193939;
}
.heading b {
  font-size: 14px;
}
.heading small {
  color: #607574;
  font-size: 12px;
}
.choice .gap {
  color: #9b4c12;
}
.source-picker button:focus-visible {
  outline: 2px solid #087765;
  outline-offset: -2px;
}
</style>
