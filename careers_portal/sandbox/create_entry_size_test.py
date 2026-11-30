
import zipfile

output = "large_entry_test.docx"

# Create a harmless 21 MB test entry
test_data = b"A" * (21 * 1024 * 1024)

with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("[Content_Types].xml", "<Types/>")
    archive.writestr("word/document.xml", "<document/>")
    archive.writestr("word/test_large.bin", test_data)

print("Large-entry test archive created:", output)
print("Test entry size: 21 MB")
print("Configured maximum: 20 MB")

