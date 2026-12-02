<script setup lang="ts">
import { ShieldAlert } from 'lucide-vue-next'
import type { ApprovalViewModel } from '@/domain/view-models'
import AfButton from '@/components/af/AfButton.vue'

defineProps<{ approval: ApprovalViewModel }>()
defineEmits<{ allow: []; deny: []; detail: [] }>()
</script>

<template>
  <section class="af-approval-card" aria-label="待批准操作">
    <header>
      <ShieldAlert :size="24" :stroke-width="1.75" aria-hidden="true" />
      <div class="af-approval-copy">
        <strong>{{ approval.title }}</strong>
        <code class="af-mono">{{ approval.command }}</code>
      </div>
    </header>
    <footer>
      <AfButton size="sm" tone="ghost" @click="$emit('detail')">查看详情</AfButton>
      <AfButton size="sm" tone="primary" @click="$emit('allow')">允许一次</AfButton>
    </footer>
    <p v-if="approval.reason" class="af-approval-reason">{{ approval.reason }}</p>
  </section>
</template>

<style scoped>
.af-approval-card {
  border: 1px solid #e7c49a;
  border-radius: var(--af-radius-panel);
  background: #fffaf2;
  padding: 12px 14px;
  display: grid;
  gap: 10px;
  min-height: 124px;
  box-sizing: border-box;
}
header {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  min-width: 0;
}
.af-approval-copy {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 6px;
}
strong {
  display: block;
  font-size: var(--af-font-meta-size);
  line-height: var(--af-font-meta-line);
  font-weight: 650;
}
code {
  display: block;
  padding: 6px 10px;
  border-radius: var(--af-radius);
  background: var(--af-surface);
  border: 1px solid var(--af-border);
  font-size: var(--af-font-caption-size);
  line-height: var(--af-font-caption-line);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.af-approval-reason {
  margin: 0;
  color: var(--af-text-secondary);
  font-size: var(--af-font-caption-size);
  line-height: var(--af-font-caption-line);
}
</style>
