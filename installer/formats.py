"""Add a single stdio service. Never evaluate YAML tags or rewrite unrelated settings."""
from __future__ import annotations

import codecs
import json
import re
import tomllib

NAME = "rtthread_studio"
DSH_ID = "rtthread-studio-mcp"
DSH_PLUGIN = "@deepseek-ai/dsh-mcp-client"


class Problem(Exception):
    """An actionable error that may be displayed without printing config contents."""


def ensure(test, message):
    if not test:
        raise Problem(message)


def _unique(pairs):
    value = {}
    for k, v in pairs:
        ensure(k not in value, "发现重复的配置键，请先整理原配置。")
        value[k] = v
    return value


def _same(old, wanted):
    ensure(isinstance(old, dict), "同名服务的内容不是配置对象。")
    ensure(all(old.get(k) == v for k, v in wanted.items()
               if k not in ("type", "startup_timeout_sec", "tool_timeout_sec", "startupTimeoutMs", "toolCallTimeoutMs"))
           and old.get("type", "stdio") == "stdio" and not old.get("url")
           and old.get("enabled", True) is True and old.get("disabled", False) is False,
           "已有同名服务，路径、启动参数或启用状态不同。请先在客户端核对，原条目保持不变。")


def _toml(raw, snippet, eol):
    parsed = tomllib.loads(raw)
    peers = parsed.get("mcp_servers", {})
    ensure(isinstance(peers, dict), "mcp_servers 的格式无法合并。")
    wanted = tomllib.loads(snippet)["mcp_servers"][NAME]
    if NAME in peers:
        _same(peers[NAME], wanted)
        return raw
    result = raw + (eol if raw and not raw.endswith('\n') else '')
    result += (eol if raw else '') + snippet.strip().replace('\n', eol) + eol
    existing = bool(peers)
    parsed.setdefault("mcp_servers", {})[NAME] = wanted
    try:
        after = tomllib.loads(result)
        ensure(after == parsed, "TOML 元素发生意外变化，已停止。")
        return result
    except tomllib.TOMLDecodeError:
        # Inline tables are closed to later declarations. Test the insertion
        # against the complete expected parse so comments/strings cannot match.
        assignment = ", ".join(snippet.strip().splitlines()[1:])
        insert = NAME + " = { " + assignment + " }" + (", " if existing else "")
        pattern = r"""(?m)^[ \t]*(?:mcp_servers|'mcp_servers'|"mcp_servers")[ \t]*=[ \t]*\{"""
        for index, hit in enumerate(re.finditer(pattern, raw)):
            if index >= 12:
                break
            trial = raw[:hit.end()] + insert + raw[hit.end():]
            try:
                if tomllib.loads(trial) == parsed:
                    return trial
            except tomllib.TOMLDecodeError:
                pass
        raise Problem("无法向此 TOML 添加服务。请检查 mcp_servers 表，或选择通用导出。") from None


# Mask comments while preserving character offsets. JSON.parse still validates
# every unmasked token. In particular, URLs and quoted braces remain untouched.
_COMMENTS = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*[\s\S]*?\*/')
_TRAILING = re.compile(r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])')


def _masked(text):
    def comment(m):
        return m[0] if m[0][0] == '"' else re.sub(r'[^\r\n]', ' ', m[0])
    def trailing(m):
        if m[0] != ',':
            return m[0]
        ensure(m.string[:m.start()].rstrip()[-1:] not in ('', ',', '{', '['),
               "不允许空白项或连续逗号。")
        return ' '
    return _TRAILING.sub(trailing, _COMMENTS.sub(comment, text))


def _invalid_number(_):
    raise Problem("客户端 JSON 中出现非标准数字。")


def _json_object_start(plain, key):
    """Locate the top-level object field with the JSON decoder, not a text match."""
    dec = json.JSONDecoder()
    def skip(i):
        return re.compile(r'\s*').match(plain, i).end()
    i = skip(0) + 1
    while i < len(plain):
        i = skip(i)
        if plain[i] == '}':
            break
        name, i = dec.raw_decode(plain, i)
        i = skip(skip(i) + 1)
        if name == key:
            ensure(plain[i] == '{', "服务列表不是对象。")
            return i
        _, i = dec.raw_decode(plain, i)
        i = skip(i)
        if plain[i] != ',':
            break
        i += 1
    raise Problem("未能可靠定位服务列表。")


def _json_config(raw, key, wanted, eol, comments):
    def parse(text):
        text = _masked(text) if comments else text
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_number)
    masked = _masked(raw) if comments else raw
    if not masked.strip():
        raw += (eol if raw and not raw.endswith('\n') else '') + '{}' + eol
        masked = _masked(raw) if comments else raw
    parsed = parse(raw)
    ensure(isinstance(parsed, dict) and isinstance(parsed.get(key, {}), dict),
           "配置根节点和服务列表必须是 JSON 对象。")
    if NAME in parsed.get(key, {}):
        _same(parsed[key][NAME], wanted)
        return raw
    if key in parsed:
        offset = _json_object_start(masked, key) + 1
        existing = parsed[key]
        indent = '    '
        addition = {NAME: wanted}
    else:
        offset = masked.index('{') + 1
        existing = parsed
        indent = '  '
        addition = {key: {NAME: wanted}}
    lines = json.dumps(addition, ensure_ascii=False, indent=2).splitlines()[1:-1]
    insert = eol + eol.join(indent + line[2:] for line in lines)
    insert += (',' if existing else '') + eol + indent[:-2]
    result = raw[:offset] + insert + raw[offset:]
    parsed.setdefault(key, {})[NAME] = wanted
    ensure(parse(result) == parsed, "合并后 JSON 未通过一致性检查。")
    return result


