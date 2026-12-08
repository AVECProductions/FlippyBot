// Shared formatting for deal cards / detail panel (Deals + Near Me pages).
import type { Deal, FitResult, Zone } from '@/services/gearApi'

export const HOT_PROFIT = 150
export const HOT_CONFIDENCE = 60

export const money = (v: string | number | null | undefined) =>
  v === null || v === undefined || v === '' ? '—' : `$${Math.round(Number(v)).toLocaleString()}`

export const fmtProfit = (v: string | null) => {
  if (v === null) return '—'
  const n = Math.round(Number(v))
  return `${n >= 0 ? '+' : '−'}$${Math.abs(n).toLocaleString()}`
}

export const fitLabel = (f: FitResult) => {
  const who = f.profile === 'Me' ? 'you' : f.profile
  const base = { fit: `Fits ${who}`, close: `Close fit for ${who}`, no: `Doesn't fit ${who}`, unknown: `Size unknown for ${who}` }[f.status]
  return f.wishlist_hits.length ? `★ ${base}` : base
}
export const fitBadgeClass = (f: FitResult) =>
  f.status === 'fit' ? 'bg-emerald-500 text-white' : 'bg-yellow-600/90 text-white'
export const fitPanelClass = (f: FitResult) => ({
  fit: 'bg-emerald-900/30 border-emerald-700/60 text-emerald-100',
  close: 'bg-yellow-900/20 border-yellow-700/50 text-yellow-100',
  no: 'bg-[#2C2C2E] border-gray-800 text-gray-300',
  unknown: 'bg-[#2C2C2E] border-gray-800 text-gray-300',
}[f.status])

export const isHot = (d: Deal) => Number(d.est_profit) >= HOT_PROFIT && (d.confidence || 0) >= HOT_CONFIDENCE
export const profitClass = (d: Deal) => {
  const p = Number(d.est_profit)
  if (p >= HOT_PROFIT) return 'bg-green-600 text-white'
  if (p > 0) return 'bg-green-800 text-green-100'
  return 'bg-red-800 text-red-100'
}
export const gradeClass = (g: string) => ({
  A: 'bg-green-800 text-green-100', B: 'bg-lime-800 text-lime-100',
  C: 'bg-yellow-800 text-yellow-100', D: 'bg-red-800 text-red-100',
}[g] || 'bg-gray-700 text-gray-200')
export const categoryLabel = (c: string) =>
  ({ ski: 'Skis', ski_boot: 'Boots', snowboard: 'Snowboard', bundle: 'Bundle' } as Record<string, string>)[c] || c
export const sizeLabel = (d: Deal) => {
  if (d.size_cm) return `${d.size_cm}cm`
  if (d.boot_mondo) return `Mondo ${Number(d.boot_mondo)}`
  return d.size_text || ''
}
export const includesLabel = (d: Deal) => {
  const i = d.includes || {}
  const parts: string[] = []
  if (i.bindings) parts.push(i.bindings_model ? `bindings (${i.bindings_model})` : 'bindings')
  if (i.boots) parts.push('boots')
  if (i.poles) parts.push('poles')
  if (i.other) parts.push(i.other)
  return parts.join(', ')
}
export const agoFrom = (now: number, iso: string | null) => {
  if (!iso) return ''
  const mins = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000))
  if (mins < 60) return `${mins}m ago`
  if (mins < 1440) return `${Math.round(mins / 60)}h ago`
  return `${Math.round(mins / 1440)}d ago`
}

export const ZONE_LABELS: Record<Zone, string> = {
  home: 'Home', denver: 'Denver trip', mountains: 'Mountains', other: 'Further out', ship: 'Ships', '': '',
}
export const zoneClass = (z: Zone) => ({
  home: 'bg-sky-700 text-sky-50',
  denver: 'bg-violet-800 text-violet-100',
  mountains: 'bg-teal-800 text-teal-100',
  other: 'bg-gray-700 text-gray-200',
  ship: 'bg-gray-700 text-gray-200',
  '': 'bg-gray-700 text-gray-200',
}[z])
