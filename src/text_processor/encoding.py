from __future__ import annotations

import chardet


_COMMON_ENCODINGS = ["GBK", "GB2312", "GB18030", "UTF-8", "UTF-16"]


def decode_bytes(raw: bytes) -> str:
    """按与 load() 相同的回退顺序解码字节；失败抛 UnicodeDecodeError。

    导入时先解码一次，把「编码无法识别/内容为空」在写入前就变成 400，
    而不是等用户第一次打开章节才 500。
    """
    result = chardet.detect(raw)
    encoding = result.get("encoding")
    confidence = result.get("confidence", 0.0)

    if encoding and confidence >= 0.7:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass

    for enc in _COMMON_ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue

    raise UnicodeDecodeError(
        "unknown",
        b"",
        0,
        1,
        "Failed to decode file with any known encoding",
    )


def load(filepath: str) -> str:
    with open(filepath, "rb") as f:
        raw = f.read()
    return decode_bytes(raw)
