import React, { useCallback, useEffect, useState } from "react";
import {
  clearTeamCache,
  deleteCacheEntry,
  fetchCacheConfig,
  fetchCacheEntries,
  fetchCacheStats,
  fetchGuardrailPolicy,
  fetchUsageHistory,
  fetchUsageSummary,
  saveGuardrailPolicy,
  sendChatCompletion,
  streamChatCompletion,
  testGuardrailText,
  updateCacheConfig,
} from "./services/gatewayApi";
import {
  createDemoTeamKey,
  fetchChaosStatus,
  getDefaultApiBaseUrl,
  setAdminApiKey,
  setChaosStatus,
  type CreatedApiKeyRecord,
  type TeamRecord,
} from "./services/controlPlaneApi";
import type {
  CacheConfig,
  CacheEntriesResponse,
  CacheStats,
  GuardrailPolicy,
  GuardrailTestResponse,
  RoutingHeaders,
  RoutingStrategy,
  ToolDefinition,
  UsageHistoryResponse,
  UsageSummary,
} from "./types/gateway";
import { PromptsPanel } from "./components/prompts/PromptsPanel";
import { EvaluationsPanel } from "./components/evaluations/EvaluationsPanel";
import { ObservabilityPanel } from "./components/observability/ObservabilityPanel";
import { RefundAgentPanel } from "./components/refund/RefundAgentPanel";
import { DashboardPage } from "./components/admin/DashboardPage";
import { TeamsPage } from "./components/admin/TeamsPage";
import { TeamWorkspacePage } from "./components/admin/TeamWorkspacePage";
import { ApiKeysPage } from "./components/admin/ApiKeysPage";
import { BudgetsPage } from "./components/admin/BudgetsPage";
import { RateLimitsPage } from "./components/admin/RateLimitsPage";
import { RoutingPoliciesPage } from "./components/admin/RoutingPoliciesPage";
import { DeveloperIntegrationPage } from "./components/admin/DeveloperIntegrationPage";
import { AdminAuditPage } from "./components/admin/AdminAuditPage";
import { Badge, KpiCard, formatDate, formatInr } from "./components/ui/Primitives";

type RouteId =
  | "dashboard"
  | "teams"
  | "api-keys"
  | "budgets"
  | "rate-limits"
  | "routing-policies"
  | "tester"
  | "cache"
  | "guardrails"
  | "audit"
  | "prompts"
  | "evaluations"
  | "usage"
  | "observability"
  | "refund-agent"
  | "developer";

interface NavItem {
  id: RouteId;
  label: string;
  section: string;
}

const NAV_GROUPS: Array<{ section: string; items: Array<{ id: RouteId; label: string }> }> = [
  {
    section: "Overview",
    items: [{ id: "dashboard", label: "Dashboard" }],
  },
  {
    section: "Control Plane",
    items: [
      { id: "teams", label: "Teams" },
      { id: "api-keys", label: "API Keys" },
      { id: "budgets", label: "Budgets" },
      { id: "rate-limits", label: "Rate Limits" },
      { id: "routing-policies", label: "Routing Policies" },
    ],
  },
  {
    section: "Gateway",
    items: [
      { id: "tester", label: "Gateway Tester" },
      { id: "cache", label: "Semantic Cache" },
      { id: "guardrails", label: "Guardrails" },
      { id: "audit", label: "Guardrail Audit" },
    ],
  },
  {
    section: "AI Management",
    items: [
      { id: "prompts", label: "Prompts" },
      { id: "evaluations", label: "Evaluations" },
    ],
  },
  {
    section: "Monitoring",
    items: [
      { id: "usage", label: "Cost & Usage" },
      { id: "observability", label: "Observability" },
    ],
  },
  {
    section: "Reference Application",
    items: [{ id: "refund-agent", label: "Refund Agent" }],
  },
  {
    section: "Developer Resources",
    items: [{ id: "developer", label: "Developer Integration" }],
  },
];

const ALL_NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((group) =>
  group.items.map((item) => ({ ...item, section: group.section }))
);

const VALID_ROUTES = new Set<RouteId>(ALL_NAV_ITEMS.map((item) => item.id));

