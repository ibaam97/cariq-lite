const REVIEW_REASON_TEXT: Record<string, string> = {
  validation_failed: "The assistant couldn't produce a reliable answer.",
  low_confidence: "The assistant isn't confident about this diagnosis.",
  no_sources: 'Not backed by your manual.',
  fabricated_citation: "Some cited sources couldn't be verified and were removed.",
  step_forced: 'The assistant had to answer before it finished checking.',
  turn_forced: 'The assistant had to answer before it finished checking.',
  image_unreadable: "Your photo couldn't be analysed.",
  irrelevant_image: "Your photo doesn't seem to show a car problem.",
  low_image_confidence: 'Your photo was hard to read.',
  safety_escalated_by_filter: 'Marked safety-critical by a safety check.',
  judge_escalated: 'Marked safety-critical by a safety check.',
  judge_unavailable: "The safety check couldn't run — treat with caution.",
}

export function getReviewReasonText(reason: string): string {
  return REVIEW_REASON_TEXT[reason] ?? reason
}
