import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeyRound, LogOut, MoreHorizontal, Pencil, Plus, UserCheck, X } from "lucide-react";
import { api, patch, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { ErrorBox, Modal, PageHead, Pill, Segmented } from "../components/ui";
import { fmtDateTime, timeAgo } from "../format";
import { useRoleLabels } from "../roles";
import type { OneTimeLink, Role, User } from "../types";

const ROLES: { value: Role; help: string }[] = [
  { value: "viewer", help: "Read-only" }, { value: "operator", help: "Orders, receiving, counting and moving stock" },
  { value: "manager", help: "+ approvals, sites, forecasts, products" }, { value: "admin", help: "+ users, warehouses, settings" },
];

const STATUS: Record<User["status"], JSX.Element> = {
  active: <Pill level="good">Active</Pill>, invited: <Pill level="info">Invited</Pill>,
  pending: <Pill level="warning">Requested</Pill>, deactivated: <Pill level="neutral">Deactivated</Pill>,
};

export function UsersPage() {
  const { user: me } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const { roleName } = useRoleLabels();
  const [params] = useSearchParams();
  const [adding, setAdding] = useState(() => params.get("add") === "1");
  const [renaming, setRenaming] = useState<User | null>(null);
  const [link, setLink] = useState<{ user: User; link: OneTimeLink } | null>(null);
  const [filter, setFilter] = useState<"all" | "active" | "invited" | "deactivated">("all");
  const { data, error } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/api/users") });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["users"] }); qc.invalidateQueries({ queryKey: ["dashboard"] }); };
  const fail = (title: string) => (e: Error) => toast("critical", title, e.message);
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Partial<User> }) => patch(`/api/users/${id}`, body),
    onSuccess: () => { refresh(); toast("good", "User updated"); }, onError: fail("Couldn't update the user"),
  });
  const makeLink = useMutation({
    mutationFn: (u: User) => post<OneTimeLink>(`/api/users/${u.id}/link`),
    onSuccess: (l, u) => { refresh(); setLink({ user: u, link: l }); }, onError: fail("Couldn't create a link"),
  });
  const signOut = useMutation({
    mutationFn: (u: User) => post(`/api/users/${u.id}/sign-out`),
    onSuccess: (_, u) => toast("good", `${u.name} is signed out everywhere`), onError: fail("Couldn't sign them out"),
  });
  const pending = (data ?? []).filter((u) => u.status === "pending");
  const resets = (data ?? []).filter((u) => u.reset_requested_at && u.status !== "pending");
  const people = (data ?? []).filter((u) => u.status !== "pending" && (filter === "all" || u.status === filter));

  return (
    <>
      <PageHead title="Users" subtitle="Who can sign in, and what each person is allowed to do."
        actions={<button className="btn primary" onClick={() => setAdding(true)}><Plus />Add user</button>} />
      <ErrorBox error={error} />

      {pending.length > 0 && <AccountRequests users={pending} onDone={refresh} />}

      {resets.length > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-head"><h3>Password reset requests</h3><span className="muted">{resets.length}</span></div>
          <table className="compact"><tbody>{resets.map((u) => (
            <tr key={u.id}><td><b>{u.name}</b> <span className="muted">{u.email}</span></td><td className="muted">asked {timeAgo(u.reset_requested_at)}</td>
              <td className="r"><button className="btn sm primary" disabled={makeLink.isPending} onClick={() => makeLink.mutate(u)}><KeyRound />Create reset link</button></td></tr>
          ))}</tbody></table>
        </div>
      )}

      <div className="toolbar">
        <Segmented label="Show" value={filter} onChange={setFilter}
          options={[{ value: "all", label: "Everyone" }, { value: "active", label: "Active" }, { value: "invited", label: "Invited" }, { value: "deactivated", label: "Deactivated" }]} />
      </div>
      <div className="table-wrap"><table>
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th className="r">Last sign-in</th><th /></tr></thead>
        <tbody>{people.map((u) => (
          <tr key={u.id}><td className="nowrap"><b>{u.name}</b>{u.id === me?.id && <span className="muted"> (you)</span>}
              <button className="btn ghost icon sm" aria-label={`Rename ${u.name}`} title="Rename" onClick={() => setRenaming(u)}><Pencil /></button></td><td>{u.email}</td>
            <td><select className="input" style={{ width: 130 }} value={u.role} disabled={u.id === me?.id || update.isPending} aria-label={`Role for ${u.email}`}
              onChange={(e) => update.mutate({ id: u.id, body: { role: e.target.value as Role } })}>{ROLES.map((r) => <option key={r.value} value={r.value}>{roleName(r.value)}</option>)}</select></td>
            <td>{STATUS[u.status]}</td>
            <td className="r" title={fmtDateTime(u.last_login_at)}>{u.last_login_at ? timeAgo(u.last_login_at) : <span className="muted">never</span>}</td>
            <td className="r">{u.id !== me?.id && <UserMenu u={u}
              onLink={() => makeLink.mutate(u)} onSignOut={() => signOut.mutate(u)}
              onToggle={() => update.mutate({ id: u.id, body: { is_active: !u.is_active } })} />}</td></tr>
        ))}{!people.length && <tr className="empty-row"><td colSpan={6}>Nobody here.</td></tr>}</tbody></table></div>
      <p className="muted" style={{ fontSize: 12 }}>Invite and reset links are emailed when email is set up (Settings → Email); they're always shown to you too. Each link works once.</p>
      {adding && <AddUser onClose={() => setAdding(false)} onLink={(u, l) => setLink({ user: u, link: l })} />}
      {renaming && <RenameModal user={renaming} onClose={() => setRenaming(null)} />}
      {link && <LinkModal user={link.user} link={link.link} onClose={() => setLink(null)} />}
    </>
  );
}

