from pydantic import BaseModel, EmailStr, Field, field_validator
from enum import Enum
import re


class MerchantType(str, Enum):
    INDIVIDUAL = 'individual'
    PRIVATE = 'private_id'
    PARTNERSHIP = 'partnership'


class MerchantApplyRequest(BaseModel):
    business_name: str
    business_type: MerchantType
    pan: str = Field(min_length=10, max_length=10)
    gstin: str | None = Field(default=None, min_length=15, max_length=15)
    email: EmailStr
    phone: str = Field(min_length=10, max_length=10)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("Phone number must contain only digits")
        return v

    @field_validator("pan")
    @classmethod
    def validate_pan(cls, v: str) -> str:
        v = v.upper()
        # Standard Indian PAN format: 5 letters, 4 digits, 1 letter
        if not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", v):
            raise ValueError("Invalid PAN format (expected e.g. ABCDE1234F)")
        return v
