"""Read literal item cells from top-level Word tables. Coordinates are one-based."""
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'

@dataclass
class Item:
    table: int
    row: int
    name: str
    quantity: str
    unit: str
    quantity_header: str
    extra: dict = field(default_factory=dict)

def grid(row):
    cells = []
    before = row.find(f'{W}trPr/{W}gridBefore')
    if before is not None:
        cells.extend([''] * int(before.get(W+'val')))
    for cell in row.findall(W+'tc'):
        paragraphs = []
        for para in cell.iter(W+'p'):
            paragraphs.append(''.join(n.text or '' if n.tag == W+'t' else ' '
                                      for n in para.iter() if n.tag in (W+'t', W+'tab', W+'br')))
        value = ' '.join(' '.join(paragraphs).split())
        span = cell.find(f'{W}tcPr/{W}gridSpan')
        cells.extend([value] * (int(span.get(W+'val')) if span is not None else 1))
    return cells

def key(value):
    return re.sub(r'[\W_]+', '', value.lower())

def read_docx(data):
    with zipfile.ZipFile(BytesIO(data)) as archive:
        root = ET.fromstring(archive.read('word/document.xml'))
    items = []
    for t, table in enumerate(root.findall(f'{W}body/{W}tbl'), 1):
        header = []
        for r, row in enumerate(table.findall(W+'tr'), 1):
            values = grid(row)
            keys = [key(v) for v in values]
            names = [i for i,k in enumerate(keys) if k in ('наименование','товарыработыуслуги','наименованиематериала') or
                     k.startswith(('наименованиетовара','наименованиехарактеристикитовара','товарнаименование')) and 'соответствии' not in k]
            if names and len(set(keys)) > 1:
                header = values
                name_cols = names
                qty_cols = [i for i,k in enumerate(keys) if k.startswith(('колво','колва','количество')) and 'характеристик' not in k]
                unit_cols = [i for i,k in enumerate(keys) if k in ('изм','едиз','едизм','едизмтовара','единицаизмерения','единицыизмерения')]
                extras = [i for i,k in enumerate(keys) if k.startswith(('кодокпд','кодпозиции','кодпопозиции','кодктру','начальная','максцена','ценаза','общаястоимость','стоимость','сумма','странапроисхождения','товарныйзнак')) or k=='цена']
                continue
            if not header or len(values)!=len(header) or len(set(v for v in values if v)) < 2:
                continue
            labels = {values[i] for i in name_cols if values[i]}
            if len(labels)!=1:
                continue
            name = labels.pop()
            if not qty_cols and key(header[name_cols[0]]) == 'наименование':
                continue
            if qty_cols and any(values[i] == name for i in qty_cols):
                continue
            if not re.search(r'[a-zа-яё]',name,re.I) or re.match(r'^(итого|всего|итоговая|наименование)',name,re.I):
                continue
            if any(re.match(r'^(итого|всего)\b',v,re.I) for v in values):
                continue
            q = values[qty_cols[0]] if len(qty_cols)==1 else ''
            unit = values[unit_cols[0]] if len(unit_cols)==1 else ''
            head = header[qty_cols[0]] if len(qty_cols)==1 else ''
            # Keep the original quantity cell and its heading, including explicit units.
            if not re.fullmatch(r'\d+(?:[ \xa0]\d{3})*(?:[.,]\d+)?(?:\s*(?:шт(?:ук[аи]?)?|компл(?:ект[а-я]*)?|ед|м|кг|упак|пар)\.?)?',q,re.I):
                q = ''
            extra = {header[i]:values[i] for i in extras if re.search(r'[\da-zа-яё]',values[i],re.I)}
            items.append(Item(t,r,name,q,unit,head,extra))
    return items

def read_spec(data, filename):
    ext = Path(filename).suffix.lower()
    if ext == '.docx':
        return read_docx(data), ''
    if ext != '.doc':
        return [], 'Формат не поддерживается'
    binary = shutil.which('soffice') or shutil.which('soffice.exe')
    if not binary:
        candidate = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'LibreOffice/program/soffice.exe'
        if not candidate.is_file():
            return [], 'Для DOC требуется LibreOffice'
        binary = str(candidate)
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        source = directory/'input.doc'
        source.write_bytes(data)
        subprocess.run([binary, '-env:UserInstallation='+(directory/'profile').as_uri(),
                        '--headless','--convert-to','docx','--outdir',temp,str(source)],
                       check=True, capture_output=True, timeout=60)
        return read_docx((directory/'input.docx').read_bytes()), ''
