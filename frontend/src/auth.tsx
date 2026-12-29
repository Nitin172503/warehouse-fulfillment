import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, post } from "./api";
import { atLeast } from "./format";
import type { Role, User } from "./types";

interface AuthState {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string, opts?: { admin?: boolean }) => Promise<User>;
  adopt: (user: User) => void;
  enterAsGuest: () => Promise<User>;
  logout: () => Promise<void>;
  can: (role: Role) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const qc = useQueryClient();

  useEffect(() => {
    api<{ user: User }>("/api/auth/me")
      .then((r) => setUser(r.user))
      .catch((e) => { if (!(e instanceof ApiError && e.status === 401)) console.error(e); })
      .finally(() => setLoading(false));
    const onUnauthorized = () => setUser(null);
    window.addEventListener("wms:unauthorized", onUnauthorized);
    return () => window.removeEventListener("wms:unauthorized", onUnauthorized);
  }, []);

  const login = useCallback(async (email: string, password: string, opts?: { admin?: boolean }) => {
    const r = await post<{ user: User }>("/api/auth/login", { email, password, admin: !!opts?.admin });
    qc.clear();
    setUser(r.user);
    return r.user;
  }, [qc]);

  /** Use a session the server already started (after setting a password from a link). */
  const adopt = useCallback((u: User) => { qc.clear(); setUser(u); }, [qc]);

  const enterAsGuest = useCallback(async () => {
    const r = await post<{ user: User }>("/api/auth/guest");
    adopt(r.user);
    return r.user;
  }, [adopt]);

  const logout = useCallback(async () => {
    await post("/api/auth/logout").catch(() => undefined);
    qc.clear();
    setUser(null);
  }, [qc]);

  const can = useCallback((role: Role) => atLeast(user?.role, role), [user]);

  return <AuthContext.Provider value={{ user, loading, login, adopt, enterAsGuest, logout, can }}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
