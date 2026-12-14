import { useEffect, useState, useSyncExternalStore } from 'react'
import { Link, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, getSessionExpired, subscribeSessionState } from './lib/api'
import type { HealthOut, NotificationListOut, ReadinessOut, UserOut } from './lib/api'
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
import { IdentitiesPage } from './pages/IdentitiesPage'
import { ProjectSpeakersPage } from './pages/ProjectSpeakersPage'
import { RealtimePage } from './pages/RealtimePage'
import { VoiceLabPage } from './pages/VoiceLabPage'
import { VoicesPage } from './pages/VoicesPage'
import { SettingsPage } from './pages/SettingsPage'
import { ProjectSettingsPage } from './pages/ProjectSettingsPage'
import { ProjectPipelinePage } from './pages/ProjectPipelinePage'
import { UsersPage } from './pages/UsersPage'
import { SessionsPage } from './pages/SessionsPage'
import { DeveloperPage } from './pages/DeveloperPage'
import { ModelProvidersPage } from './pages/ModelProvidersPage'
import { EditorProjectsPage } from './pages/EditorProjectsPage'
import { VideoEditorPage } from './pages/VideoEditorPage'
import { mediaTabSearchParams } from './lib/mediaTabNavigation.mjs'
import { FaceReplacementPage } from './pages/FaceReplacementPage'
import { ReviewsPage } from './pages/ReviewsPage'
import { AutomationPage } from './pages/AutomationPage'
import { BatchRendersPage } from './pages/BatchRendersPage'
import { CapturePage } from './pages/CapturePage'
import { NotificationsPage } from './pages/NotificationsPage'
import { ChangePasswordPage, LoginPage } from './pages/LoginPage'
import { ApiError } from './lib/api'
import { UploadProvider } from './lib/uploads'
import { LocaleSelector } from './lib/i18n'
import { useI18n } from './lib/useI18n'
import { useUiState } from './lib/uiState'
import { HelpDrawer } from './components/HelpDrawer'
import { clearSensitiveClientStorage } from './lib/sensitiveStorage'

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
  if (name === 'search') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><circle cx="10.8" cy="10.8" r="6.6" strokeWidth="1.8"/><path d="m16 16 4.2 4.2" strokeWidth="1.8" strokeLinecap="round"/></svg>
  if (name === 'projects' || name === 'library') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><path d="M3.5 6.8h6l1.8 2h9.2v9.7a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5V6.8Z" strokeWidth="1.7" strokeLinejoin="round"/><path d="M3.5 9.2h17" strokeWidth="1.7"/></svg>
  if (name === 'pipeline') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><circle cx="5" cy="5" r="2" strokeWidth="1.7"/><circle cx="19" cy="12" r="2" strokeWidth="1.7"/><circle cx="5" cy="19" r="2" strokeWidth="1.7"/><path d="M7 5h3a3 3 0 0 1 3 3v1a3 3 0 0 0 3 3h1M7 19h3a3 3 0 0 0 3-3v-1a3 3 0 0 1 3-3h1" strokeWidth="1.7" strokeLinecap="round"/></svg>
  if (name === 'speakers' || name === 'users') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><circle cx="9" cy="8" r="3.2" strokeWidth="1.7"/><path d="M3.5 19c.4-4 2.2-6 5.5-6s5.1 2 5.5 6M15.2 5.4a3 3 0 0 1 0 5.2M16 13c2.8.3 4.2 2.3 4.5 5" strokeWidth="1.7" strokeLinecap="round"/></svg>
  if (name === 'voices') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><path d="M4 10v4M8 7v10M12 3.5v17M16 6v12M20 9v6" strokeWidth="1.8" strokeLinecap="round"/></svg>
  if (name === 'realtime') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><rect x="8.3" y="3" width="7.4" height="12" rx="3.7" strokeWidth="1.7"/><path d="M5 11.5a7 7 0 0 0 14 0M12 18.5V22M8.5 22h7" strokeWidth="1.7" strokeLinecap="round"/></svg>
  if (name === 'lab') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><path d="M9 3h6M10 3v5l-5.4 9.2A2.5 2.5 0 0 0 6.8 21h10.4a2.5 2.5 0 0 0 2.2-3.8L14 8V3" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"/><path d="M7.2 15h9.6" strokeWidth="1.7"/></svg>
  if (name === 'settings') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><circle cx="12" cy="12" r="3" strokeWidth="1.7"/><path d="M19.3 13.5a7.6 7.6 0 0 0 0-3l2-1.5-2-3.4-2.5 1a8 8 0 0 0-2.6-1.5L13.8 2h-3.6l-.4 3.1a8 8 0 0 0-2.6 1.5l-2.5-1-2 3.4 2 1.5a7.6 7.6 0 0 0 0 3l-2 1.5 2 3.4 2.5-1a8 8 0 0 0 2.6 1.5l.4 3.1h3.6l.4-3.1a8 8 0 0 0 2.6-1.5l2.5 1 2-3.4-2-1.5Z" strokeWidth="1.45" strokeLinejoin="round"/></svg>
  if (name === 'developer') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><path d="m8 7-5 5 5 5M16 7l5 5-5 5M14 4l-4 16" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"/></svg>
  if (name === 'logout') return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><path d="M14.5 4H6.8A1.8 1.8 0 0 0 5 5.8v12.4A1.8 1.8 0 0 0 6.8 20h7.7M13 8l4 4-4 4M9 12h8" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/></svg>
  return <svg aria-hidden="true" viewBox="0 0 24 24" className={common}><circle cx="12" cy="12" r="9" strokeWidth="1.7"/><path d="M3.5 12h17M12 3c2.4 2.5 3.6 5.5 3.6 9S14.4 18.5 12 21c-2.4-2.5-3.6-5.5-3.6-9S9.6 5.5 12 3Z" strokeWidth="1.5"/></svg>
}

