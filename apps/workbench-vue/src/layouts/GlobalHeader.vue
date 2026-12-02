<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Search, Bell, ChevronDown, Menu, Layers, Users, BookOpen, Folder, Command, ArrowUpRight } from 'lucide-vue-next'
import { onKeyStroke } from '@vueuse/core'
import BrandMark from '@/components/af/BrandMark.vue'
import AfDialog from '@/components/af/AfDialog.vue'
import AfButton from '@/components/af/AfButton.vue'
import { storeToRefs } from 'pinia'
import { useSessionStore } from '@/stores/session'
import { useFeedbackStore } from '@/stores/feedback'
import { useWorkspaceUiStore } from '@/stores/workspace-ui'
import { useCurrentProject } from '@/queries/current-project'
import { project as referenceProject } from '@/fixtures/shared'
import { shouldUseReferenceFromUrl } from '@/app/runtime'
import { useWorkspaceRepository } from '@/app/runtime'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { HttpError } from '@/data/http'
import { clampActiveResult } from '@/features/command/commandResults'

defineProps<{ menuOpen?: boolean }>()
defineEmits<{ menu: [] }>()
const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const feedback = useFeedbackStore()
const workspaceUi = useWorkspaceUiStore()
const { projectPickerOpen: projectOpen } = storeToRefs(workspaceUi)
const repository = useWorkspaceRepository()
const queryClient = useQueryClient()
const searchOpen = ref(false)
const createOpen = ref(false)
const query = ref('')
const searchInput = ref<HTMLInputElement | null>(null)
const activeResult = ref(0)
const commandResultsId = 'af-command-results'
const { data: projects } = useQuery({ queryKey: ['projects'], queryFn: ({ signal }) => repository.loadProjects?.(signal) ?? Promise.resolve([]), enabled: !shouldUseReferenceFromUrl(window.location.search) })
const currentProject = useCurrentProject()
const {
  data: tasks,
  isError: tasksSearchError,
  error: tasksSearchErrorValue,
  refetch: refetchTasks,
  isFetching: tasksSearching,
} = useQuery({
  queryKey: computed(() => ['command-search-tasks', currentProject.value?.id ?? 'demo']),
  queryFn: ({ signal }) => repository.loadTasks(currentProject.value?.id ?? 'demo-commerce', signal),
  enabled: computed(() => searchOpen.value && Boolean(currentProject.value)),
})
async function selectProject(id: string) {
  session.projectId = id
  projectOpen.value = false
  createOpen.value = false
  await queryClient.invalidateQueries()
  void router.push('/workspace')
}
const isReference = shouldUseReferenceFromUrl(window.location.search)
const canCreateProject = !isReference && Boolean(repository.capabilities.createProject?.supported)
const projectName = computed(() => isReference ? referenceProject.name : currentProject.value?.name ?? '选择项目')
const links = [
  { label: '工作台', to: '/workspace', icon: Layers },
  { label: '执行者', to: '/executors', icon: Users },
  { label: '知识库', to: '/knowledge', icon: BookOpen },
]
const commands = [
  { label: '工作台概览', to: '/workspace', hint: '查看项目与最近任务' },
  { label: '新建任务', to: '/tasks/new', hint: '描述目标并分配角色' },
  { label: '全部任务', to: '/tasks', hint: '搜索与筛选任务' },
  { label: '收件箱', to: '/inbox', hint: '处理审批与交付' },
  { label: '执行者', to: '/executors', hint: 'Harness 与角色配置' },
  { label: '知识库', to: '/knowledge', hint: '文档与参考资料' },
  { label: '扩展', to: '/extensions', hint: '工具服务与协作模板' },
  { label: '设置', to: '/settings/connection', hint: '服务连接与外观' },
]
const matchingCommands = computed(() => {
  const term = query.value.trim().toLocaleLowerCase()
  return commands.filter(item => !term || `${item.label} ${item.hint}`.toLocaleLowerCase().includes(term))
})
const matchingTasks = computed(() => {
  const term = query.value.trim().toLocaleLowerCase()
  return (tasks.value ?? []).filter(task => !term || `${task.goal} ${task.statusLabel}`.toLocaleLowerCase().includes(term))
})
const resultCount = computed(() => matchingCommands.value.length + matchingTasks.value.length)
const activeOptionId = computed(() => resultCount.value ? `af-command-option-${activeResult.value}` : undefined)
function openSearch() {
  query.value = ''
  activeResult.value = 0
  searchOpen.value = true
  void nextTick(() => searchInput.value?.focus())
}
function closeSearch() {
  searchOpen.value = false
}
async function activateResult(index: number) {
  const command = matchingCommands.value[index]
  if (command) {
    closeSearch()
    await router.push(command.to)
    return
  }
  const task = matchingTasks.value[index - matchingCommands.value.length]
  if (task) {
    closeSearch()
    await router.push(`/tasks/${task.id}`)
  }
}
function moveSearchResult(event: KeyboardEvent) {
  // Cover arrows / Enter / Escape: IME candidate navigation and cancel must not drive the palette.
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'ArrowDown') {
    if (!resultCount.value) return
    event.preventDefault()
    activeResult.value = (activeResult.value + 1) % resultCount.value
  } else if (event.key === 'ArrowUp') {
    if (!resultCount.value) return
    event.preventDefault()
    activeResult.value = (activeResult.value - 1 + resultCount.value) % resultCount.value
  } else if (event.key === 'Enter') {
    if (!resultCount.value) return
    event.preventDefault()
    void activateResult(activeResult.value)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    closeSearch()
  }
}
function active(to: string) {
  return to === '/workspace' ? route.path === to || route.path.startsWith('/tasks') || route.path === '/inbox'
    : route.path.startsWith(to)
}

