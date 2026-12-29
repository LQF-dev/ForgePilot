<script setup lang="ts">
import JobNotice from "./JobNotice.vue";
import { offline, progressLabel } from "./workerHealth";
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from "vue";
import { api, type ReportProposal } from "./api";
import { reportSteps, strategies, statusText, stamp } from "./planning";
import { size, dateLabel, type Detail } from "./reports";
import ReportSourcePicker, {
  type ReportChoice as Source,
} from "./ReportSourcePicker.vue";
type Saved = {
  id: string;
  month: string;
  version: string | null;
  input_id: string;
  formats: string[];
  created_at: string;
  independent: boolean;
};
type Run = Pick<
  Detail,
  | "id"
  | "task_id"
  | "steps"
  | "source"
  | "baseline"
  | "analysis"
  | "status"
  | "revision"
  | "summary"
  | "delta"
> & { attempts: number; independent: boolean };
const props = defineProps<{
  tid: string;
  card: ReportProposal;
  blocked: boolean;
  latest: boolean;
}>();
const emit = defineEmits<{ scroll: []; bound: [id: string]; open: [] }>();
const target = ref(props.card.target || ""),
  baseline = ref(props.card.baseline || ""),
  compare = ref(props.card.comparison);
const provider = ref(props.card.provider || "demo");
const choices = ref<Source[]>([]),
  saved = ref<Saved[]>([]);
const rid = ref(props.card.rid || ""),
  run = ref<Run>(),
  error = ref(""),
  busy = ref(false),
  visible = ref(props.latest);
const path = "/turns/" + props.tid + "/report",
  root = "/reports/chat/runs";
const chosen = computed(() =>
  choices.value.find((s) => s.key === target.value),
);
const create = props.card.action === "create";
const reasons: Record<string, string> = {
  FONT_UNAVAILABLE: "请检查 Worker 的中文字体",
  ANALYSIS_FAILED: "请先恢复摘要",
  LEASE_EXPIRED: "执行租约过期",
  RENDER_ERROR: "文件渲染失败",
  ANALYSIS_ERROR: "摘要生成失败",
};
const failed = computed(() => run.value?.status === "failed");
const titles = {
  create: "生成排程报告",
  inspect: "报告进度与摘要",
  download: "查看报告",
  retry: "重试失败文件",
};
const selectedFormat = computed(() =>
  props.card.format === "both" ? "" : props.card.format,
);
const sourceName = (s: Run["source"]) =>
  [
    s.month,
    s.plan_version
      ? "正式 v" + s.plan_version
      : s.simulation
        ? "私有试算"
        : "候选试算",
    "第 " + s.generation + " 轮",
    s.strategies.map((k) => strategies[k] || k).join("、") +
      (s.strategies.length > 1 ? " 得到相同排程" : ""),
  ].join(" · ");
let timer: number,
  epoch = 0,
  disposed = false;
const message = (e: unknown) =>
  e instanceof Error ? e.message : "读取失败，请重试";
