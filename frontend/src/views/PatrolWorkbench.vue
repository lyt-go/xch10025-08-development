<template>
  <section class="page" data-testid="patrol-workbench">
    <header class="page-head">
      <div>
        <h2>巡护工作台</h2>
        <p class="page-desc">
          接班巡护从原交接单接领装备：先看清当前实际保管人和本次检修凭据，再确认领用、登记开巡。
          没有当次检修通过凭据的装备不能开巡。
        </p>
      </div>
      <div class="page-actions">
        <select v-model="actor" class="role-select" data-testid="wb-actor">
          <option v-for="r in availableRoles" :key="r" :value="r">{{ r }}</option>
        </select>
        <button class="btn" type="button" data-testid="wb-refresh" @click="reload">刷新</button>
      </div>
    </header>

    <p v-if="errorMessage" role="alert" class="error-text" data-testid="wb-error">{{ errorMessage }}</p>
    <p v-if="lastMessage" class="ok-text" data-testid="wb-message">{{ lastMessage }}</p>

    <div v-if="loading" class="empty-state">正在读取交接单…</div>

    <article
      v-for="item in handovers"
      :key="item.交接单.id"
      class="handover-card"
      :data-testid="`ho-${item.交接单.id}`"
    >
      <header class="card-head">
        <div>
          <h3>{{ item.交接单.交接单号 }} · {{ item.交接单.巡护班次 }}</h3>
          <p class="card-sub">
            接班人 {{ item.交接单.接班人 }}　原装备 {{ item.交接单.原装备 }}　备用件 {{ item.交接单.备用装备 }}
          </p>
        </div>
        <span class="status-badge" :class="`status-${item.交接单.status}`">{{ item.交接单.status }}</span>
      </header>

      <div class="custody-grid">
        <div class="custody-cell">
          <span class="cell-label">当前装备</span>
          <strong>{{ item.当前装备状态.装备名称 }}</strong>
        </div>
        <div class="custody-cell">
          <span class="cell-label">实际保管人</span>
          <strong data-testid="wb-holder">{{ item.当前装备状态.实际保管人 || '—' }}</strong>
        </div>
        <div class="custody-cell">
          <span class="cell-label">保管状态</span>
          <strong data-testid="wb-custody">{{ item.当前装备状态.保管状态 || '—' }}</strong>
        </div>
        <div class="custody-cell">
          <span class="cell-label">保管地点</span>
          <strong>{{ item.当前装备状态.保管地点 || '—' }}</strong>
        </div>
        <div class="custody-cell">
          <span class="cell-label">本次检修</span>
          <strong data-testid="wb-inspection">
            {{ item.本次检修凭据 ? `${item.本次检修凭据.检修结论}（${item.本次检修凭据.检修单号}）` : '尚无凭据' }}
          </strong>
        </div>
        <div class="custody-cell">
          <span class="cell-label">原归还凭据</span>
          <strong>{{ item.原归还凭据 ? `${item.原归还凭据.归还单号}（${item.原归还凭据.status}）` : '无' }}</strong>
        </div>
      </div>

      <p class="next-step" data-testid="wb-next">下一步：{{ item.下一步 }}</p>

      <div class="card-actions">
        <button
          v-for="action in item.可执行动作"
          :key="action"
          class="btn"
          :class="{ primary: action === '开巡确认' }"
          type="button"
          :data-testid="`wb-action-${item.交接单.id}-${action}`"
          @click="runAction(item.交接单.id, action)"
        >
          {{ action }}
        </button>
        <button
          class="btn ghost"
          type="button"
          :data-testid="`wb-trace-${item.交接单.id}`"
          @click="trace(item.交接单.id)"
        >
          回查原交接单
        </button>
        <span class="card-actions-hint">以「{{ actor }}」身份办理</span>
      </div>

      <div v-if="traceResult && traceResult.交接单.id === item.交接单.id" class="trace-panel" data-testid="wb-trace-panel">
        <h4>原交接单 {{ traceResult.交接单.交接单号 }} 回查</h4>
        <p>
          保管核查：<strong>{{ traceResult.保管核查.结论 }}</strong>
          （实际保管人 {{ traceResult.保管核查.实际保管人 || '—' }}，
          地点 {{ traceResult.保管核查.保管地点 || '—' }}）
        </p>
        <div class="trace-block">
          <span class="cell-label">原装备归还凭据</span>
          <ul>
            <li v-for="row in traceResult.原装备归还凭据" :key="row.id">
              {{ row.归还单号 }} · {{ row.装备名称 }} · {{ row.status }} · {{ row.归还地点 }} · {{ row.归还时间 }}
            </li>
            <li v-if="!traceResult.原装备归还凭据.length" class="empty-line">没有归还凭据</li>
          </ul>
        </div>
        <div class="trace-block">
          <span class="cell-label">检修凭据（回写本单）</span>
          <ul>
            <li v-for="row in traceResult.检修凭据" :key="row.id">
              {{ row.检修单号 }} · {{ row.装备名称 }} · {{ row.检修结论 }} · {{ row.检修地点 }}
            </li>
            <li v-if="!traceResult.检修凭据.length" class="empty-line">没有检修凭据</li>
          </ul>
        </div>
        <p class="next-step">下一步：{{ traceResult.下一步 }}</p>
      </div>
    </article>

    <p v-if="!loading && !handovers.length" class="empty-state">当前没有待办理的装备交接单。</p>

    <h3 class="section-title">开班相关的巡护记录</h3>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>记录ID</th>
            <th>巡护人员</th>
            <th>巡护日期</th>
            <th>实际使用装备</th>
            <th>原装备归还凭据</th>
            <th>交接单</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in patrolRows" :key="String(row.id)" :data-testid="`wb-patrol-${row.id}`">
            <td>{{ row.id }}</td>
            <td>{{ row.巡护人员 }}</td>
            <td>{{ row.巡护日期 || '—' }}</td>
            <td>{{ row.使用装备 || '—' }}</td>
            <td>{{ row.原装备归还凭据 || '—' }}</td>
            <td>{{ row.交接单号 || '—' }}</td>
            <td>{{ row.status }}</td>
          </tr>
          <tr v-if="!patrolRows.length">
            <td colspan="7" class="empty-state">暂无交接产生的巡护记录</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { inject, onMounted, ref, watch } from 'vue'