const bridgeAvailable = ref(false)
const bridgeNote = ref('')
const bridgeChecking = ref(false)
const pathManual = ref(false)
const rootPath = ref('')
const displayName = ref('')
const authorize = ref(false)
const picking = ref(false)
const creating = ref(false)
const createError = ref('')

function defaultNameFromPath(path: string) {
  const trimmed = path.replace(/[\\/]+$/, '')
  const parts = trimmed.split(/[\\/]/).filter(Boolean)
  return parts[parts.length - 1] ?? ''
}

async function openCreateProject() {
  createError.value = ''
  rootPath.value = ''
  displayName.value = ''
  authorize.value = false
  pathManual.value = false
  bridgeAvailable.value = false
  bridgeNote.value = ''
  projectOpen.value = false
  createOpen.value = true
  if (!repository.probeDirectoryGrantBridge) {
    bridgeNote.value = '当前连接不支持本机目录授权桥。'
    return
  }
  bridgeChecking.value = true
  try {
    const status = await repository.probeDirectoryGrantBridge()
    bridgeAvailable.value = Boolean(status.available)
    bridgeNote.value = status.note
      ?? (bridgeAvailable.value ? '' : '目录授权桥不可用，请确认已连接本机 loopback 服务。')
  } catch (error) {
    bridgeAvailable.value = false
    bridgeNote.value = error instanceof Error ? error.message : '无法探测目录授权桥'
  } finally {
    bridgeChecking.value = false
  }
}

async function pickDirectory() {
  if (!repository.pickLocalDirectory || picking.value || creating.value) return
  createError.value = ''
  picking.value = true
  try {
    const result = await repository.pickLocalDirectory()
    rootPath.value = result.rootPath
    if (!displayName.value.trim()) displayName.value = defaultNameFromPath(result.rootPath)
    pathManual.value = false
  } catch (error) {
    if (error instanceof HttpError && (error.status === 501 || error.status === 409)) {
      pathManual.value = true
      if (error.status === 501) {
        createError.value = '本机无法打开文件夹选择器，请手动填写绝对路径。'
      }
      return
    }
    createError.value = error instanceof Error ? error.message : '选择目录失败'
  } finally {
    picking.value = false
  }
}

async function submitCreateProject() {
  if (!repository.createDirectoryGrant || !repository.createProject || creating.value) return
  const path = rootPath.value.trim()
  if (!path) {
    createError.value = '请先选择或填写项目目录。'
    return
  }
  if (!authorize.value) {
    createError.value = '请勾选「我授权此目录」后再创建。'
    return
  }
  createError.value = ''
  creating.value = true
  try {
    const grant = await repository.createDirectoryGrant({
      rootPath: path,
      confirmRootPath: path,
      iAuthorizeThisDirectory: true,
      displayLabel: displayName.value.trim() || null,
    })
    const project = await repository.createProject({
      directoryGrantId: grant.grantId,
      displayName: displayName.value.trim() || null,
      dirtyPolicy: 'committed_only',
    })
    feedback.notify(`项目已创建：${project.displayName ?? project.id}`, 'success')
    await selectProject(project.id)
  } catch (error) {
    createError.value = error instanceof Error ? error.message : '创建项目失败'
  } finally {
    creating.value = false
  }
}

