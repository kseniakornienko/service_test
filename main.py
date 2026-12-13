import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table, create_engine, delete, insert, select, update


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        if os.getenv("RENDER"):
            raise RuntimeError("DATABASE_URL is required on Render")
        url = "sqlite:///./service.db"
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


engine = create_engine(database_url(), pool_pre_ping=True)
metadata = MetaData()
bikes_table = Table(
    "bikes", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(100), nullable=False),
    Column("hourly_rate_rub", Integer, nullable=False),
)
rentals_table = Table(
    "rentals", metadata,
    Column("id", Integer, primary_key=True),
    Column("bike_id", Integer, ForeignKey("bikes.id"), nullable=False),
    Column("hours", Integer, nullable=False),
    Column("discount_percent", Integer, nullable=False),
    Column("hourly_rate_rub", Integer, nullable=False),
    Column("base_cost_rub", Integer, nullable=False),
    Column("discount_kopecks", Integer, nullable=False),
    Column("total_kopecks", Integer, nullable=False),
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    metadata.create_all(engine)
    yield


app = FastAPI(title="Прокат велосипедов", version="1.0.0", docs_url="/", redoc_url=None, lifespan=lifespan)


class BikeInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    hourly_rate_rub: int = Field(ge=1, le=1_000_000)


class Bike(BikeInput):
    id: int


class RentalInput(BaseModel):
    bike_id: int = Field(ge=1)
    hours: int = Field(ge=1, le=168)
    discount_percent: int = Field(ge=0, le=100, default=0)


class Rental(RentalInput):
    id: int
    hourly_rate_rub: int
    base_cost_rub: int
    discount_rub: float
    total_cost_rub: float


def rental_price(hourly_rate_rub: int, hours: int, discount_percent: int) -> dict[str, int | float]:
    if hourly_rate_rub <= 0 or hours <= 0 or not 0 <= discount_percent <= 100:
        raise ValueError("Invalid rental pricing parameters")
    base_cost_rub = hourly_rate_rub * hours
    discount_kopecks = base_cost_rub * discount_percent
    total_kopecks = base_cost_rub * 100 - discount_kopecks
    return {
        "base_cost_rub": base_cost_rub,
        "discount_rub": discount_kopecks / 100,
        "total_cost_rub": total_kopecks / 100,
    }


def find_bike(conn, bike_id: int):
    bike = conn.execute(select(bikes_table).where(bikes_table.c.id == bike_id)).mappings().one_or_none()
    if bike is None:
        raise HTTPException(status_code=404, detail="Bike not found")
    return bike


def find_rental(conn, rental_id: int):
    rental = conn.execute(select(rentals_table).where(rentals_table.c.id == rental_id)).mappings().one_or_none()
    if rental is None:
        raise HTTPException(status_code=404, detail="Rental not found")
    return rental


def rental_response(row) -> dict:
    result = dict(row)
    result["discount_rub"] = result.pop("discount_kopecks") / 100
    result["total_cost_rub"] = result.pop("total_kopecks") / 100
    return result


def priced_rental(conn, data: RentalInput) -> dict:
    bike = find_bike(conn, data.bike_id)
    price = rental_price(bike["hourly_rate_rub"], data.hours, data.discount_percent)
    base_cost_rub = price["base_cost_rub"]
    discount_kopecks = base_cost_rub * data.discount_percent
    return {
        **data.model_dump(),
        "hourly_rate_rub": bike["hourly_rate_rub"],
        "base_cost_rub": base_cost_rub,
        "discount_kopecks": discount_kopecks,
        "total_kopecks": base_cost_rub * 100 - discount_kopecks,
    }


@app.get("/api/bikes", response_model=list[Bike])
def get_bikes():
    with engine.connect() as conn:
        return conn.execute(select(bikes_table).order_by(bikes_table.c.id)).mappings().all()


@app.post("/api/bikes", response_model=Bike, status_code=201)
def add_bike(data: BikeInput):
    with engine.begin() as conn:
        bike_id = conn.execute(insert(bikes_table).values(**data.model_dump()).returning(bikes_table.c.id)).scalar_one()
        return find_bike(conn, bike_id)


@app.get("/api/bikes/{bike_id}", response_model=Bike)
def get_bike(bike_id: int):
    with engine.connect() as conn:
        return find_bike(conn, bike_id)


@app.put("/api/bikes/{bike_id}", response_model=Bike)
def update_bike(bike_id: int, data: BikeInput):
    with engine.begin() as conn:
        find_bike(conn, bike_id)
        conn.execute(update(bikes_table).where(bikes_table.c.id == bike_id).values(**data.model_dump()))
        return find_bike(conn, bike_id)


@app.delete("/api/bikes/{bike_id}", status_code=204)
def delete_bike(bike_id: int):
    with engine.begin() as conn:
        find_bike(conn, bike_id)
        has_rental = conn.execute(select(rentals_table.c.id).where(rentals_table.c.bike_id == bike_id).limit(1)).first()
        if has_rental:
            raise HTTPException(status_code=409, detail="Bike has rentals")
        conn.execute(delete(bikes_table).where(bikes_table.c.id == bike_id))


@app.get("/api/rentals", response_model=list[Rental])
def get_rentals():
    with engine.connect() as conn:
        rows = conn.execute(select(rentals_table).order_by(rentals_table.c.id)).mappings().all()
        return [rental_response(row) for row in rows]


@app.post("/api/rentals", response_model=Rental, status_code=201)
def add_rental(data: RentalInput):
    with engine.begin() as conn:
        values = priced_rental(conn, data)
        rental_id = conn.execute(insert(rentals_table).values(**values).returning(rentals_table.c.id)).scalar_one()
        return rental_response(find_rental(conn, rental_id))


@app.get("/api/rentals/{rental_id}", response_model=Rental)
def get_rental(rental_id: int):
    with engine.connect() as conn:
        return rental_response(find_rental(conn, rental_id))


@app.put("/api/rentals/{rental_id}", response_model=Rental)
def update_rental(rental_id: int, data: RentalInput):
    with engine.begin() as conn:
        find_rental(conn, rental_id)
        values = priced_rental(conn, data)
        conn.execute(update(rentals_table).where(rentals_table.c.id == rental_id).values(**values))
        return rental_response(find_rental(conn, rental_id))


@app.delete("/api/rentals/{rental_id}", status_code=204)
def delete_rental(rental_id: int):
    with engine.begin() as conn:
        find_rental(conn, rental_id)
        conn.execute(delete(rentals_table).where(rentals_table.c.id == rental_id))
