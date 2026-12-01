import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.sql.dml import Delete
from sqlalchemy.sql.elements import TextClause

import app.auth.service as auth_service
from app.auth.service import login
from app.auth.utils import hash_password
from app.core.database import get_db
from app.main import app
from app.models import AuditLog, Merchant, MerchantUser, Token, User


class FakeScalars:
    def __init__(self, values):
        self._values = values

    def all(self):
        return self._values


class FakeResult:
    def __init__(self, rows=None):
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    def scalar_one(self):
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self._rows)}")
        return self._rows[0]

    def scalars(self):
        return FakeScalars(self._rows)


class InMemorySQLiteAsyncSession:
    """Per-test in-memory SQLite session mimicking SQLAlchemy AsyncSession."""

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).isoformat())
        self.conn.executescript(
            """
            CREATE TABLE merchants (
                id TEXT PRIMARY KEY,
                business_name TEXT NOT NULL,
                business_type TEXT NOT NULL,
                gstin TEXT UNIQUE,
                pan TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                phone TEXT NOT NULL,
                kyc_status TEXT NOT NULL,
                status TEXT NOT NULL
            );
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                phone TEXT,
                name TEXT,
                password_hash TEXT NOT NULL,
                platform_role TEXT,
                is_active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE merchant_users (
                id TEXT PRIMARY KEY,
                merchant_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                invited_by TEXT
            );
            CREATE TABLE tokens (
                id TEXT PRIMARY KEY,
                name TEXT,
                jti TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL,
                merchant_id TEXT,
                parent_token_id TEXT,
                scopes TEXT NOT NULL,
                token_type TEXT NOT NULL,
                is_revoked INTEGER NOT NULL DEFAULT 0,
                revoked_at TEXT,
                revoked_by TEXT,
                revocation_reason TEXT,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE audit_logs (
                id TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                action TEXT NOT NULL,
                old_value TEXT,
                new_value TEXT,
                actor_id TEXT NOT NULL,
                actor_type TEXT NOT NULL,
                token_jti TEXT,
                policy_decision TEXT NOT NULL,
                policy_reason TEXT,
                created_at TEXT NOT NULL,
                ip_address TEXT,
                user_agent TEXT
            );
            """
        )
        self.conn.commit()
        self._pending: list[object] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def add(self, obj):
        self._pending.append(obj)

    def add_all(self, objs):
        self._pending.extend(objs)

    def expire_all(self):
        pass

    async def flush(self):
        for obj in self._pending:
            if isinstance(obj, Merchant):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                self.conn.execute(
                    """
                    INSERT INTO merchants (
                        id, business_name, business_type, gstin, pan, email, phone, kyc_status, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(obj.id),
                        obj.business_name,
                        obj.business_type,
                        obj.gstin,
                        obj.pan,
                        obj.email,
                        obj.phone,
                        obj.kyc_status,
                        obj.status,
                    ),
                )
            elif isinstance(obj, User):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                if obj.is_active is None:
                    obj.is_active = True
                self.conn.execute(
                    """
                    INSERT INTO users (id, email, phone, name, password_hash, platform_role, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(obj.id),
                        obj.email,
                        obj.phone,
                        obj.name,
                        obj.password_hash,
                        obj.platform_role,
                        1 if obj.is_active else 0,
                    ),
                )
            elif isinstance(obj, MerchantUser):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                if obj.is_active is None:
                    obj.is_active = True
                self.conn.execute(
                    """
                    INSERT INTO merchant_users (id, merchant_id, user_id, role, is_active, invited_by)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(obj.id),
                        str(obj.merchant_id),
                        str(obj.user_id),
                        obj.role,
                        1 if obj.is_active else 0,
                        str(obj.invited_by) if obj.invited_by else None,
                    ),
                )
            elif isinstance(obj, Token):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                if obj.is_revoked is None:
                    obj.is_revoked = False
                if obj.created_at is None:
                    obj.created_at = datetime.now(timezone.utc)
                self.conn.execute(
                    """
                    INSERT INTO tokens (
                        id, name, jti, user_id, merchant_id, parent_token_id,
                        scopes, token_type, is_revoked, revoked_at, revoked_by,
                        revocation_reason, expires_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(obj.id),
                        obj.name,
                        obj.jti,
                        str(obj.user_id),
                        str(obj.merchant_id) if obj.merchant_id else None,
                        str(obj.parent_token_id) if obj.parent_token_id else None,
                        json.dumps(obj.scopes),
                        obj.token_type,
                        1 if obj.is_revoked else 0,
                        obj.revoked_at.isoformat() if obj.revoked_at else None,
                        str(obj.revoked_by) if obj.revoked_by else None,
                        obj.revocation_reason,
                        obj.expires_at.isoformat(),
                        obj.created_at.isoformat(),
                    ),
                )
            elif isinstance(obj, AuditLog):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                if obj.created_at is None:
                    obj.created_at = datetime.now(timezone.utc)
                self.conn.execute(
                    """
                    INSERT INTO audit_logs (
                        id, entity_type, entity_id, action, old_value, new_value,
                        actor_id, actor_type, token_jti, policy_decision, policy_reason,
                        created_at, ip_address, user_agent
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(obj.id),
                        obj.entity_type,
                        str(obj.entity_id),
                        obj.action,
                        json.dumps(obj.old_value) if obj.old_value is not None else None,
                        json.dumps(obj.new_value) if obj.new_value is not None else None,
                        str(obj.actor_id),
                        obj.actor_type,
                        obj.token_jti,
                        obj.policy_decision,
                        obj.policy_reason,
                        obj.created_at.isoformat(),
                        obj.ip_address,
                        obj.user_agent,
                    ),
                )
        self._pending.clear()

    async def commit(self):
        await self.flush()
        self.conn.commit()

    def _row_to_user(self, row: sqlite3.Row) -> User:
        return User(
            id=uuid.UUID(row["id"]),
            email=row["email"],
            phone=row["phone"],
            name=row["name"],
            password_hash=row["password_hash"],
            platform_role=row["platform_role"],
            is_active=bool(row["is_active"]),
        )

    def _row_to_merchant_user(self, row: sqlite3.Row) -> MerchantUser:
        return MerchantUser(
            id=uuid.UUID(row["id"]),
            merchant_id=uuid.UUID(row["merchant_id"]),
            user_id=uuid.UUID(row["user_id"]),
            role=row["role"],
            is_active=bool(row["is_active"]),
            invited_by=uuid.UUID(row["invited_by"]) if row["invited_by"] else None,
        )

    def _row_to_token(self, row: sqlite3.Row) -> Token:
        return Token(
            id=uuid.UUID(row["id"]),
            name=row["name"],
            jti=row["jti"],
            user_id=uuid.UUID(row["user_id"]),
            merchant_id=uuid.UUID(row["merchant_id"]) if row["merchant_id"] else None,
            parent_token_id=uuid.UUID(row["parent_token_id"]) if row["parent_token_id"] else None,
            scopes=json.loads(row["scopes"]),
            token_type=row["token_type"],
            is_revoked=bool(row["is_revoked"]),
            revoked_at=datetime.fromisoformat(row["revoked_at"]) if row["revoked_at"] else None,
            revoked_by=uuid.UUID(row["revoked_by"]) if row["revoked_by"] else None,
            revocation_reason=row["revocation_reason"],
            expires_at=datetime.fromisoformat(row["expires_at"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def _row_to_audit_log(self, row: sqlite3.Row) -> AuditLog:
        return AuditLog(
            id=uuid.UUID(row["id"]),
            entity_type=row["entity_type"],
            entity_id=uuid.UUID(row["entity_id"]),
            action=row["action"],
            old_value=json.loads(row["old_value"]) if row["old_value"] is not None else None,
            new_value=json.loads(row["new_value"]) if row["new_value"] is not None else None,
            actor_id=uuid.UUID(row["actor_id"]),
            actor_type=row["actor_type"],
            token_jti=row["token_jti"],
            policy_decision=row["policy_decision"],
            policy_reason=row["policy_reason"],
            created_at=datetime.fromisoformat(row["created_at"]),
            ip_address=row["ip_address"],
            user_agent=row["user_agent"],
        )

    async def execute(self, stmt, params=None):
        if isinstance(stmt, TextClause):
            cur = self.conn.execute(stmt.text, params or {})
            return FakeResult([row[0] for row in cur.fetchall()])

        if isinstance(stmt, Delete):
            return FakeResult([])

        compiled = stmt.compile()
        sql_text = str(compiled)
        raw_params = []
        for v in compiled.params.values():
            if isinstance(v, (list, tuple)):
                raw_params.extend(str(item) if isinstance(item, uuid.UUID) else item for item in v)
            elif isinstance(v, uuid.UUID):
                raw_params.append(str(v))
            else:
                raw_params.append(v)

        if "FROM users" in sql_text:
            cur = self.conn.execute("SELECT * FROM users WHERE email = ?", (raw_params[0],))
            return FakeResult([self._row_to_user(r) for r in cur.fetchall()])

        if "FROM merchant_users" in sql_text:
            cur = self.conn.execute("SELECT * FROM merchant_users WHERE user_id = ?", (raw_params[0],))
            return FakeResult([self._row_to_merchant_user(r) for r in cur.fetchall()])

        if "FROM tokens" in sql_text:
            if "tokens.jti =" in sql_text:
                cur = self.conn.execute("SELECT * FROM tokens WHERE jti = ?", (raw_params[0],))
            elif "tokens.id IN" in sql_text:
                placeholders = ",".join("?" for _ in raw_params)
                cur = self.conn.execute(f"SELECT * FROM tokens WHERE id IN ({placeholders})", raw_params)
            else:
                cur = self.conn.execute("SELECT * FROM tokens WHERE id = ?", (raw_params[0],))
            return FakeResult([self._row_to_token(r) for r in cur.fetchall()])

        if "FROM audit_logs" in sql_text:
            if "audit_logs.token_jti IN" in sql_text:
                placeholders = ",".join("?" for _ in raw_params)
                cur = self.conn.execute(f"SELECT * FROM audit_logs WHERE token_jti IN ({placeholders})", raw_params)
            else:
                cur = self.conn.execute("SELECT * FROM audit_logs WHERE token_jti = ?", (raw_params[0],))
            return FakeResult([self._row_to_audit_log(r) for r in cur.fetchall()])

        raise NotImplementedError(f"Unsupported SQL in in-memory SQLite session: {sql_text}")


@dataclass
class SeededData:
    merchant_f: Merchant
    merchant_z: Merchant
    users: dict[str, User]
    password: str
    created_user_ids: list[uuid.UUID]
    created_merchant_ids: list[uuid.UUID]


@pytest_asyncio.fixture
async def db_session(monkeypatch):
    session = InMemorySQLiteAsyncSession()
    monkeypatch.setattr(auth_service, "AsyncSessionFactory", lambda: session)

    async def _override_get_db():
        yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield session
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.conn.close()


@pytest_asyncio.fixture
async def seeded_env(db_session):
    suffix = uuid.uuid4().hex[:8]
    password = "TestPassword@123"
    pw_hash = hash_password(password)

    merchant_f = Merchant(
        business_name=f"Merchant F {suffix}",
        business_type="private_ltd",
        gstin=f"27F{suffix[:6].upper()}1Z5",
        pan="ABCDE1234F",
        email=f"merchant_f_{suffix}@example.com",
        phone="9000000001",
        kyc_status="verified",
        status="active",
    )
    merchant_z = Merchant(
        business_name=f"Merchant Z {suffix}",
        business_type="private_ltd",
        gstin=f"27Z{suffix[:6].upper()}1Z5",
        pan="ABCDE1234Z",
        email=f"merchant_z_{suffix}@example.com",
        phone="9000000002",
        kyc_status="verified",
        status="active",
    )
    db_session.add_all([merchant_f, merchant_z])
    await db_session.flush()

    users: dict[str, User] = {}

    for role in ("platform_admin", "platform_risk", "platform_settlement", "platform_support"):
        u = User(
            email=f"{role}_{suffix}@example.com",
            password_hash=pw_hash,
            name=role,
            platform_role=role,
            is_active=True,
        )
        db_session.add(u)
        users[role] = u

    merchant_role_specs = [
        ("merchant_admin", merchant_f, True),
        ("refund_manager", merchant_f, True),
        ("settlement_viewer", merchant_f, True),
        ("staff", merchant_f, True),
        ("merchant_z_admin", merchant_z, True),
        ("inactive_membership_user", merchant_f, False),
    ]
    await db_session.flush()

    for key, merch, mem_active in merchant_role_specs:
        role_name = "merchant_admin" if key in ("merchant_z_admin", "inactive_membership_user") else key
        u = User(
            email=f"{key}_{suffix}@example.com",
            password_hash=pw_hash,
            name=key,
            platform_role=None,
            is_active=True,
        )
        db_session.add(u)
        await db_session.flush()
        mu = MerchantUser(
            merchant_id=merch.id,
            user_id=u.id,
            role=role_name,
            is_active=mem_active,
        )
        db_session.add(mu)
        users[key] = u

    inactive_user = User(
        email=f"inactive_user_{suffix}@example.com",
        password_hash=pw_hash,
        name="inactive_user",
        platform_role="platform_support",
        is_active=False,
    )
    db_session.add(inactive_user)
    users["inactive_user"] = inactive_user

    no_role_user = User(
        email=f"no_role_{suffix}@example.com",
        password_hash=pw_hash,
        name="no_role",
        platform_role=None,
        is_active=True,
    )
    db_session.add(no_role_user)
    users["no_role"] = no_role_user

    await db_session.commit()

    yield SeededData(
        merchant_f=merchant_f,
        merchant_z=merchant_z,
        users=users,
        password=password,
        created_user_ids=[u.id for u in users.values()],
        created_merchant_ids=[merchant_f.id, merchant_z.id],
    )


@pytest_asyncio.fixture
async def login_as(db_session):
    async def _login(email: str, password: str) -> str:
        tok = await login(db_session, email, password)
        return tok.access_token

    return _login


@pytest_asyncio.fixture
async def api_client(db_session):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
