<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Settings } from 'lucide-vue-next'
import type { ApprovalViewModel, MessageViewModel, TaskViewModel } from '@/domain/view-models'
import MessageList from './MessageList.vue'
import MessageComposer from './MessageComposer.vue'
import { useRouter } from 'vue-router'

const router = useRouter()

const props = defineProps<{
  task: TaskViewModel
  pending?: boolean
  sentVersion?: number
}>()

const emit = defineEmits<{ send: [text: string, recipient?: string]; allow: [] }>()
const draft = ref('')

const previewSteps = [
  { id: 'plan', label: '整理接口与数据范围', status: '完成' },
  { id: 'build', label: '前后端并行实现', status: '执行中' },
  { id: 'review', label: '审查与回归验证', status: '等待' },
]
const planSteps = computed(() => props.task.live ? [] : previewSteps)

const fileHint = computed(() => {
  const file = props.task.files[0]
  if (!file) return null
  return { name: file.name, additions: file.additions, deletions: file.deletions }
})

function onSend(text: string, recipient?: string) {
  emit('send', text, recipient)
  if (!props.task.live) draft.value = ''
}

watch(() => props.sentVersion, () => { draft.value = '' })

const approval = computed(() => props.task.approval as ApprovalViewModel | null)
const messages = computed(() => props.task.messages as readonly MessageViewModel[])
</script>

<template>
  <section class="af-conversation-pane af-conversation af-pane">
    <header class="af-conversation-header">
      <div class="af-conversation-heading">
        <div class="af-title-row">
          <p class="af-kicker">对话</p>
          <h2>{{ task.goal }}</h2>
        </div>
        <div class="af-chips">
          <span>{{ task.live ? task.project.name : '订单模块' }}</span>
          <span v-if="task.project.branch" class="af-mono">{{ task.project.branch }}</span>
        </div>
      </div>
      <button type="button" class="af-settings" aria-label="任务设置" @click="router.push('/settings/connection')">
        <Settings :size="20" :stroke-width="1.75" />
      </button>
    </header>
    <MessageList
      :messages="messages"
      :approval="approval"
      :plan-steps="planSteps"
      :file-hint="fileHint"
      @detail="router.push('/inbox')"
      @allow="emit('allow')"
    />
    <div class="af-composer-wrap">
      <MessageComposer
        v-model="draft"
        :pending="pending"
        :recipients="task.live ? (task.live.recipients ?? []) : undefined"
        :allow-attachments="false"
        :sent-version="sentVersion"
        attachment-unavailable-hint="消息附件尚未接入，当前仅支持发送文本"
        @send="onSend"
      />
    </div>
  </section>
</template>

<style scoped>
.af-conversation-pane {
  flex: 1;
  height: 100%;
  min-height: 0;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  background: var(--af-surface);
}
.af-conversation-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  min-height: 104px;
  padding: 18px 24px 12px;
  border-bottom: 1px solid var(--af-border);
}
.af-conversation-heading {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 10px;
}
.af-title-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 10px 14px;
  min-width: 0;
}
.af-kicker {
  margin: 0;
  font-size: var(--af-font-panel-size);
  line-height: var(--af-font-panel-line);
  color: var(--af-text);
  font-weight: var(--af-font-panel-weight);
  flex-shrink: 0;
}
.af-conversation-header h2 {
  margin: 0;
  min-width: 0;
  font-size: var(--af-font-task-size);
  line-height: var(--af-font-task-line);
  font-weight: var(--af-font-task-weight);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.af-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.af-chips span {
  height: 28px;
  padding: 0 10px;
  border-radius: var(--af-radius);
  border: 1px solid var(--af-border);
  display: inline-flex;
  align-items: center;
  font-size: var(--af-font-caption-size);
  line-height: var(--af-font-caption-line);
  color: var(--af-text-secondary);
  background: var(--af-surface);
}
.af-settings {
  width: var(--af-icon-button);
  height: var(--af-icon-button);
  border: 0;
  border-radius: var(--af-radius);
  background: transparent;
  color: var(--af-text-secondary);
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.af-composer-wrap { padding: 8px 24px 14px; }
@media (max-width: 767px) {
  .af-conversation-header { min-height: 0; padding: 16px; }
  .af-conversation-header h2 { white-space: normal; font-size: 22px; line-height: 30px; }
  .af-composer-wrap { padding: 8px 16px 16px; }
}
</style>