function UserMenu({ u, onLink, onSignOut, onToggle }: { u: User; onLink: () => void; onSignOut: () => void; onToggle: () => void }) {
  const [open, setOpen] = useState(false);
  const act = (fn: () => void) => () => { setOpen(false); fn(); };
  return (
    <div style={{ position: "relative", display: "inline-block" }}>
      <button className="btn ghost icon sm" aria-label={`Actions for ${u.email}`} aria-expanded={open} onClick={() => setOpen((o) => !o)}><MoreHorizontal /></button>
      {open && <div className="popover right" onMouseLeave={() => setOpen(false)}>
        {u.is_active && <button onClick={act(onLink)}><KeyRound />{u.status === "invited" ? "New invite link" : "Create password reset link"}</button>}
        {u.is_active && u.status === "active" && <button onClick={act(onSignOut)}><LogOut />Sign out everywhere</button>}
        <button onClick={act(onToggle)}>{u.is_active ? <><X />Deactivate</> : <><Check />Reactivate</>}</button>
      </div>}
    </div>
  );
}

function AccountRequests({ users, onDone }: { users: User[]; onDone: () => void }) {
  const toast = useToast();
  const [roles, setRoles] = useState<Record<number, Role>>({});
  const { roleName } = useRoleLabels();
  const decide = useMutation({
    mutationFn: ({ u, ok }: { u: User; ok: boolean }) => post(`/api/users/${u.id}/${ok ? "approve" : "decline"}`, ok ? { role: roles[u.id] ?? "viewer" } : {}),
    onSuccess: (_, { u, ok }) => { onDone(); toast("good", ok ? `${u.name} can sign in now` : "Request declined", ok ? `As ${roleName(roles[u.id] ?? "viewer")}. Let them know.` : undefined); },
    onError: (e: Error) => toast("critical", "Couldn't record the decision", e.message),
  });
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-head"><h3><UserCheck size={16} style={{ verticalAlign: -2 }} /> Account requests</h3><span className="muted">{users.length} waiting</span></div>
      <table className="compact"><tbody>{users.map((u) => (
        <tr key={u.id}><td><b>{u.name}</b><div className="muted" style={{ fontSize: 12 }}>{u.email} · {timeAgo(u.created_at)}</div></td>
          <td><select className="input" style={{ width: 150 }} aria-label={`Role for ${u.email}`} value={roles[u.id] ?? "viewer"} onChange={(e) => setRoles({ ...roles, [u.id]: e.target.value as Role })}>
            {ROLES.map((r) => <option key={r.value} value={r.value}>{roleName(r.value)}</option>)}</select></td>
          <td className="r nowrap"><button className="btn sm primary" disabled={decide.isPending} onClick={() => decide.mutate({ u, ok: true })}><Check />Approve</button>{" "}
            <button className="btn sm" disabled={decide.isPending} onClick={() => decide.mutate({ u, ok: false })}><X />Decline</button></td></tr>
      ))}</tbody></table>
    </div>
  );
}

