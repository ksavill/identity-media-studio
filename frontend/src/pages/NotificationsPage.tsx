import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AdvancedSection } from '../components/AdvancedSection'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { api } from '../lib/api'
import type {
  NotificationChannelEndpointOut,
  NotificationChannelPlatform,
  NotificationEventType,
  NotificationListOut,
  NotificationOut,
  NotificationPreferenceOut,
  NotificationStatusOut,
} from '../lib/api'
import { formatDate } from '../lib/format'
import { showToast } from '../lib/toast'

const CATEGORIES: Array<{
  id: NotificationEventType
  label: string
  detail: string
}> = [
  { id: 'review_assignment', label: 'Review assignments', detail: 'A production review is assigned to you.' },
  { id: 'review_mention', label: 'Review mentions', detail: 'A teammate explicitly mentions you.' },
  { id: 'review_comment', label: 'Review comments', detail: 'Someone comments on a review assigned to you.' },
  { id: 'review_status', label: 'Review status', detail: 'An assigned review changes state.' },
  { id: 'due_reminder', label: 'Due-soon reminders', detail: 'Assigned reviews due in the next 24 hours.' },
]

const EVENT_LABELS = Object.fromEntries(
  CATEGORIES.map((category) => [category.id, category.label]),
) as Record<NotificationEventType, string>

function Preferences({
  value,
  status,
  channels,
}: {
  value: NotificationPreferenceOut
  status: NotificationStatusOut | undefined
  channels: NotificationChannelEndpointOut[]
}) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState(value)

  useEffect(() => setForm(value), [value])

  const save = useMutation({
    mutationFn: () => api.put<NotificationPreferenceOut>(
      '/notifications/preferences',
      {
        in_app_enabled: form.in_app_enabled,
        email_enabled: form.email_enabled,
        slack_enabled: form.slack_enabled,
        teams_enabled: form.teams_enabled,
        event_types: form.event_types,
        email_mode: form.email_mode,
        timezone: form.timezone,
        digest_hour: form.digest_hour,
        mute_own_actions: form.mute_own_actions,
      },
    ),
    onSuccess: (saved) => {
      setForm(saved)
      queryClient.setQueryData(['notification-preferences'], saved)
      void queryClient.invalidateQueries({ queryKey: ['notification-status'] })
      showToast('ok', 'Notification preferences saved.')
    },
  })

  return (
    <AdvancedSection
      id="notifications.preferences"
      label="Delivery preferences"
      count={14}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex items-start gap-3 rounded-lg border border-edge bg-ink/40 p-3">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={form.in_app_enabled}
            onChange={(event) => setForm((current) => ({
              ...current,
              in_app_enabled: event.target.checked,
            }))}
          />
          <span>
            <span className="block text-sm font-medium text-zinc-200">In-app inbox</span>
            <span className="mt-1 block text-xs text-zinc-500">
              Keep private, durable notifications in Studio.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-3 rounded-lg border border-edge bg-ink/40 p-3">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={form.email_enabled}
            onChange={(event) => setForm((current) => ({
              ...current,
              email_enabled: event.target.checked,
            }))}
          />
          <span>
            <span className="block text-sm font-medium text-zinc-200">Email</span>
            <span className="mt-1 block text-xs text-zinc-500">
              Send privacy-bounded messages through the deployment SMTP relay.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-3 rounded-lg border border-edge bg-ink/40 p-3">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={form.slack_enabled}
            onChange={(event) => setForm((current) => ({
              ...current,
              slack_enabled: event.target.checked,
            }))}
          />
          <span>
            <span className="block text-sm font-medium text-zinc-200">Slack</span>
            <span className="mt-1 block text-xs text-zinc-500">
              Deliver bounded summaries to your configured incoming webhook.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-3 rounded-lg border border-edge bg-ink/40 p-3">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={form.teams_enabled}
            onChange={(event) => setForm((current) => ({
              ...current,
              teams_enabled: event.target.checked,
            }))}
          />
          <span>
            <span className="block text-sm font-medium text-zinc-200">Microsoft Teams</span>
            <span className="mt-1 block text-xs text-zinc-500">
              Deliver Adaptive Cards through a Teams Workflows webhook.
            </span>
          </span>
        </label>
      </div>

      {form.email_enabled && !value.email_transport_configured ? (
        <div className="mt-3 rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-xs text-amber-200">
          Email is not configured by this deployment. Your preference is retained, but
          queued messages cannot leave Studio until an administrator configures SMTP.
        </div>
      ) : null}
      {(['slack', 'teams'] as const).map((platform) => (
        form[`${platform}_enabled`] && !channels.find(
          (channel) => channel.platform === platform,
        )?.configured ? (
          <div
            key={platform}
            className="mt-3 rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-xs text-amber-200"
          >
            {platform === 'slack' ? 'Slack' : 'Microsoft Teams'} is enabled but has
            no saved destination. Configure one below before notifications can be sent.
          </div>
        ) : null
      ))}

      <div className="mt-5 space-y-2">
        {CATEGORIES.map((category) => (
          <label key={category.id} className="flex items-start gap-3 rounded-lg px-2 py-1.5 hover:bg-ink/40">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={form.event_types.includes(category.id)}
              onChange={(event) => setForm((current) => ({
                ...current,
                event_types: event.target.checked
                  ? [...current.event_types, category.id]
                  : current.event_types.filter((item) => item !== category.id),
              }))}
            />
            <span>
              <span className="block text-sm text-zinc-300">{category.label}</span>
              <span className="block text-[11px] text-zinc-600">{category.detail}</span>
            </span>
          </label>
        ))}
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-3">
        <label>
          <span className="label">Email timing</span>
          <select
            className="input mt-1 w-full"
            disabled={!form.email_enabled}
            value={form.email_mode}
            onChange={(event) => setForm((current) => ({
              ...current,
              email_mode: event.target.value as 'immediate' | 'daily',
            }))}
          >
            <option value="immediate">Immediately</option>
            <option value="daily">Daily digest</option>
          </select>
        </label>
        <label>
          <span className="label">IANA timezone</span>
          <input
            className="input mt-1 w-full"
            disabled={!form.email_enabled || form.email_mode !== 'daily'}
            value={form.timezone}
            placeholder={Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'}
            onChange={(event) => setForm((current) => ({
              ...current,
              timezone: event.target.value,
            }))}
          />
        </label>
        <label>
          <span className="label">Digest hour</span>
          <select
            className="input mt-1 w-full"
            disabled={!form.email_enabled || form.email_mode !== 'daily'}
            value={form.digest_hour}
            onChange={(event) => setForm((current) => ({
              ...current,
              digest_hour: Number(event.target.value),
            }))}
          >
            {Array.from({ length: 24 }, (_, hour) => (
              <option key={hour} value={hour}>
                {hour.toString().padStart(2, '0')}:00
              </option>
            ))}
          </select>
        </label>
      </div>

      <label className="mt-4 flex items-center gap-2 text-xs text-zinc-400">
        <input
          type="checkbox"
          checked={form.mute_own_actions}
          onChange={(event) => setForm((current) => ({
            ...current,
            mute_own_actions: event.target.checked,
          }))}
        />
        Do not notify me about my own actions
      </label>

      <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-edge pt-4">
        <div className="text-[11px] text-zinc-600">
          SMTP: {value.email_transport_configured ? 'configured' : value.email_transport}
          {status ? (
            <span>
              {' · '}channels {status.pending_channel_count} pending /{' '}
              {status.failed_channel_count} failed
            </span>
          ) : null}
          {status ? ` · ${status.pending_email_count} pending · ${status.failed_email_count} failed` : ''}
        </div>
        <button
          type="button"
          className="btn btn-accent"
          disabled={save.isPending}
          onClick={() => save.mutate()}
        >
          {save.isPending ? 'Saving…' : 'Save preferences'}
        </button>
      </div>
      {save.isError ? <div className="mt-3"><ErrorNote error={save.error} /></div> : null}
    </AdvancedSection>
  )
}

