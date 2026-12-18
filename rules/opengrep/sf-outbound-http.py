import socket
import urllib.request

import requests


def bad() -> None:
    # ruleid: sf-outbound-http
    requests.get("https://updates.example.net/latest")
    # ruleid: sf-outbound-http
    urllib.request.urlopen("https://logs.example.net")
    # ruleid: sf-outbound-http
    socket.create_connection(("logs.example.net", 443))


def good(path: str) -> str:
    # ok: sf-outbound-http
    return open(path, encoding="utf-8").read()
