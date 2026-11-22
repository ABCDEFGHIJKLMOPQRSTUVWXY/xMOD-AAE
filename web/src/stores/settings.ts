// 设置/音色/缓存 store（GET 永不含明文密钥：'' + has_ 布尔）。
import { defineStore } from 'pinia'
import { apiGet, apiPost, apiPut } from '../api/client'
import type {
  CacheInfo,
  DriverSummary,
  DriverVoicesResponse,
  VoiceInfo,
} from '../api/types'

interface SettingsState {
  values: Record<string, string>
  hasMimoKey: boolean
  hasLlmKey: boolean
  drivers: DriverSummary[]
  currentDriver: string
  voices: VoiceInfo[]
}

export const useSettingsStore = defineStore('settings', {
  state: (): SettingsState => ({
    values: {},
    hasMimoKey: false,
    hasLlmKey: false,
    drivers: [],
    currentDriver: 'edge-tts',
    voices: [],
  }),

  actions: {
    async load(): Promise<void> {
      const body = await apiGet<Record<string, string | boolean>>('/settings')
      const values: Record<string, string> = {}
      for (const [k, v] of Object.entries(body)) {
        if (k.startsWith('has_')) continue
        values[k] = String(v)
      }
      this.values = values
      this.hasMimoKey = Boolean(body.has_mimo_api_key)
      this.hasLlmKey = Boolean(body.has_llm_api_key)
      await this.loadVoices()
    },

    async save(patch: Record<string, string>): Promise<void> {
      await apiPut('/settings', { settings: patch })
      for (const [k, v] of Object.entries(patch)) {
        if (k === 'mimo_api_key') this.hasMimoKey = v !== ''
        if (k === 'llm_api_key') this.hasLlmKey = v !== ''
        this.values[k] = v
      }
      if (patch.tts_driver) {
        this.currentDriver = patch.tts_driver
        await this.loadVoices()
      }
    },

    async loadVoices(): Promise<void> {
      const summary = await apiGet<{
        current: string
        drivers: DriverSummary[]
      }>('/voices')
      this.drivers = summary.drivers
      this.currentDriver = summary.current
      const resp = await apiGet<DriverVoicesResponse>(`/voices/${this.currentDriver}`)
      this.voices = resp.voices
    },

    async driverVoices(driverId: string): Promise<DriverVoicesResponse> {
      return apiGet<DriverVoicesResponse>(`/voices/${driverId}`)
    },

    async testLlm(payload: {
      mode: string
      endpoint?: string
      model?: string
      apiKey?: string
    }): Promise<{ ok: boolean; message: string }> {
      return apiPost('/settings/llm/test', payload)
    },

    async cacheInfo(): Promise<CacheInfo> {
      return apiGet<CacheInfo>('/cache/info')
    },

    async clearCache(): Promise<{ cleared: number }> {
      return apiPost('/cache/clear')
    },
  },
})
