import os
import pytest
from fastapi.testclient import TestClient

os.environ["DB_PATH"] = "test_routes.db"

from main import app, init_db  # noqa: E402


@pytest.fixture(autouse=True)
def setup_and_teardown():
    if os.path.exists("test_routes.db"):
        os.remove("test_routes.db")
    init_db()
    yield
    if os.path.exists("test_routes.db"):
        os.remove("test_routes.db")


client = TestClient(app)


def test_create_and_get_route():
    res = client.post(
        "/routes",
        json={"title": "Прогулка по набережной", "city": "Санкт-Петербург", "max_duration_min": 60},
    )
    assert res.status_code == 201
    data = res.json()
    assert data["title"] == "Прогулка по набережной"
    assert data["total_duration_min"] == 0
    assert data["is_over_limit"] is False


def test_add_stops_and_calculate_totals():
    route = client.post(
        "/routes",
        json={"title": "Кофейный тур", "city": "Казань", "max_duration_min": 50},
    ).json()
    route_id = route["id"]

    client.post(
        f"/routes/{route_id}/stops",
        json={
            "title": "Кофейня 1",
            "stay_duration_min": 20,
            "walk_to_next_min": 10,
            "distance_to_next_km": 0.7,
        },
    )
    res = client.post(
        f"/routes/{route_id}/stops",
        json={
            "title": "Кофейня 2",
            "stay_duration_min": 25,
            "walk_to_next_min": 0,
            "distance_to_next_km": 0.0,
        },
    )
    data = res.json()
    # 20 + 10 + 25 = 55 минут (превышает лимит 50)
    assert data["total_duration_min"] == 55
    assert data["total_distance_km"] == 0.7
    assert data["is_over_limit"] is True


def test_toggle_stop_progress():
    route = client.post(
        "/routes",
        json={"title": "Парк", "city": "Москва", "max_duration_min": 100},
    ).json()
    route_id = route["id"]

    client.post(f"/routes/{route_id}/stops", json={"title": "Точка А", "stay_duration_min": 15})
    updated = client.post(
        f"/routes/{route_id}/stops", json={"title": "Точка Б", "stay_duration_min": 15}
    ).json()

    first_stop_id = updated["stops"][0]["id"]
    toggled = client.patch(f"/stops/{first_stop_id}/toggle").json()
    assert toggled["progress_percent"] == 50


def test_delete_stop_reorders_steps():
    route = client.post(
        "/routes",
        json={"title": "Тест порядка", "city": "Москва", "max_duration_min": 100},
    ).json()
    route_id = route["id"]

    client.post(f"/routes/{route_id}/stops", json={"title": "Шаг 1", "stay_duration_min": 10})
    client.post(f"/routes/{route_id}/stops", json={"title": "Шаг 2", "stay_duration_min": 10})
    updated = client.post(
        f"/routes/{route_id}/stops", json={"title": "Шаг 3", "stay_duration_min": 10}
    ).json()

    second_stop_id = updated["stops"][1]["id"]
    after_delete = client.delete(f"/stops/{second_stop_id}").json()

    assert len(after_delete["stops"]) == 2
    assert after_delete["stops"][0]["step_order"] == 1
    assert after_delete["stops"][1]["step_order"] == 2
    assert after_delete["stops"][1]["title"] == "Шаг 3"


def test_route_not_found():
    res = client.get("/routes/99999")
    assert res.status_code == 404
