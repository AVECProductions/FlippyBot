<template>
  <div class="space-y-4">
    <router-link to="/tracked" class="text-sm text-gray-400 hover:text-white">← Tracked items</router-link>
    <div v-if="error" class="text-red-400 text-sm">{{ error }}</div>
    <div v-if="!d && !error" class="text-gray-400 py-10 text-center">Loading…</div>

    <template v-if="d">
      <!-- Header -->
      <div class="flex flex-wrap items-start gap-4">
        <div>
          <h1 class="text-2xl font-bold">{{ d.item.name }}</h1>
          <div class="text-sm text-gray-400">{{ catLabel(d.item.category) }} · {{ d.item.brand }}</div>
        </div>
        <div class="ml-auto flex flex-wrap gap-2">
          <div class="stat"><div class="k">Listings</div><div class="v">{{ d.summary.listings }}</div></div>
          <div class="stat"><div class="k">{{ d.item.category === 'ski_boot' ? 'Median ask' : 'Item only' }}</div>
            <div class="v">{{ money(d.summary.item_only?.median) }}</div>
            <div class="s" v-if="d.summary.item_only">{{ money(d.summary.item_only.min) }}–{{ money(d.summary.item_only.max) }} · n={{ d.summary.item_only.n }}</div>
          </div>
          <div class="stat"><div class="k">With bindings / extras</div>
            <div class="v">{{ money(d.summary.with_extras?.median) }}</div>
            <div class="s" v-if="d.summary.with_extras">{{ money(d.summary.with_extras.min) }}–{{ money(d.summary.with_extras.max) }} · n={{ d.summary.with_extras.n }}</div>
          </div>
        </div>
      </div>

      <!-- Matching rules -->
      <div class="bg-[#2C2C2E] rounded-lg border border-gray-800 p-3 text-sm">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-gray-400">Matches models containing</span>
          <template v-if="!editing">
            <span v-for="k in d.item.keywords" :key="k" class="px-2 py-0.5 rounded bg-gray-700 text-gray-100">{{ k }}</span>
            <template v-if="d.item.exclude_keywords.length">
              <span class="text-gray-400">but not</span>
              <span v-for="k in d.item.exclude_keywords" :key="k" class="px-2 py-0.5 rounded bg-red-900/40 text-red-200">{{ k }}</span>
            </template>
            <button @click="startEdit" class="ml-2 text-xs text-blue-400 hover:text-blue-300">edit</button>
          </template>
          <template v-else>
            <input v-model="kwText" class="inp w-56" placeholder="keywords, comma separated" />
            <span class="text-gray-400">but not</span>
            <input v-model="exText" class="inp w-40" placeholder="exclude (optional)" />
            <button @click="saveEdit" class="px-2 py-1 rounded bg-blue-600 text-white text-xs">Save</button>
            <button @click="editing = false" class="px-2 py-1 rounded border border-gray-700 text-xs">Cancel</button>
          </template>
          <button @click="remove" class="ml-auto text-xs text-red-400 hover:text-red-300">Stop tracking</button>
        </div>
      </div>

      <!-- Variants -->
      <div v-if="d.variants.length" class="space-y-2">
        <div class="text-xs uppercase tracking-wide text-gray-500">Identified variants — click to filter</div>
        <div class="flex flex-wrap gap-2">
          <button @click="variant = null" class="chip" :class="variant === null ? 'chip-on' : ''">All ({{ d.listings.length }})</button>
          <button v-for="v in d.variants" :key="v.catalog_id" @click="variant = v.catalog_id"
                  class="chip" :class="variant === v.catalog_id ? 'chip-on' : ''">
            {{ v.label.replace(d.item.brand + ' ', '') }}
            <span class="opacity-70">({{ v.listings }}<template v-if="v.item_only"> · {{ money(v.item_only.median) }}</template>)</span>
          </button>
        </div>
      </div>

      <!-- Filters -->
      <div class="flex flex-wrap items-center gap-3 text-sm">
        <select v-model="kind" class="inp w-auto">
          <option value="">Item only + with extras</option>
          <option value="item">Item only</option>
          <option value="bundle">With bindings / extras</option>
        </select>
        <select v-model="sort" class="inp w-auto">
          <option value="newest">Newest</option>
          <option value="price">Lowest price</option>
          <option value="profit">Best flip</option>
        </select>
        <span class="text-gray-500">{{ shown.length }} shown</span>
      </div>

      <div v-if="!d.listings.length" class="text-gray-500 text-center py-10 bg-[#2C2C2E] rounded-lg">
        No listings yet. New ones will show up here automatically once they're identified.
      </div>

      <!-- Listings -->
      <div class="bg-[#2C2C2E] rounded-lg border border-gray-800 divide-y divide-gray-800">
        <a v-for="l in shown" :key="l.id" :href="l.url" target="_blank" rel="noopener"
           class="flex gap-3 p-3 hover:bg-white/5">
          <img v-if="l.photo" :src="l.photo" referrerpolicy="no-referrer" loading="lazy" class="w-20 h-20 object-cover rounded bg-black shrink-0" />
          <div v-else class="w-20 h-20 rounded bg-gray-800 shrink-0"></div>
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex items-baseline gap-2">
              <span class="text-lg font-bold text-white">{{ money(l.asking_price) }}</span>
              <span v-if="l.original_price" class="text-xs text-gray-500 line-through">{{ money(l.original_price) }}</span>
              <span v-if="l.price_drops" class="text-xs text-green-400">↓ {{ l.price_drops }} drop{{ l.price_drops > 1 ? 's' : '' }}</span>
              <span v-if="!l.is_live" class="text-xs text-gray-500">gone</span>
            </div>
            <div class="text-sm text-gray-200 truncate">{{ l.title }}</div>
            <div class="flex flex-wrap gap-1.5 text-[11px]">
              <span class="tag">{{ l.variant.replace(d.item.brand + ' ', '') }}</span>
              <span v-if="l.size" class="tag">{{ l.size }}</span>
              <span v-if="l.condition_grade" class="tag" :class="gradeClass(l.condition_grade)">Cond {{ l.condition_grade }}</span>
              <span v-if="l.bundle" class="tag bg-purple-900/60 text-purple-200">{{ includesLabel(l) }}</span>
              <span v-else class="tag bg-gray-800 text-gray-400">item only</span>
              <span v-if="l.id_confidence !== null && l.id_confidence < 80" class="tag bg-yellow-900/50 text-yellow-200">ID {{ l.id_confidence }}%</span>
            </div>
          </div>
          <div class="text-right text-xs shrink-0 space-y-1">
            <div class="text-gray-400">{{ l.city_text }}<span v-if="l.distance_mi !== null"> · {{ Math.round(l.distance_mi) }} mi</span></div>
            <div class="text-gray-500">seen {{ ago(l.first_seen_at) }}</div>
            <div v-if="l.est_resale_value" class="text-gray-400">resale ~{{ money(l.est_resale_value) }}</div>
            <div v-if="l.est_profit !== null" :class="Number(l.est_profit) > 0 ? 'text-green-400' : 'text-red-400'">
              {{ Number(l.est_profit) >= 0 ? '+' : '−' }}{{ money(Math.abs(Number(l.est_profit))) }}
            </div>
          </div>
        </a>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { deleteTracked, fetchTrackedDetail, updateTracked, type TrackedDetail, type TrackedListing } from '@/services/gearApi'

