import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { api, patch, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { ErrorBox, Modal, PageHead, Pill } from "../components/ui";
import { timeAgo } from "../format";
import type { Role, User } from "../types";

const ROLES: { value: Role; help: string }[] = [
  { value: "viewer", help: "Read-only" }, { value: "operator", help: "Orders, receiving, stock counts" },
  { value: "manager", help: "+ approve POs, sites, forecasts, products" }, { value: "admin", help: "+ users and warehouses" },
];

export function UsersPage() {
  const { user: me } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const { data, error } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/api/users") });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Partial<User> }) => patch(`/api/users/${id}`, body),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["users"] }); toast("good", "User updated"); },
    onError: (e: Error) => toast("critical", "Couldn't update the user", e.message),
  });
  return (
    <>
      <PageHead title="Users" subtitle="Who can sign in, and what each person is allowed to do."
        actions={<button className="btn primary" onClick={() => setAdding(true)}><Plus />Add user</button>} />
      <ErrorBox error={error} />
      <div className="table-wrap"><table>
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th className="r">Last sign-in</th><th /></tr></thead>
        <tbody>{data?.map((u) => (
          <tr key={u.id}><td>{u.name}{u.id === me?.id && <span className="muted"> (you)</span>}</td><td>{u.email}</td>
            <td><select className="input" style={{ width: 140 }} value={u.role} disabled={u.id === me?.id || update.isPending} aria-label={`Role for ${u.email}`}
              onChange={(e) => update.mutate({ id: u.id, body: { role: e.target.value as Role } })}>{ROLES.map((r) => <option key={r.value} value={r.value}>{r.value}</option>)}</select></td>
            <td>{u.is_active ? <Pill level="good">Active</Pill> : <Pill level="neutral">Deactivated</Pill>}</td>
            <td className="r">{timeAgo(u.last_login_at)}</td>
            <td className="r">{u.id !== me?.id && <button className="btn sm" disabled={update.isPending} onClick={() => update.mutate({ id: u.id, body: { is_active: !u.is_active } })}>{u.is_active ? "Deactivate" : "Reactivate"}</button>}</td></tr>
        ))}</tbody></table></div>
      {adding && <AddUser onClose={() => setAdding(false)} />}
    </>
  );
}

function AddUser({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({ name: "", email: "", role: "operator" as Role, password: "" });
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => post("/api/users", f),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["users"] }); toast("good", `${f.email} added`, "Share the temporary password with them privately."); onClose(); },
    onError: (e: Error) => setErr(e.message),
  });
  return (
    <Modal title="Add a user" onClose={onClose} width={480}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={save.isPending || !f.email || !f.name || f.password.length < 10} onClick={() => save.mutate()}>Add user</button></>}>
      <div className="field"><label htmlFor="un">Name</label><input id="un" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
      <div className="field"><label htmlFor="ue">Email</label><input id="ue" className="input" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
      <div className="field"><label htmlFor="ur">Role</label><select id="ur" className="input" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Role })}>
        {ROLES.map((r) => <option key={r.value} value={r.value}>{r.value} · {r.help}</option>)}</select></div>
      <div className="field"><label htmlFor="up">Temporary password</label><input id="up" className="input" type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
        <span className="hint">At least 10 characters. They can change it under Account.</span></div>
      <div className="form-err">{err}</div>
    </Modal>
  );
}
