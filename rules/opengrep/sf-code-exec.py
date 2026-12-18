import os
import subprocess


def bad(text: str) -> None:
    # ruleid: sf-code-exec
    eval(text)
    # ruleid: sf-code-exec
    exec(text)
    # ruleid: sf-code-exec
    os.system("ls " + text)
    # ruleid: sf-code-exec
    subprocess.run("ls " + text, shell=True)


def good(path: str) -> None:
    # ok: sf-code-exec
    subprocess.run(["ls", path], check=True)
