import os
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder values that are safe for local dev/tests but must never reach a
# real deployment. See _reject_insecure_defaults_in_production below.
_INSECURE_SESSION_SECRET = "dev-secret-change-me"
_INSECURE_STEAM_API_KEY = "dummy-key"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Steam
    steam_api_key: str = _INSECURE_STEAM_API_KEY
    steam_api_base: str = "https://api.steampowered.com"

    # Public URL used for Steam OpenID realm/return_to.
    # On Lambda this is optional: when empty we derive it from the incoming
    # request's Host header (the Function URL domain), which avoids a
    # chicken-and-egg between creating the function and knowing its URL.
    public_base_url: str = ""

    # Session cookie signing
    session_secret: str = _INSECURE_SESSION_SECRET

    # Target game to watch
    target_app_id: str = "1172470"
    target_game_name: str = "Apex Legends"

    # Dev / test toggles
    dev_login: bool = False

    # DynamoDB storage
    aws_region: str = "ap-northeast-1"
    users_table: str = "apex-notif-users"
    friends_table: str = "apex-notif-friends"
    # Optional override for DynamoDB Local / tests (e.g. http://localhost:8000).
    dynamodb_endpoint_url: str = ""

    @model_validator(mode="after")
    def _reject_insecure_defaults_in_production(self) -> "Settings":
        """Fail fast if placeholder secrets are used in a real deployment.

        AWS_LAMBDA_FUNCTION_NAME is set only inside the Lambda runtime, so this
        guard fires in production but never in local dev or tests. Without it, a
        deploy that forgot to set SESSION_SECRET would sign session cookies with
        a publicly-known key, letting anyone forge a session for any Steam ID.
        """
        if not os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            return self
        insecure = []
        if self.session_secret == _INSECURE_SESSION_SECRET:
            insecure.append("SESSION_SECRET")
        if self.steam_api_key == _INSECURE_STEAM_API_KEY:
            insecure.append("STEAM_API_KEY")
        if insecure:
            raise ValueError(
                "Insecure default value(s) for "
                + ", ".join(insecure)
                + " detected in a Lambda deployment; set them to real secrets."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
