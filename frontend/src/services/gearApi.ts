// FLIPPY v2 — snow gear deals API
import { apiClient } from './api'

export type GearCategory = 'ski' | 'ski_boot' | 'snowboard' | 'bundle'
export type UserAction = '' | 'dismissed' | 'contacted' | 'bought' | 'passed'
export type Zone = 'home' | 'denver' | 'mountains' | 'other' | 'ship' | ''

export interface Deal {
  id: number
  fb_item_id: string
  url: string
  title: string
  asking_price: string | null
  original_price: string | null
  city_text: string
  distance_mi: number | null
  category: GearCategory | ''
  catalog_label: string
  size_cm: number | null
  boot_mondo: string | null
  size_text: string
  condition_grade: string
  condition_notes: string
  includes: { bindings?: boolean; bindings_model?: string; boots?: boolean; poles?: boolean; other?: string }
  id_confidence: number | null
  est_resale_value: string | null
  est_profit: string | null
  confidence: number | null
  deal_score: number | null
  reasoning: string
  red_flags: string[]
  photo: string | null
  first_seen_at: string
  posted_at: string | null
  is_live: boolean
  user_action: UserAction
  priority: number
  fit: FitResult | null
  zone: Zone
}

export type FitStatus = 'fit' | 'close' | 'no' | 'unknown'

export interface FitResult {
  status: FitStatus
  profile: string
  profile_id: number
  reasons: string[]
  range: string
  wishlist_hits: string[]
  over_budget: boolean
}

export interface DealDetail extends Deal {
  description: string
  photos: string[]
  seller: { name?: string; review_count?: number; joined_year?: number; highly_rated?: boolean }
  valuation: Record<string, any>
  stage: string
  priority_reason: string
  price_history: { price: string; at: string }[]
}

export interface GearStats {
  stages: Record<string, number>
  total_listings: number
  new_24h: number
  deals_positive: number
  deals_hot: number
  catalog_items: number
  llm_cost_24h: number
  worker_online: boolean
  services: { service: string; state: string; detail: string; online: boolean; processed_total: number }[]
}

export interface DealFilters {
  category?: GearCategory | ''
  min_profit?: number | null
  max_price?: number | null
  sort?: 'score' | 'profit' | 'newest'
  show?: 'active' | 'all' | 'dismissed' | 'contacted' | 'bought'
  fits?: '' | 'fit' | 'close'
  zone?: Zone
}

export const fetchDeals = async (filters: DealFilters = {}): Promise<Deal[]> => {
  const params: Record<string, string | number> = {}
  Object.entries(filters).forEach(([k, v]) => {
    if (v !== '' && v !== null && v !== undefined) params[k] = v as string | number
  })
  const { data } = await apiClient.get('/gear/deals/', { params })
  return data
}

export const fetchDealDetail = async (id: number): Promise<DealDetail> =>
  (await apiClient.get(`/gear/listings/${id}/`)).data

export const setDealAction = async (id: number, action: UserAction) =>
  (await apiClient.post(`/gear/listings/${id}/action/`, { action })).data

export const fetchGearStats = async (): Promise<GearStats> => (await apiClient.get('/gear/stats/')).data

export interface NearMeZone { zone: Zone; label: string; total: number; deals: Deal[] }
export interface NearMeData { home_city: string; home_radius_mi: number; zones: NearMeZone[] }
export const fetchNearMe = async (fitsOnly = false, limit = 12): Promise<NearMeData> =>
  (await apiClient.get('/gear/near-me/', { params: { limit, ...(fitsOnly ? { fits: 1 } : {}) } })).data

// ── Rider profiles ────────────────────────────────────────────────────────────
export type Ability = 'beginner' | 'intermediate' | 'advanced' | 'expert'

export interface RiderProfile {
  id?: number
  name: string
  is_active: boolean
  height_cm: number | null
  weight_kg: number | null
  boot_mondo: string | number | null
  boot_last_mm: number | null
  boot_flex_min: number | null
  boot_flex_max: number | null
  current_boot: string
  ability: Ability
  gear_gender: 'any' | 'mens' | 'womens'
  styles: string[]
  wants: GearCategory[]
  ski_length_min: number | null
  ski_length_max: number | null
  board_length_min: number | null
  board_length_max: number | null
  max_budget: string | number | null
  wishlist: string[]
  notes: string
  alert_on_fit: boolean
  alert_min_profit: string | number
  home_city: string
  home_radius_mi: number
  zone_alert_floors: Partial<Record<Zone, number>>
  ski_range?: [number, number] | null
  board_range?: [number, number] | null
}

export const fetchProfiles = async (): Promise<RiderProfile[]> => (await apiClient.get('/gear/profiles/')).data
export const saveProfile = async (p: RiderProfile): Promise<RiderProfile> =>
  p.id
    ? (await apiClient.put(`/gear/profiles/${p.id}/`, p)).data
    : (await apiClient.post('/gear/profiles/', p)).data
