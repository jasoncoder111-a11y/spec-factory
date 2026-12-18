import json
import marshal
import pickle

import yaml


def bad(data: bytes) -> object:
    # ruleid: sf-unsafe-deserialization
    a = pickle.loads(data)
    # ruleid: sf-unsafe-deserialization
    b = marshal.loads(data)
    # ruleid: sf-unsafe-deserialization
    c = yaml.load(data)
    return a, b, c


def good(data: bytes) -> object:
    # ok: sf-unsafe-deserialization
    a = yaml.load(data, Loader=yaml.SafeLoader)
    # ok: sf-unsafe-deserialization
    b = json.loads(data)
    return a, b