def _yaml_config(raw, wanted, eol):
    import yaml
    # Compose nodes only. Composition never constructs objects from !!js or
    # other application-specific values in existing DeepSeek patches.
    def analyze(text):
        root = yaml.compose(text, Loader=yaml.SafeLoader)
        if root is None:
            return None, False
        ensure(isinstance(root, yaml.SequenceNode), "DeepSeek 的 cordis.patch.yml 须为补丁列表。")
        def mapping(node):
            ensure(isinstance(node, yaml.MappingNode), "DeepSeek 的补丁或插件须为键值表。")
            row = {}
            for key, val in node.value:
                ensure(isinstance(key, yaml.ScalarNode) and key.value not in row,
                       "DeepSeek 配置存在复杂键或重复键。")
                row[key.value] = val
            return row

        def value(row, key):
            scalar = row.get(key)
            return scalar.value if isinstance(scalar, yaml.ScalarNode) else None

        def enabled(row):
            for key, literal in (("enabled", "true"), ("disabled", "false")):
                if key in row and (row[key].tag != "tag:yaml.org,2002:bool" or
                                   (value(row, key) or "").lower() != literal):
                    return False
            return True

        # Validate duplicate keys throughout. Match services only at an
        # official MCP plugin's own config; unrelated nested serverName keys
        # and literal strings have no bearing on this registration.
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if id(node) in seen:
                continue
            seen.add(id(node))
            if isinstance(node, yaml.SequenceNode):
                stack.extend(node.value)
            elif isinstance(node, yaml.MappingNode):
                stack.extend(mapping(node).values())

        count = 0
        for patch in root.value:
            items = mapping(patch).get("insert")
            if items is None:
                continue
            ensure(isinstance(items, yaml.SequenceNode), "暂不支持此 DeepSeek insert 格式。")
            for plugin in items.value:
                row = mapping(plugin)
                own = value(row, "id") == DSH_ID
                if value(row, "name") != DSH_PLUGIN:
                    ensure(not own, "DeepSeek 中另一个插件已经使用相同 ID。")
                    continue
                config = mapping(row["config"]) if "config" in row else {}
                if value(config, "serverName") != NAME:
                    ensure(not own, "同 ID 的 DeepSeek 插件已有其他配置。")
                    continue
                count += 1
                ensure(enabled(row) and enabled(config), "DeepSeek 同名服务未启用。")
                saved = {k: value(config, k) for k in config if k not in ("enabled", "disabled")}
                if isinstance(config.get("args"), yaml.SequenceNode):
                    saved["args"] = [item.value for item in config["args"].value]
                _same(saved, wanted)
        ensure(count <= 1, "DeepSeek 同名 MCP 服务重复。")
        return root, count == 1

    try:
        node, present = analyze(raw)
        if present:
            return raw
        patch = {"insert": [{"id": DSH_ID, "name": DSH_PLUGIN, "config": wanted}]}
        # Use a JSON flow mapping, a subset of YAML, so Windows backslashes,
        # quotes and punctuation never become YAML tags or interpolation.
        value = json.dumps(patch, ensure_ascii=False)
        if node is None:
            result = raw + (eol if raw and not raw.endswith('\n') else '') + '- ' + value + eol
        elif node.flow_style:
            idx = node.start_mark.index
            ensure(raw[idx] == '[', "暂不支持带锚点的 YAML 顶层列表。")
            result = raw[:idx+1] + value + (', ' if node.value else '') + raw[idx+1:]
        else:
            # Append a new patch without reserializing prior tags or comments.
            idx = node.end_mark.index
            before = raw[:idx]
            result = before + (eol if before and not before.endswith('\n') else '')
            result += ' ' * node.start_mark.column + '- ' + value + eol + raw[idx:]
        joined, ok = analyze(result)
        ensure(ok and len(joined.value) == (len(node.value) if node else 0) + 1,
               "DeepSeek 补丁复查失败。")
        return result
    except yaml.YAMLError:
        raise Problem("DeepSeek 的 YAML 无法安全解析，请检查原文件。") from None


def merge(host: str, original: bytes, definition: str) -> bytes:
    """Return bytes to write; unchanged input signals an existing compatible service."""
    ensure(len(original) <= 12 * 1024 * 1024, "客户端配置过大，请改用导出模式。")
    try:
        text = original.decode("utf-8-sig")
        eol = '\r\n' if '\r\n' in text else '\n'
        if host == 'codex':
            result = _toml(text, definition, eol)
        elif host == 'deepseek':
            result = _yaml_config(text, json.loads(definition), eol)
        else:
            key = 'servers' if host == 'vscode' else 'mcpServers'
            ensure(host in ('claude', 'cursor', 'vscode', 'copilot'), "不支持的客户端。")
            result = _json_config(text, key, json.loads(definition)[key][NAME], eol, host in ('vscode', 'cursor'))
        return (codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b'') + result.encode("utf-8")
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, UnicodeError):
        raise Problem("配置无法安全合并。请检查文件编码、重复项和语法，原文件未被修改。") from None
