# Fastest Run-Length Decoder in Python 3.13: decode the (letter, count)
# pairs in the only .in file of the input directory to the matching .out.
#
# Three paths, dispatched on pair count and digits per pair, chosen by
# interleaved local benchmarking (in-process and end-to-end):
#   * digits/pair <= 1.02: each pair becomes one combo byte
#     letter_index*9 + first_digit, built lane-parallel (SWAR) for the
#     whole line: shifting digit lanes one byte toward the line start and
#     adding lands each first digit on its letter lane (per-lane sums
#     stay under 256, so no carry crosses lanes). Zero lanes are deleted,
#     the bytes decode as latin-1, and str.translate expands each combo
#     char to its run. Counts >= 10 splice in extra chunks of up to 9.
#   * digits/pair > 1.15: each pair becomes a two-byte combo (letter,
#     count capped at 99, 255 marking count >= 100), likewise built
#     lane-parallel, decoded as utf-16-be and expanded by str.translate.
#     Counts >= 100 splice in extra chunks of up to 99.
#   * Otherwise: letters by translate deleting digits, count texts by
#     translate-to-spaces + split, values by dict lookup (0..199 prebuilt,
#     larger parsed once and cached), runs by join(map(mul, ...)).
# Raw os.read/os.write avoid buffered-IO overhead.
from os import environ, listdir, open as _open, read, write
from operator import mul


class _Counts(dict):
    """Count text -> value, parsing and caching values above the prebuilt
    range on first sight."""

    def __missing__(self, key):
        value = int(key)
        self[key] = value
        return value


# Translate tables, built lane by lane (bytes.maketrans would leave
# unmapped bytes as themselves instead of zeroing them). _MASK marks
# letter lanes 255; _DIGIT gives digit lanes their value; _BASE9 gives
# letter lanes letter_index*9 and digit lanes their value.
_MASK = bytearray(256)
_DIGIT = bytearray(256)
_BASE9 = bytearray(256)
for _i in range(26):
    _MASK[97 + _i] = 255
    _BASE9[97 + _i] = _i * 9
for _i in range(10):
    _DIGIT[48 + _i] = _i
    _BASE9[48 + _i] = _i
_MASK, _DIGIT, _BASE9 = bytes(_MASK), bytes(_DIGIT), bytes(_BASE9)


def _splice(data, sparse, exceptions, width, cap):
    """Insert extra combo chunks after each exception pair in the sparse
    lane sequence, then delete the zero lanes. width is the combo size in
    bytes (1 or 2); the combo already covers the first digit's worth
    (width 1) or 99 (width 2) of each exception count."""
    pieces, prev, pos = [], 0, -1
    view = memoryview(sparse)
    for segment in exceptions.to_bytes(len(data), "big").split(b"\xff")[:-1]:
        pos += len(segment) + 1
        count, j = 0, pos + 1
        while 48 <= data[j] <= 57:
            count, j = count * 10 + data[j] - 48, j + 1
        extra = count - (data[pos + 1] - 48 if width == 1 else cap)
        pieces.append(view[prev:pos + width])
        prev = pos + width
        full, rem = divmod(extra, cap)
        if width == 1:
            base = (data[pos] - 97) * 9
            if full:
                pieces.append(bytes((base + cap,)) * full)
            if rem:
                pieces.append(bytes((base + rem,)))
        else:
            if full:
                pieces.append(bytes((sparse[pos], cap)) * full)
            if rem:
                pieces.append(bytes((sparse[pos], rem)))
    pieces.append(view[prev:])
    return b"".join(pieces).translate(None, b"\x00")


def _expand(combo, encoding, size, base_of, cap):
    """Expand combo chars to runs with str.translate. base_of(letter
    index) is the table index of that letter's count-1 run; the marker
    entry at base+255 (two-byte combos) also expands to cap letters."""
    table = [""] * size
    for index in range(26):
        char, base = chr(97 + index), base_of(index)
        table[base + 1:base + cap + 1] = [char * c for c in range(1, cap + 1)]
        if size > 256:
            table[base + 255] = char * cap
    return combo.decode(encoding).translate(table).encode("latin1")


def _combo9(data):
    size = len(data)
    lanes = int.from_bytes(data.translate(_BASE9))
    mask = int.from_bytes(data.translate(_MASK))
    digit_mask = (int.from_bytes(b"\xff" * size) ^ mask) ^ 255
    # Letters whose count has a second digit: a digit lane right after
    # another digit lane, shifted back two lanes onto its letter.
    exceptions = ((digit_mask & (digit_mask >> 8)) << 16) & mask
    sparse = ((lanes & mask) + ((lanes << 8) & mask)).to_bytes(size, "big")
    combo = (_splice(data, sparse, exceptions, 1, 9) if exceptions
             else sparse.translate(None, b"\x00"))
    return _expand(combo, "latin1", 256, lambda i: i * 9, 9)


def _combo16(data):
    size = len(data)
    digits = int.from_bytes(data.translate(_DIGIT))
    mask = int.from_bytes(data.translate(_MASK))
    digit_mask = (int.from_bytes(b"\xff" * size) ^ mask) ^ 255
    extra_digit = digit_mask & (digit_mask >> 8)
    two_digit = (extra_digit << 16) & mask
    first = (digits << 8) & mask
    # Count value on each letter lane; counts >= 100 (a third digit lane
    # shifts back onto the letter) get the 255 marker instead.
    value = first + 9 * (first & two_digit) + ((digits << 16) & two_digit)
    exceptions = ((extra_digit & (digit_mask >> 16)) << 24) & mask
    if exceptions:
        value = (value & ~exceptions) | exceptions
    # Letter byte on its lane, count byte on the first digit lane.
    sparse = ((int.from_bytes(data) & mask) | (value >> 8)).to_bytes(size, "big")
    combo = (_splice(data, sparse, exceptions, 2, 99) if exceptions
             else sparse.translate(None, b"\x00"))
    return _expand(combo, "utf-16-be", 123 * 256, lambda i: (97 + i) * 256, 99)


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

_letters_b = _data.translate(None, b"0123456789\n")
_pairs = len(_letters_b)
_digits = len(_data) - 1 - _pairs
if _pairs >= 10000 and _digits * 50 <= _pairs * 51:
    _decoded = _combo9(_data)
elif _pairs >= 10000 and _pairs * 23 < _digits * 20 and _digits * 5 <= _pairs * 11:
    _decoded = _combo16(_data)
else:
    _counts = _Counts({str(i).encode(): i for i in range(200)})
    _texts = _data.translate(bytes.maketrans(b"abcdefghijklmnopqrstuvwxyz", b" " * 26)).split()
    _decoded = "".join(map(mul, _letters_b.decode(),
                           map(_counts.__getitem__, _texts))).encode()

_fd = _open(_out_dir + "/" + _name[:-3] + ".out", 577, 0o666)
_written = write(_fd, _decoded)
while _written < len(_decoded):
    _written += write(_fd, _decoded[_written:])
write(_fd, b"\n")
