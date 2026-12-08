from pathlib import Path
from secrets import token_urlsafe
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict

CURRENT_DIR = Path(__file__).resolve().parent
DB_FILE = CURRENT_DIR / "gym_monolith.db"


class Settings(BaseSettings):
    ENVIRONMENT: str = "development"
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    MONOLITH_DATABASE_URL: str = f"sqlite:///{DB_FILE.as_posix()}"

    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"

    JWT_SECRET_KEY: str = ""
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_HOURS: int = 24
    SEED_DEMO_DATA: bool = False
    BOOTSTRAP_ADMIN_EMAIL: str = ""
    BOOTSTRAP_ADMIN_PASSWORD: str = ""

    VNPAY_URL: str = "https://sandbox.vnpayment.vn/paymentv2/vpcpay.html"
    VNPAY_TMN_CODE: str = ""
    VNPAY_HASH_SECRET: str = ""
    VNPAY_RETURN_URL: str = "http://localhost:8000/api/payments/vnpay/return"
    VNPAY_ORDER_TYPE: str = "other"
    VNPAY_RESULT_URL: str = ""

    model_config = SettingsConfigDict(
        env_file=CURRENT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins_list(self) -> List[str]:
        if not self.CORS_ORIGINS:
            return ["http://localhost:5173", "http://localhost:3000"]
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()
if settings.ENVIRONMENT == "production" and (
    len(settings.JWT_SECRET_KEY) < 32
    or settings.JWT_SECRET_KEY == "gym_soa_jwt_secret_key_super_secure_32bytes_min"
    or settings.SEED_DEMO_DATA
):
    raise RuntimeError("Production requires a dedicated JWT secret and disables demo data")
if not settings.JWT_SECRET_KEY:
    settings.JWT_SECRET_KEY = token_urlsafe(48)
