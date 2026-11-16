import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

PROMPT_ROOT = Path(__file__).resolve().parents[2] / "prompts"
if not (PROMPT_ROOT / "diagnosis_v1.md").is_file():
    PROMPT_ROOT = Path(__file__).resolve().parents[3] / "prompts"
PROMPT_PLACEHOLDERS = {
    "diagnosis_v1.md": (
        "{{car}}",
        "{{manual_status}}",
        "{{image_extraction}}",
        "{{turn_info}}",
    ),
    "image_extract_v1.md": ("{{car}}",),
    "safety_judge_v1.md": (
        "{{user_messages}}",
        "{{image_extraction}}",
        "{{result_json}}",
    ),
}


@dataclass(frozen=True)
class Prompt:
    version: str
    template: str
    sha256: str
    placeholders: tuple[str, ...]


def load_prompt(name: str) -> Prompt:
    path = PROMPT_ROOT / name
    if path.parent != PROMPT_ROOT or not path.is_file():
        raise FileNotFoundError(f"Prompt file not found: {name}")
    try:
        placeholders = PROMPT_PLACEHOLDERS[name]
    except KeyError:
        raise ValueError(f"No placeholder contract is registered for prompt: {name}") from None
    template = path.read_text(encoding="utf-8")
    for placeholder in placeholders:
        if template.count(placeholder) != 1:
            raise ValueError(
                f"Prompt {name} must contain {placeholder} exactly once"
            )
    version_match = re.search(r"_v(\d+)\.md$", path.name)
    if version_match is None:
        raise ValueError(f"Prompt filename must use a version suffix: {name}")
    return Prompt(
        version=f"v{version_match.group(1)}",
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


DIAGNOSIS_PROMPT = load_prompt("diagnosis_v1.md")