watch(() => route.fullPath, () => {
  searchOpen.value = false
  projectOpen.value = false
  createOpen.value = false
})
watch([query, resultCount], () => {
  activeResult.value = clampActiveResult(activeResult.value, resultCount.value)
})
watch(query, () => { activeResult.value = 0 })
watch(searchOpen, isOpen => {
  if (isOpen) void nextTick(() => searchInput.value?.focus())
})
onKeyStroke('k', event => { if (event.ctrlKey || event.metaKey) { event.preventDefault(); searchOpen.value ? closeSearch() : openSearch() } })
</script>

<template>
  <header class="af-header" data-region="header">
    <button type="button" class="af-mobile-menu af-icon" aria-label="打开导航菜单" :aria-expanded="Boolean(menuOpen)" @click="$emit('menu')"><Menu :size="22" /></button>
    <RouterLink to="/workspace" class="af-home" aria-label="AgentForge 工作台"><BrandMark /></RouterLink>
    <button type="button" class="af-project" :title="projectName" @click="projectOpen = true"><Folder :size="22" /><span>{{ projectName }}</span><ChevronDown :size="16" /></button>
    <nav class="af-nav" aria-label="全局导航">
      <RouterLink v-for="item in links" :key="item.to" :to="item.to" class="af-nav-link" :data-active="active(item.to)"><component :is="item.icon" :size="23" aria-hidden="true" /><span>{{ item.label }}</span></RouterLink>
    </nav>
    <button type="button" class="af-search" aria-label="搜索任务或执行命令" @click="openSearch"><Search :size="20" /><span>搜索任务或执行命令…</span><kbd>⌘ K</kbd></button>
    <div class="af-header-right">
      <button type="button" class="af-icon af-bell" aria-label="打开收件箱" @click="router.push('/inbox')"><Bell :size="22" /><em v-if="isReference">2</em></button>
      <span class="af-harness" :title="isReference ? '前端预览 · 演示连接状态' : session.endpointLabel"><span class="af-dot" :data-on="isReference || session.connected" /><span class="af-connection-text">{{ isReference ? '3 个 Harness 已连接' : session.connected ? '工作区已连接' : '尚未连接' }}</span></span>
      <button type="button" class="af-user" aria-label="打开个人设置" @click="router.push('/settings/connection')"><img src="/brand/avatar-neutral.svg" width="36" height="36" alt="" /><ChevronDown :size="16" /></button>
    </div>
  </header>
  <AfDialog v-model:open="searchOpen" title="搜索与命令" description="搜索任务或输入页面名称。">
    <label class="af-command-search">
      <Search :size="20" />
      <input
        ref="searchInput"
        v-model="query"
        placeholder="搜索任务、页面或设置…"
        aria-label="搜索任务、页面或设置"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded="true"
        :aria-controls="commandResultsId"
        :aria-activedescendant="activeOptionId"
        @keydown="moveSearchResult"
      />
    </label>
    <div
      :id="commandResultsId"
      class="af-command-results"
      role="listbox"
      aria-label="命令与任务搜索结果"
    >
      <RouterLink
        v-for="(item, index) in matchingCommands"
        :id="`af-command-option-${index}`"
        :key="item.to"
        :to="item.to"
        role="option"
        :aria-selected="activeResult === index"
        :data-selected="activeResult === index"
        @click="closeSearch"
      >
        <Command :size="18" /><span><strong>{{ item.label }}</strong><small>{{ item.hint }}</small></span><ArrowUpRight :size="18" />
      </RouterLink>
      <RouterLink
        v-for="(task, index) in matchingTasks"
        :id="`af-command-option-${matchingCommands.length + index}`"
        :key="task.id"
        :to="`/tasks/${task.id}`"
        role="option"
        :aria-selected="activeResult === matchingCommands.length + index"
        :data-selected="activeResult === matchingCommands.length + index"
        @click="closeSearch"
      >
        <Layers :size="18" /><span><strong>{{ task.goal }}</strong><small>{{ task.statusLabel }} · 任务</small></span><ArrowUpRight :size="18" />
      </RouterLink>
      <p v-if="tasksSearchError" class="af-empty-inline" role="alert">
        任务搜索失败：{{ tasksSearchErrorValue?.message || '请稍后重试' }}
        <button type="button" class="af-command-retry" :disabled="tasksSearching" @click="refetchTasks()">重试</button>
      </p>
      <p v-else-if="!resultCount" class="af-empty-inline" role="status">未找到匹配的任务或页面，请换一个关键词。</p>
    </div>
  </AfDialog>
  <AfDialog v-model:open="projectOpen" title="选择项目" description="当前工作区中的项目。">
    <div v-if="!isReference" class="af-command-results">
      <button v-for="project in projects" :key="project.id" class="af-project-option" type="button" @click="selectProject(project.id)">
        <Folder :size="22" />
        <span>
          <strong>{{ project.name }}</strong>
          <small>{{ project.repository }} · {{ project.grantStatus === 'active' ? '已授权' : '授权已撤销' }}</small>
        </span>
      </button>
      <p v-if="!projects?.length">暂无项目，可通过下方「新建项目」授权本机目录并接入。</p>
      <div v-if="canCreateProject" class="af-dialog-actions af-project-create-actions">
        <AfButton tone="primary" @click="openCreateProject">新建项目</AfButton>
      </div>
    </div>
    <div v-else class="af-command-results">
      <RouterLink to="/workspace"><Folder :size="22" /><span><strong>{{ projectName }}</strong><small>agentforge-shop · 本地工作区</small></span><ArrowUpRight :size="20" /></RouterLink>
      <p class="af-empty-inline">演示模式不可创建真实项目。</p>
    </div>
  </AfDialog>
  <AfDialog v-model:open="createOpen" title="新建项目" description="选择本机目录并明确授权后，才会注册为工作台项目。">
    <p v-if="bridgeChecking" class="af-empty-inline">正在检测本机目录授权桥…</p>
    <p v-else-if="!bridgeAvailable" class="af-empty-inline" role="alert">{{ bridgeNote || '目录授权桥不可用，请确认已连接本机 loopback 服务。' }}</p>
    <form v-else class="af-dialog-form" @submit.prevent="submitCreateProject">
      <div class="af-path-row">
        <label class="af-path-field">项目目录
          <input
            v-model="rootPath"
            :readonly="!pathManual"
            required
            placeholder="例如：D:\MyProject"
            aria-label="项目目录"
          />
        </label>
        <AfButton type="button" :pending="picking" :disabled="creating" @click="pickDirectory">选择目录</AfButton>
      </div>
      <label>显示名称
        <input v-model="displayName" placeholder="可选，默认使用目录名" aria-label="显示名称" />
      </label>
      <label class="af-authorize">
        <input v-model="authorize" type="checkbox" />
        <span>我授权此目录（rootPath 与 confirmRootPath 将一并提交）</span>
      </label>
      <p v-if="createError" class="af-create-error" role="alert">{{ createError }}</p>
      <div class="af-dialog-actions">
        <AfButton type="button" :disabled="creating" @click="createOpen = false">取消</AfButton>
        <AfButton tone="primary" type="submit" :pending="creating" :disabled="!authorize || !rootPath.trim()">创建项目</AfButton>
      </div>
    </form>
  </AfDialog>
