import logging
import re

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[CLE_PRIVEE_MASQUEE]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1[MASQUE]"),
    (re.compile(r"\bsk-(?:svcacct|proj|live)-[A-Za-z0-9_\-]{12,}"), "[OPENAI_KEY_MASQUEE]"),
    (re.compile(r"\bEAA[A-Za-z0-9]{20,}"), "[META_TOKEN_MASQUE]"),
    (re.compile(r"((?:password|passwd|secret|api[_-]?key|private_key|token|authorization)\s*[=:]\s*['\"]?)([^'\"\s,&;]+)", re.IGNORECASE), r"\1[MASQUE]"),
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