const route = useRoute()
const router = useRouter()
const d = ref<TrackedDetail | null>(null)
const error = ref('')
const variant = ref<number | null>(null)
const kind = ref<'' | 'item' | 'bundle'>('')
const sort = ref<'newest' | 'price' | 'profit'>('newest')
const editing = ref(false)
const kwText = ref('')
const exText = ref('')

const id = computed(() => Number(route.params.id))

const shown = computed(() => {
  let ls = (d.value?.listings || []).slice()
  if (variant.value !== null) ls = ls.filter(l => l.catalog_id === variant.value)
  if (kind.value === 'item') ls = ls.filter(l => !l.bundle)
  if (kind.value === 'bundle') ls = ls.filter(l => l.bundle)
  if (sort.value === 'price') ls.sort((a, b) => Number(a.asking_price ?? 1e9) - Number(b.asking_price ?? 1e9))
  if (sort.value === 'profit') ls.sort((a, b) => Number(b.est_profit ?? -1e9) - Number(a.est_profit ?? -1e9))
  return ls
})

const catLabel = (c: string) => ({ ski: 'Skis', ski_boot: 'Ski boots', snowboard: 'Snowboard' } as Record<string, string>)[c] || c
const money = (v: number | string | null | undefined) => (v == null || v === '' ? '—' : `$${Math.round(Number(v)).toLocaleString()}`)
const ago = (iso: string) => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  return m < 60 ? `${m}m ago` : m < 1440 ? `${Math.round(m / 60)}h ago` : `${Math.round(m / 1440)}d ago`
}
const gradeClass = (g: string) => ({
  A: 'bg-green-800 text-green-100', B: 'bg-lime-800 text-lime-100',
  C: 'bg-yellow-800 text-yellow-100', D: 'bg-red-800 text-red-100',
}[g] || '')
const includesLabel = (l: TrackedListing) => {
  const i = l.includes || {}
  const parts: string[] = []
  if (i.bindings) parts.push(i.bindings_model ? `+ ${i.bindings_model}` : '+ bindings')
  if (i.boots) parts.push('+ boots')
  if (i.poles) parts.push('+ poles')
  return parts.join(' ') || 'bundle'
}