async function update(op: () => Promise<Run>, manual = true) {
  clearTimeout(timer);
  const n = ++epoch;
  if (manual) busy.value = true;
  try {
    const value = await op();
    if (disposed || n !== epoch) return;
    run.value = value;
    rid.value = value.id;
    if (props.card.rid !== value.id) emit("bound", value.id);
    error.value = "";
    if (value.status === "running")
      timer = window.setTimeout(() => refresh(false), 1200);
  } catch (e) {
    if (n !== epoch || disposed) return;
    error.value = message(e);
    if (!manual && run.value?.status === "running")
      timer = window.setTimeout(() => refresh(false), 5000);
  } finally {
    if (n === epoch) busy.value = false;
  }
}
function refresh(manual = true) {
  if (!disposed && rid.value)
    return update(() => api<Run>(root + "/" + rid.value), manual);
}
async function init() {
  visible.value = true;
  busy.value = true;
  error.value = "";
  try {
    if (!create) saved.value = await api<Saved[]>(root);
    if (disposed) return;
    if (rid.value) await refresh();
    else if (create) choices.value = await api<Source[]>("/reports/sources");
  } catch (e) {
    error.value = message(e);
  } finally {
    busy.value = false;
  }
  if (props.latest && !disposed) {
    await nextTick();
    emit("scroll");
  }
}
function selectSaved(e: Event) {
  const id = (e.target as HTMLSelectElement).value;
  if (!id) return;
  void update(() => api<Run>(path + "/link/" + id, "POST", {})).then(() => {
    (e.target as HTMLSelectElement).value = rid.value;
  });
}
function submit() {
  const s = chosen.value;
  if (!s || busy.value || props.blocked) return;
  void update(() =>
    api<Run>(path, "POST", {
      target: s.key,
      head: s.head,
      main: s.main,
      baseline: compare.value ? baseline.value : null,
      provider: provider.value,
      format: "pdf",
    }),
  );
}
function retry(format = "both") {
  const d = run.value;
  if (!d || busy.value || props.blocked) return;
  void update(() =>
    api<Run>(path + "/" + d.id + "/retry", "POST", {
      revision: d.revision,
      attempts: d.attempts,
      format,
    }),
  );
}
watch(target, () => {
  if (target.value === baseline.value) baseline.value = "";
});
onMounted(() => {
  if (visible.value) void init();
});
onUnmounted(() => {
  disposed = true;
  epoch++;
  clearTimeout(timer);
});
</script>
<template>
  <section class="report-card" aria-label="聊天报告">
    <div class="line">
      <strong>{{ titles[card.action] }}</strong>
      <button v-if="!visible" @click="init">展开报告</button>
      <button v-else :disabled="busy" @click="init">刷新</button>
    </div>
    <template v-if="visible">
      <p v-if="error" role="alert">{{ error }}</p>
      <template v-if="create && !rid">
        <template v-if="choices.length">
          <ReportSourcePicker
            label="目标来源"
            v-model="target"
            :options="choices"
            :disabled="busy"
          />
          <label class="compare"
            ><input type="checkbox" v-model="compare" :disabled="busy" />
            对比试算或正式计划（目标减基准）</label
          >
          <ReportSourcePicker
            v-if="compare"
            label="基准来源"
            v-model="baseline"
            :options="choices.filter((o) => o.key !== target)"
            :disabled="busy"
          />
          <div class="options">
            <label
              >分析摘要<select v-model="provider" :disabled="busy">
                <option value="demo">本地规则</option>
                <option value="deepseek">DeepSeek</option>
              </select></label
            >
          </div>
          <p v-if="provider === 'deepseek'" class="warn">
            确认后将向 DeepSeek
            发送月份、相关产品与产线编码及汇总指标，可能产生费用。
          </p>
          <p v-if="chosen">
            {{
              chosen.main
                ? "正式报告 · 生成完成后可在报告中心查看。"
                : "独立报告 · 不改变原任务或正式计划，可在助手中查看。"
            }}
          </p>
          <button
            class="primary"
            :disabled="
              busy ||
              blocked ||
              offline ||
              !chosen ||
              (compare && (!baseline || baseline === target))
            "
            @click="submit"
          >
            确认生成报告
          </button>
        </template>
        <p v-else-if="!busy">
          暂无来源。<a href="#planning">前往排程工作台</a> 生成候选方案。
        </p>
      </template>
      <label v-if="!create && saved.length"
        >已有报告<select
          :value="rid"
          :disabled="busy || blocked"
          @change="selectSaved"
        >
          <option disabled value="">请选择报告</option>
          <option v-for="s in saved" :key="s.id" :value="s.id">
            {{ s.month }} · {{ s.version ? "正式 v" + s.version : "试算" }} ·
            {{ s.formats.map((f) => reportSteps[f]).join(" / ") }} ·
            {{ dateLabel(s.created_at) }} · {{ s.id.slice(0, 6) }}
          </option>
        </select></label
      >
      <p v-else-if="!create && !busy && !rid">
        暂无已生成报告。请先发送「生成排程报告」。
      </p>
      <template v-if="run">
        <JobNotice v-if="run.status === 'running'" :jobs="run.steps" report />
        <div class="line">
          <b
            >{{ run.independent ? "独立报告" : "正式报告" }} ·
            {{ run.id.slice(0, 8) }}</b
          ><span>{{
            run.status === "running"
              ? progressLabel("生成中", run.status)
              : failed &&
                  run.steps.some(
                    (s) => s.step !== "analysis" && s.status === "succeeded",
                  )
                ? "部分失败"
                : statusText[run.status]
          }}</span>
        </div>
        <p>
          目标　{{ sourceName(run.source) }}<br v-if="run.baseline" /><span
            v-if="run.baseline"
            >基准　{{ sourceName(run.baseline) }}</span
          >
        </p>
        <p v-if="run.summary">
          目标已排 {{ run.summary.produced }} 件，缺口
          {{ run.summary.shortage }} 件。
          <template v-if="run.delta && run.delta.shortage != null">
            {{
              run.delta.shortage === 0
                ? "缺口与基准相同。"
                : "较基准" +
                  (run.delta.shortage > 0 ? "增加" : "减少") +
                  Math.abs(run.delta.shortage) +
                  " 件缺口。"
            }}
          </template>
        </p>
        <div class="steps" aria-live="polite">
          <div
            v-for="s in run.steps"
            :key="s.step"
            :class="{ attention: s.step === selectedFormat }"
          >
            <div class="line">
              <b
                >{{ reportSteps[s.step] }} ·
                {{ progressLabel(statusText[s.status], s.status) }}</b
              ><small>{{
                size(s.size) || "累计领取 " + s.total_attempts + " 次"
              }}</small>
            </div>
            <small v-if="s.error"
              >{{ reasons[s.error] || s.error }}
              {{ s.retry_at ? stamp(s.retry_at) + " 自动重试" : "" }}</small
            >
            <button
              v-if="
                failed &&
                s.step !== 'analysis' &&
                s.status === 'failed' &&
                run.steps[0].status === 'succeeded'
              "
              :disabled="offline || busy || blocked"
              @click="retry(s.step)"
            >
              仅重试 {{ reportSteps[s.step] }}
            </button>
          </div>
        </div>
        <p
          v-if="
            !create &&
            selectedFormat &&
            !run.steps.some((s) => s.step === selectedFormat)
          "
        >
          这份报告没有申请该格式，请选择其他报告或新建报告。
        </p>
        <button
          v-if="failed"
          :disabled="offline || busy || blocked"
          @click="retry()"
        >
          重试失败步骤
        </button>
        <template v-if="run.analysis">
          <h4>
            分析摘要 ·
            {{
              run.analysis.model ||
              (run.analysis.mode === "fallback" ? "降级为本地规则" : "本地规则")
            }}
          </h4>
          <p>{{ run.analysis.summary.text }}</p>
          <p v-if="run.analysis.comparison">
            {{ run.analysis.comparison.text }}
          </p>
          <details>
            <summary>重点、建议与证据</summary>
            <p v-for="f in run.analysis.findings" :key="f.text">
              {{ f.text }} <small>{{ f.references.join(" / ") }}</small>
            </p>
            <p v-for="f in run.analysis.recommendations" :key="f.text">
              建议 · {{ f.text }} <small>{{ f.references.join(" / ") }}</small>
            </p>
            <div v-for="(v, k) in run.analysis.evidence" :key="k">
              <small
                >{{ k }}　{{ v.value ?? "不适用" }} {{ v.unit }} ·
                {{ v.path }}</small
              >
            </div>
          </details>
        </template>
        <a
          @click="emit('open')"
          v-if="!run.independent"
          :href="'#reports/' + run.id"
          >在报告中心查看 ↗</a
        >
      </template>
    </template>
  </section>
