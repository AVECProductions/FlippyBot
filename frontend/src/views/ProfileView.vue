<template>
  <div class="max-w-3xl mx-auto space-y-4">
    <div class="flex items-center gap-3">
      <h1 class="text-xl font-bold">Rider profiles</h1>
      <button @click="addProfile" class="ml-auto px-3 py-1.5 rounded border border-gray-700 text-sm text-gray-300 hover:border-gray-500">+ Add profile</button>
    </div>
    <p class="text-sm text-gray-400">
      FLIPPY checks every deal against these: listings that fit get a <span class="text-green-400 font-semibold">Fits you</span> badge,
      you can filter to them on the Deals page, chat answers use them, and you get a phone alert when a fair-or-better deal fits.
      Add profiles for friends or family too.
    </p>

    <div v-if="loading" class="text-gray-400 py-8 text-center">Loading…</div>
    <div v-if="error" class="text-red-400 text-sm">{{ error }}</div>

    <!-- Profile tabs -->
    <div v-if="profiles.length > 1" class="flex flex-wrap gap-2">
      <button v-for="(p, i) in profiles" :key="p.id ?? 'new' + i" @click="current = i"
              class="px-3 py-1.5 rounded-full text-sm border"
              :class="current === i ? 'bg-blue-600 border-blue-500 text-white' : 'bg-[#2C2C2E] border-gray-700 text-gray-300'">
        {{ p.name || 'Unnamed' }}<span v-if="!p.is_active" class="text-gray-400"> (off)</span>
      </button>
    </div>

    <form v-if="form" @submit.prevent="save" class="space-y-4">
      <!-- Basics -->
      <section class="bg-[#2C2C2E] rounded-lg p-4 space-y-3">
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="block">
            <span class="lbl">Name</span>
            <input v-model="form.name" class="inp" required />
          </label>
          <label class="flex items-center gap-2 sm:pt-5">
            <input type="checkbox" v-model="form.is_active" class="w-4 h-4" />
            <span class="text-sm text-gray-300">Active (used for fit + alerts)</span>
          </label>
        </div>

        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <label class="block">
            <span class="lbl">Height</span>
            <div class="flex gap-1">
              <input v-model.number="feet" type="number" min="3" max="7" class="inp" placeholder="ft" />
              <input v-model.number="inches" type="number" min="0" max="11" class="inp" placeholder="in" />
            </div>
            <span class="hint">{{ form.height_cm ? form.height_cm + ' cm' : '' }}</span>
          </label>
          <label class="block">
            <span class="lbl">Weight (lb)</span>
            <input v-model.number="pounds" type="number" min="50" max="400" class="inp" />
            <span class="hint">{{ form.weight_kg ? form.weight_kg + ' kg' : '' }}</span>
          </label>
          <label class="block">
            <span class="lbl">Boot mondo</span>
            <input v-model="form.boot_mondo" type="number" step="0.5" min="15" max="33" class="inp" placeholder="e.g. 27.5" />
            <span class="hint">{{ mondoHint }}</span>
          </label>
          <label class="block">
            <span class="lbl">Boot last (width)</span>
            <select v-model.number="form.boot_last_mm" class="inp">
              <option :value="null">Don't know</option>
              <option :value="95">95mm race</option>
              <option :value="97">97mm narrow</option>
              <option :value="98">98mm low volume</option>
              <option :value="99">99mm</option>
              <option :value="100">100mm medium</option>
              <option :value="101">101mm</option>
              <option :value="102">102mm wide</option>
              <option :value="104">104mm+ extra wide</option>
            </select>
          </label>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label class="block sm:col-span-1">
            <span class="lbl">Boot that fits you best</span>
            <input v-model="form.current_boot" class="inp" placeholder="e.g. Atomic Hawx Ultra 120 S" />
            <span class="hint">{{ currentBootHint }}</span>
          </label>
          <label class="block">
            <span class="lbl">Boot flex min</span>
            <input v-model.number="form.boot_flex_min" type="number" step="10" min="50" max="150" class="inp" placeholder="any" />
          </label>
          <label class="block">
            <span class="lbl">Boot flex max</span>
            <input v-model.number="form.boot_flex_max" type="number" step="10" min="50" max="150" class="inp" placeholder="any" />
          </label>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="block">
            <span class="lbl">Ability</span>
            <select v-model="form.ability" class="inp">
              <option value="beginner">Beginner</option>
              <option value="intermediate">Intermediate</option>
              <option value="advanced">Advanced</option>
              <option value="expert">Expert</option>
            </select>
          </label>
          <label class="block">
            <span class="lbl">Gear</span>
            <select v-model="form.gear_gender" class="inp">
              <option value="any">Any (men's, women's, unisex)</option>
              <option value="mens">Men's / unisex</option>
              <option value="womens">Women's / unisex</option>
            </select>
          </label>
        </div>
      </section>

      <!-- Home base -->
      <section class="bg-[#2C2C2E] rounded-lg p-4 space-y-3">
        <div class="text-xs uppercase tracking-wide text-gray-500">Home base</div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="block">
            <span class="lbl">Home city</span>
            <input v-model="form.home_city" class="inp" placeholder="e.g. Colorado Springs" />
            <span class="hint">Distances, pickup costs and the Near Me page are measured from here.</span>
          </label>
          <label class="block">
            <span class="lbl">"Home" means within (driving miles)</span>
            <input v-model.number="form.home_radius_mi" type="number" min="5" max="150" step="5" class="inp" />
            <span class="hint">Further than this sorts into Denver trip / Mountains / Further out.</span>
          </label>
        </div>
      </section>

      <!-- What I'm looking for -->
      <section class="bg-[#2C2C2E] rounded-lg p-4 space-y-3">
        <div class="text-xs uppercase tracking-wide text-gray-500">What I'm looking for</div>
        <div>
          <span class="lbl">Gear</span>
          <div class="flex flex-wrap gap-2">
            <button v-for="c in categoryOptions" :key="c.value" type="button" @click="toggle(form.wants, c.value)"
                    class="chip" :class="form.wants.includes(c.value) ? 'chip-on' : ''">{{ c.label }}</button>
          </div>
          <span class="hint">None selected = all</span>
        </div>
        <div>
          <span class="lbl">Riding style</span>
          <div class="flex flex-wrap gap-2">
            <button v-for="s in styleOptions" :key="s" type="button" @click="toggle(form.styles, s)"
                    class="chip capitalize" :class="form.styles.includes(s) ? 'chip-on' : ''">{{ s }}</button>
          </div>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="block">
            <span class="lbl">Max budget ($)</span>
            <input v-model="form.max_budget" type="number" min="0" class="inp" placeholder="no limit" />
          </label>
          <label class="block">
            <span class="lbl">Wishlist (comma separated)</span>
            <input v-model="wishlistText" class="inp" placeholder="e.g. Bent Chetler, Shift binding, Hoji" />
          </label>
        </div>
        <label class="block">
          <span class="lbl">Anything else</span>
          <textarea v-model="form.notes" rows="3" class="inp"
                    placeholder="e.g. Mostly ride Winter Park trees + some touring. Wide feet. Want a 100–110mm ski with tech bindings."></textarea>
          <span class="hint">Used by “Ask about this listing” chat.</span>
        </label>
      </section>

      <!-- Sizes -->
      <section class="bg-[#2C2C2E] rounded-lg p-4 space-y-3">
        <div class="text-xs uppercase tracking-wide text-gray-500">Sizes</div>
        <p class="text-sm text-gray-400">
          Recommended from your height, weight, ability and style:
          <span class="text-white">skis {{ computedSki }}</span> ·
          <span class="text-white">snowboards {{ computedBoard }}</span>.
          Override if you know what you like.
        </p>
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <label class="block"><span class="lbl">Ski min (cm)</span><input v-model.number="form.ski_length_min" type="number" class="inp" placeholder="auto" /></label>
          <label class="block"><span class="lbl">Ski max (cm)</span><input v-model.number="form.ski_length_max" type="number" class="inp" placeholder="auto" /></label>
          <label class="block"><span class="lbl">Board min (cm)</span><input v-model.number="form.board_length_min" type="number" class="inp" placeholder="auto" /></label>
          <label class="block"><span class="lbl">Board max (cm)</span><input v-model.number="form.board_length_max" type="number" class="inp" placeholder="auto" /></label>
        </div>
      </section>

      <!-- Alerts -->
      <section class="bg-[#2C2C2E] rounded-lg p-4 space-y-3">
        <div class="text-xs uppercase tracking-wide text-gray-500">Phone alerts</div>
        <label class="flex items-center gap-2">
          <input type="checkbox" v-model="form.alert_on_fit" class="w-4 h-4" />
          <span class="text-sm text-gray-300">Alert me when a deal fits this profile</span>
        </label>
        <label v-if="form.alert_on_fit" class="block max-w-xs">
          <span class="lbl">…and its flip profit is at least ($)</span>
          <input v-model="form.alert_min_profit" type="number" step="10" class="inp" />
          <span class="hint">0 = priced at or below resale value. Negative = OK paying a bit over (e.g. −50).</span>
        </label>
        <div v-if="form.home_city" class="pt-2 border-t border-gray-700/60">
          <span class="lbl">Alert me about any deal (fits or not) when profit is at least…</span>
          <div class="grid grid-cols-3 gap-3">
            <label v-for="z in zoneFloorOptions" :key="z.zone" class="block">
              <span class="text-xs text-gray-300">{{ z.label }}</span>
              <input v-model.number="form.zone_alert_floors[z.zone]" type="number" step="25" min="0" class="inp" :placeholder="String(z.default)" />
            </label>
          </div>
          <span class="hint">Lower bar for easy pickups at home; higher where it has to be worth the trip.
            Fit alerts never need more than your fit amount above.</span>
        </div>
      </section>

      <div class="flex items-center gap-3">
        <button type="submit" :disabled="saving" class="px-4 py-2 rounded bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white">
          {{ saving ? 'Saving…' : 'Save profile' }}
        </button>
        <span v-if="savedMsg" class="text-green-400 text-sm">{{ savedMsg }}</span>
        <button v-if="form.id" type="button" @click="remove" class="ml-auto text-sm text-red-400 hover:text-red-300">Delete profile</button>
      </div>
    </form>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { deleteProfile, fetchProfiles, saveProfile, type GearCategory, type RiderProfile } from '@/services/gearApi'

