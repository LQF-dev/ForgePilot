<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch, nextTick } from "vue";
const props = defineProps<{ open: boolean; large: boolean }>();
const emit = defineEmits<{ show: [] }>();
const orb = ref<HTMLButtonElement>(),
  box = ref<HTMLElement>();
let dragged = false;
function move(el: HTMLElement, x: number, y: number) {
  const left = Math.max(0, Math.min(innerWidth - el.offsetWidth, x));
  const top = Math.max(0, Math.min(innerHeight - el.offsetHeight, y));
  Object.assign(el.style, {
    left: left + "px",
    top: top + "px",
    bottom: "auto",
    right: "auto",
  });
}
function fit() {
  for (const el of [orb.value, box.value])
    if (el?.offsetWidth && el.style.left && (el === orb.value || !props.large))
      move(el, parseFloat(el.style.left), parseFloat(el.style.top));
}
watch(
  () => [props.open, props.large],
  () => nextTick(fit),
);
const observer = new ResizeObserver(fit);
onMounted(() => {
  if (box.value) observer.observe(box.value);
  const [x, y] = (localStorage.getItem("fp.orb") || "").split(",").map(Number);
  if (Number.isFinite(y) && orb.value) move(orb.value, x, y);
  window.addEventListener("resize", fit);
});
onUnmounted(() => {
  observer.disconnect();
  window.removeEventListener("resize", fit);
});
function drag(e: PointerEvent) {
  const el = e.currentTarget as HTMLElement;
  const target = e.target as HTMLElement;
  if (
    e.button !== 0 ||
    (el === box.value &&
      (props.large ||
        !target.closest(".grip") ||
        target.closest("button,select")))
  )
    return;
  dragged = false;
  const r = el.getBoundingClientRect();
  el.setPointerCapture(e.pointerId);
  el.onpointermove = (ev) => {
    const x = ev.clientX - e.clientX,
      y = ev.clientY - e.clientY;
    if (Math.hypot(x, y) > 5) dragged = true;
    if (dragged) move(el, r.left + x, r.top + y);
  };
  el.onlostpointercapture = () => {
    el.onpointermove = null;
    if (dragged && el === orb.value) {
      move(
        el,
        el.offsetLeft < innerWidth / 2 ? 10 : innerWidth - 68,
        el.offsetTop,
      );
      localStorage.setItem("fp.orb", [el.offsetLeft, el.offsetTop].join(","));
    }
  };
}
</script>
<template>
  <button
    v-show="!open"
    ref="orb"
    class="orb"
    aria-label="AI 助手"
    title="AI 助手 · 拖动可移动"
    @pointerdown="drag"
    @click="(!dragged || !$event.detail) && emit('show')"
  >
    <img src="./robot.svg" draggable="false" alt="" />
  </button>
  <div
    ref="box"
    class="assistant workspace"
    role="region"
    aria-label="悬浮助手"
    :class="{ large }"
    v-show="open"
    @pointerdown="drag"
  >
    <slot />
  </div>
</template>
