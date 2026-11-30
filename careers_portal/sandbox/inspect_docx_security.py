
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

SUSPICIOUS_PREFIXES = (
    "word/embeddings/",
    "word/activex/",
    "customui/",
)

SUSPICIOUS_FILES = {
    "word/vbaproject.bin",
}

RELATIONSHIP_NAMESPACE = {
    "r": "http://schemas.openxmlformats.org/package/2006/relationships"
}


def inspect_docx(document_path):
    document = Path(document_path)

    if not document.is_file():
        raise FileNotFoundError("DOCX file not found.")

    if not zipfile.is_zipfile(document):
        raise ValueError("File is not a valid ZIP-based DOCX package.")

    findings = []
    custom_xml = []

    with zipfile.ZipFile(document, "r") as archive:
        for name in archive.namelist():
            normalized = name.lower()

            if normalized in SUSPICIOUS_FILES:
                findings.append(f"VBA macro component: {name}")

            if normalized.startswith(SUSPICIOUS_PREFIXES):
                findings.append(f"Embedded component: {name}")

            if normalized.startswith("customxml/"):
                custom_xml.append(name)

            if normalized.endswith(".rels"):
                try:
                    root = ET.fromstring(archive.read(name))

                    for relationship in root.findall(
                        "r:Relationship",
                        RELATIONSHIP_NAMESPACE
                    ):
                        if relationship.get(
                            "TargetMode", ""
                        ).lower() == "external":
                            findings.append(
                                f"External relationship in {name}: "
                                f"{relationship.get('Target')}"
                            )

                except ET.ParseError:
                    findings.append(
                        f"Invalid relationship XML: {name}"
                    )

    print("Document:", document.name)

    print("\nCustom XML components:")
    if custom_xml:
        for item in custom_xml:
            print("-", item)
    else:
        print("None found.")

    print("\nSecurity findings:")
    if findings:
        for finding in findings:
            print("-", finding)
    else:
        print("No configured suspicious components detected.")

    return findings


if __name__ == "__main__":
    inspect_docx("/workspace/rich_test_document.docx")
