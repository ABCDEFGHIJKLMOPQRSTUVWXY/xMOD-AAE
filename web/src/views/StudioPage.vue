<script setup lang="ts">
// 配音工作台（Studio M1）：独立项目 → 切句/分角色 → 句级参数 → 逐句合成/试听/历史 → 整段导出。
//
// 纯云端 MiMo：页面只发 REST 请求，不直接在渲染线程做合成；长任务的进度由
// store 轮询 /studio/jobs/{id}。所有失败都走 ui.reportError（不静默）。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { withToken } from '../api/client'
import type {
  StudioLineParams,
  StudioRoleCreateBody,
  StudioRolePatchBody,
} from '../api/types'
import { formatDuration } from '../app/studioParams'
import StudioInspector from '../components/studio/StudioInspector.vue'
import StudioLineList from '../components/studio/StudioLineList.vue'
import StudioRolesPanel from '../components/studio/StudioRolesPanel.vue'
import StateView from '../components/StateView.vue'
import { useStudioStore } from '../stores/studio'
import { useUiStore } from '../stores/ui'

const studio = useStudioStore()
const ui = useUiStore()

const project = computed(() => studio.project)
const selectedLine = computed(() => studio.selectedLine)
const narratorRoleId = computed(() => studio.project?.narratorRoleId ?? '')
const exportFormat = ref<'mp3' | 'wav'>('mp3')
const exportAutoRender = ref(true)
const rendering = ref(false)
const creating = ref(false)
const newTitle = ref('')
const newText = ref('')
const labelMessage = ref('')
const cacheMessage = ref('')
let audio: HTMLAudioElement | null = null

const timelineFileName = computed(() =>
  studio.exportResult ? `timeline-${studio.exportResult.exportId}.json` : 'timeline.json',
)
const timelineHref = computed(() => {
  if (!studio.exportResult) return '#'
  const json = JSON.stringify(studio.exportResult.timeline, null, 2)
  return `data:application/json;charset=utf-8,${encodeURIComponent(json)}`
})

async function guard<T>(action: () => Promise<T>, context: string): Promise<T | null> {
  try {
    return await action()
  } catch (error) {
    ui.reportError(error, context)
    return null
  }
}

function stopAudio(): void {
  if (audio) {
    audio.pause()
    audio = null
  }
}

function playUrl(url: string): void {
  stopAudio()
  try {
    const next = new Audio(withToken(url))
    audio = next
    next.play().catch((error: unknown) => {
      ui.reportError(error, '播放失败')
    })
  } catch (error) {
    ui.reportError(error, '播放失败')
  }
}

function onPlayLine(lineId: string): void {
  const line = studio.project?.lines.find((item) => item.id === lineId)
  if (line?.audioUrl && line.status === 'ok') playUrl(line.audioUrl)
}

async function createProject(): Promise<void> {
  const content = newText.value.trim()
  if (!content || creating.value) return
  creating.value = true
  try {
    await studio.createProject(newTitle.value.trim(), content)
    newTitle.value = ''
    newText.value = ''
  } catch (error) {
    ui.reportError(error, '创建项目失败')
  } finally {
    creating.value = false
  }
}

async function openProject(projectId: string): Promise<void> {
  stopAudio()
  await guard(() => studio.openProject(projectId), '打开项目失败')
}

async function removeProject(projectId: string): Promise<void> {
  await guard(async () => {
    if (studio.project?.id === projectId) stopAudio()
    await studio.deleteProject(projectId)
  }, '删除项目失败')
}

function backToProjects(): void {
  stopAudio()
  studio.closeProject()
}

async function onSelectLine(lineId: string): Promise<void> {
  if (studio.selectedLineId === lineId) return
  await guard(async () => {
    await studio.flushPendingSave()
    await studio.selectLine(lineId)
  }, '切换句子失败')
}

async function runRender(lineId: string, force: boolean): Promise<void> {
  await guard(async () => {
    if (studio.selectedLineId !== lineId) await studio.selectLine(lineId)
    const line = await studio.renderLine(lineId, force)
    ui.notify('success', `已生成（${formatDuration(line.durationMs)}）`)
  }, '生成失败')
}

async function onRenderLine(lineId: string, force: boolean): Promise<void> {
  await runRender(lineId, force)
}

async function onAudition(): Promise<void> {
  const lineId = studio.selectedLineId
  if (!lineId) return
  await runRender(lineId, false)
}

async function onRegenerate(): Promise<void> {
  const lineId = studio.selectedLineId
  if (!lineId) return
  await runRender(lineId, true)
}

async function onToggleLock(lineId: string): Promise<void> {
  await guard(() => studio.toggleLock(lineId), '修改锁定失败')
}

