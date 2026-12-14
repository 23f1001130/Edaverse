import re
from urllib.parse import quote


def attachment_disposition(filename: str) -> str:
    """Content-Disposition for a user-supplied filename.

    HTTP headers are Latin-1, so a raw non-ASCII name (e.g. "données.csv")
    crashes the response. Send an ASCII fallback plus the RFC 5987 UTF-8 form.
    """
    name = (filename or "download").replace("\r", "").replace("\n", "")
    fallback = re.sub(r'[^\x20-\x7e]|["\\]', "_", name) or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"
