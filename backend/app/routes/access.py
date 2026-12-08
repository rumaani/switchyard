"""Access management: roles, IdP group → role mappings, endpoint grants, users, audit log."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..models import AuditEvent, Endpoint, EndpointGrant, GroupMapping, Role, User, UserRole, utcnow
from ..security import passwords
from ..security.rbac import PERMISSIONS, Principal, require, resolve_roles
from .auth import client_ip, local_subject

router = APIRouter(prefix="/api", tags=["access"])
manage = require("access.manage")


def role_json(r: Role) -> dict:
    return {"id": r.id, "name": r.name, "description": r.description, "permissions": r.permissions or [],
            "builtin": r.builtin,
            "grants": [{"id": g.id, "endpoint_id": g.endpoint_id, "endpoint": g.endpoint.name, "tools": g.tools}
                       for g in r.grants]}


@router.get("/access/permissions")
def permissions(_: Principal = Depends(manage)):
    return PERMISSIONS


@router.get("/access/roles")
def list_roles(db: Session = Depends(get_db), _: Principal = Depends(require("workflows.view"))):
    return [role_json(r) for r in db.execute(select(Role).order_by(Role.name)).scalars()]


class RoleIn(BaseModel):
    name: str
    description: str = ""
    permissions: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.match(r"^[a-z][a-z0-9_.-]{1,63}$", v):
            raise ValueError("lowercase letters, digits, '.', '-' or '_'")
        return v

    @field_validator("permissions")
    @classmethod
    def _p(cls, v: list[str]) -> list[str]:
        bad = [x for x in v if x != "*" and x not in PERMISSIONS]
        if bad:
            raise ValueError(f"unknown permissions: {bad}")
        return sorted(set(v))


@router.post("/access/roles", status_code=201)
def create_role(body: RoleIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(manage)):
    if db.execute(select(Role).where(Role.name == body.name)).scalar_one_or_none():
        raise HTTPException(409, "Role exists")
    r = Role(name=body.name, description=body.description, permissions=body.permissions)
    db.add(r)
    db.flush()
    audit.record(db, p.email, "role.create", r.name, detail={"permissions": r.permissions}, ip=client_ip(request))
    return role_json(r)


@router.put("/access/roles/{role_id}")
def update_role(role_id: int, body: RoleIn, request: Request, db: Session = Depends(get_db),
                p: Principal = Depends(manage)):
    r = db.get(Role, role_id) or _404()
    if r.name == "admin" and "*" not in body.permissions:
        raise HTTPException(400, "The admin role must keep full control")
    before = list(r.permissions or [])
    if not r.builtin:
        r.name = body.name
    r.description, r.permissions = body.description, body.permissions
    audit.record(db, p.email, "role.update", r.name, detail={"before": before, "after": r.permissions},
                 ip=client_ip(request))
    return role_json(r)


@router.delete("/access/roles/{role_id}")
def delete_role(role_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(manage)):
    r = db.get(Role, role_id) or _404()
    if r.builtin:
        raise HTTPException(400, "Built-in roles cannot be deleted")
    audit.record(db, p.email, "role.delete", r.name, ip=client_ip(request))
    db.delete(r)
    return {"ok": True}


# --- group mappings ----------------------------------------------------------------

class MappingIn(BaseModel):
    idp_group: str = Field(min_length=1, max_length=255)
    role_id: int


@router.get("/access/mappings")
def list_mappings(db: Session = Depends(get_db), _: Principal = Depends(manage)):
    rows = db.execute(select(GroupMapping).order_by(GroupMapping.idp_group)).scalars()
    return [{"id": m.id, "idp_group": m.idp_group, "role_id": m.role_id, "role": m.role.name} for m in rows]


@router.post("/access/mappings", status_code=201)
def add_mapping(body: MappingIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(manage)):
    role = db.get(Role, body.role_id) or _404()
    group = body.idp_group.strip()
    exists = db.execute(select(GroupMapping).where(GroupMapping.idp_group == group,
                                                   GroupMapping.role_id == role.id)).scalar_one_or_none()
    if exists:
        raise HTTPException(409, "Mapping exists")
    m = GroupMapping(idp_group=group, role_id=role.id)
    db.add(m)
    db.flush()
    audit.record(db, p.email, "mapping.create", f"{group} -> {role.name}", ip=client_ip(request))
    return {"id": m.id, "idp_group": m.idp_group, "role_id": role.id, "role": role.name}


@router.delete("/access/mappings/{mapping_id}")
def delete_mapping(mapping_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(manage)):
    m = db.get(GroupMapping, mapping_id) or _404()
    audit.record(db, p.email, "mapping.delete", f"{m.idp_group} -> {m.role.name}", ip=client_ip(request))
    db.delete(m)
    return {"ok": True}


# --- endpoint grants ---------------------------------------------------------------

class GrantIn(BaseModel):
    role_id: int
    endpoint_id: int
    tools: list[str] = Field(default_factory=lambda: ["*"])


@router.put("/access/grants")
def upsert_grant(body: GrantIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(manage)):
    role = db.get(Role, body.role_id) or _404()
    ep = db.get(Endpoint, body.endpoint_id) or _404()
    tools = [t.strip() for t in body.tools if t.strip()]
    g = db.execute(select(EndpointGrant).where(EndpointGrant.role_id == role.id,
                                               EndpointGrant.endpoint_id == ep.id)).scalar_one_or_none()
    if not tools:
        if g:
            db.delete(g)
        audit.record(db, p.email, "grant.delete", f"{role.name} @ {ep.name}", ip=client_ip(request))
        return {"ok": True, "deleted": True}
    if g is None:
        g = EndpointGrant(role_id=role.id, endpoint_id=ep.id)
        db.add(g)
    g.tools = tools
    audit.record(db, p.email, "grant.upsert", f"{role.name} @ {ep.name}", detail={"tools": tools},
                 ip=client_ip(request))
    return {"ok": True, "tools": tools}


# --- users ---------------------------------------------------------------------------

def _group_roles(db: Session, u: User) -> list[str]:
    groups = [str(g) for g in (u.groups or [])]
    if not groups:
        return []
    rows = db.execute(select(Role.name).join(GroupMapping, GroupMapping.role_id == Role.id)
                      .where(GroupMapping.idp_group.in_(groups))).scalars()
    return sorted(set(rows))


def user_json(db: Session, u: User) -> dict:
    locked = bool(u.locked_until and (u.locked_until.replace(tzinfo=None) > utcnow().replace(tzinfo=None)))
    return {"id": u.id, "email": u.email, "name": u.name, "groups": u.groups or [], "disabled": u.disabled,
            "auth_source": u.auth_source or "sso", "roles": [r.name for r in resolve_roles(db, u)],
            "group_roles": _group_roles(db, u),
            "direct_role_ids": sorted(ur.role_id for ur in u.direct_roles),
            "must_change_password": bool(u.must_change_password), "locked": locked,
            "last_login_at": u.last_login_at, "created_by": u.created_by}


def _user(db: Session, user_id: int) -> User:
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    return u


def _set_direct_roles(db: Session, u: User, role_ids: list[int]) -> list[str]:
    roles = [db.get(Role, rid) for rid in set(role_ids)]
    if any(r is None for r in roles):
        raise HTTPException(422, "Unknown role")
    wanted = {r.id for r in roles}
    # apply only the difference: replacing the whole list would insert before deleting and
    # trip the (user_id, role_id) unique constraint for roles that stay
    for ur in list(u.direct_roles):
        if ur.role_id not in wanted:
            u.direct_roles.remove(ur)
    have = {ur.role_id for ur in u.direct_roles}
    for rid in sorted(wanted - have):
        u.direct_roles.append(UserRole(role_id=rid))
    db.flush()
    return sorted(r.name for r in roles)


@router.get("/access/users")
def list_users(db: Session = Depends(get_db), _: Principal = Depends(manage)):
    return [user_json(db, u) for u in db.execute(select(User).order_by(User.email)).scalars()]


class LocalUserIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    name: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=256)  # empty = generate one
    role_ids: list[int] = Field(default_factory=list)
    must_change_password: bool = True

    @field_validator("email")
    @classmethod
    def _e(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v):
            raise ValueError("enter a valid email address (it is the sign-in name)")
        return v


@router.post("/access/users", status_code=201)
def create_local_user(body: LocalUserIn, request: Request, db: Session = Depends(get_db),
                      p: Principal = Depends(manage)):
    if not get_settings().local_login_enabled:
        raise HTTPException(400, "Local accounts are turned off (LOCAL_LOGIN_ENABLED=false)")
    if db.execute(select(User).where(User.subject == local_subject(body.email))).scalar_one_or_none():
        raise HTTPException(409, "A local account with that email already exists")
    generated = not body.password
    pw = body.password or passwords.generate_password()
    if problems := passwords.policy_problems(pw, body.email):
        raise HTTPException(422, "Password needs: " + "; ".join(problems))
    u = User(subject=local_subject(body.email), email=body.email, name=body.name.strip() or body.email.split("@")[0],
             groups=[], auth_source="local", password_hash=passwords.hash_password(pw),
             must_change_password=body.must_change_password, failed_logins=0, created_by=p.email)
    db.add(u)
    db.flush()
    roles = _set_direct_roles(db, u, body.role_ids)
    audit.record(db, p.email, "user.create", u.email, detail={"source": "local", "roles": roles,
                 "must_change_password": body.must_change_password}, ip=client_ip(request))
    out = user_json(db, u)
    if generated:
        out["temporary_password"] = pw  # shown once to the admin; never stored in clear
    return out


class RolesIn(BaseModel):
    role_ids: list[int]


@router.put("/access/users/{user_id}/roles")
def set_user_roles(user_id: int, body: RolesIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(manage)):
    u = _user(db, user_id)
    if u.id == p.user_id:
        raise HTTPException(400, "Ask another admin to change your own roles")
    before = sorted(r.role.name for r in u.direct_roles)
    after = _set_direct_roles(db, u, body.role_ids)
    audit.record(db, p.email, "user.roles", u.email, detail={"before": before, "after": after}, ip=client_ip(request))
    return user_json(db, u)


class ResetIn(BaseModel):
    password: str = Field(default="", max_length=256)
    must_change_password: bool = True


@router.post("/access/users/{user_id}/reset-password")
def reset_password(user_id: int, body: ResetIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(manage)):
    u = _user(db, user_id)
    if u.auth_source != "local":
        raise HTTPException(400, "Only local accounts have passwords here")
    generated = not body.password
    pw = body.password or passwords.generate_password()
    if problems := passwords.policy_problems(pw, u.email):
        raise HTTPException(422, "Password needs: " + "; ".join(problems))
    u.password_hash, u.must_change_password = passwords.hash_password(pw), body.must_change_password
    u.failed_logins, u.locked_until = 0, None
    audit.record(db, p.email, "user.reset_password", u.email, ip=client_ip(request))
    out = user_json(db, u)
    if generated:
        out["temporary_password"] = pw
    return out


class UserPatch(BaseModel):
    disabled: bool


@router.patch("/access/users/{user_id}")
def patch_user(user_id: int, body: UserPatch, request: Request, db: Session = Depends(get_db),
               p: Principal = Depends(manage)):
    u = _user(db, user_id)
    if u.id == p.user_id and body.disabled:
        raise HTTPException(400, "You cannot disable yourself")
    u.disabled = body.disabled
    audit.record(db, p.email, "user.disable" if body.disabled else "user.enable", u.email, ip=client_ip(request))
    return {"ok": True}


@router.delete("/access/users/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(manage)):
    u = _user(db, user_id)
    if u.id == p.user_id:
        raise HTTPException(400, "You cannot delete yourself")
    if u.auth_source != "local":
        raise HTTPException(400, "SSO users are removed in your identity provider; you can disable them here")
    audit.record(db, p.email, "user.delete", u.email, ip=client_ip(request))
    db.delete(u)
    return {"ok": True}


# --- audit -------------------------------------------------------------------------

def _audit_query(actor: str | None, action: str | None, outcome: str | None, since: datetime | None):
    q = select(AuditEvent).order_by(AuditEvent.id.desc())
    if actor:
        q = q.where(AuditEvent.actor.ilike(f"%{actor}%"))
    if action:
        q = q.where(AuditEvent.action.ilike(f"{action}%"))
    if outcome:
        q = q.where(AuditEvent.outcome == outcome)
    if since:
        q = q.where(AuditEvent.ts >= since)
    return q


@router.get("/audit")
def list_audit(db: Session = Depends(get_db), _: Principal = Depends(require("audit.view")),
               actor: str | None = None, action: str | None = None, outcome: str | None = None,
               since: datetime | None = None, limit: int = Query(200, le=1000), before_id: int | None = None):
    q = _audit_query(actor, action, outcome, since).limit(limit)
    if before_id:
        q = q.where(AuditEvent.id < before_id)
    return [{"id": e.id, "ts": e.ts, "actor": e.actor, "action": e.action, "target": e.target,
             "outcome": e.outcome, "detail": e.detail, "ip": e.ip} for e in db.execute(q).scalars()]


@router.get("/audit/export.csv")
def export_audit(db: Session = Depends(get_db), p: Principal = Depends(require("audit.view")),
                 actor: str | None = None, action: str | None = None, outcome: str | None = None,
                 since: datetime | None = None):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "timestamp_utc", "actor", "action", "target", "outcome", "ip", "detail"])
    for e in db.execute(_audit_query(actor, action, outcome, since).limit(100_000)).scalars():
        w.writerow([e.id, e.ts.isoformat() if e.ts else "", e.actor, e.action, e.target, e.outcome, e.ip, e.detail])
    audit.record(db, p.email, "audit.export")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=switchyard-audit.csv"})


def _404():
    raise HTTPException(404, "Not found")
