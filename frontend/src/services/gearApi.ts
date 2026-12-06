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
