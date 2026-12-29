<script setup lang="ts">
import { nextTick, ref, computed, watch, watchEffect, onUnmounted } from "vue";
import Icon from "./Icon.vue";
import DraftCard from "./DraftCard.vue";
import { api, type Draft, type InputAction, type PageResult } from "./api";

import type { Kind, Pages, CurrentPage } from "./api";
const props = defineProps<{
  writable: boolean;
  pages: Pages;
  view: Kind;
  initialMonth: string;
  refreshMonth: string;
  refreshTick: number;
}>();
const emit = defineEmits<{
  context: [page: CurrentPage | null];

  formDraft: [tid: string, draft: Draft];
}>();
const focusRow = ref<Row>();
const opened = ref(false);
const origin = ref<{
  tid: string;
  id: string;
  version: number;
  draftField?: string;
}>();
const review = ref<Draft>();

function closeEditor() {
  dialog.value?.close();
  opened.value = false;
  origin.value = undefined;
  review.value = undefined;
}
function finishForm(receipt: Draft) {
  const tid = origin.value?.tid;
  if (!tid) return;
  closeEditor();
  message.value =
    receipt.status === "applied"
      ? "已保存到 v" + receipt.applied_version
      : "已取消修改";
  emit("formDraft", tid, receipt);
}
const initial = ref("");
const formValues = computed(() =>
  JSON.stringify([
    code.value,
    amount.value,
    products.value,
    day.value,
    working.value,
    priority.value,
  ]),
);
const dirty = computed(
  () =>
    opened.value &&
    !review.value &&
    !removing.value &&
    initial.value !== formValues.value,
);
const levels = { high: "高", medium: "中", low: "低" };

type Row = {
  id: string;
  revision: number;
  updated_at: string;
  code?: string;
  quantity?: number;
  daily_capacity?: number;
  products?: string[];
  work_date?: string;
  is_working?: boolean;
  priority?: keyof typeof levels;
};
type Snapshot = Record<Kind, Row[]>;
const month = ref(props.initialMonth),
  kind = ref<Kind>(props.view),
  query = ref("");
const data = ref<Snapshot>(),
  loading = ref(false),
  saving = ref(false);
const error = ref(""),
  issue = ref(""),
  message = ref("");
const dialog = ref<HTMLDialogElement>(),
  target = ref<Row>(),
  removing = ref(false);
const code = ref(""),
  amount = ref<number | string>(""),
  products = ref(""),
  day = ref(""),
  working = ref(true),
  priority = ref<keyof typeof levels>("medium");
const base = computed(() => "/inputs/" + month.value);
const days = computed(() =>
  new Date(
    Number(month.value.slice(0, 4)),
    Number(month.value.slice(5)),
    0,
  ).getDate(),
);
const workdays = computed(
  () => data.value?.calendar.filter((r) => r.is_working).length ?? 0,
);
const demand = computed(
  () => data.value?.demand.reduce((n, r) => n + r.quantity!, 0) ?? 0,
);
const capacity = computed(
  () => data.value?.capacity.reduce((n, r) => n + r.daily_capacity!, 0) ?? 0,
);
const line = computed(() => kind.value === "capacity");
const calendar = computed(() => kind.value === "calendar");
const caption = computed(() =>
  calendar.value ? "日期" : line.value ? "产线编号" : "产品编号",
);
const productsOnly = ref(false);
const rows = computed(
  () =>
    data.value?.[kind.value].filter((r) =>
      productsOnly.value
        ? r.products?.includes(query.value.trim().toUpperCase())
        : [
            r.code,
            r.work_date,
            r.products?.join(" "),
            r.priority && levels[r.priority],
            r.is_working == null ? "" : r.is_working ? "开工" : "休息",
          ]
            .join(" ")
            .toUpperCase()
            .includes(query.value.trim().toUpperCase()),
    ) ?? [],
);
const pageSize = 20;
const offset = ref(0);
const visibleRows = computed(() =>
  rows.value.slice(offset.value, offset.value + pageSize),
);
watch(rows, () => (offset.value = 0), { flush: "sync" });
watch(offset, () => {
  if (!visibleRows.value.some((r) => r.id === focusRow.value?.id))
    focusRow.value = undefined;
});
function choose(r: Row) {
  focusRow.value = focusRow.value?.id === r.id ? undefined : r;
}
watch(rows, (list) => {
  if (!list.some((r) => r.id === focusRow.value?.id))
    focusRow.value = undefined;
});
let counter = 0;
let navigating = false;
const tableBody = ref<HTMLElement>();
onUnmounted(() => {
  counter++;
});
type Version = {
  version: number;
  source: "initial" | "manual" | "assistant";
  created_at: string | null;
};
const versions = ref<Version[]>([]),
  selected = ref(0);
