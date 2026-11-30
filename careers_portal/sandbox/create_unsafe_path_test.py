
import zipfile

output = "unsafe_path_test.docx"

with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("[Content_Types].xml", "<Types/>")
    archive.writestr("word/document.xml", "<document/>")
    archive.writestr("../outside.txt", "Harmless traversal test")

print("Unsafe-path test archive created:", output)
print("Test path: ../outside.txt")
