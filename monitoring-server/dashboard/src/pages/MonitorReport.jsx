// Copyright (c) 2026 Axara Pty Ltd.
// SPDX-License-Identifier: AGPL-3.0-or-later
import { useState, useMemo } from 'react';
import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { api } from '../services/api';
import { BarChart2, RefreshCw, Download, ChevronLeft, ChevronRight } from 'lucide-react';

import { TYPE_LABELS, TypeBadge, StatusBadge } from '../constants';

const TIME_RANGES = [
  { label: 'All time',  value: 0    },
  { label: 'Last 1h',   value: 1    },
  { label: 'Last 6h',   value: 6    },
  { label: 'Last 1d',   value: 24   },
  { label: 'Last 2d',   value: 48   },
  { label: 'Last 3d',   value: 72   },
  { label: 'Last 7d',   value: 168  },
  { label: 'Last 30d',  value: 720  },
  { label: 'Last 90d',  value: 2160 },
];

const PAGE_SIZE = 100;

const COLUMNS = [
  ['id', 'ID'], ['hostname', 'Host'], ['application', 'Application'],
  ['environment', 'Environment'], ['type', 'Type'], ['monitor_name', 'Monitor Name'],
  ['value', 'Value'], ['status', 'Status'], ['timestamp', 'Timestamp'],
];

const selectClass = `bg-gray-800 border border-gray-700 rounded-lg px-3 py-2
                     text-sm text-gray-300 focus:outline-hidden focus:border-blue-500`;

