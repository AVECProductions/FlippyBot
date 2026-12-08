<template>
  <div
    class="bg-[#2C2C2E] border rounded-lg overflow-hidden cursor-pointer hover:border-gray-500 transition-colors flex flex-col"
    :class="isHot(deal) ? 'border-orange-500/70' : 'border-gray-800'"
  >
    <div class="relative aspect-[4/3] bg-black">
      <img v-if="deal.photo" :src="deal.photo" :alt="deal.title" class="w-full h-full object-cover" loading="lazy" referrerpolicy="no-referrer" />
      <span class="absolute top-2 left-2 px-2 py-0.5 rounded text-xs font-semibold" :class="profitClass(deal)">
        {{ fmtProfit(deal.est_profit) }}
      </span>
      <span v-if="isHot(deal)" class="absolute top-2 right-2 px-2 py-0.5 rounded text-xs font-semibold bg-orange-500 text-white">HOT</span>
      <span v-if="deal.fit && (deal.fit.status === 'fit' || deal.fit.status === 'close')"
            class="absolute bottom-2 left-2 px-2 py-0.5 rounded text-xs font-semibold"
            :class="fitBadgeClass(deal.fit)" :title="deal.fit.reasons.join(' · ')">
        {{ fitLabel(deal.fit) }}
      </span>
      <span v-if="deal.user_action" class="absolute bottom-2 right-2 px-2 py-0.5 rounded text-xs bg-gray-900/80 text-gray-200 capitalize">{{ deal.user_action }}</span>
    </div>
    <div class="p-3 flex flex-col gap-1.5 flex-grow">
      <div class="text-sm font-semibold text-white leading-snug line-clamp-2">{{ deal.catalog_label || deal.title }}</div>
      <div class="text-xs text-gray-400 line-clamp-1">{{ deal.title }}</div>
      <div class="flex items-baseline gap-2 mt-1">
        <span class="text-lg font-bold text-white">{{ money(deal.asking_price) }}</span>
        <span class="text-xs text-gray-400">→ resale {{ money(deal.est_resale_value) }}</span>
      </div>
      <div class="flex flex-wrap gap-1.5 text-[11px]">
        <span class="px-1.5 py-0.5 rounded bg-gray-700 text-gray-200">{{ categoryLabel(deal.category) }}</span>
        <span v-if="sizeLabel(deal)" class="px-1.5 py-0.5 rounded bg-gray-700 text-gray-200">{{ sizeLabel(deal) }}</span>
        <span v-if="deal.condition_grade" class="px-1.5 py-0.5 rounded" :class="gradeClass(deal.condition_grade)">Cond {{ deal.condition_grade }}</span>
        <span class="px-1.5 py-0.5 rounded bg-gray-700 text-gray-200">{{ deal.confidence }}% conf</span>
      </div>
      <div class="text-xs text-gray-400 mt-auto pt-1 flex items-center gap-1.5">
        <span v-if="ZONE_LABELS[deal.zone]" class="px-1.5 py-0.5 rounded text-[10px] font-semibold shrink-0" :class="zoneClass(deal.zone)">
          {{ ZONE_LABELS[deal.zone] }}
        </span>
        <span class="truncate">{{ deal.city_text }}<span v-if="deal.distance_mi !== null"> · {{ Math.round(deal.distance_mi) }} mi</span></span>
        <span class="ml-auto shrink-0">{{ agoFrom(now, deal.posted_at || deal.first_seen_at) }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { Deal } from '@/services/gearApi'
import {
  ZONE_LABELS, agoFrom, categoryLabel, fitBadgeClass, fitLabel, fmtProfit, gradeClass, isHot, money,
  profitClass, sizeLabel, zoneClass,
} from '@/utils/dealFormat'

defineProps<{ deal: Deal; now: number }>()
</script>
