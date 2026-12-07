<template>
  <div class="space-y-4">
    <!-- Pipeline status strip -->
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs sm:text-sm bg-[#2C2C2E] border border-gray-800 rounded-lg px-3 py-2">
      <span class="flex items-center gap-1.5">
        <span class="w-2 h-2 rounded-full" :class="stats?.worker_online ? 'bg-green-500' : 'bg-red-500'"></span>
        <span class="text-gray-300">{{ stats?.worker_online ? 'Worker online' : 'Worker offline' }}</span>
      </span>
      <template v-if="stats">
        <span class="text-gray-400"><b class="text-white">{{ stats.new_24h }}</b> listings / 24h</span>
        <span class="text-gray-400"><b class="text-white">{{ stats.stages.queued || 0 }}</b> queued</span>
        <span class="text-gray-400"><b class="text-white">{{ stats.stages.judged || 0 }}</b> judged</span>
        <span class="text-gray-400"><b class="text-green-400">{{ stats.deals_positive }}</b> profitable</span>
        <span class="text-gray-400"><b class="text-orange-400">{{ stats.deals_hot }}</b> hot</span>
        <span class="text-gray-500 hidden sm:inline">AI ${{ stats.llm_cost_24h.toFixed(2) }} / 24h</span>
      </template>
      <span class="ml-auto text-gray-500">updated {{ lastUpdatedLabel }}</span>
    </div>

    <!-- Filters -->
    <div class="flex flex-wrap items-center gap-2">
      <button
        v-for="c in categories" :key="c.value"
        @click="filters.category = c.value"
        class="px-3 py-1.5 rounded-full text-sm border transition-colors"
        :class="filters.category === c.value
          ? 'bg-blue-600 border-blue-500 text-white'
          : 'bg-[#2C2C2E] border-gray-700 text-gray-300 hover:border-gray-500'"
      >{{ c.label }}</button>

      <div class="flex items-center gap-2 ml-0 sm:ml-2">
        <label class="text-sm text-gray-400">Min profit</label>
        <select v-model.number="filters.min_profit" class="bg-[#2C2C2E] border border-gray-700 rounded px-2 py-1.5 text-sm">
          <option :value="null">any</option>
          <option :value="0">$0+</option>
          <option :value="50">$50+</option>
          <option :value="100">$100+</option>
          <option :value="150">$150+</option>
          <option :value="300">$300+</option>
        </select>
      </div>

      <select v-model="filters.sort" class="bg-[#2C2C2E] border border-gray-700 rounded px-2 py-1.5 text-sm">
        <option value="score">Best deal</option>
        <option value="profit">Highest profit</option>
        <option value="newest">Newest</option>
      </select>

      <select v-model="filters.fits" class="bg-[#2C2C2E] border border-gray-700 rounded px-2 py-1.5 text-sm">
        <option value="">Any size</option>
        <option value="fit">Fits me</option>
        <option value="close">Fits me (incl. close)</option>
      </select>

      <router-link v-if="noProfile" to="/profile" class="text-sm text-blue-400 hover:text-blue-300">
        + Add your sizes to see what fits you
      </router-link>

      <select v-model="filters.show" class="bg-[#2C2C2E] border border-gray-700 rounded px-2 py-1.5 text-sm">
        <option value="active">Active</option>
        <option value="contacted">Contacted</option>
        <option value="bought">Bought</option>
        <option value="dismissed">Dismissed</option>
        <option value="all">All</option>
      </select>
    </div>

    <!-- States -->
    <div v-if="error" class="text-red-400 text-sm">{{ error }}</div>
    <div v-else-if="loading && !deals.length" class="text-gray-400 py-12 text-center">Loading deals…</div>
    <div v-else-if="!deals.length" class="text-gray-400 py-12 text-center">
      No deals match yet. The pipeline is still working through
      <b class="text-white">{{ (stats?.stages.queued || 0) + (stats?.stages.enriched || 0) + (stats?.stages.identified || 0) }}</b>
      listings — check back in a few minutes.
    </div>

    <!-- Deal cards -->
    <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
      <div
        v-for="d in deals" :key="d.id"
        @click="openDetail(d)"
        class="bg-[#2C2C2E] border rounded-lg overflow-hidden cursor-pointer hover:border-gray-500 transition-colors flex flex-col"
        :class="isHot(d) ? 'border-orange-500/70' : 'border-gray-800'"
      >
        <div class="relative aspect-[4/3] bg-black">
          <img v-if="d.photo" :src="d.photo" :alt="d.title" class="w-full h-full object-cover" loading="lazy" referrerpolicy="no-referrer" />
          <span class="absolute top-2 left-2 px-2 py-0.5 rounded text-xs font-semibold"
                :class="profitClass(d)">
            {{ fmtProfit(d.est_profit) }}
          </span>
          <span v-if="isHot(d)" class="absolute top-2 right-2 px-2 py-0.5 rounded text-xs font-semibold bg-orange-500 text-white">HOT</span>
          <span v-if="d.fit && (d.fit.status === 'fit' || d.fit.status === 'close')"
                class="absolute bottom-2 left-2 px-2 py-0.5 rounded text-xs font-semibold"
                :class="fitBadgeClass(d.fit)" :title="d.fit.reasons.join(' · ')">
            {{ fitLabel(d.fit) }}
          </span>
          <span v-if="d.user_action" class="absolute bottom-2 right-2 px-2 py-0.5 rounded text-xs bg-gray-900/80 text-gray-200 capitalize">{{ d.user_action }}</span>
        </div>
        <div class="p-3 flex flex-col gap-1.5 flex-grow">
          <div class="text-sm font-semibold text-white leading-snug line-clamp-2">{{ d.catalog_label || d.title }}</div>
          <div class="text-xs text-gray-400 line-clamp-1">{{ d.title }}</div>
          <div class="flex items-baseline gap-2 mt-1">
            <span class="text-lg font-bold text-white">{{ money(d.asking_price) }}</span>
            <span class="text-xs text-gray-400">→ resale {{ money(d.est_resale_value) }}</span>
          </div>
          <div class="flex flex-wrap gap-1.5 text-[11px]">
            <span class="px-1.5 py-0.5 rounded bg-gray-700 text-gray-200">{{ categoryLabel(d.category) }}</span>
            <span v-if="sizeLabel(d)" class="px-1.5 py-0.5 rounded bg-gray-700 text-gray-200">{{ sizeLabel(d) }}</span>
            <span v-if="d.condition_grade" class="px-1.5 py-0.5 rounded" :class="gradeClass(d.condition_grade)">Cond {{ d.condition_grade }}</span>
            <span class="px-1.5 py-0.5 rounded bg-gray-700 text-gray-200">{{ d.confidence }}% conf</span>
          </div>
          <div class="text-xs text-gray-400 mt-auto pt-1 flex justify-between">
            <span>{{ d.city_text }}<span v-if="d.distance_mi !== null"> · {{ Math.round(d.distance_mi) }} mi</span></span>
            <span>{{ ago(d.posted_at || d.first_seen_at) }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- Detail panel -->
    <div v-if="selected" class="fixed inset-0 z-50 bg-black/70 flex justify-end" @click.self="selected = null">
      <div class="w-full sm:max-w-xl h-full bg-[#1C1C1E] border-l border-gray-800 overflow-y-auto">
        <div class="sticky top-0 bg-[#1C1C1E] border-b border-gray-800 px-4 py-3 flex items-center gap-3 z-10">
          <button @click="selected = null" class="text-gray-400 hover:text-white text-xl leading-none">✕</button>
          <div class="text-sm font-semibold truncate">{{ selected.catalog_label || selected.title }}</div>
          <a :href="selected.url" target="_blank" rel="noopener"
             class="ml-auto shrink-0 px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-sm text-white">Open on FB ↗</a>
        </div>

        <div class="p-4 space-y-4">
          <!-- Photos -->
          <div v-if="detail?.photos?.length" class="flex gap-2 overflow-x-auto pb-1 snap-x">
            <img v-for="(p, i) in detail.photos" :key="i" :src="p" referrerpolicy="no-referrer"
                 class="h-48 sm:h-56 rounded snap-start object-cover shrink-0" loading="lazy" />
          </div>
          <img v-else-if="selected.photo" :src="selected.photo" referrerpolicy="no-referrer" class="w-full rounded" />

          <!-- Money -->
          <div class="grid grid-cols-3 gap-2 text-center">
            <div class="bg-[#2C2C2E] rounded p-2">
              <div class="text-xs text-gray-400">Asking</div>
              <div class="text-lg font-bold">{{ money(selected.asking_price) }}</div>
              <div v-if="selected.original_price" class="text-[11px] text-gray-500 line-through">{{ money(selected.original_price) }}</div>
            </div>
            <div class="bg-[#2C2C2E] rounded p-2">
              <div class="text-xs text-gray-400">Est. resale</div>
              <div class="text-lg font-bold">{{ money(selected.est_resale_value) }}</div>
            </div>
            <div class="bg-[#2C2C2E] rounded p-2">
              <div class="text-xs text-gray-400">Est. profit</div>
              <div class="text-lg font-bold" :class="Number(selected.est_profit) > 0 ? 'text-green-400' : 'text-red-400'">
                {{ fmtProfit(selected.est_profit) }}
              </div>
              <div class="text-[11px] text-gray-500">{{ selected.confidence }}% confidence</div>
            </div>
          </div>

          <!-- Actions -->
          <div class="flex flex-wrap gap-2">
            <button v-for="a in actions" :key="a.value" @click="act(selected, a.value)"
                    class="px-3 py-1.5 rounded text-sm border"
                    :class="selected.user_action === a.value ? a.active : 'border-gray-700 text-gray-300 hover:border-gray-500'">
              {{ a.label }}
            </button>
            <button v-if="selected.user_action" @click="act(selected, '')"
                    class="px-3 py-1.5 rounded text-sm border border-gray-700 text-gray-400 hover:border-gray-500">Clear</button>
          </div>

          <!-- Fit -->
          <div v-if="selected.fit" class="rounded p-3 text-sm border" :class="fitPanelClass(selected.fit)">
            <div class="text-xs uppercase tracking-wide mb-1 opacity-80">
              {{ fitLabel(selected.fit) }}<span v-if="selected.fit.range" class="normal-case"> · your range {{ selected.fit.range }}</span>
            </div>
            <ul class="space-y-0.5">
              <li v-for="(r, i) in selected.fit.reasons" :key="i">{{ r }}</li>
            </ul>
          </div>

          <!-- Chat -->
          <ListingChat :listing="selected" />

          <!-- AI reasoning -->
          <div v-if="selected.reasoning" class="bg-[#2C2C2E] rounded p-3 text-sm text-gray-200">
            <div class="text-xs uppercase tracking-wide text-gray-500 mb-1">Why</div>
            {{ selected.reasoning }}
          </div>

          <div v-if="selected.red_flags?.length" class="bg-red-900/20 border border-red-800/50 rounded p-3 text-sm">
            <div class="text-xs uppercase tracking-wide text-red-400 mb-1">Red flags</div>
            <ul class="list-disc list-inside text-red-200 space-y-0.5">
              <li v-for="(f, i) in selected.red_flags" :key="i">{{ f }}</li>
            </ul>
          </div>

          <!-- Identification -->
          <div class="bg-[#2C2C2E] rounded p-3 text-sm space-y-1">
            <div class="text-xs uppercase tracking-wide text-gray-500 mb-1">Identified as</div>
            <div><span class="text-gray-400">Product:</span> {{ selected.catalog_label || '—' }}</div>
            <div v-if="sizeLabel(selected)"><span class="text-gray-400">Size:</span> {{ sizeLabel(selected) }}</div>
            <div><span class="text-gray-400">Condition:</span> {{ selected.condition_grade || '?' }}
              <span v-if="selected.condition_notes" class="text-gray-400">— {{ selected.condition_notes }}</span></div>
            <div v-if="includesLabel(selected)"><span class="text-gray-400">Includes:</span> {{ includesLabel(selected) }}</div>
            <div><span class="text-gray-400">ID confidence:</span> {{ selected.id_confidence }}%</div>
          </div>

          <!-- Valuation breakdown -->
          <div v-if="detail?.valuation" class="bg-[#2C2C2E] rounded p-3 text-sm space-y-1">
            <div class="text-xs uppercase tracking-wide text-gray-500 mb-1">Math</div>
            <div class="flex justify-between"><span class="text-gray-400">Resale ({{ detail.valuation.resale_source }})</span><span>{{ money(detail.valuation.resale) }}</span></div>
            <div class="flex justify-between"><span class="text-gray-400">− Asking</span><span>{{ money(detail.valuation.asking) }}</span></div>
            <div class="flex justify-between"><span class="text-gray-400">− Pickup ({{ Math.round(detail.valuation.pickup_miles) }} mi each way)</span><span>{{ money(detail.valuation.pickup_cost) }}</span></div>
            <div class="flex justify-between"><span class="text-gray-400">− Selling friction (5%)</span><span>{{ money(detail.valuation.sell_friction) }}</span></div>
            <div class="flex justify-between border-t border-gray-700 pt-1 font-semibold"><span>Profit</span><span>{{ fmtProfit(selected.est_profit) }}</span></div>
            <div v-if="detail.valuation.local_comps?.n" class="text-xs text-gray-400 pt-1">
              Local comps: {{ detail.valuation.local_comps.n }} listings, median {{ money(detail.valuation.local_comps.median) }}
            </div>
            <div v-if="detail.valuation.llm" class="text-xs text-gray-400">
              Quick sale ~{{ money(detail.valuation.llm.quick_sale_usd) }} · sells in ~{{ detail.valuation.llm.sell_days_estimate }} days · demand {{ detail.valuation.llm.demand }}
            </div>
          </div>

          <!-- Seller / listing -->
          <div v-if="detail" class="bg-[#2C2C2E] rounded p-3 text-sm space-y-1">
            <div class="text-xs uppercase tracking-wide text-gray-500 mb-1">Listing</div>
            <div class="text-gray-300">{{ selected.title }}</div>
            <div class="text-gray-400">{{ selected.city_text }}<span v-if="selected.distance_mi !== null"> · ~{{ Math.round(selected.distance_mi) }} mi</span> · posted {{ ago(selected.posted_at || selected.first_seen_at) }}</div>
            <div v-if="detail.seller?.name" class="text-gray-400">
              Seller: {{ detail.seller.name }}
              <span v-if="detail.seller.review_count !== undefined">({{ detail.seller.review_count }} reviews)</span>
              <span v-if="detail.seller.highly_rated" class="text-green-400"> · highly rated</span>
              <span v-if="detail.seller.joined_year"> · on FB since {{ detail.seller.joined_year }}</span>
            </div>
            <div v-if="detail.price_history?.length > 1" class="text-gray-400">
              Price history: {{ detail.price_history.map(p => money(p.price)).join(' → ') }}
            </div>
            <p v-if="detail.description" class="text-gray-300 whitespace-pre-line pt-2">{{ detail.description }}</p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import ListingChat from '@/components/features/deals/ListingChat.vue'
import {
  fetchDealDetail, fetchProfiles, fetchDeals, fetchGearStats, setDealAction,
  type Deal, type DealDetail, type DealFilters, type FitResult, type GearStats, type UserAction,
} from '@/services/gearApi'

const REFRESH_MS = 60_000
const HOT_PROFIT = 150
const HOT_CONFIDENCE = 60

const deals = ref<Deal[]>([])
const stats = ref<GearStats | null>(null)
const loading = ref(false)
const error = ref('')
const lastUpdated = ref<Date | null>(null)
const now = ref(Date.now())
const selected = ref<Deal | null>(null)
const detail = ref<DealDetail | null>(null)

const filters = reactive<DealFilters>({ category: '', min_profit: 0, sort: 'score', show: 'active', fits: '' })
const noProfile = ref(false)

const categories = [
  { value: '' as const, label: 'All' },
  { value: 'ski' as const, label: 'Skis' },
  { value: 'ski_boot' as const, label: 'Ski boots' },
  { value: 'snowboard' as const, label: 'Snowboards' },
  { value: 'bundle' as const, label: 'Bundles' },
]
const actions: { value: UserAction; label: string; active: string }[] = [
  { value: 'contacted', label: 'Contacted', active: 'border-blue-500 bg-blue-600/30 text-blue-200' },
  { value: 'bought', label: 'Bought', active: 'border-green-500 bg-green-600/30 text-green-200' },
  { value: 'passed', label: 'Passed', active: 'border-gray-500 bg-gray-600/40 text-gray-200' },
  { value: 'dismissed', label: 'Dismiss', active: 'border-red-500 bg-red-600/30 text-red-200' },
]

async function load() {
  loading.value = true
  try {
    const [d, s] = await Promise.all([fetchDeals(filters), fetchGearStats()])
    deals.value = d
    stats.value = s
    error.value = ''
    lastUpdated.value = new Date()
  } catch (e: any) {
    error.value = e?.response?.status === 401 ? 'Session expired — please log in again.' : `Could not load deals: ${e?.message || e}`
  } finally {
    loading.value = false
  }
}

async function openDetail(d: Deal) {
  selected.value = d
  detail.value = null
  try {
    detail.value = await fetchDealDetail(d.id)
  } catch {
    /* card data is still shown */
  }
}

async function act(d: Deal, action: UserAction) {
  await setDealAction(d.id, action)
  d.user_action = action
  if (filters.show === 'active' && (action === 'dismissed' || action === 'passed')) {
    deals.value = deals.value.filter(x => x.id !== d.id)
    selected.value = null
  }
}

// ── formatting ────────────────────────────────────────────────────────────────
const money = (v: string | number | null | undefined) =>
  v === null || v === undefined || v === '' ? '—' : `$${Math.round(Number(v)).toLocaleString()}`
const fmtProfit = (v: string | null) => {
  if (v === null) return '—'
  const n = Math.round(Number(v))
  return `${n >= 0 ? '+' : '−'}$${Math.abs(n).toLocaleString()}`
}
const fitLabel = (f: FitResult) => {
  const who = f.profile === 'Me' ? 'you' : f.profile
  const base = { fit: `Fits ${who}`, close: `Close fit for ${who}`, no: `Doesn't fit ${who}`, unknown: `Size unknown for ${who}` }[f.status]
  return f.wishlist_hits.length ? `★ ${base}` : base
}
const fitBadgeClass = (f: FitResult) =>
  f.status === 'fit' ? 'bg-emerald-500 text-white' : 'bg-yellow-600/90 text-white'
const fitPanelClass = (f: FitResult) => ({
  fit: 'bg-emerald-900/30 border-emerald-700/60 text-emerald-100',
  close: 'bg-yellow-900/20 border-yellow-700/50 text-yellow-100',
  no: 'bg-[#2C2C2E] border-gray-800 text-gray-300',
  unknown: 'bg-[#2C2C2E] border-gray-800 text-gray-300',
}[f.status])
const isHot = (d: Deal) => Number(d.est_profit) >= HOT_PROFIT && (d.confidence || 0) >= HOT_CONFIDENCE
const profitClass = (d: Deal) => {
  const p = Number(d.est_profit)
  if (p >= HOT_PROFIT) return 'bg-green-600 text-white'
  if (p > 0) return 'bg-green-800 text-green-100'
  return 'bg-red-800 text-red-100'
}
const gradeClass = (g: string) => ({
  A: 'bg-green-800 text-green-100', B: 'bg-lime-800 text-lime-100',
  C: 'bg-yellow-800 text-yellow-100', D: 'bg-red-800 text-red-100',
}[g] || 'bg-gray-700 text-gray-200')
const categoryLabel = (c: string) =>
  ({ ski: 'Skis', ski_boot: 'Boots', snowboard: 'Snowboard', bundle: 'Bundle' } as Record<string, string>)[c] || c
const sizeLabel = (d: Deal) => {
  if (d.size_cm) return `${d.size_cm}cm`
  if (d.boot_mondo) return `Mondo ${Number(d.boot_mondo)}`
  return d.size_text || ''
}
const includesLabel = (d: Deal) => {
  const i = d.includes || {}
  const parts: string[] = []
  if (i.bindings) parts.push(i.bindings_model ? `bindings (${i.bindings_model})` : 'bindings')
  if (i.boots) parts.push('boots')
  if (i.poles) parts.push('poles')
  if (i.other) parts.push(i.other)
  return parts.join(', ')
}
const ago = (iso: string | null) => {
  if (!iso) return ''
  const mins = Math.max(0, Math.round((now.value - new Date(iso).getTime()) / 60000))
  if (mins < 60) return `${mins}m ago`
  if (mins < 1440) return `${Math.round(mins / 60)}h ago`
  return `${Math.round(mins / 1440)}d ago`
}
const lastUpdatedLabel = computed(() => (lastUpdated.value ? ago(lastUpdated.value.toISOString()) : '—'))

// ── lifecycle ─────────────────────────────────────────────────────────────────
let refreshTimer: number | undefined
let clockTimer: number | undefined
watch(filters, load, { deep: true })
onMounted(() => {
  load()
  fetchProfiles().then(p => (noProfile.value = !p.some(x => x.is_active))).catch(() => {})
  refreshTimer = window.setInterval(load, REFRESH_MS)
  clockTimer = window.setInterval(() => (now.value = Date.now()), 30_000)
})
onUnmounted(() => {
  window.clearInterval(refreshTimer)
  window.clearInterval(clockTimer)
})
</script>
