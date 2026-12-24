<script setup lang="ts">
import { computed } from "vue";
import type { ToolEvent } from "./api";

const props = defineProps<{ events: ToolEvent[]; status: string }>();
const titles: Record<string, string> = {
  propose_report: "报告来源与操作提议",
  propose_schedule: "排程操作提议",
  prefill_form: "打开编辑表单",
  navigate_page: "操作业务页面",
  query_production_demand: "查询生产需求",
  query_production_capacity: "查询生产能力",
  query_working_calendar: "查询工作日历",
  query_product_priority: "查询产品优先级",
  preview_demand_change: "预览需求修改",
  preview_capacity_change: "预览产能修改",
  preview_calendar_change: "预览日历修改",
  preview_priority_change: "预览优先级修改",
};
const fields: Record<string, string> = {
  report_id: "报告编号",
  baseline: "基准来源",
  format: "文件格式",
  source: "来源类型",
  comparison: "版本对比",
  action: "操作",
  edit: "打开编辑",
  base_version: "月度版本",
  revision: "行版本",
  kind: "页签",
  keyword: "筛选",
  products_only: "仅匹配支持产品",
  target: "定位",
  month: "月份",
  product: "产品",
  line: "产线",
  code: "编号",
  day: "日",
  work_date: "日期",
  is_working: "开工",
  products: "支持产品",
  priority: "优先级",
  quantity: "需求量",
  daily_capacity: "日产能",
  expected: "指定原值",
};
const calls = computed(() => {
  const byId = new Map<string, ToolEvent>();
  for (const event of props.events)
    byId.set(event.id, { ...byId.get(event.id), ...event });
  return [...byId.values()];
});
function state(c: ToolEvent) {
  if (c.result?.error) return c.args ? "未成功" : "未执行";
  if ((c.name === "navigate_page" || c.name === "prefill_form") && c.result)
    return "页面已响应";
  if (
    (c.name === "propose_schedule" || c.name === "propose_report") &&
    c.result
  )
    return "已提议";
  if (c.result) return c.result.pending ? "预览完成" : "查询完成";
  return props.status === "streaming" ? "执行中" : "已中断";
}
function summary(c: ToolEvent) {
  const r = c.result;
  if (!r)
    return props.status === "streaming" ? "正在处理请求…" : "没有收到执行结果";
  if (r.error) return String(r.error);
  if (r.summary) return String(r.summary);
  if (r.pending)
    return `已纳入本批 ${r.count} 项草稿 · 基于 v${r.base_version}`;
  let text = `匹配 ${r.matched} 条`;
  if (r.total_units != null) text += ` · 合计 ${r.total_units} 件`;
  if (r.daily_units != null) text += ` · 日产能 ${r.daily_units} 件`;
  if (
    Array.isArray(r.working) &&
    Array.isArray(r.rest) &&
    Array.isArray(r.missing)
  )
    text += ` · 开工 ${r.working.length} 天，休息 ${r.rest.length} 天，未配置 ${r.missing.length} 天`;
  if (r.truncated) text += " · 明细已截断";
  return text;
}
function value(v: unknown) {
  if (v == null) return "未指定";
  if (Array.isArray(v)) return v.join("、");
  if (typeof v === "boolean") return v ? "是" : "否";
  return String(v);
}
</script>
<template>
  <section class="trace" aria-label="工具调用过程">
    <header>
      工具调用 · {{ calls.length }} <span>展开查看参数和结果</span>
    </header>
    <details v-for="(c, index) in calls" :key="c.id">
      <summary>
        <div class="row">
          <span class="number">{{ index + 1 }}</span><b>{{
            c.name ? titles[c.name] || c.name : "工具校验"
          }}</b>
          <span
            class="state"
            :class="{
              bad: c.result?.error || (!c.result && status !== 'streaming'),
            }"
            >{{ state(c) }}</span
          >
        </div>
        <div class="note">{{ summary(c) }}</div>
      </summary>
      <div class="body">
        <code v-if="c.name">{{ c.name }}</code>
        <small v-if="c.batch_ms != null">本批耗时 {{ c.batch_ms }} ms</small>
        <template v-if="c.args">
          <h4>提取参数</h4>
          <dl>
            <template v-for="(v, k) in c.args" :key="k">
              <dt>
                {{ fields[k] || k }} <code>{{ k }}</code>
              </dt>
              <dd>{{ value(v) }}</dd>
            </template>
          </dl>
        </template>
        <template v-if="c.result">
          <h4>执行结果</h4>
          <p v-if="c.result.pending">
            这里记录生成草稿时的结果，保存状态以修改卡片为准。
          </p>
          <pre tabindex="0">{{ JSON.stringify(c.result, null, 2) }}</pre>
        </template>
      </div>
    </details>
  </section>
</template>
<style scoped>
.trace {
  margin: 12px 0;
  border: 1px solid #d7e6e6;
  border-radius: 12px;
  background: #f8fbfc;
  font-size: 13px;
  overflow-wrap: anywhere;
}
header,
.row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
header {
  padding: 9px 14px;
  color: #456270;
  font-weight: 600;
}
header span,
small {
  margin-left: auto;
  color: #536b78;
  font-weight: 400;
  font-size: 12px;
}
details {
  border-top: 1px solid #e1eaea;
}
summary {
  padding: 10px 14px;
  cursor: pointer;
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
summary:hover {
  background: #edf6f5;
}
.number {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  background: #e3efee;
  border-radius: 50%;
  font-size: 11px;
}
.state {
  margin-left: auto;
  color: #087060;
}
.bad {
  color: #a03920;
}
.row::after {
  content: "";
  height: 6px;
  width: 6px;
  border: solid #617883;
  border-width: 0 1.5px 1.5px 0;
  transform: rotate(45deg);
  margin: 0 3px 3px;
}
details[open] .row::after {
  transform: rotate(225deg);
  margin-top: 6px;
}
.note {
  margin: 3px 0 0 28px;
  color: #476272;
}
.body {
  padding: 0 14px 14px;
}
code {
  color: #086258;
  font-size: 12px;
}
small {
  display: block;
}
h4 {
  margin: 10px 0 4px;
}
dl {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  margin: 0;
  background: white;
  border-radius: 6px;
}
dt,
dd {
  margin: 0;
  padding: 5px 9px;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  overflow: auto;
  max-height: 260px;
  margin: 0;
  background: #eef3f5;
  padding: 10px;
  border-radius: 7px;
  font-size: 12px;
}
p {
  margin: 4px 0;
  color: #52656c;
}
</style>
