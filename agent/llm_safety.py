import re


_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_TAGS = re.compile(r"<[^>]*>")


def sanitize_untrusted_text(value: object, max_length: int = 4000) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = _CONTROL_CHARS.sub(" ", value)
    return cleaned.replace("<", "‹").replace(">", "›").strip()[:max_length]


def sanitize_model_text(value: object, max_length: int = 1000) -> str:
    return _HTML_TAGS.sub("", sanitize_untrusted_text(value, max_length)).strip()
