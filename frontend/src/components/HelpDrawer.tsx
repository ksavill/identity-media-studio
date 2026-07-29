import { useEffect, useMemo, useState } from 'react'
import type { ReactElement } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { Loading } from './bits'

interface HelpArticleMeta {
  slug: string
  title: string
  audience: string
  routes: string[]
  order: number
}

interface HelpArticleOut extends HelpArticleMeta {
  markdown: string
}

/** True when a help article declares itself relevant to the current route. */
function matchesRoute(article: HelpArticleMeta, pathname: string): boolean {
  return article.routes.some((route) => {
    if (route === '*') return true
    if (route === '/') return pathname === '/'
    return pathname === route || pathname.startsWith(`${route}/`) || pathname.includes(route)
  })
}

/** Minimal markdown renderer for our own docs (headings, lists, bold, code, links). No external deps. */
function renderMarkdown(markdown: string): ReactElement[] {
  const lines = markdown.split(/\r?\n/)
  const blocks: ReactElement[] = []
  let list: string[] = []
  let key = 0

  const inline = (text: string): (string | ReactElement)[] => {
    const parts: (string | ReactElement)[] = []
    // links, bold, inline code
    const pattern = /(\[([^\]]+)\]\(([^)]+)\))|(\*\*([^*]+)\*\*)|(`([^`]+)`)/g
    let last = 0
    let match: RegExpExecArray | null
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > last) parts.push(text.slice(last, match.index))
      if (match[1]) {
        parts.push(
          <a key={`i${key++}`} href={match[3]} className="text-violet-300 underline" target={match[3].startsWith('http') ? '_blank' : undefined} rel="noreferrer">
            {match[2]}
          </a>,
        )
      } else if (match[4]) {
        parts.push(<strong key={`i${key++}`} className="font-semibold text-zinc-200">{match[5]}</strong>)
      } else if (match[6]) {
        parts.push(<code key={`i${key++}`} className="rounded bg-panel2 px-1 py-0.5 text-[12px]">{match[7]}</code>)
      }
      last = pattern.lastIndex
    }
    if (last < text.length) parts.push(text.slice(last))
    return parts
  }

  const flushList = () => {
    if (!list.length) return
    blocks.push(
      <ul key={`b${key++}`} className="my-2 list-disc space-y-1 pl-5 text-sm text-zinc-400">
        {list.map((item, i) => <li key={i}>{inline(item)}</li>)}
      </ul>,
    )
    list = []
  }

  for (const raw of lines) {
    const line = raw.trimEnd()
    if (/^\s*[-*]\s+/.test(line)) {
      list.push(line.replace(/^\s*[-*]\s+/, ''))
      continue
    }
    flushList()
    if (!line.trim()) continue
    if (line.startsWith('### ')) blocks.push(<h4 key={`b${key++}`} className="mt-4 mb-1 text-sm font-semibold text-zinc-200">{inline(line.slice(4))}</h4>)
    else if (line.startsWith('## ')) blocks.push(<h3 key={`b${key++}`} className="mt-5 mb-1 text-[15px] font-semibold text-zinc-100">{inline(line.slice(3))}</h3>)
    else if (line.startsWith('# ')) blocks.push(<h2 key={`b${key++}`} className="mt-2 mb-2 text-lg font-semibold text-zinc-100">{inline(line.slice(2))}</h2>)
    else if (/^\d+\.\s/.test(line)) list.push(line.replace(/^\d+\.\s+/, ''))
    else blocks.push(<p key={`b${key++}`} className="my-2 text-sm leading-relaxed text-zinc-400">{inline(line)}</p>)
  }
  flushList()
  return blocks
}

/**
 * Slide-over help panel. Shows articles relevant to the current page first,
 * then the full guide list. Content comes from GET /help — the same markdown
 * corpus exposed to MCP agents, so humans and agents read identical docs.
 */
export function HelpDrawer({ open, onClose, pathname }: { open: boolean; onClose: () => void; pathname: string }) {
  const [selected, setSelected] = useState<string | null>(null)
  const index = useQuery({
    queryKey: ['help', 'index'],
    queryFn: () => api.get<{ articles: HelpArticleMeta[] }>('/help'),
    staleTime: 5 * 60_000,
    enabled: open,
  })
  const article = useQuery({
    queryKey: ['help', 'article', selected],
    queryFn: () => api.get<HelpArticleOut>(`/help/${selected}`),
    enabled: open && !!selected,
    staleTime: 5 * 60_000,
  })

  const articles = useMemo(() => index.data?.articles ?? [], [index.data])
  const relevant = useMemo(
    () => articles.filter((a) => a.routes.length && matchesRoute(a, pathname) && !a.routes.includes('*')),
    [articles, pathname],
  )

  useEffect(() => {
    if (!open) setSelected(null)
  }, [open])
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null
  return (
    <div className="fixed inset-0 z-[100]" role="dialog" aria-modal="true" aria-label="Help">
      <button type="button" aria-label="Close help" className="absolute inset-0 bg-black/50" onClick={onClose} />
      <aside className="absolute top-0 right-0 flex h-full w-full max-w-md flex-col border-l border-edge bg-panel shadow-2xl">
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-edge px-4">
          <div className="text-sm font-semibold text-zinc-200">
            {selected ? (
              <button type="button" className="text-violet-300 hover:underline" onClick={() => setSelected(null)}>← All guides</button>
            ) : 'Help & guides'}
          </div>
          <button type="button" className="rounded-md px-2 py-1 text-xs text-zinc-500 hover:bg-panel2 hover:text-zinc-200" onClick={onClose}>
            Close
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {selected ? (
            article.isLoading ? <Loading /> : article.data ? (
              <article>
                <h2 className="mb-2 text-lg font-semibold text-zinc-100">{article.data.title}</h2>
                {renderMarkdown(article.data.markdown)}
              </article>
            ) : <p className="text-sm text-zinc-500">This guide could not be loaded.</p>
          ) : index.isLoading ? <Loading /> : articles.length === 0 ? (
            <p className="text-sm text-zinc-500">No guides are installed on this deployment yet.</p>
          ) : (
            <>
              {relevant.length ? (
                <section className="mb-5">
                  <div className="mb-2 text-[11px] font-semibold tracking-[0.14em] text-violet-400 uppercase">For this page</div>
                  <div className="space-y-1.5">
                    {relevant.map((a) => (
                      <button key={a.slug} type="button" className="block w-full rounded-lg border border-violet-400/25 bg-violet-400/5 px-3 py-2 text-left text-sm text-zinc-200 hover:border-violet-400/50" onClick={() => setSelected(a.slug)}>
                        {a.title}
                      </button>
                    ))}
                  </div>
                </section>
              ) : null}
              <div className="mb-2 text-[11px] font-semibold tracking-[0.14em] text-zinc-500 uppercase">All guides</div>
              <div className="space-y-1.5">
                {articles.map((a) => (
                  <button key={a.slug} type="button" className="block w-full rounded-lg border border-edge bg-panel2/50 px-3 py-2 text-left text-sm text-zinc-300 hover:border-violet-400/40" onClick={() => setSelected(a.slug)}>
                    {a.title}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  )
}
