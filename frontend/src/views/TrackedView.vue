<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold">Tracked items</h1>
      <span v-if="items.length" class="text-sm text-gray-400">
        {{ items.length }} products · <b class="text-white">{{ totalListings }}</b> listings found
      </span>
      <div class="ml-auto flex gap-2">
        <input v-model="search" placeholder="Filter…" class="bg-[#2C2C2E] border border-gray-700 rounded px-2 py-1.5 text-sm w-36" />
        <button @click="showAdd = true" class="px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-sm text-white">+ Track item</button>
      </div>
    </div>

    <div class="flex flex-wrap gap-2">
      <button v-for="c in categories" :key="c.value" @click="category = c.value"
              class="px-3 py-1.5 rounded-full text-sm border"
              :class="category === c.value ? 'bg-blue-600 border-blue-500 text-white' : 'bg-[#2C2C2E] border-gray-700 text-gray-300'">
        {{ c.label }} <span class="text-xs opacity-70">{{ countFor(c.value) }}</span>
      </button>
      <label class="flex items-center gap-2 text-sm text-gray-400 ml-2">
        <input type="checkbox" v-model="hideEmpty" class="w-4 h-4" /> Hide items with no listings yet
      </label>
    </div>

    <div v-if="error" class="text-red-400 text-sm">{{ error }}</div>
    <div v-if="loading" class="text-gray-400 py-10 text-center">Loading…</div>

    <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3">
      <router-link v-for="it in visible" :key="it.id" :to="`/tracked/${it.id}`"
                   class="bg-[#2C2C2E] border border-gray-800 hover:border-gray-500 rounded-lg overflow-hidden flex flex-col">
        <div class="aspect-[4/3] bg-black relative">
          <img v-if="it.photo" :src="it.photo" referrerpolicy="no-referrer" loading="lazy" class="w-full h-full object-cover" />
          <div v-else class="w-full h-full flex items-center justify-center text-gray-600 text-xs">no listings yet</div>
          <span class="absolute top-2 left-2 px-2 py-0.5 rounded text-xs font-semibold"
                :class="it.listings ? 'bg-blue-600 text-white' : 'bg-gray-700 text-gray-300'">
            {{ it.listings }} listing{{ it.listings === 1 ? '' : 's' }}
          </span>
        </div>
        <div class="p-2.5 flex flex-col gap-1 flex-grow">
          <div class="text-sm font-semibold text-white leading-snug">{{ it.name }}</div>
          <div class="text-[11px] text-gray-500">{{ catLabel(it.category) }}<span v-if="it.variants"> · {{ it.variants }} variant{{ it.variants === 1 ? '' : 's' }}</span></div>
          <div class="mt-auto pt-1 text-xs space-y-0.5">
            <div v-if="it.item_only" class="text-gray-300">
              {{ it.category === 'ski_boot' ? 'Median' : 'Item only' }}: <b class="text-white">{{ money(it.item_only.median) }}</b>
              <span class="text-gray-500"> ({{ it.item_only.n }})</span>
            </div>
            <div v-if="it.with_extras" class="text-gray-400">
              w/ bindings: <b class="text-gray-200">{{ money(it.with_extras.median) }}</b>
              <span class="text-gray-500"> ({{ it.with_extras.n }})</span>
            </div>
            <div v-if="it.last_seen" class="text-gray-500">last seen {{ ago(it.last_seen) }}</div>
          </div>
        </div>
      </router-link>
    </div>

    <!-- Suggestions -->
    <section v-if="suggestions.length" class="bg-[#2C2C2E] rounded-lg border border-gray-800 p-4">
      <div class="font-semibold mb-1">Seen often but not tracked</div>
      <div class="text-xs text-gray-500 mb-3">Products that showed up 2+ times. One click to start tracking.</div>
      <div class="flex flex-wrap gap-2">
        <button v-for="s in suggestions" :key="s.catalog_id" @click="trackSuggestion(s)"
                class="text-xs px-2.5 py-1 rounded-full border border-gray-600 text-gray-300 hover:border-blue-500 hover:text-white">
          + {{ s.label }} <span class="text-gray-500">({{ s.listings }})</span>
        </button>
      </div>
    </section>

    <!-- Add modal -->
    <div v-if="showAdd" class="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" @click.self="showAdd = false">
      <form @submit.prevent="add" class="bg-[#1C1C1E] border border-gray-700 rounded-lg p-4 w-full max-w-md space-y-3">
        <div class="font-semibold">Track a product</div>
        <label class="block"><span class="lbl">Category</span>
          <select v-model="draft.category" class="inp">
            <option value="ski">Skis</option><option value="ski_boot">Ski boots</option><option value="snowboard">Snowboard</option>
          </select>
        </label>
        <label class="block"><span class="lbl">Brand</span><input v-model="draft.brand" class="inp" required placeholder="Nordica" /></label>
        <label class="block"><span class="lbl">Model</span><input v-model="draft.model" class="inp" required placeholder="Enforcer 100" /></label>
        <label class="block"><span class="lbl">Match keywords (comma separated, optional)</span>
          <input v-model="draft.keywords" class="inp" :placeholder="draft.model ? draft.model.toLowerCase() : 'defaults to the model name'" />
          <span class="hint">A listing matches if its identified model contains any of these.</span>
        </label>
        <div v-if="addError" class="text-red-400 text-xs">{{ addError }}</div>
        <div class="flex gap-2 justify-end">
          <button type="button" @click="showAdd = false" class="px-3 py-1.5 rounded border border-gray-700 text-sm">Cancel</button>
          <button type="submit" class="px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-sm text-white">Track</button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { createTracked, fetchTracked, type GearCategory, type TrackedRow, type TrackedSuggestion } from '@/services/gearApi'

