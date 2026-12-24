<script setup lang="ts">
import sprite from "./icons.svg";
defineProps<{ name: string }>();
</script>
<template>
  <svg
    aria-hidden="true"
    width="18"
    height="18"
    fill="none"
    stroke="currentColor"
    stroke-width="1.8"
    stroke-linecap="round"
    stroke-linejoin="round"
  >
    <use :href="sprite + '#' + name" />
  </svg>
</template>
