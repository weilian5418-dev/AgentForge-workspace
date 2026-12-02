"""Extractor / parser capability registry (D14-08)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from agentforge.driver.binding import sha256_hex


@dataclass(frozen=True)
class ParserCapability:
    language: str
    grammar_version: str | None
    extractor_version: str
    status: str  # supported | unavailable | partial
    reason_code: str | None = None


class SymbolExtractor(Protocol):
    language: str
    extractor_version: str

    def extract(self, raw: bytes, *, encoding: str = "utf-8") -> SymbolExtractResult: ...


# Forward type for Protocol; concrete in symbols.py
@dataclass(frozen=True)
class SymbolRecord:
    symbol_key: str
    name: str
    kind: str
    parent_symbol_key: str | None
    start_line: int
    end_line: int
    start_byte: int | None
    end_byte: int | None


@dataclass(frozen=True)
class SymbolExtractResult:
    language: str
    extractor_version: str
    parse_status: str  # ok | syntax_error | unavailable | blocked
    symbols: tuple[SymbolRecord, ...]
    reason_code: str | None = None
    quality: str = "complete"


class ParserRegistry:
    def __init__(self) -> None:
        self._extractors: dict[str, SymbolExtractor] = {}
        self._capabilities: dict[str, ParserCapability] = {}

    def register(
        self,
        language: str,
        extractor: SymbolExtractor,
        *,
        grammar_version: str | None = None,
        status: str = "supported",
        reason_code: str | None = None,
    ) -> None:
        self._extractors[language] = extractor
        self._capabilities[language] = ParserCapability(
            language=language,
            grammar_version=grammar_version,
            extractor_version=extractor.extractor_version,
            status=status,
            reason_code=reason_code,
        )

    def get(self, language: str) -> SymbolExtractor | None:
        return self._extractors.get(language)

    def capability(self, language: str) -> ParserCapability:
        cap = self._capabilities.get(language)
        if cap is None:
            return ParserCapability(
                language=language,
                grammar_version=None,
                extractor_version="none",
                status="unavailable",
                reason_code="language_not_registered",
            )
        return cap

    def profile_hash(self) -> str:
        payload = {
            lang: {
                "grammar": cap.grammar_version,
                "extractor": cap.extractor_version,
                "status": cap.status,
            }
            for lang, cap in sorted(self._capabilities.items())
        }
        return sha256_hex(payload)


def default_parser_registry() -> ParserRegistry:
    from agentforge.retrieval.symbols import (
        PythonSymbolExtractor,
        TreeSitterExtractor,
    )

    registry = ParserRegistry()
    registry.register(
        "python", PythonSymbolExtractor(), grammar_version="stdlib-ast", status="supported"
    )
    # JS/TS: declare unavailable until locked grammar wheels are installed and tested.
    for lang in ("javascript", "typescript"):
        registry.register(
            lang,
            TreeSitterExtractor(language=lang),
            grammar_version=None,
            status="unavailable",
            reason_code="grammar_not_installed",
        )
    return registry
