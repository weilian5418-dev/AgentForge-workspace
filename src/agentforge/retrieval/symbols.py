"""Symbol extraction — Python via ast; Tree-sitter only when grammar registered (D14-08)."""

from __future__ import annotations

import ast
from typing import Any

from agentforge.retrieval.offsets import build_offset_map
from agentforge.retrieval.registry import SymbolExtractResult, SymbolRecord

PYTHON_EXTRACTOR_VERSION = "python-ast-v1"
MAX_SOURCE_BYTES = 1 * 1024 * 1024
MAX_AST_NODES = 50_000


def _count_nodes(node: ast.AST, limit: int) -> int:
    count = 0
    stack: list[ast.AST] = [node]
    while stack:
        current = stack.pop()
        count += 1
        if count > limit:
            return count
        stack.extend(ast.iter_child_nodes(current))
    return count


def _line_byte_range(raw: bytes, start_line: int, end_line: int) -> tuple[int | None, int | None]:
    try:
        offsets = build_offset_map(raw)
        start, end = offsets.byte_range_for_lines(start_line, end_line)
        return start, end
    except (ValueError, UnicodeDecodeError):
        return None, None


class PythonSymbolExtractor:
    language = "python"
    extractor_version = PYTHON_EXTRACTOR_VERSION

    def extract(self, raw: bytes, *, encoding: str = "utf-8") -> SymbolExtractResult:
        if len(raw) > MAX_SOURCE_BYTES:
            return SymbolExtractResult(
                language=self.language,
                extractor_version=self.extractor_version,
                parse_status="blocked",
                symbols=(),
                reason_code="source_too_large",
                quality="unavailable",
            )
        if encoding.casefold() not in {"utf-8", "utf8"}:
            return SymbolExtractResult(
                language=self.language,
                extractor_version=self.extractor_version,
                parse_status="unavailable",
                symbols=(),
                reason_code="encoding_not_registered",
                quality="unavailable",
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return SymbolExtractResult(
                language=self.language,
                extractor_version=self.extractor_version,
                parse_status="unavailable",
                symbols=(),
                reason_code="utf8_decode_failed",
                quality="text_only",
            )

        try:
            tree = ast.parse(text)
        except SyntaxError:
            return SymbolExtractResult(
                language=self.language,
                extractor_version=self.extractor_version,
                parse_status="syntax_error",
                symbols=(),
                reason_code="syntax_error",
                quality="text_only",
            )

        if _count_nodes(tree, MAX_AST_NODES) > MAX_AST_NODES:
            return SymbolExtractResult(
                language=self.language,
                extractor_version=self.extractor_version,
                parse_status="blocked",
                symbols=(),
                reason_code="ast_node_limit",
                quality="partial",
            )

        symbols: list[SymbolRecord] = []

        def walk(node: ast.AST, parent_key: str | None) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(node, ast.ClassDef) else "function"
                start_line = int(node.lineno)
                end_line = int(getattr(node, "end_lineno", None) or start_line)
                key = f"{parent_key}.{node.name}" if parent_key else node.name
                start_b, end_b = _line_byte_range(raw, start_line, end_line)
                symbols.append(
                    SymbolRecord(
                        symbol_key=key,
                        name=node.name,
                        kind=kind,
                        parent_symbol_key=parent_key,
                        start_line=start_line,
                        end_line=end_line,
                        start_byte=start_b,
                        end_byte=end_b,
                    )
                )
                for body_stmt in node.body:
                    walk(body_stmt, key)
                return
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    name = alias.asname or alias.name
                    start_line = int(node.lineno)
                    end_line = int(getattr(node, "end_lineno", None) or start_line)
                    start_b, end_b = _line_byte_range(raw, start_line, end_line)
                    symbols.append(
                        SymbolRecord(
                            symbol_key=f"import:{name}",
                            name=name,
                            kind="import",
                            parent_symbol_key=parent_key,
                            start_line=start_line,
                            end_line=end_line,
                            start_byte=start_b,
                            end_byte=end_b,
                        )
                    )
                return
            for nested in ast.iter_child_nodes(node):
                walk(nested, parent_key)

        walk(tree, None)
        return SymbolExtractResult(
            language=self.language,
            extractor_version=self.extractor_version,
            parse_status="ok",
            symbols=tuple(symbols),
            quality="complete",
        )


class TreeSitterExtractor:
    """Placeholder until a locked grammar wheel is registered and tested."""

    def __init__(self, language: str) -> None:
        self.language = language
        self.extractor_version = f"tree-sitter-{language}-pending"

    def extract(self, raw: bytes, *, encoding: str = "utf-8") -> SymbolExtractResult:
        _ = raw, encoding
        return SymbolExtractResult(
            language=self.language,
            extractor_version=self.extractor_version,
            parse_status="unavailable",
            symbols=(),
            reason_code="grammar_not_installed",
            quality="unavailable",
        )


def extract_symbols_for_path(
    relative_path: str,
    raw: bytes,
    *,
    registry: Any | None = None,
) -> SymbolExtractResult:
    from agentforge.retrieval.registry import default_parser_registry

    reg = registry or default_parser_registry()
    lower = relative_path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
    if lower.endswith(".py"):
        language = "python"
    elif lower.endswith((".js", ".mjs", ".cjs")):
        language = "javascript"
    elif lower.endswith((".ts", ".tsx")):
        language = "typescript"
    else:
        return SymbolExtractResult(
            language="unknown",
            extractor_version="none",
            parse_status="unavailable",
            symbols=(),
            reason_code="language_not_registered",
            quality="text_only",
        )
    cap = reg.capability(language)
    if cap.status == "unavailable":
        return SymbolExtractResult(
            language=language,
            extractor_version=cap.extractor_version,
            parse_status="unavailable",
            symbols=(),
            reason_code=cap.reason_code or "unavailable",
            quality="unavailable",
        )
    extractor = reg.get(language)
    if extractor is None:
        return SymbolExtractResult(
            language=language,
            extractor_version="none",
            parse_status="unavailable",
            symbols=(),
            reason_code="extractor_missing",
            quality="unavailable",
        )
    return extractor.extract(raw)
