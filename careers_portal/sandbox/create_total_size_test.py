
import secrets
import zipfile

output = "total_size_test.docx"

with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("[Content_Types].xml", "<Types/>")
    archive.writestr("word/document.xml", "<document/>")

    for i in range(1, 4):
        test_data = secrets.token_bytes(18 * 1024 * 1024)
        archive.writestr(
            f"word/test{i}.bin",
            test_data
        )

print("Total-size test archive created:", output)
print("Total uncompressed test data: 54 MB")
print("Configured maximum: 50 MB")
