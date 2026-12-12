from uuid import UUID

from pydantic import BaseModel, Field, EmailStr, model_validator, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=100)
    confirm_password: str = Field(min_length=8, max_length=100)
    name: str | None = None
    phone: str | None = None

    @model_validator(mode='after')
    def check_pass(self):
        if self.password != self.confirm_password:
            raise ValueError('Passwords do not match')
        return self


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = 'bearer'

    class Config:
        from_attributes = True


class IssueRequest(BaseModel):
    requested_scopes: list[str]
    token_type: str
    name: str | None = None
    expires_in_minutes: int | None = None

    @model_validator(mode='after')
    def check_type(self):
        if self.token_type not in ['api_key', 'session']:
            raise ValueError('Token type not supported')
        return self

    @model_validator(mode='after')
    def check_name(self):
        if self.token_type == 'api_key' and self.name is None:
            raise ValueError('Name required for this token')
        return self


class UserInviteRequest(BaseModel):
    email: EmailStr
    role: str = 'staff'
    name: str
    phone: str = Field(min_length=10, max_length=10)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("Phone number must contain only digits")
        return v


class UserInviteResponse(BaseModel):
    user_id: UUID
    email: str
    role: str
    generated_password: str


class TokenListItem(BaseModel):
    jti: str
    token_type: str
    name: str | None = None
    scopes: list[str]
    merchant_id: UUID | None = None
    parent_jti: str | None = None
    created_at: str
    expires_at: str
    is_revoked: bool


class TokenListResponse(BaseModel):
    tokens: list[TokenListItem]


class MeResponse(BaseModel):
    user_id: UUID
    merchant_id: UUID | None = None
    scopes: list[str]
    token_type: str
    jti: str
    is_platform: bool
