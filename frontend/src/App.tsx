import { useEffect, useState, useSyncExternalStore } from 'react'
import { Link, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, getSessionExpired, subscribeSessionState } from './lib/api'
import type { HealthOut, UserOut } from './lib/api'
import { useEvents } from './lib/useEvents'
import { ProjectScopeProvider, useProjectScope } from './lib/projectScope'
import { ThemeToggle } from './lib/theme'
import { JobsBar } from './components/JobsBar'
import { Toasts } from './components/Toasts'
import { ProjectsPage } from './pages/ProjectsPage'
import { LibraryPage } from './pages/LibraryPage'
import { MediaDetailPage } from './pages/MediaDetailPage'
import { SearchPage } from './pages/SearchPage'
import { SpeakersPage } from './pages/SpeakersPage'
import { ProjectSpeakersPage } from './pages/ProjectSpeakersPage'
import { RealtimePage } from './pages/RealtimePage'
import { VoiceLabPage } from './pages/VoiceLabPage'
import { VoicesPage } from './pages/VoicesPage'
import { SettingsPage } from './pages/SettingsPage'
import { ProjectSettingsPage } from './pages/ProjectSettingsPage'
import { ProjectPipelinePage } from './pages/ProjectPipelinePage'
import { UsersPage } from './pages/UsersPage'
import { DeveloperPage } from './pages/DeveloperPage'
import { ChangePasswordPage, LoginPage } from './pages/LoginPage'
import { ApiError } from './lib/api'
import { UploadProvider } from './lib/uploads'

type IconName =
  | 'projects' | 'library' | 'pipeline' | 'search' | 'speakers' | 'voices'
  | 'realtime' | 'lab' | 'settings' | 'users' | 'developer' | 'global' | 'logout'

interface NavItem {
  to: string
  label: string
  icon: IconName
}

