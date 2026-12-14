import io
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED


def workbook(headers, records, limit):
    namespace = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    def tag(name): return '{' + namespace + '}' + name
    def column(index):
        result = ''
        while index:
            index, digit = divmod(index - 1, 26)
            result = chr(65 + digit) + result
        return result
    sheet = ET.Element(tag('worksheet'))
    data = ET.SubElement(sheet, tag('sheetData'))
    total = 0
    for number, values in enumerate([headers] + [[record[key] for key in headers] for record in records], 1):
        row = ET.SubElement(data, tag('row'), r=str(number))
        for index, value in enumerate(values, 1):
            if len(value.encode('utf-16-le')) // 2 > 32767 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', value):
                raise ValueError('A cell contains characters or a length Excel cannot preserve.')
            total += len(value.encode('utf-8')) + 120
            if total > limit: raise ValueError('The spreadsheet exceeds the output limit; choose a smaller table.')
            cell = ET.SubElement(row, tag('c'), r=column(index) + str(number), t='inlineStr')
            text = ET.SubElement(ET.SubElement(cell, tag('is')), tag('t'))
            text.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
            text.text = value
    document = ET.tostring(sheet, encoding='utf-8', xml_declaration=True)
    # XML readers normalize literal CR and CRLF to LF. Encode CR after
    # serialization so the writer has already escaped any user-supplied '&'.
    document = document.replace(b'\r', b'&#13;')
    if len(document) > limit: raise ValueError('The spreadsheet exceeds the output limit; choose a smaller table.')
    output = io.BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        archive.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Spreadsheet" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr('xl/worksheets/sheet1.xml', document)
    return output.getvalue()
