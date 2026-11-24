# -*- coding: utf-8 -*-
"""生成跨端契约产物（P3-01）：JSON Schema + 前端 TypeScript 类型。

用法（仓库根目录，venv python）::

    python scripts/gen_web_contract.py           # 写文件
    python scripts/gen_web_contract.py --check   # 只校验，漂移则 exit 1

输入是 ``src/server/contracts`` 的 pydantic 模型（唯一事实来源），输出两件确定性
产物：

- ``docs/contracts/schema/contract.v1.json``：完整 JSON Schema（$defs）；
- ``web/src/api/contract.gen.ts``：前端类型（含 SSE 事件载荷表）。

两端都不许手改产物：``tests/test_contracts.py`` 用 ``--check`` 同一实现校验。
"""
import json
import os
import re
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))

from server.contracts import CONTRACT_VERSION, contract_schema, schema_digest  # noqa: E402

SCHEMA_PATH = os.path.join(_REPO_ROOT, "docs", "contracts", "schema", "contract.v1.json")
TS_PATH = os.path.join(_REPO_ROOT, "web", "src", "api", "contract.gen.ts")

_IDENT_RE = r"^[A-Za-z_$][A-Za-z0-9_$]*$"


def _is_identifier(name):
    return bool(re.match(_IDENT_RE, name))


def _literal(value):
    return json.dumps(value, ensure_ascii=False)


def _wrap_union(text):
    return "(" + text + ")" if " | " in text else text


def ts_type(schema, defs):
    """JSON Schema 片段 → TS 类型表达式（只支持本契约用到的子集）。"""
    if not isinstance(schema, dict) or not schema:
        return "unknown"
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[-1]
    if "anyOf" in schema or "oneOf" in schema:
        options = []
        for option in schema.get("anyOf") or schema.get("oneOf"):
            rendered = ts_type(option, defs)
            if rendered not in options:
                options.append(rendered)
        return " | ".join(options) if options else "unknown"
    if "const" in schema:
        return _literal(schema["const"])
    if "enum" in schema:
        return " | ".join(_literal(item) for item in schema["enum"])

    kind = schema.get("type")
    if isinstance(kind, list):
        variants = []
        for one in kind:
            variant = {key: value for key, value in schema.items() if key != "type"}
            variant["type"] = one
            rendered = ts_type(variant, defs)
            if rendered not in variants:
                variants.append(rendered)
        return " | ".join(variants)
    if kind == "string":
        return "string"
    if kind in ("integer", "number"):
        return "number"
    if kind == "boolean":
        return "boolean"
    if kind == "null":
        return "null"
    if kind == "array":
        item = schema.get("items") or {}
        return _wrap_union(ts_type(item, defs)) + "[]"
    if kind == "object":
        if schema.get("properties"):
            return _inline_object(schema, defs)
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            return "Record<string, " + ts_type(additional, defs) + ">"
        return "Record<string, unknown>"
    return "unknown"


def _inline_object(schema, defs):
    required = set(schema.get("required") or ())
    parts = []
    for name, sub in schema["properties"].items():
        key = name if _is_identifier(name) else _literal(name)
        optional = "" if name in required else "?"
        parts.append(key + optional + ": " + ts_type(sub, defs))
    additional = schema.get("additionalProperties")
    if additional:
        extra = "unknown" if additional is True else ts_type(additional, defs)
        parts.append("[key: string]: " + extra)
    return "{ " + "; ".join(parts) + " }"


def _emit_named(name, schema, defs):
    kind = schema.get("type")
    if kind == "object" and schema.get("properties"):
        required = set(schema.get("required") or ())
        lines = ["export interface " + name + " {"]
        for prop, sub in schema["properties"].items():
            key = prop if _is_identifier(prop) else _literal(prop)
            optional = "" if prop in required else "?"
            lines.append("  " + key + optional + ": " + ts_type(sub, defs))
        additional = schema.get("additionalProperties")
        if additional:
            extra = "unknown" if additional is True else ts_type(additional, defs)
            lines.append("  [key: string]: " + extra)
        lines.append("}")
        return "\n".join(lines)
    return "export type " + name + " = " + ts_type(schema, defs)


