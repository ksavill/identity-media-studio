import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type {
  PronunciationAlphabet,
  PronunciationDictionaryOut,
  PronunciationEntryOut,
  PronunciationPreviewOut,
} from '../lib/api'
import { ErrorNote, Loading, SectionTitle } from './bits'

const ALPHABETS: Array<{ value: PronunciationAlphabet; label: string }> = [
  { value: 'alias', label: 'Spoken alias' },
  { value: 'ipa', label: 'IPA phonemes' },
  { value: 'arpabet', label: 'ARPAbet' },
  { value: 'x_sampa', label: 'X-SAMPA' },
]

type Draft = {
  phrase: string
  pronunciation: string
  alphabet: PronunciationAlphabet
  language: string
  case_sensitive: boolean
  active: boolean
}

const EMPTY_DRAFT: Draft = {
  phrase: '',
  pronunciation: '',
  alphabet: 'alias',
  language: 'en',
  case_sensitive: false,
  active: true,
}

export function PronunciationDictionary({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [previewText, setPreviewText] = useState('')
  const [previewLanguage, setPreviewLanguage] = useState('en')
  const queryKey = ['pronunciation-dictionary', projectId]
  const dictionary = useQuery({
    queryKey,
    queryFn: () => api.get<PronunciationDictionaryOut>(
      `/projects/${projectId}/pronunciations`,
    ),
  })
  const save = useMutation({
    mutationFn: () => {
      const body = {
        ...draft,
        phrase: draft.phrase.trim(),
        pronunciation: draft.pronunciation.trim(),
        language: draft.language.trim(),
      }
      return editingId
        ? api.patch<PronunciationDictionaryOut>(
          `/projects/${projectId}/pronunciations/entries/${editingId}`,
          body,
        )
        : api.post<PronunciationDictionaryOut>(
          `/projects/${projectId}/pronunciations/entries`,
          body,
        )
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKey, updated)
      setDraft(EMPTY_DRAFT)
      setEditingId(null)
    },
  })
  const toggle = useMutation({
    mutationFn: (entry: PronunciationEntryOut) =>
      api.patch<PronunciationDictionaryOut>(
        `/projects/${projectId}/pronunciations/entries/${entry.id}`,
        { active: !entry.active },
      ),
    onSuccess: (updated) => queryClient.setQueryData(queryKey, updated),
  })
  const remove = useMutation({
    mutationFn: (entry: PronunciationEntryOut) =>
      api.del<void>(`/projects/${projectId}/pronunciations/entries/${entry.id}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey })
      setEditingId(null)
      setDraft(EMPTY_DRAFT)
    },
  })
  const preview = useMutation({
    mutationFn: () => api.post<PronunciationPreviewOut>(
      `/projects/${projectId}/pronunciations/preview`,
      { text: previewText, language: previewLanguage },
    ),
  })

  const edit = (entry: PronunciationEntryOut) => {
    setEditingId(entry.id)
    setDraft({
      phrase: entry.phrase,
      pronunciation: entry.pronunciation,
      alphabet: entry.alphabet,
      language: entry.language,
      case_sensitive: entry.case_sensitive,
      active: entry.active,
    })
  }

  return (
    <section className="mb-8">
      <SectionTitle>Pronunciation dictionary</SectionTitle>
      <div className="card space-y-5 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <p className="max-w-2xl text-xs leading-relaxed text-zinc-500">
            Add project names, brands, acronyms, and phonemes once. Spoken aliases work
            with every speech provider; phoneme entries are sent only to providers that
            declare support. Every render records the exact dictionary revision,
            fingerprint, matches, and unsupported hints.
          </p>
          {dictionary.data ? (
            <div className="text-right text-[10px] text-zinc-600">
              <div>revision {dictionary.data.revision}</div>
              <div className="mono" title={dictionary.data.fingerprint}>
                {dictionary.data.fingerprint.slice(0, 12)}
              </div>
            </div>
          ) : null}
        </div>

        {dictionary.isLoading ? <Loading /> : dictionary.isError ? (
          <ErrorNote error={dictionary.error} />
        ) : (
          <div className="space-y-2">
            {(dictionary.data?.entries ?? []).length === 0 ? (
              <div className="rounded-md border border-dashed border-edge p-4 text-center text-xs text-zinc-600">
                No pronunciation entries yet.
              </div>
            ) : (dictionary.data?.entries ?? []).map((entry) => (
              <div
                key={entry.id}
                className={`flex flex-wrap items-center justify-between gap-3 rounded-md border px-3 py-2.5 ${
                  entry.active ? 'border-edge bg-ink/35' : 'border-edge/60 bg-ink/15 opacity-60'
                }`}
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="font-medium text-zinc-200">{entry.phrase}</span>
                    <span className="text-zinc-600">→</span>
                    <span className="text-violet-200">{entry.pronunciation}</span>
                  </div>
                  <div className="mt-1 text-[10px] uppercase tracking-wide text-zinc-600">
                    {entry.alphabet.replace('_', '-')} · {entry.language}
                    {entry.case_sensitive ? ' · case-sensitive' : ''}
                    {' · '}entry r{entry.revision}
                  </div>
                </div>
                <div className="flex gap-2">
                  <button type="button" className="btn text-xs" onClick={() => edit(entry)}>
                    Edit
                  </button>
                  <button
                    type="button"
                    className="btn text-xs"
                    disabled={toggle.isPending}
                    onClick={() => toggle.mutate(entry)}
                  >
                    {entry.active ? 'Disable' : 'Enable'}
                  </button>
                  <button
                    type="button"
                    className="btn text-xs text-red-300"
                    disabled={remove.isPending}
                    onClick={() => {
                      if (window.confirm(`Delete pronunciation entry “${entry.phrase}”?`)) {
                        remove.mutate(entry)
                      }
                    }}
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        <form
          className="rounded-lg border border-edge bg-ink/25 p-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (draft.phrase.trim() && draft.pronunciation.trim()) save.mutate()
          }}
        >
          <div className="mb-3 text-xs font-semibold uppercase tracking-wide text-zinc-400">
            {editingId ? 'Edit entry' : 'Add entry'}
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <label>
              <span className="label">Written phrase</span>
              <input
                className="input"
                maxLength={300}
                value={draft.phrase}
                onChange={(event) => setDraft({ ...draft, phrase: event.target.value })}
                placeholder="Identity Media Studio"
              />
            </label>
            <label>
              <span className="label">Pronunciation / replacement</span>
              <input
                className="input"
                maxLength={500}
                value={draft.pronunciation}
                onChange={(event) => setDraft({ ...draft, pronunciation: event.target.value })}
                placeholder="eye-den-ti-tee media studio"
              />
            </label>
            <label>
              <span className="label">Notation</span>
              <select
                className="input"
                value={draft.alphabet}
                onChange={(event) => setDraft({
                  ...draft,
                  alphabet: event.target.value as PronunciationAlphabet,
                })}
              >
                {ALPHABETS.map((alphabet) => (
                  <option key={alphabet.value} value={alphabet.value}>{alphabet.label}</option>
                ))}
              </select>
            </label>
            <label>
              <span className="label">Language</span>
              <input
                className="input"
                maxLength={35}
                value={draft.language}
                onChange={(event) => setDraft({ ...draft, language: event.target.value })}
                placeholder="en-US"
              />
            </label>
          </div>
          <label className="mt-3 flex items-center gap-2 text-xs text-zinc-400">
            <input
              type="checkbox"
              checked={draft.case_sensitive}
              onChange={(event) => setDraft({ ...draft, case_sensitive: event.target.checked })}
            />
            Match case exactly
          </label>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              className="btn btn-accent"
              disabled={!draft.phrase.trim() || !draft.pronunciation.trim() || save.isPending}
            >
              {save.isPending ? 'Saving…' : editingId ? 'Save entry' : 'Add entry'}
            </button>
            {editingId ? (
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setEditingId(null)
                  setDraft(EMPTY_DRAFT)
                }}
              >
                Cancel
              </button>
            ) : null}
            {save.isSuccess ? <span className="text-xs text-emerald-300">Saved</span> : null}
          </div>
          {save.isError ? <div className="mt-3"><ErrorNote error={save.error} /></div> : null}
          {toggle.isError ? <div className="mt-3"><ErrorNote error={toggle.error} /></div> : null}
          {remove.isError ? <div className="mt-3"><ErrorNote error={remove.error} /></div> : null}
        </form>

        <form
          className="rounded-lg border border-edge bg-ink/25 p-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (previewText.trim()) preview.mutate()
          }}
        >
          <div className="mb-3 text-xs font-semibold uppercase tracking-wide text-zinc-400">
            Preview resolution
          </div>
          <div className="grid gap-3 md:grid-cols-[1fr_8rem]">
            <textarea
              className="input min-h-24 resize-y"
              maxLength={4096}
              value={previewText}
              onChange={(event) => setPreviewText(event.target.value)}
              placeholder="Paste a short script to verify matches before rendering."
            />
            <label>
              <span className="label">Language</span>
              <input
                className="input"
                maxLength={35}
                value={previewLanguage}
                onChange={(event) => setPreviewLanguage(event.target.value)}
              />
            </label>
          </div>
          <button
            className="btn mt-3"
            disabled={!previewText.trim() || preview.isPending}
          >
            {preview.isPending ? 'Resolving…' : 'Preview'}
          </button>
          {preview.data ? (
            <div className="mt-4 space-y-2 rounded-md border border-violet-400/20 bg-violet-400/5 p-3">
              <div className="text-[10px] uppercase tracking-wide text-violet-300">
                Resolved text · {preview.data.matches.length} matched entries
              </div>
              <div className="whitespace-pre-wrap text-sm text-zinc-200">
                {preview.data.resolved_text}
              </div>
              {preview.data.matches.length ? (
                <div className="flex flex-wrap gap-1.5">
                  {preview.data.matches.map((match) => (
                    <span key={match.entry_id} className="chip">
                      {match.phrase} · {match.alphabet.replace('_', '-')} · {match.occurrences}×
                      {match.applied_to_text ? '' : ' · provider-dependent'}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
          {preview.isError ? <div className="mt-3"><ErrorNote error={preview.error} /></div> : null}
        </form>
      </div>
    </section>
  )
}
