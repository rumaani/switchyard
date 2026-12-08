import sqlite3
import tempfile

from conftest import make_client

from app.security import passwords


def _roles(admin):
    return {r["name"]: r["id"] for r in admin.get("/api/access/roles").json()}


def _create(admin, email, roles=("operator",), password="", must_change=True):
    ids = [_roles(admin)[r] for r in roles]
    r = admin.post("/api/access/users", json={"email": email, "name": email.split("@")[0], "password": password,
                                              "role_ids": ids, "must_change_password": must_change})
    assert r.status_code == 201, r.text
    return r.json()


def _login(base_app, email, password):
    c = make_client(base_app)
    return c, c.post("/api/auth/local-login", json={"email": email, "password": password})


def test_password_hashing_and_policy():
    h = passwords.hash_password("Correct-Horse-9")
    assert h.startswith("scrypt$") and "Correct" not in h
    assert passwords.verify_password("Correct-Horse-9", h)
    assert not passwords.verify_password("wrong", h)
    assert not passwords.verify_password("x", None)
    assert passwords.policy_problems("short")
    assert passwords.policy_problems("alllowercaseletters")  # one character class only
    assert passwords.policy_problems("Priya-Secret-2026", "priya@x.com")  # contains username
    assert not passwords.policy_problems(passwords.generate_password())


def test_auth_config_advertises_local_login(anon):
    assert anon.get("/api/auth/config").json()["local_login"] is True


def test_admin_creates_local_user_with_generated_password_and_forced_change(admin, base_app):
    u = _create(admin, "nina@client.example", roles=("operator",))
    temp = u["temporary_password"]
    assert u["auth_source"] == "local" and u["roles"] == ["operator"] and u["must_change_password"]

    c, r = _login(base_app, "nina@client.example", temp)
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    # everything except /api/auth/* is blocked until the password is changed
    assert c.get("/api/workflows").status_code == 403
    assert c.post("/api/auth/change-password", json={"current_password": temp,
                                                     "new_password": "weak"}).status_code == 422
    r = c.post("/api/auth/change-password", json={"current_password": temp, "new_password": "Month-End-Close-77"})
    assert r.status_code == 200 and r.json()["must_change_password"] is False
    assert c.get("/api/workflows").status_code == 200

    # new password works, old one doesn't
    assert _login(base_app, "nina@client.example", temp)[1].status_code == 401
    assert _login(base_app, "NINA@client.example", "Month-End-Close-77")[1].status_code == 200


def test_local_user_can_run_and_approve(admin, base_app, operator):
    _create(admin, "omar@client.example", roles=("operator",), password="Approver-Pass-42", must_change=False)
    c, r = _login(base_app, "omar@client.example", "Approver-Pass-42")
    assert r.json()["roles"] == ["operator"]
    for ep in admin.get("/api/endpoints").json():
        admin.post(f"/api/endpoints/{ep['id']}/refresh")
    wf = next(w for w in operator.get("/api/workflows").json() if w["name"] == "Month-end actuals load")
    run = operator.post(f"/api/workflows/{wf['id']}/runs", json={"inputs": {"period": "Jan-2027"}}).json()
    done = c.post(f"/api/runs/{run['id']}/steps/review/decision", json={"approve": True}).json()
    assert done["status"] == "succeeded"
    assert next(s for s in done["steps"] if s["step_id"] == "review")["decided_by"] == "omar@client.example"


def test_wrong_password_lockout_and_admin_unlock(admin, base_app):
    u = _create(admin, "lock@client.example", password="Blue-Harbor-Five-1", must_change=False)
    for _ in range(5):
        assert _login(base_app, "lock@client.example", "nope")[1].status_code == 401
    # locked now, even with the right password
    assert _login(base_app, "lock@client.example", "Blue-Harbor-Five-1")[1].status_code == 423
    listed = next(x for x in admin.get("/api/access/users").json() if x["id"] == u["id"])
    assert listed["locked"] is True
    reset = admin.post(f"/api/access/users/{u['id']}/reset-password", json={"must_change_password": False}).json()
    assert reset["locked"] is False
    assert _login(base_app, "lock@client.example", reset["temporary_password"])[1].status_code == 200
    events = admin.get("/api/audit?action=auth.login&outcome=denied").json()
    assert any(e["actor"] == "lock@client.example" for e in events)


