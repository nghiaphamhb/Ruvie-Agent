from collections.abc import Iterable
from threading import Event

import anyio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ruvie.api.conversations import HistoryRoute
from ruvie.api.security import check_origin, verify_csrf
from ruvie.contracts.chat import ChatRequest, ChatStreamEvent
from ruvie.dependencies import get_authenticated_user_id
from ruvie.services.chat.service import ChatService


router = APIRouter(tags=["chat"], route_class=HistoryRoute)


def _sse_response(events: Iterable[ChatStreamEvent], disconnected: Event | None = None) -> StreamingResponse:
    """Create a disconnect-aware Server-Sent Events response.

    The response encodes chat events as SSE messages and signals the provided
    event when the client disconnects or the stream finishes.

    Args:
        events: Iterable of chat events to encode and stream.
        disconnected: Optional event used to signal stream cancellation or
            client disconnection.

    Returns:
        A StreamingResponse configured for Server-Sent Events.
    """
    disconnected = disconnected if disconnected is not None else Event()
    iterator, done = iter(events), object()

    async def encode():
        try:
            while True:
                event = await anyio.to_thread.run_sync(lambda: next(iterator, done), abandon_on_cancel=True)
                if event is done:
                    return
                yield event.to_sse()
        finally:
            disconnected.set()
            close = getattr(iterator, 'close', None)
            if close is not None:
                try:
                    close()
                except ValueError:
                    # A running iterator observes the trusted signal at its next heartbeat.
                    pass

    class DisconnectAwareResponse(StreamingResponse):
        async def __call__(self, scope, receive, send):
            # ASGI 2.4's default path notices disconnect only on send. Preparation
            # may be waiting on a provider, so keep a receive-side listener alive.
            async with anyio.create_task_group() as tasks:
                async def stream():
                    try:
                        await self.stream_response(send)
                    finally:
                        disconnected.set()
                        tasks.cancel_scope.cancel()
                tasks.start_soon(stream)
                try:
                    await self.listen_for_disconnect(receive)
                finally:
                    disconnected.set()
                    tasks.cancel_scope.cancel()
            if self.background is not None:
                await self.background()

    return DisconnectAwareResponse(encode(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/chat")
def chat(
    body: ChatRequest,
    request: Request,
    user_id: str = Depends(get_authenticated_user_id),
) -> StreamingResponse:
    """Handle a chat request and return a durable SSE response.

    Validate the request origin and CSRF token, start the chat service, and
    stream committed chat events to the authenticated user.

    Args:
        body: Validated chat request containing the message and optional
            conversation, turn, and model identifiers.
        request: Current FastAPI request.
        user_id: ID of the authenticated user.

    Returns:
        A disconnect-aware StreamingResponse containing chat events encoded
        as Server-Sent Events.

    Raises:
        HTTPException: If origin, CSRF, authentication, or request validation
            checks fail.
    """
    check_origin(request, request.app.state.settings)
    service = ChatService(
        request.app.state.query_embedder,
        request.app.state.settings,
        request.app.state.session_factory,
    )
    with request.app.state.session_factory() as db:
        verify_csrf(request, user_id, db)
    disconnected = Event()
    return _sse_response(service.start(user_id, body.message, str(body.request_id),
        body.model_id, str(body.conversation_id) if body.conversation_id else None,
        project_id=body.project_id, disconnected=disconnected.is_set), disconnected)