const CHANNEL_COPY: Record<NotificationChannelPlatform, {
  label: string
  placeholder: string
  detail: string
}> = {
  slack: {
    label: 'Slack',
    placeholder: 'https://hooks.slack.com/services/…',
    detail: 'Create an incoming webhook for the Slack destination you control.',
  },
  teams: {
    label: 'Microsoft Teams',
    placeholder: 'https://…logic.azure.com/…/triggers/manual/paths/invoke?…',
    detail: 'Use the URL from a Teams Workflows “webhook request received” trigger.',
  },
}

function ChannelDestinations({
  channels,
}: {
  channels: NotificationChannelEndpointOut[]
}) {
  const queryClient = useQueryClient()
  const [urls, setUrls] = useState<Record<NotificationChannelPlatform, string>>({
    slack: '',
    teams: '',
  })
  const [removeTarget, setRemoveTarget] = useState<NotificationChannelPlatform | null>(null)

  const configure = useMutation({
    mutationFn: ({
      platform,
      webhookUrl,
    }: {
      platform: NotificationChannelPlatform
      webhookUrl: string
    }) => api.put<NotificationChannelEndpointOut>(
      `/notifications/channels/${platform}`,
      { webhook_url: webhookUrl, is_active: true },
    ),
    onSuccess: (saved) => {
      setUrls((current) => ({ ...current, [saved.platform]: '' }))
      void queryClient.invalidateQueries({ queryKey: ['notification-channels'] })
      showToast('ok', `${CHANNEL_COPY[saved.platform].label} destination saved.`)
    },
  })
  const toggle = useMutation({
    mutationFn: ({
      platform,
      isActive,
    }: {
      platform: NotificationChannelPlatform
      isActive: boolean
    }) => api.patch<NotificationChannelEndpointOut>(
      `/notifications/channels/${platform}`,
      { is_active: isActive },
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['notification-channels'] })
    },
  })
  const remove = useMutation({
    mutationFn: (platform: NotificationChannelPlatform) => api.del<void>(
      `/notifications/channels/${platform}`,
    ),
    onSuccess: (_, platform) => {
      setRemoveTarget(null)
      void queryClient.invalidateQueries({ queryKey: ['notification-channels'] })
      showToast('ok', `${CHANNEL_COPY[platform].label} destination removed.`)
    },
  })

  return (
    <AdvancedSection
      id="notifications.destinations"
      label="Slack & Teams destinations"
    >
      <div className="mb-4 rounded-md border border-amber-400/20 bg-amber-400/5 px-3 py-2 text-xs leading-relaxed text-amber-100/80">
        These URLs are secrets and are encrypted at rest. Choose a private destination
        appropriate for assignment summaries. Studio never includes raw comments or
        biometric evidence in these messages, but the destination can still expose the
        bounded title and status.
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {channels.map((channel) => {
          const copy = CHANNEL_COPY[channel.platform]
          return (
            <div key={channel.platform} className="rounded-lg border border-edge bg-ink/40 p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-zinc-200">{copy.label}</h3>
                  <p className="mt-1 text-xs leading-relaxed text-zinc-500">{copy.detail}</p>
                </div>
                <span className={`rounded-full px-2 py-0.5 text-[10px] ${
                  channel.is_active
                    ? 'bg-emerald-400/10 text-emerald-300'
                    : 'bg-zinc-700/50 text-zinc-500'
                }`}>
                  {channel.configured
                    ? (channel.is_active ? 'active' : 'disabled')
                    : 'not configured'}
                </span>
              </div>
              {channel.configured ? (
                <div className="mt-3 text-[11px] text-zinc-500">
                  Saved host: <span className="font-mono text-zinc-400">{channel.host}</span>
                  {channel.last_delivery_at
                    ? ` · last delivered ${formatDate(channel.last_delivery_at)}`
                    : ''}
                  {channel.last_error ? (
                    <div className="mt-1 text-red-300">Last error: {channel.last_error}</div>
                  ) : null}
                </div>
              ) : null}
              <label className="mt-3 block">
                <span className="label">
                  {channel.configured ? 'Replace secret webhook URL' : 'Secret webhook URL'}
                </span>
                <input
                  className="input mt-1 w-full font-mono text-xs"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={urls[channel.platform]}
                  placeholder={copy.placeholder}
                  onChange={(event) => setUrls((current) => ({
                    ...current,
                    [channel.platform]: event.target.value,
                  }))}
                />
              </label>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  className="btn btn-accent"
                  disabled={!urls[channel.platform].trim() || configure.isPending}
                  onClick={() => configure.mutate({
                    platform: channel.platform,
                    webhookUrl: urls[channel.platform].trim(),
                  })}
                >
                  {channel.configured ? 'Replace URL' : 'Save destination'}
                </button>
                {channel.configured ? (
                  <>
                    <button
                      type="button"
                      className="btn"
                      disabled={toggle.isPending}
                      onClick={() => toggle.mutate({
                        platform: channel.platform,
                        isActive: !channel.is_active,
                      })}
                    >
                      {channel.is_active ? 'Disable' : 'Enable'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger"
                      disabled={remove.isPending}
                      onClick={() => setRemoveTarget(channel.platform)}
                    >
                      Remove
                    </button>
                  </>
                ) : null}
              </div>
            </div>
          )
        })}
      </div>
      {configure.isError ? <div className="mt-3"><ErrorNote error={configure.error} /></div> : null}
      {toggle.isError ? <div className="mt-3"><ErrorNote error={toggle.error} /></div> : null}
      {remove.isError ? <div className="mt-3"><ErrorNote error={remove.error} /></div> : null}
      <ConfirmDialog
        busy={remove.isPending}
        confirmLabel="Remove destination"
        description={removeTarget ? (
          `The saved ${CHANNEL_COPY[removeTarget].label} webhook URL will be deleted and deliveries to it will stop until a new URL is saved.`
        ) : undefined}
        open={removeTarget !== null}
        title="Remove this destination?"
        tone="danger"
        onCancel={() => setRemoveTarget(null)}
        onConfirm={() => {
          if (removeTarget) remove.mutate(removeTarget)
        }}
      />
    </AdvancedSection>
  )
}

