import io

from openpyxl import load_workbook


def bad(data: bytes) -> object:
    # ruleid: sf-excel-formula-values
    return load_workbook(io.BytesIO(data), data_only=True)


def good(data: bytes) -> object:
    # ok: sf-excel-formula-values
    return load_workbook(io.BytesIO(data), data_only=False)
