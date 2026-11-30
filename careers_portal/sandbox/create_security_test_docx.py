
import zipfile
from pathlib import Path

source = Path("rich_test_document.docx")
target = Path("security_test_document.docx")

dummy_components = {
    "word/embeddings/test_object.bin":
        b"HARMLESS TEST EMBEDDED OBJECT",
    "word/activex/test_control.bin":
        b"HARMLESS TEST ACTIVEX COMPONENT",
    "customUI/test_ui.xml":
        b"<customUI>HARMLESS TEST</customUI>",
    "word/vbaProject.bin":
        b"HARMLESS TEST VBA MARKER",
    "word/vbaData.xml":
        b"HARMLESS TEST VBA DATA",
}

with zipfile.ZipFile(source, "r") as original:
    with zipfile.ZipFile(
        target, "w", zipfile.ZIP_DEFLATED
    ) as test_docx:

        for item in original.infolist():
            test_docx.writestr(
                item,
                original.read(item.filename)
            )

        for name, content in dummy_components.items():
            test_docx.writestr(name, content)

print("Security test DOCX created:", target)
print("Dummy components added:", len(dummy_components))