function parseHash(): { route: RouteId; teamId: string | null } {
  const raw = window.location.hash.replace(/^#\/?/, "").trim();
  const teamMatch = raw.match(/^teams\/([0-9a-f-]{8,})$/i);
  if (teamMatch) {
    return { route: "teams", teamId: teamMatch[1] };
  }
  const normalized = raw.toLowerCase() as RouteId;
  return { route: VALID_ROUTES.has(normalized) ? normalized : "dashboard", teamId: null };
}

function NavIcon({ id }: { id: RouteId }) {
  const paths: Record<RouteId, string> = {
    dashboard: "M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z",
    teams: "M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5s-3 1.34-3 3 1.34 3 3 3zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5 5 6.34 5 8s1.34 3 3 3zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5c0-2.33-4.67-3.5-7-3.5zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5z",
    "api-keys": "M12.65 10A5.99 5.99 0 0 0 7 6c-3.31 0-6 2.69-6 6s2.69 6 6 6a5.99 5.99 0 0 0 5.65-4H17v4h4v-4h2v-4H12.65zM7 14c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2z",
    budgets: "M11.8 10.9c-2.27-.59-3-1.2-3-2.15 0-1.09 1.01-1.85 2.7-1.85 1.78 0 2.44.85 2.5 2.1h2.21c-.07-1.72-1.12-3.3-3.21-3.81V3h-3v2.16c-1.94.42-3.5 1.68-3.5 3.61 0 2.31 1.91 3.46 4.7 4.13 2.5.6 3 1.48 3 2.41 0 .69-.49 1.79-2.7 1.79-2.06 0-2.87-.92-2.98-2.1h-2.2c.12 2.19 1.76 3.42 3.68 3.83V21h3v-2.15c1.95-.37 3.5-1.5 3.5-3.55 0-2.84-2.43-3.81-4.7-4.4z",
    "rate-limits": "M13 2.05v3.03c3.39.49 6 3.39 6 6.92 0 .9-.18 1.75-.48 2.54l2.6 1.53c.56-1.24.88-2.62.88-4.07 0-5.18-3.95-9.45-9-9.95zM12 19c-3.87 0-7-3.13-7-7 0-3.53 2.61-6.43 6-6.92V2.05c-5.06.5-9 4.76-9 9.95 0 5.52 4.47 10 9.99 10 3.31 0 6.24-1.61 8.06-4.09l-2.6-1.53A6.96 6.96 0 0 1 12 19z",
    "routing-policies": "M17 3l-4 4h3v4c0 1.1-.9 2-2 2h-4V7h3L9 3 5 7h3v6H6v2h2v6h2v-6h4c2.21 0 4-1.79 4-4V7h3l-4-4z",
    tester: "M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm-8 13l-4-4 4-4 1.4 1.4L10.8 13l2.6 2.6L12 17zm4 0l-1.4-1.4 2.6-2.6-2.6-2.6L16 9l4 4-4 4z",
    cache: "M12 2L2 7l10 5 10-5-10-5zm0 7L2 14l10 5 10-5-10-5zm0 6l-10-5v2l10 5 10-5v-2l-10 5z",
    guardrails: "M12 1L3 5v6c0 5.55 3.84 10.74 9 12 5.16-1.26 9-6.45 9-12V5l-9-4zm0 10.99h7c-.53 4.12-3.28 7.79-7 8.94V12H5V6.3l7-3.11v8.8z",
    audit: "M14 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z",
    prompts: "M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04a.996.996 0 0 0 0-1.41l-2.34-2.34a.996.996 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z",
    evaluations: "M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-9 14l-5-5 1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9z",
    usage: "M5 9.2h3V19H5zM10.6 5h2.8v14h-2.8zm5.6 8H19v6h-2.8z",
    observability: "M3 12h4l3-9 4 18 3-9h4",
    "refund-agent": "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z",
    developer: "M9.4 16.6L4.8 12l4.6-4.6L8 6l-6 6 6 6 1.4-1.4zm5.2 0l4.6-4.6-4.6-4.6L16 6l6 6-6 6-1.4-1.4z",
  };
  return (
    <svg className="nav-icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      {id === "observability" ? (
        <path
          d={paths[id]}
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      ) : (
        <path d={paths[id]} />
      )}
    </svg>
  );
}

const SAMPLE_MULTIPLY_TOOL: ToolDefinition = {
  type: "function",
  function: {
    name: "multiply",
    description: "Multiply two numbers",
    parameters: {
      type: "object",
      properties: { a: { type: "number" }, b: { type: "number" } },
      required: ["a", "b"],
    },
  },
};

