export const EDITOR_SHORTCUT_COMMANDS = [
  { id: 'save', label: 'Save revision', group: 'Project' },
  { id: 'undo', label: 'Undo', group: 'Project' },
  { id: 'redo', label: 'Redo', group: 'Project' },
  { id: 'render', label: 'Render current revision', group: 'Project' },
  { id: 'focus_search', label: 'Focus media search', group: 'Navigation' },
  { id: 'frame_back', label: 'Playhead back one frame', group: 'Navigation' },
  { id: 'frame_forward', label: 'Playhead forward one frame', group: 'Navigation' },
  { id: 'timeline_start', label: 'Go to sequence start', group: 'Navigation' },
  { id: 'timeline_end', label: 'Go to sequence end', group: 'Navigation' },
  { id: 'previous_edit', label: 'Go to previous edit', group: 'Navigation' },
  { id: 'next_edit', label: 'Go to next edit', group: 'Navigation' },
  { id: 'previous_clip', label: 'Select previous clip', group: 'Navigation' },
  { id: 'next_clip', label: 'Select next clip', group: 'Navigation' },
  { id: 'append_source', label: 'Append selected source', group: 'Source' },
  { id: 'mark_in', label: 'Mark range in', group: 'Range' },
  { id: 'mark_out', label: 'Mark range out', group: 'Range' },
  { id: 'clear_range', label: 'Clear range', group: 'Range' },
  { id: 'lift_range', label: 'Lift marked range', group: 'Range' },
  { id: 'extract_range', label: 'Extract marked range', group: 'Range' },
  { id: 'blade', label: 'Blade selected clip', group: 'Edit' },
  { id: 'delete_clip', label: 'Delete selected clip', group: 'Edit' },
  { id: 'ripple_delete', label: 'Ripple-delete selected clip', group: 'Edit' },
  { id: 'ripple_trim_back', label: 'Ripple trim out backward', group: 'Trim' },
  { id: 'ripple_trim_forward', label: 'Ripple trim out forward', group: 'Trim' },
  { id: 'roll_back', label: 'Roll boundary backward', group: 'Trim' },
  { id: 'roll_forward', label: 'Roll boundary forward', group: 'Trim' },
  { id: 'slip_back', label: 'Slip source backward', group: 'Trim' },
  { id: 'slip_forward', label: 'Slip source forward', group: 'Trim' },
  { id: 'slide_back', label: 'Slide clip backward', group: 'Trim' },
  { id: 'slide_forward', label: 'Slide clip forward', group: 'Trim' },
  { id: 'toggle_snap', label: 'Toggle snapping', group: 'Edit' },
]

export const DEFAULT_EDITOR_SHORTCUTS = Object.freeze({
  save: 'Mod+S',
  undo: 'Mod+Z',
  redo: 'Mod+Shift+Z',
  render: 'Mod+Shift+R',
  focus_search: '/',
  frame_back: 'ArrowLeft',
  frame_forward: 'ArrowRight',
  timeline_start: 'Home',
  timeline_end: 'End',
  previous_edit: 'ArrowUp',
  next_edit: 'ArrowDown',
  previous_clip: ',',
  next_clip: '.',
  append_source: 'A',
  mark_in: 'I',
  mark_out: 'O',
  clear_range: 'Alt+X',
  lift_range: 'Backspace',
  extract_range: 'X',
  blade: 'B',
  delete_clip: 'Delete',
  ripple_delete: 'Shift+Delete',
  ripple_trim_back: '[',
  ripple_trim_forward: ']',
  roll_back: 'Alt+[',
  roll_forward: 'Alt+]',
  slip_back: 'Shift+[',
  slip_forward: 'Shift+]',
  slide_back: 'Alt+Shift+[',
  slide_forward: 'Alt+Shift+]',
  toggle_snap: 'N',
})

const MODIFIER_KEYS = new Set(['Alt', 'Control', 'Meta', 'Shift'])

const PHYSICAL_PUNCTUATION = {
  BracketLeft: '[',
  BracketRight: ']',
  Comma: ',',
  Period: '.',
  Slash: '/',
}

function normalizedKey(key, code) {
  if (PHYSICAL_PUNCTUATION[code]) return PHYSICAL_PUNCTUATION[code]
  if (key === ' ') return 'Space'
  if (key.length === 1 && /[a-z]/i.test(key)) return key.toUpperCase()
  return key
}

export function eventShortcut(event) {
  if (MODIFIER_KEYS.has(event.key)) return null
  const parts = []
  if (event.ctrlKey || event.metaKey) parts.push('Mod')
  if (event.altKey) parts.push('Alt')
  if (event.shiftKey) parts.push('Shift')
  parts.push(normalizedKey(event.key, event.code))
  return parts.join('+')
}

export function normalizedShortcuts(value) {
  const known = new Set(EDITOR_SHORTCUT_COMMANDS.map((command) => command.id))
  const result = { ...DEFAULT_EDITOR_SHORTCUTS }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return result
  for (const [command, shortcut] of Object.entries(value)) {
    if (known.has(command) && typeof shortcut === 'string' && shortcut) {
      result[command] = shortcut
    }
  }
  return result
}

export function remapShortcut(shortcuts, command, shortcut) {
  if (!Object.hasOwn(DEFAULT_EDITOR_SHORTCUTS, command) || !shortcut) {
    throw new RangeError('unknown command or empty shortcut')
  }
  const next = normalizedShortcuts(shortcuts)
  const previous = next[command]
  const collision = Object.entries(next).find(
    ([otherCommand, value]) => otherCommand !== command && value === shortcut,
  )
  next[command] = shortcut
  if (collision) next[collision[0]] = previous
  return next
}

export function resolveShortcut(event, shortcuts) {
  const shortcut = eventShortcut(event)
  if (!shortcut) return null
  const entry = Object.entries(normalizedShortcuts(shortcuts)).find(
    ([, value]) => value === shortcut,
  )
  return entry?.[0] ?? null
}

export function isTextEntryTarget(target) {
  if (!target || typeof target !== 'object') return false
  const tagName = String(target.tagName ?? '').toUpperCase()
  return (
    tagName === 'INPUT'
    || tagName === 'TEXTAREA'
    || tagName === 'SELECT'
    || target.isContentEditable === true
  )
}
