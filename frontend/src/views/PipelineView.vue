<template>
  <div class="space-y-4">
    <!-- Header / health -->
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
      <h1 class="text-xl font-bold">Pipeline</h1>
      <span v-if="data" class="text-sm px-2 py-0.5 rounded" :class="health.class">{{ health.label }}</span>
      <span v-if="data" class="text-sm text-gray-400">
        <b class="text-white">{{ data.new_1h }}</b> new in / <b class="text-white">{{ data.finished_1h }}</b> valued in the last hour
        · AI ${{ data.cost_24h.toFixed(2) }} / 24h
        <span v-if="data.errors_24h"> · <span class="text-red-400">{{ data.errors_24h }} errors / 24h</span></span>
      </span>
      <span class="ml-auto text-xs text-gray-500">refreshes every 10s · {{ updatedLabel }}</span>
    </div>
    <div v-if="error" class="text-red-400 text-sm">{{ error }}</div>

    <!-- Stage flow -->
    <div v-if="data" class="flex flex-wrap items-stretch gap-2">
      <template v-for="(s, i) in flow" :key="s.stage">
        <button @click="select(s.stage)"
                class="flex-1 min-w-[130px] text-left rounded-lg border p-3 transition-colors"
                :class="selected === s.stage ? 'border-blue-500 bg-blue-600/15' : 'border-gray-800 bg-[#2C2C2E] hover:border-gray-600'">
          <div class="text-xs uppercase tracking-wide text-gray-400">{{ stageTitle(s.stage) }}</div>
          <div class="text-2xl font-bold" :class="s.count && s.service ? 'text-white' : 'text-gray-300'">{{ s.count }}</div>
          <div class="text-[11px] text-gray-500 leading-tight">
            <template v-if="s.service">
              next: {{ s.service }}
              <span v-if="s.oldest_wait_s !== null"> · oldest {{ dur(s.oldest_wait_s) }}</span>
            </template>
            <template v-else>{{ stageHint(s.stage) }}</template>
          </div>
        </button>
        <div v-if="i < flow.length - 1" class="hidden lg:flex items-center text-gray-600">→</div>
      </template>
      <div class="w-full lg:w-auto flex gap-2">
        <button v-for="s in side" :key="s.stage" @click="select(s.stage)"
                class="flex-1 lg:w-[120px] text-left rounded-lg border p-3"
                :class="selected === s.stage ? 'border-blue-500 bg-blue-600/15' : 'border-gray-800 bg-[#232325] hover:border-gray-600'">
          <div class="text-xs uppercase tracking-wide" :class="s.stage === 'failed' && s.count ? 'text-red-400' : 'text-gray-500'">{{ stageTitle(s.stage) }}</div>
          <div class="text-xl font-bold text-gray-300">{{ s.count }}</div>
        </button>
      </div>
    </div>

    <div class="grid grid-cols-1 xl:grid-cols-3 gap-4">
      <!-- Selected stage list -->
      <section class="xl:col-span-2 bg-[#2C2C2E] rounded-lg border border-gray-800">
        <div class="px-4 py-3 border-b border-gray-800 flex items-center gap-2">
          <div class="font-semibold">{{ stageTitle(selected) }}</div>
          <div class="text-xs text-gray-500">{{ listHint }}</div>
        </div>
        <div v-if="data && !data.items.length" class="px-4 py-10 text-center text-gray-500 text-sm">
          Nothing here{{ waitingStages.includes(selected) ? ' — this stage is caught up.' : '.' }}
        </div>
        <div v-else class="divide-y divide-gray-800 max-h-[70vh] overflow-y-auto">
          <div v-for="(it, idx) in data?.items || []" :key="it.id" class="px-4 py-2.5 flex gap-3 items-start">
            <div class="w-6 text-xs text-gray-500 pt-1 text-right shrink-0">{{ waitingStages.includes(selected) ? idx + 1 : '' }}</div>
            <img v-if="it.thumb" :src="it.thumb" referrerpolicy="no-referrer" loading="lazy" class="w-12 h-12 object-cover rounded shrink-0 bg-black" />
            <div class="w-12 h-12 rounded bg-gray-800 shrink-0" v-else></div>
            <div class="min-w-0 flex-1">
              <div class="flex items-baseline gap-2">
                <a :href="it.url" target="_blank" rel="noopener" class="text-sm text-white truncate hover:underline">{{ it.catalog_label || it.title }}</a>
                <span class="text-sm text-gray-300 shrink-0">{{ money(it.asking_price) }}</span>
              </div>
              <div class="text-xs text-gray-400 truncate" v-if="it.catalog_label">{{ it.title }}</div>
              <div class="text-xs text-gray-500 truncate" v-if="it.priority_reason">{{ it.priority_reason }}</div>
              <div class="text-xs text-red-400 truncate" v-if="it.last_error">⚠ {{ it.last_error }}</div>
            </div>
            <div class="text-right shrink-0 text-xs space-y-0.5">
              <div v-if="it.priority" class="inline-block px-1.5 py-0.5 rounded" :class="prioClass(it.priority)">p{{ it.priority }}</div>
              <div v-if="it.est_profit !== null && selected === 'judged'" :class="Number(it.est_profit) > 0 ? 'text-green-400' : 'text-red-400'">
                {{ Number(it.est_profit) >= 0 ? '+' : '−' }}${{ Math.abs(Math.round(Number(it.est_profit))) }}
              </div>
              <div class="text-gray-500">{{ it.waiting_s !== null ? (waitingStages.includes(selected) ? 'waiting ' : '') + dur(it.waiting_s) + (waitingStages.includes(selected) ? '' : ' ago') : '' }}</div>
              <div v-if="it.claimed_by" class="text-blue-400">⚙ {{ it.claimed_by }}</div>
            </div>
          </div>
        </div>
      </section>

      <div class="space-y-4">
        <!-- Services -->
        <section class="bg-[#2C2C2E] rounded-lg border border-gray-800">
          <div class="px-4 py-3 border-b border-gray-800 font-semibold">Services</div>
          <div class="divide-y divide-gray-800">
            <div v-for="s in data?.services || []" :key="s.service" class="px-4 py-2.5 text-sm">
              <div class="flex items-center gap-2">
                <span class="w-2 h-2 rounded-full" :class="s.online ? (busy(s.state) ? 'bg-green-400 animate-pulse' : 'bg-green-600') : 'bg-red-500'"></span>
                <span class="capitalize font-medium">{{ s.service }}</span>
                <span class="text-xs text-gray-400">{{ s.online ? s.state : 'offline' }}</span>
                <span class="ml-auto text-xs text-gray-500">{{ s.done_1h }}/h · {{ s.done_24h }}/24h</span>
              </div>
              <div class="text-xs text-gray-500 truncate pl-4" :title="s.detail">{{ s.detail }}</div>
            </div>
          </div>
        </section>

        <!-- Upcoming searches -->
        <section class="bg-[#2C2C2E] rounded-lg border border-gray-800">
          <div class="px-4 py-3 border-b border-gray-800 font-semibold">Next searches</div>
          <div class="divide-y divide-gray-800 text-sm">
            <div v-for="u in data?.upcoming_searches || []" :key="u.name" class="px-4 py-1.5 flex gap-2">
              <span class="truncate">{{ u.name }}</span>
              <span v-if="u.failures" class="text-red-400 text-xs">{{ u.failures }} fails</span>
              <span class="ml-auto text-xs text-gray-500 shrink-0">
                last {{ u.last_new ?? '–' }} new/{{ u.last_cards ?? '–' }} ·
                {{ u.due_in_s <= 0 ? 'due now' : 'in ' + dur(u.due_in_s) }}
              </span>
            </div>
          </div>
        </section>
      </div>
    </div>

    <!-- Activity -->
    <section class="bg-[#2C2C2E] rounded-lg border border-gray-800">
      <div class="px-4 py-3 border-b border-gray-800 font-semibold">Recent activity</div>
      <div class="divide-y divide-gray-800 text-sm max-h-[50vh] overflow-y-auto">
        <div v-for="(e, i) in data?.events || []" :key="i" class="px-4 py-1.5 flex gap-3 items-baseline">
          <span class="text-xs text-gray-500 w-16 shrink-0">{{ ago(e.at) }}</span>
          <span class="text-xs w-20 shrink-0 capitalize" :class="e.event === 'error' ? 'text-red-400' : 'text-gray-400'">{{ e.service }}</span>
          <span class="truncate flex-1" :class="e.event === 'error' ? 'text-red-300' : 'text-gray-200'">
            {{ eventText(e) }}
          </span>
          <span class="text-xs text-gray-500 shrink-0">
            <template v-if="e.duration_ms">{{ (e.duration_ms / 1000).toFixed(1) }}s</template>
            <template v-if="e.cost_usd"> · ${{ e.cost_usd.toFixed(4) }}</template>
          </span>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { fetchPipeline, type PipelineData, type PipelineStage } from '@/services/gearApi'

