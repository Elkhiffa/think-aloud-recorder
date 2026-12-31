"""write_sheet: a new POPO draft sheet is filled in batches the sheet service accepts."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

path = Path(__file__).resolve().parents[1] / 'skills/think-aloud-export/scripts/write_sheet.py'
spec = importlib.util.spec_from_file_location('write_sheet', path)
sheet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sheet)

LIMIT = 200


class WriteSheetTests(unittest.TestCase):
    def test_a_long_session_is_split_to_the_cell_limit(self):
        """触发路径：一场整理出 45 行、每行 8 格 → POPO 每次最多收 200 格，超过整批被拒，草稿表只剩空表。"""
        written = {}

        def popo(name, **args):
            if name == 'doc_create_doc':
                return dict(docId='doc', url='https://example.invalid/doc')
            kind, payload = args['command']['type'], args['command']['payload']
            if kind == 'workbook.getFullData':
                return dict(sheets=[dict(sheetId='0', title='Sheet1', rowCount=200, colCount=20)])
            if kind == 'sheet.batchSetCells':
                if len(payload['cells']) > LIMIT:
                    raise SystemExit('cells must contain at most 200 items.')
                written.update({(c['row'], c['col']): c['value'] for c in payload['cells']})
            return {}

        rows = [dict(cells={str(c): f'{r}-{c}' for c in range(8)}) for r in range(45)]
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'spec.json'
            source.write_text(json.dumps(dict(title='草稿', header_rows=[list('abcdefgh')], rows=rows)), encoding='utf-8')
            with mock.patch.object(sheet, 'popo', popo), mock.patch.object(sheet.time, 'sleep'), \
                    mock.patch.object(sys, 'argv', ['write_sheet.py', str(source)]), contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                sheet.main()
        self.assertEqual(len(written), 8 + 45 * 8)
        self.assertEqual(written[(45, 7)], '44-7')


if __name__ == '__main__':
    unittest.main()
