
import json
import re
import zipfile
import uuid

from pathlib import Path
from posixpath import normpath, dirname, join
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET


# Input size limit
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

# ZIP package safety limits
MAX_ARCHIVE_ENTRIES = 2000
MAX_ENTRY_SIZE = 20 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_SIZE = 50 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100

# Components targeted for removal
UNSAFE_PREFIXES = (
    "word/embeddings/",
    "word/activex/",
    "customui/",
)

UNSAFE_FILES = {
    "word/vbaproject.bin",
    "word/vbadata.xml",
}

REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

ET.register_namespace("", CONTENT_NS)

# URL detection
URL_PATTERN = re.compile(rb"(?i)\b(?:https?://|www\.)[^\s<>\"']+")

WORD_TEXT_PATTERN = re.compile(
    rb"(<w:(?:t|instrText)\b[^>]*>)(.*?)(</w:(?:t|instrText)>)",
    re.DOTALL,
)


def strip_urls_from_word_xml(xml_data):
    """Remove URLs from Word text and field instruction elements."""

    removed_count = 0

    def clean_text_element(match):
        nonlocal removed_count

        text = match.group(2)
        cleaned, count = URL_PATTERN.subn(b"", text)
        removed_count += count

        return match.group(1) + cleaned + match.group(3)

    cleaned_xml = WORD_TEXT_PATTERN.sub(
        clean_text_element,
        xml_data
    )

    return cleaned_xml, removed_count


def is_unsafe_component(name):
    name = name.lower()

    return (
        name in UNSAFE_FILES
        or name.startswith(UNSAFE_PREFIXES)
    )


