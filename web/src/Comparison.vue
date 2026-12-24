<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { strategies, gaps, pct, type Task } from "./planning";
const props = defineProps<{ task: Task; disabled: boolean }>();
defineEmits<{ choose: [id: string]; review: [] }>();
const options = computed(() =>
  props.task.state.candidate_ids
    .map((id, i) => ({
      id,
      name: "方案 " + String.fromCharCode(65 + i),
      c: props.task.candidates[id],
    }))
    .filter((o) => o.c),
);
const selected = computed(() => props.task.state.selected_candidate_id);
const preview = ref("");
watch(
  () => props.task,
  () => {
    preview.value = selected.value ?? options.value[0]?.id ?? "";
  },
  { immediate: true },
);
const showing = computed(
  () => options.value.find((o) => o.id === preview.value) ?? options.value[0],
);
const max = computed(() =>
  Math.max(
    1,
    ...options.value.flatMap((o) => Object.values(o.c.metrics.daily)),
  ),
);
const can = (a: string) => props.task.allowed_actions.includes(a);
</script>
<template>
  <div v-if="showing" class="compare">
    <div class="titleline">
      <h2>
        方案对比 <small>{{ options.length }} 套候选 · 相同排产明细已合并</small>
      </h2>
    </div>
    <div class="cards">
      <section
        v-for="{ id, c, name } in options"
        :key="id"
        class="box proposal"
        :class="{ picked: id === selected }"
      >
        <div class="titleline">
          <b>{{ name }}</b><em v-if="id === selected">{{
            task.state.plan_id ? "已确认" : "✓ 已选中"
          }}</em>
        </div>
        <small>{{ c.strategies.map((s) => strategies[s]).join(" / ") }}</small>
        <div class="amount">
          <strong>{{ c.metrics.produced }}</strong> /
          {{ c.metrics.produced + c.metrics.shortage }} 件
          <b :class="{ short: c.metrics.shortage }">{{ gaps(c) }}</b>
        </div>
        <div class="figures">
          <div>
            满足率<b>{{ pct(c.metrics.fulfillment_pct) }}</b>
          </div>
          <div>
            利用率<b>{{ pct(c.metrics.utilization_pct) }}</b>
          </div>
          <div title="最高日产量减去最低日产量">
            日产极差<b>{{ c.metrics.spread }} 件</b>
          </div>
        </div>
        <div class="tools">
          <button :aria-pressed="id === showing.id" @click="preview = id">
            查看明细
          </button>
          <button
            v-if="can('select')"
            class="primary"
            :disabled="disabled || (id === selected && can('confirm'))"
            @click="$emit('choose', id)"
          >
            {{
              id === selected
                ? can("confirm")
                  ? "已选中"
                  : "重新核对"
                : "选择" + name
            }}
          </button>
        </div>
      </section>
    </div>
    <div class="warn" v-if="selected && can('select') && !can('confirm')">
      {{
        task.state.simulation
          ? "试算任务仅供比较。"
          : "确认凭证已失效或当前正式计划变化，请重新核对后再确认。"
      }}
    </div>
    <div v-if="selected && can('confirm')" class="box approval">
      <div>
        <b>待确认 · {{ options.find((o) => o.id === selected)?.name }}</b
        ><br />{{ gaps(task.candidates[selected]) }}
        {{ task.state.expected_plan_id ? " · 将替换现行计划" : "" }}
      </div>
      <button class="primary" :disabled="disabled" @click="$emit('review')">
        确认方案
      </button>
    </div>
    <div class="box">
      <div class="titleline">
        <h3>产品交付对比</h3>
        <small>排产量 / 需求量（件）</small>
      </div>
      <div class="scrolltable">
        <table>
          <thead>
            <tr>
              <th>产品</th>
              <th v-for="o in options" :key="o.id">{{ o.name }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(_, product) in showing.c.metrics.quantities"
              :key="product"
            >
              <th>{{ product }}</th>
              <td
                v-for="{ id, c } in options"
                :key="id"
                :class="{ short: c.metrics.gaps[product] }"
              >
                {{ c.metrics.quantities[product] }} /
                {{ c.metrics.quantities[product] + c.metrics.gaps[product] }}
                <b v-if="c.metrics.gaps[product]"
                  >缺 {{ c.metrics.gaps[product] }}</b
                >
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="box">
      <div class="titleline">
        <h3>{{ showing.name }} · 每日产量</h3>
        <div class="tools">
          <button
            v-for="o in options"
            :key="o.id"
            :aria-pressed="o.id === showing.id"
            @click="preview = o.id"
          >
            {{ o.name }}
          </button>
        </div>
      </div>
      <small>仅显示开工日 · 单位为件 · 切换明细不会更改选中方案</small>
      <div class="bars">
        <div
          v-for="(quantity, day) in showing.c.metrics.daily"
          :key="day"
          :title="day + ' · ' + quantity + ' 件'"
        >
          <b>{{ quantity }}</b><span
            :style="{ height: (quantity / max) * 88 + 'px' }"
          ></span
          >{{ day.slice(5) }}
        </div>
      </div>
      <p
        class="short"
        v-for="reason in showing.c.metrics.reasons"
        :key="reason"
      >
        {{ reason }}
      </p>
      <details>
        <summary>逐日产线明细 · {{ showing.c.rows.length }} 条</summary>
        <div class="scrolltable">
          <table>
            <thead>
              <tr>
                <th>日期</th>
                <th>产线</th>
                <th>产品</th>
                <th>数量（件）</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in showing.c.rows" :key="JSON.stringify(row)">
                <td>{{ row.day }}</td>
                <td>{{ row.line }}</td>
                <td>{{ row.product }}</td>
                <td>{{ row.quantity }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </div>
  </div>
</template>
