from collections.abc import Iterator

from fastapi import APIRouter
from fastapi.sse import ServerSentEvent, EventSourceResponse

from app.qa.answer import ask
from app.models.schemas import QueryRequest

router = APIRouter()


@router.post('/query', response_class=EventSourceResponse)
def query(body: QueryRequest) -> Iterator[ServerSentEvent]:
    """Ask a question. The answer streams back as Server-Sent Events: sources, token..., result."""
    for event in ask(body.question, body.document_ids):
        yield ServerSentEvent(data=event['data'], event=event['event'])