function NavIcon({ name }: { name: IconName }) {
  const common = 'h-[18px] w-[18px] fill-none stroke-current'
  if (name === 'search') return <svg viewBox="0 0 24 24" className={common}><circle cx="10.8" cy="10.8" r="6.6" strokeWidth="1.8"/><path d="m16 16 4.2 4.2" strokeWidth="1.8" strokeLinecap="round"/></svg>
  if (name === 'projects' || name === 'library') return <svg viewBox="0 0 24 24" className={common}><path d="M3.5 6.8h6l1.8 2h9.2v9.7a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5V6.8Z" strokeWidth="1.7" strokeLinejoin="round"/><path d="M3.5 9.2h17" strokeWidth="1.7"/></svg>
  if (name === 'pipeline') return <svg viewBox="0 0 24 24" className={common}><circle cx="5" cy="5" r="2" strokeWidth="1.7"/><circle cx="19" cy="12" r="2" strokeWidth="1.7"/><circle cx="5" cy="19" r="2" strokeWidth="1.7"/><path d="M7 5h3a3 3 0 0 1 3 3v1a3 3 0 0 0 3 3h1M7 19h3a3 3 0 0 0 3-3v-1a3 3 0 0 1 3-3h1" strokeWidth="1.7" strokeLinecap="round"/></svg>
  if (name === 'speakers' || name === 'users') return <svg viewBox="0 0 24 24" className={common}><circle cx="9" cy="8" r="3.2" strokeWidth="1.7"/><path d="M3.5 19c.4-4 2.2-6 5.5-6s5.1 2 5.5 6M15.2 5.4a3 3 0 0 1 0 5.2M16 13c2.8.3 4.2 2.3 4.5 5" strokeWidth="1.7" strokeLinecap="round"/></svg>
  if (name === 'voices') return <svg viewBox="0 0 24 24" className={common}><path d="M4 10v4M8 7v10M12 3.5v17M16 6v12M20 9v6" strokeWidth="1.8" strokeLinecap="round"/></svg>
  if (name === 'realtime') return <svg viewBox="0 0 24 24" className={common}><rect x="8.3" y="3" width="7.4" height="12" rx="3.7" strokeWidth="1.7"/><path d="M5 11.5a7 7 0 0 0 14 0M12 18.5V22M8.5 22h7" strokeWidth="1.7" strokeLinecap="round"/></svg>
  if (name === 'lab') return <svg viewBox="0 0 24 24" className={common}><path d="M9 3h6M10 3v5l-5.4 9.2A2.5 2.5 0 0 0 6.8 21h10.4a2.5 2.5 0 0 0 2.2-3.8L14 8V3" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"/><path d="M7.2 15h9.6" strokeWidth="1.7"/></svg>
  if (name === 'settings') return <svg viewBox="0 0 24 24" className={common}><circle cx="12" cy="12" r="3" strokeWidth="1.7"/><path d="M19.3 13.5a7.6 7.6 0 0 0 0-3l2-1.5-2-3.4-2.5 1a8 8 0 0 0-2.6-1.5L13.8 2h-3.6l-.4 3.1a8 8 0 0 0-2.6 1.5l-2.5-1-2 3.4 2 1.5a7.6 7.6 0 0 0 0 3l-2 1.5 2 3.4 2.5-1a8 8 0 0 0 2.6 1.5l.4 3.1h3.6l.4-3.1a8 8 0 0 0 2.6-1.5l2.5 1 2-3.4-2-1.5Z" strokeWidth="1.45" strokeLinejoin="round"/></svg>
  if (name === 'developer') return <svg viewBox="0 0 24 24" className={common}><path d="m8 7-5 5 5 5M16 7l5 5-5 5M14 4l-4 16" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"/></svg>
  if (name === 'logout') return <svg viewBox="0 0 24 24" className={common}><path d="M14.5 4H6.8A1.8 1.8 0 0 0 5 5.8v12.4A1.8 1.8 0 0 0 6.8 20h7.7M13 8l4 4-4 4M9 12h8" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/></svg>
  return <svg viewBox="0 0 24 24" className={common}><circle cx="12" cy="12" r="9" strokeWidth="1.7"/><path d="M3.5 12h17M12 3c2.4 2.5 3.6 5.5 3.6 9S14.4 18.5 12 21c-2.4-2.5-3.6-5.5-3.6-9S9.6 5.5 12 3Z" strokeWidth="1.5"/></svg>
}

function NavSection({ label, items }: { label: string; items: NavItem[] }) {
  const { pathname } = useLocation()
  return (
    <section className="mb-5">
      <div className="mb-1.5 hidden px-3 text-[10px] font-semibold tracking-[0.16em] text-zinc-600 uppercase lg:block">{label}</div>
      <div className="space-y-1">
        {items.map((item) => (
          <Link
            key={item.to}
            to={item.to}
            title={item.label}
            className={`group relative flex h-10 items-center gap-3 rounded-lg px-3 text-sm transition-all ${
              pathname === item.to
                ? 'bg-violet-400/12 font-medium text-violet-300 shadow-[inset_3px_0_0_var(--color-accent)]'
                : 'text-zinc-500 hover:bg-panel2 hover:text-zinc-200'
            }`}
          >
            <span className="shrink-0"><NavIcon name={item.icon} /></span>
            <span className="hidden truncate lg:block">{item.label}</span>
            <span className="pointer-events-none fixed left-16 z-50 block rounded-md border border-edge bg-panel2 px-2 py-1 text-xs whitespace-nowrap text-zinc-200 opacity-0 shadow-lg transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 sm:left-20 lg:hidden">
              {item.label}
            </span>
          </Link>
        ))}
      </div>
    </section>
  )
}

