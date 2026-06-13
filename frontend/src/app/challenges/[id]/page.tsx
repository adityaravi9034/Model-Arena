"use client";

import { useState, useEffect, useCallback } from "react";
import { useParams } from "next/navigation";
import { API_URL } from "@/lib/api";
import { useAuth, getToken } from "@/lib/auth";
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
  creator_id: number;
  created_at: string;
}

interface LeaderboardEntry {
  user_email: string;
  score: number;
  rank: number;
  updated_at: string;
}

function truncateEmail(email: string): string {
  const [name, domain] = email.split("@");
  if (!domain) return email;
  const truncated = name.length > 4 ? name.slice(0, 4) + "..." : name;
  return `${truncated}@${domain}`;
}

function formatDate(dateStr: string): string {
  return new Date(dateStr).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function daysLeft(deadline: string | null): string {
  if (!deadline) return "No deadline";
  const diff = new Date(deadline).getTime() - Date.now();
  if (diff <= 0) return "Ended";
  const days = Math.ceil(diff / (1000 * 60 * 60 * 24));
  return `${days} day${days !== 1 ? "s" : ""} left`;
}

export default function ChallengeDetailPage() {
  const params = useParams();
  const challengeId = params.id as string;
  const { user, role } = useAuth();

  const [challenge, setChallenge] = useState<Challenge | null>(null);
  const [leaderboard, setLeaderboard] = useState<LeaderboardEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  // Submission form state
  const [solutionFile, setSolutionFile] = useState<File | null>(null);
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitSuccess, setSubmitSuccess] = useState<number | null>(null);
  const [submitError, setSubmitError] = useState("");

  const fetchChallenge = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/challenges/${challengeId}`);
      if (!res.ok) throw new Error("Challenge not found");
      return await res.json();
    } catch (err: any) {
      throw err;
    }
  }, [challengeId]);

  const fetchLeaderboard = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/leaderboard/${challengeId}`);
      if (!res.ok) return [];
      const data = await res.json();
      return data.entries || [];
    } catch {
      return [];
    }
  }, [challengeId]);

  async function loadAll() {
    setLoading(true);
    setError("");
    try {
      const [c, lb] = await Promise.all([fetchChallenge(), fetchLeaderboard()]);
      setChallenge(c);
      setLeaderboard(lb);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, [challengeId]);

  // Auto-refresh leaderboard every 30s
  useEffect(() => {
    const interval = setInterval(async () => {
      const lb = await fetchLeaderboard();
      setLeaderboard(lb);
    }, 30000);
    return () => clearInterval(interval);
  }, [fetchLeaderboard]);

  async function handleDownloadDataset() {
    const token = getToken();
    if (!token) {
      alert("Please login to download the dataset");
      return;
    }
    try {
      const res = await fetch(`${API_URL}/challenges/${challengeId}/dataset`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error("Failed to get download URL");
      const data = await res.json();
      window.open(data.url, "_blank");
    } catch (err: any) {
      alert(err.message);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!solutionFile || !csvFile) return;
    setSubmitting(true);
    setSubmitError("");
    setSubmitSuccess(null);

    const token = getToken();
    if (!token) {
      setSubmitError("Please login first");
      setSubmitting(false);
      return;
    }

    const formData = new FormData();
    formData.append("solution_file", solutionFile);
    formData.append("submission_csv", csvFile);

    try {
      const res = await fetch(
        `${API_URL}/submissions/?challenge_id=${challengeId}`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: formData,
        }
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Submission failed");
      setSubmitSuccess(data.id);
      setSolutionFile(null);
      setCsvFile(null);
      // Reset file inputs
      const form = e.target as HTMLFormElement;
      form.reset();
    } catch (err: any) {
      setSubmitError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) {
    return (
      <>
        <Navbar />
        <main className="mx-auto max-w-4xl px-4 py-8">
          <LoadingSpinner message="Loading challenge..." />
        </main>
      </>
    );
  }

  if (error || !challenge) {
    return (
      <>
        <Navbar />
        <main className="mx-auto max-w-4xl px-4 py-8">
          <ErrorMessage message={error || "Challenge not found"} retry={loadAll} />
        </main>
      </>
    );
  }

  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-4xl px-4 py-8">
        {/* Challenge header */}
        <div className="mb-8">
          <div className="flex items-start gap-3 mb-3">
            <h1 className="text-2xl font-bold text-zinc-900">
              {challenge.title}
            </h1>
            <DomainBadge domain={challenge.domain} />
          </div>
          <p className="text-zinc-600 mb-4">{challenge.description}</p>

          <div className="flex flex-wrap items-center gap-6 text-sm text-zinc-500">
            <div>
              <span className="text-zinc-400">Metric:</span>{" "}
              <span className="font-medium text-zinc-700">
                {challenge.evaluation_metric.toUpperCase()}
              </span>
            </div>
            {challenge.baseline_score !== null && (
              <div>
                <span className="text-zinc-400">Baseline:</span>{" "}
                <span className="font-medium text-zinc-700">
                  {challenge.baseline_score.toFixed(4)}
                </span>
              </div>
            )}
            {challenge.deadline && (
              <div>
                <span className="text-zinc-400">Deadline:</span>{" "}
                <span className="font-medium text-zinc-700">
                  {formatDate(challenge.deadline)} ({daysLeft(challenge.deadline)})
                </span>
              </div>
            )}
          </div>

          <div className="mt-4">
            <button
              onClick={handleDownloadDataset}
              className="rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-50"
            >
              Download Dataset
            </button>
          </div>
        </div>

        {/* Submission form (participants only) */}
        {role === "participant" && challenge.status === "active" && (
          <div className="mb-8 rounded-lg border border-zinc-200 bg-white p-6">
            <h2 className="text-lg font-semibold text-zinc-900 mb-4">
              Submit Solution
            </h2>

            {submitSuccess && (
              <div className="mb-4 rounded-md border border-green-200 bg-green-50 px-4 py-3">
                <p className="text-sm text-green-700">
                  Submission #{submitSuccess} created successfully. It will be
                  reviewed before grading.
                </p>
              </div>
            )}

            {submitError && (
              <div className="mb-4">
                <ErrorMessage message={submitError} />
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-zinc-700 mb-1">
                  solution.py
                </label>
                <input
                  type="file"
                  accept=".py"
                  onChange={(e) => setSolutionFile(e.target.files?.[0] || null)}
                  className="block w-full text-sm text-zinc-500 file:mr-3 file:rounded-md file:border file:border-zinc-300 file:bg-white file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-zinc-700 hover:file:bg-zinc-50"
                />
                <p className="mt-1 text-xs text-zinc-400">
                  Your solution script that reads the dataset and writes output.csv
                </p>
              </div>

              <div>
                <label className="block text-sm font-medium text-zinc-700 mb-1">
                  submission.csv
                </label>
                <input
                  type="file"
                  accept=".csv"
                  onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
                  className="block w-full text-sm text-zinc-500 file:mr-3 file:rounded-md file:border file:border-zinc-300 file:bg-white file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-zinc-700 hover:file:bg-zinc-50"
                />
                <p className="mt-1 text-xs text-zinc-400">
                  Your expected output CSV for cross-checking
                </p>
              </div>

              <button
                type="submit"
                disabled={submitting || !solutionFile || !csvFile}
                className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
              >
                {submitting ? "Submitting..." : "Submit"}
              </button>
            </form>
          </div>
        )}

        {/* Leaderboard */}
        <div className="rounded-lg border border-zinc-200 bg-white p-6">
          <h2 className="text-lg font-semibold text-zinc-900 mb-4">
            Leaderboard
          </h2>

          {leaderboard.length === 0 ? (
            <p className="text-sm text-zinc-500">
              No scores yet. Be the first to submit!
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-zinc-200 text-left">
                    <th className="pb-2 pr-4 font-medium text-zinc-500 w-16">
                      Rank
                    </th>
                    <th className="pb-2 pr-4 font-medium text-zinc-500">
                      Participant
                    </th>
                    <th className="pb-2 pr-4 font-medium text-zinc-500 text-right">
                      Score
                    </th>
                    <th className="pb-2 font-medium text-zinc-500 text-right">
                      Updated
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {leaderboard.map((entry, idx) => (
                    <tr
                      key={idx}
                      className="border-b border-zinc-100 last:border-0"
                    >
                      <td className="py-2 pr-4 font-medium text-zinc-700">
                        #{entry.rank}
                      </td>
                      <td className="py-2 pr-4 text-zinc-600">
                        {truncateEmail(entry.user_email)}
                      </td>
                      <td className="py-2 pr-4 text-right font-mono text-zinc-800">
                        {entry.score.toFixed(4)}
                      </td>
                      <td className="py-2 text-right text-zinc-500">
                        {formatDate(entry.updated_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </main>
    </>
  );
}
