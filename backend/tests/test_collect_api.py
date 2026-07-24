from datetime import datetime, timezone

from app.models import FacebookWatchAlert, Feedback, WorkflowLog


def _stub_categorize(_: str):
    return "commercial", "basse", "neutre", "keywords"


def test_csv_import_is_idempotent_for_the_same_file(client, monkeypatch):
    monkeypatch.setattr("app.services.ingest.categorize_text_detail", _stub_categorize)
    csv_content = "texte,source\nJe veux commander,csv_test\nProblème de livraison,csv_test\n"
    upload = {"file": ("feedback.csv", csv_content.encode("utf-8"), "text/csv")}

    first = client.post("/collect/csv", files=upload)
    second = client.post("/collect/csv", files=upload)

    assert first.status_code == 200
    assert first.json() == {"rows_total": 2, "imported": 2, "skipped": 0, "errors": []}
    assert second.status_code == 200
    assert second.json() == {"rows_total": 2, "imported": 0, "skipped": 2, "errors": []}


def test_watch_alerts_can_be_listed_and_deleted(client, db_session):
    alert = FacebookWatchAlert(
        source_url="https://www.facebook.com/orange.tn",
        content_key="test-watch-alert",
        post_url="https://www.facebook.com/orange.tn/posts/test",
        text="Orange test publication",
        author="Test Author",
        matched_keywords="Orange",
        direct_post_url=True,
        first_seen_at=datetime.now(timezone.utc),
        last_seen_at=datetime.now(timezone.utc),
    )
    db_session.add(alert)
    db_session.commit()
    db_session.refresh(alert)

    listed = client.get(
        "/collect/facebook/watch-alerts",
        params={"source_url": "https://www.facebook.com/orange.tn"},
    )
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == alert.id
    assert listed.json()[0]["matched_keywords"] == ["Orange"]

    deleted = client.delete(f"/collect/facebook/watch-alerts/{alert.id}")
    assert deleted.status_code == 204
    assert client.get(
        "/collect/facebook/watch-alerts",
        params={"source_url": "https://www.facebook.com/orange.tn"},
    ).json() == []


def test_csv_rejects_non_utf8_and_rows_without_text_column(client):
    invalid = client.post(
        "/collect/csv",
        files={"file": ("invalid.csv", b"\xff\xfe", "text/csv")},
    )
    no_text = client.post(
        "/collect/csv",
        files={"file": ("columns.csv", b"name,source\nAziz,web\n", "text/csv")},
    )

    assert invalid.status_code == 400
    assert no_text.status_code == 200
    assert no_text.json()["imported"] == 0
    assert no_text.json()["errors"] == ["Ligne 2: colonne texte introuvable."]


def test_bot_preview_and_actions_use_mocked_categorization(client, monkeypatch):
    monkeypatch.setattr(
        "app.routers.collect.categorize_text_detail",
        lambda _: ("produit_technique", "haute", "négatif", "keywords"),
    )

    preview = client.post("/collect/bot/preview", json={"text": "5G ne marche pas"})
    analysis = client.post(
        "/collect/bot/analyze-with-actions", json={"text": "5G ne marche pas"}
    )

    assert preview.json()["categorization_source"] == "keywords"
    action_types = {item["action_type"] for item in analysis.json()["actions"]}
    assert action_types == {"alert_call", "email", "promo", "sms"}


def test_watch_alerts_are_filtered_by_source_url(client, db_session):
    db_session.add_all(
        [
            FacebookWatchAlert(
                source_url="https://www.facebook.com/orange.tn",
                content_key="source-a",
                post_url="https://www.facebook.com/orange.tn/posts/a",
                text="Orange a",
                direct_post_url=True,
            ),
            FacebookWatchAlert(
                source_url="https://www.facebook.com/other",
                content_key="source-b",
                post_url="https://www.facebook.com/other/posts/b",
                text="Orange b",
                direct_post_url=True,
            ),
        ]
    )
    db_session.commit()

    response = client.get(
        "/collect/facebook/watch-alerts",
        params={"source_url": "https://www.facebook.com/orange.tn"},
    )

    assert response.status_code == 200
    assert [item["post_url"] for item in response.json()] == [
        "https://www.facebook.com/orange.tn/posts/a"
    ]


def test_csv_accepts_message_and_origin_columns(client, monkeypatch):
    monkeypatch.setattr("app.services.ingest.categorize_text_detail", _stub_categorize)

    response = client.post(
        "/collect/csv",
        files={
            "file": (
                "alternate-columns.csv",
                "message,origine\nBonjour,formulaire\n",
                "text/csv",
            )
        },
    )

    assert response.status_code == 200
    assert response.json()["imported"] == 1


def test_bot_dispatch_persists_feedback_and_none_action(client, db_session):
    response = client.post(
        "/collect/bot/dispatch-actions",
        json={
            "text": "Je veux commander",
            "category": "commercial",
            "urgency": "basse",
            "sentiment": "neutre",
        },
    )

    assert response.status_code == 200
    assert response.json()["sent_actions"][0]["action_type"] == "none"
    feedback = db_session.query(Feedback).one()
    assert feedback.source == "bot_assistant"
    assert db_session.query(WorkflowLog).one().action_type == "none"


def test_bot_dispatch_rejects_unavailable_selected_action(client):
    response = client.post(
        "/collect/bot/dispatch-actions",
        json={
            "text": "Je veux commander",
            "category": "commercial",
            "urgency": "basse",
            "sentiment": "neutre",
            "selected_action_type": "sms",
        },
    )

    assert response.status_code == 400
