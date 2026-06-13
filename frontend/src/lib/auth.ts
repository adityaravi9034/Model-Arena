"use client";

import { useState, useEffect, useCallback } from "react";
import Cookies from "js-cookie";

const TOKEN_COOKIE = "ma_token";

export interface AuthUser {
  id: number;
  email: string;
  role: string;
}

function decodeToken(token: string): AuthUser | null {
  try {
    const claims = JSON.parse(
      Buffer.from(token.split(".")[1], "base64").toString()
    );
    return {
      id: claims.user_id,
      email: claims.sub,
      role: claims.role,
    };
  } catch {
    return null;
  }
}

export function getToken(): string | undefined {
  return Cookies.get(TOKEN_COOKIE);
}

export function setToken(token: string) {
  Cookies.set(TOKEN_COOKIE, token, { expires: 1, sameSite: "lax" });
}

export function removeToken() {
  Cookies.remove(TOKEN_COOKIE);
}

export function useAuth() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const token = getToken();
    if (token) {
      const decoded = decodeToken(token);
      setUser(decoded);
    }
    setLoading(false);
  }, []);

  const logout = useCallback(() => {
    removeToken();
    setUser(null);
    window.location.href = "/login";
  }, []);

  const role = user?.role || null;

  return { user, loading, logout, role, token: getToken() };
}
