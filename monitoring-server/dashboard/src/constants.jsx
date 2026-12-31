// Copyright (c) 2026 Axara Pty Ltd.
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Shared dashboard constants
 * Single source of truth for monitor types, colours, and status styles.
 * Import from this file rather than defining locally in each component.
 */
import { CheckCircle, AlertTriangle, XCircle, HelpCircle } from 'lucide-react';

// ── Monitor type labels ────────────────────────────────────────────────────
export const TYPE_LABELS = {
  cpu:      'CPU',
  memory:   'Memory',
  disk:     'Disk',
  network:  'Network',
  url:      'URL',
  log:      'Log',
  database: 'Database',
  process:  'Process',
  port:     'Port',
  browser:  'Browser',
  ssl:      'SSL',
};

// ── Monitor type badge colours ─────────────────────────────────────────────
export const TYPE_COLORS = {
  cpu:      'bg-blue-500/20 text-blue-300 border-blue-500/30',
  memory:   'bg-green-500/20 text-green-300 border-green-500/30',
  disk:     'bg-yellow-500/20 text-yellow-300 border-yellow-500/30',
  network:  'bg-purple-500/20 text-purple-300 border-purple-500/30',
  url:      'bg-cyan-500/20 text-cyan-300 border-cyan-500/30',
  log:      'bg-orange-500/20 text-orange-300 border-orange-500/30',
  database: 'bg-pink-500/20 text-pink-300 border-pink-500/30',
  process:  'bg-indigo-500/20 text-indigo-300 border-indigo-500/30',
  port:     'bg-teal-500/20 text-teal-300 border-teal-500/30',
  browser:  'bg-rose-500/20 text-rose-300 border-rose-500/30',
  ssl:      'bg-emerald-500/20 text-emerald-300 border-emerald-500/30',
};

// ── Severity badge colours ─────────────────────────────────────────────────
export const SEVERITY_COLORS = {
  critical: 'bg-red-500/20 text-red-400 border-red-500/30',
  high:     'bg-orange-500/20 text-orange-400 border-orange-500/30',
  medium:   'bg-yellow-500/20 text-yellow-400 border-yellow-500/30',
  low:      'bg-blue-500/20 text-blue-400 border-blue-500/30',
};

// ── Metric/check status badge colours ─────────────────────────────────────
export const STATUS_STYLES = {
  pass:    'bg-green-500/20 text-green-400 border-green-500/30',
  warning: 'bg-yellow-500/20 text-yellow-400 border-yellow-500/30',
  fail:    'bg-red-500/20 text-red-400 border-red-500/30',
  error:   'bg-orange-500/20 text-orange-400 border-orange-500/30',
};

// ── Incident status badge colours ──────────────────────────────────────────
export const INCIDENT_STATUS_STYLES = {
  open:        'bg-blue-500/20 text-blue-400 border-blue-500/30',
  in_progress: 'bg-purple-500/20 text-purple-400 border-purple-500/30',
  resolved:    'bg-green-500/20 text-green-400 border-green-500/30',
  closed:      'bg-gray-500/20 text-gray-400 border-gray-500/30',
};

// ── Server health (healthy / degraded / critical / unknown) ────────────────
// Health is not the agent's lifecycle status (active / decommissioned): the server sends
// it as `health` on /agents/ and /dashboard/servers-health.
export const HEALTH = {
  healthy:  { label: 'Healthy',  Icon: CheckCircle,   icon: 'text-green-400',
              badge: 'bg-green-500/20 text-green-400 border-green-500/30',
              border: 'border-gray-700 hover:border-green-500/50' },
  degraded: { label: 'Degraded', Icon: AlertTriangle, icon: 'text-yellow-400',
              badge: 'bg-yellow-500/20 text-yellow-400 border-yellow-500/30',
              border: 'border-yellow-500/40 hover:border-yellow-500/70' },
  critical: { label: 'Critical', Icon: XCircle,       icon: 'text-red-400',
              badge: 'bg-red-500/20 text-red-400 border-red-500/30',
              border: 'border-red-500/40 hover:border-red-500/70' },
  unknown:  { label: 'Unknown',  Icon: HelpCircle,    icon: 'text-gray-400',
              badge: 'bg-gray-500/20 text-gray-400 border-gray-500/30',
              border: 'border-gray-700 hover:border-gray-500/70' },
};

// What each health means, shown as the icon's tooltip.
const HEALTH_HELP = {
  healthy:  'Healthy: no open incident, metrics received in the last 15 minutes',
  degraded: 'Degraded: open incident (not critical)',
  critical: 'Critical: open critical incident',
  unknown:  'Unknown: no metrics in the last 15 minutes',
};

/**
 * Server health icon: green healthy, yellow degraded, red critical, grey unknown.
 * @param {{health: string, size?: number}} props
 * @returns {JSX.Element}
 */
export function HealthIcon({ health, size = 16 }) {
  const h = HEALTH[health] ?? HEALTH.unknown;
  const { Icon } = h;
  return (
    <span title={HEALTH_HELP[health] ?? HEALTH_HELP.unknown} className="inline-flex shrink-0">
      <Icon size={size} className={h.icon} aria-label={h.label} />
    </span>
  );
}

/**
 * Server health badge with the same colours as HealthIcon.
 * @param {{health: string}} props
 * @returns {JSX.Element}
 */
export function HealthBadge({ health }) {
  const h = HEALTH[health] ?? HEALTH.unknown;
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs border font-medium ${h.badge}`}>
      {h.label}
    </span>
  );
}

// ── Shared reusable badge components ──────────────────────────────────────

export function TypeBadge({ type }) {
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs border font-medium
                      ${TYPE_COLORS[type] ?? 'bg-gray-500/20 text-gray-300 border-gray-500/30'}`}>
      {TYPE_LABELS[type] ?? type}
    </span>
  );
}

/**
 * Severity badge in the shared colours.
 * @param {{severity: string}} props
 * @returns {JSX.Element}
 */
export function SeverityBadge({ severity }) {
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs border font-medium
                      ${SEVERITY_COLORS[severity] ?? SEVERITY_COLORS.low}`}>
      {severity ?? 'low'}
    </span>
  );
}

/**
 * Generic status badge in the shared colours.
 * @param {{status: string, label?: string}} props
 * @returns {JSX.Element}
 */
export function StatusBadge({ status, label }) {
  const text = label ?? status;
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs border font-medium
                      ${STATUS_STYLES[status] ?? 'bg-gray-500/20 text-gray-400 border-gray-500/30'}`}>
      {text}
    </span>
  );
}

/**
 * Incident status badge (open, in progress, resolved, ...).
 * @param {{status: string}} props
 * @returns {JSX.Element}
 */
export function IncidentStatusBadge({ status }) {
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs border font-medium
                      ${INCIDENT_STATUS_STYLES[status?.toLowerCase()] ?? 'bg-gray-500/20 text-gray-400 border-gray-500/30'}`}>
      {status?.replace('_', ' ').toUpperCase()}
    </span>
  );
}

// Display name of an ITSM ticket provider (incident.ticket_provider).
export function ticketToolName(provider) {
  const known = { jira: 'Jira', servicenow: 'ServiceNow' };
  if (!provider) return 'Ticket';
  return known[provider] ?? provider.charAt(0).toUpperCase() + provider.slice(1);
}
