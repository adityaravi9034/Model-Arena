"use client";

import { useEffect, useState } from "react";
import Navbar from "@/components/Navbar";
import DomainBadge from "@/components/DomainBadge";
import { apiFetch, apiFetchWithAuth } from "@/lib/api";
import { useAuth } from "@/lib/auth";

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

function ModelCard({
  model,
  isCompany,
  token,
}: {
  model: MarketplaceModel;
  isCompany: boolean;
  token: string | undefined;
}) {
  const [deploying, setDeploying] = useState(false);
  const [deployResult, setDeployResult] = useState<DeployResult | null>(null);
  const [error, setError] = useState("");

  const handleDeploy = async () => {
    if (!token) return;
    setDeploying(true);
    setError("");
    try {
      const res = await apiFetchWithAuth(
        `/marketplace/models/${model.id}/deploy`,
        token,
        { method: "POST" }
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Deploy failed: ${res.status}`);
      }
      const data: DeployResult = await res.json();
      setDeployResult(data);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Deploy failed");
    } finally {
      setDeploying(false);
    }
  };

  const createdDate = new Date(model.created_at).toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });

  return (
    <>
      <div className="rounded-lg border bg-white p-5 shadow-sm">
        <div className="flex items-start justify-between">
          <div>
            <DomainBadge domain={model.domain} />
            <h3 className="mt-2 text-lg font-semibold text-zinc-900">
              {model.display_name}
            </h3>
          </div>
          <span className="text-xs text-zinc-400">{createdDate}</span>
        </div>

        <p className="mt-2 text-sm text-zinc-600 line-clamp-3">
          {model.description}
        </p>

        {model.accuracy_summary && (
          <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
            {Object.entries(model.accuracy_summary).map(([key, val]) => (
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

        {error && (
          <p className="mt-2 text-sm text-red-600">{error}</p>
        )}

        {isCompany && (
          <button
            onClick={handleDeploy}
            disabled={deploying}
            className="mt-4 w-full rounded bg-emerald-600 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            {deploying ? "Deploying..." : "Deploy"}
          </button>
        )}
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

export default function MarketplacePage() {
  const { role, token, loading: authLoading } = useAuth();
  const [models, setModels] = useState<MarketplaceModel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const fetchModels = async () => {
      try {
        const res = await apiFetch("/marketplace/models");
        if (!res.ok) throw new Error("Failed to load models");
        const data: MarketplaceModel[] = await res.json();
        setModels(data);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "Failed to load");
      } finally {
        setLoading(false);
      }
    };
    fetchModels();
  }, []);

  const isCompany = role === "company";

  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-6xl px-4 py-8">
        <div className="mb-6">
          <h1 className="text-2xl font-bold text-zinc-900">
            Model Marketplace
          </h1>
          <p className="mt-1 text-zinc-500">
            Deployable models trained by the meta-learning agent from top
            competition submissions.
          </p>
        </div>

        {loading || authLoading ? (
          <div className="flex justify-center py-16">
            <div className="h-8 w-8 animate-spin rounded-full border-4 border-zinc-300 border-t-zinc-900" />
          </div>
        ) : error ? (
          <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-700">
            {error}
          </div>
        ) : models.length === 0 ? (
          <div className="py-16 text-center">
            <p className="text-zinc-500">
              No models available yet. Models appear here after the
              meta-learning agent processes top submissions.
            </p>
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {models.map((m) => (
              <ModelCard
                key={m.id}
                model={m}
                isCompany={isCompany}
                token={token}
              />
            ))}
          </div>
        )}
      </main>
    </>
  );
}
