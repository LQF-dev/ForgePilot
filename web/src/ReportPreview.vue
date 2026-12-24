<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { dateLabel, fileUrl, type Detail } from "./reports";
import { actions, strategies, statusText } from "./planning";
const props = defineProps<{ report: Detail }>();
defineEmits<{ select: [id: string] }>();
const tab = ref("报告概览"),
  tableName = ref("目标排程"),
  query = ref(""),
  page = ref(0);
const pdf = ref(""),
  problem = ref("");
const tabs = computed(() => [
  "报告概览",
  "数据明细",
  ...(props.report.steps.some(
    (s) => s.step === "pdf" && s.status === "succeeded",
  )
    ? ["PDF 预览"]
    : []),
  "历史版本",
]);
const table = computed(() =>
  props.report.tables.find((t) => t.title === tableName.value),
);
const rows = computed(
  () =>
    table.value?.rows.filter(
      (row) =>
        !query.value.trim() ||
        row.join(" ").toLowerCase().includes(query.value.trim().toLowerCase()),
    ) ?? [],
);
const metrics = [
  ["需求量", "demand", "件"],
  ["排产量", "produced", "件"],
  ["缺口", "shortage", "件"],
  ["满足率", "fulfillment_pct", "%"],
  ["利用率", "utilization_pct", "%"],
];
const points: Record<string, string> = {
  fulfillment_pct: "fulfillment_pp",
  utilization_pct: "utilization_pp",
};
function change(key: string) {
  const val = props.report.delta?.[points[key] || key];
  return val == null
    ? "不适用"
    : (val > 0 ? "+" : "") + val + (points[key] ? " 个百分点" : " 件");
}
function show(
  value: string | number | null,
  row: (string | number | null)[],
  i: number,
) {
  if (value == null) return "不适用";
  return (
    String(value) +
    (table.value?.headers[i].endsWith("%") ||
    (tableName.value === "总体指标" && row[1] === "%" && [2, 3].includes(i))
      ? "%"
      : "")
  );
}
let request = 0;
function clear() {
  request++;
  if (pdf.value) URL.revokeObjectURL(pdf.value);
  pdf.value = "";
}
async function preview() {
  clear();
  problem.value = "";
  const n = request;
  try {
    const url = await fileUrl(props.report.id, "pdf");
    if (n === request) pdf.value = url;
    else URL.revokeObjectURL(url);
  } catch (e) {
    if (n === request)
      problem.value = e instanceof Error ? e.message : "读取失败";
  }
}
watch(tab, (v) => {
  if (v === "PDF 预览") void preview();
  else clear();
});
watch(
  tableName,
  () => {
    query.value = "";
    page.value = 0;
  },
  { flush: "sync" },
);
watch(query, () => (page.value = 0));
onUnmounted(clear);
</script>
<template>
  <section class="rc-panel">
    <div class="rc-tabs">
      <button
        v-for="name in tabs"
        :key="name"
        :aria-pressed="tab === name"
        @click="tab = name"
      >
        {{ name }}
      </button>
    </div>
    <template v-if="tab === '报告概览'">
      <div v-if="report.baseline" class="rc-note">
        对比基准　{{ report.baseline.month }} ·
        {{
          report.baseline.plan_version
            ? "正式计划 v" + report.baseline.plan_version
            : report.baseline.simulation
              ? "私有试算"
              : "候选试算"
        }}
        · {{ report.baseline.input_id }}　差值按目标减基准计算
      </div>
      <div class="rc-metrics">
        <div v-for="[label, key, unit] in metrics" :key="key">
          <small>{{ label }}</small><strong
            >{{ report.summary[key]?.toLocaleString("zh-CN") ?? "不适用"
            }}<small v-if="report.summary[key] != null">{{
              unit
            }}</small></strong
          ><small v-if="report.delta">{{ change(key) }}</small>
        </div>
      </div>
      <div class="rc-line">
        <h2>产能使用情况</h2>
        <span>{{ report.summary.working_days }} 个开工日</span>
      </div>
      <div class="rc-load">
        <div
          :style="{ width: (report.summary.utilization_pct ?? 0) + '%' }"
        ></div>
      </div>
      <div class="rc-line">
        <small
          >已排产 {{ report.summary.produced }} /
          {{ report.summary.capacity }} 件</small
        ><small>剩余 {{ report.summary.remaining }} 件</small>
      </div>
      <template v-if="report.analysis">
        <div class="rc-line rc-intro">
          <h2>分析摘要</h2>
          <small>{{
            report.analysis.model ||
            (report.analysis.mode === "fallback"
              ? "本地降级 · " + report.analysis.fallback_reason
              : "本地规则")
          }}</small>
        </div>
        <p>{{ report.analysis.summary.text }}</p>
        <p v-if="report.analysis.comparison">
          {{ report.analysis.comparison.text }}
        </p>
        <div class="rc-columns">
          <section
            v-for="group in [
              { title: '重点发现', items: report.analysis.findings },
              { title: '行动建议', items: report.analysis.recommendations },
            ]"
            :key="group.title"
          >
            <b>{{ group.title }}</b>
            <div v-for="item in group.items" :key="item.text" class="rc-fact">
              {{ item.text }}
              <button
                v-for="id in item.references"
                :key="id"
                :title="report.analysis.evidence[id]?.path"
                @click="
                  tableName = '证据索引';
                  tab = '数据明细';
                  query = id;
                "
              >
                {{ id }}
              </button>
            </div>
          </section>
        </div>
      </template>
      <p v-else>摘要尚未生成，以上数字来自提交时保存的排程快照。</p>
    </template>
    <template v-if="tab === '数据明细'">
      <div v-if="!report.tables.length" class="rc-note">
        摘要步骤完成后可查看所有明细。
      </div>
      <template v-else>
        <div class="rc-line rc-tools">
          <select v-model="tableName" aria-label="数据表">
            <option v-for="t in report.tables" :key="t.title">
              {{ t.title }}
            </option></select
          ><input
            v-model="query"
            placeholder="搜索当前表"
            aria-label="搜索当前表"
          />
        </div>
        <div v-if="table" class="rc-scroll">
          <table>
            <thead>
              <tr>
                <th v-for="h in table.headers" :key="h">{{ h }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(row, k) in rows.slice(page * 20, page * 20 + 20)"
                :key="k"
              >
                <td v-for="(v, i) in row" :key="i">{{ show(v, row, i) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="rc-line">
          <small>共 {{ rows.length }} 条 · 数量单位为件</small>
          <div v-if="rows.length > 20">
            <button :disabled="page === 0" @click="page--">上一页</button
            >{{ page + 1 }} / {{ Math.ceil(rows.length / 20)
            }}<button
              :disabled="(page + 1) * 20 >= rows.length"
              @click="page++"
            >
              下一页
            </button>
          </div>
        </div>
      </template>
    </template>
    <template v-if="tab === 'PDF 预览'">
      <div v-if="problem" role="alert">
        {{ problem }}<button @click="preview">重试读取</button>
      </div>
      <iframe
        v-else-if="pdf"
        title="已归档的 PDF 报告"
        :src="pdf + '#toolbar=0'"
      ></iframe>
      <p v-else>正在读取 PDF…</p>
    </template>
    <template v-if="tab === '历史版本'">
      <h2>{{ report.month }} 的正式报告</h2>
      <p class="rc-note">
        输入 {{ report.source.input_id }}　·　{{
          report.source.strategies.map((s) => strategies[s]).join(" / ")
        }}　·　确认时 r{{ report.source.revision }}
      </p>
      <button
        class="rc-version rc-line"
        v-for="v in report.versions"
        :key="v.id"
        :aria-pressed="v.id === report.id"
        @click="$emit('select', v.id)"
      >
        <b>v{{ v.version }}　{{ v.current_plan ? "当前" : "历史" }}</b
        ><small>{{ dateLabel(v.created_at) }}</small
        >{{ statusText[v.status] }}
        {{ v.id === report.id ? "· 正在查看" : "→" }}
      </button>
      <h2 class="rc-intro">本版生成记录</h2>
      <div
        class="rc-line rc-history"
        v-for="h in report.history"
        :key="h.revision"
      >
        <span>r{{ h.revision }}　{{ actions[h.action] }} {{ h.error }}</span
        ><small>{{ dateLabel(h.created_at) }}</small>
      </div>
      <p class="rc-note">
        报告编号　{{ report.id }}<br />正式计划　{{ report.source.plan_id
        }}<br />排程任务　{{ report.task_id }}
      </p>
    </template>
  </section>
</template>
