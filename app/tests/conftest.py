import os

# Configure settings via env BEFORE importing app modules (get_settings is cached).
os.environ.setdefault("STEAM_API_KEY", "test-key")
os.environ.setdefault("TARGET_APP_ID", "1172470")
os.environ.setdefault("TARGET_GAME_NAME", "Apex Legends")
os.environ.setdefault("USERS_TABLE", "apex-notif-users-test")
os.environ.setdefault("FRIENDS_TABLE", "apex-notif-friends-test")
os.environ.setdefault("AWS_REGION", "ap-northeast-1")
os.environ.setdefault("AWS_DEFAULT_REGION", "ap-northeast-1")
# Dummy credentials so boto3/moto never reach real AWS.
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

import httpx  # noqa: E402
import pytest  # noqa: E402
from moto import mock_aws  # noqa: E402

from app import repo  # noqa: E402
from app.config import get_settings  # noqa: E402

MOCK_STEAM_URL = os.environ.get("MOCK_STEAM_URL", "http://localhost:8081")
MOCK_DISCORD_URL = os.environ.get("MOCK_DISCORD_URL", "http://localhost:8082")


@pytest.fixture(autouse=True)
def dynamodb_tables():
    """Fresh in-memory DynamoDB (moto) with both tables created, per test."""
    settings = get_settings()
    with mock_aws():
        # The cached boto3 resource must be created *inside* the mock context.
        repo._resource.cache_clear()
        res = repo._resource()
        res.create_table(
            TableName=settings.users_table,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "steam_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "steam_id", "KeyType": "HASH"}],
        )
        res.create_table(
            TableName=settings.friends_table,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "user_steam_id", "AttributeType": "S"},
                {"AttributeName": "friend_steam_id", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "user_steam_id", "KeyType": "HASH"},
                {"AttributeName": "friend_steam_id", "KeyType": "RANGE"},
            ],
        )
        yield
        repo._resource.cache_clear()


@pytest.fixture(autouse=True)
def reset_mock_discord():
    try:
        httpx.post(f"{MOCK_DISCORD_URL}/__reset", timeout=5)
    except httpx.HTTPError:
        pass
    yield


@pytest.fixture
def steam_url():
    return MOCK_STEAM_URL


@pytest.fixture
def discord_url():
    return MOCK_DISCORD_URL