const REFRESH_MS = 10_000
const data = ref<PipelineData | null>(null)
const selected = ref<PipelineStage>('queued')
const error = ref('')
const lastUpdated = ref<number | null>(null)
const now = ref(Date.now())

const waitingStages: PipelineStage[] = ['raw', 'queued', 'enriched', 'identified']
const flow = computed(() => (data.value?.stages || []).filter(s => [...waitingStages, 'judged'].includes(s.stage)))
const side = computed(() => (data.value?.stages || []).filter(s => s.stage === 'skipped' || s.stage === 'failed'))

const TITLES: Record<string, string> = {
  raw: 'New (to triage)', queued: 'To enrich', enriched: 'To identify', identified: 'To value',
  judged: 'Judged', skipped: 'Skipped', failed: 'Failed',
}
const stageTitle = (s: string) => TITLES[s] || s
const stageHint = (s: string) => (s === 'judged' ? 'done → Deals page' : '')
const listHint = computed(() => {
  if (waitingStages.includes(selected.value)) return 'in the order they will be processed (highest priority first)'
  if (selected.value === 'skipped') return 'most recent first — low priority or not snow gear'
  if (selected.value === 'failed') return 'gave up after 3 errors'
  return 'most recently judged first'
})

const health = computed(() => {
  const d = data.value
  if (!d) return { label: '', class: '' }
  if (!d.services.some(s => s.online)) return { label: 'Worker offline', class: 'bg-red-800 text-red-100' }
  if (d.backlog === 0) return { label: 'Caught up', class: 'bg-green-800 text-green-100' }
  if (d.finished_1h >= d.new_1h) return { label: `Draining · ${d.backlog} waiting`, class: 'bg-green-800/70 text-green-100' }
  return { label: `Falling behind · ${d.backlog} waiting`, class: 'bg-yellow-800 text-yellow-100' }
})

