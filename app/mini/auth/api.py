import logging
import os
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from redis.asyncio import Redis

from app.database import SessionLocal
from app.mini.auth.limiter import DailyLimitExceeded
from app.mini.auth.schemas import PhoneVerifyRequest, PhoneVerifyResponse
from app.mini.auth.service import ContactAlreadyBound, PhoneVerificationService
from stubs.crm import InMemoryCrmStub
from stubs.wechat import WeChatPhoneCodeExchanger

logger = logging.getLogger(__name__)
DEFAULT_ORG_ID = UUID("00000000-0000-4000-8000-000000000001")
DEFAULT_SITE_ID = UUID("00000000-0000-4000-8000-000000000002")


def create_app(*, redis: Redis | None = None, session_factory=SessionLocal,
               exchanger=None, directory=None, hash_secret: str | None = None) -> FastAPI:
    application = FastAPI(title="Mini phone verification", version="1.0.0")
    application.state.redis = redis or Redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"), decode_responses=True)
    application.state.session_factory = session_factory
    application.state.exchanger = exchanger
    application.state.directory = directory or InMemoryCrmStub()
    application.state.hash_secret = hash_secret or os.getenv("PHONE_HASH_SECRET")

    @application.post("/api/mini/auth/phone-verify", response_model=PhoneVerifyResponse)
    async def phone_verify(payload: PhoneVerifyRequest, request: Request,
                           x_openid: str = Header(..., alias="X-Openid")):
        if not x_openid or len(x_openid) > 128:
            raise HTTPException(status_code=401, detail="Unauthenticated")
        redis_client = request.app.state.redis
        exchanger_impl = request.app.state.exchanger or WeChatPhoneCodeExchanger(redis_client)
        if not request.app.state.hash_secret:
            raise HTTPException(status_code=500, detail="Phone verification is not configured")
        session = request.app.state.session_factory()
        try:
            service = PhoneVerificationService(
                session, redis_client, exchanger_impl, request.app.state.directory,
                request.app.state.hash_secret,
                UUID(os.getenv("ORG_ID", str(DEFAULT_ORG_ID))),
                UUID(os.getenv("SITE_ID", str(DEFAULT_SITE_ID))),
            )
            try:
                return await service.verify(x_openid, payload.phone_code)
            except DailyLimitExceeded:
                raise HTTPException(status_code=429, detail={"reason": "DAILY_LIMIT_EXCEEDED"})
            except ContactAlreadyBound:
                raise HTTPException(status_code=409, detail={"reason": "CONTACT_ALREADY_BOUND"})
            except HTTPException:
                raise
            except Exception:
                # Do not include third-party exception text: it may echo submitted data.
                logger.error("phone_verify result=UPSTREAM_OR_STORAGE_ERROR")
                raise HTTPException(status_code=502, detail="Phone verification unavailable")
        finally:
            session.close()

    return application


app = create_app()