function NavSection({ label, items, collapseId, dense }: { label: string; items: NavItem[]; collapseId?: string; dense?: boolean }) {
  const { pathname } = useLocation()
  const [mode] = useUiState<'simple' | 'advanced'>('mode', 'simple')
  const [storedOpen, setStoredOpen] = useUiState<boolean>(`nav.${collapseId ?? 'static'}`, mode === 'advanced')
  const containsActive = items.some((item) => item.to === pathname)
  const open = !collapseId || storedOpen || containsActive
  if (!items.length) return null
  return (
    <section className={dense ? 'mb-0' : 'mb-5'}>
      {collapseId ? (
        <button
          type="button"
          className="mb-1.5 flex w-full items-center justify-center gap-1.5 rounded-md px-3 py-1 text-[10px] font-semibold tracking-[0.16em] text-zinc-600 uppercase hover:text-zinc-400 lg:justify-start"
          aria-label={label}
          aria-expanded={open}
          onClick={() => setStoredOpen(!open)}
        >
          <span aria-hidden="true" className={`inline-block text-[8px] transition-transform ${open ? 'rotate-90' : ''}`}>▶</span>
          <span className="hidden lg:inline">{label}</span>
        </button>
      ) : (
        <div className="mb-1.5 hidden px-3 text-[10px] font-semibold tracking-[0.16em] text-zinc-600 uppercase lg:block">{label}</div>
      )}
      {!open ? null : (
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
            aria-current={pathname === item.to ? 'page' : undefined}
          >
            <span className="shrink-0"><NavIcon name={item.icon} /></span>
            <span className="hidden truncate lg:block">{item.label}</span>
            <span className="pointer-events-none fixed left-16 z-50 block rounded-md border border-edge bg-panel2 px-2 py-1 text-xs whitespace-nowrap text-zinc-200 opacity-0 shadow-lg transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 sm:left-20 lg:hidden">
              {item.label}
            </span>
          </Link>
        ))}
      </div>
      )}
    </section>
  )
}

