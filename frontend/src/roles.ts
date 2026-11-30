import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { AuthConfig, Role } from "./types";

export const DEFAULT_ROLE_LABELS: Record<Role, string> = { admin: "Admin", manager: "Manager", operator: "Operator", viewer: "Viewer" };
export const ROLE_ORDER: Role[] = ["viewer", "operator", "manager", "admin"];

/** The names your organisation uses for each role (set by an admin in Settings). */
export function useRoleLabels() {
  const { data } = useQuery({ queryKey: ["auth-config"], queryFn: () => api<AuthConfig>("/api/auth/config"), staleTime: 60_000 });
  const labels = { ...DEFAULT_ROLE_LABELS, ...(data?.role_labels ?? {}) };
  return { labels, roleName: (r: Role | string | undefined) => (r ? labels[r as Role] ?? r : "") };
}