const historyMode = computed(
  () => selected.value !== versions.value[0]?.version,
);
watchEffect(() => {
  const r = opened.value ? target.value : focusRow.value;
  emit(
    "context",
    data.value && !loading.value
      ? {
          kind: kind.value,
          month: month.value,
          version: selected.value,
          row_id: r?.id ?? null,
          target: r?.code ?? r?.work_date,
          form: !opened.value
            ? "closed"
            : removing.value
              ? "delete"
              : target.value
                ? "edit"
                : "create",
          dirty: dirty.value,
          historical: historyMode.value,
        }
      : null,
  );
});
function beforeLeave(event: BeforeUnloadEvent) {
  if (dirty.value) {
    event.preventDefault();
    event.returnValue = true;
  }
}
window.addEventListener("beforeunload", beforeLeave);
onUnmounted(() => window.removeEventListener("beforeunload", beforeLeave));
watch(
  () => props.refreshTick,
  () => {
    if (month.value !== props.refreshMonth) return;
    if (opened.value || historyMode.value) {
      message.value = "当月数据已变更，请核对当前版本";
      return;
    }
    load();
  },
);
const sources = {
  initial: "初始",
  manual: "手动维护",
  assistant: "AI 草稿确认",
};
async function load(requested?: number) {
  const n = ++counter;
  error.value = "";
  focusRow.value = undefined;
  data.value = undefined;
  loading.value = true;
  try {
    if (!/^\d{4}-\d{2}$/.test(month.value)) throw new Error("请选择月份");
    const path = "/input-versions/" + month.value;
    const list = await api<Version[]>(path);
    if (n !== counter) return;
    const version = requested ?? list[0]!.version;
    const value = await api<Snapshot>(path + "/" + version);
    if (n === counter) {
      versions.value = list;
      selected.value = version;
      data.value = value;
    }
  } catch (e) {
    if (n === counter) error.value = (e as Error).message;
  } finally {
    if (n === counter) loading.value = false;
  }
}
watch(
  month,
  () => {
    productsOnly.value = false;
    query.value = "";
    message.value = "";
    if (!navigating) load();
  },
  { immediate: true, flush: "sync" },
);
async function navigate(
  action: InputAction,
  tid: string,
  valid: () => boolean,
): Promise<PageResult> {
  const args = action.args;
  const changed: PageResult = { outcome: "changed", count: 0 };
  if (opened.value || saving.value) return { outcome: "busy", count: 0 };
  const spec = props.pages[args.kind];
  if (
    !spec ||
    !spec.actions.includes("view") ||
    (args.edit &&
      (!args.target || !spec.actions.includes("edit") || !args.base_version)) ||
    (args.target && !spec.actions.includes("select")) ||
    (args.keyword && !spec.actions.includes("filter"))
  )
    return { outcome: "failed", count: 0 };
  const keep =
    month.value === args.month && historyMode.value && data.value
      ? selected.value
      : undefined;
  navigating = true;
  month.value = args.month;
  navigating = false;
  kind.value = args.kind;
  grid.value = false;
  productsOnly.value = !!args.products_only;
  query.value = args.keyword ?? "";
  message.value = "";
  const n = counter + 1;
  const stillHere = () =>
    valid() &&
    n === counter &&
    month.value === args.month &&
    kind.value === args.kind &&
    query.value === (args.keyword ?? "") &&
    !opened.value;
  await load(keep);
  if (!stillHere()) return changed;
  if (!data.value) return { outcome: "failed", count: 0 };
  const count = rows.value.length;
  if (args.target) {
    const matches = rows.value.filter(
      (r) => (r.code ?? r.work_date) === args.target,
    );
    if (matches.length !== 1) {
      message.value = matches.length
        ? "存在多条匹配记录"
        : "未找到 " + args.target;
      return { outcome: matches.length ? "ambiguous" : "missing", count };
    }
    focusRow.value = matches[0];
    offset.value =
      Math.floor(rows.value.indexOf(matches[0]!) / pageSize) * pageSize;
  }
  await nextTick();
  if (!stillHere() || !tableBody.value) return changed;
  const location = args.target
    ? tableBody.value.querySelector(".selectedRow")
    : tableBody.value.closest(".card");
  if (!location) return changed;
  location.scrollIntoView({ block: "center", inline: "nearest" });
  if (args.edit) {
    if (!props.writable) return changed;
    const row = focusRow.value;
    if (
      !row ||
      row.revision !== args.revision ||
      historyMode.value ||
      selected.value !== args.base_version
    )
      return changed;
    edit(row);
    origin.value = {
      tid,
      id: action.id,
      version: args.base_version,
      draftField: args.draft_field,
    };
    if (args.quantity != null) amount.value = args.quantity;
    if (args.daily_capacity != null) amount.value = args.daily_capacity;
    if (args.products) products.value = args.products.join(", ");
    if (args.priority) priority.value = args.priority;
    if (args.is_working != null) working.value = args.is_working;
    await nextTick();
    if (!dialog.value?.open) return changed;
  }
  message.value = args.target
    ? "助手已定位 " + args.target
    : "助手已打开" + spec.title + " · " + count + " 条";
  return { outcome: "ok", count };
}
const grid = ref(true);
const firstWeekday = computed(
  () => (new Date(month.value + "-01T12:00").getDay() + 6) % 7,
);
const dates = computed(() =>
  Array.from({ length: days.value }, (_, i) => {
    const date = month.value + "-" + String(i + 1).padStart(2, "0");
    return {
      date,
      row: data.value?.calendar.find((r) => r.work_date === date),
    };
  }),
);
function pickDate(date: string, row?: Row) {
  if (row) choose(row);
  else if (props.writable && !historyMode.value) {
    edit();
    day.value = date;
    initial.value = formValues.value;
  }
}
watch(
  () => props.view,
  (v) => {
    if (kind.value === v) return;
    kind.value = v;
    query.value = "";
    message.value = "";
    focusRow.value = undefined;
    productsOnly.value = false;
    grid.value = true;
  },
);
function priorityText(code?: string) {
  const v = data.value?.priority.find((p) => p.code === code)?.priority;
  return v ? levels[v] : "未配置";
}
defineExpose({
  saving,
  closeEditor,
  navigate,
  reviewId: computed(() => review.value?.id),
});
function edit(row?: Row, del = false) {
  if (!props.writable || historyMode.value) return;
  origin.value = undefined;
  review.value = undefined;
  target.value = row;
  removing.value = del;
  issue.value = "";
  message.value = "";
  code.value = row?.code ?? "";
  amount.value = row?.quantity ?? row?.daily_capacity ?? "";
  products.value = row?.products?.join(", ") ?? "";
  priority.value = row?.priority ?? "medium";
  working.value = row?.is_working ?? true;
  day.value =
    row?.work_date ??
    Array.from(
      { length: days.value },
      (_, i) => month.value + "-" + String(i + 1).padStart(2, "0"),
    ).find((d) => !data.value?.calendar.some((r) => r.work_date === d)) ??
    "";
  focusRow.value = row;
  initial.value = formValues.value;
  opened.value = true;
  dialog.value?.show();
}
const editable = computed(() => {
  return calendar.value
    ? { work_date: day.value, is_working: working.value }
    : line.value
      ? {
          code: code.value,
          daily_capacity: amount.value,
          products: products.value
            .trim()
            .toUpperCase()
            .split(/[,，、\s]+/),
        }
      : kind.value === "priority"
        ? { code: code.value, priority: priority.value }
        : { code: code.value, quantity: amount.value };
});
function displayValue(value: unknown) {
  if (Array.isArray(value)) return value.join("、");
  if (typeof value === "boolean") return value ? "开工" : "休息";
  if (value === "high" || value === "medium" || value === "low")
    return levels[value];
  return String(value ?? "");
}
const changes = computed(() => {
  const before = target.value;
  if (!before || !origin.value) return [];
  const fields: Record<string, unknown> = editable.value;
  const spec = props.pages[kind.value];
  return spec.editable
    .map((key) => ({
      label: spec.fields[key],
      before: displayValue(before[key as keyof Row]),
      after: displayValue(fields[key]),
    }))
    .filter((x) => x.before !== x.after);
});
async function submit() {
  if (saving.value || review.value || (origin.value && !changes.value.length))
    return;
  const item = target.value;
  const url = item
    ? base.value +
      "/" +
      kind.value +
      "/" +
      item.id +
      "?revision=" +
      item.revision
    : base.value;
  saving.value = true;
  issue.value = "";
  try {
    const fields = editable.value;
    const form = origin.value;
    if (form) {
      const draft = await api<Draft>(
        "/turns/" + form.tid + "/page-actions/" + form.id + "/draft",
        "POST",
        { kind: kind.value, ...fields },
      );
      review.value = draft;
      emit("formDraft", form.tid, draft);
      return;
    }
    await api(
      url,
      removing.value ? "DELETE" : item ? "PUT" : "POST",
      removing.value ? undefined : { kind: kind.value, ...fields },
    );
    closeEditor();
    message.value = removing.value ? "记录已删除" : "已保存到当前月份";
    productsOnly.value = false;
    query.value = "";
    await load();
  } catch (e) {
    issue.value = (e as Error).message;
  } finally {
    saving.value = false;
  }
}
</script>
<template>
  <div class="inputs">
    <main :inert="opened">
      <div class="bar data-title">
        <h1>{{ pages[kind].title }}</h1>
        <span v-if="data" class="badge">{{
          historyMode ? "历史只读" : writable ? "当前生效" : "只读"
        }}</span>
        <label class="month-field"
          >计划月份
          <input
            type="month"
            v-model="month"
            aria-label="月份"
            min="0001-01"
            max="9999-12"
          />
        </label>
        <div v-if="data" class="versions">
          <label
            >月度版本
            <select
              :value="selected"
              @change="
                message = '';
                load(Number(($event.target as HTMLSelectElement).value));
              "
            >
              <option
                v-for="(v, i) in versions"
                :key="v.version"
                :value="v.version"
              >
                v{{ v.version }} · {{ sources[v.source] }}
                {{ i === 0 ? "（当前）" : "" }}
                {{
                  v.created_at ? new Date(v.created_at).toLocaleString() : ""
                }}
              </option>
            </select>
          </label>
          <button v-if="historyMode" @click="load()">
            历史只读 · 返回当前版本
          </button>
        </div>
      </div>
      <div class="stats" v-if="data">
        <section>
          <Icon name="package" /><small>月需求 · 件</small
          ><b>{{ data.demand.length ? demand.toLocaleString() : "—" }}</b>
        </section>
        <section>
          <Icon name="factory" /><small>日产能 · 件</small
          ><b>{{ data.capacity.length ? capacity.toLocaleString() : "—" }}</b>
        </section>
        <section>
          <Icon name="calendar-days" /><small>开工天数</small
          ><b
            >{{ workdays }} <span>/ {{ days }} 天</span></b
          >
        </section>
        <section>
          <Icon name="gauge" /><small>月产能上限 · 件</small
          ><b>{{
            data.calendar.length === days && data.capacity.length
              ? (workdays * capacity).toLocaleString()
              : "—"
          }}</b>
        </section>
      </div>
      <p v-if="data && data.calendar.length < days">
        还有
        {{ days - data.calendar.length }} 天未配置，补全日历后显示月产能上限。
      </p>
      <p
        class="warning"
        v-if="
          data &&
          data.calendar.length === days &&
          data.capacity.length &&
          demand > workdays * capacity
        "
      >
        本月需求超过理论产能
        {{ (demand - workdays * capacity).toLocaleString() }} 件
      </p>
      <section class="card">
        <div class="bar">
          <input
            type="search"
            @input="productsOnly = false"
            v-model="query"
            :placeholder="
              calendar
                ? '搜索日期、开工或休息'
                : line
                  ? '搜索产线或产品'
                  : '搜索产品编号'
            "
            aria-label="搜索基础数据"
          />
          <button
            @click="
              query = '';
              productsOnly = false;
            "
          >
            重置
          </button>
          <button
            v-if="calendar"
            @click="
              grid = !grid;
              query = '';
            "
          >
            {{ grid && !query ? "列表视图" : "月历视图" }}
          </button>
          <small v-if="productsOnly">支持产品</small>
          <button
            :disabled="loading"
            @click="
              message = '';
              load();
            "
          >
            刷新
          </button>
          <button
            class="primary"
            :disabled="!writable || !data || saving || historyMode"
            @click="edit()"
          >
            ＋ 新增
          </button>
        </div>
        <p v-if="error" role="alert" class="err">{{ error }}</p>
        <p v-else-if="loading">正在读取…</p>
        <template v-else>
          <div class="calendar-grid" v-if="calendar && grid && !query">
            <b v-for="w in '一二三四五六日'" :key="w">周{{ w }}</b>
            <div v-for="n in firstWeekday" :key="n" />
            <button
              v-for="({ date, row }, i) in dates"
              :key="date"
              :class="{
                off: !row?.is_working,
                selectedRow: row && focusRow?.id === row.id,
              }"
              :disabled="!row && (!writable || historyMode)"
              @click="pickDate(date, row)"
              @dblclick="row && !historyMode && edit(row)"
            >
              {{ i + 1
              }}<span :class="{ pill: row?.is_working }">{{
                row ? (row.is_working ? "开工" : "休息") : "未配置"
              }}</span>
            </button>
          </div>
          <div v-if="calendar && grid && !query && focusRow" class="bar">
            {{ focusRow.work_date
            }}<button
              :disabled="historyMode || !writable"
              @click="edit(focusRow)"
            >
              编辑</button
            ><button
              class="danger"
              :disabled="historyMode || !writable"
              @click="edit(focusRow, true)"
            >
              删除
            </button>
          </div>
          <div class="scroll" v-show="!calendar || !grid || query">
            <table>
              <thead>
                <tr>
                  <th>序号</th>
                  <th>{{ caption }}</th>
                  <th>
                    {{
                      calendar
                        ? "工作状态"
                        : line
                          ? "日产能（件）"
                          : kind === "priority"
                            ? "优先级"
                            : "需求数量（件）"
                    }}
                  </th>
                  <th v-if="line">支持产品</th>
                  <th v-if="kind === 'demand'">产品优先级</th>
                  <th>更新时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody ref="tableBody">
                <tr
                  v-for="(r, idx) in visibleRows"
                  :key="r.id"
                  :class="{ selectedRow: focusRow?.id === r.id }"
                  @click="choose(r)"
                >
                  <td>{{ offset + idx + 1 }}</td>
                  <td>
                    <button
                      class="pick"
                      :aria-pressed="focusRow?.id === r.id"
                      :aria-label="'选择 ' + (r.code ?? r.work_date)"
                      @click.stop="choose(r)"
                    >
                      {{ r.code ?? r.work_date }}
                    </button>
                  </td>
                  <td>
                    <span v-if="calendar" :class="{ pill: r.is_working }">{{
                      r.is_working ? "开工" : "休息"
                    }}</span><span
                      class="badge"
                      :data-level="levels[r.priority!]"
                      v-else-if="r.priority"
                      >{{ levels[r.priority] }}</span
                    ><template v-else>{{
                      (r.quantity ?? r.daily_capacity)?.toLocaleString()
                    }}</template>
                  </td>
                  <td v-if="line" class="codes">
                    {{ r.products?.join("、") }}
                  </td>
                  <td v-if="kind === 'demand'">
                    <span class="badge" :data-level="priorityText(r.code)">{{
                      priorityText(r.code)
                    }}</span>
                  </td>
                  <td class="muted">
                    {{
                      new Date(r.updated_at).toLocaleString("zh-CN", {
                        hour12: false,
                      })
                    }}
                  </td>
                  <td>
                    <button
                      :disabled="!writable || historyMode"
                      @click.stop="edit(r)"
                    >
                      编辑</button
                    ><button
                      class="danger"
                      :disabled="!writable || historyMode"
                      @click.stop="edit(r, true)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-if="!rows.length">
            {{ query ? "没有匹配的记录" : "本月暂无记录，点击新增开始维护。" }}
          </p>
          <footer>
            共 {{ rows.length }} 条 ·
            {{
              focusRow
                ? "已选 " + (focusRow.code ?? focusRow.work_date)
                : "点击行，向助手提问"
            }}
            <span role="status">{{ message }}</span>
            <div v-if="rows.length > pageSize && (!calendar || !grid || query)">
              <button :disabled="offset === 0" @click="offset -= pageSize">
                上一页
              </button>
              {{ offset / pageSize + 1 }} /
              {{ Math.ceil(rows.length / pageSize) }}
              <button
                :disabled="offset + pageSize >= rows.length"
                @click="offset += pageSize"
              >
                下一页
              </button>
            </div>
          </footer>
        </template>
      </section>
    </main>
    <div v-if="opened" class="veil"></div>
    <dialog
      @close="!dialog?.open && closeEditor()"
      @keydown.esc.prevent="!saving && closeEditor()"
      ref="dialog"
      @cancel="saving && $event.preventDefault()"
      aria-labelledby="edit-title"
    >
      <template v-if="review">
        <h2 id="edit-title">确认本次修改</h2>
        <p>核对下方最终值，确认后才会写入业务数据。</p>
        <DraftCard :draft="review" @changed="finishForm" />
        <button type="button" @click="closeEditor()">
          关闭窗口，返回会话查看草稿
        </button>
      </template>
      <form v-else @submit.prevent="submit" :inert="saving">
        <small>{{ month }}　/　{{ pages[kind].title }}</small>
        <h2 id="edit-title">
          {{
            origin
              ? "AI 辅助编辑"
              : removing
                ? "删除记录"
                : target
                  ? "编辑记录"
                  : "新增记录"
          }}
        </h2>
        <p v-if="removing">
          确定删除 {{ target?.code ?? target?.work_date }} 的{{
            pages[kind].title
          }}记录？此操作无法撤销。
        </p>
        <template v-else>
          <template v-if="calendar">
            <label
              >日期<input
                required
                type="date"
                :readonly="!!origin"
                :min="month + '-01'"
                :max="month + '-' + days"
                v-model="day"
            /></label>
            <label
              >工作状态<select v-model="working">
                <option :value="true">开工</option>
                <option :value="false">休息</option>
              </select></label
            >
          </template>
          <template v-else>
            <label
              >{{ caption
              }}<input
                required
                v-model.trim="code"
                :readonly="!!origin"
                maxlength="32"
                pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,31}"
                placeholder="字母或数字开头，可含 - 和 _"
            /></label>
            <label v-if="kind === 'priority'"
              >优先级<select v-model="priority">
                <option v-for="(label, key) in levels" :key="key" :value="key">
                  {{ label }}
                </option>
              </select></label
            >
            <label v-else
              >{{ line ? "日产能" : "需求数量" }}（件）<input
                type="number"
                min="0"
                max="2147483647"
                step="1"
                required
                v-model.number="amount"
            /></label>
            <label v-if="line"
              >支持产品<input
                v-model="products"
                :readonly="origin?.draftField === 'daily_capacity'"
                required
                placeholder="用逗号分隔，例如 A, B"
            /></label> </template
        ></template>
        <section v-if="origin" class="changeBox" aria-live="polite">
          <b>修改预览 · v{{ origin.version }}</b
          >　尚未保存
          <div v-for="change in changes" :key="change.label">
            {{ change.label }}　<del>{{ change.before }}</del> →
            <strong>{{ change.after || "未填写" }}</strong>
          </div>
          <div v-if="!changes.length">请先调整需要修改的字段。</div>
          <small>可继续调整。核对后还需确认才会保存。</small>
        </section>
        <p v-if="issue" role="alert" class="err">{{ issue }}</p>
        <div class="actions">
          <button type="button" :disabled="saving" @click="closeEditor()">
            取消</button
          ><button
            :disabled="saving || (!!origin && !changes.length)"
            :class="removing ? 'remove' : 'primary'"
          >
            {{
              saving
                ? "处理中…"
                : origin
                  ? "核对修改"
                  : removing
                    ? "确认删除"
                    : "保存"
            }}
          </button>
        </div>
      </form>
    </dialog>
  </div>