async function onRoleChange(lineId: string, roleId: string): Promise<void> {
  await guard(() => studio.changeLineRole(lineId, roleId || null), '修改角色失败')
}

async function onSaveText(lineId: string, text: string): Promise<void> {
  await guard(async () => {
    await studio.saveText(lineId, text)
    ui.notify('success', '文本已保存')
  }, '保存文本失败')
}

function onParamsChange(lineId: string, params: StudioLineParams): void {
  studio.queueParamsSave(lineId, params)
}

async function onSelectTake(takeId: string): Promise<void> {
  await guard(() => studio.selectTake(takeId), '选回历史版本失败')
}

async function onDeleteTake(takeId: string): Promise<void> {
  await guard(() => studio.deleteTake(takeId), '删除历史版本失败')
}

async function onRenderProject(): Promise<void> {
  if (rendering.value || !studio.project) return
  rendering.value = true
  try {
    const job = await studio.renderProject()
    if (job.status === 'cancelled') {
      ui.notify(
        'warning',
        `已取消批量渲染：完成 ${job.done}/${job.total} 句，失败 ${job.failed} 句`,
      )
      return
    }
    const level = job.failed > 0 ? 'warning' : 'success'
    ui.notify(level, `渲染完成：成功 ${job.done} 句，失败 ${job.failed} 句`)
  } catch (error) {
    ui.reportError(error, '批量渲染失败')
  } finally {
    rendering.value = false
  }
}

async function onCancelRender(): Promise<void> {
  await guard(async () => {
    await studio.cancelJob()
    ui.notify('warning', '已请求取消，当前句完成后停止')
  }, '取消渲染失败')
}

async function onLabelProject(): Promise<void> {
  if (studio.labeling || !studio.project) return
  await guard(async () => {
    const result = await studio.labelProject()
    const parts = [`AI 标注完成：更新 ${result.updated} 句`]
    if (result.createdRoles.length) {
      parts.push(
        `新建角色 ${result.createdRoles.length} 个（${result.createdRoles
          .map((role) => role.name)
          .join('、')}）`,
      )
    }
    if (result.failed.length) parts.push(`失败 ${result.failed.length} 条`)
    if (result.skippedLocked) parts.push(`跳过锁定 ${result.skippedLocked} 句`)
    labelMessage.value = parts.join('，')
    ui.notify(result.failed.length ? 'warning' : 'success', labelMessage.value)
  }, 'AI 标注失败')
}

async function onDesignSamples(roleId: string, text: string): Promise<void> {
  await guard(async () => {
    const samples = await studio.generateRoleSamples(roleId, { count: 3, text })
    ui.notify('success', `已生成 ${samples.length} 个试听样本，试听后选择固化`)
  }, '生成试听样本失败')
}

async function onUploadSample(
  roleId: string,
  dataBase64: string,
  filename: string,
): Promise<void> {
  await guard(async () => {
    await studio.uploadRoleSample(roleId, dataBase64, filename)
    ui.notify('success', '样本已上传，可在列表中试听后选用')
  }, '上传样本失败')
}

async function onSelectSample(roleId: string, sampleId: string): Promise<void> {
  await guard(async () => {
    await studio.selectRoleSample(roleId, sampleId)
    ui.notify('success', '已固化克隆音色；绑定该角色的句子已标为过期')
  }, '选用样本失败')
}

async function onClearCache(): Promise<void> {
  if (studio.clearingCache) return
  await guard(async () => {
    const result = await studio.clearCache()
    cacheMessage.value = `已清理 ${result.removedFiles} 个缓存文件，释放 ${(
      result.freedBytes / 1024
    ).toFixed(1)} KB`
    ui.notify('success', cacheMessage.value)
  }, '清理缓存失败')
}

async function onExport(): Promise<void> {
  await guard(async () => {
    const result = await studio.exportProject(exportFormat.value, exportAutoRender.value)
    ui.notify('success', `已导出 ${result.lineCount} 句（${formatDuration(result.durationMs)}）`)
  }, '导出失败')
}

async function onCreateRole(payload: StudioRoleCreateBody): Promise<void> {
  await guard(async () => {
    await studio.addRole(payload)
    ui.notify('success', '角色已创建')
  }, '创建角色失败')
}

async function onUpdateRole(roleId: string, changes: StudioRolePatchBody): Promise<void> {
  await guard(async () => {
    await studio.updateRole(roleId, changes)
    ui.notify('success', '角色已更新')
  }, '更新角色失败')
}

async function onRemoveRole(roleId: string): Promise<void> {
  await guard(async () => {
    await studio.deleteRole(roleId)
    ui.notify('success', '角色已删除')
  }, '删除角色失败')
}

onMounted(() => {
  void studio.loadProjects().catch((error: unknown) => {
    ui.reportError(error, '加载项目失败')
  })
  void studio.loadEmotionGroups().catch(() => undefined)
})

