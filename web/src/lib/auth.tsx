import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, session, type User } from "./api";

const IDLE_MINUTES = 60;

interface AuthState { user: User | null; ready: boolean; login: (u: string, p: string) => Promise<void>; logout: (reason?: string) => void; notice: string | null }
const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const logout = useCallback((reason?: string) => {
    session.set(null);
    setUser(null);
    qc.clear();
    setNotice(reason ?? null);
  }, [qc]);

  useEffect(() => {
    session.onExpired = () => logout("Your session has expired. Please sign in again.");
    if (!session.token) { setReady(true); return; }
    api.me().then(setUser).catch(() => session.set(null)).finally(() => setReady(true));
  }, [logout]);

  // Sign out after a period of inactivity.
  useEffect(() => {
    if (!user) return;
    let timer = window.setTimeout(() => logout("You were signed out after an hour of inactivity."), IDLE_MINUTES * 60_000);
    const reset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => logout("You were signed out after an hour of inactivity."), IDLE_MINUTES * 60_000);
    };
    const events = ["mousedown", "keydown", "scroll", "touchstart"];
    events.forEach((e) => window.addEventListener(e, reset, { passive: true }));
    return () => { window.clearTimeout(timer); events.forEach((e) => window.removeEventListener(e, reset)); };
  }, [user, logout]);

  const login = useCallback(async (username: string, password: string) => {
    const res = await api.login(username, password);
    session.set(res.token);
    setNotice(null);
    setUser(res.user);
  }, []);

  const value = useMemo(() => ({ user, ready, login, logout, notice }), [user, ready, login, logout, notice]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
