"""PPTX ZIP / OPC package preflight (D13-05)."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import defusedxml.ElementTree as Det  # type: ignore[import-untyped]

MAX_ENTRIES = 4000
MAX_ENTRY_BYTES = 16 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_COMPRESS_RATIO = 100.0
FORBIDDEN_SUFFIXES = (
    ".vbaProject.bin",
    ".bin",
)
FORBIDDEN_CONTENT_TYPES = (
    "application/vnd.ms-office.vbaProject",
    "application/vnd.ms-office.activeX",
)
EXTERNAL_REL_MODES = {"External"}


@dataclass
class PackageFinding:
    code: str
    message: str
    part: str | None = None


@dataclass
class PptxPackageReport:
    status: str  # passed | failed | blocked
    entry_count: int = 0
    uncompressed_bytes: int = 0
    parts: list[str] = field(default_factory=list)
    relationships: list[tuple[str, str, str]] = field(default_factory=list)
    findings: list[PackageFinding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "passed"


def _fail(report: PptxPackageReport, code: str, message: str, part: str | None = None) -> None:
    report.findings.append(PackageFinding(code=code, message=message, part=part))
    if report.status != "blocked":
        report.status = "failed"


def _block(report: PptxPackageReport, code: str, message: str, part: str | None = None) -> None:
    report.findings.append(PackageFinding(code=code, message=message, part=part))
    report.status = "blocked"


def _local(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _read_bounded(zf: zipfile.ZipFile, name: str, report: PptxPackageReport) -> bytes | None:
    """Read a ZIP entry with the same per-entry budget used during preflight (R09)."""
    try:
        info = zf.getinfo(name)
    except KeyError:
        _fail(report, "pptx_missing_required_part", f"Missing part: {name}", name)
        return None
    if info.file_size > MAX_ENTRY_BYTES:
        _block(report, "pptx_entry_too_large", f"Entry too large: {name}", name)
        return None
    try:
        with zf.open(info, "r") as handle:
            chunks: list[bytes] = []
            read = 0
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                read += len(chunk)
                if read > MAX_ENTRY_BYTES:
                    _block(report, "pptx_entry_too_large", f"Read exceeded budget: {name}", name)
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
    except Exception as exc:  # noqa: BLE001
        _fail(report, "pptx_entry_unreadable", f"{name}: {type(exc).__name__}", name)
        return None


def inspect_pptx_package(data: bytes) -> PptxPackageReport:
    report = PptxPackageReport(status="passed")
    if len(data) > MAX_UNCOMPRESSED_BYTES:
        _block(report, "pptx_package_too_large", "PPTX bytes exceed budget")
        return report
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        _fail(report, "pptx_bad_zip", "Not a valid ZIP/PPTX package")
        return report

    with zf:
        infos = zf.infolist()
        report.entry_count = len(infos)
        if len(infos) == 0:
            _fail(report, "pptx_empty_package", "PPTX ZIP has no entries")
            return report
        if len(infos) > MAX_ENTRIES:
            _block(report, "pptx_too_many_entries", f"ZIP has {len(infos)} entries")
            return report
        names = set(zf.namelist())
        required = ("[Content_Types].xml", "ppt/presentation.xml", "_rels/.rels")
        for req in required:
            if req not in names:
                _fail(report, "pptx_missing_required_part", f"Missing required part: {req}", req)
        folded: set[str] = set()
        total = 0
        for info in infos:
            name = info.filename
            if "\\" in name or "\x00" in name or name.startswith("/") or name.startswith("\\"):
                _fail(report, "pptx_path_escape", f"Unsafe ZIP path: {name}", name)
                continue
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                _fail(report, "pptx_path_escape", f"Path escapes package: {name}", name)
                continue
            key = name.casefold()
            if key in folded:
                _fail(report, "pptx_duplicate_path", f"Duplicate ZIP path: {name}", name)
            folded.add(key)
            if info.file_size > MAX_ENTRY_BYTES:
                _block(report, "pptx_entry_too_large", f"Entry too large: {name}", name)
                continue
            if info.flag_bits & 0x1:
                _block(report, "pptx_encrypted_zip", f"Encrypted entry: {name}", name)
                continue
            if (
                info.compress_size > 0
                and info.file_size / max(info.compress_size, 1) > MAX_COMPRESS_RATIO
            ):
                _block(report, "pptx_compress_bomb", f"Suspicious compression ratio: {name}", name)
                continue
            total += info.file_size
            if total > MAX_UNCOMPRESSED_BYTES:
                _block(report, "pptx_zip_budget_exceeded", "Uncompressed size exceeds budget")
                return report
            lower = name.casefold()
            if lower.endswith((".vbaproject.bin",)) or "/vbaproject" in lower:
                _fail(report, "pptx_macro_forbidden", f"Macros are not permitted: {name}", name)
            if lower.endswith(".bin") and "media" not in lower:
                # OLE/activeX style binaries outside media
                if "activex" in lower or "oleobject" in lower:
                    _fail(report, "pptx_ole_forbidden", f"OLE/ActiveX part forbidden: {name}", name)
            report.parts.append(name)

            # Bound actual read
            try:
                with zf.open(info, "r") as handle:
                    read = 0
                    while True:
                        chunk = handle.read(64 * 1024)
                        if not chunk:
                            break
                        read += len(chunk)
                        if read > MAX_ENTRY_BYTES:
                            _block(
                                report,
                                "pptx_entry_too_large",
                                f"Read exceeded budget: {name}",
                                name,
                            )
                            break
            except Exception as exc:  # noqa: BLE001
                _fail(report, "pptx_entry_unreadable", f"{name}: {type(exc).__name__}", name)

        report.uncompressed_bytes = total

        # Content types — require OPC Types root and presentation override (R09).
        try:
            if "[Content_Types].xml" not in names:
                _fail(report, "pptx_missing_required_part", "Missing [Content_Types].xml")
            else:
                raw = _read_bounded(zf, "[Content_Types].xml", report)
                if raw is not None:
                    root = Det.fromstring(raw)
                    local = _local(root.tag)
                    if local != "Types":
                        _fail(
                            report,
                            "pptx_content_types_invalid",
                            f"Content_Types root must be Types, got {local}",
                            "[Content_Types].xml",
                        )
                    has_presentation_type = False
                    for node in root.iter():
                        content_type = node.attrib.get("ContentType") or node.attrib.get(
                            "contentType"
                        )
                        if not content_type:
                            continue
                        if content_type in FORBIDDEN_CONTENT_TYPES:
                            _fail(
                                report,
                                "pptx_forbidden_content_type",
                                f"Forbidden content type: {content_type}",
                            )
                        if "presentationml.presentation" in content_type:
                            has_presentation_type = True
                    if not has_presentation_type:
                        _fail(
                            report,
                            "pptx_content_types_incomplete",
                            "Content_Types missing presentation Override/Default",
                            "[Content_Types].xml",
                        )
        except Exception as exc:  # noqa: BLE001
            _fail(report, "pptx_content_types_invalid", f"Content_Types parse failed: {exc}")

        # Root package relationship must point at an officeDocument part (R09).
        office_doc_target: str | None = None
        if "_rels/.rels" in names:
            raw_root_rels = _read_bounded(zf, "_rels/.rels", report)
            if raw_root_rels is not None:
                try:
                    root_rels = Det.fromstring(raw_root_rels)
                    for rel in root_rels.iter():
                        if _local(rel.tag) != "Relationship":
                            continue
                        rel_type = rel.attrib.get("Type", "")
                        target = rel.attrib.get("Target", "")
                        if rel_type.endswith("/officeDocument") or "officeDocument" in rel_type:
                            office_doc_target = target.lstrip("/")
                            break
                except Exception as exc:  # noqa: BLE001
                    _fail(report, "pptx_rels_invalid", f"Invalid root relationships: {exc}")
        if not office_doc_target:
            _fail(
                report,
                "pptx_missing_office_document",
                "Root package lacks officeDocument relationship",
                "_rels/.rels",
            )
        elif office_doc_target not in names:
            _fail(
                report,
                "pptx_dangling_relationship",
                f"officeDocument target missing: {office_doc_target}",
                "_rels/.rels",
            )

        # presentation.xml must be PresentationML (R09).
        if "ppt/presentation.xml" in names:
            raw_pres = _read_bounded(zf, "ppt/presentation.xml", report)
            if raw_pres is not None:
                try:
                    pres_root = Det.fromstring(raw_pres)
                    if _local(pres_root.tag) != "presentation":
                        _fail(
                            report,
                            "pptx_presentation_invalid",
                            f"presentation root must be presentation, got {_local(pres_root.tag)}",
                            "ppt/presentation.xml",
                        )
                    elif "presentationml" not in (pres_root.tag or ""):
                        _fail(
                            report,
                            "pptx_presentation_namespace",
                            "presentation root missing PresentationML namespace",
                            "ppt/presentation.xml",
                        )
                except Exception as exc:  # noqa: BLE001
                    _fail(
                        report,
                        "pptx_presentation_invalid",
                        f"presentation.xml parse failed: {exc}",
                        "ppt/presentation.xml",
                    )

        seen_rel_ids: dict[str, set[str]] = {}
        for name in zf.namelist():
            if not name.endswith(".rels"):
                continue
            try:
                raw_rels = zf.read(name)
                if len(raw_rels) > MAX_ENTRY_BYTES:
                    _block(report, "pptx_entry_too_large", f"Rels too large: {name}", name)
                    continue
                root = Det.fromstring(raw_rels)
            except Exception as exc:  # noqa: BLE001
                _fail(report, "pptx_rels_invalid", f"Invalid relationships: {name}: {exc}", name)
                continue
            ids = seen_rel_ids.setdefault(name, set())
            # Resolve relative to the part that owns this .rels file.
            # ppt/_rels/presentation.xml.rels → base dir ppt/
            rels_path = PurePosixPath(name)
            if rels_path.name.endswith(".rels") and rels_path.parent.name == "_rels":
                base_dir = rels_path.parent.parent
            else:
                base_dir = rels_path.parent
            for rel in root.iter():
                if not rel.tag.endswith("Relationship"):
                    continue
                target = rel.attrib.get("Target", "")
                mode = rel.attrib.get("TargetMode", "Internal")
                rel_type = rel.attrib.get("Type", "")
                rel_id = rel.attrib.get("Id", "")
                report.relationships.append((name, rel_type, target))
                if rel_id:
                    if rel_id in ids:
                        _fail(
                            report,
                            "pptx_duplicate_relationship_id",
                            f"Duplicate relationship Id={rel_id}",
                            name,
                        )
                    ids.add(rel_id)
                if mode in EXTERNAL_REL_MODES:
                    _fail(
                        report,
                        "pptx_external_relationship",
                        f"External relationship forbidden: {target}",
                        name,
                    )
                    continue
                if target.lower().startswith(("http://", "https://", "file:", "javascript:")):
                    _fail(
                        report,
                        "pptx_external_target",
                        f"External target forbidden: {target}",
                        name,
                    )
                    continue
                # Internal targets must resolve to an existing package part (F12).
                # Relative `../` within the package is normal OPC; escaping the
                # package root is not.
                if not target or target.startswith("#"):
                    continue
                parts: list[str] = list(PurePosixPath(base_dir).parts)
                escaped = False
                for part in PurePosixPath(target).parts:
                    if part in {"", "."}:
                        continue
                    if part == "..":
                        if not parts:
                            escaped = True
                            break
                        parts.pop()
                        continue
                    parts.append(part)
                if escaped:
                    _fail(
                        report,
                        "pptx_path_escape",
                        f"Relationship target escapes package: {target}",
                        name,
                    )
                    continue
                normalized = "/".join(parts)
                candidates = {normalized, normalized.lstrip("./")}
                if not any(c in names for c in candidates):
                    _fail(
                        report,
                        "pptx_dangling_relationship",
                        f"Internal relationship target missing: {target}",
                        name,
                    )

    if report.findings and report.status == "passed":
        report.status = "failed"
    return report
