from langchain_core.messages import HumanMessage
from pydantic import ValidationError


def validation_details(error: ValidationError) -> list[str]:
    # Locations and rule messages only; never echo model or user content.
    return [
        f"{'.'.join(str(part) for part in item['loc']) or 'result'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    ]


def repair_message(error: Exception) -> HumanMessage:
    """Tell the model what was wrong; an identical retry at temperature 0 fails again."""
    cause = error if isinstance(error, ValidationError) else error.__cause__
    if isinstance(cause, ValidationError):
        details = "\n".join(f"- {detail}" for detail in validation_details(cause))
    else:
        details = "- the output did not match the required structure"
    return HumanMessage(
        content=(
            "Your previous answer was rejected by validation:\n"
            f"{details}\n"
            "Answer again with every field corrected."
        )
    )
