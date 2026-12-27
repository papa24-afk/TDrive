from typing import Optional


def parse_range(header: Optional[str], size: int) -> Optional[tuple[int, int]]:
    """Returns (start, end) inclusive, None when there is no usable range, raises ValueError when unsatisfiable."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    spec = header[6:].strip()
    start_s, _, end_s = spec.partition("-")
    try:
        if start_s == "":
            length = int(end_s)
            if length <= 0:
                raise ValueError
            return max(0, size - length), size - 1
        start = int(start_s)
        end = int(end_s) if end_s else size - 1
    except ValueError:
        raise ValueError("bad range") from None
    if start >= size or end < start:
        raise ValueError("unsatisfiable")
    return start, min(end, size - 1)
