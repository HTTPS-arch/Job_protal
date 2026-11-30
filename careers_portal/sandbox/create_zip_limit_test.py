
import zipfile

output = "too_many_entries.docx"

with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("[Content_Types].xml", "<Types/>")
    archive.writestr("word/document.xml", "<document/>")

    for i in range(2000):
        archive.writestr(
            f"test/file_{i}.txt",
            "harmless test data"
        )

print("ZIP limit test archive created:", output)
print("Total entries: 2002")
