<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  open: boolean
  title: string
  message: string
  confirmLabel: string
  confirmationPhrase?: string
  busy?: boolean
}>()

const emit = defineEmits<{
  (event: 'cancel'): void
  (event: 'confirm'): void
}>()

const confirmation = ref('')
const canConfirm = computed(() => {
  if (!props.confirmationPhrase) return true
  return confirmation.value.trim() === props.confirmationPhrase
})

watch(() => props.open, (open) => {
  if (open) confirmation.value = ''
})
</script>

<template>
  <div v-if="open" class="overlay" @click.self="emit('cancel')">
    <div class="dialog" role="dialog" aria-modal="true" :aria-label="title">
      <h2>{{ title }}</h2>
      <p>{{ message }}</p>

      <label v-if="confirmationPhrase">
        请输入“{{ confirmationPhrase }}”确认
        <input v-model="confirmation" autocomplete="off" />
      </label>

      <div class="actions">
        <button class="ghost" type="button" :disabled="busy" @click="emit('cancel')">取消</button>
        <button class="danger" type="button" :disabled="busy || !canConfirm" @click="emit('confirm')">
          {{ busy ? '处理中...' : confirmLabel }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(15, 23, 42, 0.52);
}

.dialog {
  width: min(440px, 100%);
  padding: 22px;
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 24px 60px rgba(15, 23, 42, 0.28);
}

h2 {
  margin: 0;
  font-size: 20px;
}

p {
  margin: 12px 0 16px;
  color: #475569;
  line-height: 1.6;
}

label {
  display: grid;
  gap: 8px;
  color: #334155;
  font-size: 13px;
}

label input {
  width: 100%;
}

.actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 20px;
}

button.ghost {
  color: #0f172a;
  background: #f1f5f9;
  border: 1px solid #cbd5e1;
}

button.danger {
  background: #dc2626;
}

button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
</style>
