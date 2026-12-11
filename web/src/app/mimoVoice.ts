export const MIMO_DRIVER = 'mimo'
export const MIMO_DEFAULT_VOICE = 'mimo_default'

export function voiceDescription(params: Record<string, unknown> | null | undefined): string {
  const description = params?.voice_description
  return typeof description === 'string' ? description : ''
}

export function withVoiceDescription(
  params: Record<string, unknown> | null,
  description: string,
): Record<string, unknown> | null {
  const next = { ...params }
  if (description.trim()) next.voice_description = description.trim()
  else delete next.voice_description
  return Object.keys(next).length ? next : null
}
