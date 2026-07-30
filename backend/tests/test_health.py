def test_health_endpoints_use_the_isolated_postgres_database(client):
    assert client.get("/health").status_code == 200
    assert client.get("/health/db").json() == {"database": "ok"}


def test_metrics_endpoint_exposes_prometheus_format(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    body = response.text
    assert "http_requests_total" in body or "http_request_duration_seconds" in body
