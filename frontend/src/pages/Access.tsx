import { useEffect, useState } from "react";
import { ago, api, type Endpoint, type Role, type UserRow } from "../api";
import { useAuth } from "../auth";
import { Badge, Drawer, Field, PageHeader, Spinner, Tabs, useToast } from "../components/ui";

type Tab = "mappings" | "roles" | "grants" | "users";

export default function Access() {
  const [tab, setTab] = useState<Tab>("mappings");
  const [roles, setRoles] = useState<Role[] | null>(null);
  const loadRoles = () => api.get<Role[]>("/api/access/roles").then(setRoles);
  useEffect(() => { loadRoles(); }, []);
  if (!roles) return <Spinner />;
  return (
    <>
      <PageHeader title="Access" subtitle="Who can do what. People get roles from their identity-provider groups, or directly from an admin here (including local accounts)." />
      <Tabs value={tab} onChange={setTab} tabs={[
        { id: "mappings", label: "Group → role" },
        { id: "roles", label: "Roles & permissions" },
        { id: "grants", label: "Endpoint grants" },
        { id: "users", label: "Users" },
      ]} />
      {tab === "mappings" && <Mappings roles={roles} />}
      {tab === "roles" && <Roles roles={roles} reload={loadRoles} />}
      {tab === "grants" && <Grants roles={roles} reload={loadRoles} />}
      {tab === "users" && <Users roles={roles} />}
    </>
  );
}

