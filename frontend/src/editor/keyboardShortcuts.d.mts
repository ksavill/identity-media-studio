export interface EditorShortcutCommand {
  id: string
  label: string
  group: string
}

export type EditorShortcuts = Record<string, string>

export const EDITOR_SHORTCUT_COMMANDS: EditorShortcutCommand[]
export const DEFAULT_EDITOR_SHORTCUTS: Readonly<EditorShortcuts>

export function eventShortcut(event: KeyboardEvent): string | null
export function normalizedShortcuts(value?: unknown): EditorShortcuts
export function remapShortcut(
  shortcuts: EditorShortcuts,
  command: string,
  shortcut: string,
): EditorShortcuts
export function resolveShortcut(
  event: KeyboardEvent,
  shortcuts: EditorShortcuts,
): string | null
export function isTextEntryTarget(target: EventTarget | null): boolean
