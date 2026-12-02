import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

// 操作人放在查询参数/请求体里：HTTP 头只能是 latin-1，中文角色名不能塞进 X-Actor。
function withActor(path: string, actor?: string): string {
  if (!actor) return path
  const sep = path.includes('?') ? '&' : '?'
  return `${path}${sep}actor=${encodeURIComponent(actor)}`
}

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
  actor?: string,
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(withActor(`/api/${key}?${query}`, actor))
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function getEntry(key: string, id: number, actor?: string): Promise<EntryRow> {
  const response = await request(withActor(`/api/${key}/${id}`, actor))
  if (!response.ok) throw new Error('业务记录读取失败')
  return (await response.json()) as EntryRow
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
  actor?: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values, actor }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  actor?: string,
  extra: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, actor, extra }),
  })
  return await response.json()
}

export type WorkbenchHandover = {
  交接单: EntryRow
  当前装备状态: {
    装备名称: string
    实际保管人: string
    保管状态: string
    保管地点: string
    status: string
  }
  本次检修凭据: EntryRow | null
  原归还凭据: EntryRow | null
  下一步: string
  可执行动作: string[]
}

export type WorkbenchPayload = {
  actor: string
  交接: WorkbenchHandover[]
  开巡相关记录: EntryRow[]
}

export type WorkbenchTrace = {
  交接单: EntryRow
  装备: EntryRow | null
  保管核查: {
    装备名称: string
    实际保管人: string
    保管状态: string
    保管地点: string
    结论: string
  }
  原装备归还凭据: EntryRow[]
  检修凭据: EntryRow[]
  下一步: string
}

export async function loadPatrolWorkbench(actor: string): Promise<WorkbenchPayload> {
  const response = await request(`/api/patrol-workbench?actor=${encodeURIComponent(actor)}`)
  if (!response.ok) throw new Error('巡护工作台读取失败')
  return (await response.json()) as WorkbenchPayload
}

export async function traceHandover(id: number, actor: string): Promise<WorkbenchTrace> {
  const response = await request(
    `/api/patrol-workbench/${id}/trace?actor=${encodeURIComponent(actor)}`,
  )
  if (!response.ok) throw new Error('交接单回查失败')
  return (await response.json()) as WorkbenchTrace
}

export async function runHandoverAction(
  id: number,
  action: string,
  actor: string,
): Promise<ActionResult> {
  const response = await request(`/api/patrol-workbench/${id}/${encodeURIComponent(action)}`, {
    method: 'POST',
    body: JSON.stringify({ action, actor }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
