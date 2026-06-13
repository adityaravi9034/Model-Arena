"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Navbar from "@/components/Navbar";
import DomainBadge from "@/components/DomainBadge";
import { apiFetch, apiFetchWithAuth } from "@/lib/api";
import { useAuth } from "@/lib/auth";

// ── Types ────────────────────────────────────────────────

interface Deployment {
  model_id: number;
  domain: string;
  display_name: string;
  deployment_endpoint: string | null;
  deployed_at: string;
}

interface ApiKeyRow {
  id: number;
  model_id: number;
  model_display_name: string;
  created_at: string;
  is_active: boolean;
}

interface MarketplaceModel {
  id: number;
  domain: string;
  display_name: string;
  description: string;
  accuracy_summary: Record<string, unknown> | null;
  created_at: string;
}

interface DeployResult {
  model_id: number;
  deployment_endpoint: string;
  api_key: string;
  message: string;
}

// ── API Key Modal ────────────────────────────────────────

function ApiKeyModal({
  result,
  onClose,
}: {
  result: DeployResult;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(result.api_key);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-full max-w-md rounded-lg bg-white p-6 shadow-xl">
        <h3 className="text-lg font-semibold text-zinc-900">
          Model Deployed Successfully
        </h3>
        <div className="mt-4 rounded-md border border-amber-200 bg-amber-50 p-3">
          <p className="text-sm font-medium text-amber-800">
            Save this key — it won&apos;t be shown again.
          </p>
        </div>
        <div className="mt-4">
          <label className="text-sm font-medium text-zinc-600">API Key</label>
          <div className="mt-1 flex items-center gap-2">
            <code className="flex-1 rounded border bg-zinc-50 px-3 py-2 text-sm font-mono break-all">
              {result.api_key}
            </code>
            <button
              onClick={handleCopy}
              className="shrink-0 rounded bg-zinc-900 px-3 py-2 text-sm text-white hover:bg-zinc-700"
            >
              {copied ? "Copied!" : "Copy"}
            </button>
          </div>
        </div>
        <div className="mt-3">
          <label className="text-sm font-medium text-zinc-600">Endpoint</label>
          <code className="mt-1 block rounded border bg-zinc-50 px-3 py-2 text-sm font-mono">
            {result.deployment_endpoint}
          </code>
        </div>
        <button
          onClick={onClose}
          className="mt-6 w-full rounded bg-zinc-900 py-2 text-sm font-medium text-white hover:bg-zinc-700"
        >
          Done
        </button>
      </div>
    </div>
  );
}

// ── Tab: My Models ───────────────────────────────────────

