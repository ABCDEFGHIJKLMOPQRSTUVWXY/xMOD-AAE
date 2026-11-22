// 角色排序（镜像 Python/ui/character_panel.sort_characters 语义）：
// 旁白/叙述者置顶 → role_type=主角 → 其余按名字（Unicode 码点）稳定排序。
import type { Character } from '../api/types'

export function isNarratorName(name: string): boolean {
  return /旁白|叙述者|_narrator_|说书人/.test(name)
}

export function sortCharacters(list: Character[]): Character[] {
  const out = [...list]
  out.sort((a, b) => {
    const an = a.name || a.canonical_name || ''
    const bn = b.name || b.canonical_name || ''
    const ar = isNarratorName(an) ? 0 : a.role_type === '主角' ? 1 : 2
    const br = isNarratorName(bn) ? 0 : b.role_type === '主角' ? 1 : 2
    if (ar !== br) return ar - br
    return an.localeCompare(bn, 'zh-Hans-CN')
  })
  return out
}