async function load() {
  error.value = ''
  try {
    d.value = await fetchTrackedDetail(id.value)
  } catch (e: any) {
    error.value = e?.response?.status === 404 ? 'Not found' : `Could not load: ${e?.message || e}`
  }
}

function startEdit() {
  kwText.value = d.value!.item.keywords.join(', ')
  exText.value = d.value!.item.exclude_keywords.join(', ')
  editing.value = true
}
async function saveEdit() {
  const split = (t: string) => t.split(',').map(s => s.trim().toLowerCase()).filter(Boolean)
  d.value = await updateTracked(id.value, { keywords: split(kwText.value), exclude_keywords: split(exText.value) })
  variant.value = null
  editing.value = false
}
async function remove() {
  if (!d.value || !confirm(`Stop tracking ${d.value.item.name}? (Listings are kept.)`)) return
  await deleteTracked(id.value)
  router.push('/tracked')
}

watch(id, load)
onMounted(load)
</script>

<style scoped>
.stat { background: #2c2c2e; border: 1px solid #1f2937; border-radius: 0.5rem; padding: 0.5rem 0.75rem; min-width: 120px; }
.stat .k { font-size: 0.7rem; color: #9ca3af; text-transform: uppercase; letter-spacing: 0.03em; }
.stat .v { font-size: 1.25rem; font-weight: 700; color: #fff; }
.stat .s { font-size: 0.7rem; color: #6b7280; }
.inp { background: #1c1c1e; border: 1px solid #374151; border-radius: 0.25rem; padding: 0.3rem 0.5rem; font-size: 0.85rem; }
.chip { padding: 0.25rem 0.7rem; border-radius: 9999px; font-size: 0.8rem; border: 1px solid #374151; color: #d1d5db; background: #2c2c2e; }
.chip-on { background: #2563eb; border-color: #3b82f6; color: #fff; }
.tag { padding: 0.1rem 0.4rem; border-radius: 0.25rem; background: #374151; color: #e5e7eb; }
</style>