function MyModelsTab({ token }: { token: string }) {
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        const res = await apiFetchWithAuth("/company/deployments", token);
        if (res.ok) setDeployments(await res.json());
      } finally {
        setLoading(false);
      }
    })();
  }, [token]);

  const copyEndpoint = (ep: string) => {
    navigator.clipboard.writeText(ep);
  };

  if (loading)
    return (
      <div className="flex justify-center py-12">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-zinc-300 border-t-zinc-900" />
      </div>
    );

  if (deployments.length === 0)
    return (
      <div className="py-12 text-center text-zinc-500">
        No deployed models yet. Browse the marketplace and deploy a model to get
        started.
      </div>
    );

  return (
    <div className="space-y-3">
      {deployments.map((d) => (
        <div
          key={`${d.model_id}-${d.deployed_at}`}
          className="flex items-center justify-between rounded-lg border bg-white p-4"
        >
          <div className="flex items-center gap-4">
            <DomainBadge domain={d.domain} />
            <div>
              <p className="font-medium text-zinc-900">{d.display_name}</p>
              <p className="text-xs text-zinc-500">
                Deployed{" "}
                {new Date(d.deployed_at).toLocaleDateString("en-US", {
                  year: "numeric",
                  month: "short",
                  day: "numeric",
                })}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <code className="rounded bg-zinc-50 px-2 py-1 text-xs font-mono text-zinc-600">
              {d.deployment_endpoint}
            </code>
            {d.deployment_endpoint && (
              <button
                onClick={() => copyEndpoint(d.deployment_endpoint!)}
                className="rounded border border-zinc-300 px-3 py-1.5 text-xs text-zinc-600 hover:bg-zinc-50"
              >
                Copy endpoint
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

// ── Tab: Browse ──────────────────────────────────────────

function BrowseTab({
  token,
  onDeployed,
}: {
  token: string;
  onDeployed: () => void;
}) {
  const [models, setModels] = useState<MarketplaceModel[]>([]);
  const [loading, setLoading] = useState(true);
  const [deployingId, setDeployingId] = useState<number | null>(null);
  const [deployResult, setDeployResult] = useState<DeployResult | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const res = await apiFetch("/marketplace/models");
        if (res.ok) setModels(await res.json());
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const handleDeploy = async (modelId: number) => {
    setDeployingId(modelId);
    setError("");
    try {
      const res = await apiFetchWithAuth(
        `/marketplace/models/${modelId}/deploy`,
        token,
        { method: "POST" }
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Deploy failed: ${res.status}`);
      }
      const data: DeployResult = await res.json();
      setDeployResult(data);
      onDeployed();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Deploy failed");
    } finally {
      setDeployingId(null);
    }
  };

  if (loading)
    return (
      <div className="flex justify-center py-12">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-zinc-300 border-t-zinc-900" />
      </div>
    );

  if (models.length === 0)
    return (
      <div className="py-12 text-center text-zinc-500">
        No models available yet. Models appear after the meta-learning agent
        processes top submissions.
      </div>
    );

  return (
    <>
      {error && (
        <div className="mb-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700">
          {error}
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {models.map((m) => (
          <div
            key={m.id}
            className="rounded-lg border bg-white p-5 shadow-sm"
          >
            <div className="flex items-start justify-between">
              <div>
                <DomainBadge domain={m.domain} />
                <h3 className="mt-2 text-lg font-semibold text-zinc-900">
                  {m.display_name}
                </h3>
              </div>
              <span className="text-xs text-zinc-400">
                {new Date(m.created_at).toLocaleDateString("en-US", {
                  year: "numeric",
                  month: "short",
                  day: "numeric",
                })}
              </span>
            </div>
            <p className="mt-2 text-sm text-zinc-600 line-clamp-3">
              {m.description}
            </p>
            {m.accuracy_summary && (
              <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
                {Object.entries(m.accuracy_summary).map(([key, val]) => (
                  <div key={key} className="rounded bg-zinc-50 px-2 py-1">
                    <span className="text-zinc-500">
                      {key.replace(/_/g, " ")}:
                    </span>{" "}
                    <span className="font-medium text-zinc-700">
                      {typeof val === "number" ? val.toFixed(2) : String(val)}
                    </span>
                  </div>
                ))}
              </div>
            )}
            <button
              onClick={() => handleDeploy(m.id)}
              disabled={deployingId === m.id}
              className="mt-4 w-full rounded bg-emerald-600 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              {deployingId === m.id ? "Deploying..." : "Deploy"}
            </button>
          </div>
        ))}
      </div>
      {deployResult && (
        <ApiKeyModal
          result={deployResult}
          onClose={() => setDeployResult(null)}
        />
      )}
    </>
  );
}

// ── Tab: API Keys ────────────────────────────────────────

function ApiKeysTab({ token, refreshKey }: { token: string; refreshKey: number }) {
  const [keys, setKeys] = useState<ApiKeyRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [revokingId, setRevokingId] = useState<number | null>(null);

  const fetchKeys = async () => {
    setLoading(true);
    try {
      const res = await apiFetchWithAuth("/company/api-keys", token);
      if (res.ok) setKeys(await res.json());
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchKeys();
  }, [token, refreshKey]);

  const handleRevoke = async (keyId: number) => {
    setRevokingId(keyId);
    try {
      const res = await apiFetchWithAuth(`/company/api-keys/${keyId}`, token, {
        method: "DELETE",
      });
      if (res.ok) {
        setKeys((prev) => prev.filter((k) => k.id !== keyId));
      }
    } finally {
      setRevokingId(null);
    }
  };

  if (loading)
    return (
      <div className="flex justify-center py-12">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-zinc-300 border-t-zinc-900" />
      </div>
    );

  if (keys.length === 0)
    return (
      <div className="py-12 text-center text-zinc-500">
        No active API keys. Deploy a model to generate one.
      </div>
    );

  return (
    <div className="space-y-3">
      {keys.map((k) => (
        <div
          key={k.id}
          className="flex items-center justify-between rounded-lg border bg-white p-4"
        >
          <div>
            <p className="font-medium text-zinc-900">
              {k.model_display_name}
            </p>
            <p className="text-xs text-zinc-500">
              Key #{k.id} — created{" "}
              {new Date(k.created_at).toLocaleDateString("en-US", {
                year: "numeric",
                month: "short",
                day: "numeric",
              })}
            </p>
          </div>
          <button
            onClick={() => handleRevoke(k.id)}
            disabled={revokingId === k.id}
            className="rounded border border-red-300 px-3 py-1.5 text-xs text-red-600 hover:bg-red-50 disabled:opacity-50"
          >
            {revokingId === k.id ? "Revoking..." : "Revoke"}
          </button>
        </div>
      ))}
    </div>
  );
}

// ── Main Page ────────────────────────────────────────────

type TabName = "my-models" | "browse" | "api-keys";

export default function CompanyPortalPage() {
  const { role, token, loading: authLoading } = useAuth();
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<TabName>("my-models");
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!authLoading && role !== "company") {
      router.push("/");
    }
  }, [authLoading, role, router]);

  if (authLoading || role !== "company") {
    return (
      <>
        <Navbar />
        <main className="flex justify-center py-16">
          <div className="h-8 w-8 animate-spin rounded-full border-4 border-zinc-300 border-t-zinc-900" />
        </main>
      </>
    );
  }

  const tabs: { key: TabName; label: string }[] = [
    { key: "my-models", label: "My Models" },
    { key: "browse", label: "Browse" },
    { key: "api-keys", label: "API Keys" },
  ];

  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-6xl px-4 py-8">
        <h1 className="text-2xl font-bold text-zinc-900 mb-6">
          Company Portal
        </h1>

        {/* Tabs */}
        <div className="flex gap-1 border-b border-zinc-200 mb-6">
          {tabs.map((tab) => (
            <button
              key={tab.key}
              onClick={() => setActiveTab(tab.key)}
              className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
                activeTab === tab.key
                  ? "border-zinc-900 text-zinc-900"
                  : "border-transparent text-zinc-500 hover:text-zinc-700"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {/* Tab content */}
        {activeTab === "my-models" && <MyModelsTab token={token!} />}
        {activeTab === "browse" && (
          <BrowseTab
            token={token!}
            onDeployed={() => setRefreshKey((k) => k + 1)}
          />
        )}
        {activeTab === "api-keys" && (
          <ApiKeysTab token={token!} refreshKey={refreshKey} />
        )}
      </main>
    </>
  );
}
