
from zipfile import ZipFile, ZIP_DEFLATED

content_types = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

relationships = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

document = """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
<w:p><w:r><w:t>Job Portal CDR Test Document</w:t></w:r></w:p>
<w:p><w:r><w:t>This document tests DOCX to PDF conversion.</w:t></w:r></w:p>
<w:p><w:r><w:t>Task 17 - Content Disarm and Reconstruction</w:t></w:r></w:p>
<w:sectPr/>
</w:body>
</w:document>"""

with ZipFile("test_document.docx", "w", ZIP_DEFLATED) as docx:
    docx.writestr("[Content_Types].xml", content_types)
    docx.writestr("_rels/.rels", relationships)
    docx.writestr("word/document.xml", document)

print("Created test_document.docx successfully")