</template>

<style scoped>
/* 2048 track: brand | project | nav(auto) | search≈400 | account — search near x≈1148 */
.af-header {
  display: grid;
  grid-template-columns: 268px 252px auto minmax(240px, 400px) auto;
  align-items: center;
  gap: 16px;
  height: var(--af-header-height);
  padding: 0 24px;
  border-bottom: 1px solid var(--af-border);
  background: var(--af-surface);
  min-width: 0;
}
.af-home { min-width: 0; display: flex; align-items: center; min-height: 44px; }
.af-project { height: 44px; border: 0; border-left: 1px solid var(--af-border); padding: 0 14px; background: transparent; display: flex; align-items: center; gap: 12px; min-width: 0; color: var(--af-text); }
.af-project span { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; }
.af-nav { display: flex; gap: 12px; align-items: center; min-width: 0; flex-shrink: 0; }
.af-nav-link { flex-shrink: 0; height: 46px; padding: 0 18px; border-radius: 9px; display: inline-flex; align-items: center; gap: 10px; white-space: nowrap; color: var(--af-text-secondary); font-weight: 550; }
.af-nav-link[data-active='true'] { background: var(--af-selected); color: var(--af-accent-ink); box-shadow: inset 0 -2px var(--af-accent-strong); }
.af-search { display: flex; align-items: center; gap: 10px; height: 44px; width: 100%; max-width: 400px; padding: 0 14px; border: 1px solid var(--af-border); border-radius: 9px; background: var(--af-surface); color: var(--af-text-secondary); min-width: 0; text-align: left; justify-self: stretch; }
.af-search span { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.af-search kbd { font: 13px 'AF Mono',monospace; white-space: nowrap; background: var(--af-surface-subtle); padding: 3px 6px; border-radius: 4px; }
.af-header-right { display: flex; align-items: center; justify-content: flex-end; gap: 18px; min-width: 0; flex-shrink: 0; }
.af-harness { display: inline-flex; align-items: center; gap: 10px; font-size: 16px; white-space: nowrap; }
.af-dot { width: 10px; height: 10px; flex-shrink: 0; border-radius: 50%; background: var(--af-text-muted); }
.af-dot[data-on='true'] { background: var(--af-success); }
.af-icon { flex-shrink: 0; width: 44px; height: 44px; display: grid; place-items: center; border: 0; border-radius: 8px; background: transparent; color: var(--af-text-secondary); }
.af-bell { position: relative; }
.af-bell em { position: absolute; top: 0; right: 0; min-width: 22px; height: 22px; border-radius: 50%; background: var(--af-selected); color: var(--af-accent-ink); font-size: 13px; font-style: normal; }
.af-user { display: flex; align-items: center; gap: 8px; border: 0; padding: 4px; background: transparent; color: var(--af-text-secondary); }
.af-user img { border-radius: 50%; }
.af-mobile-menu { display: none; }
.af-command-search { display: flex; align-items: center; gap: 12px; border: 1px solid var(--af-border); padding: 10px 14px; border-radius: 8px; }
.af-command-search input { min-width: 0; width: 100%; border: 0; outline: 0; background: transparent; color: var(--af-text); }
.af-command-results { display: grid; gap: 4px; margin-top: 12px; }
.af-command-results a { display: flex; align-items: center; gap: 14px; min-height: 68px; padding: 12px; border-radius: 8px; }
.af-command-results a:hover { background: var(--af-selected); }
.af-command-results a[data-selected='true'],
.af-command-results a[aria-selected='true'] { background: var(--af-selected); outline: 2px solid color-mix(in srgb, var(--af-accent-strong) 55%, transparent); outline-offset: -2px; }
.af-command-results a > span { flex: 1; }
.af-command-retry {
  margin-left: 8px;
  border: 1px solid var(--af-border);
  border-radius: 6px;
  background: var(--af-surface);
  color: var(--af-accent-ink);
  padding: 2px 8px;
  font: inherit;
  cursor: pointer;
}
.af-command-retry:disabled { opacity: 0.5; cursor: not-allowed; }
.af-project-option { display:flex; align-items:center; gap:12px; text-align:left; border:1px solid var(--af-border); border-radius:8px; padding:12px; background:var(--af-surface); color:var(--af-text); }
.af-command-results strong, .af-command-results small { display: block; }
.af-command-results small { font-size: 13px; color: var(--af-text-secondary); margin-top: 4px; }
.af-project-create-actions { margin-top: 12px; justify-content: flex-end; }
.af-path-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px; align-items: end; }
.af-path-field { display: grid; gap: 8px; min-width: 0; }
.af-authorize { display: flex !important; align-items: flex-start; gap: 10px; grid-template-columns: none !important; }
.af-authorize input { width: auto; min-height: auto; margin-top: 3px; }
.af-create-error { margin: 0; color: var(--af-danger, #b42318); font-size: 14px; }
/* <1920 */
@media (max-width: 1919px) {
  .af-header { grid-template-columns: 240px 200px auto minmax(220px, 360px) auto; gap: 12px; }
  .af-connection-text { display: none; }
  .af-nav-link { padding-inline: 14px; }
}
/* <1440: keep nav on one line; collapse search label */
@media (max-width: 1439px) {
  .af-header { grid-template-columns: 220px 160px auto 44px auto; gap: 10px; padding-inline: 16px; }
  .af-search { width: 44px; max-width: 44px; padding: 0; justify-content: center; justify-self: end; }
  .af-search span,
  .af-search kbd { display: none; }
  .af-nav-link { padding-inline: 10px; }
}
/* <1280 */
@media (max-width: 1279px) {
  .af-header { grid-template-columns: 200px 140px auto 44px auto; gap: 10px; }
  .af-nav-link { padding-inline: 8px; font-size: 16px; gap: 6px; }
  .af-harness { display: none; }
}
/* <1024: mobile chrome */
@media (max-width: 1023px) {
  .af-header { grid-template-columns: 44px minmax(0, 1fr) 44px auto; gap: 8px; }
  .af-mobile-menu { display: grid; }
  .af-project,
  .af-nav { display: none; }
  .af-header-right { gap: 8px; }
  .af-home :deep(.af-brand strong) { font-size: 26px; }
  .af-home :deep(.af-brand img) { width: 30px; height: 30px; }
}
/* <768 */
@media (max-width: 767px) {
  .af-header { gap: 6px; padding-inline: 12px; }
  .af-home :deep(.af-brand strong) { font-size: 22px; }
}
@media (max-width: 479px) {
  .af-header { gap: 4px; padding-inline: 8px; }
  .af-home :deep(.af-brand) { gap: 7px; }
  .af-home :deep(.af-brand strong) { font-size: 21px; }
  .af-user { display: none; }
}
</style>
