import React, { useCallback, useEffect, useMemo, useState } from "react";
import { fetchRateLimits, updateKeyRateLimit } from "../../services/gatewayApi";
import { fetchOverview } from "../../services/observabilityService";
import type { ApiKeyRateLimitItem, ApiKeyRateLimitListResponse } from "../../types/gateway";
import { Badge, Dialog, EmptyState, KpiCard, TableSkeleton, formatDate } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function RateLimitsPage({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<ApiKeyRateLimitListResponse | null>(null);
  const [recent429s, setRecent429s] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<ApiKeyRateLimitItem | null>(null);
  const [draftRpm, setDraftRpm] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!apiKey.trim()) {
      setData(null);
      setRecent429s(null);
      return;
    }
    setLoading(true);
    onError(null);
    try {
      const [rl, ov] = await Promise.all([
        fetchRateLimits(baseUrl, apiKey),
        fetchOverview(baseUrl, apiKey, 24).catch(() => null),
      ]);
      setData(rl);
      setRecent429s(ov ? ov.rate_limited_requests : null);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load rate limits.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (data?.keys ?? []).filter((k) => {
      if (!q) return true;
      return k.name.toLowerCase().includes(q) || k.key_prefix.toLowerCase().includes(q);
    });
  }, [data, search]);

  async function handleSave(event: React.FormEvent) {
    event.preventDefault();
    if (!editing) return;
    const raw = draftRpm.trim();
    const limit = raw === "" ? null : Number(raw);
    if (limit !== null && (!Number.isInteger(limit) || limit < 1)) {
      onError("RPM limit must be a positive integer (or leave blank to use default).");
      return;
    }
    setSaving(true);
    onError(null);
    onNotice(null);
    try {
      await updateKeyRateLimit(baseUrl, apiKey, editing.key_id, limit);
      setEditing(null);
      onNotice(
        limit === null
          ? `Cleared override for "${editing.name}" (using platform default).`
          : `Updated RPM limit for "${editing.name}" to ${limit} req/min.`
      );
      await load();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to update RPM limit.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Rate Limit Management</h1>
          <p>Compare configured RPM limits against live observed current-window requests per key.</p>
        </div>
        <button type="button" className="btn" onClick={() => void load()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <div className="kpi-grid">
        <KpiCard label="Platform Default RPM" value={data?.default_rpm_limit ?? "—"} hint="Requests per minute" />
        <KpiCard label="Active Keys" value={data ? data.keys.filter((k) => k.status === "active").length : "—"} />
        <KpiCard
          label="Custom RPM Overrides"
          value={data ? data.keys.filter((k) => k.rpm_limit_override != null).length : "—"}
        />
        <KpiCard label="429 Rate Limited (24h)" value={recent429s ?? "—"} hint="From /api/observability/overview" />
      </div>

      <section className="card">
        <div className="card-header">
          <div className="toolbar" style={{ width: "100%" }}>
            <input
              type="search"
              placeholder="Search key name or prefix..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        </div>

        {!apiKey.trim() ? (
          <EmptyState
            title="Team API key required"
            description="Enter a team API key in the connection bar above to manage RPM limits for its keys."
          />
        ) : loading ? (
          <TableSkeleton rows={4} />
        ) : filtered.length === 0 ? (
          <EmptyState title="No keys found" description="No API keys matched your current filter." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>API Key</th>
                  <th>Status</th>
                  <th>Configured Limit (RPM)</th>
                  <th>Observed (Current Window)</th>
                  <th>Remaining</th>
                  <th>Last Used</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((k) => {
                  const limited = k.remaining_requests <= 0 && k.effective_rpm_limit > 0;
                  const lastUsed = (k as ApiKeyRateLimitItem & { last_used_at?: string | null }).last_used_at;
                  return (
                    <tr key={k.key_id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{k.name}</div>
                        <div className="muted" style={{ fontSize: 11.5 }}><code>{k.key_prefix}••••••••</code></div>
                      </td>
                      <td>
                        <Badge tone={k.status !== "active" ? "err" : limited ? "warn" : "ok"}>
                          {k.status !== "active" ? k.status : limited ? "limited" : "healthy"}
                        </Badge>
                      </td>
                      <td>
                        <strong>{k.effective_rpm_limit}</strong>{" "}
                        <span className="muted" style={{ fontSize: 11.5 }}>
                          {k.rpm_limit_override != null ? "(override)" : "(default)"}
                        </span>
                      </td>
                      <td>{k.current_window_requests} reqs</td>
                      <td>{k.remaining_requests}</td>
                      <td className="muted" style={{ fontSize: 12 }}>{formatDate(lastUsed)}</td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            setEditing(k);
                            setDraftRpm(k.rpm_limit_override != null ? String(k.rpm_limit_override) : "");
                          }}
                        >
                          Edit RPM
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Dialog open={editing !== null} title={editing ? `Edit RPM — ${editing.name}` : "Edit RPM"} onClose={() => setEditing(null)}>
        {editing && (
          <form onSubmit={handleSave} style={{ display: "grid", gap: 12 }}>
            <div className="muted" style={{ fontSize: 12.5 }}>
              Key prefix: <code>{editing.key_prefix}••••••••</code> · Currently observed in window: <strong>{editing.current_window_requests}</strong> reqs
            </div>
            <label>
              RPM Limit Override (leave blank to use default {data?.default_rpm_limit})
              <input
                type="number"
                min="1"
                value={draftRpm}
                onChange={(e) => setDraftRpm(e.target.value)}
                placeholder={`default (${data?.default_rpm_limit ?? 60})`}
              />
            </label>
            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn" onClick={() => setEditing(null)}>Cancel</button>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? "Saving..." : "Save Limit"}
              </button>
            </div>
          </form>
        )}
      </Dialog>
    </div>
  );
}