function SideNav({ user, onLogout }: { user: UserOut; onLogout: () => void }) {
  const { t } = useI18n()
  const { projectId, project } = useProjectScope()
  const health = useQuery({
    queryKey: ['health'],
    queryFn: () => api.get<HealthOut>('/health'),
    staleTime: Infinity,
    retry: false,
  })
  const notificationBadge = useQuery({
    queryKey: ['notifications', 'navigation'],
    queryFn: () => api.get<NotificationListOut>('/notifications?unread_only=true&limit=1'),
    refetchInterval: 60_000,
  })
  // Capability-gated nav: features whose provider is unavailable hide themselves.
  const readiness = useQuery({
    queryKey: ['health', 'ready'],
    queryFn: () => api.get<ReadinessOut>('/health/ready'),
    retry: false,
    staleTime: 5 * 60_000,
  })
  const replacementAvailable = readiness.data?.capabilities?.replacement === true
  const notificationLabel = notificationBadge.data?.unread_count
    ? t('nav.notificationsCount', { count: notificationBadge.data.unread_count })
    : t('nav.notifications')

  // Scope is the organizing principle: a section holds routes of exactly one
  // scope, so nothing global ever appears under the open project. Each scope
  // keeps its own "more" fold — Simple mode shows only the essentials of both.
  const projectItems: NavItem[] = projectId ? [
    { to: `/projects/${projectId}`, label: t('nav.library'), icon: 'library' },
    { to: `/projects/${projectId}/speakers`, label: t('nav.people'), icon: 'speakers' },
    { to: `/projects/${projectId}/voices`, label: t('nav.voices'), icon: 'voices' },
    { to: `/projects/${projectId}/reviews`, label: t('nav.review'), icon: 'global' },
    { to: `/projects/${projectId}/settings`, label: t('nav.settings'), icon: 'settings' },
  ] : []
  const projectAdvancedItems: NavItem[] = projectId ? [
    { to: `/projects/${projectId}/editor`, label: t('nav.videoEditor'), icon: 'lab' },
    { to: `/projects/${projectId}/capture`, label: t('nav.liveCapture'), icon: 'realtime' },
    { to: `/projects/${projectId}/pipeline`, label: t('nav.pipeline'), icon: 'pipeline' },
    { to: `/projects/${projectId}/automation`, label: t('nav.automation'), icon: 'pipeline' },
    { to: `/projects/${projectId}/batch-renders`, label: t('nav.batchRenders'), icon: 'voices' },
    { to: `/projects/${projectId}/realtime`, label: t('nav.realtime'), icon: 'realtime' },
    ...(replacementAvailable ? [{ to: `/projects/${projectId}/replacements`, label: t('nav.faceReplacement'), icon: 'global' as IconName }] : []),
    { to: `/projects/${projectId}/search`, label: t('nav.search'), icon: 'search' },
  ] : []
  // Identical whether or not a project is open — that repetition is what teaches
  // "these belong to the whole workspace".
  const workspaceItems: NavItem[] = [
    { to: '/', label: projectId ? t('nav.allProjects') : t('nav.projects'), icon: 'projects' },
    { to: '/identities', label: t('nav.people'), icon: 'speakers' },
    // Speaker registry owns "promote to voice profile" — the start of the voice
    // workflow — so it stays visible next to the Voice library rather than
    // hiding behind a fold.
    { to: '/speakers', label: t('nav.speakerRegistry'), icon: 'speakers' },
    { to: '/voices', label: t('nav.voiceLibrary'), icon: 'voices' },
    { to: '/reviews', label: t('nav.reviewInbox'), icon: 'global' },
    { to: '/notifications', label: notificationLabel, icon: 'global' },
  ]
  const workspaceAdvancedItems: NavItem[] = [
    { to: '/voice-lab', label: t('nav.voiceLab'), icon: 'lab' },
    { to: '/realtime', label: t('nav.realtimeLab'), icon: 'realtime' },
    { to: '/search', label: t('nav.searchAll'), icon: 'search' },
  ]
  const adminItems: NavItem[] = user.role === 'admin' ? [
    { to: '/models', label: t('nav.modelsRouting'), icon: 'pipeline' },
    { to: '/settings', label: t('nav.systemSettings'), icon: 'settings' },
    { to: '/users', label: t('nav.users'), icon: 'users' },
    { to: '/developer', label: t('nav.developerApi'), icon: 'developer' },
  ] : []

  return (
    <nav className="flex w-14 shrink-0 flex-col border-r border-edge bg-panel/95 sm:w-[4.5rem] lg:w-64" aria-label={t('nav.primary')}>
      <Link to="/" className="flex h-17 items-center border-b border-edge px-2.5 sm:px-4 lg:px-5" aria-label={t('nav.home')}>
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-700 text-xs font-black tracking-tight text-white shadow-lg shadow-violet-500/20">S4</div>
        <div className="ml-3 hidden min-w-0 lg:block">
          <div className="text-sm font-bold tracking-[0.14em] text-zinc-100 uppercase">{t('nav.identityStudio')}</div>
          <div className="truncate text-[10px] text-zinc-600">{t('nav.identityAwareMedia')}</div>
        </div>
      </Link>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-4 lg:px-3">
        {projectId ? (
          <div className="mb-4 rounded-xl border border-violet-400/25 bg-violet-400/5 px-2 py-2.5 lg:px-3">
            <div className="hidden lg:block">
              <div className="text-[10px] font-semibold tracking-wider text-violet-400 uppercase">{t('nav.activeProject')}</div>
              <div className="mt-0.5 mb-2 truncate text-sm font-semibold text-zinc-200" title={project?.name}>{project?.name ?? t('nav.loadingProject')}</div>
            </div>
            <NavSection label={t('nav.thisProject')} items={projectItems} />
            <NavSection
              label={t('nav.moreProjectTools')}
              items={projectAdvancedItems}
              collapseId="project-tools"
              dense
            />
          </div>
        ) : null}
        <NavSection label={projectId ? t('nav.workspaceAllProjects') : t('nav.workspace')} items={workspaceItems} />
        <NavSection label={t('nav.moreWorkspaceTools')} items={workspaceAdvancedItems} collapseId="workspace-tools" />
        {adminItems.length ? <NavSection label={t('nav.administration')} items={adminItems} collapseId="administration" /> : null}
      </div>

      <div className="border-t border-edge px-2 py-3 lg:px-4">
        <div className="hidden lg:block">
          <div className="truncate text-xs font-medium text-zinc-400" title={user.email}>{user.email}</div>
          <div className="mt-1 flex items-center gap-1.5 text-[10px] text-zinc-600">
            <span className={`h-1.5 w-1.5 rounded-full ${health.data ? 'bg-emerald-400' : 'bg-zinc-600'}`} />
            {health.data ? `API v${health.data.version}` : t('status.apiUnreachable')}
          </div>
        </div>
        <Link
          className="mt-2 flex h-8 w-full items-center justify-center rounded-md text-xs text-zinc-500 hover:bg-panel2 hover:text-zinc-200 lg:justify-start lg:px-2"
          title={t('nav.signedInSessions')}
          to="/sessions"
        >
          <NavIcon name="users" /><span className="ml-2 hidden lg:inline">{t('nav.devices')}</span>
        </Link>
        <button className="mt-2 flex h-8 w-full items-center justify-center rounded-md text-xs text-zinc-500 hover:bg-panel2 hover:text-zinc-200 lg:justify-start lg:px-2" type="button" onClick={onLogout} title={t('nav.signOut')}>
          <NavIcon name="logout" /><span className="ml-2 hidden lg:inline">{t('nav.signOut')}</span>
        </button>
      </div>
    </nav>
  )
}

