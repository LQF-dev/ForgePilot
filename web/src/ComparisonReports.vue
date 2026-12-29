<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api } from "./api";
import ReportSourcePicker, {
  type ReportChoice as Source,
} from "./ReportSourcePicker.vue";
defineProps<{ writable: boolean }>();
defineEmits<{ ask: [text: string] }>();
type Summary = Record<string, number | null>;
type Section = { indicators: { summary: Summary } };
type Preview = {
  target: Section;
  baseline: Section;
  delta: { summary: Summary; products: Record<string, Summary> };
};
const sources = ref<Source[]>([]),
  target = ref(""),
  baseline = ref(""),
  result = ref<Preview>(),
  error = ref(""),
  loading = ref(false);
watch([target, baseline], () => {
  result.value = undefined;
  error.value = "";
});
const metrics = [
  ["月需求量", "demand"],
  ["理论产能", "capacity"],
  ["排产量", "produced"],
  ["缺口", "shortage"],
  ["满足率", "fulfillment_pct"],
  ["利用率", "utilization_pct"],
];
const chosen = computed(() =>
  sources.value.find((s) => s.key === target.value),
);
const base = computed(() =>
  sources.value.find((s) => s.key === baseline.value),
);
function display(n: number | null, unit = "", sign = false) {
  return n == null
    ? "—"
    : (sign && n > 0 ? "+" : "") + n.toLocaleString("zh-CN") + unit;
}
async function refresh() {
  loading.value = true;
  error.value = "";
  result.value = undefined;
  try {
    sources.value = await api<Source[]>("/reports/sources");
    target.value = sources.value[0]?.key || "";
    baseline.value = sources.value[1]?.key || "";
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}
async function preview() {
  if (!chosen.value || !base.value || target.value === baseline.value) return;
  loading.value = true;
  error.value = "";
  result.value = undefined;
  try {
    result.value = await api<Preview>("/reports/preview", "POST", {
      target: chosen.value.ref,
      baseline: base.value.ref,
    });
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}
onMounted(refresh);
</script>
<template>
  <section class="listing">
    <div class="rowline">
      <h1>版本对比报告</h1>
      <div class="spacer" />
      <button :disabled="loading" @click="refresh">刷新来源</button>
    </div>
    <div class="box">
      <div class="source-pair">
        <ReportSourcePicker
          v-model="baseline"
          label="基准版本"
          :options="sources"
          :disabled="loading"
        />
        <ReportSourcePicker
          v-model="target"
          label="目标版本"
          :options="sources"
          :disabled="loading"
        />
      </div>
      <div class="rowline">
        <button
          class="primary"
          :disabled="loading || !target || !baseline || baseline === target"
          @click="preview"
        >
          对比版本
        </button>
      </div>
      <p v-if="error" class="err">{{ error }}</p>
      <p class="no-data" v-else-if="!loading && sources.length < 2">
        至少需要两个排程来源。请先在
        <a href="#planning">排程任务</a> 中生成候选方案或确认正式计划。
      </p>
      <p v-else-if="baseline === target && !loading">请选取两个不同的版本。</p>
      <template v-if="result">
        <div class="list-scroll">
          <table>
            <thead>
              <tr>
                <th>业务指标</th>
                <th>基准版本</th>
                <th>目标版本</th>
                <th>变化</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="[name, key] in metrics" :key="key">
                <td>{{ name }}</td>
                <td v-for="s in [result.baseline, result.target]">
                  {{
                    display(
                      s.indicators.summary[key],
                      key.endsWith("pct") ? "%" : " 件",
                    )
                  }}
                </td>
                <td>
                  {{
                    display(
                      result.delta.summary[key.replace("_pct", "_pp")],
                      key.endsWith("pct") ? " 个百分点" : " 件",
                      true,
                    )
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <h3>产品变化</h3>
        <div class="list-scroll">
          <table>
            <thead>
              <tr>
                <th>产品编号</th>
                <th>需求变化</th>
                <th>排产变化</th>
                <th>缺口变化</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(p, code) in result.delta.products" :key="code">
                <td>{{ code }}</td>
                <td v-for="k in ['demand', 'produced', 'shortage']">
                  {{ display(p[k], " 件", true) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <button
          v-if="
            writable &&
            chosen?.version &&
            base?.version &&
            chosen.month === base.month
          "
          @click="
            $emit(
              'ask',
              '生成' +
                chosen.month +
                '排程报告，对比第' +
                chosen.version +
                '版和第' +
                base.version +
                '版',
            )
          "
        >
          在助手中核对报告来源
        </button>
      </template>
    </div>
  </section>
</template>
<style scoped>
select {
  display: block;
  max-width: 100%;
  width: 410px;
  margin-top: 6px;
}
label {
  max-width: 100%;
}
.rowline {
  align-items: end;
}
.box {
  padding: 20px;
}
.box .rowline {
  padding: 0 0 16px;
}
</style>

<style scoped>
.source-pair {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
  gap: 0 16px;
  align-items: start;
}
</style>
