<script setup lang="ts">
import type { ApprovalViewModel, MessageViewModel } from '@/domain/view-models'
import ExecutionPlan from './ExecutionPlan.vue'
import ApprovalCard from '@/features/approvals/ApprovalCard.vue'
import { ref, watch, nextTick } from 'vue'

const props = defineProps<{
  messages: readonly MessageViewModel[]
  approval?: ApprovalViewModel | null
  planSteps?: readonly { id: string; label: string; status: string }[]
  fileHint?: { name: string; additions: number; deletions: number } | null
}>()
defineEmits<{ detail: []; allow: [] }>()
const host = ref<HTMLElement | null>(null)
watch(() => props.messages.length, async () => {
  await nextTick()
  if (host.value) host.value.scrollTop = host.value.scrollHeight
})

function roleMark(name?: string) {
  if (!name) return 'A'
  const trimmed = name.trim()
  return trimmed.slice(0, 1).toUpperCase()
}
</script>

<template>
  <div ref="host" class="af-messages" data-region="conversation" role="log" aria-label="任务对话">
    <template v-for="message in messages" :key="message.id">
      <article class="af-message" :data-kind="message.kind">
        <div v-if="message.kind === 'agent' || message.kind === 'coordinator'" class="af-message-role" aria-hidden="true">
          {{ roleMark(message.name) }}
        </div>
        <div class="af-message-body">
          <header v-if="message.name">{{ message.name }}</header>
          <p>{{ message.body }}</p>
          <div
            v-if="message.kind === 'agent' && fileHint"
            class="af-file-hint"
          >
            <span>{{ fileHint.name }}</span>
            <em>+{{ fileHint.additions }} -{{ fileHint.deletions }}</em>
          </div>
        </div>
      </article>
      <ExecutionPlan
        v-if="message.kind === 'coordinator' && planSteps?.length"
        :steps="planSteps"
      />
    </template>
    <ApprovalCard v-if="approval" :approval="approval" @detail="$emit('detail')" @allow="$emit('allow')" />
  </div>
</template>

<style scoped>
.af-messages {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 14px 24px;
  overflow: auto;
  min-height: 0;
  min-width: 0;
  height: 100%;
}
.af-message {
  max-width: 520px;
  display: flex;
  gap: 10px;
  align-items: flex-start;
}
.af-message-body {
  min-width: 0;
  flex: 1;
}
.af-message[data-kind='user'] {
  align-self: flex-end;
  max-width: 420px;
}
.af-message[data-kind='user'] .af-message-body {
  padding: 10px 14px;
  border-radius: var(--af-radius-panel);
  background: var(--af-selected);
}
.af-message[data-kind='handoff'] {
  align-self: center;
  max-width: 100%;
  justify-content: center;
}
.af-message[data-kind='handoff'] .af-message-body {
  padding: 8px 12px;
  border: 1px dashed var(--af-border);
  border-radius: var(--af-radius);
  color: var(--af-text-secondary);
  font-size: var(--af-font-caption-size);
  line-height: var(--af-font-caption-line);
  text-align: center;
  background: transparent;
}
.af-message[data-kind='agent'] .af-message-body {
  padding: 10px 14px;
  border-radius: var(--af-radius-panel);
  border: 1px solid color-mix(in srgb, var(--af-accent) 45%, var(--af-border));
  background: color-mix(in srgb, var(--af-selected) 55%, var(--af-surface));
  color: var(--af-text);
}
.af-message[data-kind='coordinator'] .af-message-body {
  padding: 2px 0 0;
}
.af-message-role {
  width: 28px;
  height: 28px;
  border-radius: 999px;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  margin-top: 2px;
  font-size: 12px;
  font-weight: 650;
  color: var(--af-accent-ink);
  background: var(--af-selected);
}
.af-message[data-kind='user'] .af-message-role,
.af-message[data-kind='handoff'] .af-message-role {
  display: none;
}
.af-message header {
  margin-bottom: 4px;
  font-size: var(--af-font-caption-size);
  line-height: var(--af-font-caption-line);
  font-weight: 600;
  color: var(--af-accent-ink);
}
.af-message p {
  margin: 0;
  white-space: pre-wrap;
  font-size: var(--af-font-body-size);
  line-height: var(--af-font-body-line);
  overflow-wrap: anywhere;
}
.af-file-hint {
  margin-top: 10px;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  height: 32px;
  padding: 0 10px;
  border-radius: var(--af-radius);
  background: var(--af-surface-subtle);
  border: 1px solid var(--af-border);
  font-size: var(--af-font-caption-size);
}
.af-file-hint em {
  font-style: normal;
  color: var(--af-success);
}
</style>
