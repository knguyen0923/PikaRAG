from typing import List

from pydantic import BaseModel, Field


class AskAnswer(BaseModel):
    """The JSON shape the model must return for a structured /ask answer.

    citations are chunk IDs exactly as shown in the context block (e.g.
    "Gyarados-stats", "item-Leftovers"); rag/structured.py checks every one
    against the chunks retrieval actually returned for the question."""

    answer: str = Field(min_length=1)
    citations: List[str] = Field(default_factory=list)
    insufficient_context: bool = False