export function App() {
  const defaultBaseUrl = getDefaultApiBaseUrl();
  const [baseUrl, setBaseUrl] = useState(defaultBaseUrl);
  // Security: API & Admin keys are kept strictly in React memory, never in localStorage/URLs.
  const [apiKey, setApiKey] = useState("");
  const [adminKey, setAdminKey] = useState("");
  const [demoKeyLoading, setDemoKeyLoading] = useState(false);
  const [teamKeys, setTeamKeys] = useState<Record<string, string>>({});
  const [initialHash] = useState(() => parseHash());
  const [route, setRoute] = useState<RouteId>(initialHash.route);
  const [activeTeamId, setActiveTeamId] = useState<string | null>(initialHash.teamId);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    window.localStorage.getItem("tomato_theme") === "dark" ? "dark" : "light"
  );

  // In-memory registry of teams & masked key metadata returned from real API calls this session
  const [sessionTeams, setSessionTeams] = useState<TeamRecord[]>([]);
  const [sessionCreatedKeys, setSessionCreatedKeys] = useState<CreatedApiKeyRecord[]>([]);

  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Gateway Tester state
  const [model, setModel] = useState("auto");
  const [strategy, setStrategy] = useState<RoutingStrategy>("cheapest");
  const [prompt, setPrompt] = useState("Explain artificial intelligence in two sentences.");
  const [stream, setStream] = useState(false);
  const [useTools, setUseTools] = useState(false);
  const [chaosHeader, setChaosHeader] = useState("");
  const [chaosEnabled, setChaosEnabled] = useState<boolean | null>(null);
  const [chaosToggling, setChaosToggling] = useState(false);
  const [loading, setLoading] = useState(false);
  const [responseText, setResponseText] = useState("");
  const [toolCalls, setToolCalls] = useState<unknown[] | null>(null);
  const [routing, setRouting] = useState<RoutingHeaders | null>(null);

  // Cost & Usage state
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [history, setHistory] = useState<UsageHistoryResponse | null>(null);
  const [page, setPage] = useState(1);

  // Semantic Cache state
  const [cacheStats, setCacheStats] = useState<CacheStats | null>(null);
  const [cacheConfig, setCacheConfig] = useState<CacheConfig | null>(null);
  const [cacheEntries, setCacheEntries] = useState<CacheEntriesResponse | null>(null);
  const [cacheEnabled, setCacheEnabled] = useState(true);
  const [cacheThreshold, setCacheThreshold] = useState("0.92");
  const [cacheTtl, setCacheTtl] = useState("3600");

  // Guardrails & Audit state
  const [policy, setPolicy] = useState<GuardrailPolicy | null>(null);
  const [topicsText, setTopicsText] = useState("");
  const [sampleText, setSampleText] = useState(
    "My email is rahul@example.com and phone is 9876543210."
  );
  const [testResult, setTestResult] = useState<GuardrailTestResponse | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    window.localStorage.setItem("tomato_theme", theme);
  }, [theme]);

  useEffect(() => {
    function onHashChange() {
      const parsed = parseHash();
      setRoute(parsed.route);
      setActiveTeamId(parsed.teamId);
    }
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const navigate = useCallback((target: string) => {
    const next = (VALID_ROUTES.has(target as RouteId) ? target : "dashboard") as RouteId;
    window.location.hash = `#/${next}`;
    setRoute(next);
    setActiveTeamId(null);
    setSidebarOpen(false);
    setError(null);
    setNotice(null);
  }, []);

  const openTeamWorkspace = useCallback((teamId: string) => {
    window.location.hash = `#/teams/${teamId}`;
    setRoute("teams");
    setActiveTeamId(teamId);
    setSidebarOpen(false);
    setError(null);
    setNotice(null);
  }, []);

  const setTeamApiKey = useCallback((teamId: string, rawKey: string) => {
    setTeamKeys((prev) => ({ ...prev, [teamId]: rawKey }));
  }, []);

  const handleTeamUpsert = useCallback((team: TeamRecord) => {
    setSessionTeams((prev) => {
      const idx = prev.findIndex((t) => t.id === team.id);
      if (idx === -1) return [team, ...prev];
      const next = [...prev];
      next[idx] = team;
      return next;
    });
  }, []);

  const handleKeyCreated = useCallback((key: CreatedApiKeyRecord) => {
    // Strip plaintext api_key before storing in shared session list!
    setSessionCreatedKeys((prev) => [
      { ...key, api_key: "" },
      ...prev.filter((item) => item.id !== key.id),
    ]);
  }, []);

  function requireKey(): boolean {
    if (!apiKey.trim()) {
      setError("Enter a team API key (tai_...). Never enter provider API keys here.");
      return false;
    }
    return true;
  }

  async function handleSend(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setResponseText("");
    setToolCalls(null);
    setRouting(null);
    if (!requireKey()) return;

    setLoading(true);
    const payload = {
      model,
      messages: [{ role: "user" as const, content: prompt }],
      stream,
      ...(useTools ? { tools: [SAMPLE_MULTIPLY_TOOL], tool_choice: "auto" as const } : {}),
    };
    const options = {
      baseUrl,
      apiKey,
      strategy,
      chaosHeader: chaosHeader.trim() || undefined,
    };

    try {
      if (stream) {
        const meta = await streamChatCompletion(payload, options, (deltaText, rawChunk) => {
          if (deltaText) setResponseText((prev) => prev + deltaText);
          const tc = (rawChunk as { choices?: Array<{ delta?: { tool_calls?: unknown[] } }> })
            ?.choices?.[0]?.delta?.tool_calls;
          if (tc) setToolCalls((prev) => [...(prev ?? []), ...tc]);
        });
        setRouting(meta);
      } else {
        const result = await sendChatCompletion(payload, options);
        setResponseText(result.content);
        setToolCalls(result.toolCalls);
        setRouting(result.routing);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed.");
    } finally {
      setLoading(false);
    }
  }

  const loadUsage = useCallback(
    async (targetPage = 1) => {
      if (!apiKey.trim()) return;
      setError(null);
      setLoading(true);
      try {
        const [sum, hist] = await Promise.all([
          fetchUsageSummary(baseUrl, apiKey),
          fetchUsageHistory(baseUrl, apiKey, targetPage, 10),
        ]);
        setSummary(sum);
        setHistory(hist);
        setPage(targetPage);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load usage.");
      } finally {
        setLoading(false);
      }
    },
    [baseUrl, apiKey]
  );

  const loadCache = useCallback(async () => {
    if (!apiKey.trim()) return;
    setError(null);
    setLoading(true);
    try {
      const [stats, cfg, entries] = await Promise.all([
        fetchCacheStats(baseUrl, apiKey),
        fetchCacheConfig(baseUrl, apiKey),
        fetchCacheEntries(baseUrl, apiKey, 1, 10),
      ]);
      setCacheStats(stats);
      setCacheConfig(cfg);
      setCacheEntries(entries);
      setCacheEnabled(cfg.enabled);
      setCacheThreshold(String(cfg.similarity_threshold));
      setCacheTtl(String(cfg.ttl_seconds));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load cache data.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey]);

  const loadGuardrails = useCallback(async () => {
    if (!apiKey.trim()) return;
    setError(null);
    setLoading(true);
    try {
      const data = await fetchGuardrailPolicy(baseUrl, apiKey);
      setPolicy(data);
      setTopicsText(data.blocked_topics.join("\n"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load guardrail policy.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey]);

  useEffect(() => {
    if (route === "tester") {
      void fetchChaosStatus(baseUrl)
        .then((res) => setChaosEnabled(res.chaos_enabled))
        .catch(() => setChaosEnabled(null));
    }
    if (!apiKey.trim()) return;
    if (route === "usage") void loadUsage(1);
    if (route === "cache") void loadCache();
    if (route === "guardrails") void loadGuardrails();
  }, [route, baseUrl, apiKey, loadUsage, loadCache, loadGuardrails]);

  async function handleCreateDemoKey() {
    setDemoKeyLoading(true);
    setError(null);
    setNotice(null);
    try {
      const res = await createDemoTeamKey(baseUrl, { rpm: 30, budget_inr: 200 });
      setApiKey(res.api_key);
      setNotice("Created a sandboxed demo Team API Key (in-memory only). You can replace it with your own key anytime.");
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not create a demo key. Ensure EVAL_API_ENABLED=true on the backend."
      );
    } finally {
      setDemoKeyLoading(false);
    }
  }

  async function handleToggleChaos(nextEnabled: boolean) {
    setChaosToggling(true);
    setError(null);
    setNotice(null);
    try {
      const res = await setChaosStatus(baseUrl, nextEnabled);
      setChaosEnabled(res.chaos_enabled);
      setNotice(
        `Chaos testing mode ${res.chaos_enabled ? "ENABLED" : "DISABLED"} in memory (development only — no .env edit or restart needed).`
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Chaos toggle is only available when ENVIRONMENT=development."
      );
    } finally {
      setChaosToggling(false);
    }
  }

  async function handleSaveCacheConfig(event: React.FormEvent) {
    event.preventDefault();
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const updated = await updateCacheConfig(baseUrl, apiKey, {
        enabled: cacheEnabled,
        similarity_threshold: Number(cacheThreshold),
        ttl_seconds: Number(cacheTtl),
      });
      setCacheConfig(updated);
      setNotice("Semantic cache config updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save cache config.");
    } finally {
      setLoading(false);
    }
  }

  async function handleInvalidateEntry(entryId: string) {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    try {
      await deleteCacheEntry(baseUrl, apiKey, entryId);
      setNotice("Cache entry invalidated.");
      await loadCache();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalidation failed.");
    }
  }

  async function handleClearCache() {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    try {
      const res = await clearTeamCache(baseUrl, apiKey);
      setNotice(`Invalidated ${res.invalidated_count} team cache entries.`);
      await loadCache();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to clear team cache.");
    }
  }

  async function handleSavePolicy(event: React.FormEvent) {
    event.preventDefault();
    if (!requireKey() || !policy) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const blocked_topics = topicsText
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
      const saved = await saveGuardrailPolicy(baseUrl, apiKey, {
        pii_detection_enabled: policy.pii_detection_enabled,
        pii_action: policy.pii_action,
        blocked_topics,
        topic_filter_action: policy.topic_filter_action,
        input_validation_enabled: policy.input_validation_enabled,
        output_validation_enabled: policy.output_validation_enabled,
        json_repair_enabled: policy.json_repair_enabled,
        max_repair_attempts: policy.max_repair_attempts,
      });
      setPolicy(saved);
      setNotice("Guardrail policy saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save policy.");
    } finally {
      setLoading(false);
    }
  }

  async function handleTestGuardrails() {
    if (!requireKey()) return;
    setError(null);
    try {
      setTestResult(await testGuardrailText(baseUrl, apiKey, sampleText));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Guardrail test failed.");
    }
  }

  async function handleLiveGuardrailTest() {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const res = await sendChatCompletion(
        {
          model: "auto",
          messages: [{ role: "user", content: sampleText }],
          stream: false,
        },
        { baseUrl, apiKey, strategy: "cheapest" }
      );
      setNotice(
        `Live request completed (provider: ${res.routing.provider ?? "n/a"}, PII redacted: ${res.routing.piiRedacted ? "yes" : "no"}). Check Guardrail Audit for recorded events.`
      );
    } catch (err) {
      setNotice(
        `Gateway blocked/rejected live test as expected: ${err instanceof Error ? err.message : "blocked"}. An audit log row has been recorded — open Guardrail Audit to view it.`
      );
    } finally {
      setLoading(false);
    }
  }

  const activeNav = ALL_NAV_ITEMS.find((item) => item.id === route) ?? ALL_NAV_ITEMS[0];

  return (
    <div className="app-shell">
      <div
        className={`sidebar-backdrop ${sidebarOpen ? "open" : ""}`}
        onClick={() => setSidebarOpen(false)}
      />

      <aside className={`sidebar ${sidebarOpen ? "open" : ""}`}>
        <div className="sidebar-brand">
          <span className="brand-mark" aria-hidden="true">T</span>
          <div>
            <div className="brand-title">Tomato AI</div>
            <div className="brand-sub">Admin Control Plane</div>
          </div>
        </div>
        <nav className="sidebar-nav" aria-label="Primary navigation">
          {NAV_GROUPS.map((group) => (
            <div key={group.section}>
              <div className="nav-group-label">{group.section}</div>
              {group.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`nav-item ${route === item.id ? "active" : ""}`}
                  onClick={() => navigate(item.id)}
                  aria-current={route === item.id ? "page" : undefined}
                >
                  <NavIcon id={item.id} />
                  <span>{item.label}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              aria-label="Open menu"
              onClick={() => setSidebarOpen(true)}
            >
              ☰
            </button>
            <div className="breadcrumb">
              <span>{activeNav.section}</span>
              <span>/</span>
              <strong>{activeNav.label}</strong>
            </div>
          </div>
          <div className="topbar-right">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setTheme((prev) => (prev === "light" ? "dark" : "light"))}
              aria-label="Toggle theme"
            >
              {theme === "light" ? "Dark Mode" : "Light Mode"}
            </button>
          </div>
        </header>

        <div className="connection-bar">
          <div className="connection-field" style={{ maxWidth: 280 }}>
            <label htmlFor="gw-url">Gateway Base URL</label>
            <input
              id="gw-url"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder={defaultBaseUrl}
            />
          </div>
          <div className="connection-field">
            <label htmlFor="team-key">Team API Key (in-memory only, never saved to localStorage)</label>
            <input
              id="team-key"
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="tai_..."
              autoComplete="off"
            />
          </div>
          <div className="connection-field" style={{ maxWidth: 220 }}>
            <label htmlFor="admin-key">Admin Key (optional, in-memory)</label>
            <input
              id="admin-key"
              type="password"
              value={adminKey}
              onChange={(e) => {
                const next = e.target.value;
                setAdminKey(next);
                setAdminApiKey(next);
                if (next.trim() && error?.includes("X-Tomato-Admin-Key")) {
                  setError(null);
                }
              }}
              placeholder="X-Tomato-Admin-Key"
              autoComplete="off"
            />
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6, height: 34 }}>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void handleCreateDemoKey()}
              disabled={demoKeyLoading}
              title="Creates a real sandboxed team API key via POST /api/eval/team (in-memory only)"
            >
              {demoKeyLoading ? "Creating..." : "Demo Key"}
            </button>
            <Badge tone={apiKey.trim() ? "ok" : "neutral"}>
              {apiKey.trim() ? "Key loaded" : "No key"}
            </Badge>
          </div>
        </div>

        <main className="page-content">
          {error && (
            <div className="banner banner-err" role="alert">
              <span><strong>Error:</strong> {error}</span>
              <button type="button" className="btn btn-sm" onClick={() => setError(null)}>Dismiss</button>
            </div>
          )}
          {notice && (
            <div className="banner banner-ok" role="status">
              <span>{notice}</span>
              <button type="button" className="btn btn-sm" onClick={() => setNotice(null)}>Dismiss</button>
            </div>
          )}

          {route === "dashboard" && (
            <DashboardPage
              baseUrl={baseUrl}
              onNavigate={navigate}
              onOpenTeam={openTeamWorkspace}
              onError={setError}
            />
          )}

          {route === "teams" && !activeTeamId && (
            <TeamsPage
              baseUrl={baseUrl}
              teamKeys={teamKeys}
              onTeamCreated={handleTeamUpsert}
              onKeyCreated={handleKeyCreated}
              onSetTeamKey={setTeamApiKey}
              onOpenTeam={openTeamWorkspace}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {route === "teams" && activeTeamId && (
            <TeamWorkspacePage
              baseUrl={baseUrl}
              teamId={activeTeamId}
              teamApiKey={teamKeys[activeTeamId] ?? ""}
              onSetTeamKey={setTeamApiKey}
              onKeyCreated={handleKeyCreated}
              onBack={() => navigate("teams")}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {route === "api-keys" && (
            <ApiKeysPage
              baseUrl={baseUrl}
              apiKey={apiKey}
              sessionTeams={sessionTeams}
              sessionCreatedKeys={sessionCreatedKeys}
              onKeyCreated={handleKeyCreated}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {route === "budgets" && (
            <BudgetsPage
              baseUrl={baseUrl}
              apiKey={apiKey}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {route === "rate-limits" && (
            <RateLimitsPage
              baseUrl={baseUrl}
              apiKey={apiKey}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {route === "routing-policies" && (
            <RoutingPoliciesPage
              baseUrl={baseUrl}
              apiKey={apiKey}
              sessionTeams={sessionTeams}
              onTeamUpdated={handleTeamUpsert}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {route === "developer" && <DeveloperIntegrationPage baseUrl={baseUrl} />}

          {route === "tester" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Gateway Tester</h1>
                  <p>Test OpenAI-compatible completions, routing strategies, SSE streaming, tool calling, and chaos headers.</p>
                </div>
              </div>
              <form onSubmit={handleSend} className="card" style={{ display: "grid", gap: 12 }}>
                <div className="grid-2" style={{ gap: 12 }}>
                  <label>
                    Model
                    <select value={model} onChange={(e) => setModel(e.target.value)}>
                      <option value="auto">auto</option>
                      <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite</option>
                      <option value="gpt-4o-mini">gpt-4o-mini</option>
                      <option value="gpt-4o">gpt-4o</option>
                    </select>
                  </label>
                  <label>
                    Routing Strategy
                    <select value={strategy} onChange={(e) => setStrategy(e.target.value as RoutingStrategy)}>
                      <option value="cheapest">cheapest</option>
                      <option value="fastest">fastest</option>
                      <option value="best_quality">best_quality</option>
                    </select>
                  </label>
                </div>
                <div className="sub-card" style={{ display: "grid", gap: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                    <div>
                      <strong style={{ fontSize: 13 }}>Chaos Fallback Testing (Dev Only)</strong>
                      <div className="field-hint">
                        Toggle <code>TOMATO_CHAOS_ENABLED</code> in memory without editing <code>.env</code> or restarting Docker.
                      </div>
                    </div>
                    <div className="btn-row">
                      <Badge tone={chaosEnabled ? "warn" : chaosEnabled === false ? "neutral" : "err"}>
                        {chaosEnabled === null ? "unavailable" : chaosEnabled ? "CHAOS ON" : "CHAOS OFF"}
                      </Badge>
                      <button
                        type="button"
                        className={`btn btn-sm ${chaosEnabled ? "btn-danger" : "btn-primary"}`}
                        disabled={chaosToggling || chaosEnabled === null}
                        onClick={() => void handleToggleChaos(!chaosEnabled)}
                      >
                        {chaosToggling
                          ? "Updating..."
                          : chaosEnabled
                            ? "Disable Chaos Mode"
                            : "Enable Chaos Mode"}
                      </button>
                    </div>
                  </div>
                  <label>
                    Optional X-Tomato-Chaos header
                    <input value={chaosHeader} onChange={(e) => setChaosHeader(e.target.value)} placeholder="fail-provider=gemini" />
                    <span className="field-hint">Quick presets:</span>
                  </label>
                  <div className="btn-row">
                    <button type="button" className="btn btn-sm" onClick={() => setChaosHeader("fail-provider=gemini")}>
                      fail-provider=gemini
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => setChaosHeader("fail-provider=groq")}>
                      fail-provider=groq
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => setChaosHeader("")}>
                      Clear Header
                    </button>
                  </div>
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 18, alignItems: "center" }}>
                  <label><input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} /> Stream (SSE)</label>
                  <label>
                    <input
                      type="checkbox"
                      checked={useTools}
                      onChange={(e) => {
                        setUseTools(e.target.checked);
                        if (e.target.checked) setPrompt("What is 25 multiplied by 4?");
                      }}
                    /> Include sample multiply tool
                  </label>
                  <span className="muted" style={{ fontSize: 12 }}>
                    Note: SSE streaming supports semantic cache HITs. Tool-calling and PII requests always bypass semantic cache.
                  </span>
                </div>
                <label>
                  Message
                  <textarea rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
                </label>
                <div>
                  <button type="submit" className="btn btn-primary" disabled={loading}>
                    {loading ? "Sending..." : "Send Request"}
                  </button>
                </div>
              </form>

              {routing && (
                <section className="card">
                  <div className="card-header"><h2 className="card-title">Routing &amp; Cache Metadata</h2></div>
                  <div style={{ fontSize: 13, display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                    <Badge tone="neutral">Provider: {routing.provider ?? "n/a"}</Badge>
                    <Badge tone="neutral">Model: {routing.model ?? "n/a"}</Badge>
                    <Badge tone="info">Strategy: {routing.strategy ?? "n/a"}</Badge>
                    <Badge tone={routing.cacheStatus === "HIT" ? "ok" : routing.cacheStatus === "BYPASS" ? "warn" : "neutral"}>
                      Cache: {routing.cacheStatus ?? "n/a"}
                      {routing.cacheSimilarity ? ` (${routing.cacheSimilarity})` : ""}
                    </Badge>
                    {routing.piiRedacted && <Badge tone="warn">PII Redacted</Badge>}
                    {routing.fallbackUsed && <Badge tone="warn">Fallback Used</Badge>}
                    {routing.chaosTriggered && <Badge tone="err">Chaos Triggered</Badge>}
                    {routing.requestId && <code>{routing.requestId}</code>}
                  </div>
                </section>
              )}
              {responseText && (
                <section className="card">
                  <div className="card-header"><h2 className="card-title">Response</h2></div>
                  <pre style={{ whiteSpace: "pre-wrap" }}>{responseText}</pre>
                </section>
              )}
              {toolCalls && (
                <section className="card">
                  <div className="card-header"><h2 className="card-title">Tool Calls (returned to client)</h2></div>
                  <pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(toolCalls, null, 2)}</pre>
                </section>
              )}
            </div>
          )}

          {route === "usage" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Cost & Usage</h1>
                  <p>Real token accounting and INR spending records for the authenticated team.</p>
                </div>
                <button type="button" className="btn" onClick={() => void loadUsage(page)} disabled={loading}>
                  Refresh Usage
                </button>
              </div>
              {summary && (
                <div className="kpi-grid">
                  <KpiCard label="Total Tokens" value={summary.total_tokens.toLocaleString()} hint={`In: ${summary.total_input_tokens} / Out: ${summary.total_output_tokens}`} />
                  <KpiCard label="Total Spend (INR)" value={formatInr(summary.total_spent_inr)} hint={`Reserved: ${formatInr(summary.reserved_inr)}`} />
                  <KpiCard label="Budget" value={summary.budget_amount != null ? formatInr(summary.budget_amount) : "None"} hint={summary.remaining_budget_inr != null ? `Remaining: ${formatInr(summary.remaining_budget_inr)}` : "No active budget"} />
                  <KpiCard label="Consumed" value={summary.budget_consumption_percent != null ? `${summary.budget_consumption_percent}%` : "—"} hint={`Requests: ${summary.total_requests}`} />
                </div>
              )}
              <section className="card">
                {!history || history.items.length === 0 ? (
                  <p className="muted" style={{ margin: 0 }}>
                    {apiKey.trim() ? "No usage records yet." : "Enter a team API key above to load usage history."}
                  </p>
                ) : (
                  <>
                    <div className="table-wrap">
                      <table className="table">
                        <thead>
                          <tr><th>Date</th><th>Provider</th><th>Model</th><th>In</th><th>Out</th><th>Total</th><th>Cost (INR)</th><th>Status</th></tr>
                        </thead>
                        <tbody>
                          {history.items.map((item) => (
                            <tr key={item.id}>
                              <td className="muted" style={{ fontSize: 12 }}>{formatDate(item.created_at)}</td>
                              <td>{item.provider}</td>
                              <td><code>{item.model}</code></td>
                              <td>{item.input_tokens}</td>
                              <td>{item.output_tokens}</td>
                              <td>{item.total_tokens}{item.usage_is_estimated ? "*" : ""}</td>
                              <td>{formatInr(item.cost_inr)}</td>
                              <td><Badge tone={item.request_status === "success" ? "ok" : "warn"}>{item.request_status}</Badge></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="btn-row" style={{ marginTop: 12 }}>
                      <button type="button" className="btn btn-sm" disabled={page <= 1} onClick={() => void loadUsage(page - 1)}>Prev</button>
                      <span style={{ fontSize: 12 }}>Page {history.page} of {history.total_pages}</span>
                      <button type="button" className="btn btn-sm" disabled={page >= history.total_pages} onClick={() => void loadUsage(page + 1)}>Next</button>
                    </div>
                  </>
                )}
              </section>
            </div>
          )}

          {route === "cache" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Semantic Cache</h1>
                  <p>Team-isolated pgvector similarity cache configuration, analytics, and invalidation.</p>
                </div>
                <div className="btn-row">
                  <button type="button" className="btn" onClick={() => void loadCache()} disabled={loading}>Refresh Cache</button>
                  <button type="button" className="btn btn-danger" onClick={() => void handleClearCache()} disabled={loading}>Invalidate Team Cache</button>
                </div>
              </div>
              {cacheStats && (
                <div className="kpi-grid">
                  <KpiCard label="Lookups / Hits" value={`${cacheStats.total_lookups} / ${cacheStats.cache_hits}`} hint={`Misses: ${cacheStats.cache_misses}`} />
                  <KpiCard label="Hit Rate" value={`${cacheStats.hit_rate_percent}%`} />
                  <KpiCard label="Est. Cost Avoided" value={formatInr(cacheStats.estimated_cost_avoided_inr)} />
                  <KpiCard label="Active Entries" value={cacheStats.active_entries} hint={`Expired: ${cacheStats.expired_entries}`} />
                </div>
              )}
              <section className="card">
                <form onSubmit={handleSaveCacheConfig} style={{ display: "grid", gap: 12, maxWidth: 480 }}>
                  <label>
                    <input type="checkbox" checked={cacheEnabled} onChange={(e) => setCacheEnabled(e.target.checked)} />
                    Semantic Cache Enabled
                  </label>
                  <label>
                    Similarity Threshold (0–1)
                    <input type="number" step="0.01" min="0" max="1" value={cacheThreshold} onChange={(e) => setCacheThreshold(e.target.value)} />
                    <span className="field-hint">Cosine similarity required for a cache HIT (default 0.92 — higher is stricter).</span>
                  </label>
                  <label>
                    Default TTL (seconds)
                    <input type="number" min="1" value={cacheTtl} onChange={(e) => setCacheTtl(e.target.value)} />
                    <span className="field-hint">Entries expire automatically after this duration (e.g. 3600 = 1 hour).</span>
                  </label>
                  <div><button type="submit" className="btn btn-primary" disabled={loading}>Save Cache Config</button></div>
                </form>
                {cacheConfig && (
                  <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
                    Embedding model: <code>{cacheConfig.embedding_provider}/{cacheConfig.embedding_model}</code> ({cacheConfig.embedding_dimensions} dims)
                  </div>
                )}
              </section>
              {cacheEntries && cacheEntries.items.length > 0 && (
                <section className="card">
                  <div className="table-wrap">
                    <table className="table">
                      <thead><tr><th>Provider</th><th>Model</th><th>Status</th><th>Hits</th><th>Saved/Hit</th><th>Expires</th><th>Action</th></tr></thead>
                      <tbody>
                        {cacheEntries.items.map((e) => (
                          <tr key={e.id}>
                            <td>{e.provider}</td>
                            <td><code>{e.model}</code></td>
                            <td><Badge tone={e.cache_status === "active" ? "ok" : "neutral"}>{e.cache_status}</Badge></td>
                            <td>{e.hit_count}</td>
                            <td>{formatInr(e.original_cost_inr)}</td>
                            <td className="muted" style={{ fontSize: 12 }}>{formatDate(e.expires_at)}</td>
                            <td>{e.cache_status === "active" && <button type="button" className="btn btn-sm btn-danger" onClick={() => void handleInvalidateEntry(e.id)}>Invalidate</button>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
            </div>
          )}

          {route === "guardrails" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Guardrails</h1>
                  <p>Configure PII detection/redaction, blocked topics, input/output validation, and JSON repair.</p>
                </div>
                <button type="button" className="btn" onClick={() => void loadGuardrails()} disabled={loading}>Refresh Policy</button>
              </div>
              {policy && (
                <section className="card">
                  <form onSubmit={handleSavePolicy} style={{ display: "grid", gap: 16, maxWidth: 620 }}>
                    {(!policy.pii_detection_enabled || !policy.input_validation_enabled || !policy.output_validation_enabled) && (
                      <div className="banner banner-warn">Warning: one or more security guardrail protections are currently disabled.</div>
                    )}
                    <div className="sub-card" style={{ display: "grid", gap: 10 }}>
                      <strong style={{ fontSize: 13 }}>PII Detection &amp; Redaction</strong>
                      <span className="field-hint">Detects email addresses, phone numbers, Aadhaar (Verhoeff-validated), and PAN numbers before calling LLM providers.</span>
                      <label><input type="checkbox" checked={policy.pii_detection_enabled} onChange={(e) => setPolicy({ ...policy, pii_detection_enabled: e.target.checked })} /> PII Detection Enabled</label>
                      <label>PII Action<select value={policy.pii_action} onChange={(e) => setPolicy({ ...policy, pii_action: e.target.value as "redact" | "block" })}><option value="redact">redact — mask PII before sending to provider</option><option value="block">block — reject request with HTTP 400</option></select></label>
                    </div>
                    <div className="sub-card" style={{ display: "grid", gap: 10 }}>
                      <strong style={{ fontSize: 13 }}>Blocked Topics</strong>
                      <label>
                        Topics List (one per line; prefix <code>re:</code> for regex)
                        <textarea rows={4} value={topicsText} onChange={(e) => setTopicsText(e.target.value)} placeholder={"gambling\nre:\\binsider trading\\b"} />
                      </label>
                      <label>Topic Filter Action<select value={policy.topic_filter_action} onChange={(e) => setPolicy({ ...policy, topic_filter_action: e.target.value as "block" | "log_only" })}><option value="block">block — reject with HTTP 400</option><option value="log_only">log_only — audit without blocking</option></select></label>
                    </div>
                    <div className="sub-card" style={{ display: "grid", gap: 10 }}>
                      <strong style={{ fontSize: 13 }}>Validation &amp; Automatic JSON Repair</strong>
                      <label><input type="checkbox" checked={policy.input_validation_enabled} onChange={(e) => setPolicy({ ...policy, input_validation_enabled: e.target.checked })} /> Input Validation Enabled</label>
                      <label><input type="checkbox" checked={policy.output_validation_enabled} onChange={(e) => setPolicy({ ...policy, output_validation_enabled: e.target.checked })} /> Output Validation Enabled (JSON / Schema)</label>
                      <label><input type="checkbox" checked={policy.json_repair_enabled} onChange={(e) => setPolicy({ ...policy, json_repair_enabled: e.target.checked })} /> Automatic JSON Repair Enabled (max 1 retry attempt)</label>
                    </div>
                    <div><button type="submit" className="btn btn-primary" disabled={loading}>Save Guardrail Policy</button></div>
                  </form>
                </section>
              )}
              <section className="card">
                <div className="card-header">
                  <div>
                    <h2 className="card-title">Test Guardrails</h2>
                    <p className="card-subtitle">
                      Dry run previews redaction/topic matching without creating audit logs. Use &quot;Send Live Gateway Test&quot; to record a real audit event.
                    </p>
                  </div>
                </div>
                <div style={{ display: "grid", gap: 10, maxWidth: 560 }}>
                  <textarea rows={3} value={sampleText} onChange={(e) => setSampleText(e.target.value)} />
                  <div className="btn-row">
                    <button type="button" className="btn" onClick={() => void handleTestGuardrails()} disabled={loading}>
                      Run Dry-Run Test (no audit log)
                    </button>
                    <button type="button" className="btn btn-primary" onClick={() => void handleLiveGuardrailTest()} disabled={loading}>
                      Send Live Gateway Test (records audit)
                    </button>
                  </div>
                  {testResult && <pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(testResult, null, 2)}</pre>}
                </div>
              </section>
            </div>
          )}

          {route === "audit" && (
            <AdminAuditPage
              baseUrl={baseUrl}
              onOpenTeam={openTeamWorkspace}
              onError={setError}
            />
          )}

          {route === "prompts" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Prompt Registry</h1>
                  <p>Manage team-isolated prompt templates, immutable versions, diffs, promotions, and rollbacks.</p>
                </div>
              </div>
              <PromptsPanel baseUrl={baseUrl} apiKey={apiKey} onError={setError} onNotice={setNotice} />
            </div>
          )}

          {route === "evaluations" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Evaluations</h1>
                  <p>Compare prompt versions and models on versioned datasets using accuracy, latency, and cost.</p>
                </div>
              </div>
              <EvaluationsPanel baseUrl={baseUrl} apiKey={apiKey} onError={setError} onNotice={setNotice} />
            </div>
          )}

          {route === "observability" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Observability &amp; Tracing</h1>
                  <p>Monitor the async Redis Streams trace pipeline, latency percentiles, provider metrics, and trace timelines.</p>
                </div>
              </div>
              <ObservabilityPanel baseUrl={baseUrl} apiKey={apiKey} onError={setError} />
            </div>
          )}

          {route === "refund-agent" && (
            <div style={{ display: "grid", gap: 18 }}>
              <div className="page-header">
                <div>
                  <h1>Refund Resolution Agent (M8)</h1>
                  <p>Reference tool-calling application executing exclusively through the Tomato AI Gateway.</p>
                </div>
              </div>
              <RefundAgentPanel baseUrl={baseUrl} apiKey={apiKey} onError={setError} onNotice={setNotice} />
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
