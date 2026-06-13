"use client";

import { useState, useEffect, useCallback } from "react";
import { API_URL } from "@/lib/api";
import { getToken } from "@/lib/auth";
import Navbar from "@/components/Navbar";
import DomainBadge from "@/components/DomainBadge";
import LoadingSpinner from "@/components/LoadingSpinner";
import ErrorMessage from "@/components/ErrorMessage";

interface PendingChallenge {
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

interface PendingSubmission {
  id: number;
  challenge_id: number;
  challenge_title: string;
  user_id: number;
  submitter_email: string;
  status: string;
  submitted_at: string;
}

type Tab = "challenges" | "submissions";

function formatDate(dateStr: string): string {
  return new Date(dateStr).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function ReviewerDashboard() {
  const [tab, setTab] = useState<Tab>("challenges");
  const [challenges, setChallenges] = useState<PendingChallenge[]>([]);
  const [submissions, setSubmissions] = useState<PendingSubmission[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notes, setNotes] = useState<Record<string, string>>({});

  const token = getToken();

  const fetchChallenges = useCallback(async () => {
    if (!token) return;
    const res = await fetch(`${API_URL}/reviewer/challenges`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) throw new Error("Failed to load pending challenges");
    const data = await res.json();
    return data.challenges || [];
  }, [token]);

  const fetchSubmissions = useCallback(async () => {
    if (!token) return;
    const res = await fetch(`${API_URL}/reviewer/submissions`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) throw new Error("Failed to load pending submissions");
    const data = await res.json();
    return data.submissions || [];
  }, [token]);

  async function loadData() {
    setLoading(true);
    setError("");
    try {
      const [c, s] = await Promise.all([fetchChallenges(), fetchSubmissions()]);
      setChallenges(c || []);
      setSubmissions(s || []);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadData();
  }, []);

  async function handleChallengeAction(
    id: number,
    action: "approve" | "reject"
  ) {
    setActionError("");
    try {
      const res = await fetch(`${API_URL}/reviewer/challenges/${id}`, {
        method: "PATCH",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          action,
          note: notes[`challenge-${id}`] || undefined,
        }),
      });
      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Action failed");
      }
      // Optimistic remove
      setChallenges((prev) => prev.filter((c) => c.id !== id));
    } catch (err: any) {
      setActionError(err.message);
    }
  }

  async function handleSubmissionAction(
    id: number,
    action: "approve" | "reject"
  ) {
    setActionError("");
    try {
      const res = await fetch(`${API_URL}/reviewer/submissions/${id}`, {
        method: "PATCH",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          action,
          note: notes[`submission-${id}`] || undefined,
        }),
      });
      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "Action failed");
      }
      // Optimistic remove
      setSubmissions((prev) => prev.filter((s) => s.id !== id));
    } catch (err: any) {
      setActionError(err.message);
    }
  }

  async function handleDownload(submissionId: number, fileType: "solution" | "csv") {
    try {
      const endpoint =
        fileType === "solution"
          ? `${API_URL}/reviewer/submissions/${submissionId}/solution-url`
          : `${API_URL}/reviewer/submissions/${submissionId}/csv-url`;
      const res = await fetch(endpoint, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error("Failed to get download URL");
      const data = await res.json();
      window.open(data.url, "_blank");
    } catch (err: any) {
      alert(err.message);
    }
  }

  function updateNote(key: string, value: string) {
    setNotes((prev) => ({ ...prev, [key]: value }));
  }

  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <h1 className="text-2xl font-bold text-zinc-900 mb-6">
          Reviewer Dashboard
        </h1>

        {/* Tabs */}
        <div className="flex border-b border-zinc-200 mb-6">
          <button
            onClick={() => setTab("challenges")}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px ${
              tab === "challenges"
                ? "border-zinc-900 text-zinc-900"
                : "border-transparent text-zinc-500 hover:text-zinc-700"
            }`}
          >
            Challenges
            {challenges.length > 0 && (
              <span className="ml-2 rounded-full bg-zinc-200 px-2 py-0.5 text-xs">
                {challenges.length}
              </span>
            )}
          </button>
          <button
            onClick={() => setTab("submissions")}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px ${
              tab === "submissions"
                ? "border-zinc-900 text-zinc-900"
                : "border-transparent text-zinc-500 hover:text-zinc-700"
            }`}
          >
            Submissions
            {submissions.length > 0 && (
              <span className="ml-2 rounded-full bg-zinc-200 px-2 py-0.5 text-xs">
                {submissions.length}
              </span>
            )}
          </button>
        </div>

        {actionError && (
          <div className="mb-4">
            <ErrorMessage message={actionError} />
          </div>
        )}

        {loading && <LoadingSpinner message="Loading review queue..." />}
        {error && <ErrorMessage message={error} retry={loadData} />}

        {/* Challenges tab */}
        {!loading && !error && tab === "challenges" && (
          <div className="space-y-4">
            {challenges.length === 0 ? (
              <p className="text-sm text-zinc-500 py-8 text-center">
                No pending challenges to review
              </p>
            ) : (
              challenges.map((c) => (
                <div
                  key={c.id}
                  className="rounded-lg border border-zinc-200 bg-white p-5"
                >
                  <div className="flex items-start justify-between gap-3 mb-2">
                    <h3 className="text-base font-semibold text-zinc-900">
                      {c.title}
                    </h3>
                    <DomainBadge domain={c.domain} />
                  </div>
                  <p className="text-sm text-zinc-600 mb-3">{c.description}</p>
                  <div className="flex gap-4 text-xs text-zinc-500 mb-4">
                    <span>Metric: {c.evaluation_metric.toUpperCase()}</span>
                    {c.baseline_score !== null && (
                      <span>Baseline: {c.baseline_score}</span>
                    )}
                    {c.deadline && <span>Deadline: {c.deadline}</span>}
                    <span>Created: {formatDate(c.created_at)}</span>
                  </div>
                  <div className="space-y-3">
                    <textarea
                      placeholder="Optional note..."
                      rows={2}
                      value={notes[`challenge-${c.id}`] || ""}
                      onChange={(e) =>
                        updateNote(`challenge-${c.id}`, e.target.value)
                      }
                      className="w-full rounded-md border border-zinc-200 px-3 py-2 text-sm focus:border-zinc-400 focus:outline-none"
                    />
                    <div className="flex gap-2">
                      <button
                        onClick={() => handleChallengeAction(c.id, "approve")}
                        className="rounded-md bg-green-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-green-700"
                      >
                        Approve
                      </button>
                      <button
                        onClick={() => handleChallengeAction(c.id, "reject")}
                        className="rounded-md bg-red-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-700"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        )}

        {/* Submissions tab */}
        {!loading && !error && tab === "submissions" && (
          <div className="space-y-4">
            {submissions.length === 0 ? (
              <p className="text-sm text-zinc-500 py-8 text-center">
                No pending submissions to review
              </p>
            ) : (
              submissions.map((s) => (
                <div
                  key={s.id}
                  className="rounded-lg border border-zinc-200 bg-white p-5"
                >
                  <div className="flex items-start justify-between gap-3 mb-2">
                    <div>
                      <h3 className="text-base font-semibold text-zinc-900">
                        Submission #{s.id}
                      </h3>
                      <p className="text-sm text-zinc-500">
                        Challenge: {s.challenge_title}
                      </p>
                    </div>
                    <span className="text-xs text-zinc-400">
                      {formatDate(s.submitted_at)}
                    </span>
                  </div>
                  <div className="text-sm text-zinc-600 mb-3">
                    Submitted by: {s.submitter_email}
                  </div>
                  <div className="flex gap-2 mb-4">
                    <button
                      onClick={() => handleDownload(s.id, "solution")}
                      className="rounded-md border border-zinc-300 px-3 py-1 text-xs font-medium text-zinc-600 hover:bg-zinc-50"
                    >
                      Download solution.py
                    </button>
                    <button
                      onClick={() => handleDownload(s.id, "csv")}
                      className="rounded-md border border-zinc-300 px-3 py-1 text-xs font-medium text-zinc-600 hover:bg-zinc-50"
                    >
                      Download submission.csv
                    </button>
                  </div>
                  <div className="space-y-3">
                    <textarea
                      placeholder="Optional note..."
                      rows={2}
                      value={notes[`submission-${s.id}`] || ""}
                      onChange={(e) =>
                        updateNote(`submission-${s.id}`, e.target.value)
                      }
                      className="w-full rounded-md border border-zinc-200 px-3 py-2 text-sm focus:border-zinc-400 focus:outline-none"
                    />
                    <div className="flex gap-2">
                      <button
                        onClick={() =>
                          handleSubmissionAction(s.id, "approve")
                        }
                        className="rounded-md bg-green-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-green-700"
                      >
                        Approve
                      </button>
                      <button
                        onClick={() =>
                          handleSubmissionAction(s.id, "reject")
                        }
                        className="rounded-md bg-red-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-700"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </main>
    </>
  );
}
