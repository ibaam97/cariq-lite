from app.agent.retrieval import SourceChunk
from app.schemas.diagnosis import DiagnosisResult

UNVERIFIED_CITATION_DETAIL = "The cited manual passages could not be verified."


def verify_citations(
    result: DiagnosisResult,
    sources: dict[str, SourceChunk],
) -> tuple[DiagnosisResult, bool]:
    verified = list(dict.fromkeys(source_id for source_id in result.sources if source_id in sources))
    fabricated = any(source_id not in sources for source_id in result.sources)
    if not fabricated and verified == result.sources:
        return result, False

    values = result.model_dump()
    values["sources"] = verified
    if fabricated and not verified:
        values["confidence"] = min(result.confidence, 60)
        if not values["missing_info"]:
            values["missing_info"].append(UNVERIFIED_CITATION_DETAIL)
    return DiagnosisResult.model_validate(values), fabricated
