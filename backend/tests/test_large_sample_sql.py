import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.db import connection
from django.db.models import Count, F
from django.db.models.functions import TruncDate

from accounts.models import User
from flights.models import Airline, Airport, Flight
from traffic.models import CrowdForecast, HistoricalRecord

PSQL = shutil.which("psql")
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(PSQL is None, reason="psql is required for sample SQL integration tests"),
]
SCRIPT = Path(__file__).resolve().parents[1] / "database" / "sample_flights.sql"


def execute_sample(username=None):
    database = connection.settings_dict
    child_env = dict(
        os.environ,
        PGHOST=database["HOST"],
        PGPORT=str(database["PORT"]),
        PGDATABASE=database["NAME"],
        PGUSER=database["USER"],
        PGPASSWORD=database["PASSWORD"],
        PGSSLMODE=database["OPTIONS"]["sslmode"],
    )
    command = [PSQL, "-X", "-q", "-w", "-c", "SET TIME ZONE 'UTC'"]
    if username is not None:
        command.extend(["-v", f"creator={username}"])
    command.extend(["-f", str(SCRIPT)])
    return subprocess.run(command, check=False, env=child_env, capture_output=True, text=True, timeout=30)


def test_sql_is_repeatable_and_preserves_other_flights_and_manual_forecasts():
    seed = User.objects.create(username="sql_seed", email="seed@example.com", role="head")
    other = User.objects.create(username="other", email="other@example.com", role="staff")
    origin = Airport.objects.create(code="MNL", name="Manila", city="Manila", country="Philippines")
    destination = Airport.objects.create(code="CEB", name="Cebu", city="Cebu", country="Philippines")
    airline = Airline.objects.create(name="Cebu Pacific", code="5J")
    departure = datetime(2026, 1, 1, tzinfo=UTC)
    flight = Flight.objects.create(created_by=other, airline=airline, flight_number="KEEP", origin=origin,
        destination=destination, departure_time=departure, arrival_time=departure + timedelta(hours=1),
        total_seats=100, available_seats=50)
    manual = CrowdForecast.objects.create(created_by=other, airport=origin, date=departure.date(),
        crowd_level="high", calculated_at=departure, data_source="Staff entry")
    for _ in range(2):
        result = execute_sample(seed.username)
        assert result.returncode == 0, result.stderr
        seeded = Flight.objects.filter(created_by=seed)
        assert seeded.count() == 7300
        assert HistoricalRecord.objects.count() == 3650
        assert Airport.objects.count() == 10 and Airline.objects.count() == 5
        assert not seeded.filter(origin=F("destination")).exists()
        assert not seeded.filter(arrival_time__lte=F("departure_time")).exists()
        assert not seeded.filter(available_seats__gt=F("total_seats")).exists()
        counts = list(seeded.annotate(day=TruncDate("departure_time")).values("day").annotate(total=Count("pk")))
        assert len(counts) == 365 and all(row["total"] == 20 for row in counts)
        assert Flight.objects.get(pk=flight.pk).available_seats == 50
        assert CrowdForecast.objects.get(pk=manual.pk).data_source == "Staff entry"


@pytest.mark.parametrize("creator", ["missing", "traveler", "name'with'quotes"])
def test_sql_invalid_creator_stops_before_importing_anything(creator):
    User.objects.create(username="traveler", email="traveler@example.test", role=User.Role.TRAVELER)
    result = execute_sample(creator)
    assert result.returncode == 3
    assert "Sample flight creator must be an existing Staff or Head user." in result.stderr
    assert Flight.objects.count() == HistoricalRecord.objects.count() == 0


def test_sql_defaults_to_seed_staff():
    seed = User.objects.create(username="seed_staff", email="seed@example.test", role=User.Role.STAFF)
    result = execute_sample()
    assert result.returncode == 0, result.stderr
    assert Flight.objects.filter(created_by=seed).count() == 7300
