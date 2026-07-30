def test_register_login_and_me(anon_client):
    created = anon_client.post(
        "/auth/register",
        json={
            "email": "sara@example.com",
            "password": "orange12",
            "full_name": "Sara Operateur",
            "matricule": "OR-8899",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["email"] == "sara@example.com"
    assert body["matricule"] == "OR-8899"
    assert body["role"] == "operateur"
    assert "password_hash" not in body

    login = anon_client.post(
        "/auth/login",
        json={"email": "sara@example.com", "password": "orange12"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    assert token

    me = anon_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["full_name"] == "Sara Operateur"


def test_duplicate_email_or_matricule_rejected(anon_client):
    payload = {
        "email": "dup@example.com",
        "password": "orange12",
        "full_name": "Dup One",
        "matricule": "OR-DUP-1",
    }
    assert anon_client.post("/auth/register", json=payload).status_code == 201
    assert anon_client.post("/auth/register", json=payload).status_code == 409
    other = {**payload, "email": "other@example.com"}
    assert anon_client.post("/auth/register", json=other).status_code == 409


def test_protected_route_requires_auth(anon_client):
    res = anon_client.get("/feedbacks")
    assert res.status_code == 401


def test_authenticated_client_can_list_feedbacks(client):
    res = client.get("/feedbacks")
    assert res.status_code == 200
    assert isinstance(res.json(), list)


def test_forgot_password_with_matricule(anon_client):
    assert (
        anon_client.post(
            "/auth/register",
            json={
                "email": "reset@example.com",
                "password": "oldpass1",
                "full_name": "Reset User",
                "matricule": "OR-RESET",
            },
        ).status_code
        == 201
    )
    bad = anon_client.post(
        "/auth/forgot-password",
        json={"email": "reset@example.com", "matricule": "WRONG", "new_password": "newpass1"},
    )
    assert bad.status_code == 400
    ok = anon_client.post(
        "/auth/forgot-password",
        json={"email": "reset@example.com", "matricule": "OR-RESET", "new_password": "newpass1"},
    )
    assert ok.status_code == 200
    login = anon_client.post(
        "/auth/login",
        json={"email": "reset@example.com", "password": "newpass1"},
    )
    assert login.status_code == 200
