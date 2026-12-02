<template>
  <section class="page correction-console" data-testid="correction-console">
    <header class="page-head">
      <div>
        <h2>通告更正批量补送</h2>
        <p class="page-desc">
          H8 限制 X6：按有效期（示例 08:00–10:00）与适用航段圈定船次，按航次保留船次通告送达单；
          船务人员可确认签收、凭单办理改道确认，并申请 X8 备用通行时段、核查原 X6 资格撤销情况。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh-state" type="button" :disabled="loading" @click="loadState">
          {{ loading ? '刷新中…' : '刷新工作台' }}
        </button>
      </div>
    </header>

    <div v-if="banner" class="banner" :class="banner.ok ? 'banner-ok' : 'banner-err'" role="status">
      <span>{{ banner.text }}</span>
      <button class="banner-close" type="button" aria-label="关闭提示" @click="banner = null">×</button>
    </div>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">船舶轨迹（船次）</span><strong class="stat-value">{{ summary.voyage_count ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">送达单 / 待签收</span><strong class="stat-value">{{ summary.delivery_total ?? 0 }} / {{ summary.delivery_pending ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">已签收回执</span><strong class="stat-value">{{ summary.delivery_signed ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">改道已接受 / 已取消</span><strong class="stat-value">{{ summary.detour_accepted ?? 0 }} / {{ summary.detour_cancelled ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">X8 时段占用 / 通行</span><strong class="stat-value">{{ summary.slot_reserved ?? 0 }} / {{ summary.slot_passed ?? 0 }}</strong></article>
      <article class="stat-card"><span class="stat-label">原 X6 资格已撤销</span><strong class="stat-value">{{ summary.x6_revoked ? '是' : '否' }}</strong></article>
    </div>

    <!-- 范围配置与船次登记 -->
    <div class="console-grid">
      <section class="panel">
        <h3>① 通告更正范围与批量补送</h3>
        <div class="form-grid">
          <label><span>通告代码</span><input v-model="config.notice_code" data-testid="cfg-code" placeholder="H8" /></label>
          <label><span>适用航段</span><input v-model="config.适用航段" data-testid="cfg-segment" placeholder="X6" /></label>
          <label><span>有效期起</span><input v-model="config.有效期起" data-testid="cfg-from" placeholder="08:00" /></label>
          <label><span>有效期止</span><input v-model="config.有效期止" data-testid="cfg-to" placeholder="10:00" /></label>
        </div>
        <div class="page-actions">
          <button class="btn primary" data-testid="btn-batch-send" type="button" :disabled="busy" @click="batchSend">批量补送通告更正</button>
          <button class="btn" data-testid="btn-preview" type="button" :disabled="busy" @click="previewScope">预览适用范围</button>
        </div>
        <div v-if="preview" class="scope-box">
          <p>命中 {{ preview.matched_count }} 个船次：
            <b>{{ preview.matched.map((m: any) => `${m.ship_name}/${m.voyage_no}`).join('、') || '无' }}</b>
          </p>
          <p v-for="ex in preview.excluded" :key="`ex-${ex.voyage_id}`" class="excluded-line">
            排除 {{ ex.ship_name }}/{{ ex.voyage_no }}（{{ ex.pass_time }} {{ ex.segment }}）：{{ ex.reasons.join('；') }}
          </p>
        </div>
      </section>

      <section class="panel">
        <h3>② 登记船舶轨迹（船次）</h3>
        <p class="panel-hint">同一船名的两次航行是两条轨迹记录，送达单按船次分别保存。</p>
        <div class="form-grid">
          <label><span>船舶名称</span><input v-model="voyageForm.船舶名称" data-testid="vessel-ship" placeholder="远航号" /></label>
          <label><span>航次号</span><input v-model="voyageForm.航次号" data-testid="vessel-voyage" placeholder="第一航次" /></label>
          <label><span>轨迹时间</span><input v-model="voyageForm.轨迹时间" data-testid="vessel-time" placeholder="2026-12-02 08:20" /></label>
          <label><span>途经航段</span><input v-model="voyageForm.途经航段" data-testid="vessel-segment" placeholder="X6" /></label>
        </div>
        <div class="page-actions">
          <button class="btn primary" data-testid="btn-register-voyage" type="button" :disabled="busy" @click="registerVoyage">登记船次轨迹</button>
        </div>
      </section>
    </div>

    <!-- 送达单 -->
    <section class="panel">
      <div class="panel-head-row">
        <h3>③ 船次通告送达单（按航次保留送达回执）</h3>
        <div class="filter-tabs">
          <button v-for="opt in deliveryFilters" :key="opt.value" class="tab" :class="{ active: deliveryStatus === opt.value }"
            type="button" @click="deliveryStatus = opt.value">
            {{ opt.label }}
          </button>
        </div>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>送达单号</th><th>船舶/航次</th><th>航段/通过时间</th><th>范围</th>
              <th>状态</th><th>签收回执</th><th>回写待办</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="d in filteredDeliveries" :key="d.id" :data-testid="`delivery-row-${d.id}`" :data-status="d.status">
              <td>{{ d.送达单号 }}</td>
              <td>{{ d.船舶名称 }}<br /><span class="muted">{{ d.航次号 }}</span></td>
              <td>{{ d.途经航段 }}<br /><span class="muted">{{ d.通过时间 }}</span></td>
              <td>{{ d.有效期范围 }}</td>
              <td><span class="status-pill" :class="d.status === '已签收' ? 'pill-ok' : 'pill-wait'">{{ d.status }}</span></td>
              <td>
                <template v-if="d.签收回执号">
                  {{ d.签收回执号 }}<br /><span class="muted">{{ d.签收人 }} · {{ d.签收时间 }}</span>
                </template>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <span v-if="d.writeback?.status === '已完成'" class="pill pill-ok">已回写</span>
                <span v-else class="muted">待签收后回写</span>
              </td>
              <td class="row-actions">
                <button class="link" :data-testid="`delivery-sign-${d.id}`" type="button" :disabled="busy" @click="signDelivery(d)">确认签收</button>
                <button class="link" :data-testid="`delivery-detour-${d.id}`" type="button" :disabled="busy" @click="detourConfirm(d)">改道确认</button>
              </td>
            </tr>
            <tr v-if="!filteredDeliveries.length">
              <td colspan="8" class="empty-state">暂无符合筛选的送达单，可先在上方配置范围并批量补送。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <div class="console-grid">
      <!-- 改道单 -->
      <section class="panel">
        <h3>④ 改道单（旧改单确认 / 合法取消）</h3>
        <div class="form-grid">
          <label><span>船舶</span><input v-model="detourForm.船舶名称" placeholder="远航号" /></label>
          <label><span>航次号</span><input v-model="detourForm.航次号" placeholder="第一航次" /></label>
          <label><span>原航段</span><input v-model="detourForm.原航段" placeholder="X6" /></label>
          <label><span>改道航段</span><input v-model="detourForm.改道航段" placeholder="X8" /></label>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" :disabled="busy" @click="registerDetour">登记改道单</button>
        </div>
        <div class="table-scroll">
          <table class="data-table compact">
            <thead><tr><th>改道单号</th><th>船/航次</th><th>路由</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>
              <tr v-for="g in state.detours ?? []" :key="g.id" :data-testid="`detour-row-${g.id}`">
                <td>{{ g.改道单号 }}</td>
                <td>{{ g.船舶名称 }}<br /><span class="muted">{{ g.航次号 }}</span></td>
                <td>{{ g.原航段 }} → {{ g.改道航段 }}</td>
                <td><span class="status-pill" :class="detourPill(g.status)">{{ g.status }}</span></td>
                <td class="row-actions">
                  <button class="link" :data-testid="`detour-confirm-${g.id}`" type="button" :disabled="busy || g.status === '已接受'" @click="confirmDetour(g)">确认改道</button>
                  <button class="link danger" :data-testid="`detour-cancel-${g.id}`" type="button" :disabled="busy || g.status === '已取消'" @click="cancelDetour(g)">取消改道</button>
                </td>
              </tr>
              <tr v-if="!(state.detours ?? []).length"><td colspan="5" class="empty-state">暂无改道单</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- X8 时段 -->
      <section class="panel">
        <h3>⑤ X8 备用通行时段（可先占，通行需核查）</h3>
        <div class="form-grid">
          <label><span>航段</span><input v-model="slotForm.航段" placeholder="X8" /></label>
          <label><span>船舶</span><input v-model="slotForm.船舶名称" placeholder="远航号" /></label>
          <label><span>航次号</span><input v-model="slotForm.航次号" placeholder="第一航次" /></label>
          <label><span>时段</span><input v-model="slotWindow" placeholder="09:00-09:30" /></label>
        </div>
        <div class="page-actions">
          <button class="btn primary" data-testid="btn-apply-slot" type="button" :disabled="busy" @click="applySlot">申请并先占时段</button>
        </div>
        <div class="table-scroll">
          <table class="data-table compact">
            <thead><tr><th>时段编号</th><th>船/航次</th><th>窗口</th><th>状态</th><th>核查/放行</th></tr></thead>
            <tbody>
              <tr v-for="s in state.slots ?? []" :key="s.id" :data-testid="`slot-row-${s.id}`">
                <td>{{ s.时段编号 }}</td>
                <td>{{ s.船舶名称 }}<br /><span class="muted">{{ s.航次号 }} · {{ s.航段 }}</span></td>
                <td>{{ s.开始时间 || '—' }}~{{ s.结束时间 || '—' }}</td>
                <td><span class="status-pill" :class="slotPill(s.status)">{{ s.status }}</span></td>
                <td class="row-actions">
                  <button class="link" :data-testid="`slot-check-${s.id}`" type="button" :disabled="busy" @click="checkSlot(s)">现场核查</button>
                  <button class="link" :data-testid="`slot-pass-${s.id}`" type="button" :disabled="busy" @click="passSlot(s)">放行通行</button>
                  <button class="link danger" type="button" :disabled="busy" @click="releaseSlot(s)">释放</button>
                </td>
              </tr>
              <tr v-if="!(state.slots ?? []).length"><td colspan="5" class="empty-state">暂无 X8 备用时段</td></tr>
            </tbody>
          </table>
        </div>
        <div v-for="(v, sid) in verdicts" :key="sid" class="verdict" :class="v.can_use ? 'verdict-ok' : 'verdict-wait'">
          <b>时段 #{{ sid }} 现场核查：{{ v.verdict }}</b>
          <ul>
            <li>时段已占用：{{ v.checks.slot_occupied ? '是' : '否' }}；改道已接受：{{ v.checks.detour_accepted ? `是（${v.checks.detour_no ?? ''}）` : '否' }}</li>
            <li>原 X6 资格已实际撤销：{{ v.checks.x6_qualification_revoked ? '是' : `否（待办状态：${v.checks.x6_todo_status ?? '无'}）` }}</li>
            <li v-for="r in v.reasons" :key="r">{{ r }}</li>
          </ul>
        </div>
      </section>
    </div>

    <!-- 通告待办 -->
    <section class="panel">
      <h3>⑥ 通告待办（送达结果回写 / 原 X6 资格办理）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>待办编号</th><th>类型</th><th>标题</th><th>船/航次/航段</th><th>状态</th><th>资格状态</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="t in state.todos ?? []" :key="t.id" :data-testid="`todo-row-${t.id}`">
              <td>{{ t.待办编号 || `TODO#${t.id}` }}</td>
              <td>{{ t.待办类型 }}</td>
              <td>{{ t.标题 }}<br v-if="t.结果" /><span v-if="t.结果" class="muted">{{ t.结果 }}</span></td>
              <td>{{ t.船舶名称 || '—' }} / {{ t.航次号 || '—' }} / {{ t.航段 || '—' }}</td>
              <td><span class="status-pill" :class="todoPill(t.status)">{{ t.status }}</span></td>
              <td>{{ t.资格状态 ?? '—' }}</td>
              <td class="row-actions">
                <button class="link" :data-testid="`todo-continue-${t.id}`" type="button" :disabled="busy || t.status === '已完成' || t.status === '已撤销'" @click="continueTodo(t)">继续办理</button>
                <button class="link" :data-testid="`todo-complete-${t.id}`" type="button" :disabled="busy || t.status === '已完成' || t.status === '已撤销'" @click="completeTodo(t)">办结</button>
                <button class="link danger" :data-testid="`todo-revoke-x6-${t.id}`" type="button" :disabled="busy || t.status === '已撤销'" @click="revokeX6(t)">撤销X6资格</button>
              </td>
            </tr>
            <tr v-if="!(state.todos ?? []).length"><td colspan="7" class="empty-state">暂无通告待办</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { createEntry } from '@/api/backend-service'
import { request } from '@/api/client'

type AnyRecord = Record<string, any>

const state = ref<AnyRecord>({})
const loading = ref(false)
const busy = ref(false)
const banner = ref<{ ok: boolean; text: string } | null>(null)
const preview = ref<AnyRecord | null>(null)
const verdicts = ref<Record<number, AnyRecord>>({})
const deliveryStatus = ref('')

const config = ref<Record<string, string>>({
  notice_code: 'H8',
  适用航段: 'X6',
  有效期起: '08:00',
  有效期止: '10:00',
})
const voyageForm = ref<Record<string, string>>({
  船舶名称: '远航号',
  航次号: '第一航次',
  轨迹时间: '2026-12-02 08:20',
  途经航段: 'X6',
})
const detourForm = ref<Record<string, string>>({
  船舶名称: '远航号',
  航次号: '第一航次',
  原航段: 'X6',
  改道航段: 'X8',
})
const slotForm = ref<Record<string, string>>({
  航段: 'X8',
  船舶名称: '远航号',
  航次号: '第一航次',
})
const slotWindow = ref('09:00-09:30')

const deliveryFilters = [
  { value: '', label: '全部' },
  { value: '待签收', label: '待签收' },
  { value: '已签收', label: '已签收' },
]

const summary = computed<AnyRecord>(() => state.value.summary ?? {})
const filteredDeliveries = computed<AnyRecord[]>(() => {
  const items = state.value.deliveries ?? []
  if (!deliveryStatus.value) return items
  return items.filter((d: AnyRecord) => d.status === deliveryStatus.value)
})

function showBanner(ok: boolean, text: string) {
  banner.value = { ok, text }
}

async function postJson(path: string, body: AnyRecord = {}): Promise<AnyRecord> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return await response.json()
}

async function getJson(path: string): Promise<AnyRecord> {
  const response = await request(path)
  return await response.json()
}

async function loadState() {
  loading.value = true
  try {
    state.value = await getJson('/api/correction/state')
  } catch (error) {
    showBanner(false, error instanceof Error ? error.message : '工作台数据读取失败')
  } finally {
    loading.value = false
  }
}

async function runAction(label: string, fn: () => Promise<AnyRecord>) {
  busy.value = true
  try {
    const result = await fn()
    showBanner(Boolean(result.ok), result.message || `${label}已处理`)
    await loadState()
  } catch (error) {
    showBanner(false, error instanceof Error ? error.message : `${label}失败`)
  } finally {
    busy.value = false
  }
}

async function batchSend() {
  const body: AnyRecord = { ...config.value }
  await runAction('批量补送', () => postJson('/api/correction/send', body))
}

async function previewScope() {
  busy.value = true
  try {
    preview.value = await postJson('/api/correction/scope-preview', { ...config.value })
    showBanner(preview.value.ok !== false,
      `范围预览：命中 ${preview.value.matched_count ?? 0} 个船次，排除 ${preview.value.excluded_count ?? 0} 笔`)
  } catch (error) {
    showBanner(false, error instanceof Error ? error.message : '范围预览失败')
  } finally {
    busy.value = false
  }
}

async function registerVoyage() {
  await runAction('登记船次', async () => {
    const result = await createEntry('vessel', { ...voyageForm.value })
    return { ok: result.ok, message: result.message }
  })
}

async function signDelivery(d: AnyRecord) {
  await runAction(`签收 ${d.送达单号}`, () =>
    postJson(`/api/correction/deliveries/${d.id}/sign`, { signer: '船务人员' }))
}

async function detourConfirm(d: AnyRecord) {
  await runAction(`改道确认 ${d.送达单号}`, () =>
    postJson(`/api/correction/deliveries/${d.id}/detour-confirm`, { signer: '船务人员' }))
}

async function registerDetour() {
  await runAction('登记改道单', () => postJson('/api/correction/detours', { ...detourForm.value }))
}

async function confirmDetour(g: AnyRecord) {
  await runAction(`确认改道 ${g.改道单号}`, () =>
    postJson(`/api/correction/detours/${g.id}/confirm`, {}))
}

async function cancelDetour(g: AnyRecord) {
  await runAction(`取消改道 ${g.改道单号}`, () =>
    postJson(`/api/correction/detours/${g.id}/cancel`, { reason: '船务人员取消已合法办成的原改道' }))
}

async function applySlot() {
  const [start, end] = slotWindow.value.split(/[~～-]/).map((part) => part.trim())
  await runAction('申请 X8 时段', () =>
    postJson('/api/correction/slots/apply', { ...slotForm.value, 开始时间: start || '', 结束时间: end || '' }))
}

async function checkSlot(s: AnyRecord) {
  busy.value = true
  try {
    const result = await getJson(`/api/correction/slots/${s.id}/eligibility`)
    verdicts.value = { ...verdicts.value, [s.id]: result.eligibility }
    showBanner(result.eligibility.can_use, result.message)
  } catch (error) {
    showBanner(false, error instanceof Error ? error.message : '现场核查失败')
  } finally {
    busy.value = false
  }
}

async function passSlot(s: AnyRecord) {
  await runAction(`放行时段 ${s.时段编号}`, () =>
    postJson(`/api/correction/slots/${s.id}/pass`, { operator: '现场核查员' }))
}

async function releaseSlot(s: AnyRecord) {
  await runAction(`释放时段 ${s.时段编号}`, () =>
    postJson(`/api/correction/slots/${s.id}/release`, {}))
}

async function continueTodo(t: AnyRecord) {
  await runAction(`继续办理 ${t.待办编号 ?? t.id}`, () =>
    postJson(`/api/correction/todos/${t.id}/continue`, {}))
}

async function completeTodo(t: AnyRecord) {
  await runAction(`办结 ${t.待办编号 ?? t.id}`, () =>
    postJson(`/api/correction/todos/${t.id}/complete`, {}))
}

async function revokeX6(t: AnyRecord) {
  await runAction(`撤销 X6 资格 ${t.待办编号 ?? t.id}`, () =>
    postJson(`/api/correction/todos/${t.id}/revoke-x6`, { operator: '通告值班员' }))
}

function detourPill(status: string) {
  if (status === '已接受') return 'pill-ok'
  if (status === '已取消') return 'pill-err'
  return 'pill-wait'
}

function slotPill(status: string) {
  if (status === '已通行') return 'pill-ok'
  if (status === '已释放') return 'pill-err'
  return 'pill-wait'
}

function todoPill(status: string) {
  if (status === '已完成') return 'pill-ok'
  if (status === '已撤销') return 'pill-err'
  if (status === '处理中') return 'pill-info'
  return 'pill-wait'
}

onMounted(loadState)
</script>

<style scoped>
.correction-console .panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.correction-console h3 {
  margin: 0 0 10px;
  font-size: 15px;
}
.console-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.console-grid .panel {
  margin-bottom: 0;
}
@media (max-width: 1100px) {
  .console-grid { grid-template-columns: 1fr; }
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 10px;
}
.form-grid label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.form-grid input {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 7px 9px;
  font-size: 13px;
}
.panel-hint { font-size: 12px; color: var(--muted); margin: 0 0 10px; }
.panel-head-row { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.filter-tabs { display: flex; gap: 6px; }
.tab {
  border: 1px solid var(--border);
  background: #fff;
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12px;
  cursor: pointer;
}
.tab.active { background: var(--brand); border-color: var(--brand); color: #fff; }
.compact th, .compact td { padding: 6px 8px; font-size: 12px; }
.muted { color: var(--muted); font-size: 12px; }
.danger { color: #b42318; }
.banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 12px;
  font-size: 13px;
}
.banner-ok { background: #ecfdf3; border: 1px solid #abefc6; color: #067647; }
.banner-err { background: #fef3f2; border: 1px solid #fecdca; color: #b42318; }
.banner-close { border: none; background: transparent; font-size: 18px; cursor: pointer; color: inherit; }
.status-pill, .pill {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.pill-ok { background: #ecfdf3; color: #067647; }
.pill-wait { background: #fffaeb; color: #b54708; }
.pill-err { background: #fef3f2; color: #b42318; }
.pill-info { background: #eff8ff; color: #175cd3; }
.scope-box {
  margin-top: 8px;
  border-top: 1px dashed var(--border);
  padding-top: 8px;
  font-size: 12px;
}
.excluded-line { color: #b54708; margin: 4px 0; }
.verdict {
  margin-top: 10px;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 12px;
}
.verdict ul { margin: 6px 0 0; padding-left: 18px; }
.verdict-ok { background: #ecfdf3; border: 1px solid #abefc6; color: #067647; }
.verdict-wait { background: #fffaeb; border: 1px solid #fedf89; color: #b54708; }
</style>
