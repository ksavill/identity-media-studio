export type MediaTabId = 'editor' | 'overview' | 'faces' | 'activity' | 'voice'

export function mediaTabSearchParams(
  previous: URLSearchParams,
  tab: MediaTabId,
): URLSearchParams