function SideNav({ user, onLogout }: { user: UserOut; onLogout: () => void }) {
  const { projectId, project } = useProjectScope()
  const health = useQuery({
    queryKey: ['health'],
    queryFn: () => api.get<HealthOut>('/health'),
    staleTime: Infinity,
    retry: false,
  })

  const projectItems: NavItem[] = projectId ? [
    { to: `/projects/${projectId}`, label: 'Library', icon: 'library' },
    { to: `/projects/${projectId}/pipeline`, label: 'Pipeline', icon: 'pipeline' },
    { to: `/projects/${projectId}/search`, label: 'Search', icon: 'search' },
    { to: `/projects/${projectId}/speakers`, label: 'Speakers', icon: 'speakers' },
    { to: `/projects/${projectId}/voices`, label: 'Voices', icon: 'voices' },
    { to: `/projects/${projectId}/realtime`, label: 'Realtime', icon: 'realtime' },
    { to: `/projects/${projectId}/settings`, label: 'Settings', icon: 'settings' },
  ] : []
  const workspaceItems: NavItem[] = projectId ? [
    { to: '/', label: 'All projects', icon: 'projects' },
    { to: '/search', label: 'Global search', icon: 'search' },
    { to: '/speakers', label: 'Speaker registry', icon: 'global' },
    { to: '/voices', label: 'Voice library', icon: 'voices' },
    { to: '/voice-lab', label: 'Voice Lab', icon: 'lab' },
  ] : [
    { to: '/', label: 'Projects', icon: 'projects' },
    { to: '/search', label: 'Search all', icon: 'search' },
    { to: '/speakers', label: 'Speaker registry', icon: 'speakers' },
    { to: '/voices', label: 'Voice library', icon: 'voices' },
    { to: '/voice-lab', label: 'Voice Lab', icon: 'lab' },
    { to: '/realtime', label: 'Realtime lab', icon: 'realtime' },
  ]
  const adminItems: NavItem[] = user.role === 'admin' ? [
    { to: '/settings', label: 'System settings', icon: 'settings' },
    { to: '/users', label: 'Users', icon: 'users' },
    { to: '/developer', label: 'Developer & API', icon: 'developer' },
  ] : []

  return (
    <nav className="flex w-14 shrink-0 flex-col border-r border-edge bg-panel/95 sm:w-[4.5rem] lg:w-64" aria-label="Primary navigation">
      <Link to="/" className="flex h-17 items-center border-b border-edge px-2.5 sm:px-4 lg:px-5" aria-label="Studio home">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-500 text-xs font-black tracking-tight text-white shadow-lg shadow-violet-500/20">S4</div>
        <div className="ml-3 hidden min-w-0 lg:block">
          <div className="text-sm font-bold tracking-[0.14em] text-zinc-100 uppercase">Studio</div>
          <div className="truncate text-[10px] text-zinc-600">diarization &amp; voice</div>
        </div>
      </Link>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-4 lg:px-3">
        {projectId ? (
          <>
            <div className="mb-4 hidden rounded-xl border border-edge bg-ink/50 px-3 py-2.5 lg:block">
              <div className="text-[10px] font-semibold tracking-wider text-violet-400 uppercase">Active project</div>
              <div className="mt-0.5 truncate text-sm font-semibold text-zinc-200" title={project?.name}>{project?.name ?? 'Loading project…'}</div>
            </div>
            <NavSection label="Project" items={projectItems} />
          </>
        ) : null}
        <NavSection label="Workspace" items={workspaceItems} />
        {adminItems.length ? <NavSection label="Administration" items={adminItems} /> : null}
      </div>

      <div className="border-t border-edge px-2 py-3 lg:px-4">
        <div className="hidden lg:block">
          <div className="truncate text-xs font-medium text-zinc-400" title={user.email}>{user.email}</div>
          <div className="mt-1 flex items-center gap-1.5 text-[10px] text-zinc-600">
            <span className={`h-1.5 w-1.5 rounded-full ${health.data ? 'bg-emerald-400' : 'bg-zinc-600'}`} />
            {health.data ? `API v${health.data.version}` : 'API unreachable'}
          </div>
        </div>
        <button className="mt-2 flex h-8 w-full items-center justify-center rounded-md text-xs text-zinc-500 hover:bg-panel2 hover:text-zinc-200 lg:justify-start lg:px-2" type="button" onClick={onLogout} title="Sign out">
          <NavIcon name="logout" /><span className="ml-2 hidden lg:inline">Sign out</span>
        </button>
      </div>
    </nav>
  )
}

