import json
import os
import re
from datetime import datetime, timezone
from uuid import UUID

import fakeredis.aioredis
import httpx
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.mini.auth.api import create_app
from app.mini.auth.limiter import DailyLimitExceeded, consume_daily_attempt
from app.mini.auth.models import MiniUser, StaffReviewEvent
from stubs.crm import InMemoryCrmStub, MemberContact

PHONE = "13812345678"
OPENID = "fake-openid-001"
PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
MASK_PATTERN = re.compile(r"1[3-9]\d\*{2,}\d{2,4}")
ORG = UUID("00000000-0000-4000-8000-000000000001")
SITE = UUID("00000000-0000-4000-8000-000000000002")


class FakeExchanger:
    async def exchange(self, phone_code: str) -> str:
        assert phone_code == "fake-phone-code"
        return PHONE


@pytest.fixture
async def context():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        pytest.fail("DATABASE_URL must point to the PostgreSQL 16 test database")
    if not database_url.startswith("postgresql+psycopg://"):
        pytest.fail("DATABASE_URL must use postgresql+psycopg://")

    engine = create_engine(database_url, pool_pre_ping=True)
    with engine.connect() as connection:
        version_num = connection.scalar(text("SHOW server_version_num"))
        if int(version_num) < 160000 or int(version_num) >= 170000:
            pytest.fail(f"PostgreSQL 16 required; connected version number is {version_num}")
        if not inspect(connection).has_table("alembic_version"):
            pytest.fail("Run `alembic upgrade head` before pytest")
        revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
        if revision != "0002_unique_member_contact":
            pytest.fail(f"Expected migration 0002_unique_member_contact, found {revision}")

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as session:
        session.query(StaffReviewEvent).delete()
        session.query(MiniUser).delete()
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield engine, factory, redis
    await redis.aclose()
    with factory.begin() as session:
        session.query(StaffReviewEvent).delete()
        session.query(MiniUser).delete()
    engine.dispose()


async def client_for(context, contact=None):
    _, factory, redis = context
    directory = InMemoryCrmStub({PHONE: contact} if contact else {})
    app = create_app(redis=redis, session_factory=factory, exchanger=FakeExchanger(),
                     directory=directory, hash_secret="test-only-hmac-secret")
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return client, factory


def assert_response_has_no_phone(response):
    serialized = json.dumps(response.json(), ensure_ascii=False)
    assert PHONE not in serialized
    assert PHONE_PATTERN.search(serialized) is None
    assert MASK_PATTERN.search(serialized) is None


@pytest.mark.parametrize("scenario", ["hit", "miss", "expired", "bound", "daily_limit"])
async def test_required_phone_verification_scenarios(context, scenario, caplog):
    caplog.set_level("INFO")
    active = MemberContact("contact-1", "enterprise-1", "虚构企业甲", True, True)
    expired = MemberContact("contact-2", "enterprise-2", "虚构企业乙", False, False)
    bound = MemberContact("contact-3", "enterprise-3", "虚构企业丙", True, False, "different-openid")
    contact = {"hit": active, "expired": expired, "bound": bound}.get(scenario)
    client, factory = await client_for(context, contact)
    try:
        if scenario == "daily_limit":
            for _ in range(5):
                response = await client.post("/api/mini/auth/phone-verify", headers={"X-Openid": OPENID}, json={"phone_code": "fake-phone-code"})
                assert response.status_code == 200
                assert_response_has_no_phone(response)
            response = await client.post("/api/mini/auth/phone-verify", headers={"X-Openid": OPENID}, json={"phone_code": "fake-phone-code"})
            assert response.status_code == 429
            assert response.json()["detail"]["reason"] == "DAILY_LIMIT_EXCEEDED"
            assert_response_has_no_phone(response)
        else:
            response = await client.post("/api/mini/auth/phone-verify", headers={"X-Openid": OPENID}, json={"phone_code": "fake-phone-code"})
            if scenario == "hit":
                assert response.status_code == 200
                assert response.json() == {"matched": True, "reason": None, "auth_status": "verified", "enterprise_short_name": "虚构企业甲"}
                user = factory().scalar(select(MiniUser).where(MiniUser.openid == OPENID))
                assert user.phone_hash and user.phone_hash != PHONE
                assert user.member_contact_id == "contact-1"
                assert user.enterprise_id == "enterprise-1"
                assert user.enterprise_role == "admin"
            elif scenario == "miss":
                assert response.status_code == 200
                assert response.json()["reason"] == "NOT_IN_ROSTER"
                assert response.json()["matched"] is False
            elif scenario == "expired":
                assert response.status_code == 200
                assert response.json()["reason"] == "MEMBERSHIP_EXPIRED"
                assert response.json()["matched"] is False
                user = factory().scalar(select(MiniUser).where(MiniUser.openid == OPENID))
                assert user.auth_status == "unverified"
                assert user.member_contact_id is None
                assert user.enterprise_id is None
                assert user.enterprise_role is None
            else:
                assert response.status_code == 409
                assert response.json()["detail"]["reason"] == "CONTACT_ALREADY_BOUND"
                event = factory().scalar(select(StaffReviewEvent).where(StaffReviewEvent.openid == OPENID))
                assert event is not None and event.member_contact_id == "contact-3"
            assert_response_has_no_phone(response)
        assert PHONE not in caplog.text
        assert MASK_PATTERN.search(caplog.text) is None
    finally:
        await client.aclose()