</template>
<style scoped>
.report-card {
  background: #f5faf9;
  border: 1px solid #c6e2dc;
  border-radius: 14px;
  padding: 16px 18px;
  font-size: 14px;
  overflow-wrap: anywhere;
  min-width: 0;
  margin: 12px 0;
}
.line,
.compare {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.line {
  justify-content: space-between;
}
strong {
  font-size: 17px;
  color: #0a6257;
}
label {
  display: block;
  min-width: 0;
  font-weight: 600;
  margin: 10px 0;
}
select {
  max-width: 100%;
  width: 100%;
  display: block;
  margin-top: 6px;
  font-size: 14px;
  padding: 9px;
}
input[type="checkbox"] {
  width: auto;
  accent-color: #087765;
}
.options,
.steps {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(175px, 100%), 1fr));
  gap: 10px;
}
.steps > div {
  background: white;
  border: 1px solid #dae7e6;
  padding: 10px;
  border-radius: 9px;
}
.steps .attention {
  border-color: #098674;
}
button:not(.primary),
a,
summary {
  color: #076859;
  font-weight: 600;
  cursor: pointer;
}
a {
  display: inline-block;
  margin-top: 12px;
}
button:not(.primary) {
  padding: 5px 6px;
}
p {
  margin: 9px 0;
  line-height: 1.65;
}
h4 {
  margin: 16px 0 6px;
}
.warn,
[role="alert"] {
  color: #884713;
}
</style>
