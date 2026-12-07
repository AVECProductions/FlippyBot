// FLIPPY v2 — snow gear deals API
import { apiClient } from './api'

export type GearCategory = 'ski' | 'ski_boot' | 'snowboard' | 'bundle'
export type UserAction = '' | 'dismissed' | 'contacted' | 'bought' | 'passed'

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