def test_unknown_user_and_disabled_user_get_same_error(admin, base_app):
    u = _create(admin, "gone@client.example", password="Disabled-User-9", must_change=False)
    admin.patch(f"/api/access/users/{u['id']}", json={"disabled": True})
    r1 = _login(base_app, "gone@client.example", "Disabled-User-9")[1]
    r2 = _login(base_app, "nobody@client.example", "Whatever-Pass-1")[1]
    assert r1.status_code == r2.status_code == 401 and r1.json() == r2.json()


def test_direct_roles_for_any_user_and_guards(admin, base_app):
    from conftest import login

    sso = login(base_app, "sam", ["sy-viewers"])  # an SSO-style user with a group role
    me = sso.get("/api/auth/me").json()
    ids = _roles(admin)
    r = admin.put(f"/api/access/users/{me['id']}/roles", json={"role_ids": [ids["auditor"]]}).json()
    assert set(r["roles"]) == {"viewer", "auditor"} and r["group_roles"] == ["viewer"]
    assert set(sso.get("/api/auth/me").json()["roles"]) == {"viewer", "auditor"}
    # can't edit own roles, can't delete SSO users, can't reset an SSO user's password
    my_id = admin.get("/api/auth/me").json()["id"]
    assert admin.put(f"/api/access/users/{my_id}/roles", json={"role_ids": []}).status_code == 400
    assert admin.delete(f"/api/access/users/{me['id']}").status_code == 400
    assert admin.post(f"/api/access/users/{me['id']}/reset-password", json={}).status_code == 400


def test_create_validation_and_delete(admin, base_app, operator):
    assert admin.post("/api/access/users", json={"email": "not-an-email"}).status_code == 422
    assert admin.post("/api/access/users", json={"email": "w@client.example", "password": "short"}).status_code == 422
    u = _create(admin, "temp@client.example")
    assert admin.post("/api/access/users", json={"email": "temp@client.example"}).status_code == 409
    assert operator.post("/api/access/users", json={"email": "x@client.example"}).status_code == 403
    assert admin.delete(f"/api/access/users/{u['id']}").status_code == 200
    assert _login(base_app, "temp@client.example", u["temporary_password"])[1].status_code == 401


def test_sso_user_cannot_use_change_password(operator):
    r = operator.post("/api/auth/change-password", json={"current_password": "x", "new_password": "Y-long-enough-1"})
    assert r.status_code == 400


def test_upgrade_adds_columns_to_a_v010_database():
    """A database created by v0.1.0 (no local-account columns) is upgraded in place on startup."""
    from app import db as dbmod

    path = tempfile.mktemp(suffix=".db")
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE users (id INTEGER PRIMARY KEY, subject VARCHAR(255) UNIQUE, email VARCHAR(320),
                   name VARCHAR(255), groups JSON, disabled BOOLEAN, created_at DATETIME, last_login_at DATETIME)""")
    con.execute("INSERT INTO users (subject, email, name, groups, disabled) "
                "VALUES ('oidc:x', 'old@x.com', 'Old', '[]', 0)")
    con.commit()
    con.close()

    saved = (dbmod._engine, dbmod._SessionLocal)
    try:
        dbmod.init_engine(f"sqlite:///{path}")
        added = dbmod.create_all()
        assert "users.password_hash" in added and "users.auth_source" in added
        assert dbmod.create_all() == []  # idempotent
        from app.models import User

        with dbmod.session_scope() as s:
            u = s.query(User).one()
            assert u.email == "old@x.com" and (u.auth_source or "sso") == "sso" and not u.must_change_password
    finally:
        dbmod._engine, dbmod._SessionLocal = saved


def test_changing_roles_keeps_existing_ones(admin):
    """Regression: adding a role while keeping an existing one must not violate the unique constraint."""
    ids = _roles(admin)
    u = _create(admin, "keep@client.example", roles=("operator",))
    r = admin.put(f"/api/access/users/{u['id']}/roles", json={"role_ids": [ids["operator"], ids["auditor"]]})
    assert r.status_code == 200, r.text
    assert set(r.json()["roles"]) == {"operator", "auditor"}
    r = admin.put(f"/api/access/users/{u['id']}/roles", json={"role_ids": [ids["auditor"]]})
    assert r.json()["roles"] == ["auditor"]
    r = admin.put(f"/api/access/users/{u['id']}/roles", json={"role_ids": [ids["auditor"], ids["auditor"]]})
    assert r.json()["roles"] == ["auditor"]