const categoryOptions: { value: GearCategory; label: string }[] = [
  { value: 'ski', label: 'Skis' },
  { value: 'ski_boot', label: 'Ski boots' },
  { value: 'snowboard', label: 'Snowboards' },
]
const zoneFloorOptions = [
  { zone: 'home' as const, label: 'Home', default: 75 },
  { zone: 'denver' as const, label: 'Denver trip', default: 150 },
  { zone: 'mountains' as const, label: 'Mountains', default: 200 },
]
const styleOptions = ['groomers', 'all-mountain', 'trees', 'moguls', 'powder', 'freeride', 'park', 'touring', 'splitboard']

const blank = (): RiderProfile => ({
  name: 'Me', is_active: true, height_cm: null, weight_kg: null, boot_mondo: null, boot_last_mm: null,
  boot_flex_min: null, boot_flex_max: null, current_boot: '',
  ability: 'intermediate', gear_gender: 'any', styles: [], wants: ['ski', 'ski_boot', 'snowboard'],
  ski_length_min: null, ski_length_max: null, board_length_min: null, board_length_max: null,
  max_budget: null, wishlist: [], notes: '', alert_on_fit: true, alert_min_profit: 0,
  home_city: '', home_radius_mi: 35, zone_alert_floors: { home: 75, denver: 150, mountains: 200 },
})

