
import os
import signal
import subprocess
import tempfile
import uuid
import zipfile

from pathlib import Path


SUPPORTED_EXTENSIONS = {".doc", ".docx", ".rtf"}
MAX_FILE_SIZE = 10 * 1024 * 1024
TIMEOUT_SECONDS = 30
MIN_PDF_SIZE = 100


def validate_document_format(input_path):
    """Validate the actual document format before conversion."""

    extension = input_path.suffix.lower()

    with input_path.open("rb") as file:
        header = file.read(512)

    # Validate DOCX files
    if extension == ".docx":
        required_files = {
            "[Content_Types].xml",
            "word/document.xml",
        }

        if not zipfile.is_zipfile(input_path):
            raise ValueError("Invalid DOCX document.")

        try:
            with zipfile.ZipFile(input_path, "r") as archive:
                if not required_files.issubset(set(archive.namelist())):
                    raise ValueError("Invalid DOCX document.")

                if archive.testzip() is not None:
                    raise ValueError("DOCX archive is corrupted.")

        except zipfile.BadZipFile:
            raise ValueError("Invalid DOCX document.")

    # Validate legacy DOC files
    elif extension == ".doc":
        if not header.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
            raise ValueError("Invalid DOC document.")

    # Validate RTF files
    elif extension == ".rtf":
        if not header.lstrip().startswith(b"{\\rtf"):
            raise ValueError("Invalid RTF document.")


def convert_document(input_file, output_dir):
    """Convert a supported document into a validated PDF."""

    input_path = Path(input_file).resolve(strict=True)
    output_path = Path(output_dir).resolve()

    # Validate input path
    if not input_path.is_file():
        raise ValueError("Input path is not a regular file.")

    # Validate extension
    if input_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError("Unsupported document format.")

    # Validate file size
    input_size = input_path.stat().st_size

    if input_size == 0:
        raise ValueError("Input document is empty.")

    if input_size > MAX_FILE_SIZE:
        raise ValueError("Document exceeds the 10 MB size limit.")

    # Validate actual document format
    validate_document_format(input_path)

    # Create output directory
    output_path.mkdir(parents=True, exist_ok=True)

    if not output_path.is_dir():
        raise ValueError("Output path is not a directory.")

    # Generate unique filename
    unique_name = f"clean_{uuid.uuid4().hex}"

    with tempfile.TemporaryDirectory(
        prefix="cdr-",
        dir="/tmp"
    ) as work_dir:

        work_path = Path(work_dir)

        temporary_input = work_path / (
            unique_name + input_path.suffix.lower()
        )

        # Copy input into isolated working directory
        with input_path.open("rb") as source:
            with temporary_input.open("xb") as destination:
                destination.write(source.read(MAX_FILE_SIZE + 1))

        if temporary_input.stat().st_size != input_size:
            raise RuntimeError("Input file changed during processing.")

        # Prepare LibreOffice directories
        profile_dir = work_path / "lo-profile"
        conversion_dir = work_path / "converted"
        conversion_dir.mkdir()

        command = [
            "libreoffice",
            f"-env:UserInstallation={profile_dir.as_uri()}",
            "--headless",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            str(conversion_dir),
            str(temporary_input),
        ]

        # Start LibreOffice
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
                env={
                    **os.environ,
                    "HOME": "/home/sandboxuser",
                    "XDG_CACHE_HOME": "/home/sandboxuser/.cache",
                },
            )

        except OSError as error:
            raise RuntimeError(
                "Unable to start document conversion."
            ) from error

        # Wait for conversion with timeout
        try:
            stdout, stderr = process.communicate(
                timeout=TIMEOUT_SECONDS
            )

        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

            process.communicate()

            raise RuntimeError("Document conversion timed out.")

        # Check LibreOffice exit status
        if process.returncode != 0:
            error_message = (
                stderr or stdout or "Unknown conversion error"
            )[-1000:]

            raise RuntimeError(
                "Document conversion failed: " + error_message
            )

        # Check generated PDF
        generated_pdf = conversion_dir / (
            temporary_input.stem + ".pdf"
        )

        if not generated_pdf.is_file():
            raise RuntimeError(
                "LibreOffice could not convert this document."
            )

        # Validate PDF size
        pdf_size = generated_pdf.stat().st_size

        if pdf_size < MIN_PDF_SIZE:
            raise RuntimeError("Generated PDF is too small.")

        if pdf_size > MAX_FILE_SIZE:
            raise RuntimeError("Generated PDF exceeds the size limit.")

        # Validate PDF header and ending marker
        with generated_pdf.open("rb") as pdf:

            if pdf.read(5) != b"%PDF-":
                raise RuntimeError(
                    "Generated file is not a valid PDF."
                )

            pdf.seek(-2048, os.SEEK_END)

            if b"%%EOF" not in pdf.read():
                raise RuntimeError(
                    "Generated PDF is incomplete."
                )

        # Save final PDF without overwriting existing files
        final_pdf = output_path / f"{unique_name}.pdf"

        try:
            with generated_pdf.open("rb") as source:
                with final_pdf.open("xb") as destination:
                    destination.write(source.read(MAX_FILE_SIZE + 1))

        except Exception:
            final_pdf.unlink(missing_ok=True)
            raise

        return final_pdf


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        print("Usage: python convert_document.py <input_file>")
        sys.exit(1)

    try:
        result = convert_document(
            sys.argv[1],
            "/workspace/output"
        )

        print(f"Conversion successful: {result}")

    except Exception as error:
        print(f"Conversion failed: {error}")
        sys.exit(1)
