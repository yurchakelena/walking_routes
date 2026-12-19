import os
import sqlite3
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

DB_PATH = os.getenv("DB_PATH", "routes.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS routes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            city TEXT NOT NULL,
            max_duration_min INTEGER NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS stops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            route_id INTEGER NOT NULL,
            step_order INTEGER NOT NULL,
            title TEXT NOT NULL,
            note TEXT DEFAULT '',
            stay_duration_min INTEGER NOT NULL,
            walk_to_next_min INTEGER DEFAULT 0,
            distance_to_next_km REAL DEFAULT 0.0,
            is_visited INTEGER DEFAULT 0,
            FOREIGN KEY (route_id) REFERENCES routes (id) ON DELETE CASCADE
        )
    """)

    # Добавляем демонстрационный маршрут, если база пустая
    count = cursor.execute("SELECT COUNT(*) FROM routes").fetchone()[0]
    if count == 0:
        cursor.execute(
            "INSERT INTO routes (title, city, max_duration_min) VALUES (?, ?, ?)",
            ("Вечерний центр Москвы", "Москва", 120),
        )
        route_id = cursor.lastrowid
        demo_stops = [
            (route_id, 1, "Чистые пруды", "Взять кофе и пройтись вдоль пруда", 25, 15, 1.2, 1),
            (route_id, 2, "Морозовский сад", "Тихий дворик со смотровой площадкой", 20, 15, 1.1, 0),
            (route_id, 3, "Парк Зарядье", "Парящий мост на закате", 40, 0, 0.0, 0),
        ]
        cursor.executemany(
            """
            INSERT INTO stops (
                route_id, step_order, title, note, stay_duration_min,
                walk_to_next_min, distance_to_next_km, is_visited
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            demo_stops,
        )
    conn.commit()
    conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Walking Routes API",
    description="API для создания и отслеживания прогулочных маршрутов с остановками",
    version="1.0.0",
    lifespan=lifespan,
)

# Разрешаем запросы с любого фронтенда (нужно для 4-й лабораторной работы)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RouteCreate(BaseModel):
    title: str = Field(..., min_length=1, examples=["Утренняя прогулка по парку"])
    city: str = Field(..., min_length=1, examples=["Москва"])
    max_duration_min: int = Field(..., gt=0, examples=[90])


class StopCreate(BaseModel):
    title: str = Field(..., min_length=1, examples=["Лодочная станция"])
    note: str = Field(default="", examples=["Сделать фото у воды"])
    stay_duration_min: int = Field(..., ge=0, examples=[20])
    walk_to_next_min: int = Field(default=0, ge=0, examples=[10])
    distance_to_next_km: float = Field(default=0.0, ge=0.0, examples=[0.8])


class StopOut(BaseModel):
    id: int
    route_id: int
    step_order: int
    title: str
    note: str
    stay_duration_min: int
    walk_to_next_min: int
    distance_to_next_km: float
    is_visited: bool


class RouteOut(BaseModel):
    id: int
    title: str
    city: str
    max_duration_min: int
    total_duration_min: int
    total_distance_km: float
    is_over_limit: bool
    progress_percent: int
    stops: List[StopOut]


def build_route_response(conn: sqlite3.Connection, route_row: sqlite3.Row) -> RouteOut:
    stops_rows = conn.execute(
        "SELECT * FROM stops WHERE route_id = ? ORDER BY step_order ASC",
        (route_row["id"],),
    ).fetchall()

    stops = [
        StopOut(
            id=s["id"],
            route_id=s["route_id"],
            step_order=s["step_order"],
            title=s["title"],
            note=s["note"],
            stay_duration_min=s["stay_duration_min"],
            walk_to_next_min=s["walk_to_next_min"],
            distance_to_next_km=s["distance_to_next_km"],
            is_visited=bool(s["is_visited"]),
        )
        for s in stops_rows
    ]

    total_duration = sum(s.stay_duration_min + s.walk_to_next_min for s in stops)
    total_distance = round(sum(s.distance_to_next_km for s in stops), 2)
    is_over_limit = total_duration > route_row["max_duration_min"]

    if stops:
        visited_count = sum(1 for s in stops if s.is_visited)
        progress_percent = round((visited_count / len(stops)) * 100)
    else:
        progress_percent = 0

    return RouteOut(
        id=route_row["id"],
        title=route_row["title"],
        city=route_row["city"],
        max_duration_min=route_row["max_duration_min"],
        total_duration_min=total_duration,
        total_distance_km=total_distance,
        is_over_limit=is_over_limit,
        progress_percent=progress_percent,
        stops=stops,
    )

