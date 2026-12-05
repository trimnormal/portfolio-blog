"""Runtime configuration: plain settings from env vars, secrets from one SSM SecureString."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import cache


@dataclass(frozen=True)
class Config:
    domain: str  # zacharycorbishley.com
    auth_domain: str  # auth.zacharycorbishley.com (Cognito managed login)
    user_pool_id: str
    client_id: str
    client_secret: str
    session_key: str  # shared with the CloudFront app-gate function
    origin_verify: str  # header CloudFront adds; requests without it didn't come through CloudFront
    table_name: str
    required_group: str = "family"
    region: str = "us-east-1"

    @property
    def origin(self) -> str:
        return f"https://{self.domain}"

    @property
    def redirect_uri(self) -> str:
        return f"{self.origin}/api/auth/callback"

    @property
    def issuer(self) -> str:
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}"


@cache
def load() -> Config:
    import boto3  # imported lazily so tests don't need AWS

    param = boto3.client("ssm").get_parameter(Name=os.environ["SECRETS_PARAM"], WithDecryption=True)
    secrets = json.loads(param["Parameter"]["Value"])
    return Config(
        domain=os.environ["DOMAIN"],
        auth_domain=os.environ["AUTH_DOMAIN"],
        user_pool_id=os.environ["USER_POOL_ID"],
        client_id=os.environ["CLIENT_ID"],
        client_secret=secrets["client_secret"],
        session_key=secrets["session_key"],
        origin_verify=secrets["origin_verify"],
        table_name=os.environ["TABLE_NAME"],
        region=os.environ.get("AWS_REGION", "us-east-1"),
    )