function LinkModal({ user, link, onClose }: { user: User; link: OneTimeLink; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { try { await navigator.clipboard.writeText(link.url); setCopied(true); } catch { /* select manually */ } };
  return (
    <Modal title={link.kind === "invite" ? `Invite link for ${user.name}` : `Password reset link for ${user.name}`}
      subtitle={link.emailed ? `Emailed to ${user.email}. It works once and expires ${fmtDateTime(link.expires_at)}.` : `Send this to ${user.email}. It works once and expires ${fmtDateTime(link.expires_at)}.`} onClose={onClose} width={560}
      footer={<button className="btn primary" onClick={onClose}>Done</button>}>
      {link.emailed && <div className="camera-banner" role="status">✉️ <div><b>Sent by email.</b> You can also copy the link below as a backup.</div></div>}
      <div className="link-box"><input className="input" readOnly value={link.url} onFocus={(e) => e.target.select()} aria-label="Link" />
        <button className="btn" onClick={copy}>{copied ? <><Check />Copied</> : <><Copy />Copy</>}</button></div>
      <p className="reason">{link.kind === "invite" ? "Opening it lets them choose a password and signs them in." : "Opening it lets them choose a new password; all their other sessions end."} Treat it like a password: anyone with the link can use it.</p>
    </Modal>
  );
}

function AddUser({ onClose, onLink }: { onClose: () => void; onLink: (u: User, l: OneTimeLink) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({ name: "", email: "", role: "operator" as Role, password: "" });
  const { roleName } = useRoleLabels();
  const [mode, setMode] = useState<"invite" | "password">("invite");
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => post<User & { link: OneTimeLink | null }>("/api/users", { name: f.name, email: f.email, role: f.role, password: mode === "password" ? f.password : undefined }),
    onSuccess: (u) => {
      qc.invalidateQueries({ queryKey: ["users"] });
      if (u.link) onLink(u, u.link); else toast("good", `${f.email} added`, "Share the temporary password privately; they can change it under Account.");
      onClose();
    },
    onError: (e: Error) => setErr(e.message),
  });
  const ready = f.email && f.name && (mode === "invite" || f.password.length >= 10);
  return (
    <Modal title="Add a user" onClose={onClose} width={500}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={save.isPending || !ready} onClick={() => save.mutate()}>{mode === "invite" ? "Create invite link" : "Add user"}</button></>}>
      <div className="field"><label htmlFor="un">Name</label><input id="un" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
      <div className="field"><label htmlFor="ue">Email</label><input id="ue" className="input" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
      <div className="field"><label htmlFor="ur">Role</label><select id="ur" className="input" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Role })}>
        {ROLES.map((r) => <option key={r.value} value={r.value}>{roleName(r.value)} · {r.help}</option>)}</select></div>
      <div className="field"><span className="label">How they get in</span>
        <Segmented label="How they get in" value={mode} onChange={setMode} options={[{ value: "invite", label: "Invite link (recommended)" }, { value: "password", label: "Temporary password" }]} />
        <span className="hint">{mode === "invite" ? "You get a one-time link to send them; they choose their own password." : "You choose a password and tell them; they can change it under Account."}</span></div>
      {mode === "password" && <div className="field"><label htmlFor="up">Temporary password</label><input id="up" className="input" type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
        <span className="hint">At least 10 characters.</span></div>}
      <div className="form-err">{err}</div>
    </Modal>
  );
}

function RenameModal({ user, onClose }: { user: User; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [name, setName] = useState(user.name);
  const save = useMutation({
    mutationFn: () => patch(`/api/users/${user.id}`, { name: name.trim() }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["users"] }); toast("good", "Name changed"); onClose(); },
    onError: (e: Error) => toast("critical", "Couldn't rename", e.message),
  });
  return (
    <Modal title={`Rename ${user.name}`} subtitle={user.email} onClose={onClose} width={420}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!name.trim() || name.trim() === user.name || save.isPending} onClick={() => save.mutate()}>Save</button></>}>
      <div className="field"><label htmlFor="rn">Name</label><input id="rn" className="input" value={name} maxLength={120} onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && name.trim() && save.mutate()} /></div>
    </Modal>
  );
}
