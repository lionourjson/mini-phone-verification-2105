from typing import Protocol

import httpx

from app.mini.auth.wxtoken import get_access_token


class PhoneCodeExchanger(Protocol):
    async def exchange(self, phone_code: str) -> str: ...


class WeChatPhoneCodeExchanger:
    def __init__(self, redis, token_getter=get_access_token):
        self.redis = redis
        self.token_getter = token_getter

    async def exchange(self, phone_code: str) -> str:
        token = await self.token_getter(self.redis)
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                "https://api.weixin.qq.com/wxa/business/getuserphonenumber",
                params={"access_token": token},
                json={"code": phone_code},
            )
            response.raise_for_status()
            payload = response.json()
        if payload.get("errcode") != 0:
            raise RuntimeError("WeChat phone authorization failed")
        phone = payload.get("phone_info", {}).get("purePhoneNumber")
        if not isinstance(phone, str) or not phone:
            raise RuntimeError("WeChat phone response was invalid")
        return phone