const profiles = ref<RiderProfile[]>([])
const current = ref(0)
const loading = ref(true)
const saving = ref(false)
const error = ref('')
const savedMsg = ref('')
const form = computed(() => profiles.value[current.value])

// ── unit helpers (store metric, edit imperial) ────────────────────────────────
const feet = ref<number | null>(null)
const inches = ref<number | null>(null)
const pounds = ref<number | null>(null)
const wishlistText = ref('')

function syncFromForm() {
  const f = form.value
  if (!f) return
  if (f.height_cm) {
    const totalIn = Math.round(f.height_cm / 2.54)
    feet.value = Math.floor(totalIn / 12)
    inches.value = totalIn % 12
  } else {
    feet.value = inches.value = null
  }
  pounds.value = f.weight_kg ? Math.round(f.weight_kg * 2.2046) : null
  wishlistText.value = (f.wishlist || []).join(', ')
}
watch(current, syncFromForm)
watch([feet, inches], ([ft, inch]) => {
  if (!form.value) return
  form.value.height_cm = ft ? Math.round((ft * 12 + (inch || 0)) * 2.54) : null
})
watch(pounds, lb => { if (form.value) form.value.weight_kg = lb ? Math.round(lb / 2.2046) : null })
watch(wishlistText, t => {
  if (form.value) form.value.wishlist = t.split(',').map(s => s.trim()).filter(Boolean)
})

