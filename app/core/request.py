from fastapi import Request

from app.core.config import TRUSTED_PROXY_IPS


def get_client_ip(request: Request) -> str:
    peer_ip = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "")

    if peer_ip in TRUSTED_PROXY_IPS and forwarded:
        return forwarded.split(",")[0].strip() or peer_ip

    return peer_ip