// Monitor results filtered by application, environment, host, type, status and time range.
// The server filters, sorts and pages (the page shows a true total); Export CSV downloads
// every matching result.
export default function MonitorReport() {
  const [filterApp,       setFilterApp]       = useState('');
  const [filterEnv,       setFilterEnv]       = useState('');
  const [filterHostname,  setFilterHostname]  = useState('');
  const [filterType,      setFilterType]      = useState('');
  const [filterStatus,    setFilterStatus]    = useState('');
  const [filterHours,     setFilterHours]     = useState(1);
  const [sortField,       setSortField]       = useState('timestamp');
  const [sortDir,         setSortDir]         = useState('desc'); // most recent first
  const [exporting,       setExporting]       = useState(false);
  const [exportError,     setExportError]     = useState('');

  const toggleSort = (field) => {
    if (sortField === field) setSortDir(d => d === 'asc' ? 'desc' : 'asc');
    else { setSortField(field); setSortDir('asc'); }
  };

  const SortIcon = ({ field }) => {
    if (sortField !== field) return <span className="ml-1 text-gray-600">⇅</span>;
    return <span className="ml-1 text-blue-400">{sortDir === 'asc' ? '↑' : '↓'}</span>;
  };

  // Servers: only for the application / environment / host choices
  const {
    data: servers = [],
    refetch: refetchServers,
  } = useQuery({
    queryKey: ['report-servers'],
    queryFn:  () => api.get('/agents/').then(r => r.data),
  });

  const applications = useMemo(
    () => [...new Set(servers.map(s => s.application?.name).filter(Boolean))], [servers]);
  const environments = useMemo(
    () => [...new Set(servers.map(s => s.application?.environment).filter(Boolean))], [servers]);

  const params = useMemo(() => {
    const p = { sort: sortField, direction: sortDir };
    if (filterApp)      p.application = filterApp;
    if (filterEnv)      p.environment = filterEnv;
    if (filterHostname) p.hostname    = filterHostname;
    if (filterType)     p.metric_type = filterType;
    if (filterStatus)   p.status      = filterStatus;
    if (filterHours)    p.hours       = filterHours;
    return p;
  }, [filterApp, filterEnv, filterHostname, filterType, filterStatus, filterHours, sortField, sortDir]);

  // The page number belongs to one set of filters: any change of filter or sort shows page 1.
  const paramsKey = JSON.stringify(params);
  const [paging, setPaging] = useState({ key: paramsKey, page: 1 });
  const page = paging.key === paramsKey ? paging.page : 1;
  const setPage = (p) => setPaging({ key: paramsKey, page: p });

  const {
    data,
    isLoading,
    isFetching,
    isError,
    refetch: refetchReport,
  } = useQuery({
    queryKey: ['monitor-report', params, page],
    queryFn:  () => api.get('/metrics/report', { params: { ...params, page, page_size: PAGE_SIZE } })
                       .then(r => r.data),
    placeholderData: keepPreviousData,
  });

  const rows  = data?.items ?? [];
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const first = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const last  = Math.min(page * PAGE_SIZE, total);

  const refetch = () => { refetchServers(); refetchReport(); };

  const exportCsv = async () => {
    setExporting(true); setExportError('');
    try {
      const res = await api.get('/metrics/report.csv', { params, responseType: 'blob' });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = url;
      a.download = `monitor-report-${new Date().toISOString().replace(/[:.]/g, '-')}.csv`;
      document.body.appendChild(a); a.click(); a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      // The error body is a Blob because of responseType: read its detail if it has one.
      let detail = 'Export failed';
      try { detail = JSON.parse(await e.response.data.text()).detail || detail; } catch { /* keep default */ }
      setExportError(detail);
    } finally { setExporting(false); }
  };

  // Render
  return (
    <div className="space-y-6">

      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-3xl font-bold text-white">Monitor Report</h1>
          <p className="text-gray-400 mt-1">
            {total.toLocaleString()} result{total !== 1 ? 's' : ''}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={exportCsv} disabled={exporting || total === 0}
            className="flex items-center gap-2 px-3 py-2 bg-gray-700 hover:bg-gray-600
                       text-gray-300 rounded-lg text-sm transition-colors disabled:opacity-40">
            <Download size={14} /> {exporting ? 'Exporting…' : 'Export CSV'}
          </button>
          <button onClick={refetch}
            className="flex items-center gap-2 px-3 py-2 bg-gray-700 hover:bg-gray-600
                       text-gray-300 rounded-lg text-sm transition-colors">
            <RefreshCw size={14} className={isFetching ? 'animate-spin' : ''} /> Refresh
          </button>
        </div>
      </div>

      {exportError && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2 text-sm text-red-300">
          {exportError}
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap gap-3">

        <select value={filterApp} onChange={e => setFilterApp(e.target.value)} className={selectClass}>
          <option value="">All Applications</option>
          {applications.map(a => <option key={a} value={a}>{a}</option>)}
        </select>

        <select value={filterEnv} onChange={e => setFilterEnv(e.target.value)} className={selectClass}>
          <option value="">All Environments</option>
          {environments.map(e => <option key={e} value={e}>{e}</option>)}
        </select>

        <select value={filterHostname} onChange={e => setFilterHostname(e.target.value)} className={selectClass}>
          <option value="">All Hosts</option>
          {servers.map(s => (
            <option key={s.id} value={s.hostname}>{s.hostname}</option>
          ))}
        </select>

        <select value={filterType} onChange={e => setFilterType(e.target.value)} className={selectClass}>
          <option value="">All Types</option>
          {Object.entries(TYPE_LABELS).map(([v, l]) => (
            <option key={v} value={v}>{l}</option>
          ))}
        </select>

        <select value={filterStatus} onChange={e => setFilterStatus(e.target.value)} className={selectClass}>
          <option value="">All Statuses</option>
          <option value="pass">Pass</option>
          <option value="warning">Warning</option>
          <option value="fail">Fail</option>
          <option value="error">Error</option>
        </select>

        <select value={filterHours} onChange={e => setFilterHours(Number(e.target.value))} className={selectClass}>
          {TIME_RANGES.map(t => (
            <option key={t.value} value={t.value}>{t.label}</option>
          ))}
        </select>
      </div>

      {/* Table */}
      <div className="bg-gray-800 rounded-xl border border-gray-700 overflow-hidden">
        {isLoading ? (
          <div className="flex items-center justify-center h-48">
            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
          </div>
        ) : isError ? (
          <div className="flex items-center justify-center h-48 text-sm text-red-300">
            The report could not be loaded. Try Refresh.
          </div>
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-48 text-gray-400">
            <BarChart2 size={32} className="mb-2 opacity-40" />
            <p className="text-sm">No results found</p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-gray-700 text-left">
                  {COLUMNS.map(([field, label]) => (
                    <th key={field}
                      onClick={() => toggleSort(field)}
                      className="px-4 py-3 text-xs font-medium text-gray-400 uppercase
                                 tracking-wide whitespace-nowrap cursor-pointer
                                 hover:text-white select-none">
                      {label}<SortIcon field={field} />
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(m => (
                  <tr key={m.id}
                    className="border-b border-gray-700/50 hover:bg-gray-700/30
                               transition-colors last:border-0">
                    <td className="px-4 py-3 text-xs text-gray-500 font-mono">
                      {m.id}
                    </td>
                    <td className="px-4 py-3 text-sm text-gray-300">
                      {m.hostname}
                    </td>
                    <td className="px-4 py-3 text-sm text-gray-300">
                      {m.application}
                    </td>
                    <td className="px-4 py-3 text-sm text-gray-300 capitalize">
                      {m.environment}
                    </td>
                    <td className="px-4 py-3">
                      <TypeBadge type={m.type} />
                    </td>
                    <td className="px-4 py-3 text-sm text-gray-300">
                      {m.monitor_name || '—'}
                    </td>
                    <td className="px-4 py-3 text-sm text-white font-medium tabular-nums">
                      {m.value}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={m.status} />
                    </td>
                    <td className="px-4 py-3 text-xs text-gray-400 whitespace-nowrap">
                      {new Date(m.timestamp).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Pager */}
      {total > 0 && (
        <div className="flex items-center justify-between text-sm text-gray-400">
          <span>Rows {first.toLocaleString()}–{last.toLocaleString()} of {total.toLocaleString()}</span>
          <div className="flex items-center gap-2">
            <button disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page"
              className="p-1.5 rounded-sm bg-gray-700 disabled:opacity-40"><ChevronLeft size={15} /></button>
            <span>Page {page} / {pages}</span>
            <button disabled={page >= pages} onClick={() => setPage(page + 1)} aria-label="Next page"
              className="p-1.5 rounded-sm bg-gray-700 disabled:opacity-40"><ChevronRight size={15} /></button>
          </div>
        </div>
      )}
    </div>
  );
}
