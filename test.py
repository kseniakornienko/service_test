import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import main


client = TestClient(main.app)


def test_render_requires_database_url(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        main.database_url()


def test_documentation_at_root():
    response = client.get("/")
    assert response.status_code == 200
    assert "swagger-ui" in response.text


@pytest.fixture(autouse=True)
def empty_store(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'service.db'}")
    main.metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    yield
    engine.dispose()


def create_bike(rate=250):
    response = client.post("/api/bikes", json={"name": "Городской", "hourly_rate_rub": rate})
    assert response.status_code == 201
    return response.json()


def create_rental(bike_id=1, hours=3, discount_percent=10):
    response = client.post(
        "/api/rentals",
        json={"bike_id": bike_id, "hours": hours, "discount_percent": discount_percent},
    )
    assert response.status_code == 201
    return response.json()


def test_get_bikes():
    assert client.get("/api/bikes").json() == []
    bike = create_bike()
    assert client.get("/api/bikes").json() == [bike]


def test_add_bike():
    assert create_bike() == {"id": 1, "name": "Городской", "hourly_rate_rub": 250}
    assert create_bike()["id"] == 2


def test_get_bike():
    create_bike()
    assert client.get("/api/bikes/1").json()["name"] == "Городской"
    assert client.get("/api/bikes/999").status_code == 404


def test_update_bike():
    create_bike()
    response = client.put("/api/bikes/1", json={"name": "Горный", "hourly_rate_rub": 300})
    assert response.status_code == 200
    assert response.json() == {"id": 1, "name": "Горный", "hourly_rate_rub": 300}
    assert client.put("/api/bikes/999", json={"name": "Горный", "hourly_rate_rub": 300}).status_code == 404


def test_delete_bike():
    create_bike()
    assert client.delete("/api/bikes/1").status_code == 204
    assert client.get("/api/bikes/1").status_code == 404
    assert client.delete("/api/bikes/1").status_code == 404


def test_get_rentals():
    assert client.get("/api/rentals").json() == []
    create_bike()
    rental = create_rental()
    assert client.get("/api/rentals").json() == [rental]


def test_add_rental_calculates_price():
    create_bike()
    rental = create_rental()
    assert rental == {
        "id": 1, "bike_id": 1, "hours": 3, "discount_percent": 10,
        "hourly_rate_rub": 250, "base_cost_rub": 750,
        "discount_rub": 75, "total_cost_rub": 675,
    }
    assert create_rental()["id"] == 2


def test_rental_preserves_kopecks_in_response():
    create_bike(rate=105)
    rental = create_rental(hours=1, discount_percent=5)
    assert rental["base_cost_rub"] == 105
    assert rental["discount_rub"] == 5.25
    assert rental["total_cost_rub"] == 99.75


def test_get_rental():
    create_bike()
    rental = create_rental()
    assert client.get("/api/rentals/1").json() == rental
    assert client.get("/api/rentals/999").status_code == 404


def test_update_rental_recalculates_price():
    create_bike()
    create_rental()
    response = client.put("/api/rentals/1", json={"bike_id": 1, "hours": 4, "discount_percent": 20})
    assert response.status_code == 200
    assert response.json()["base_cost_rub"] == 1000
    assert response.json()["discount_rub"] == 200
    assert response.json()["total_cost_rub"] == 800
    assert client.put("/api/rentals/999", json={"bike_id": 1, "hours": 4}).status_code == 404


def test_delete_rental():
    create_bike()
    create_rental()
    assert client.delete("/api/rentals/1").status_code == 204
    assert client.get("/api/rentals/1").status_code == 404
    assert client.delete("/api/rentals/1").status_code == 404


def test_bike_with_rental_cannot_be_deleted():
    create_bike()
    create_rental()
    assert client.delete("/api/bikes/1").status_code == 409
    assert client.delete("/api/rentals/1").status_code == 204
    assert client.delete("/api/bikes/1").status_code == 204


def test_existing_rental_keeps_original_rate():
    create_bike()
    create_rental()
    client.put("/api/bikes/1", json={"name": "Городской", "hourly_rate_rub": 300})
    assert client.get("/api/rentals/1").json()["total_cost_rub"] == 675
    assert client.put("/api/rentals/1", json={"bike_id": 1, "hours": 3, "discount_percent": 10}).json()["total_cost_rub"] == 810


def test_data_survives_database_reconnection(monkeypatch, tmp_path):
    create_bike()
    create_rental()
    main.engine.dispose()
    reopened = create_engine(f"sqlite:///{tmp_path / 'service.db'}")
    monkeypatch.setattr(main, "engine", reopened)
    assert client.get("/api/bikes/1").status_code == 200
    assert client.get("/api/rentals/1").json()["total_cost_rub"] == 675
    reopened.dispose()


@pytest.mark.parametrize(
    ("path", "payload", "status"),
    [
        ("/api/bikes", {"name": "", "hourly_rate_rub": 250}, 422),
        ("/api/bikes", {"name": "Городской", "hourly_rate_rub": 0}, 422),
        ("/api/rentals", {"bike_id": 99, "hours": 2}, 404),
        ("/api/rentals", {"bike_id": 1, "hours": 0}, 422),
        ("/api/rentals", {"bike_id": 1, "hours": 169}, 422),
        ("/api/rentals", {"bike_id": 1, "hours": 2, "discount_percent": 101}, 422),
    ],
)
def test_invalid_input(path, payload, status):
    create_bike()
    assert client.post(path, json=payload).status_code == status


@pytest.mark.parametrize(
    ("rate", "hours", "discount", "expected"),
    [
        (250, 3, 0, {"base_cost_rub": 750, "discount_rub": 0, "total_cost_rub": 750}),
        (250, 3, 10, {"base_cost_rub": 750, "discount_rub": 75, "total_cost_rub": 675}),
        (101, 1, 50, {"base_cost_rub": 101, "discount_rub": 50.5, "total_cost_rub": 50.5}),
        (105, 1, 5, {"base_cost_rub": 105, "discount_rub": 5.25, "total_cost_rub": 99.75}),
        (100, 2, 100, {"base_cost_rub": 200, "discount_rub": 200, "total_cost_rub": 0}),
    ],
)
def test_rental_price(rate, hours, discount, expected):
    assert main.rental_price(rate, hours, discount) == expected


@pytest.mark.parametrize("args", [(0, 1, 0), (100, 0, 0), (100, 1, -1), (100, 1, 101)])
def test_invalid_rental_price(args):
    with pytest.raises(ValueError):
        main.rental_price(*args)
