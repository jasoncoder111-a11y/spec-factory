from django.db import connection
from django.db.models.expressions import RawSQL

from apps.records.models import Record


def bad(name: str) -> None:
    # ruleid: sf-raw-sql
    Record.objects.raw("SELECT * FROM records_record WHERE name = '%s'" % name)
    # ruleid: sf-raw-sql
    Record.objects.extra(where=["name = %s"], params=[name])
    with connection.cursor() as cursor:
        # ruleid: sf-raw-sql
        cursor.execute("DELETE FROM records_record")
    # ruleid: sf-raw-sql
    Record.objects.annotate(x=RawSQL("1", []))


def good(name: str) -> None:
    # ok: sf-raw-sql
    Record.objects.filter(name=name)