@app.get("/", include_in_schema=False)
def serve_docs():
    return FileResponse("index.html")

@app.get("/openapi.json", include_in_schema=False)
def serve_openapi():
    return FileResponse("openapi.json")

@app.get("/swagger-ui.css", include_in_schema=False)
def serve_css():
    return FileResponse("swagger-ui.css")

@app.get("/swagger-ui-bundle.js", include_in_schema=False)
def serve_js():
    return FileResponse("swagger-ui-bundle.js")


@app.get("/routes", response_model=List[RouteOut], summary="Получить список маршрутов")
def get_routes(city: Optional[str] = None, max_time: Optional[int] = None):
    conn = get_db()
    routes_rows = conn.execute("SELECT * FROM routes ORDER BY id DESC").fetchall()
    result = []
    for row in routes_rows:
        route_data = build_route_response(conn, row)
        if city and city.lower() not in route_data.city.lower():
            continue
        if max_time is not None and route_data.total_duration_min > max_time:
            continue
        result.append(route_data)
    conn.close()
    return result


@app.post("/routes", response_model=RouteOut, status_code=201, summary="Создать новый маршрут")
def create_route(payload: RouteCreate):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO routes (title, city, max_duration_min) VALUES (?, ?, ?)",
        (payload.title, payload.city, payload.max_duration_min),
    )
    route_id = cursor.lastrowid
    conn.commit()
    route_row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
    response = build_route_response(conn, route_row)
    conn.close()
    return response


@app.get("/routes/{route_id}", response_model=RouteOut, summary="Получить маршрут по ID")
def get_route(route_id: int):
    conn = get_db()
    route_row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
    if not route_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Маршрут не найден")
    response = build_route_response(conn, route_row)
    conn.close()
    return response


@app.delete("/routes/{route_id}", status_code=204, summary="Удалить маршрут")
def delete_route(route_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM routes WHERE id = ?", (route_id,))
    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Маршрут не найден")
    conn.commit()
    conn.close()


@app.post("/routes/{route_id}/stops", response_model=RouteOut, status_code=201, summary="Добавить остановку в маршрут")
def add_stop(route_id: int, payload: StopCreate):
    conn = get_db()
    route_row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
    if not route_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Маршрут не найден")

    max_order = conn.execute(
        "SELECT COALESCE(MAX(step_order), 0) FROM stops WHERE route_id = ?",
        (route_id,),
    ).fetchone()[0]

    conn.execute(
        """
        INSERT INTO stops (
            route_id, step_order, title, note, stay_duration_min,
            walk_to_next_min, distance_to_next_km, is_visited
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            route_id,
            max_order + 1,
            payload.title,
            payload.note,
            payload.stay_duration_min,
            payload.walk_to_next_min,
            payload.distance_to_next_km,
        ),
    )
    conn.commit()
    response = build_route_response(conn, route_row)
    conn.close()
    return response


@app.patch("/stops/{stop_id}/toggle", response_model=RouteOut, summary="Отметить остановку пройденной/непройденной")
def toggle_stop(stop_id: int):
    conn = get_db()
    stop_row = conn.execute("SELECT * FROM stops WHERE id = ?", (stop_id,)).fetchone()
    if not stop_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Остановка не найдена")

    new_status = 0 if stop_row["is_visited"] else 1
    conn.execute("UPDATE stops SET is_visited = ? WHERE id = ?", (new_status, stop_id))
    conn.commit()

    route_row = conn.execute("SELECT * FROM routes WHERE id = ?", (stop_row["route_id"],)).fetchone()
    response = build_route_response(conn, route_row)
    conn.close()
    return response


@app.delete("/stops/{stop_id}", response_model=RouteOut, summary="Удалить остановку и пересчитать порядок")
def delete_stop(stop_id: int):
    conn = get_db()
    stop_row = conn.execute("SELECT * FROM stops WHERE id = ?", (stop_id,)).fetchone()
    if not stop_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Остановка не найдена")

    route_id = stop_row["route_id"]
    conn.execute("DELETE FROM stops WHERE id = ?", (stop_id,))

    # Пересчитываем порядковые номера оставшихся остановок
    remaining_stops = conn.execute(
        "SELECT id FROM stops WHERE route_id = ? ORDER BY step_order ASC",
        (route_id,),
    ).fetchall()
    for idx, s in enumerate(remaining_stops, start=1):
        conn.execute("UPDATE stops SET step_order = ? WHERE id = ?", (idx, s["id"]))

    conn.commit()
    route_row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
    response = build_route_response(conn, route_row)
    conn.close()
    return response
