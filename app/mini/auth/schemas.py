from pydantic import BaseModel, ConfigDict, Field


class PhoneVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone_code: str = Field(min_length=1, max_length=512)


class PhoneVerifyResponse(BaseModel):
    matched: bool
    reason: str | None = None
    auth_status: str
    enterprise_short_name: str | None = None
