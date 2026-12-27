import React, { useCallback, useEffect, useState } from "react";
import {
  comparePromptVersions,
  createPrompt,
  createPromptVersion,
  executePrompt,
  fetchPrompts,
  fetchPromptVersions,
  previewPrompt,
  publishPromptVersion,
  rollbackPromptVersion,
} from "../../services/gatewayApi";
import type {
  PromptItem,
  PromptVersionCompare,
  PromptVersionItem,
} from "../../types/gateway";
import { Badge, Dialog, EmptyState, TableSkeleton } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function PromptsPanel({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [selected, setSelected] = useState<PromptItem | null>(null);
  const [versions, setVersions] = useState<PromptVersionItem[]>([]);
  const [diff, setDiff] = useState<PromptVersionCompare | null>(null);

  const [newName, setNewName] = useState("");
  const [newCategory, setNewCategory] = useState("customer-support");
  const [newDesc, setNewDesc] = useState("");

  const [systemMsg, setSystemMsg] = useState("You are a helpful assistant.");
  const [userMsg, setUserMsg] = useState("Hello {{name}}, how can I help with {{topic}}?");
  const [varsJson, setVarsJson] = useState('{"name":"Rahul","topic":"order status"}');
  const [notes, setNotes] = useState("Updated instructions");
  const [modelPref, setModelPref] = useState("auto");
  const [previewOut, setPreviewOut] = useState<string>("");
  const [execOut, setExecOut] = useState<string>("");

  const [confirmAction, setConfirmAction] = useState<{
    kind: "publish" | "rollback";
    version: PromptVersionItem;
  } | null>(null);

  const loadList = useCallback(async () => {
    if (!apiKey.trim()) return;
    setLoading(true);
    onError(null);
    try {
      const res = await fetchPrompts(baseUrl, apiKey, search, categoryFilter);
      setPrompts(res.items);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load prompts.");
    } finally {
      setLoading(false);
    }
  }, [apiKey, baseUrl, categoryFilter, onError, search]);

  useEffect(() => {
    if (apiKey.trim()) void loadList();
  }, [apiKey, loadList]);

  function ensureKey(): boolean {
    if (!apiKey.trim()) {
      onError("Enter a team API key (tai_...) in the top connection bar.");
      return false;
    }
    return true;
  }

  async function selectPrompt(p: PromptItem) {
    if (!ensureKey()) return;
    setSelected(p);
    setDiff(null);
    setPreviewOut("");
    setExecOut("");
    try {
      const vlist = await fetchPromptVersions(baseUrl, apiKey, p.id);
      setVersions(vlist);
      if (vlist.length > 0) {
        const latest = vlist[0];
        const sys = latest.messages.find((m) => m.role === "system");
        const usr = latest.messages.find((m) => m.role === "user");
        if (sys) setSystemMsg(sys.content);
        if (usr) setUserMsg(usr.content);
        setModelPref(latest.model_preferences?.default_model || "auto");
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load versions.");
    }
  }

  async function handleCreatePrompt(e: React.FormEvent) {
    e.preventDefault();
    if (!ensureKey() || !newName.trim()) return;
    setBusy(true);
    onError(null);
    try {
      const created = await createPrompt(baseUrl, apiKey, {
        name: newName.trim(),
        category: newCategory.trim() || "custom",
        description: newDesc.trim(),
        messages: [
          { role: "system", content: systemMsg },
          { role: "user", content: userMsg },
        ],
        change_notes: "Initial draft",
      });
      setNewName("");
      setNewDesc("");
      onNotice(`Created prompt "${created.name}" (${created.slug}) with initial draft v1.`);
      await loadList();
      await selectPrompt(created);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Create prompt failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveNewVersion(e: React.FormEvent) {
    e.preventDefault();
    if (!ensureKey() || !selected) return;
    setBusy(true);
    onError(null);
    try {
      const v = await createPromptVersion(baseUrl, apiKey, selected.id, {
        messages: [
          { role: "system", content: systemMsg },
          { role: "user", content: userMsg },
        ],
        variable_schema: [],
        model_preferences: { default_model: modelPref.trim() || "auto" },
        generation_config: { temperature: 0.2, max_tokens: 256 },
        change_notes: notes.trim() || "Updated draft",
      });
      onNotice(`Saved new draft version v${v.version_number}.`);
      await selectPrompt(selected);
      await loadList();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Save version failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmedPromotion() {
    if (!confirmAction || !selected) return;
    setBusy(true);
    onError(null);
    try {
      const v = confirmAction.version;
      if (confirmAction.kind === "publish") {
        await publishPromptVersion(baseUrl, apiKey, selected.id, v.id);
        onNotice(`Published v${v.version_number} as the active prompt version.`);
      } else {
        await rollbackPromptVersion(baseUrl, apiKey, selected.id, v.id, "Admin UI rollback");
        onNotice(`Rolled back active version to v${v.version_number}.`);
      }
      setConfirmAction(null);
      await loadList();
      await selectPrompt(selected);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Promotion failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCompareLatest() {
    if (!ensureKey() || !selected || versions.length < 2) return;
    try {
      const res = await comparePromptVersions(
        baseUrl,
        apiKey,
        selected.id,
        versions[1].id,
        versions[0].id
      );
      setDiff(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Compare failed.");
    }
  }

  async function handlePreview(versionId: string) {
    if (!ensureKey() || !selected) return;
    onError(null);
    try {
      const parsed = JSON.parse(varsJson || "{}");
      const res = await previewPrompt(baseUrl, apiKey, selected.id, versionId, parsed);
      setPreviewOut(JSON.stringify(res.messages, null, 2));
    } catch (err) {
      onError(err instanceof Error ? err.message : "Preview failed. Check Variables JSON.");
    }
  }

  async function handleExecute() {
    if (!ensureKey() || !selected) return;
    setBusy(true);
    onError(null);
    setExecOut("");
    try {
      const parsed = JSON.parse(varsJson || "{}");
      const res = await executePrompt(baseUrl, apiKey, selected.id, {
        variables: parsed,
        model: modelPref || "auto",
      });
      setExecOut(res.choices?.[0]?.message?.content ?? JSON.stringify(res, null, 2));
      onNotice("Prompt executed through Tomato Gateway.");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Execute failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Create New Prompt</h2>
            <p className="card-subtitle">Creates a team-scoped prompt record with an immutable initial draft (v1).</p>
          </div>
        </div>
        <form onSubmit={(e) => void handleCreatePrompt(e)} style={{ display: "grid", gap: 12 }}>
          <div className="grid-3" style={{ gap: 12 }}>
            <label>
              Prompt Name *
              <input
                placeholder="Customer Support Assistant"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                required
              />
            </label>
            <label>
              Category
              <input
                placeholder="customer-support"
                value={newCategory}
                onChange={(e) => setNewCategory(e.target.value)}
              />
            </label>
            <label>
              Description (optional)
              <input
                placeholder="Handles customer inquiries politely"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
              />
            </label>
          </div>
          <div>
            <button type="submit" className="btn btn-primary" disabled={busy || !apiKey.trim()}>
              {busy ? "Creating..." : "Create Prompt + Initial Draft"}
            </button>
          </div>
        </form>
      </section>

      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Team Prompt Library</h2>
            <p className="card-subtitle">Search, filter, and open prompts for editing, previewing, or promotion.</p>
          </div>
          <div className="toolbar">
            <input
              type="search"
              placeholder="Search name or slug..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <input
              type="text"
              placeholder="Category filter"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              style={{ width: 170 }}
            />
            <button type="button" className="btn" onClick={() => void loadList()} disabled={loading}>
              {loading ? "Loading..." : "Refresh"}
            </button>
          </div>
        </div>

        {!apiKey.trim() ? (
          <EmptyState title="Team API key required" description="Enter a team API key in the top bar to load this team's prompts." />
        ) : loading ? (
          <TableSkeleton rows={3} />
        ) : prompts.length === 0 ? (
          <EmptyState title="No prompts found" description="Create your first prompt above to start versioning and evaluating templates." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Name / Slug</th><th>Category</th><th>Active Version</th><th>Latest Draft</th><th>Action</th></tr>
              </thead>
              <tbody>
                {prompts.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{p.name}</div>
                      <div className="muted" style={{ fontSize: 11.5 }}><code>{p.slug}</code></div>
                    </td>
                    <td><Badge tone="neutral">{p.category}</Badge></td>
                    <td>{p.active_version_number ? <Badge tone="ok">v{p.active_version_number}</Badge> : <span className="muted">none</span>}</td>
                    <td>{p.latest_draft_version_number ? <Badge tone="info">v{p.latest_draft_version_number}</Badge> : <span className="muted">—</span>}</td>
                    <td>
                      <button type="button" className="btn btn-sm btn-primary" onClick={() => void selectPrompt(p)}>
                        Open Editor
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selected && (
        <section className="card" style={{ display: "grid", gap: 16 }}>
          <div className="card-header">
            <div>
              <h2 className="card-title">Editor: {selected.name}</h2>
              <p className="card-subtitle">
                Slug: <code>{selected.slug}</code> · Active:{" "}
                {selected.active_version_number ? `v${selected.active_version_number}` : "none"}
              </p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => setSelected(null)}>
              Close Editor
            </button>
          </div>

          <form onSubmit={(e) => void handleSaveNewVersion(e)} style={{ display: "grid", gap: 12 }}>
            <label>
              System Instructions
              <textarea rows={2} value={systemMsg} onChange={(e) => setSystemMsg(e.target.value)} />
            </label>
            <label>
              User Message Template
              <textarea rows={3} value={userMsg} onChange={(e) => setUserMsg(e.target.value)} />
              <span className="field-hint">Use double braces like <code>{"{{name}}"}</code> for template variables.</span>
            </label>
            <div className="grid-2" style={{ gap: 12 }}>
              <label>
                Model Preference
                <input value={modelPref} onChange={(e) => setModelPref(e.target.value)} placeholder="auto" />
              </label>
              <label>
                Version Change Notes
                <input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Describe what changed" />
              </label>
            </div>
            <div className="btn-row">
              <button type="submit" className="btn btn-primary" disabled={busy}>
                Save New Draft Version
              </button>
              {versions.length >= 2 && (
                <button type="button" className="btn" onClick={() => void handleCompareLatest()}>
                  Diff Latest 2 Versions
                </button>
              )}
            </div>
          </form>

          <div className="sub-card" style={{ display: "grid", gap: 10 }}>
            <label>
              Variables JSON (for Preview &amp; Gateway Execution)
              <textarea rows={2} value={varsJson} onChange={(e) => setVarsJson(e.target.value)} style={{ fontFamily: "monospace" }} />
            </label>
            <div className="btn-row">
              {versions[0] && (
                <button type="button" className="btn btn-sm" onClick={() => void handlePreview(versions[0].id)}>
                  Preview Rendered (v{versions[0].version_number})
                </button>
              )}
              <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => void handleExecute()}>
                {busy ? "Running..." : "Execute Active Published via Gateway"}
              </button>
            </div>
            {previewOut && (
              <div>
                <div className="muted" style={{ fontSize: 11.5, marginBottom: 4 }}>Rendered Messages Preview</div>
                <pre>{previewOut}</pre>
              </div>
            )}
            {execOut && (
              <div>
                <div className="muted" style={{ fontSize: 11.5, marginBottom: 4 }}>Gateway Response</div>
                <pre style={{ background: "var(--ok-bg)", color: "var(--ok-fg)", borderColor: "transparent" }}>{execOut}</pre>
              </div>
            )}
          </div>

          <div>
            <h3 className="card-title" style={{ marginBottom: 8 }}>Version History</h3>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>Version</th><th>Status</th><th>Change Notes</th><th>Action</th></tr>
                </thead>
                <tbody>
                  {versions.map((v) => {
                    const isActive = selected.active_version_id === v.id;
                    return (
                      <tr key={v.id}>
                        <td style={{ fontWeight: 600 }}>
                          v{v.version_number} {isActive && <Badge tone="ok">ACTIVE</Badge>}
                        </td>
                        <td><Badge tone={v.status === "published" ? "ok" : "info"}>{v.status}</Badge></td>
                        <td>{v.change_notes || "—"}</td>
                        <td>
                          {v.status === "draft" && (
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              onClick={() => setConfirmAction({ kind: "publish", version: v })}
                            >
                              Promote / Publish
                            </button>
                          )}
                          {v.status !== "draft" && !isActive && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => setConfirmAction({ kind: "rollback", version: v })}
                            >
                              Rollback
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {diff && (
            <div>
              <div className="muted" style={{ fontSize: 12, marginBottom: 4 }}>
                Diff v{diff.from_version_number} → v{diff.to_version_number} (changed: {String(diff.content_changed)})
              </div>
              <pre>{diff.unified_diff || "No textual differences."}</pre>
            </div>
          )}
        </section>
      )}

      <Dialog
        open={confirmAction !== null}
        title={confirmAction?.kind === "publish" ? "Confirm Prompt Promotion" : "Confirm Rollback"}
        onClose={() => setConfirmAction(null)}
      >
        {confirmAction && selected && (
          <div style={{ display: "grid", gap: 12 }}>
            <p style={{ margin: 0 }}>
              Currently active: <strong>{selected.active_version_number ? `v${selected.active_version_number}` : "None"}</strong> → Will become active:{" "}
              <strong>v{confirmAction.version.version_number}</strong>.
            </p>
            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn" onClick={() => setConfirmAction(null)}>Cancel</button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void handleConfirmedPromotion()}
              >
                {busy ? "Applying..." : confirmAction.kind === "publish" ? "Publish Version" : "Rollback Now"}
              </button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
