import logging
import re

SECRET_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1[MASQUE]"),
    (re.compile(r"((?:password|passwd|secret|api[_-]?key|token|authorization)\s*[=:]\s*['\"]?)([^'\"\s,&;]+)", re.IGNORECASE), r"\1[MASQUE]"),
]


def redact_secrets(text: str) -> str:
    if not text:
        return text
    out = str(text)
    for pattern, repl in SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


class SecretRedactionFilter(logging.Filter):
    """Filtre de journalisation garantissant qu'aucun secret/token n'apparaît dans les logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
            record.msg = redact_secrets(formatted)
            record.args = None
        except Exception:
            if isinstance(record.msg, str):
                record.msg = redact_secrets(record.msg)
        return True
