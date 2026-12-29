<script setup lang="ts">
import { computed } from "vue";
import type { Job } from "./planning";
import { jobNotice } from "./workerHealth";
const props = defineProps<{ jobs: Job[]; report?: boolean }>();
const message = computed(() => jobNotice(props.jobs, props.report));
</script>
<template>
  <p v-if="message" role="status" class="job-notice">{{ message }}</p>
</template>
<style scoped>
.job-notice {
  padding: 10px 14px;
  border-left: 3px solid #cc8219;
  background: #fff6e4;
  color: #804800;
  line-height: 1.55;
}
</style>
