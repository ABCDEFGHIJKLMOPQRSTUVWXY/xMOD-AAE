// 设置/音色/缓存 store（GET 永不含明文密钥：'' + has_ 布尔）。
//
// P4-02：设置页只提交变化的键；密钥三态由服务端 patch 语义决定
// （不出现=保留、非空=设置、空串=清除）。本 store 保存「已保存值」基线，
// 页面据此计算 diff，保存成功后清空表单里的密钥明文。
import { defineStore } from 'pinia'
import { apiGet, apiPost, apiPut } from '../api/client'
import type {
  AudioPreviewResult,
  CacheClearResponse,
  CacheInfo,
  DriverSummary,
  DriverVoicesResponse,
  LlmTestResponse,
  SettingsPatchResult,
  SettingsView,
  VoiceDriversResponse,
  VoiceInfo,
} from '../api/types'

interface SettingsState {
  values: Record<string, string>
  hasMimoKey: boolean
  hasLlmKey: boolean
  drivers: DriverSummary[]
  currentDriver: string
  voices: VoiceInfo[]
  /** 服务端广播过 settings_changed：页面下次进入应重读。 */
  stale: boolean
  loaded: boolean
}

export const useSettingsStore = defineStore('settings', {
  state: (): SettingsState => ({
    values: {},
    hasMimoKey: false,
    hasLlmKey: false,
    drivers: [],
    currentDriver: 'edge-tts',
    voices: [],
    stale: true,
    loaded: false,
  }),

  actions: {
    async load(): Promise<void> {
      const body = await apiGet<SettingsView>('/settings')
      this.applyMasked(body)
      this.stale = false
      this.loaded = true
      await this.loadVoices()
    },

    applyMasked(body: SettingsView): void {
      const values: Record<string, string> = {}
      for (const [key, value] of Object.entries(body)) {
        if (key === 'has_mimo_api_key') {
          this.hasMimoKey = Boolean(value)
          continue
        }
        if (key === 'has_llm_api_key') {
          this.hasLlmKey = Boolean(value)
          continue
        }
        // 密钥字段永远以空串呈现：页面不得持有明文。
        if (key === 'llm_api_key' || key === 'mimo_api_key') {
          values[key] = ''
          continue
        }
        values[key] = value === null || value === undefined ? '' : String(value)
      }
      this.values = values
    },

    markStale(): void {
      this.stale = true
    },

    /**
     * patch 语义：只提交出现过的键。失败时抛错（页面显示失败，不显示成功）。
     * 成功后用服务端回传的遮蔽设置刷新基线，并清空页面待提交的密钥。
     */
    async save(patch: Record<string, string | number | null>): Promise<SettingsPatchResult> {
      const result = await apiPut<SettingsPatchResult>('/settings', {
        settings: patch,
      })
      this.applyMasked(result.settings)
      this.stale = false
      if (typeof patch.tts_driver === 'string') {
        this.currentDriver = patch.tts_driver
        await this.loadVoices()
      }
      return result
    },

    async loadVoices(): Promise<void> {
      const summary = await apiGet<VoiceDriversResponse>('/voices')
      this.drivers = summary.drivers
      this.currentDriver = summary.current
      const resp = await apiGet<DriverVoicesResponse>(`/voices/${this.currentDriver}`)
      this.voices = resp.voices
    },

    async driverVoices(driverId: string): Promise<DriverVoicesResponse> {
      return apiGet<DriverVoicesResponse>(`/voices/${driverId}`)
    },

    async testLlm(payload: {
      mode?: string
      endpoint?: string
      model?: string
      apiKey?: string
    }): Promise<LlmTestResponse> {
      return apiPost('/settings/llm/test', payload)
    },

    async previewVoice(payload: {
      text: string
      voiceId: string
      driver?: string
      voiceParams?: Record<string, unknown> | null
    }): Promise<AudioPreviewResult> {
      return apiPost<AudioPreviewResult>('/audio/preview', payload)
    },

    async cacheInfo(): Promise<CacheInfo> {
      return apiGet<CacheInfo>('/cache/info')
    },

    async clearCache(): Promise<CacheClearResponse> {
      return apiPost<CacheClearResponse>('/cache/clear')
    },
  },
})
