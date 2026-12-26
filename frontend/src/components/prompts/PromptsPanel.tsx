import React, { useState } from "react";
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

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function PromptsPanel({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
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

  function ensureKey(): boolean {
    if (!apiKey.trim()) {
      onError("Enter a team API key (tai_...).");
      return false;
    }
    return true;
  }

  async function loadList() {
    if (!ensureKey()) return;
    onError(null);
    try {
      const res = await fetchPrompts(baseUrl, apiKey, search, categoryFilter);
      setPrompts(res.items);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load prompts.");
    }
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
    onError(null);
    try {
      const created = await createPrompt(baseUrl, apiKey, {
        name: newName,
        category: newCategory,
        description: newDesc,
        messages: [
          { role: "system", content: systemMsg },
          { role: "user", content: userMsg },
        ],
        change_notes: "Initial draft",
      });
      setNewName("");
      setNewDesc("");
      onNotice(`Created prompt '${created.slug}'.`);
      await loadList();
      await selectPrompt(created);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Create prompt failed.");
    }
  }

  async function handleSaveNewVersion(e: React.FormEvent) {
    e.preventDefault();
    if (!ensureKey() || !selected) return;
    onError(null);
    try {
      const v = await createPromptVersion(baseUrl, apiKey, selected.id, {
        messages: [
          { role: "system", content: systemMsg },
          { role: "user", content: userMsg },
        ],
        variable_schema: [],
        model_preferences: { default_model: modelPref },
        generation_config: { temperature: 0.2, max_tokens: 256 },
        change_notes: notes,
      });
      onNotice(`Saved draft v${v.version_number}.`);
      await selectPrompt(selected);
      await loadList();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Save version failed.");
    }
  }

  async function handlePublish(v: PromptVersionItem) {
    if (!ensureKey() || !selected) return;
    onError(null);
    try {
      await publishPromptVersion(baseUrl, apiKey, selected.id, v.id);
      onNotice(`Published v${v.version_number} as active version.`);
      await loadList();
      await selectPrompt(selected);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Publish failed.");
    }
  }

  async function handleRollback(v: PromptVersionItem) {
    if (!ensureKey() || !selected) return;
    onError(null);
    try {
      await rollbackPromptVersion(baseUrl, apiKey, selected.id, v.id, "UI rollback");
      onNotice(`Rolled back active version to v${v.version_number}.`);
      await loadList();
      await selectPrompt(selected);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Rollback failed.");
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
      onError(err instanceof Error ? err.message : "Preview failed.");
    }
  }

  async function handleExecute() {
    if (!ensureKey() || !selected) return;
    onError(null);
    setExecOut("");
    try {
      const parsed = JSON.parse(varsJson || "{}");
      const res = await executePrompt(baseUrl, apiKey, selected.id, {
        variables: parsed,
        model: modelPref || "auto",
      });
      setExecOut(res.choices?.[0]?.message?.content ?? JSON.stringify(res, null, 2));
    } catch (err) {
      onError(err instanceof Error ? err.message : "Execute failed.");
    }
  }

  return (
    <section style={{ display: "grid", gap: "1rem" }}>
      <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        <input
          placeholder="Search prompts..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <input
          placeholder="Category filter"
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
        />
        <button type="button" onClick={() => void loadList()}>
          Refresh Prompts
        </button>
      </div>

      <form
        onSubmit={(e) => void handleCreatePrompt(e)}
        style={{ border: "1px solid #ddd", padding: "0.75rem", display: "grid", gap: "0.5rem" }}
      >
        <strong>Create Prompt</strong>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 2fr", gap: "0.5rem" }}>
          <input
            placeholder="Prompt name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            required
          />
          <input
            placeholder="Category"
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value)}
          />
          <input
            placeholder="Description"
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
          />
        </div>
        <button type="submit" style={{ width: "fit-content" }}>
          Create Prompt + Initial Draft
        </button>
      </form>

      {prompts.length > 0 && (
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
          <thead>
            <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
              <th>Name</th>
              <th>Category</th>
              <th>Active</th>
              <th>Latest Draft</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {prompts.map((p) => (
              <tr key={p.id} style={{ borderBottom: "1px solid #eee" }}>
                <td>
                  <strong>{p.name}</strong>
                  <div style={{ color: "#666" }}>
                    <code>{p.slug}</code>
                  </div>
                </td>
                <td>{p.category}</td>
                <td>{p.active_version_number ? `v${p.active_version_number}` : "—"}</td>
                <td>{p.latest_draft_version_number ? `v${p.latest_draft_version_number}` : "—"}</td>
                <td>
                  <button type="button" onClick={() => void selectPrompt(p)}>
                    Open Editor
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {selected && (
        <div style={{ border: "1px solid #ccc", padding: "1rem", display: "grid", gap: "0.75rem" }}>
          <h3 style={{ margin: 0 }}>
            Editor: {selected.name} (<code>{selected.slug}</code>)
          </h3>
          <form onSubmit={(e) => void handleSaveNewVersion(e)} style={{ display: "grid", gap: "0.5rem" }}>
            <label>
              System Instructions
              <textarea
                rows={2}
                value={systemMsg}
                onChange={(e) => setSystemMsg(e.target.value)}
                style={{ width: "100%" }}
              />
            </label>
            <label>
              User Template (<code>{"{{variable}}"}</code>)
              <textarea
                rows={3}
                value={userMsg}
                onChange={(e) => setUserMsg(e.target.value)}
                style={{ width: "100%" }}
              />
            </label>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: "0.5rem" }}>
              <input
                value={modelPref}
                onChange={(e) => setModelPref(e.target.value)}
                placeholder="Model (auto)"
              />
              <input
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Change notes"
              />
            </div>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <button type="submit">Save New Draft Version</button>
              {versions.length >= 2 && (
                <button type="button" onClick={() => void handleCompareLatest()}>
                  Diff Latest 2 Versions
                </button>
              )}
            </div>
          </form>

          <label>
            Variables JSON (for Preview / Execute)
            <textarea
              rows={2}
              value={varsJson}
              onChange={(e) => setVarsJson(e.target.value)}
              style={{ width: "100%", fontFamily: "monospace" }}
            />
          </label>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            {versions[0] && (
              <button type="button" onClick={() => void handlePreview(versions[0].id)}>
                Preview Rendered (v{versions[0].version_number})
              </button>
            )}
            <button type="button" onClick={() => void handleExecute()}>
              Execute Active Published via Gateway
            </button>
          </div>
          {previewOut && (
            <pre style={{ background: "#f7f7f7", padding: "0.5rem", overflowX: "auto" }}>
              {previewOut}
            </pre>
          )}
          {execOut && (
            <pre style={{ background: "#eef8f0", padding: "0.5rem", overflowX: "auto" }}>
              {execOut}
            </pre>
          )}

          <strong>Version History</strong>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "1px solid #ccc" }}>
                <th>Version</th>
                <th>Status</th>
                <th>Notes</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {versions.map((v) => (
                <tr key={v.id} style={{ borderBottom: "1px solid #eee" }}>
                  <td>
                    v{v.version_number} {selected.active_version_id === v.id ? "(ACTIVE)" : ""}
                  </td>
                  <td>{v.status}</td>
                  <td>{v.change_notes}</td>
                  <td style={{ display: "flex", gap: "0.25rem" }}>
                    {v.status === "draft" && (
                      <button type="button" onClick={() => void handlePublish(v)}>
                        Publish
                      </button>
                    )}
                    {v.status !== "draft" && selected.active_version_id !== v.id && (
                      <button type="button" onClick={() => void handleRollback(v)}>
                        Rollback
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {diff && (
            <pre style={{ background: "#fff8e8", padding: "0.5rem", overflowX: "auto" }}>
              {`Diff v${diff.from_version_number} -> v${diff.to_version_number} (changed=${String(diff.content_changed)})\n${diff.unified_diff}`}
            </pre>
          )}
        </div>
      )}
    </section>
  );
}