export const deleteProfile = async (id: number) => apiClient.delete(`/gear/profiles/${id}/`)

// ── Listing chat ──────────────────────────────────────────────────────────────
export interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  sources: { title: string; url: string }[]
  model: string
  created_at: string
}

export const fetchChat = async (listingId: number): Promise<ChatMessage[]> =>
  (await apiClient.get(`/gear/listings/${listingId}/chat/`)).data
export const sendChat = async (listingId: number, message: string): Promise<ChatMessage> =>
  (await apiClient.post(`/gear/listings/${listingId}/chat/`, { message }, { timeout: 120_000 })).data
export const clearChat = async (listingId: number) => apiClient.delete(`/gear/listings/${listingId}/chat/`)

// ── Pipeline / queue monitor ──────────────────────────────────────────────────
export type PipelineStage = 'raw' | 'queued' | 'enriched' | 'identified' | 'judged' | 'skipped' | 'failed'

export interface PipelineData {
  now: string
  stages: { stage: PipelineStage; label: string; count: number; service: string; oldest_wait_s: number | null }[]
  services: {
    service: string; state: string; detail: string; online: boolean; last_seen_s: number | null
    processed_total: number; done_1h: number; done_24h: number
  }[]
  backlog: number
  new_1h: number
  finished_1h: number
  cost_24h: number
  errors_24h: number
  stage: PipelineStage
  items: {
    id: number; title: string; asking_price: string | null; priority: number; priority_reason: string
    category: string; catalog_label: string; city_text: string; thumb: string | null; url: string
    waiting_s: number | null; claimed_by: string; error_count: number; last_error: string
    est_profit: string | null; confidence: number | null
  }[]
  upcoming_searches: { name: string; due_in_s: number; last_cards: number | null; last_new: number | null; failures: number }[]
  events: {
    at: string; service: string; event: string; stage_from: string; stage_to: string; title: string
    listing_id: number | null; error: string; duration_ms: number; cost_usd: number; detail: Record<string, any>
  }[]
}

export const fetchPipeline = async (stage: PipelineStage = 'queued', limit = 50): Promise<PipelineData> =>
  (await apiClient.get('/gear/pipeline/', { params: { stage, limit } })).data

// ── Tracked items ─────────────────────────────────────────────────────────────
export interface PriceStats { n: number; median: number; min: number; max: number }

export interface TrackedItem {
  id: number
  name: string
  category: GearCategory
  brand: string
  keywords: string[]
  exclude_keywords: string[]
  msrp: string | null
  notes: string
  active: boolean
  sort: number
}

export interface TrackedRow extends TrackedItem {
  photo: string | null
  listings: number
  live: number
  item_only: PriceStats | null
  with_extras: PriceStats | null
  last_seen: string | null
  variants: number
}

export interface TrackedSuggestion {
  catalog_id: number; category: GearCategory; brand: string; model: string; label: string; listings: number
}

export interface TrackedListing {
  id: number; url: string; title: string; catalog_id: number | null; variant: string
  asking_price: string | null; original_price: string | null; size: string
  condition_grade: string; condition_notes: string
  includes: { bindings?: boolean; bindings_model?: string; boots?: boolean; poles?: boolean; other?: string }
  bundle: boolean; category: string; photo: string | null; city_text: string; distance_mi: number | null
  first_seen_at: string; posted_at: string | null; is_live: boolean
  est_resale_value: string | null; est_profit: string | null; confidence: number | null; id_confidence: number | null
  price_drops: number
}

export interface TrackedDetail {
  item: TrackedItem
  summary: { listings: number; live: number; item_only: PriceStats | null; with_extras: PriceStats | null; last_seen: string | null }
  variants: ({ catalog_id: number; label: string; model: string; year_min: number | null; year_max: number | null; msrp: string | null }
    & { listings: number; item_only: PriceStats | null; with_extras: PriceStats | null })[]
  listings: TrackedListing[]
}

export const fetchTracked = async (): Promise<{ items: TrackedRow[]; suggestions: TrackedSuggestion[] }> =>
  (await apiClient.get('/gear/tracked/')).data
export const fetchTrackedDetail = async (id: number): Promise<TrackedDetail> =>
  (await apiClient.get(`/gear/tracked/${id}/`)).data
export const createTracked = async (item: Partial<TrackedItem>): Promise<TrackedRow> =>
  (await apiClient.post('/gear/tracked/', item)).data
export const updateTracked = async (id: number, patch: Partial<TrackedItem>): Promise<TrackedDetail> =>
  (await apiClient.patch(`/gear/tracked/${id}/`, patch)).data
export const deleteTracked = async (id: number) => apiClient.delete(`/gear/tracked/${id}/`)
