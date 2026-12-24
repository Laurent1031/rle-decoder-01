# Fastest Run-Length Decoder in Python 3.13.
#
# Decode one line of (lowercase letter, decimal count) pairs from the only
# .in file in the input directory to the matching .out file.
#
# Method, chosen by local benchmarking against regex, character-loop,
# split-and-int, precomputed-run-table and translate-expansion variants:
#   * letters: bytes.translate deleting digits/LF (one C pass), decoded;
#   * counts: bytes.translate turning letters into spaces, then split()
#     (one C pass plus C splitting), giving the count texts in order;
#   * count values: a dict lookup per count text instead of int() parsing.
#     Values 0..199 are prebuilt; larger count texts are parsed once by
#     __missing__ and cached, so repeated counts never re-parse;
#   * runs: ''.join(map(operator.mul, letters, count_values)) -- both the
#     repetition and the join run in C, with no per-pair Python work.
# Raw os.read/os.write avoid buffered-IO and text-layer overhead.
from os import environ, listdir, open as _open, read, write
from operator import mul


class _Counts(dict):
    """Count text -> value, parsing and caching values above the prebuilt
    range on first sight."""

    def __missing__(self, key):
        value = int(key)
        self[key] = value
        return value


_in_dir = environ.get("MAKEFUN_INPUT_DIR") or environ.get("RLEDEC_INPUT_DIR") or "/input"
_out_dir = environ.get("MAKEFUN_OUTPUT_DIR") or environ.get("RLEDEC_OUTPUT_DIR") or "/output"
_name = listdir(_in_dir)[0]

_fd = _open(_in_dir + "/" + _name, 0)
_data = read(_fd, 4194304)
if len(_data) == 4194304:  # far beyond the brief's caps; read the rest anyway
    _parts = [_data]
    while True:
        _chunk = read(_fd, 4194304)
        if not _chunk:
            break
        _parts.append(_chunk)
    _data = b"".join(_parts)

_counts = _Counts({str(i).encode(): i for i in range(200)})
_letters = _data.translate(None, b"0123456789\n").decode()
_count_texts = _data.translate(
    bytes.maketrans(b"abcdefghijklmnopqrstuvwxyz", b" " * 26)
).split()
_decoded = "".join(map(mul, _letters, map(_counts.__getitem__, _count_texts))).encode()

_fd = _open(_out_dir + "/" + _name[:-3] + ".out", 577, 0o666)
_written = write(_fd, _decoded)
while _written < len(_decoded):
    _written += write(_fd, _decoded[_written:])
write(_fd, b"\n")
