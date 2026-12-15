// Copyright (c) 2026 Axara Pty Ltd.
// SPDX-License-Identifier: AGPL-3.0-or-later
import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import axios from 'axios';
import { endpoints, api } from '../services/api';
import { useAuth } from '../context/AuthContext';
import {
  ArrowLeft,
  AlertTriangle,
  Clock,
  Server,
  User,
  ExternalLink,
  CheckCircle,
  XCircle,
  MessageSquare,
  Brain,
} from 'lucide-react';
import * as edition from '@edition';
import { ticketToolName } from '../constants';

const OPEN_STATUSES = ['open', 'acknowledged', 'in_progress', 'investigating'];
const NOTE_MIN = 10;
const NOTE_MAX = 4000;

/**
 * Dialog to resolve an incident by hand: a required resolution note, sent to the incident
 * and to its ticket.
 * @param {object} props - incident, onClose.
 * @returns {JSX.Element} The dialog.
 */
function ResolveDialog({ incident, onClose }) {
  const [note, setNote] = useState('');
  const queryClient = useQueryClient();
  const trimmed = note.trim();
  const valid = trimmed.length >= NOTE_MIN && trimmed.length <= NOTE_MAX;
  const resolve = useMutation({
    mutationFn: () => api.post(`/incidents/${incident.id}/resolve`, { resolution_notes: trimmed }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['incident', incident.id] });
      queryClient.invalidateQueries({ queryKey: ['incidents'] });
      onClose();
    },
  });
  const error = resolve.error?.response?.data?.detail;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-lg rounded-lg border border-gray-700 bg-gray-800 p-5 space-y-4">
        <h2 className="text-lg font-semibold text-white">Resolve incident</h2>
        <p className="text-sm text-gray-400">
          The note is saved with the incident
          {incident.ticket_ref ? ` and added to ticket ${incident.ticket_ref}, which is resolved too` : ''}.
          If the monitor is still failing, its next failure opens a new incident.
        </p>
        <label htmlFor="resolution-note" className="block text-sm text-gray-300">
          Resolution note
        </label>
        <textarea
          id="resolution-note"
          rows={6}
          value={note}
          onChange={e => setNote(e.target.value)}
          maxLength={NOTE_MAX}
          placeholder="What was the cause, and what fixed it?"
          className="w-full rounded border border-gray-600 bg-gray-900 p-2 text-sm text-white"
        />
        <p className="text-xs text-gray-500">
          {trimmed.length < NOTE_MIN ? `At least ${NOTE_MIN} characters.` : `${trimmed.length} / ${NOTE_MAX}`}
        </p>
        {resolve.isError && (
          <p className="text-sm text-red-400">
            {typeof error === 'string' ? error : 'The incident could not be resolved.'}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-700">
            Cancel
          </button>
          <button
            onClick={() => resolve.mutate()}
            disabled={!valid || resolve.isPending}
            className="rounded bg-green-600 px-3 py-1.5 text-sm text-white hover:bg-green-500 disabled:opacity-40"
          >
            {resolve.isPending ? 'Resolving…' : 'Resolve'}
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * Load one incident with its analysis, comments, ticket and plugin fields.
 * @param {string} id - Incident id.
 * @returns {Promise<object>} The incident.
 */
const fetchIncident = async (id) => {
  const { data } = await endpoints.incident(id);
  return data;
};

/**
 * Download the incident's attached screenshot through the API and save it in the browser.
 * @param {object} incident - Incident with id and attachment path.
 * @returns {Promise<void>}
 */
const handleDownloadAttachment = async (incident) => {
  try {
    const response = await endpoints.incidentAttachmentDownload(incident.id);

    // Derive filename from incident.attachment (the path), fallback to a default
    const filename = incident.attachment
      ? incident.attachment.split(/[\\/]/).pop()
      : `NA`;

    // Create a blob URL and trigger a browser download
    const blobUrl = window.URL.createObjectURL(response.data);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();

    document.body.removeChild(link);
    window.URL.revokeObjectURL(blobUrl);
  } catch (err) {
    console.error('Attachment download failed:', err);
    // Optional: show a toast/banner. Don't expose the raw error message
    // — it may contain backend details that aren't operator-friendly.
    alert('Could not download attachment. Please try again or contact support.');
  }
};
  
/**
 * Incident status pill.
 * @param {{status: string}} props
 * @returns {JSX.Element}
 */
function StatusBadge({ status }) {
  const styles = {
    open:        'bg-red-500/20 text-red-400 border border-red-500/30',
    investigating:'bg-yellow-500/20 text-yellow-400 border border-yellow-500/30',
    resolved:    'bg-green-500/20 text-green-400 border border-green-500/30',
    closed:      'bg-gray-500/20 text-gray-400 border border-gray-500/30',
  };
  return (
    <span className={`px-2.5 py-1 rounded-full text-xs font-medium ${styles[status] ?? styles.open}`}>
      {status?.toUpperCase()}
    </span>
  );
}

/**
 * Severity pill.
 * @param {{severity: string}} props
 * @returns {JSX.Element}
 */
function SeverityBadge({ severity }) {
  const styles = {
    critical: 'bg-red-600 text-white',
    high:     'bg-orange-500 text-white',
    medium:   'bg-yellow-500 text-black',
    low:      'bg-blue-500 text-white',
  };
  return (
    <span className={`px-2.5 py-1 rounded-sm text-xs font-bold ${styles[severity] ?? styles.low}`}>
      {severity?.toUpperCase()}
    </span>
  );
}

/**
 * One labelled value in the details card.
 * @param {{icon: Function, label: string, value: any}} props
 * @returns {JSX.Element}
 */
function InfoRow({ icon: Icon, label, value }) {
  return (
    <div className="flex items-start gap-3 py-3 border-b border-gray-700 last:border-0">
      <Icon size={16} className="text-gray-400 mt-0.5 shrink-0" />
      <div className="flex-1 min-w-0">
        <p className="text-xs text-gray-400 mb-0.5">{label}</p>
        <p className="text-sm text-white wrap-break-word">{value ?? '—'}</p>
      </div>
    </div>
  );
}

/**
 * Titled card container.
 * @param {{title: string, icon?: Function, children: any}} props
 * @returns {JSX.Element}
 */
function Card({ title, icon: Icon, children }) {
  return (
    <div className="bg-gray-800 rounded-xl border border-gray-700">
      <div className="flex items-center gap-2 px-5 py-4 border-b border-gray-700">
        {Icon && <Icon size={16} className="text-blue-400" />}
        <h2 className="text-sm font-semibold text-white">{title}</h2>
      </div>
      <div className="px-5 py-4">{children}</div>
    </div>
  );
}

/**
 * Incident detail page: status, analysis, ticket, comments, actions and edition cards.
 * @returns {JSX.Element}
 */
export default function IncidentDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const [resolving, setResolving] = useState(false);

  const { data: incident, isLoading, isError } = useQuery({
    queryKey: ['incident', id],
    queryFn: () => fetchIncident(id),
    refetchInterval: 30000,
  });

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64 text-gray-400">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
      </div>
    );
  }

  if (isError || !incident) {
    return (
      <div className="flex flex-col items-center justify-center h-64 gap-3 text-gray-400">
        <XCircle size={40} className="text-red-400" />
        <p>Incident not found or failed to load.</p>
        <button
          onClick={() => navigate('/incidents')}
          className="text-blue-400 hover:underline text-sm"
        >
          Back to Incidents
        </button>
      </div>
    );
  }

  return (
    <div className="max-w-5xl mx-auto space-y-6">

      {/* Header */}
      <div className="flex items-start gap-4">
        <button
          onClick={() => navigate('/incidents')}
          className="mt-1 text-gray-400 hover:text-white transition-colors"
        >
          <ArrowLeft size={20} />
        </button>
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-1">
            <StatusBadge status={incident.status} />
            <SeverityBadge severity={incident.severity} />
            {edition.IncidentBadges && <edition.IncidentBadges incident={incident} />}
          </div>
          <h1 className="text-xl font-bold text-white leading-snug">
            {incident.title}
          </h1>
          <p className="text-sm text-gray-400 mt-1">ID: {incident.id}</p>
        </div>
        {isAdmin && OPEN_STATUSES.includes(incident.status) && (
          <button
            onClick={() => setResolving(true)}
            className="flex items-center gap-1.5 rounded bg-green-600 px-3 py-1.5 text-sm text-white hover:bg-green-500"
          >
            <CheckCircle size={16} /> Resolve
          </button>
        )}
      </div>
      {resolving && <ResolveDialog incident={incident} onClose={() => setResolving(false)} />}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">

        {/* Left column */}
        <div className="lg:col-span-2 space-y-6">

          {/* Resolution (by hand: the note and the administrator from its comment) */}
          {incident.resolution_notes && (
            <Card title="Resolution" icon={CheckCircle}>
              <p className="text-sm text-gray-300 whitespace-pre-wrap">{incident.resolution_notes}</p>
              {(() => {
                const c = (incident.comments || [])
                  .filter(x => x.comment_type === 'resolution')
                  .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)))
                  .slice(-1)[0];
                return c ? (
                  <p className="text-xs text-gray-500 mt-2">
                    Resolved by {c.created_by}{c.created_at ? `, ${new Date(c.created_at).toLocaleString()}` : ''}
                  </p>
                ) : null;
              })()}
            </Card>
          )}

          {/* Description */}
          <Card title="Description" icon={AlertTriangle}>
            <p className="text-sm text-gray-300 whitespace-pre-wrap leading-relaxed">
              {incident.description ?? 'No description provided.'}
            </p>
          </Card>

          {/* LLM Analysis */}
          {incident.llm_analysis && (
            <Card title="AI Analysis" icon={Brain}>
              <p className="text-sm text-gray-300 whitespace-pre-wrap leading-relaxed">
                {incident.llm_analysis}
              </p>
            </Card>
          )}

          {/* Similar Incidents */}
          {incident.similar_incidents?.length > 0 && (
            <Card title="Similar Past Incidents" icon={MessageSquare}>
              <div className="space-y-3">
                {incident.similar_incidents.map((sim, idx) => (
                  <div
                    key={idx}
                    className="p-3 bg-gray-700/50 rounded-lg border border-gray-600"
                  >
                    <p className="text-sm text-white font-medium">{sim.title}</p>
                    {sim.resolution && (
                      <p className="text-xs text-gray-400 mt-1">
                        Resolution: {sim.resolution}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </Card>
          )}

          {edition.IncidentDetailCards && <edition.IncidentDetailCards incident={incident} Card={Card} />}

        </div>

        {/* Right column */}
        <div className="space-y-6">

          {/* Details */}
          <Card title="Details">
            <InfoRow icon={Clock}  label="Created"  value={incident.created_at
              ? new Date(incident.created_at).toLocaleString() : null} />
            <InfoRow icon={Clock}  label="Resolved" value={incident.resolved_at
              ? new Date(incident.resolved_at).toLocaleString() : 'Ongoing'} />
            {incident.failure_count > 1 && (
              <InfoRow icon={AlertTriangle} label="Failures" value={
                `${incident.failure_count}` + (incident.last_failure_at
                  ? `, last ${new Date(incident.last_failure_at).toLocaleString()}` : '')} />
            )}
            <InfoRow icon={Server} label="Server"   value={incident.server_hostname} />
            <InfoRow icon={User}   label="Assignee" value={incident.assignee} />
          </Card>

          {/* External Tickets */}
          <Card title="External Ticket">
            {incident.ticket_ref ? (
              <div className="flex items-center justify-between py-2">
                <span className="text-sm text-gray-300">{ticketToolName(incident.ticket_provider)}</span>
                {incident.ticket_url ? (
                  <a href={incident.ticket_url}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center gap-1 text-blue-400 hover:underline text-sm"
                  >
                    {incident.ticket_ref}
                    <ExternalLink size={12} />
                  </a>
                ) : (
                  <span className="text-sm text-gray-300">{incident.ticket_ref}</span>
                )}
              </div>
            ) : (
              <p className="text-sm text-gray-500 py-2">No ticket</p>
            )}
          </Card>

          {/* Attachment */}
          {incident.attachment && (
            <Card title="Attachment">
              <div className="space-y-2">
                <p className="text-xs text-gray-400 break-all font-mono">
                  {incident.attachment.split(/[\\/]/).pop()}
                </p>
                <button
                  type="button"
                  onClick={() => handleDownloadAttachment(incident)}
                  className="flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 hover:bg-blue-700
                     text-white rounded-lg text-sm transition-colors"
                >
                  <ExternalLink size={12} />
                  Download screenshot
                </button>
              </div>
            </Card>
          )}

          {/* Application */}
          {incident.application && (
            <Card title="Application">
              <InfoRow
                icon={Server}
                label="Name"
                value={incident.application_name}
              />
              <InfoRow
                icon={CheckCircle}
                label="Environment"
                value={incident.application.environment}
              />
            </Card>
          )}

        </div>
      </div>
    </div>
  );
}
