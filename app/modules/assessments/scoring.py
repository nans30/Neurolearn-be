"""Deterministic objective quiz scorer and explicit-rubric open-ended scorer."""

import re
from dataclasses import dataclass
from typing import Any

WORD_RE = re.compile(r"[a-z0-9]{3,}", re.IGNORECASE)
RUBRIC_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "are",
    "was",
    "were",
    "have",
    "has",
    "not",
    "but",
    "can",
    "will",
    "into",
    "using",
    "used",
    "about",
    "your",
    "explain",
    "describe",
    "based",
    "source",
    "concept",
    "answer",
}


@dataclass(slots=True)
class GradedAnswerResult:
    is_correct: bool
    points_earned: float
    points_possible: float
    feedback: str
    grading_method: str


def _norm_str(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _extract_keywords(text: str) -> set[str]:
    return {w.lower() for w in WORD_RE.findall(text) if w.lower() not in RUBRIC_STOPWORDS}


def score_question(
    *,
    question_type: str,
    correct_answer: Any,
    submitted_answer: Any,
    points: float,
    rubric: str | None = None,
    explanation: str | None = None,
) -> GradedAnswerResult:
    """Deterministically evaluate objective questions and rubric-grade open-ended responses."""
    if submitted_answer is None or (
        isinstance(submitted_answer, str) and not submitted_answer.strip()
    ):
        return GradedAnswerResult(
            is_correct=False,
            points_earned=0.0,
            points_possible=points,
            feedback="No answer submitted.",
            grading_method="deterministic",
        )

    if question_type in {"multiple_choice", "true_false", "fill_blank"}:
        expected = _norm_str(correct_answer)
        actual = _norm_str(submitted_answer)
        is_right = actual == expected
        return GradedAnswerResult(
            is_correct=is_right,
            points_earned=points if is_right else 0.0,
            points_possible=points,
            feedback=(
                "Correct."
                if is_right
                else f"Incorrect. Expected '{correct_answer}'."
                + (f" {explanation}" if explanation else "")
            ),
            grading_method="deterministic",
        )

    if question_type == "multiple_select":
        expected_set = (
            {_norm_str(v) for v in correct_answer}
            if isinstance(correct_answer, list)
            else {_norm_str(correct_answer)}
        )
        actual_set = (
            {_norm_str(v) for v in submitted_answer}
            if isinstance(submitted_answer, list)
            else {_norm_str(submitted_answer)}
        )
        is_right = actual_set == expected_set
        return GradedAnswerResult(
            is_correct=is_right,
            points_earned=points if is_right else 0.0,
            points_possible=points,
            feedback=(
                "Correct — all required selections matched."
                if is_right
                else f"Expected selections: {sorted(expected_set)}."
            ),
            grading_method="deterministic",
        )

    # Open-ended (short_answer / essay): explicit keyword-rubric deterministic scoring
    rubric_source = f"{rubric or ''} {correct_answer or ''}".strip()
    expected_terms = _extract_keywords(rubric_source)
    submitted_terms = _extract_keywords(str(submitted_answer))

    if not expected_terms:
        has_substance = len(str(submitted_answer).split()) >= 5
        return GradedAnswerResult(
            is_correct=has_substance,
            points_earned=points if has_substance else 0.0,
            points_possible=points,
            feedback="Evaluated against open-response completeness criteria.",
            grading_method="rubric_keyword",
        )

    matched = expected_terms.intersection(submitted_terms)
    coverage = len(matched) / len(expected_terms)
    earned = round(points * min(1.0, coverage / 0.65), 2) if coverage >= 0.25 else 0.0
    is_right = coverage >= 0.5
    return GradedAnswerResult(
        is_correct=is_right,
        points_earned=earned,
        points_possible=points,
        feedback=(
            f"Rubric keyword coverage: {round(coverage * 100)}% "
            f"({len(matched)}/{len(expected_terms)} rubric concepts matched)."
        ),
        grading_method="rubric_keyword",
    )