</template>
<style scoped>
.changeBox {
  padding: 12px 14px;
  background: #effaf6;
  color: #225f55;
  font-size: 14px;
  overflow-wrap: anywhere;
  line-height: 1.9;
}
.changeBox del {
  color: #60747c;
}
.changeBox strong {
  color: #006851;
}
dialog input:read-only {
  background: #f4f7f8;
  cursor: default;
}
dialog h2 {
  margin: 6px 0 12px;
}
dialog form label {
  margin: 12px 0;
}
.inputs {
  position: relative;
  flex: 1;
  min-width: 0;
  height: 100dvh;
  overflow: auto;
  container-type: inline-size;
}
header {
  position: sticky;
  top: 0;
  z-index: 1;
}
header .brand {
  margin-right: auto;
}
.toggle {
  color: #a3f5df;
  border: 1px solid #54817f;
  padding: 5px 10px;
}
tr:has(.pick) {
  cursor: pointer;
}
.selectedRow,
.selectedRow:hover {
  background: #e2f6f0;
  box-shadow: inset 3px 0 #078471;
}
.pick {
  font-weight: 700;
  text-align: left;
}
.veil,
dialog[open] {
  position: fixed;
  inset: 0;
  z-index: 2;
}
.veil {
  background: #102e4255;
}
dialog[open] {
  margin: auto;
  width: min(420px, 92vw);
  max-height: calc(100dvh - 90px);
  overflow: auto;
}
@container (max-width:540px) {
  header .brand {
    font-size: 15px;
  }
  header a,
  .toggle {
    font-size: 13px;
  }
  .bar {
    flex-wrap: wrap;
  }
}
@container (max-width:920px) {
  td:nth-last-child(2),
  th:nth-last-child(2) {
    display: none;
  }
  td,
  th {
    padding: 10px;
  }
}

