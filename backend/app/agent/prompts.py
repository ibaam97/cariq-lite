import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings

PROMPT_ROOT = Path(__file__).resolve().parents[2] / "prompts"
if not (PROMPT_ROOT / "diagnosis_v1.md").is_file():
    PROMPT_ROOT = Path(__file__).resolve().parents[3] / "prompts"
PROMPT_PLACEHOLDERS = {
    "diagnosis": (
        "{{car}}",
        "{{manual_status}}",
        "{{image_extraction}}",
        "{{turn_info}}",
    ),
    "image_extract": ("{{car}}",),
    "topic_check": (),
    "history_summary": (),
    "safety_judge": (
        "{{user_messages}}",
        "{{image_extraction}}",
        "{{result_json}}",
    ),
}
# Placeholders a later version may add. If present they must appear exactly once
# and are then required at render time (fail fast), so v1/v2 keep working.
OPTIONAL_PLACEHOLDERS = {
    "diagnosis": ("{{preferences}}",),
}


@dataclass(frozen=True)
class Prompt:
    version: str
    template: str
    sha256: str
    placeholders: tuple[str, ...]


def load_prompt(name: str) -> Prompt:
    match = re.fullmatch(
        r"(diagnosis|image_extract|safety_judge|topic_check|history_summary)"
        r"_(v[1-9]\d*)\.md",
        name,
    )
    if match is None:
        raise ValueError(f"Invalid prompt filename: {name}")
    path = PROMPT_ROOT / name
    if path.parent != PROMPT_ROOT or not path.is_file():
        raise FileNotFoundError(f"Prompt file not found: {name}")
    placeholders = PROMPT_PLACEHOLDERS[match.group(1)]
    template = path.read_text(encoding="utf-8")
    for placeholder in placeholders:
        if template.count(placeholder) != 1:
            raise ValueError(
                f"Prompt {name} must contain {placeholder} exactly once"
            )
    for placeholder in OPTIONAL_PLACEHOLDERS.get(match.group(1), ()):
        count = template.count(placeholder)
        if count > 1:
            raise ValueError(f"Prompt {name} must contain {placeholder} at most once")
        if count == 1:
            placeholders = (*placeholders, placeholder)
    return Prompt(
        version=match.group(2),
        template=template,
        sha256=hashlib.sha256(template.encode("utf-8")).hexdigest(),
        placeholders=placeholders,
    )


def render_prompt(prompt: Prompt, values: dict[str, str]) -> str:
    rendered = prompt.template
    for placeholder in prompt.placeholders:
        key = placeholder[2:-2]
        if key not in values:
            raise KeyError(f"Missing prompt value: {key}")
        rendered = rendered.replace(placeholder, values[key])
    return rendered


def load_diagnosis_prompt(version: str | None = None) -> Prompt:
    selected_version = version if version is not None else get_settings().diagnosis_prompt_version
    if re.fullmatch(r"v[1-9]\d*", selected_version) is None:
        raise ValueError(f"Invalid diagnosis prompt version: {selected_version}")
    return load_prompt(f"diagnosis_{selected_version}.md")


DIAGNOSIS_PROMPT = load_diagnosis_prompt()
