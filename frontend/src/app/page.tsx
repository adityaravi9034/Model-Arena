"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { API_URL } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import Navbar from "@/components/Navbar";
import DomainBadge from "@/components/DomainBadge";
import LoadingSpinner from "@/components/LoadingSpinner";
import ErrorMessage from "@/components/ErrorMessage";

interface Challenge {
  id: number;
  title: string;
  description: string;
  domain: string;
  evaluation_metric: string;
  baseline_score: number | null;
  deadline: string | null;
  status: string;
  created_at: string;
}

function daysLeft(deadline: string | null): string {
  if (!deadline) return "No deadline";
  const diff = new Date(deadline).getTime() - Date.now();
  if (diff <= 0) return "Ended";
  const days = Math.ceil(diff / (1000 * 60 * 60 * 24));
  return `${days} day${days !== 1 ? "s" : ""} left`;
}

export default function HomePage() {
  const { role } = useAuth();
  const [challenges, setChallenges] = useState<Challenge[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function fetchChallenges() {
    setLoading(true);
    setError("");
    try {
      const res = await fetch(`${API_URL}/challenges/`);
      if (!res.ok) throw new Error("Failed to load challenges");
      const data = await res.json();
      setChallenges(data.challenges || []);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchChallenges();
  }, []);

  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-6xl px-4 py-8">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-bold text-zinc-900">Challenges</h1>
            <p className="text-sm text-zinc-500 mt-1">
              Browse active ML challenges and compete on the leaderboard
            </p>
          </div>
          {(role === "participant" || role === "admin") && (
            <Link
              href="/challenges/new"
              className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800"
            >
              Create Challenge
            </Link>
          )}
        </div>

        {loading && <LoadingSpinner message="Loading challenges..." />}
        {error && <ErrorMessage message={error} retry={fetchChallenges} />}

        {!loading && !error && challenges.length === 0 && (
          <div className="text-center py-16 text-zinc-500">
            <p className="text-lg">No active challenges yet</p>
            <p className="text-sm mt-1">Check back soon or create one!</p>
          </div>
        )}

        {!loading && !error && challenges.length > 0 && (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {challenges.map((c) => (
              <Link
                key={c.id}
                href={`/challenges/${c.id}`}
                className="block rounded-lg border border-zinc-200 bg-white p-5 hover:border-zinc-300 hover:shadow-sm transition-shadow"
              >
                <div className="flex items-start justify-between gap-2 mb-3">
                  <h2 className="text-base font-semibold text-zinc-900 leading-tight">
                    {c.title}
                  </h2>
                  <DomainBadge domain={c.domain} />
                </div>
                <p className="text-sm text-zinc-500 line-clamp-2 mb-4">
                  {c.description}
                </p>
                <div className="flex items-center justify-between text-xs text-zinc-500">
                  <span className="font-medium">
                    {c.evaluation_metric.toUpperCase()}
                  </span>
                  {c.baseline_score !== null && (
                    <span>Baseline: {c.baseline_score.toFixed(4)}</span>
                  )}
                  <span>{daysLeft(c.deadline)}</span>
                </div>
              </Link>
            ))}
          </div>
        )}

        {/* Company CTA banner */}
        <div className="mt-12 rounded-lg border border-emerald-200 bg-emerald-50 p-6 text-center">
          <p className="text-sm font-medium text-emerald-800">
            Are you a company looking for ML models?
          </p>
          <p className="mt-1 text-sm text-emerald-600">
            Deploy production-ready models trained on winning competition strategies.
          </p>
          <div className="mt-3 flex items-center justify-center gap-3">
            <Link
              href="/register/company"
              className="rounded-md bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500"
            >
              Register your company
            </Link>
            <Link
              href="/marketplace"
              className="rounded-md border border-emerald-300 px-4 py-2 text-sm font-medium text-emerald-700 hover:bg-emerald-100"
            >
              Browse marketplace
            </Link>
          </div>
        </div>
      </main>
    </>
  );
}