// Mirrors backend/apps/gear/fit.py so the preview updates as you type.
const SKI_OFFSETS: Record<string, [number, number]> = {
  beginner: [-20, -10], intermediate: [-15, -3], advanced: [-10, 3], expert: [-5, 8],
}
const BOARD_SHIFT: Record<string, number> = { beginner: -3, intermediate: 0, advanced: 1, expert: 2 }
const computedSki = computed(() => {
  const f = form.value
  if (!f?.height_cm) return 'add height'
  let [lo, hi] = SKI_OFFSETS[f.ability]
  if (f.styles.some(s => ['powder', 'touring', 'freeride'].includes(s))) hi += 5
  if (f.styles.includes('park')) lo -= 5
  return `${f.height_cm + lo}–${f.height_cm + hi}cm`
})
const computedBoard = computed(() => {
  const f = form.value
  if (!f?.height_cm) return 'add height'
  let lo = f.height_cm * 0.84, hi = f.height_cm * 0.9
  let shift = BOARD_SHIFT[f.ability]
  if (f.weight_kg) {
    const bmi = f.weight_kg / (f.height_cm / 100) ** 2
    shift += bmi >= 27 ? 3 : bmi < 20 ? -2 : 0
  }
  if (f.styles.some(s => ['powder', 'freeride', 'splitboard', 'touring'].includes(s))) hi += 3
  if (f.styles.includes('park')) lo -= 3
  return `${Math.floor(lo + shift)}–${Math.ceil(hi + shift)}cm`
})
// Mirrors the BOOT_LASTS table in backend/apps/gear/fit.py (subset) to prefill last + flex.
const KNOWN_LASTS: [RegExp, number][] = [
  [/\b(lv|low volume|narrow)\b/, 98], [/\b(mv|mid volume)\b/, 100], [/\b(hv|high volume|wide)\b/, 102],
  [/hawx ultra/, 98], [/hawx prime/, 100], [/hawx magna/, 102], [/lange.*\brs\b/, 97], [/lange.*\brx\b/, 100],
  [/lange.*\blx\b/, 102], [/s\/lab/, 98], [/s\/max/, 98], [/s\/pro/, 100], [/mach ?1/, 100], [/cochise/, 99],
  [/speed ?machine/, 100], [/pro ?machine/, 98], [/sport ?machine/, 102], [/lupo/, 98], [/panterra/, 100],
  [/raptor/, 98], [/nexo/, 100], [/alltrack/, 102], [/maestrale/, 101],
]
const parsedBoot = computed(() => {
  const name = (form.value?.current_boot || '').toLowerCase()
  if (!name) return null
  const last = KNOWN_LASTS.find(([rx]) => rx.test(name))?.[1] ?? null
  const flexMatch = name.match(/(?<![\d.])(\d{2,3})(?![\d.])/)
  const flex = flexMatch && +flexMatch[1] >= 50 && +flexMatch[1] <= 150 ? +flexMatch[1] : null
  return { last, flex }
})
const currentBootHint = computed(() => {
  const b = parsedBoot.value
  if (!b) return 'Helps the chat give fit advice'
  const parts = [b.last ? `${b.last}mm last` : 'last unknown', b.flex ? `flex ${b.flex}` : '']
  return parts.filter(Boolean).join(' · ')
})
// Prefill last/flex from the current boot when those are blank.
watch(parsedBoot, b => {
  const f = form.value
  if (!f || !b) return
  if (b.last && !f.boot_last_mm) f.boot_last_mm = b.last
  if (b.flex && !f.boot_flex_min && !f.boot_flex_max) {
    f.boot_flex_min = b.flex - 10
    f.boot_flex_max = b.flex + 10
  }
})

