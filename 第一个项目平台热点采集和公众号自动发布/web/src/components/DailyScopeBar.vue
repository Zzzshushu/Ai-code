<script setup lang="ts">
import { computed } from 'vue'
import type { DailyIndexItem } from '../types'
import { localDateString } from '../utils/date'

const props = defineProps<{
  modelValue: string
  dates: DailyIndexItem[]
  metric: 'material_count' | 'article_count'
  total: number
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: string): void
  (event: 'change', value: string): void
}>()

const today = localDateString()
const yesterday = localDateString(-1)
const selectedCount = computed(() => {
  const current = props.dates.find((item) => item.date === props.modelValue)
  return current ? current[props.metric] : props.total
})
const hasSelectedOption = computed(() => props.dates.some((item) => item.date === props.modelValue))

function selectDate(value: string) {
  if (!value || value === props.modelValue) return
  emit('update:modelValue', value)
  emit('change', value)
}

function onControlChange(event: Event) {
  selectDate((event.target as HTMLInputElement | HTMLSelectElement).value)
}

function dateLabel(value: string) {
  const date = new Date(`${value}T00:00:00`)
  return date.toLocaleDateString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    weekday: 'short',
  })
}
</script>

<template>
  <div class="daily-scope">
    <div class="quick-range">
      <button type="button" :class="{ active: modelValue === today }" @click="selectDate(today)">今天</button>
      <button type="button" :class="{ active: modelValue === yesterday }" @click="selectDate(yesterday)">昨天</button>
    </div>

    <input
      class="date-input"
      type="date"
      :value="modelValue"
      aria-label="选择日期"
      @change="onControlChange"
    />

    <select class="date-select" :value="modelValue" aria-label="有数据的日期" @change="onControlChange">
      <option v-if="!hasSelectedOption" :value="modelValue">{{ modelValue }} · 当前显示</option>
      <option v-for="item in dates" :key="item.date" :value="item.date">
        {{ item.date }} {{ dateLabel(item.date) }} · {{ item[metric] }} 条
      </option>
    </select>

    <span class="scope-count">{{ modelValue }} · {{ selectedCount }} 条</span>
  </div>
</template>

<style scoped>
.daily-scope {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.quick-range {
  display: flex;
  gap: 6px;
}

.quick-range button {
  background: #e2e8f0;
  color: #334155;
  padding: 7px 12px;
}

.quick-range button.active {
  background: #2563eb;
  color: #fff;
}

.date-input,
.date-select {
  min-height: 36px;
  background: #fff;
}

.date-select {
  min-width: 260px;
}

.scope-count {
  margin-left: auto;
  color: #64748b;
  font-size: 13px;
  white-space: nowrap;
}
</style>
