from sqlalchemy import select

from app.models import Feedback, WorkflowLog
from app.schemas import WorkflowDispatchActionResult


def _stub_categorize(_: str):
    return "commercial", "basse", "neutre", "keywords"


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
    first = Feedback(
        source="email",
        raw_text="Paiement refusé",
        category="paiement",
        urgency="haute",
        sentiment="négatif",
    )
    second = Feedback(
        source="formulaire",
        raw_text="Merci",
        category="autre",
        urgency="basse",
        sentiment="positif",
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
    db_session.add_all(
        [
            Feedback(source="test", raw_text=f"Message {index}")
            for index in range(3)
        ]
    )
    db_session.commit()

    first_page = client.get("/feedbacks", params={"limit": 2, "skip": 0})
    second_page = client.get("/feedbacks", params={"limit": 2, "skip": 2})

    assert len(first_page.json()) == 2
    assert len(second_page.json()) == 1