const mondoHint = computed(() => {
  const m = Number(form.value?.boot_mondo)
  if (!m) return 'Mondo ≈ foot length in cm'
  const usMens = m - 18 // rough: 27.5 → US M 9.5
  return `≈ US men's ${usMens.toFixed(1).replace('.0', '')} / women's ${(usMens + 1.5).toFixed(1).replace('.0', '')}`
})

function toggle<T>(arr: T[], v: T) {
  const i = arr.indexOf(v)
  if (i >= 0) arr.splice(i, 1)
  else arr.push(v)
}

const clean = (p: RiderProfile): RiderProfile => {
  const out: any = { ...p }
  for (const k of ['boot_mondo', 'max_budget', 'boot_last_mm', 'boot_flex_min', 'boot_flex_max', 'ski_length_min', 'ski_length_max', 'board_length_min', 'board_length_max']) {
    if (out[k] === '' || out[k] === undefined) out[k] = null
  }
  if (out.alert_min_profit === '' || out.alert_min_profit === null) out.alert_min_profit = 0
  out.zone_alert_floors = Object.fromEntries(
    Object.entries(out.zone_alert_floors || {}).filter(([, v]) => v !== '' && v !== null && v !== undefined))
  delete out.ski_range
  delete out.board_range
  return out
}

async function save() {
  if (!form.value) return
  saving.value = true
  error.value = ''
  try {
    const saved = await saveProfile(clean(form.value))
    if (!saved.zone_alert_floors) saved.zone_alert_floors = {}
    profiles.value[current.value] = saved
    syncFromForm()
    savedMsg.value = 'Saved — Deals page will show what fits.'
    setTimeout(() => (savedMsg.value = ''), 4000)
  } catch (e: any) {
    error.value = e?.response?.data ? JSON.stringify(e.response.data) : String(e)
  } finally {
    saving.value = false
  }
}

function addProfile() {
  profiles.value.push({ ...blank(), name: profiles.value.length ? '' : 'Me' })
  current.value = profiles.value.length - 1
  syncFromForm()
}

async function remove() {
  const f = form.value
  if (!f?.id || !confirm(`Delete profile "${f.name}"?`)) return
  await deleteProfile(f.id)
  profiles.value.splice(current.value, 1)
  current.value = 0
  if (!profiles.value.length) addProfile()
  syncFromForm()
}

onMounted(async () => {
  try {
    profiles.value = await fetchProfiles()
    if (!profiles.value.length) profiles.value.push(blank())
    profiles.value.forEach(p => { if (!p.zone_alert_floors || Array.isArray(p.zone_alert_floors)) p.zone_alert_floors = {} })
    syncFromForm()
  } catch (e: any) {
    error.value = `Could not load profiles: ${e?.message || e}`
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.lbl { display: block; font-size: 0.75rem; color: #9ca3af; margin-bottom: 0.25rem; }
.hint { display: block; font-size: 0.7rem; color: #6b7280; margin-top: 0.2rem; min-height: 0.9rem; }
.inp { width: 100%; background: #1c1c1e; border: 1px solid #374151; border-radius: 0.25rem; padding: 0.4rem 0.6rem; font-size: 0.875rem; }
.inp:focus { outline: none; border-color: #3b82f6; }
.chip { padding: 0.3rem 0.75rem; border-radius: 9999px; font-size: 0.8rem; border: 1px solid #374151; color: #d1d5db; background: #1c1c1e; }
.chip-on { background: #2563eb; border-color: #3b82f6; color: #fff; }
</style>
