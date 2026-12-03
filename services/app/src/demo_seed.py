"""Demo seed: wipes the database and loads an industrial-scale dataset.

Run inside the app container:
    docker compose exec app uv run python -m src.demo_seed --yes

Every existing row is removed (including user accounts), the schema is rebuilt
from the Alembic migrations, and then the demo data is loaded. Generation uses
a fixed random seed, so repeated runs produce the same state.
"""
import argparse
import random
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

from src.db import engine
from src.models import Alert, Filament, Order, Product

APP_DIR = Path(__file__).resolve().parents[1]

BRANDS = ["Acme", "Prusa", "Bambu", "Sunlu", "eSun", "Polymaker", "Overture", "Hatchbox", "Elegoo", "Creality"]
TYPES = ["PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "PLA+"]
MODIFIERS = ["", "Matte", "Silk", "Glow", "Carbon Fiber", "Marble", "Dual Color", "Wood", "Metal", "Transparent"]
COLORS = [
    "black", "white", "grey", "silver", "red", "crimson", "orange", "yellow", "gold", "lime",
    "green", "forest green", "teal", "cyan", "blue", "navy", "sky blue", "purple", "violet", "pink",
    "magenta", "brown", "beige", "tan", "bronze", "copper", "maroon", "olive", "mint", "lavender",
    "coral", "peach", "ivory", "charcoal", "slate", "rose", "amber", "indigo", "turquoise", "burgundy",
]
ITEM_NOUNS = [
    "Cable clip", "Drawer pull", "Phone stand", "Planter", "Gear set", "Hook", "Bracket",
    "Spool holder", "Organizer tray", "Hinge", "Knob", "Bottle cap", "Vase", "Keychain", "Bin",
    "Mount", "Tag", "Stencil", "Nozzle cover", "Desk lamp shade",
]
ITEM_STYLES = ["Small", "Large", "Pro", "Mini", "Classic", "Heavy-duty"]
FIRST_NAMES = ["Alex", "Jordan", "Sam", "Taylor", "Morgan", "Casey", "Riley", "Priya", "Liam", "Maya",
               "Noah", "Olivia", "Ethan", "Sofia", "Lucas", "Mia", "Diego", "Aisha", "Ben", "Chloe"]
LAST_NAMES = ["Nguyen", "Patel", "Garcia", "Smith", "Okafor", "Kim", "Rossi", "Brown", "Lopez", "Muller",
              "Haddad", "Johnson", "Tanaka", "Silva", "Walker", "Novak", "Dubois", "Khan", "Murphy", "Ito"]

BATCH = 5000


def wipe_database() -> None:
    """Drop every table and migration record, then rebuild the schema from scratch."""
    with engine.begin() as conn:
        conn.execute(text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        ))
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))

    cfg = Config(str(APP_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(APP_DIR / "migrations"))
    command.upgrade(cfg, "head")


def _chunks(rows: list, size: int = BATCH):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def seed_filaments(rng: random.Random, count: int, now: datetime) -> list[int]:
    combos = [(t, m, c) for t in TYPES for m in MODIFIERS for c in COLORS]
    if count > len(combos):
        raise ValueError(f"At most {len(combos)} filaments can be generated.")
    rows = []
    for type_, modifier, color in rng.sample(combos, count):
        brand = rng.choice(BRANDS)
        threshold = Decimal(rng.choice([0, 100, 150, 200, 250])) if rng.random() > 0.1 else Decimal("0")
        # About a third of filaments start below their threshold, so alerts are plentiful.
        if threshold > 0 and rng.random() < 0.35:
            weight = Decimal(rng.uniform(0, float(threshold) * 0.9)).quantize(Decimal("0.1"))
        else:
            weight = Decimal(rng.uniform(300, 2500)).quantize(Decimal("0.1"))
        rows.append({
            "brand": brand, "type": type_, "modifier": modifier, "color": color,
            "weight_available_g": weight, "low_stock_threshold_g": threshold,
            "created_at": now, "updated_at": now,
        })
    with engine.begin() as conn:
        for chunk in _chunks(rows):
            conn.execute(Filament.__table__.insert(), chunk)
        return [r[0] for r in conn.execute(select(Filament.id).order_by(Filament.id))]


def seed_products(rng: random.Random, count: int, filament_ids: list[int], now: datetime) -> list[tuple[int, Decimal, int]]:
    rows = []
    for i in range(count):
        stock = rng.randint(0, 800)
        threshold = rng.choice([0, 5, 10, 20, 50]) if rng.random() > 0.2 else 0
        rows.append({
            "name": f"{rng.choice(ITEM_STYLES)} {rng.choice(ITEM_NOUNS)} {i + 1:04d}",
            "default_filament_id": rng.choice(filament_ids),
            "weight_per_unit_g": Decimal(rng.uniform(2, 400)).quantize(Decimal("0.1")),
            "stock_quantity": stock,
            "low_stock_threshold": threshold,
            "created_at": now, "updated_at": now,
        })
    with engine.begin() as conn:
        for chunk in _chunks(rows):
            conn.execute(Product.__table__.insert(), chunk)
        return [tuple(r) for r in conn.execute(
            select(Product.id, Product.weight_per_unit_g, Product.default_filament_id).order_by(Product.id))]


def seed_alerts(now: datetime) -> int:
    """One active alert for each item currently below its threshold (BR-2, BR-11)."""
    with engine.begin() as conn:
        low_filaments = conn.execute(text(
            "SELECT id FROM filaments WHERE low_stock_threshold_g > 0 "
            "AND weight_available_g < low_stock_threshold_g"
        )).scalars().all()
        low_products = conn.execute(text(
            "SELECT id FROM products WHERE low_stock_threshold > 0 "
            "AND stock_quantity < low_stock_threshold"
        )).scalars().all()
        rows = [{"item_kind": "filament", "item_id": i, "raised_at": now} for i in low_filaments]
        rows += [{"item_kind": "product", "item_id": i, "raised_at": now} for i in low_products]
        for chunk in _chunks(rows):
            conn.execute(Alert.__table__.insert(), chunk)
    return len(rows)


def seed_orders(rng: random.Random, count: int, products: list[tuple[int, Decimal, int]],
                filament_ids: list[int], now: datetime) -> None:
    """Orders use the product's default filament, with a 10% chance of another filament."""
    today = now.date()
    rows = []
    for _ in range(count):
        product_id, weight_per_unit, default_filament_id = rng.choice(products)
        roll = rng.random()
        if roll < 0.6:
            quantity = rng.randint(1, 50)
        elif roll < 0.85:
            quantity = rng.randint(51, 500)
        else:
            quantity = rng.randint(501, 2000)
        filament_id = rng.choice(filament_ids) if rng.random() < 0.1 else default_filament_id
        if rng.random() < 0.8:
            customer_first, customer_last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        else:
            customer_first, customer_last = "", ""

        if rng.random() < 0.12:
            # Open order: due soon, or already past due (shown as Overdue).
            order_date = now - timedelta(days=rng.randint(0, 30))
            due = today + timedelta(days=rng.randint(-7, 60))
            complete = None
        else:
            complete = now - timedelta(minutes=rng.randint(1, 365 * 24 * 60))
            order_date = complete - timedelta(days=rng.randint(1, 10))
            due = order_date.date() + timedelta(days=rng.randint(3, 30))

        rows.append({
            "customer_first_name": customer_first,
            "customer_last_name": customer_last,
            "product_id": product_id,
            "filament_id": filament_id,
            "quantity": quantity,
            "filament_required_g": (Decimal(quantity) * weight_per_unit).quantize(Decimal("0.1")),
            "order_date": order_date,
            "due_date": due,
            "complete_date": complete,
        })

    with engine.begin() as conn:
        for chunk in _chunks(rows):
            conn.execute(Order.__table__.insert(), chunk)


def main() -> None:
    parser = argparse.ArgumentParser(description="Wipe the FOMS database and load industrial-scale demo data.")
    parser.add_argument("--yes", action="store_true", help="Confirm that every existing row may be deleted.")
    parser.add_argument("--filaments", type=int, default=1500)
    parser.add_argument("--products", type=int, default=300)
    parser.add_argument("--orders", type=int, default=15000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    if not args.yes:
        raise SystemExit("This deletes every row in the database. Re-run with --yes to continue.")

    started = time.monotonic()
    now = datetime.now(timezone.utc)
    rng = random.Random(args.seed)

    print("Wiping database and rebuilding schema...")
    wipe_database()

    print(f"Loading {args.filaments} filaments...")
    filament_ids = seed_filaments(rng, args.filaments, now)
    print(f"Loading {args.products} products...")
    products = seed_products(rng, args.products, filament_ids, now)
    print(f"Loading {args.orders} orders...")
    seed_orders(rng, args.orders, products, filament_ids, now)
    print("Raising alerts for items below threshold...")
    alerts = seed_alerts(now)

    print(
        f"Done in {time.monotonic() - started:.1f}s: "
        f"{len(filament_ids)} filaments, {len(products)} products, {args.orders} orders, {alerts} active alerts. "
        "No user accounts exist; create the first one on the setup page."
    )


if __name__ == "__main__":
    main()
