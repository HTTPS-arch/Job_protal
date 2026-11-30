import zipfile

output = "encrypted_test.docx"

with zipfile.ZipFile(output, "w") as archive:
    archive.writestr("[Content_Types].xml", "<Types/>")
    archive.writestr("word/document.xml", "<document/>")

print("Basic ZIP test archive created:", output)
print("Note: Python's standard zipfile writer does not create encrypted entries.")