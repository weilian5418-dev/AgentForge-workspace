"""Byte / line / extracted-text offset maps (D14-05)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OffsetMap:
    """Maps extracted UTF-8 text indices back to original byte offsets.

    For UTF-8 primary profile, extracted text is the decoded original, so
    character indices equal Unicode codepoint indices and line breaks follow
    the original \\n / \\r\\n boundaries recorded in line_starts.
    """

    encoding: str
    byte_length: int
    text_length: int
    line_starts: tuple[int, ...]  # byte offset of each 1-based line start
    # Parallel arrays: extracted char index -> original byte index
    char_to_byte: tuple[int, ...]

    def line_for_byte(self, byte_offset: int) -> int:
        if byte_offset < 0 or byte_offset > self.byte_length:
            raise ValueError("byte_offset out of range")
        lo, hi = 0, len(self.line_starts) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if self.line_starts[mid] <= byte_offset:
                lo = mid + 1
            else:
                hi = mid - 1
        return max(1, hi + 1)

    def byte_range_for_lines(self, start_line: int, end_line: int) -> tuple[int, int]:
        if start_line < 1 or end_line < start_line:
            raise ValueError("invalid line range")
        if start_line > len(self.line_starts):
            raise ValueError("start_line beyond content")
        start = self.line_starts[start_line - 1]
        if end_line >= len(self.line_starts):
            end = self.byte_length
        else:
            end = self.line_starts[end_line]
        return start, end

    def bytes_for_chars(self, start_char: int, end_char: int) -> tuple[int, int]:
        if start_char < 0 or end_char < start_char or end_char > self.text_length:
            raise ValueError("char range out of bounds")
        if not self.char_to_byte:
            return 0, 0
        start = (
            self.char_to_byte[start_char]
            if start_char < len(self.char_to_byte)
            else self.byte_length
        )
        if end_char >= len(self.char_to_byte):
            end = self.byte_length
        else:
            end = self.char_to_byte[end_char]
        return start, end


def build_offset_map(raw: bytes, *, encoding: str = "utf-8") -> OffsetMap:
    if encoding.casefold() not in {"utf-8", "utf8"}:
        raise ValueError(f"encoding not registered for offsets: {encoding}")
    text = raw.decode("utf-8")  # strict — no errors=replace
    line_starts: list[int] = [0]
    i = 0
    while i < len(raw):
        if raw[i] == 0x0A:  # \n
            line_starts.append(i + 1)
            i += 1
            continue
        if raw[i] == 0x0D:  # \r
            if i + 1 < len(raw) and raw[i + 1] == 0x0A:
                i += 2
                line_starts.append(i)
            else:
                i += 1
                line_starts.append(i)
            continue
        i += 1

    char_to_byte: list[int] = []
    byte_i = 0
    for _ch in text:
        char_to_byte.append(byte_i)
        # Advance one UTF-8 codepoint in raw.
        if byte_i >= len(raw):
            break
        lead = raw[byte_i]
        if lead < 0x80:
            byte_i += 1
        elif lead < 0xE0:
            byte_i += 2
        elif lead < 0xF0:
            byte_i += 3
        else:
            byte_i += 4
    return OffsetMap(
        encoding="utf-8",
        byte_length=len(raw),
        text_length=len(text),
        line_starts=tuple(line_starts),
        char_to_byte=tuple(char_to_byte),
    )
