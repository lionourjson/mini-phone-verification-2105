import hashlib
import hmac
import logging
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.mini.auth.limiter import DailyLimitExceeded, consume_daily_attempt
from app.mini.auth.models import MiniUser, StaffReviewEvent, utcnow
from app.mini.auth.schemas import PhoneVerifyResponse
from stubs.crm import MemberDirectory
from stubs.wechat import PhoneCodeExchanger

logger = logging.getLogger(__name__)


class ContactAlreadyBound(Exception):
    pass


class PhoneVerificationService:
    def __init__(self, session: Session, redis, exchanger: PhoneCodeExchanger,
                 directory: MemberDirectory, hash_secret: str,
                 org_id: UUID, site_id: UUID):
        if not hash_secret:
            raise ValueError("PHONE_HASH_SECRET must be configured")
        self.session = session
        self.redis = redis
        self.exchanger = exchanger
        self.directory = directory
        self.hash_secret = hash_secret.encode("utf-8")
        self.org_id = org_id
        self.site_id = site_id

    async def verify(self, openid: str, phone_code: str) -> PhoneVerifyResponse:
        try:
            await consume_daily_attempt(self.redis, openid)
        except DailyLimitExceeded:
            logger.info("phone_verify result=DAILY_LIMIT")
            raise

        # The plaintext phone is kept in this stack frame only; never log or persist it.
        phone = await self.exchanger.exchange(phone_code)
        phone_hash = hmac.new(self.hash_secret, phone.encode("utf-8"), hashlib.sha256).hexdigest()
        user = self.session.scalar(select(MiniUser).where(
            MiniUser.openid == openid, MiniUser.deleted_at.is_(None)
        ))
        if user is None:
            user = MiniUser(org_id=self.org_id, site_id=self.site_id, openid=openid,
                            phone_hash=phone_hash, auth_status="unverified", created_by=openid)
            self.session.add(user)
        else:
            user.phone_hash = phone_hash
        user.updated_at = utcnow()

        contact = await self.directory.find_member_contact_by_phone(phone)
        if contact is None:
            user.auth_status = "unverified"
            self.session.commit()
            logger.info("phone_verify result=NOT_IN_ROSTER")
            return PhoneVerifyResponse(matched=False, reason="NOT_IN_ROSTER", auth_status=user.auth_status)

        if contact.bound_openid and contact.bound_openid != openid:
            self.session.add(StaffReviewEvent(
                org_id=self.org_id, site_id=self.site_id, event_type="CONTACT_ALREADY_BOUND",
                openid=openid, member_contact_id=contact.contact_id,
                created_by="phone-verify", updated_at=utcnow(),
            ))
            self.session.commit()
            logger.info("phone_verify result=CONTACT_ALREADY_BOUND")
            raise ContactAlreadyBound

        if not contact.is_membership_active:
            user.auth_status = "unverified"
            user.member_contact_id = None
            user.enterprise_id = None
            user.enterprise_role = None
            self.session.commit()
            logger.info("phone_verify result=MEMBERSHIP_EXPIRED")
            return PhoneVerifyResponse(matched=False, reason="MEMBERSHIP_EXPIRED", auth_status=user.auth_status)

        user.auth_status = "verified"
        user.member_contact_id = contact.contact_id
        user.enterprise_id = contact.enterprise_id
        user.enterprise_role = "admin" if contact.is_primary_contact else "member"
        try:
            self.session.commit()
        except IntegrityError as error:
            constraint_name = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
            self.session.rollback()
            if constraint_name != "uq_mini_users_member_contact_id":
                raise
            self.session.add(StaffReviewEvent(
                org_id=self.org_id, site_id=self.site_id, event_type="CONTACT_ALREADY_BOUND",
                openid=openid, member_contact_id=contact.contact_id,
                created_by="phone-verify", updated_at=utcnow(),
            ))
            self.session.commit()
            logger.info("phone_verify result=CONTACT_ALREADY_BOUND")
            raise ContactAlreadyBound from None
        logger.info("phone_verify result=VERIFIED")
        return PhoneVerifyResponse(
            matched=True, reason=None, auth_status=user.auth_status,
            enterprise_short_name=contact.enterprise_short_name,
        )
