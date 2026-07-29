export function mediaTabSearchParams(previous, tab) {
  const next = new URLSearchParams(previous)
  next.set('tab', tab)
  return next
}
