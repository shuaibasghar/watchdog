"""The image a container runs is stored with it, and only a plain image name is accepted."""

import uuid
from pathlib import Path

import pytest
from app.schemas import ServiceIn
from app.services_store import sync_services
from pydantic import ValidationError

from tests.fakes import FakeDB

TENANT, SITE = uuid.uuid4(), uuid.uuid4()


def service(**extra):
    return ServiceIn(name="web", kind="container", state="running", **extra)


@pytest.mark.parametrize("image", ["nginx", "nginx:1.27", "ghcr.io/acme/web:2.1", "postgres@sha256:" + "a" * 64, None])
def test_a_plain_image_name_is_accepted(image):
    assert service(image=image).image == image


@pytest.mark.parametrize("image", ["", "has space", "-rf", "a" * 130, "x;drop table", "<script>"])
def test_anything_else_is_refused(image):
    with pytest.raises(ValidationError):
        service(image=image)


def test_no_image_is_fine_for_an_older_collector():
    assert service().image is None


def test_the_image_is_stored_and_updated():
    db = FakeDB()
    sync_services(db, TENANT, SITE, [service(image="nginx:1.27")])
    assert db.rows("site_services")[0]["image"] == "nginx:1.27"
    sync_services(db, TENANT, SITE, [service(image="nginx:1.28")])
    assert [r["image"] for r in db.rows("site_services")] == ["nginx:1.28"]


def test_the_migration_adds_a_checked_column():
    sql = (Path(__file__).resolve().parents[3] / "supabase" / "migrations" / "0037_site_services_image.sql").read_text(encoding="utf-8")
    assert "add column image text" in sql and "check" in sql