function ScopeSearch() {
  const { projectId, project } = useProjectScope()
  const navigate = useNavigate()
  const location = useLocation()
  const current = new URLSearchParams(location.search).get('q') ?? ''
  const [query, setQuery] = useState(current)

  useEffect(() => setQuery(current), [current, location.pathname])

  const section = (() => {
    const path = location.pathname
    if (path.startsWith('/media/')) return 'Media'
    if (path.includes('/search') || path === '/search') return 'Search'
    if (path.includes('/speakers') || path === '/speakers') return 'Speakers'
    if (path.includes('/voices') || path === '/voices') return 'Voices'
    if (path === '/voice-lab') return 'Voice Lab'
    if (path.includes('/realtime') || path === '/realtime') return 'Realtime'
    if (path.includes('/pipeline')) return 'Pipeline'
    if (path.includes('/settings') || path === '/settings') return 'Settings'
    if (path === '/users') return 'Users'
    if (path === '/developer') return 'Developer & API'
    return projectId ? 'Library' : 'Projects'
  })()

  return (
    <header className="flex h-17 shrink-0 items-center gap-3 border-b border-edge bg-panel/80 px-4 backdrop-blur-xl lg:px-6">
      <nav className="hidden min-w-0 max-w-52 shrink-0 items-center gap-1.5 text-xs text-zinc-500 md:flex" aria-label="Breadcrumb">
        {projectId ? (
          <>
            <Link to="/" className="hover:text-violet-300">Projects</Link>
            <span aria-hidden="true" className="text-zinc-700">/</span>
            <Link to={`/projects/${projectId}`} className="truncate text-zinc-300 hover:text-violet-300" title={project?.name ?? 'Project'}>{project?.name ?? 'Project'}</Link>
            {section !== 'Library' ? <><span aria-hidden="true" className="text-zinc-700">/</span><span className="truncate">{section}</span></> : null}
          </>
        ) : <span className="font-medium text-zinc-300">{section}</span>}
      </nav>
      <form
        className="mx-auto flex w-full max-w-3xl items-center"
        onSubmit={(event) => {
          event.preventDefault()
          const q = query.trim()
          const target = projectId ? `/projects/${projectId}/search` : '/search'
          navigate(q ? `${target}?q=${encodeURIComponent(q)}` : target)
        }}
      >
        <div className="search-shell flex min-w-0 flex-1 items-center gap-2.5">
          <NavIcon name="search" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="min-w-0 flex-1 bg-transparent text-sm text-zinc-200 outline-none placeholder:text-zinc-600"
            placeholder={projectId ? `Search ${project?.name ?? 'this project'}…` : 'Search across every project…'}
            aria-label={projectId ? 'Search active project' : 'Search all projects'}
          />
          <span className="hidden rounded-md border border-edge bg-panel2 px-2 py-0.5 text-[10px] font-semibold tracking-wider text-zinc-500 uppercase sm:block">
            {projectId ? 'Project' : 'Global'}
          </span>
        </div>
      </form>
      <ThemeToggle compact />
    </header>
  )
}

function NotFoundPage() {
  return (
    <div className="py-20 text-center">
      <div className="text-3xl font-semibold text-zinc-300">404</div>
      <p className="mt-2 text-sm text-zinc-500">This page does not exist.</p>
      <Link to="/" className="btn btn-accent mt-5">Back to projects</Link>
    </div>
  )
}

/** The editor now lives on the media page itself (default tab); keep old links working. */
function LegacyEditorRedirect() {
  const { id = '' } = useParams()
  const location = useLocation()
  return <Navigate to={`/media/${id}${location.search}`} replace />
}