def render_ts(schema=None, version=None, digest=None):
    """生成 web/src/api/contract.gen.ts 的完整文本（确定性）。"""
    schema = schema or contract_schema()
    version = CONTRACT_VERSION if version is None else version
    digest = digest or schema_digest()
    defs = schema.get("$defs") or {}

    blocks = [
        "// ⚠ 自动生成文件，请勿手改。",
        "// 来源：src/server/contracts（pydantic v2）→ scripts/gen_web_contract.py",
        "// 契约版本：" + str(version) + "；schema digest：" + digest,
        "// 改动方式：改后端模型 → python scripts/gen_web_contract.py",
        "",
        "export const CONTRACT_VERSION = " + str(version) + " as const",
        "export const CONTRACT_SCHEMA_DIGEST = " + _literal(digest) + " as const",
    ]

    hoisted = []
    for _prop, sub in sorted((schema.get("properties") or {}).items()):
        title = sub.get("title")
        if "$ref" in sub or not title or not _is_identifier(title):
            continue
        hoisted.append((title, sub))

    for name in sorted(defs):
        blocks.append("")
        blocks.append(_emit_named(name, defs[name], defs))
    for title, sub in hoisted:
        blocks.append("")
        blocks.append(_emit_named(title, sub, defs))

    event_model = defs.get("SseEventPayloads")
    if event_model is None:
        raise SystemExit("schema 缺少 SseEventPayloads：SSE 事件注册表未纳入根文档")

    blocks.append("")
    blocks.append("/** SSE 事件名 → data 类型（字段名即 event 名）。 */")
    blocks.append("export type EventPayloadMap = {")
    required = set(event_model.get("required") or ())
    for name, sub in event_model["properties"].items():
        optional = "" if name in required else "?"
        blocks.append("  " + name + optional + ": " + ts_type(sub, defs))
    blocks.append("}")
    blocks.append("")
    blocks.append("export type EventName = keyof EventPayloadMap")
    return "\n".join(blocks) + "\n"


def render_schema_json(schema=None):
    payload = schema or contract_schema()
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _display(path):
    try:
        return os.path.relpath(path, _REPO_ROOT)
    except ValueError:  # 不同盘符（--out 到临时目录）
        return path


def _read(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    check = "--check" in argv
    # --out DIR：写到指定目录（受限环境里脚本进程可能无权写仓库子目录，
    # 由调用方用 DSH 文件工具搬运；产物内容与默认路径完全一致）。
    out_dir = None
    if "--out" in argv:
        index = argv.index("--out")
        if index + 1 >= len(argv):
            raise SystemExit("--out 需要一个目录参数")
        out_dir = argv[index + 1]
    schema = contract_schema()
    if out_dir:
        schema_target = os.path.join(out_dir, os.path.basename(SCHEMA_PATH))
        ts_target = os.path.join(out_dir, os.path.basename(TS_PATH))
    else:
        schema_target, ts_target = SCHEMA_PATH, TS_PATH
    targets = (
        (schema_target, render_schema_json(schema)),
        (ts_target, render_ts(schema)),
    )
    drifted = []
    for path, text in targets:
        current = _read(path)
        if current == text:
            continue
        drifted.append(path)
        if not check:
            _write(path, text)
    if check:
        if drifted:
            print("契约产物已漂移（请运行 python scripts/gen_web_contract.py）：")
            for path in drifted:
                print("  -", os.path.relpath(path, _REPO_ROOT))
            return 1
        print("契约产物一致（version=" + str(CONTRACT_VERSION) + " digest=" + schema_digest() + "）")
        return 0
    print("已生成 version=" + str(CONTRACT_VERSION) + " digest=" + schema_digest())
    for path, _text in targets:
        print("  -", _display(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
