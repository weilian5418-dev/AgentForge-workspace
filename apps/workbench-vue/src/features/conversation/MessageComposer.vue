<script setup lang="ts">
import { ref, watch } from 'vue'
import { Paperclip, Send } from 'lucide-vue-next'
import { resolveRecipientRef, syncRecipientSelection } from './recipientRef'

const props = withDefaults(defineProps<{
  pending?: boolean
  disabled?: boolean
  placeholder?: string
  routingLabel?: string
  contextLabel?: string
  recipients?: { id: string; label: string }[]
  allowAttachments?: boolean
  /** Incremented by parent after a successful send so local attachment chips clear. */
  sentVersion?: number
  attachmentUnavailableHint?: string
}>(), {
  pending: false,
  disabled: false,
  placeholder: '继续描述，或 @ 指定 Agent…',
  routingLabel: '自动调度',
  contextLabel: '当前项目',
  allowAttachments: true,
  sentVersion: 0,
  attachmentUnavailableHint: '消息附件暂不可用',
})
const emit = defineEmits<{ send: [text: string, recipient?: string]; attach: []; routing: [] }>()
const draft = defineModel<string>({ default: '' })
const composing = ref(false)
const attachmentInput = ref<HTMLInputElement | null>(null)
const attached = ref<string[]>([])
const recipient = ref(props.recipients ? '' : '')
const sendError = ref('')

watch(() => props.recipients, list => {
  recipient.value = syncRecipientSelection(recipient.value, list)
}, { deep: true, immediate: true })

watch(() => props.sentVersion, () => {
  attached.value = []
  sendError.value = ''
  if (attachmentInput.value) attachmentInput.value.value = ''
})

function selectFiles(event: Event) {
  if (!props.allowAttachments) return
  attached.value = Array.from((event.target as HTMLInputElement).files ?? []).map(file => file.name)
}

function submit(isDisabled: boolean) {
  if (isDisabled || composing.value || !draft.value.trim()) return
  if (props.recipients) {
    const resolved = resolveRecipientRef(recipient.value, props.recipients)
    if (!resolved) {
      sendError.value = props.recipients.length ? '请先选择正在运行的接收者' : '暂无运行中的执行者可接收消息'
      return
    }
    sendError.value = ''
    emit('send', draft.value.trim(), resolved)
    return
  }
  sendError.value = ''
  // Never forward display labels such as「自动调度」as recipientRef.
  emit('send', draft.value.trim(), undefined)
}

function onKey(event: KeyboardEvent, isDisabled: boolean) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || composing.value || event.keyCode === 229) return
  event.preventDefault()
  submit(isDisabled)
}
</script>

<template>
  <form class="af-composer" data-region="composer" @submit.prevent="submit(pending || disabled)">
    <textarea
      v-model="draft"
      aria-label="给 Agent 的补充要求"
      :placeholder="props.placeholder"
      :disabled="pending || disabled"
      @compositionstart="composing = true"
      @compositionend="composing = false"
      @keydown="onKey($event, pending || disabled)"
    />
    <div v-if="attached.length" class="af-composer-files">
      <span v-for="name in attached" :key="name">{{ name }}</span>
      <button type="button" aria-label="清空参考资料" @click="attached = []">×</button>
    </div>
    <p v-if="sendError" class="af-composer-error" role="alert">{{ sendError }}</p>
    <input ref="attachmentInput" type="file" multiple hidden @change="selectFiles" />
    <div class="af-composer-toolbar">
      <button
        v-if="allowAttachments"
        type="button"
        class="af-composer-icon"
        aria-label="添加参考资料"
        :disabled="pending || disabled"
        @click="attachmentInput?.click(); emit('attach')"
      >
        <Paperclip :size="20" :stroke-width="1.75" />
      </button>
      <button
        v-else
        type="button"
        class="af-composer-icon"
        :aria-label="attachmentUnavailableHint"
        disabled
        :title="attachmentUnavailableHint"
      >
        <Paperclip :size="20" :stroke-width="1.75" />
      </button>
      <label v-if="recipients" class="af-routing">
        <select
          v-model="recipient"
          :disabled="pending || disabled || !recipients.length"
          aria-label="选择消息接收者"
          @change="emit('routing'); sendError = ''"
        >
          <option value="">{{ recipients.length ? '选择接收者' : '暂无运行中的执行者' }}</option>
          <option v-for="item in recipients" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </label>
      <span v-else class="af-routing af-routing-readonly" aria-label="消息路由">{{ props.routingLabel }}</span>
      <span v-if="props.contextLabel" class="af-context">{{ props.contextLabel }}</span>
      <button
        type="submit"
        class="af-send"
        aria-label="发送消息"
        :disabled="pending || disabled || !draft.trim() || (recipients !== undefined && !resolveRecipientRef(recipient, recipients))"
      >
        <Send :size="20" :stroke-width="1.75" />
      </button>
    </div>
  </form>
</template>

<style scoped>
.af-composer {
  border: 1px solid var(--af-accent);
  border-radius: var(--af-radius-panel);
  padding: 14px;
  background: var(--af-surface);
  min-height: var(--af-composer-min-height);
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
}
.af-routing select {
  min-width: 0;
  max-width: 180px;
  border: 0;
  background: transparent;
  font-size: inherit;
  color: inherit;
}
.af-routing-readonly { color: var(--af-text-secondary); }
.af-composer-files {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  font-size: var(--af-font-caption-size);
  color: var(--af-accent-ink);
}
.af-composer-files span {
  padding: 3px 6px;
  background: var(--af-selected);
  border-radius: 4px;
}
.af-composer-files button {
  border: 0;
  background: transparent;
  color: inherit;
}
.af-composer-error {
  margin: 8px 0 0;
  font-size: var(--af-font-caption-size);
  color: var(--af-danger, #b42318);
}
textarea {
  display: block;
  width: 100%;
  min-height: 64px;
  max-height: 220px;
  flex: 1;
  padding: 0;
  border: 0;
  resize: vertical;
  background: transparent;
  color: var(--af-text);
  outline: none;
  font-size: var(--af-font-body-size);
  line-height: var(--af-font-body-line);
}
.af-composer:focus-within {
  outline: 2px solid var(--af-accent-strong);
  outline-offset: 2px;
}
.af-composer-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  min-height: 36px;
}
.af-composer-icon,
.af-send {
  width: 40px;
  height: 36px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: var(--af-radius);
}
.af-composer-icon { background: transparent; }
.af-composer-icon:disabled { opacity: 0.45; cursor: not-allowed; }
.af-send {
  margin-left: auto;
  background: var(--af-button);
  color: #fff;
}
.af-routing,
.af-context {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  border: 1px solid var(--af-border);
  border-radius: var(--af-radius);
  padding: 0 10px;
  background: var(--af-surface);
  font-size: var(--af-font-meta-size);
  line-height: var(--af-font-meta-line);
}
.af-send:disabled { opacity: 0.45; }
.af-context { white-space: nowrap; flex-shrink: 0; }
@media (max-width: 1439px) {
  .af-context { display: none; }
}
@media (max-width: 767px) {
  .af-routing select { max-width: 140px; }
  .af-composer-toolbar { gap: 4px; }
}
</style>
