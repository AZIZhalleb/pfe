from sqlalchemy import select
from fastapi.testclient import TestClient

from app.main import app
from app.models import Feedback, WorkflowLog
from app.schemas import WorkflowDispatchActionResult


def _stub_categorize(_: str):
    return "commercial", "basse", "neutre", "keywords"


def _current_user_id(client) -> int:
    return client.get("/auth/me").json()["id"]


def test_create_feedback_persists_a_workflow_log(client, db_session, monkeypatch):
    monkeypatch.setattr("app.services.ingest.categorize_text_detail", _stub_categorize)

    response = client.post(
        "/feedbacks",
        json={
            "source": "formulaire",
            "raw_text": "Je veux commander une box",
            "external_ref": "test:feedback:1",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["category"] == "commercial"
    assert payload["owner_user_id"] == _current_user_id(client)
    assert [log["action_type"] for log in payload["workflow_logs"]] == ["none"]
    assert db_session.scalar(select(Feedback).where(Feedback.external_ref == "test:feedback:1"))
    assert len(db_session.scalars(select(WorkflowLog)).all()) == 1


def test_duplicate_external_reference_does_not_create_another_feedback(
    client, db_session, monkeypatch
):
    monkeypatch.setattr("app.services.ingest.categorize_text_detail", _stub_categorize)
    body = {
        "source": "facebook",
        "raw_text": "Je veux commander",
        "external_ref": "fb:test:dedupe",
    }

    assert client.post("/feedbacks", json=body).status_code == 201
    assert client.post("/feedbacks", json=body).status_code == 201

    rows = db_session.scalars(
        select(Feedback).where(Feedback.external_ref == "fb:test:dedupe")
    ).all()
    assert len(rows) == 1


def test_bulk_delete_removes_feedback_and_its_logs(client, db_session, monkeypatch):
    monkeypatch.setattr("app.services.ingest.categorize_text_detail", _stub_categorize)
    created = client.post(
        "/feedbacks",
        json={"source": "formulaire", "raw_text": "commande", "external_ref": "test:delete"},
    ).json()

    response = client.post("/feedbacks/bulk-delete", json={"ids": [created["id"], 99999]})

    assert response.status_code == 200
    assert response.json() == {"deleted": 1, "not_found": [99999]}
    assert db_session.get(Feedback, created["id"]) is None
    assert db_session.scalars(
        select(WorkflowLog).where(WorkflowLog.feedback_id == created["id"])
    ).all() == []


def test_feedback_list_detail_and_stats_are_calculated(client, db_session):
    owner_id = _current_user_id(client)
    first = Feedback(
        source="email",
        raw_text="Paiement refusé",
        category="paiement",
        urgency="haute",
        sentiment="négatif",
        owner_user_id=owner_id,
    )
    second = Feedback(
        source="formulaire",
        raw_text="Merci",
        category="autre",
        urgency="basse",
        sentiment="positif",
        owner_user_id=owner_id,
    )
    db_session.add_all([first, second])
    db_session.commit()

    listed = client.get("/feedbacks")
    detail = client.get(f"/feedbacks/{first.id}")
    stats = client.get("/feedbacks/stats/summary")

    assert listed.status_code == 200
    assert len(listed.json()) == 2
    assert detail.json()["id"] == first.id
    assert detail.json()["workflow_logs"] == []
    assert stats.json()["total"] == 2
    assert stats.json()["high_urgency"] == 1
    assert stats.json()["negative_sentiment"] == 1


def test_missing_feedback_returns_404(client):
    assert client.get("/feedbacks/99999").status_code == 404
    assert client.delete("/feedbacks/99999").status_code == 404


def test_dispatch_rejects_action_not_planned_for_feedback(client, db_session):
    feedback = Feedback(
        source="test",
        raw_text="Question",
        category="commercial",
        urgency="basse",
        sentiment="neutre",
        owner_user_id=_current_user_id(client),
    )
    db_session.add(feedback)
    db_session.commit()

    response = client.post(
        f"/feedbacks/{feedback.id}/dispatch-action",
        json={"action_type": "email"},
    )

    assert response.status_code == 400


def test_dispatch_persists_mocked_action_log(client, db_session, monkeypatch):
    feedback = Feedback(
        source="test",
        raw_text="Paiement refusé",
        category="paiement",
        urgency="basse",
        sentiment="négatif",
        customer_email="client@example.com",
        owner_user_id=_current_user_id(client),
    )
    db_session.add(feedback)
    db_session.commit()
    monkeypatch.setattr(
        "app.routers.feedbacks.run_dispatch_actions_on_feedback",
        lambda *_: [
            WorkflowDispatchActionResult(
                action_type="email", status="simulated", detail="email simulé"
            )
        ],
    )

    response = client.post(
        f"/feedbacks/{feedback.id}/dispatch-action",
        json={"action_type": "email"},
    )

    assert response.status_code == 200
    assert response.json()["sent_actions"][0]["status"] == "simulated"
    assert db_session.scalars(
        select(WorkflowLog).where(WorkflowLog.feedback_id == feedback.id)
    ).one().detail == "[simulated] email simulé"


def test_feedback_list_honors_limit_and_skip(client, db_session):
    owner_id = _current_user_id(client)
    db_session.add_all(
        [
            Feedback(source="test", raw_text=f"Message {index}", owner_user_id=owner_id)
            for index in range(3)
        ]
    )
    db_session.commit()

    first_page = client.get("/feedbacks", params={"limit": 2, "skip": 0})
    second_page = client.get("/feedbacks", params={"limit": 2, "skip": 2})

    assert len(first_page.json()) == 2
    assert len(second_page.json()) == 1


def test_feedback_history_is_isolated_per_user(client, db_session, monkeypatch):
    """Compte A ne voit pas les scrapes / feedbacks du compte B."""
    monkeypatch.setattr("app.services.ingest.categorize_text_detail", _stub_categorize)

    created_a = client.post(
        "/feedbacks",
        json={
            "source": "facebook_selenium",
            "raw_text": "Commentaire du compte A",
            "external_ref": "fb:shared:same-ref",
        },
    )
    assert created_a.status_code == 201
    id_a = created_a.json()["id"]

    with TestClient(app) as client_b:
        register = client_b.post(
            "/auth/register",
            json={
                "email": "autre@example.com",
                "password": "secret12",
                "full_name": "Autre Operateur",
                "matricule": "OR-TEST-002",
            },
        )
        assert register.status_code == 201, register.text
        login = client_b.post(
            "/auth/login",
            json={"email": "autre@example.com", "password": "secret12"},
        )
        assert login.status_code == 200, login.text
        client_b.headers.update({"Authorization": f"Bearer {login.json()['access_token']}"})

        created_b = client_b.post(
            "/feedbacks",
            json={
                "source": "facebook_selenium",
                "raw_text": "Commentaire du compte B",
                "external_ref": "fb:shared:same-ref",
            },
        )
        assert created_b.status_code == 201
        id_b = created_b.json()["id"]

        listed_b = client_b.get("/feedbacks")
        assert listed_b.status_code == 200
        ids_b = {row["id"] for row in listed_b.json()}
        assert id_b in ids_b
        assert id_a not in ids_b
        assert client_b.get(f"/feedbacks/{id_a}").status_code == 404
        assert client_b.get("/feedbacks/stats/summary").json()["total"] == 1

    listed_a = client.get("/feedbacks")
    ids_a = {row["id"] for row in listed_a.json()}
    assert id_a in ids_a
    assert id_b not in ids_a
    assert client.get(f"/feedbacks/{id_b}").status_code == 404
    assert client.get("/feedbacks/stats/summary").json()["total"] == 1

    both = db_session.scalars(
        select(Feedback).where(Feedback.external_ref == "fb:shared:same-ref")
    ).all()
    assert len(both) == 2
    assert len({row.owner_user_id for row in both}) == 2