function ScopeSearch() {
  const { t } = useI18n()
  const { projectId, project } = useProjectScope()
  const navigate = useNavigate()
  const location = useLocation()
  const current = new URLSearchParams(location.search).get('q') ?? ''
  const [query, setQuery] = useState(current)
  const [helpOpen, setHelpOpen] = useState(false)

  useEffect(() => setQuery(current), [current, location.pathname])

  const section = (() => {
    const path = location.pathname
    if (path.startsWith('/media/')) return t('search.media')
    if (path.includes('/search') || path === '/search') return t('nav.search')
    if (path.includes('/speakers') || path === '/speakers') return t('nav.speakers')
    if (path === '/identities') return t('search.identities')
    if (path.includes('/voices') || path === '/voices') return t('nav.voices')
    if (path.includes('/batch-renders')) return t('nav.batchRenders')
    if (path.includes('/capture')) return t('nav.liveCapture')
    if (path === '/notifications') return t('nav.notifications')
    if (path === '/voice-lab') return t('nav.voiceLab')
    if (path.includes('/realtime') || path === '/realtime') return t('nav.realtime')
    if (path.includes('/pipeline')) return t('nav.pipeline')
    if (path.includes('/editor')) return t('nav.videoEditor')
    if (path.includes('/replacements')) return t('nav.faceReplacement')
    if (path.includes('/automation')) return t('nav.automation')
    if (path.includes('/settings') || path === '/settings') return t('nav.settings')
    if (path === '/models') return t('nav.modelsRouting')
    if (path === '/users') return t('nav.users')
    if (path === '/sessions') return t('nav.sessions')
    if (path === '/developer') return t('nav.developerApi')
    return projectId ? t('nav.library') : t('nav.projects')
  })()

  return (
    <header className="flex h-17 shrink-0 items-center gap-3 border-b border-edge bg-panel/80 px-4 backdrop-blur-xl lg:px-6">
      <nav className="hidden min-w-0 max-w-52 shrink-0 items-center gap-1.5 text-xs text-zinc-500 md:flex" aria-label={t('search.breadcrumb')}>
        {projectId ? (
          <>
            <Link to="/" className="hover:text-violet-300">{t('nav.projects')}</Link>
            <span aria-hidden="true" className="text-zinc-700">/</span>
            <Link to={`/projects/${projectId}`} className="truncate text-zinc-300 hover:text-violet-300" title={project?.name ?? t('nav.project')}>{project?.name ?? t('nav.project')}</Link>
            {section !== t('nav.library') ? <><span aria-hidden="true" className="text-zinc-700">/</span><span className="truncate">{section}</span></> : null}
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
            placeholder={projectId
              ? t('search.placeholderProject', { project: project?.name ?? t('nav.project') })
              : t('search.placeholderAll')}
            aria-label={projectId ? t('search.activeProject') : t('search.allProjects')}
          />
          <span className="hidden rounded-md border border-edge bg-panel2 px-2 py-0.5 text-[10px] font-semibold tracking-wider text-zinc-500 uppercase sm:block">
            {projectId ? t('nav.project') : t('search.global')}
          </span>
        </div>
      </form>
      <ModeToggle />
      <button
        type="button"
        className="shrink-0 rounded-md border border-edge bg-panel2 px-2.5 py-1 text-xs font-semibold text-zinc-400 hover:text-zinc-200"
        title={t('nav.help')}
        aria-label={t('nav.help')}
        onClick={() => setHelpOpen(true)}
      >
        ?
      </button>
      <LocaleSelector compact />
      <ThemeToggle compact />
      <HelpDrawer open={helpOpen} onClose={() => setHelpOpen(false)} pathname={location.pathname} />
    </header>
  )
}

/** Workspace-wide Simple/Advanced switch: Simple keeps the essentials visible; Advanced expands every fold by default. */
function ModeToggle() {
  const { t } = useI18n()
  const [mode, setMode] = useUiState<'simple' | 'advanced'>('mode', 'simple')
  return (
    <button
      type="button"
      className="hidden shrink-0 rounded-md border border-edge bg-panel2 px-2.5 py-1 text-xs text-zinc-400 hover:text-zinc-200 sm:block"
      title={t('mode.title')}
      aria-pressed={mode === 'advanced'}
      onClick={() => setMode(mode === 'simple' ? 'advanced' : 'simple')}
    >
      {mode === 'simple' ? t('mode.simple') : t('mode.advanced')}
    </button>
  )
}

function NotFoundPage() {
  const { t } = useI18n()
  return (
    <div className="py-20 text-center">
      <div className="text-3xl font-semibold text-zinc-300">404</div>
      <p className="mt-2 text-sm text-zinc-500">{t('notFound.message')}</p>
      <Link to="/" className="btn btn-accent mt-5">{t('notFound.back')}</Link>
    </div>
  )
}

/** Friendly gate for admin-only routes — never a bare 404 for a real page. */
function AccessDeniedPage() {
  const { t } = useI18n()
  return (
    <div className="py-20 text-center">
      <div className="text-lg font-semibold text-zinc-300">{t('access.adminRequired')}</div>
      <p className="mt-2 text-sm text-zinc-500">{t('access.adminRequiredBody')}</p>
      <Link to="/" className="btn btn-accent mt-5">{t('notFound.back')}</Link>
    </div>
  )
}

/** The editor now lives on the media page itself; keep old links working. */
function LegacyEditorRedirect() {
  const { id = '' } = useParams()
  const location = useLocation()
  const query = mediaTabSearchParams(new URLSearchParams(location.search), 'editor')
  return <Navigate to={`/media/${id}?${query.toString()}`} replace />
}

function AppRoutes({ user }: { user: UserOut }) {
  return (
    <Routes>
      <Route path="/" element={<ProjectsPage />} />
      <Route path="/projects/:id" element={<LibraryPage />} />
      <Route path="/projects/:id/pipeline" element={<ProjectPipelinePage />} />
      <Route path="/projects/:id/editor" element={<EditorProjectsPage />} />
      <Route path="/projects/:id/editor/:editProjectId" element={<VideoEditorPage />} />
      <Route path="/projects/:id/replacements" element={<FaceReplacementPage />} />
      <Route path="/projects/:id/reviews" element={<ReviewsPage />} />
      <Route path="/projects/:id/automation" element={<AutomationPage />} />
      <Route path="/projects/:id/search" element={<SearchPage user={user} />} />
      <Route path="/projects/:id/speakers" element={<ProjectSpeakersPage />} />
      <Route path="/projects/:id/voices" element={<VoicesPage user={user} />} />
      <Route path="/projects/:id/batch-renders" element={<BatchRendersPage />} />
      <Route path="/projects/:id/capture" element={<CapturePage />} />
      <Route path="/projects/:id/realtime" element={<RealtimePage />} />
      <Route path="/projects/:id/settings" element={<ProjectSettingsPage user={user} />} />
      <Route path="/media/:id" element={<MediaDetailPage />} />
      <Route path="/media/:id/edit" element={<LegacyEditorRedirect />} />
      <Route path="/search" element={<SearchPage user={user} />} />
      <Route path="/speakers" element={<SpeakersPage />} />
      <Route path="/identities" element={<IdentitiesPage />} />
      <Route path="/reviews" element={<ReviewsPage />} />
      <Route path="/notifications" element={<NotificationsPage />} />
      <Route path="/realtime" element={<RealtimePage />} />
      <Route path="/voice-lab" element={<VoiceLabPage />} />
      <Route path="/voices" element={<VoicesPage user={user} />} />
      <Route path="/sessions" element={<SessionsPage user={user} />} />
      <Route path="/settings" element={user.role === 'admin' ? <SettingsPage /> : <AccessDeniedPage />} />
      <Route path="/models" element={user.role === 'admin' ? <ModelProvidersPage /> : <AccessDeniedPage />} />
      <Route path="/users" element={user.role === 'admin' ? <UsersPage /> : <AccessDeniedPage />} />
      <Route path="/developer" element={user.role === 'admin' ? <DeveloperPage /> : <AccessDeniedPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}

function AuthenticatedApp({ user, onLogout }: { user: UserOut; onLogout: () => void }) {
  const { events, connected } = useEvents()
  const location = useLocation()

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const main = document.getElementById('main-content')
      const heading = main?.querySelector('h1')?.textContent?.trim()
      document.title = heading ? `${heading} · Identity Media Studio` : 'Identity Media Studio'
      main?.focus({ preventScroll: true })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [location.pathname])

  return (
    <ProjectScopeProvider>
      <UploadProvider>
        <div className="flex h-dvh flex-col overflow-hidden bg-ink text-zinc-300">
          <a className="skip-link" href="#main-content">Skip to main content</a>
          <div className="sr-only" aria-live="polite" aria-atomic="true">
            {location.pathname}
          </div>
          <div className="flex min-h-0 flex-1">
            <SideNav user={user} onLogout={onLogout} />
            <div className="flex min-w-0 flex-1 flex-col">
              <ScopeSearch />
              <main
                id="main-content"
                tabIndex={-1}
                className="app-canvas min-w-0 flex-1 overflow-y-auto px-4 py-6 lg:px-8 lg:py-7"
              >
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
  const { t } = useI18n()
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
    return <div className="flex min-h-screen items-center justify-center bg-ink text-sm text-zinc-500" role="status"><PublicThemeControl />{t('app.loading')}</div>
  }
  if (auth.isError) {
    if (auth.error instanceof ApiError && auth.error.status === 401) {
      return <><PublicThemeControl /><LoginPage onLogin={(user) => {
        queryClient.setQueryData(['auth-user'], user)
        void auth.refetch()
      }} /></>
    }
    return <div className="flex min-h-screen items-center justify-center bg-ink px-4 text-red-300" role="alert"><PublicThemeControl />{String(auth.error)}</div>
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
      <div inert={sessionExpired ? true : undefined} aria-hidden={sessionExpired || undefined} className="contents">
        <AuthenticatedApp user={auth.data} onLogout={() => {
          void api.post<void>('/auth/logout').finally(() => {
            void clearSensitiveClientStorage().finally(() => {
              window.location.assign('/')
            })
          })
        }} />
      </div>
      {sessionExpired ? (
        <div
          className="fixed inset-0 z-[120] overflow-y-auto bg-black/70 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label={t('auth.sessionExpired')}
        >
          <LoginPage expired initialEmail={auth.data.email} onLogin={(user) => {
            queryClient.setQueryData(['auth-user'], user)
            void queryClient.invalidateQueries()
          }} />
        </div>
      ) : null}
    </>
  )
}