const busy = (state: string) => !['idle', 'paused', 'sleeping', 'yielding', 'disabled'].includes(state)
const prioClass = (p: number) =>
  p >= 70 ? 'bg-green-800 text-green-100' : p >= 50 ? 'bg-lime-800 text-lime-100' : p >= 35 ? 'bg-gray-700 text-gray-200' : 'bg-gray-800 text-gray-400'

const eventText = (e: PipelineData['events'][number]) => {
  if (e.event === 'scrape') return `searched ${e.title} — ${e.detail.cards ?? '?'} cards, ${e.detail.new ?? 0} new`
  if (e.event === 'advance') return `${e.stage_from} → ${e.stage_to}: ${e.title}`
  if (e.event === 'alert') return `📱 alert sent: ${e.detail.title || e.title}`
  if (e.event === 'error') return `error on ${e.title}: ${e.error}`
  if (e.event === 'requeue') return `re-queued ${e.title} (${e.detail.reason || ''})`
  return `${e.event}: ${e.title}`
}

const money = (v: string | null) => (v === null ? '' : `$${Math.round(Number(v)).toLocaleString()}`)
const dur = (s: number) => {
  if (s < 60) return `${Math.max(0, Math.round(s))}s`
  if (s < 3600) return `${Math.round(s / 60)}m`
  if (s < 86400) return `${Math.round(s / 3600)}h`
  return `${Math.round(s / 86400)}d`
}
const ago = (iso: string) => dur((now.value - new Date(iso).getTime()) / 1000)
const updatedLabel = computed(() => (lastUpdated.value ? `updated ${dur((now.value - lastUpdated.value) / 1000)} ago` : ''))

async function load() {
  try {
    data.value = await fetchPipeline(selected.value, 100)
    error.value = ''
    lastUpdated.value = Date.now()
  } catch (e: any) {
    error.value = e?.response?.status === 401 ? 'Session expired — please log in again.' : `Could not load: ${e?.message || e}`
  }
}
function select(s: PipelineStage) {
  selected.value = s
  load()
}

let t1: number | undefined
let t2: number | undefined
onMounted(() => {
  load()
  t1 = window.setInterval(load, REFRESH_MS)
  t2 = window.setInterval(() => (now.value = Date.now()), 1000)
})
onUnmounted(() => {
  window.clearInterval(t1)
  window.clearInterval(t2)
})
</script>