import {
  loadPatrolWorkbench,
  runHandoverAction,
  traceHandover,
} from '@/api/backend-service'
import type { WorkbenchHandover, WorkbenchTrace } from '@/api/backend-service'
import { availableRoles } from '@/composables/useWorkbench'

const globalRole = inject<{ value: string } | null>('currentRole', null)
const actor = ref(globalRole?.value || '李雪茹')
const handovers = ref<WorkbenchHandover[]>([])
const patrolRows = ref<Record<string, unknown>[]>([])
const loading = ref(false)
const errorMessage = ref('')
const lastMessage = ref('')
const traceResult = ref<WorkbenchTrace | null>(null)


async function reload() {
  loading.value = true
  errorMessage.value = ''
  try {
    const payload = await loadPatrolWorkbench(actor.value)
    handovers.value = payload.交接
    patrolRows.value = payload.开巡相关记录
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '巡护工作台读取失败'
  } finally {
    loading.value = false
  }
}

async function runAction(id: number, action: string) {
  errorMessage.value = ''
  lastMessage.value = ''
  try {
    const result = await runHandoverAction(id, action, actor.value)
    if (!result.ok) throw new Error(result.message)
    lastMessage.value = result.message
    traceResult.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '办理失败'
  }
}

async function trace(id: number) {
  errorMessage.value = ''
  try {
    traceResult.value = await traceHandover(id, actor.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交接单回查失败'
  }
}

onMounted(reload)
watch(actor, () => {
  traceResult.value = null
  void reload()
})
</script>

<style scoped>
.role-select {
  padding: 6px 10px;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  font-size: 13px;
}
.handover-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 18px;
  margin-bottom: 16px;
}
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.card-head h3 { margin: 0 0 4px; }
.card-sub { margin: 0; color: var(--muted); font-size: 13px; }
.status-badge {
  display: inline-block;
  padding: 3px 10px;
  border-radius: 10px;
  font-size: 12px;
  font-weight: 600;
  background: #e6ede7;
  color: #175849;
  white-space: nowrap;
}
.custody-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
  margin: 14px 0;
}
.custody-cell {
  background: #f6f8fb;
  border-radius: 8px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
}
.cell-label { color: var(--muted); font-size: 12px; }
.next-step {
  background: #fffbea;
  border: 1px solid #f3e2b3;
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 13px;
  margin: 0 0 12px;
}
.card-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.card-actions-hint { color: var(--muted); font-size: 12px; }
.trace-panel {
  margin-top: 14px;
  padding: 12px;
  border: 1px dashed var(--border);
  border-radius: 8px;
  background: #fafbfc;
  font-size: 13px;
}
.trace-panel h4 { margin: 0 0 8px; }
.trace-block { margin: 8px 0; }
.trace-block ul { margin: 4px 0; padding-left: 18px; }
.empty-line { color: var(--muted); }
.section-title { margin: 28px 0 12px; }
.ok-text { color: #166534; }
</style>