def sanitize_docx(input_file, output_dir):

    input_path = Path(input_file).resolve(strict=True)
    output_path = Path(output_dir).resolve()

    # Validate input file
    if not input_path.is_file():
        raise ValueError("Input must be a regular file.")

    if input_path.suffix.lower() != ".docx":
        raise ValueError("Only DOCX files are supported.")

    if input_path.stat().st_size == 0:
        raise ValueError("Input document is empty.")

    if input_path.stat().st_size > MAX_FILE_SIZE:
        raise ValueError("Input exceeds the 10 MB size limit.")

    if not zipfile.is_zipfile(input_path):
        raise ValueError("Invalid Office document package.")

    # Create output directory
    output_path.mkdir(parents=True, exist_ok=True)

    output_file = output_path / f"sanitized_{uuid.uuid4().hex}.docx"

    urls_found = False
    inline_urls_removed = 0
    external_hyperlinks_removed = 0

    word_xml_updates = {}

    with zipfile.ZipFile(input_path, "r") as source:

        infos = source.infolist()
        names = [info.filename for info in infos]

        # Limit archive entries
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise ValueError("Too many ZIP entries.")

        # Reject duplicate entries
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP entries are not allowed.")

        # Check required components
        if "[Content_Types].xml" not in names:
            raise ValueError("Missing content types information.")

        if "word/document.xml" not in names:
            raise ValueError("Missing main Word document.")

        # Identify unsafe components
        unsafe_names = {
            name for name in names
            if is_unsafe_component(name)
        }

        total_uncompressed_size = 0

        # Validate ZIP entries
        for info in infos:

            if info.flag_bits & 0x1:
                raise ValueError(
                    "Encrypted ZIP entries are not supported."
                )

            entry_path = Path(info.filename)
            path_to_check = info.filename.rstrip("/")

            if (
                entry_path.is_absolute()
                or ".." in entry_path.parts
                or "\\" in info.filename
                or "\x00" in info.filename
                or ":" in info.filename
                or not path_to_check
                or any(
                    part in {"", "."}
                    for part in path_to_check.split("/")
                )
            ):
                raise ValueError("Unsafe ZIP entry path detected.")

            unix_mode = (info.external_attr >> 16) & 0o170000

            if info.create_system == 3:
                if unix_mode not in (0, 0o100000, 0o040000):
                    raise ValueError(
                        "Symbolic links and special ZIP entries are not allowed."
                    )

            if info.file_size > MAX_ENTRY_SIZE:
                raise ValueError("ZIP entry exceeds the size limit.")

            total_uncompressed_size += info.file_size

            if info.file_size > 0:

                if info.compress_size == 0:
                    raise ValueError("Invalid ZIP compression size.")

                ratio = info.file_size / info.compress_size

                if ratio > MAX_COMPRESSION_RATIO:
                    raise ValueError(
                        "ZIP compression ratio is too high."
                    )

        if total_uncompressed_size > MAX_TOTAL_UNCOMPRESSED_SIZE:
            raise ValueError(
                "ZIP package exceeds the total size limit."
            )

        # Parse content types
        content_types = ET.fromstring(
            source.read("[Content_Types].xml")
        )

        # Detect macro-enabled content types
        macro_keywords = (
            "macroenabled",
            "vbaproject",
            "vbadata",
        )

        for element in content_types.iter():

            content_type = element.attrib.get(
                "ContentType", ""
            ).lower()

            if any(
                keyword in content_type
                for keyword in macro_keywords
            ):
                raise ValueError(
                    "Macro-enabled content detected."
                )

        # Remove unsafe content type declarations
        for element in list(content_types):

            part_name = element.attrib.get(
                "PartName", ""
            ).lstrip("/")

            if part_name and is_unsafe_component(part_name):
                content_types.remove(element)

        # Remove inline URLs from Word XML
        for name in names:

            if (
                name.startswith("word/")
                and name.lower().endswith(".xml")
                and not name.lower().endswith(".rels")
            ):

                original_xml = source.read(name)

                cleaned_xml, count = strip_urls_from_word_xml(
                    original_xml
                )

                if count:
                    urls_found = True
                    inline_urls_removed += count
                    word_xml_updates[name] = cleaned_xml

        # Inspect relationships
        relationship_updates = {}

        for name in names:

            if (
                name.lower().endswith(".rels")
                and name not in unsafe_names
            ):

                original_xml = source.read(name)

                try:
                    root = ET.fromstring(original_xml)

                except ET.ParseError as error:
                    raise ValueError(
                        f"Invalid relationship XML: {name}"
                    ) from error

                # Determine source directory
                if name == "_rels/.rels":
                    source_dir = ""

                else:
                    parts = name.split("/")

                    if len(parts) < 3 or parts[-2] != "_rels":
                        raise ValueError(
                            f"Invalid relationship path: {name}"
                        )

                    source_part = "/".join(
                        parts[:-2] + [parts[-1][:-5]]
                    )

                    source_dir = dirname(source_part)

                relationships_to_remove = []

                for relationship in root:

                    target = relationship.attrib.get(
                        "Target", ""
                    )

                    target_mode = relationship.attrib.get(
                        "TargetMode", ""
                    ).lower()

                    if not target:
                        continue

                    relationship_type = relationship.attrib.get(
                        "Type", ""
                    ).lower()

                    is_hyperlink = relationship_type.endswith(
                        "/hyperlink"
                    )

                    # Remove external hyperlinks
                    if target_mode == "external":

                        if is_hyperlink:
                            urls_found = True
                            external_hyperlinks_removed += 1
                            relationships_to_remove.append(
                                relationship
                            )

                        continue

                    parsed_target = urlsplit(target)

                    if parsed_target.scheme or parsed_target.netloc:

                        if is_hyperlink:
                            urls_found = True
                            external_hyperlinks_removed += 1
                            relationships_to_remove.append(
                                relationship
                            )

                        continue

                    decoded_target = unquote(parsed_target.path)

                    if decoded_target.startswith("/"):

                        resolved_target = normpath(
                            decoded_target.lstrip("/")
                        )

                    else:

                        resolved_target = normpath(
                            join(source_dir, decoded_target)
                        )

                    # Reject paths escaping package root
                    if (
                        resolved_target == ".."
                        or resolved_target.startswith("../")
                    ):
                        relationships_to_remove.append(
                            relationship
                        )
                        continue

                    # Remove relationships to unsafe components
                    if any(
                        resolved_target.lower() == unsafe.lower()
                        for unsafe in unsafe_names
                    ):
                        relationships_to_remove.append(
                            relationship
                        )

                # Update changed relationship files
                if relationships_to_remove:

                    for relationship in relationships_to_remove:
                        root.remove(relationship)

                    ET.register_namespace("", REL_NS)

                    relationship_updates[name] = ET.tostring(
                        root,
                        encoding="utf-8",
                        xml_declaration=True
                    )

                else:
                    relationship_updates[name] = original_xml

        # Rebuild DOCX package
        with zipfile.ZipFile(
            output_file,
            "x",
            zipfile.ZIP_DEFLATED
        ) as target:

            for name in names:

                if name in unsafe_names:
                    continue

                if name == "[Content_Types].xml":

                    ET.register_namespace("", CONTENT_NS)

                    data = ET.tostring(
                        content_types,
                        encoding="utf-8",
                        xml_declaration=True
                    )

                elif name in relationship_updates:
                    data = relationship_updates[name]

                elif name in word_xml_updates:
                    data = word_xml_updates[name]

                else:
                    data = source.read(name)

                target.writestr(name, data)

    # Verify reconstructed package
    with zipfile.ZipFile(output_file, "r") as result:

        if result.testzip() is not None:
            output_file.unlink(missing_ok=True)

            raise ValueError(
                "Reconstructed DOCX package is corrupted."
            )

        remaining = [
            name for name in result.namelist()
            if is_unsafe_component(name)
        ]

        if remaining:
            output_file.unlink(missing_ok=True)

            raise ValueError(
                "Unsafe components remain in output."
            )

    # Generate URL report
    report_file = output_file.with_suffix(".json")

    report = {
        "input_file": input_path.name,
        "urls_detected": urls_found,
        "inline_urls_removed": inline_urls_removed,
        "external_hyperlinks_removed": external_hyperlinks_removed,
    }

    with report_file.open("x", encoding="utf-8") as report_handle:
        json.dump(report, report_handle, indent=2)
        report_handle.write("\n")

    print(
        "URLs detected:",
        "Yes" if urls_found else "No"
    )

    print("Inline URLs removed:", inline_urls_removed)
    print("External hyperlinks removed:", external_hyperlinks_removed)
    print("URL report:", report_file)

    return output_file


if __name__ == "__main__":

    import sys

    if len(sys.argv) != 2:
        print("Usage: python sanitize_docx.py <input.docx>")
        sys.exit(1)

    try:

        result = sanitize_docx(
            sys.argv[1],
            "/workspace/output"
        )

        print("Sanitization successful:", result)

    except Exception as error:

        print("Sanitization failed:", error)
        sys.exit(1)