function NotificationCard({
  item,
  onRead,
}: {
  item: NotificationOut
  onRead: (item: NotificationOut) => void
}) {
  const deliveryDetail = [
    item.email_delivery_status ? `email ${item.email_delivery_status}` : null,
    ...Object.entries(item.channel_delivery_statuses).map(
      ([platform, deliveryStatus]) => `${platform} ${deliveryStatus}`,
    ),
  ].filter(Boolean).join(' · ')
  return (
    <article className={`card p-4 ${item.read_at ? 'opacity-70' : 'border-violet-400/35'}`}>
      <div className="flex items-start gap-3">
        <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${item.read_at ? 'bg-zinc-700' : 'bg-violet-300'}`} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="text-[10px] font-semibold tracking-wider text-violet-300 uppercase"
              title={deliveryDetail ? `Delivery: ${deliveryDetail}` : undefined}
            >
              {EVENT_LABELS[item.event_type]}
            </span>
          </div>
          <h2 className="mt-1 text-sm font-semibold text-zinc-100">{item.title}</h2>
          <p className="mt-1 text-xs leading-relaxed text-zinc-500">{item.body}</p>
          <div className="mt-2 text-[10px] text-zinc-600">
            {formatDate(item.created_at)} · by {item.actor}
          </div>
        </div>
        <Link
          className="btn shrink-0"
          to={item.link_path}
          onClick={() => onRead(item)}
        >
          Open
        </Link>
      </div>
    </article>
  )
}

export function NotificationsPage() {
  const queryClient = useQueryClient()
  const [unreadOnly, setUnreadOnly] = useState(false)
  const notifications = useQuery({
    queryKey: ['notifications', unreadOnly],
    queryFn: () => api.get<NotificationListOut>(
      `/notifications?limit=200${unreadOnly ? '&unread_only=true' : ''}`,
    ),
  })
  const preferences = useQuery({
    queryKey: ['notification-preferences'],
    queryFn: () => api.get<NotificationPreferenceOut>('/notifications/preferences'),
  })
  const status = useQuery({
    queryKey: ['notification-status'],
    queryFn: () => api.get<NotificationStatusOut>('/notifications/status'),
  })
  const channels = useQuery({
    queryKey: ['notification-channels'],
    queryFn: () => api.get<NotificationChannelEndpointOut[]>(
      '/notifications/channels',
    ),
  })
  const markRead = useMutation({
    mutationFn: (item: NotificationOut) => api.post<NotificationOut>(
      `/notifications/${item.id}/read`,
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
    },
  })
  const readAll = useMutation({
    mutationFn: () => api.post<void>('/notifications/read-all'),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      showToast('ok', 'All notifications marked read.')
    },
  })

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Notifications"
        sub="Private assignments, mentions, due reminders, and privacy-bounded email, Slack, and Teams delivery."
      />

      <div>
        <SectionTitle right={
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-xs text-zinc-500">
              {notifications.data?.unread_count ?? 0} unread
            </span>
            <label className="flex items-center gap-2 text-xs text-zinc-400">
              <input type="checkbox" checked={unreadOnly} onChange={(event) => setUnreadOnly(event.target.checked)} />
              Unread only
            </label>
            <button
              type="button"
              className="btn"
              disabled={readAll.isPending || !(notifications.data?.unread_count ?? 0)}
              onClick={() => readAll.mutate()}
            >
              Mark all read
            </button>
          </div>
        }>Inbox</SectionTitle>
        {notifications.isLoading ? <Loading /> : notifications.error ? <ErrorNote error={notifications.error} /> : null}
        {!notifications.isLoading && !(notifications.data?.items.length ?? 0) ? (
          <Empty>{unreadOnly ? 'No unread notifications.' : 'No notifications yet.'}</Empty>
        ) : (
          <div className="space-y-2">
            {(notifications.data?.items ?? []).map((item) => (
              <NotificationCard
                key={item.id}
                item={item}
                onRead={(notification) => {
                  if (!notification.read_at) markRead.mutate(notification)
                }}
              />
            ))}
          </div>
        )}
        {markRead.isError ? <div className="mt-3"><ErrorNote error={markRead.error} /></div> : null}
        {readAll.isError ? <div className="mt-3"><ErrorNote error={readAll.error} /></div> : null}
      </div>

      <div className="mt-6 space-y-4">
        {preferences.isLoading ? <Loading /> : preferences.error ? <ErrorNote error={preferences.error} /> : preferences.data ? (
          <Preferences
            value={preferences.data}
            status={status.data}
            channels={channels.data ?? []}
          />
        ) : null}
        {channels.isLoading ? <Loading /> : channels.error ? <ErrorNote error={channels.error} /> : channels.data ? (
          <ChannelDestinations channels={channels.data} />
        ) : null}
      </div>
    </div>
  )
}
