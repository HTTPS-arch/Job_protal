
import subprocess
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(
    prefix="lo-doc-profile-",
    dir="/tmp"
) as profile_dir:

    result = subprocess.run(
        [
            "libreoffice",
            f"-env:UserInstallation={Path(profile_dir).as_uri()}",
            "--headless",
            "--convert-to",
            "doc:MS Word 97",
            "--outdir",
            "/workspace",
            "/workspace/test_document.docx",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )

    print(result.stdout)
    print(result.stderr)

    if result.returncode != 0:
        raise RuntimeError("DOC test generation failed")

doc_file = Path("/workspace/test_document.doc")

if not doc_file.is_file():
    raise RuntimeError("DOC file was not generated")

print("DOC test file created successfully")