.versions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin: 12px 0;
}
.versions select {
  max-width: 70vw;
  font-size: 13px;
}
.bar input[type="month"] {
  width: 204px;
  flex: none;
}
@container (max-width: 700px) {
  td:nth-last-child(2),
  th:nth-last-child(2) {
    display: none;
  }
  .scroll td,
  .scroll th {
    padding: 10px 6px;
    font-size: 13px;
  }
  .scroll button {
    padding: 6px 4px;
  }
  .scroll .codes {
    max-width: 68px;
  }
  .scroll td:first-child {
    white-space: normal;
    overflow-wrap: anywhere;
    max-width: 96px;
  }
}
.inputs {
  background: #f4f7f8;
  min-height: 100dvh;
}
header {
  background: #122e40;
  color: white;
}
header div,
main {
  width: min(1100px, 94%);
  margin: auto;
}
header div,
.bar,
footer,
.actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
header div {
  height: 68px;
}
a {
  color: white;
  text-decoration: none;
}
main {
  padding: 34px 0;
}
h1 {
  margin: 4px 0 18px;
  font-size: 29px;
}
.stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 14px;
}
section {
  background: white;
  border: 1px solid #e0e7eb;
  border-radius: 14px;
  overflow: hidden;
}
.stats section {
  padding: 18px 22px;
}
.stats b {
  display: block;
  font-size: 28px;
  overflow-wrap: anywhere;
}
.stats span {
  color: #6a7b87;
  font-size: 15px;
}
nav {
  margin: 22px 0 12px;
  display: flex;
  gap: 10px;
}
nav button[aria-pressed="true"] {
  color: #076a5b;
  font-weight: 700;
  background: #d7eee8;
}
.card .bar,
footer,
.card p {
  padding: 17px 22px;
}
.bar input[type="search"] {
  width: min(280px, 45%);
  margin-right: auto;
}
.scroll {
  overflow: auto;
}
table {
  border-collapse: collapse;
  width: 100%;
  text-align: left;
  font-size: 14px;
  white-space: nowrap;
}
th,
td {
  padding: 12px 22px;
  border-bottom: 1px solid #edf1f2;
}
th {
  background: #f7f9fa;
  color: #506678;
  font-weight: 500;
}
tr:hover {
  background: #f8fcfa;
}
td:last-child,
th:last-child {
  text-align: right;
}
.codes {
  max-width: 320px;
  white-space: normal;
  overflow-wrap: anywhere;
}
.pill {
  border-radius: 6px;
  background: #def5ec;
  padding: 3px 10px;
  color: #096750;
}
footer {
  font-size: 13px;
  color: #59717c;
}
footer span,
td button {
  color: #09705f;
}
.danger {
  color: #ba4439;
}
dialog {
  border: none;
  border-radius: 16px;
  padding: 28px;
  color: inherit;
  max-width: 94%;
}
dialog::backdrop {
  background: #15314366;
}
form {
  max-width: 100%;
}
form select {
  display: block;
  width: 100%;
  max-width: none;
  margin-top: 8px;
}
.actions {
  justify-content: flex-end;
  margin-top: 24px;
}
.actions button {
  width: auto;
  padding: 10px 20px;
}
.remove {
  background: #b34637;
  color: white;
}
@container (max-width: 700px) {
  .stats {
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .stats section {
    padding: 12px;
  }
  .stats b {
    font-size: 22px;
  }
  nav {
    gap: 0;
    justify-content: space-between;
  }
  nav button {
    font-size: 14px;
    padding: 7px 4px;
  }
  .bar input[type="month"] {
    max-width: 46%;
  }
  .card .bar,
  .card .primary {
    padding: 10px;
  }
  td,
  th {
    padding: 10px;
  }
  .bar {
    font-size: 14px;
  }
}
</style>
