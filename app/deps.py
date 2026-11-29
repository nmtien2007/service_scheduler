from typing import Annotated

from fastapi import Depends, Header, Request

from app.container import Container
from app.errors import Unauthenticated


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_client_id(x_client_id: Annotated[str | None, Header()] = None) -> str:
    if not x_client_id:
        raise Unauthenticated("X-Client-Id header is required")
    return x_client_id


C = Annotated[Container, Depends(get_container)]
ClientId = Annotated[str, Depends(get_client_id)]
