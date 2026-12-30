// 页面导航（P4-01）：书架 / 任务 / 设置 / 阅读 + M1 配音工作台（studio）。
//
// 用 location.hash 做持久化：刷新后回到同一页（阅读页带 bookId）。不引入
// vue-router —— hash 足够且不会改变部署路径假设（base: './'）。
export type AppView = 'shelf' | 'tasks' | 'settings' | 'reader' | 'studio'

export interface NavItem {
  key: Extract<AppView, 'shelf' | 'tasks' | 'settings' | 'studio'>
  label: string
  icon: string
}

export const NAV_ITEMS: NavItem[] = [
  { key: 'shelf', label: '书架', icon: '📚' },
  { key: 'tasks', label: '任务', icon: '🧭' },
  { key: 'studio', label: '配音', icon: '🎙' },
  { key: 'settings', label: '设置', icon: '⚙' },
]

export interface AppLocation {
  view: AppView
  bookId: string | null
}

const DEFAULT_LOCATION: AppLocation = { view: 'shelf', bookId: null }

/** '#/reader/abc' → {view:'reader', bookId:'abc'}；未知/空返回默认书架。 */
export function parseHash(hash: string): AppLocation {
  const raw = (hash || '').replace(/^#/, '').replace(/^\/+/, '')
  if (!raw) return { ...DEFAULT_LOCATION }
  const [head, ...rest] = raw.split('/')
  if (head === 'reader') {
    const bookId = rest[0] ? decodeURIComponent(rest.join('/')) : ''
    return bookId ? { view: 'reader', bookId } : { ...DEFAULT_LOCATION }
  }
  if (head === 'tasks') return { view: 'tasks', bookId: null }
  if (head === 'settings') return { view: 'settings', bookId: null }
  if (head === 'studio') return { view: 'studio', bookId: null }
  return { ...DEFAULT_LOCATION }
}

export function buildHash(view: AppView, bookId: string | null = null): string {
  if (view === 'reader') {
    return bookId ? `#/reader/${encodeURIComponent(bookId)}` : '#/shelf'
  }
  return view === 'shelf' ? '#/shelf' : `#/${view}`
}

/** 当前页签对应的导航项（阅读页把「书架」标为当前，与返回语义一致）。 */
export function activeNavKey(view: AppView): NavItem['key'] {
  if (view === 'reader') return 'shelf'
  if (view === 'tasks') return 'tasks'
  if (view === 'settings') return 'settings'
  if (view === 'studio') return 'studio'
  return 'shelf'
}