function AppRoutes({ user }: { user: UserOut }) {
  return (
    <Routes>
      <Route path="/" element={<ProjectsPage />} />
      <Route path="/projects/:id" element={<LibraryPage />} />
      <Route path="/projects/:id/pipeline" element={<ProjectPipelinePage />} />
      <Route path="/projects/:id/search" element={<SearchPage />} />
      <Route path="/projects/:id/speakers" element={<ProjectSpeakersPage />} />
      <Route path="/projects/:id/voices" element={<VoicesPage />} />
      <Route path="/projects/:id/realtime" element={<RealtimePage />} />
      <Route path="/projects/:id/settings" element={<ProjectSettingsPage />} />
      <Route path="/media/:id" element={<MediaDetailPage />} />
      <Route path="/media/:id/edit" element={<LegacyEditorRedirect />} />
      <Route path="/search" element={<SearchPage />} />
      <Route path="/speakers" element={<SpeakersPage />} />
      <Route path="/realtime" element={<RealtimePage />} />
      <Route path="/voice-lab" element={<VoiceLabPage />} />
      <Route path="/voices" element={<VoicesPage />} />
      {user.role === 'admin' ? <Route path="/settings" element={<SettingsPage />} /> : null}
      {user.role === 'admin' ? <Route path="/users" element={<UsersPage />} /> : null}
      {user.role === 'admin' ? <Route path="/developer" element={<DeveloperPage />} /> : null}
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}

function AuthenticatedApp({ user, onLogout }: { user: UserOut; onLogout: () => void }) {
  const { events, connected } = useEvents()

  return (
    <ProjectScopeProvider>
      <UploadProvider>
        <div className="flex h-dvh flex-col overflow-hidden bg-ink text-zinc-300">
          <div className="flex min-h-0 flex-1">
            <SideNav user={user} onLogout={onLogout} />
            <div className="flex min-w-0 flex-1 flex-col">
              <ScopeSearch />
              <main className="app-canvas min-w-0 flex-1 overflow-y-auto px-4 py-6 lg:px-8 lg:py-7">
                <AppRoutes user={user} />
              </main>
            </div>
          </div>
          <JobsBar events={events} connected={connected} />
          <Toasts events={events} />
        </div>
      </UploadProvider>
    </ProjectScopeProvider>
  )
}

function PublicThemeControl() {
  return <div className="fixed top-4 right-4 z-50"><ThemeToggle /></div>
}

export default function App() {
  const queryClient = useQueryClient()
  const sessionExpired = useSyncExternalStore(
    subscribeSessionState,
    getSessionExpired,
    () => false,
  )
  const auth = useQuery({
    queryKey: ['auth-user'],
    queryFn: () => api.get<UserOut>('/auth/me'),
    retry: false,
    staleTime: 60_000,
  })

  if (auth.isLoading) {
    return <div className="flex min-h-screen items-center justify-center bg-ink text-sm text-zinc-500"><PublicThemeControl />Loading Studio…</div>
  }
  if (auth.isError) {
    if (auth.error instanceof ApiError && auth.error.status === 401) {
      return <><PublicThemeControl /><LoginPage onLogin={(user) => {
        queryClient.setQueryData(['auth-user'], user)
        void auth.refetch()
      }} /></>
    }
    return <div className="flex min-h-screen items-center justify-center bg-ink px-4 text-red-300"><PublicThemeControl />{String(auth.error)}</div>
  }
  if (!auth.data) return null
  if (auth.data.must_change_password) {
    return <><PublicThemeControl /><ChangePasswordPage user={auth.data} onChanged={(user) => {
      void user
      void auth.refetch()
    }} /></>
  }
  return (
    <>
      <AuthenticatedApp user={auth.data} onLogout={() => {
        void api.post<void>('/auth/logout').finally(() => { window.location.assign('/') })
      }} />
      {sessionExpired ? (
        <div className="fixed inset-0 z-[120] overflow-y-auto bg-black/70 backdrop-blur-sm">
          <LoginPage expired initialEmail={auth.data.email} onLogin={(user) => {
            queryClient.setQueryData(['auth-user'], user)
            void queryClient.invalidateQueries()
          }} />
        </div>
      ) : null}
    </>
  )
}