const router = useRouter()
const items = ref<TrackedRow[]>([])
const suggestions = ref<TrackedSuggestion[]>([])
const loading = ref(true)
const error = ref('')
const category = ref<'' | GearCategory>('')
const search = ref('')
const hideEmpty = ref(false)
const showAdd = ref(false)
const addError = ref('')
const draft = reactive({ category: 'ski' as GearCategory, brand: '', model: '', keywords: '' })

const categories = [
  { value: '' as const, label: 'All' },
  { value: 'ski' as const, label: 'Skis' },
  { value: 'ski_boot' as const, label: 'Boots' },
  { value: 'snowboard' as const, label: 'Snowboards' },
]
const catLabel = (c: string) => ({ ski: 'Skis', ski_boot: 'Ski boots', snowboard: 'Snowboard' } as Record<string, string>)[c] || c
const countFor = (c: string) => items.value.filter(i => !c || i.category === c).length

const visible = computed(() => {
  const q = search.value.toLowerCase()
  return items.value
    .filter(i => !category.value || i.category === category.value)
    .filter(i => !q || i.name.toLowerCase().includes(q))
    .filter(i => !hideEmpty.value || i.listings > 0)
    .sort((a, b) => b.listings - a.listings || a.name.localeCompare(b.name))
})
const totalListings = computed(() => items.value.reduce((s, i) => s + i.listings, 0))

const money = (v: number | null | undefined) => (v == null ? '—' : `$${Math.round(v).toLocaleString()}`)
const ago = (iso: string) => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  return m < 60 ? `${m}m ago` : m < 1440 ? `${Math.round(m / 60)}h ago` : `${Math.round(m / 1440)}d ago`
}

async function load() {
  try {
    const d = await fetchTracked()
    items.value = d.items
    suggestions.value = d.suggestions
  } catch (e: any) {
    error.value = `Could not load: ${e?.message || e}`
  } finally {
    loading.value = false
  }
}

async function add() {
  addError.value = ''
  const kws = draft.keywords.split(',').map(s => s.trim().toLowerCase()).filter(Boolean)
  try {
    const row = await createTracked({
      name: `${draft.brand} ${draft.model}`.trim(), category: draft.category, brand: draft.brand,
      keywords: kws.length ? kws : [draft.model.toLowerCase()],
    })
    showAdd.value = false
    router.push(`/tracked/${row.id}`)
  } catch (e: any) {
    addError.value = e?.response?.data ? JSON.stringify(e.response.data) : String(e)
  }
}

async function trackSuggestion(s: TrackedSuggestion) {
  try {
    const row = await createTracked({ name: s.label.replace(/\s+\d{4}(–\d{4})?$/, ''), category: s.category,
                                      brand: s.brand, keywords: [s.model.toLowerCase()] })
    router.push(`/tracked/${row.id}`)
  } catch (e: any) {
    error.value = e?.response?.data ? JSON.stringify(e.response.data) : String(e)
  }
}

onMounted(load)
</script>

<style scoped>
.lbl { display: block; font-size: 0.75rem; color: #9ca3af; margin-bottom: 0.25rem; }
.hint { display: block; font-size: 0.7rem; color: #6b7280; margin-top: 0.2rem; }
.inp { width: 100%; background: #2c2c2e; border: 1px solid #374151; border-radius: 0.25rem; padding: 0.4rem 0.6rem; font-size: 0.875rem; }
</style>
