<script setup lang="ts">
defineProps<{
  message?: string
}>()
</script>

<template>
  <div v-if="message" class="error-banner" role="alert">
    {{ message }}
  </div>
</template>

<style scoped>
.error-banner {
  margin-bottom: 14px;
  padding: 11px 13px;
  color: #991b1b;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 6px;
  line-height: 1.5;
}
</style>
