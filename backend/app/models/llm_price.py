from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LLMPrice(Base):
    """List prices used by the metrics_* views; integer minor units, estimates only.

    ``model`` is the base model id without a geo inference-profile prefix.
    """

    __tablename__ = "llm_prices"

    model: Mapped[str] = mapped_column(String(256), primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    input_minor_per_million: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    output_minor_per_million: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    per_call_minor_per_thousand: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
