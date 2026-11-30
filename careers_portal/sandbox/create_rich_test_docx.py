
from docx import Document
from docx.shared import Pt

doc = Document()

title = doc.add_heading("Job Portal CDR Formatting Test", level=1)

paragraph = doc.add_paragraph()
run = paragraph.add_run("This is bold text.")
run.bold = True

paragraph = doc.add_paragraph()
run = paragraph.add_run("This is italic text.")
run.italic = True

doc.add_heading("Document Sections", level=2)

doc.add_paragraph(
    "This is the first paragraph. It tests paragraph preservation."
)

doc.add_paragraph(
    "This is the second paragraph. It tests spacing and layout."
)

doc.add_paragraph("First bullet item", style="List Bullet")
doc.add_paragraph("Second bullet item", style="List Bullet")
doc.add_paragraph("Third numbered item", style="List Number")

doc.add_paragraph("End of formatting test.")

doc.save("rich_test_document.docx")

print("Created rich_test_document.docx")
