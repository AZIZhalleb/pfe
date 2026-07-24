def test_health_endpoints_use_the_isolated_postgres_database(client):
    assert client.get("/health").status_code == 200
    assert client.get("/health/db").json() == {"database": "ok"}