function Mappings({ roles }: { roles: Role[] }) {
  const toast = useToast();
  const [rows, setRows] = useState<any[] | null>(null);
  const [group, setGroup] = useState("");
  const [roleId, setRoleId] = useState(roles[0]?.id ?? 0);
  const load = () => api.get("/api/access/mappings").then(setRows);
  useEffect(() => { load(); }, []);
  const add = async () => {
    try { await api.post("/api/access/mappings", { idp_group: group, role_id: Number(roleId) }); setGroup(""); load(); }
    catch (e: any) { toast("error", e.message); }
  };
  if (!rows) return <Spinner />;
  return (
    <div className="card">
      <p className="muted small">
        Enter the group exactly as your IdP sends it in the token — a name (Okta, Keycloak) or an object ID / app-role value (Entra ID).
      </p>
      <table className="table">
        <thead><tr><th>IdP group</th><th>Role</th><th /></tr></thead>
        <tbody>
          {rows.map((m) => (
            <tr key={m.id}>
              <td><code>{m.idp_group}</code></td>
              <td><Badge tone="info">{m.role}</Badge></td>
              <td className="right"><button className="btn btn-ghost" onClick={async () => { await api.del(`/api/access/mappings/${m.id}`); load(); }}>Remove</button></td>
            </tr>
          ))}
          <tr>
            <td><input placeholder="e.g. FIN-EPM-Operators" value={group} onChange={(e) => setGroup(e.target.value)} /></td>
            <td><select value={roleId} onChange={(e) => setRoleId(Number(e.target.value))}>{roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></td>
            <td className="right"><button className="btn btn-primary" disabled={!group.trim()} onClick={add}>Add mapping</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function Roles({ roles, reload }: { roles: Role[]; reload: () => void }) {
  const toast = useToast();
  const [perms, setPerms] = useState<Record<string, string>>({});
  const [selId, setSelId] = useState(roles[0]?.id);
  const sel = roles.find((r) => r.id === selId);
  const [draft, setDraft] = useState<string[]>(sel?.permissions ?? []);
  const [desc, setDesc] = useState(sel?.description ?? "");
  const [newName, setNewName] = useState("");
  useEffect(() => { api.get("/api/access/permissions").then(setPerms); }, []);
  useEffect(() => { setDraft(sel?.permissions ?? []); setDesc(sel?.description ?? ""); }, [selId, roles]); // eslint-disable-line

  const save = async () => {
    try { await api.put(`/api/access/roles/${sel!.id}`, { name: sel!.name, description: desc, permissions: draft }); toast("ok", "Role saved"); reload(); }
    catch (e: any) { toast("error", e.message); }
  };
  const create = async () => {
    try { const r = await api.post<Role>("/api/access/roles", { name: newName, permissions: [] }); setNewName(""); await reload(); setSelId(r.id); }
    catch (e: any) { toast("error", e.message); }
  };
  const del = async () => {
    if (!confirm(`Delete role "${sel!.name}"? Its group mappings and grants go with it.`)) return;
    await api.del(`/api/access/roles/${sel!.id}`); setSelId(roles[0]?.id); reload();
  };

  return (
    <div className="split">
      <aside className="card tool-list">
        <ul>
          {roles.map((r) => (
            <li key={r.id}>
              <button className={r.id === selId ? "tool-item active" : "tool-item"} onClick={() => setSelId(r.id)}>
                <span className="row between"><strong>{r.name}</strong>{r.builtin && <Badge tone="muted">built-in</Badge>}</span>
                <span className="small muted clamp">{r.description}</span>
              </button>
            </li>
          ))}
        </ul>
        <div className="row gap-xs">
          <input placeholder="new role name" value={newName} onChange={(e) => setNewName(e.target.value.toLowerCase())} />
          <button className="btn" disabled={!newName} onClick={create}>Add</button>
        </div>
      </aside>
      {sel && (
        <section className="card stack">
          <div className="row between"><h2>{sel.name}</h2>{!sel.builtin && <button className="btn btn-danger-ghost" onClick={del}>Delete role</button>}</div>
          <input value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="Description" />
          {sel.permissions.includes("*") ? (
            <div className="alert alert-ok">Admin has every permission and every tool on every endpoint.</div>
          ) : (
            <div className="perm-grid">
              {Object.entries(perms).map(([k, v]) => (
                <label key={k} className="perm">
                  <input type="checkbox" checked={draft.includes(k)} onChange={(e) => setDraft(e.target.checked ? [...draft, k] : draft.filter((x) => x !== k))} />
                  <span><code>{k}</code><span className="small muted">{v}</span></span>
                </label>
              ))}
            </div>
          )}
          <div><button className="btn btn-primary" onClick={save}>Save role</button></div>
        </section>
      )}
    </div>
  );
}

function Grants({ roles, reload }: { roles: Role[]; reload: () => void }) {
  const toast = useToast();
  const [eps, setEps] = useState<Endpoint[] | null>(null);
  useEffect(() => { api.get<Endpoint[]>("/api/endpoints").then(setEps); }, []);
  if (!eps) return <Spinner />;
  const editable = roles.filter((r) => !r.permissions.includes("*"));
  const save = async (role: Role, ep: Endpoint, text: string) => {
    const tools = text.split(",").map((t) => t.trim()).filter(Boolean);
    const current = role.grants.find((g) => g.endpoint_id === ep.id)?.tools ?? [];
    if (tools.join(",") === current.join(",")) return;
    try { await api.put("/api/access/grants", { role_id: role.id, endpoint_id: ep.id, tools }); toast("ok", `${role.name} @ ${ep.name} updated`); reload(); }
    catch (e: any) { toast("error", e.message); }
  };
  return (
    <div className="card flush">
      <p className="muted small pad">
        Which tools each role may call on each endpoint. Comma-separated names or patterns: <code>*</code> = all, <code>get_*</code> = every tool starting with get_. Empty = no access. Admin always has everything.
      </p>
      <div className="table-scroll">
        <table className="table grants">
          <thead><tr><th>Role</th>{eps.map((e) => <th key={e.id}>{e.display_name}<br /><code className="small">{e.name}</code></th>)}</tr></thead>
          <tbody>
            {editable.map((r) => (
              <tr key={r.id}>
                <td><strong>{r.name}</strong></td>
                {eps.map((e) => {
                  const g = r.grants.find((x) => x.endpoint_id === e.id);
                  return (
                    <td key={e.id}>
                      <input key={`${r.id}-${e.id}-${g?.tools.join(",")}`} className="mono" defaultValue={g?.tools.join(", ") ?? ""} placeholder="no access"
                        onBlur={(ev) => save(r, e, ev.target.value)} onKeyDown={(ev) => ev.key === "Enter" && (ev.target as HTMLInputElement).blur()} />
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Users({ roles }: { roles: Role[] }) {
  const { me, config } = useAuth();
  const toast = useToast();
  const [users, setUsers] = useState<UserRow[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<UserRow | null>(null);
  const [secret, setSecret] = useState<{ email: string; password: string } | null>(null);
  const [filter, setFilter] = useState("");
  const load = () => api.get<UserRow[]>("/api/access/users").then(setUsers);
  useEffect(() => { load(); }, []);
  if (!users) return <Spinner />;

  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); toast("ok", ok); load(); } catch (e: any) { toast("error", e.message); }
  };
  const reset = async (u: UserRow) => {
    if (!confirm(`Reset the password for ${u.email}? They'll get a temporary password and must change it at next sign-in.`)) return;
    try {
      const r = await api.post<UserRow>(`/api/access/users/${u.id}/reset-password`, { must_change_password: true });
      setSecret({ email: u.email, password: r.temporary_password! });
      load();
    } catch (e: any) { toast("error", e.message); }
  };
  const shown = users.filter((u) => !filter || `${u.name} ${u.email}`.toLowerCase().includes(filter.toLowerCase()));

  return (
    <div className="card flush">
      <div className="row between pad wrap gap-s" style={{ paddingBottom: 12 }}>
        <p className="muted small" style={{ margin: 0, maxWidth: 640 }}>
          SSO users appear after their first sign-in and get roles from their groups; you can add extra roles here.
          Local users sign in with an email and password and get roles only from here.
        </p>
        <div className="row gap-s">
          <input placeholder="Search users" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: 200 }} />
          {config?.local_login && <button className="btn btn-primary" onClick={() => setAdding(true)}>+ Add local user</button>}
        </div>
      </div>
      <table className="table">
        <thead><tr><th>User</th><th>Type</th><th>Roles</th><th>Last sign-in</th><th /></tr></thead>
        <tbody>
          {shown.map((u) => (
            <tr key={u.id} className={u.disabled ? "dim" : ""}>
              <td>
                <strong>{u.name}</strong><br /><span className="small muted">{u.email}</span>
                {u.groups.length > 0 && <div className="small">{u.groups.map((g) => <code key={g}>{g}</code>)}</div>}
              </td>
              <td>
                <Badge tone={u.auth_source === "local" ? "warn" : "info"}>{u.auth_source === "local" ? "Local" : u.auth_source === "dev" ? "Dev" : "SSO"}</Badge>
                {u.locked && <Badge tone="danger">locked</Badge>}
                {u.must_change_password && <Badge tone="muted" title="Must set a new password at next sign-in">temp password</Badge>}
                {u.disabled && <Badge tone="muted">disabled</Badge>}
              </td>
              <td>
                {u.roles.length ? u.roles.map((r) => (
                  <Badge key={r} tone="info" title={u.group_roles.includes(r) ? "From an IdP group" : "Assigned here"}>
                    {r}{u.group_roles.includes(r) ? " ·g" : ""}
                  </Badge>
                )) : <span className="muted small">none</span>}
              </td>
              <td className="small muted">{ago(u.last_login_at)}</td>
              <td>
                {u.id !== me?.id && (
                  <div className="row-actions">
                    <button className="btn btn-ghost" onClick={() => setEditing(u)}>Roles</button>
                    {u.auth_source === "local" && <button className="btn btn-ghost" onClick={() => reset(u)}>{u.locked ? "Unlock & reset" : "Reset password"}</button>}
                    <button className="btn btn-ghost" onClick={() => act(() => api.patch(`/api/access/users/${u.id}`, { disabled: !u.disabled }), u.disabled ? "User enabled" : "User disabled")}>
                      {u.disabled ? "Enable" : "Disable"}
                    </button>
                    {u.auth_source === "local" && (
                      <button className="btn btn-ghost danger-text" onClick={() => confirm(`Delete ${u.email}? Their run history stays.`) &&
                        act(() => api.del(`/api/access/users/${u.id}`), "User deleted")}>Delete</button>
                    )}
                  </div>
                )}
                {u.id === me?.id && <span className="small muted">you</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {adding && <AddLocalUser roles={roles} onClose={() => setAdding(false)}
        onCreated={(u) => { setAdding(false); load(); if (u.temporary_password) setSecret({ email: u.email, password: u.temporary_password }); else toast("ok", `${u.email} created`); }} />}
      {editing && <EditRoles user={editing} roles={roles} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }} />}
      {secret && <SecretDialog {...secret} onClose={() => setSecret(null)} />}
    </div>
  );
}

function RoleChecks({ roles, value, onChange, fromGroups = [] }: {
  roles: Role[]; value: number[]; onChange: (v: number[]) => void; fromGroups?: string[];
}) {
  return (
    <div className="role-checks">
      {roles.map((r) => {
        const viaGroup = fromGroups.includes(r.name);
        return (
          <label key={r.id} className={viaGroup ? "locked-role" : ""}>
            <input type="checkbox" checked={viaGroup || value.includes(r.id)} disabled={viaGroup}
              onChange={(e) => onChange(e.target.checked ? [...value, r.id] : value.filter((x) => x !== r.id))} />
            <span>
              <strong>{r.name}</strong>
              <span className="small muted">{viaGroup ? "Granted by an IdP group — change it in the identity provider" : r.description}</span>
            </span>
          </label>
        );
      })}
    </div>
  );
}

function AddLocalUser({ roles, onClose, onCreated }: { roles: Role[]; onClose: () => void; onCreated: (u: UserRow) => void }) {
  const toast = useToast();
  const [f, setF] = useState({ email: "", name: "", password: "", must_change_password: true });
  const [roleIds, setRoleIds] = useState<number[]>(roles.filter((r) => r.name === "operator").map((r) => r.id));
  const [mode, setMode] = useState<"generate" | "set">("generate");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      onCreated(await api.post<UserRow>("/api/access/users", { ...f, password: mode === "set" ? f.password : "", role_ids: roleIds }));
    } catch (e: any) { toast("error", e.message); }
    setBusy(false);
  };
  return (
    <Drawer title="Add local user" onClose={onClose}
      footer={<><span className="grow" /><button className="btn btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn btn-primary" disabled={busy || !f.email || (mode === "set" && !f.password)} onClick={save}>{busy ? "Creating…" : "Create user"}</button></>}>
      <div className="stack">
        <div className="alert alert-warn small">
          Local accounts sit outside your company's SSO, so its MFA and offboarding don't apply. Use them for testing,
          vendors without SSO, or break-glass access — and disable them when they're no longer needed.
        </div>
        <Field label="Email" hint="This is their sign-in name">
          <input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} placeholder="tester@client.example" autoFocus />
        </Field>
        <Field label="Display name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Test Operator" /></Field>
        <Field label="Password">
          <div className="row gap-m small">
            <label className="row gap-xs"><input type="radio" checked={mode === "generate"} onChange={() => setMode("generate")} /> Generate a temporary one</label>
            <label className="row gap-xs"><input type="radio" checked={mode === "set"} onChange={() => setMode("set")} /> Set it myself</label>
          </div>
        </Field>
        {mode === "set" && (
          <Field label="Initial password" hint="12+ characters, 3 of: lowercase, uppercase, digits, symbols">
            <input type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
          </Field>
        )}
        <label className="row gap-xs small">
          <input type="checkbox" checked={f.must_change_password} onChange={(e) => setF({ ...f, must_change_password: e.target.checked })} />
          Require a new password at first sign-in
        </label>
        <Field label="Roles"><RoleChecks roles={roles} value={roleIds} onChange={setRoleIds} /></Field>
      </div>
    </Drawer>
  );
}

function EditRoles({ user, roles, onClose, onSaved }: { user: UserRow; roles: Role[]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [ids, setIds] = useState<number[]>(user.direct_role_ids);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await api.put(`/api/access/users/${user.id}/roles`, { role_ids: ids }); toast("ok", "Roles saved"); onSaved(); }
    catch (e: any) { toast("error", e.message); }
    setBusy(false);
  };
  return (
    <Drawer title={`Roles for ${user.name}`} onClose={onClose}
      footer={<><span className="grow" /><button className="btn btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn btn-primary" disabled={busy} onClick={save}>Save roles</button></>}>
      <div className="stack">
        <p className="small muted">{user.email} · {user.auth_source === "local" ? "local account" : "SSO account"}</p>
        <RoleChecks roles={roles} value={ids} onChange={setIds} fromGroups={user.group_roles} />
        <p className="small muted">Changes apply on their next click — no need to sign out.</p>
      </div>
    </Drawer>
  );
}

function SecretDialog({ email, password, onClose }: { email: string; password: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <Drawer title="Temporary password" onClose={onClose}
      footer={<><span className="grow" /><button className="btn btn-primary" onClick={onClose}>Done</button></>}>
      <div className="stack">
        <p>Give this to <strong>{email}</strong> over a secure channel. It's shown only once; they'll choose their own password when they sign in.</p>
        <div className="secret-box">
          <span>{password}</span>
          <button className="btn" onClick={() => { navigator.clipboard?.writeText(password); setCopied(true); }}>{copied ? "Copied" : "Copy"}</button>
        </div>
        <p className="small muted">Sign-in: {window.location.origin} → “Sign in with a local account”.</p>
      </div>
    </Drawer>
  );
}
