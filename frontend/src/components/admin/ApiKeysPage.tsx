import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  createTeamApiKeyInternal,
  revokeApiKeyInternal,
  type CreatedApiKeyRecord,
  type TeamRecord,
} from "../../services/controlPlaneApi";
import { fetchRateLimits } from "../../services/gatewayApi";
import type { ApiKeyRateLimitItem } from "../../types/gateway";
import {
  Badge,
  CopyButton,
  Dialog,
  EmptyState,
  TableSkeleton,
  formatDate,
} from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  sessionTeams: TeamRecord[];
  sessionCreatedKeys: CreatedApiKeyRecord[];
  onKeyCreated: (key: CreatedApiKeyRecord) => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function ApiKeysPage({
  baseUrl,
  apiKey,
  sessionTeams,
  sessionCreatedKeys,
  onKeyCreated,
  onError,
  onNotice,
}: Props) {
  const [loading, setLoading] = useState(false);
  const [teamKeys, setTeamKeys] = useState<ApiKeyRateLimitItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "revoked">("all");
  const [search, setSearch] = useState("");

  // Generate dialog
  const [createOpen, setCreateOpen] = useState(false);
  const [targetTeamId, setTargetTeamId] = useState("");
  const [newKeyName, setNewKeyName] = useState("");
  const [newRole, setNewRole] = useState<"platform_admin" | "admin" | "member" | "reader">("admin");
  const [submitting, setSubmitting] = useState(false);
  const [onceKey, setOnceKey] = useState<CreatedApiKeyRecord | null>(null);

  // Revoke confirm dialog
  const [revokeTarget, setRevokeTarget] = useState<{ id: string; name: string; prefix: string } | null>(null);

  const loadKeys = useCallback(async () => {
    if (!apiKey.trim()) {
      setTeamKeys([]);
      return;
    }
    setLoading(true);
    try {
      const data = await fetchRateLimits(baseUrl, apiKey);
      setTeamKeys(data.keys);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load API keys.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey, onError]);

  useEffect(() => {
    void loadKeys();
  }, [loadKeys]);

  // Merge authenticated team's live keys with any keys issued during this session (never exposing plaintext!)
  const mergedKeys = useMemo(() => {
    const map = new Map<
      string,
      {
        id: string;
        team_id: string;
        name: string;
        key_prefix: string;
        status: string;
        last_used_at?: string | null;
        rpm_label: string;
      }
    >();
    for (const k of teamKeys) {
      map.set(k.key_id, {
        id: k.key_id,
        team_id: k.team_id,
        name: k.name,
        key_prefix: k.key_prefix,
        status: k.status,
        last_used_at: (k as ApiKeyRateLimitItem & { last_used_at?: string | null }).last_used_at,
        rpm_label: `${k.current_window_requests} / ${k.effective_rpm_limit}`,
      });
    }
    for (const ck of sessionCreatedKeys) {
      if (!map.has(ck.id)) {
        map.set(ck.id, {
          id: ck.id,
          team_id: ck.team_id,
          name: ck.name,
          key_prefix: ck.key_prefix,
          status: ck.status,
          last_used_at: ck.last_used_at,
          rpm_label: "—",
        });
      }
    }
    return Array.from(map.values()).filter((item) => {
      if (statusFilter !== "all" && item.status !== statusFilter) return false;
      const q = search.trim().toLowerCase();
      if (!q) return true;
      return (
        item.name.toLowerCase().includes(q) ||
        item.key_prefix.toLowerCase().includes(q) ||
        item.team_id.toLowerCase().includes(q)
      );
    });
  }, [teamKeys, sessionCreatedKeys, statusFilter, search]);

  async function handleGenerate(event: React.FormEvent) {
    event.preventDefault();
    onError(null);
    onNotice(null);
    if (!targetTeamId.trim()) {
      onError("Enter or select a valid Team ID UUID.");
      return;
    }
    if (!newKeyName.trim()) {
      onError("API key name is required.");
      return;
    }
    setSubmitting(true);
    try {
      const created = await createTeamApiKeyInternal(baseUrl, targetTeamId.trim(), {
        name: newKeyName.trim(),
        role: newRole,
      });
      onKeyCreated(created);
      setCreateOpen(false);
      setNewKeyName("");
      setOnceKey(created);
      onNotice(`API key "${created.name}" created. Copy it from the dialog before closing.`);
      await loadKeys();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to generate API key.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirmRevoke() {
    if (!revokeTarget) return;
    onError(null);
    onNotice(null);
    setSubmitting(true);
    try {
      await revokeApiKeyInternal(baseUrl, revokeTarget.id);
      onNotice(`Revoked API key "${revokeTarget.name}" (${revokeTarget.prefix}...).`);
      setRevokeTarget(null);
      await loadKeys();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to revoke API key.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>API Key Management</h1>
          <p>Issue hashed Bearer keys, inspect masked prefixes, and revoke compromised credentials.</p>
        </div>
        <div className="btn-row">
          <button type="button" className="btn" onClick={() => void loadKeys()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              if (!targetTeamId && sessionTeams.length > 0) setTargetTeamId(sessionTeams[0].id);
              else if (!targetTeamId && teamKeys.length > 0) setTargetTeamId(teamKeys[0].team_id);
              setCreateOpen(true);
            }}
          >
            + Generate API Key
          </button>
        </div>
      </div>

      <div className="banner banner-warn">
        <span>
          Plaintext API keys are shown <strong>only once</strong> at creation time and are never stored in browser <code>localStorage</code> or retrievable from PostgreSQL (only SHA-256 hashes + prefixes are stored).
        </span>
      </div>

      <section className="card">
        <div className="card-header">
          <div className="toolbar" style={{ width: "100%", justifyContent: "space-between" }}>
            <input
              type="search"
              placeholder="Search key name, prefix, or team ID..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as "all" | "active" | "revoked")}
              style={{ width: 150 }}
            >
              <option value="all">All statuses</option>
              <option value="active">Active</option>
              <option value="revoked">Revoked</option>
            </select>
          </div>
        </div>

        {loading ? (
          <TableSkeleton rows={4} />
        ) : mergedKeys.length === 0 ? (
          <EmptyState
            title="No API keys to display"
            description="Enter an active team API key in the connection bar above to list that team's masked keys, or generate a new key for a known team ID."
          />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Key Name</th>
                  <th>Masked Prefix</th>
                  <th>Team ID</th>
                  <th>Status</th>
                  <th>RPM Window</th>
                  <th>Last Used</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {mergedKeys.map((k) => (
                  <tr key={k.id}>
                    <td style={{ fontWeight: 600 }}>{k.name}</td>
                    <td><code>{k.key_prefix}••••••••</code></td>
                    <td><code>{k.team_id.slice(0, 13)}…</code></td>
                    <td>
                      <Badge tone={k.status === "active" ? "ok" : "err"}>{k.status}</Badge>
                    </td>
                    <td>{k.rpm_label}</td>
                    <td className="muted" style={{ fontSize: 12 }}>
                      {formatDate(k.last_used_at)}
                    </td>
                    <td>
                      {k.status === "active" ? (
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          onClick={() => setRevokeTarget({ id: k.id, name: k.name, prefix: k.key_prefix })}
                        >
                          Revoke
                        </button>
                      ) : (
                        <span className="muted" style={{ fontSize: 12 }}>Revoked</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Dialog open={createOpen} title="Generate API Key" onClose={() => setCreateOpen(false)}>
        <form onSubmit={handleGenerate} style={{ display: "grid", gap: 12 }}>
          {sessionTeams.length > 0 && (
            <label>
              Quick-select Team (from session)
              <select
                value={sessionTeams.some((t) => t.id === targetTeamId) ? targetTeamId : ""}
                onChange={(e) => {
                  if (e.target.value) setTargetTeamId(e.target.value);
                }}
              >
                <option value="">— Paste Team ID manually —</option>
                {sessionTeams.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} ({t.id.slice(0, 8)}…)
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            Team ID (UUID) *
            <input
              required
              value={targetTeamId}
              onChange={(e) => setTargetTeamId(e.target.value)}
              placeholder="00000000-0000-0000-0000-000000000000"
            />
          </label>
          <label>
            Key Name *
            <input
              required
              value={newKeyName}
              onChange={(e) => setNewKeyName(e.target.value)}
              placeholder="prod-gateway-key"
            />
          </label>
          <label>
            Role
            <select
              value={newRole}
              onChange={(e) =>
                setNewRole(e.target.value as "platform_admin" | "admin" | "member" | "reader")
              }
            >
              <option value="admin">admin</option>
              <option value="member">member</option>
              <option value="reader">reader</option>
              <option value="platform_admin">platform_admin</option>
            </select>
          </label>
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Generating..." : "Generate Key"}
            </button>
          </div>
        </form>
      </Dialog>

      <Dialog
        open={onceKey !== null}
        title="Copy Your New API Key"
        onClose={() => setOnceKey(null)}
      >
        {onceKey && (
          <div style={{ display: "grid", gap: 12 }}>
            <div className="banner banner-warn">
              <span>
                Store this secret now — it will <strong>never be shown again</strong>. Only the SHA-256 hash is kept in the database.
              </span>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <code style={{ flex: 1, padding: "8px 10px", wordBreak: "break-all" }}>
                {onceKey.api_key}
              </code>
              <CopyButton text={onceKey.api_key} label="Copy Key" className="btn btn-primary btn-sm" />
            </div>
          </div>
        )}
      </Dialog>

      <Dialog
        open={revokeTarget !== null}
        title="Confirm API Key Revocation"
        onClose={() => setRevokeTarget(null)}
      >
        {revokeTarget && (
          <div style={{ display: "grid", gap: 12 }}>
            <p style={{ margin: 0 }}>
              Revoke <strong>{revokeTarget.name}</strong> (<code>{revokeTarget.prefix}••••••••</code>)? Any application using this key will immediately receive <code>401 Unauthorized</code>.
            </p>
            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn" onClick={() => setRevokeTarget(null)}>
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={submitting}
                onClick={() => void handleConfirmRevoke()}
              >
                {submitting ? "Revoking..." : "Revoke Key"}
              </button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
