"use client";

import Link from "next/link";
import { useAuth } from "@/lib/auth";

export default function Navbar() {
  const { user, logout, role, loading } = useAuth();

  return (
    <nav className="border-b border-zinc-200 bg-white">
      <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4">
        {/* Logo */}
        <Link href="/" className="text-lg font-bold text-zinc-900">
          ModelArena
        </Link>

        {/* Center links */}
        <div className="flex items-center gap-6">
          <Link
            href="/"
            className="text-sm text-zinc-600 hover:text-zinc-900"
          >
            Home
          </Link>
          <Link
            href="/marketplace"
            className="text-sm text-zinc-600 hover:text-zinc-900"
          >
            Marketplace
          </Link>
          {(role === "reviewer" || role === "admin") && (
            <Link
              href="/reviewer"
              className="text-sm text-zinc-600 hover:text-zinc-900"
            >
              Reviewer Dashboard
            </Link>
          )}
          {role === "company" && (
            <Link
              href="/company"
              className="text-sm text-zinc-600 hover:text-zinc-900"
            >
              Company Portal
            </Link>
          )}
        </div>

        {/* Auth buttons */}
        <div className="flex items-center gap-3">
          {loading ? (
            <div className="h-4 w-20 animate-pulse rounded bg-zinc-200" />
          ) : user ? (
            <>
              <span className="text-sm text-zinc-500">{user.email}</span>
              <span className="text-xs text-zinc-400 rounded bg-zinc-100 px-1.5 py-0.5">
                {user.role}
              </span>
              <button
                onClick={logout}
                className="rounded border border-zinc-300 px-3 py-1.5 text-sm text-zinc-600 hover:bg-zinc-50"
              >
                Logout
              </button>
            </>
          ) : (
            <>
              <Link
                href="/login"
                className="rounded border border-zinc-300 px-3 py-1.5 text-sm text-zinc-600 hover:bg-zinc-50"
              >
                Login
              </Link>
              <Link
                href="/register"
                className="rounded bg-zinc-900 px-3 py-1.5 text-sm text-white hover:bg-zinc-800"
              >
                Register
              </Link>
            </>
          )}
        </div>
      </div>
    </nav>
  );
}
