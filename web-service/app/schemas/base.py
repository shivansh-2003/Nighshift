"""Shared schema base and types."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

# Languages the voice stack supports (app/voice/services.py). Anything else would silently get English.
Lang = Literal["en", "hi"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)