async def test_postgresql_unique_contact_conflict_returns_409_and_records_event(context):
    _, factory, _ = context
    contact_id = "contact-unique-conflict"
    with factory.begin() as session:
        session.add(MiniUser(
            org_id=ORG, site_id=SITE, openid="existing-bound-openid",
            phone_hash="f" * 64, auth_status="verified",
            member_contact_id=contact_id, enterprise_id="enterprise-existing",
            enterprise_role="member", created_by="existing-bound-openid",
        ))

    client, _ = await client_for(
        context, MemberContact(contact_id, "enterprise-race", "虚构企业丁", True, False)
    )
    try:
        response = await client.post(
            "/api/mini/auth/phone-verify",
            headers={"X-Openid": "fake-openid-race"},
            json={"phone_code": "fake-phone-code"},
        )
        assert response.status_code == 409
        assert response.json()["detail"]["reason"] == "CONTACT_ALREADY_BOUND"
        assert_response_has_no_phone(response)
        with factory() as session:
            conflicting_user = session.scalar(
                select(MiniUser).where(MiniUser.openid == "fake-openid-race")
            )
            assert conflicting_user is None
            event = session.scalar(
                select(StaffReviewEvent).where(
                    StaffReviewEvent.openid == "fake-openid-race",
                    StaffReviewEvent.member_contact_id == contact_id,
                )
            )
            assert event is not None and event.event_type == "CONTACT_ALREADY_BOUND"
    finally:
        await client.aclose()


async def test_daily_limit_resets_on_the_next_utc_calendar_day():
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    try:
        day_one = datetime(2026, 12, 2, 23, 59, tzinfo=timezone.utc)
        day_two = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)
        for _ in range(5):
            await consume_daily_attempt(redis, OPENID, now=day_one)
        with pytest.raises(DailyLimitExceeded):
            await consume_daily_attempt(redis, OPENID, now=day_one)
        assert await consume_daily_attempt(redis, OPENID, now=day_two) == 1
    finally:
        await redis.aclose()


async def test_capture_all_application_logs_without_plaintext_phone(context, caplog):
    caplog.set_level("DEBUG")
    client, _ = await client_for(context, MemberContact("c", "e", "虚构企业甲", True, False))
    try:
        response = await client.post("/api/mini/auth/phone-verify", headers={"X-Openid": OPENID}, json={"phone_code": "fake-phone-code"})
        assert response.status_code == 200
        assert PHONE not in caplog.text
        assert PHONE_PATTERN.search(caplog.text) is None
        assert MASK_PATTERN.search(caplog.text) is None
    finally:
        await client.aclose()