onBeforeUnmount(() => {
  stopAudio()
})
</script>

<template>
  <div class="studio-page">
    <!-- 首页：项目列表 + 新建 -->
    <template v-if="!project">
      <header class="page-header">
        <h1>配音工作台</h1>
        <button
          id="clear-cache"
          type="button"
          :disabled="studio.clearingCache"
          title="删除 cache/studio 缓存的 wav（不会删除已导出文件与样本）；可随时重新生成"
          @click="onClearCache"
        >
          {{ studio.clearingCache ? '清理中…' : '清理合成缓存' }}
        </button>
        <button type="button" :disabled="studio.loading" @click="studio.loadProjects()">
          刷新
        </button>
      </header>
      <p v-if="cacheMessage" id="cache-result" class="hint">{{ cacheMessage }}</p>

      <StateView
        v-if="studio.loading"
        phase="loading"
        loading-text="正在加载配音项目…"
      />
      <template v-else>
        <section class="card">
          <h2>新建项目</h2>
          <label class="field">
            <span>项目标题（可选）</span>
            <input id="project-title" v-model="newTitle" maxlength="120" placeholder="如：第一集" />
          </label>
          <label class="field">
            <span>剧情文本</span>
            <textarea
              id="project-text"
              v-model="newText"
              rows="9"
              placeholder="粘贴剧情/台词文本，换行分段；引号内视为对白。"
            />
          </label>
          <div class="form-foot">
            <span class="hint">合成时文本会发送至 MiMo 云端 API（需在设置中配置 MiMo Key）</span>
            <button id="create-project" type="button" :disabled="creating || !newText.trim()" @click="createProject">
              {{ creating ? '创建中…' : '创建项目' }}
            </button>
          </div>
        </section>

        <section class="card">
          <h2>已有项目</h2>
          <p v-if="!studio.projects.length" class="hint">还没有配音项目。</p>
          <ul v-else class="project-list">
            <li v-for="item in studio.projects" :key="item.id" class="project-row" :data-project-id="item.id">
              <button type="button" class="link project-open" @click="openProject(item.id)">
                {{ item.title }}
              </button>
              <span class="hint">{{ item.lineCount }} 句 · {{ item.updatedAt }}</span>
              <button type="button" class="danger project-delete" @click="removeProject(item.id)">
                删除
              </button>
            </li>
          </ul>
        </section>
      </template>
    </template>

    <!-- 编辑器 -->
    <template v-else>
      <header class="studio-header">
        <button id="back-to-projects" type="button" @click="backToProjects">← 项目列表</button>
        <h1>{{ project.title }}</h1>
        <span class="hint">MiMo 云端合成</span>
        <span class="spacer" />
        <button
          id="label-project"
          type="button"
          :disabled="rendering || studio.busy || studio.labeling || project.lines.length === 0"
          title="调用已配置的 LLM 为未锁定句子标注角色与情绪（人工指定角色与锁定行受保护；会产生一次 LLM 调用费用）"
          @click="onLabelProject"
        >
          {{ studio.labeling ? 'AI 标注中…' : 'AI 分角色标情绪' }}
        </button>
        <button
          id="render-project"
          type="button"
          :disabled="rendering || studio.busy || studio.renderableCount === 0"
          :title="studio.renderableCount === 0 ? '没有未生成或过期的句子' : '批量生成未生成/过期的句子'"
          @click="onRenderProject"
        >
          {{
            rendering
              ? `渲染中 ${studio.job?.done ?? 0}/${studio.job?.total ?? 0}`
              : `渲染未生成/过期 (${studio.renderableCount})`
          }}
        </button>
        <button
          v-if="rendering"
          id="cancel-render"
          type="button"
          title="当前句完成后停止批量渲染"
          @click="onCancelRender"
        >
          取消渲染
        </button>
        <label class="inline-check" title="未生成或过期的句子先自动渲染；关闭后遇到缺失/冲突会报错">
          <input id="export-auto-render" v-model="exportAutoRender" type="checkbox" :disabled="studio.busy" />
          自动生成
        </label>
        <select id="export-format" v-model="exportFormat" :disabled="studio.busy" aria-label="导出格式">
          <option value="mp3">MP3</option>
          <option value="wav">WAV</option>
        </select>
        <button id="export-project" type="button" :disabled="studio.busy" @click="onExport">
          {{ studio.busy ? '处理中…' : '导出' }}
        </button>
        <a
          v-if="studio.exportResult"
          id="export-download"
          class="download"
          :href="withToken(studio.exportResult.downloadUrl)"
          :download="studio.exportResult.fileName"
        >
          下载导出（{{ formatDuration(studio.exportResult.durationMs) }}）
        </a>
        <a
          v-if="studio.exportResult"
          id="export-srt"
          class="download"
          :href="withToken(studio.exportResult.srtUrl)"
          :download="`${studio.exportResult.exportId}.srt`"
        >
          下载 SRT
        </a>
        <a
          v-if="studio.exportResult"
          id="export-timeline"
          class="download"
          :href="timelineHref"
          :download="timelineFileName"
        >
          时间轴 JSON
        </a>
      </header>

      <p v-if="labelMessage" id="label-result" class="hint">{{ labelMessage }}</p>

      <div v-if="studio.job && studio.job.failed > 0" class="job-errors">
        渲染失败 {{ studio.job.failed }} 句：
        <span v-for="item in studio.job.errors.slice(0, 3)" :key="item.lineId">
          {{ item.lineId.slice(0, 8) }} {{ item.error }}
        </span>
      </div>

      <div class="studio-grid">
        <StudioRolesPanel
          :roles="project.roles"
          :narrator-role-id="narratorRoleId"
          :busy="studio.busy"
          :samples-by-role="studio.roleSamples"
          :sample-busy-role="studio.sampleBusyRoleId"
          @create="onCreateRole"
          @update="onUpdateRole"
          @remove="onRemoveRole"
          @design-samples="onDesignSamples"
          @upload-sample="onUploadSample"
          @select-sample="onSelectSample"
          @play-sample="playUrl"
        />

        <section class="lines-pane" aria-label="句子">
          <div class="pane-head">
            <h2>句子（{{ project.lines.length }}）</h2>
            <span v-if="studio.saving" class="hint">参数保存中…</span>
            <span v-if="studio.lastSaveError" class="hint error">
              参数保存失败：{{ studio.lastSaveError }}
            </span>
          </div>
          <StudioLineList
            :lines="project.lines"
            :roles="project.roles"
            :narrator-role-id="narratorRoleId"
            :selected-id="studio.selectedLineId"
            :busy-line-id="rendering ? (studio.job?.currentLineId ?? null) : null"
            @select="onSelectLine"
            @play="onPlayLine"
            @render="onRenderLine"
            @lock="onToggleLock"
            @role="onRoleChange"
          />
        </section>

        <StudioInspector
          v-if="selectedLine"
          :line="selectedLine"
          :roles="project.roles"
          :emotion-groups="studio.emotionGroups"
          :takes="studio.takes"
          :busy="studio.busy"
          :saving="studio.saving"
          :save-error="studio.lastSaveError"
          @text="onSaveText"
          @role="onRoleChange"
          @params="onParamsChange"
          @audition="onAudition"
          @regenerate="onRegenerate"
          @lock="onToggleLock(selectedLine.id)"
          @play="playUrl"
          @select-take="onSelectTake"
          @delete-take="onDeleteTake"
        />
        <div v-else class="inspector-empty">选择一句开始编辑</div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.studio-page {
  padding: 14px clamp(10px, 2.5vw, 28px) 28px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.page-header,
.studio-header {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.page-header h1,
.studio-header h1 {
  margin: 0;
  font-size: 20px;
}
.spacer {
  flex: 1;
}
.card {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.card h2 {
  margin: 0;
  font-size: 15px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.field input,
.field textarea {
  padding: 6px 8px;
  font-size: 13px;
  width: 100%;
  resize: vertical;
}
.form-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.hint {
  font-size: 12px;
  color: var(--muted);
}
.hint.error {
  color: var(--danger);
}
.project-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.project-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: 6px;
}
.project-open {
  font-size: 14px;
  font-weight: 600;
  border: none;
  background: none;
  color: var(--accent);
  padding: 2px 4px;
}
.project-row .hint {
  flex: 1;
}
.danger {
  color: var(--danger);
}
.studio-grid {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr) minmax(300px, 380px);
  gap: 10px;
  align-items: start;
}
@media (max-width: 1100px) {
  .studio-grid {
    grid-template-columns: 200px minmax(0, 1fr);
  }
  .inspector,
  .inspector-empty {
    grid-column: 1 / -1;
  }
}
@media (max-width: 760px) {
  .studio-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
.lines-pane {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 200px;
  max-height: calc(100dvh - 180px);
  overflow: auto;
}
.pane-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.pane-head h2 {
  margin: 0;
  font-size: 15px;
}
.inspector-empty {
  border: 1px dashed var(--border);
  border-radius: 8px;
  padding: 24px;
  color: var(--muted);
  text-align: center;
}
.download {
  font-size: 13px;
  color: var(--accent);
}
.inline-check {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 12px;
  color: var(--muted);
}
.job-errors {
  font-size: 12px;
  color: var(--danger);
  background: rgba(208, 48, 80, 0.08);
  border: 1px solid rgba(208, 48, 80, 0.25);
  border-radius: 6px;
  padding: 6px 10px;
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
</style>
