import json
import math
from pathlib import Path
import re
import resource
import subprocess
import tempfile
import xml.etree.ElementTree as ET

MAX_NODES = 100000
MAX_DEPTH = 100


def json_value(value, depth=0, budget=None):
    if budget is None:
        budget = [MAX_NODES]
    budget[0] -= 1
    if depth > MAX_DEPTH or budget[0] < 0:
        raise ValueError('The document exceeds the depth or value limit.')
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError('JSON conversion requires string object keys.')
        for child in value.values():
            json_value(child, depth + 1, budget)
    elif isinstance(value, list):
        for child in value:
            json_value(child, depth + 1, budget)
    elif type(value) not in (str, int, float, bool, type(None)):
        raise ValueError('Dates, times and custom values need an explicit representation before JSON conversion.')
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError('Nonfinite numbers cannot be converted to JSON.')
    return value


def json_read(text):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key[:100])
            result[key] = value
        return result
    return json_value(json.loads(text, object_pairs_hook=pairs))


def yaml_read(text):
    try:
        import yaml
    except ImportError:
        raise ValueError('The existing YAML parser is unavailable; no download was started.')
    class Loader(yaml.SafeLoader):
        pass
    Loader.yaml_implicit_resolvers = {
        key: [(tag, pattern) for tag, pattern in resolvers
              if tag not in ('tag:yaml.org,2002:bool', 'tag:yaml.org,2002:int',
                             'tag:yaml.org,2002:float', 'tag:yaml.org,2002:timestamp')]
        for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()}
    Loader.add_implicit_resolver('tag:yaml.org,2002:bool', re.compile(r'^(?:true|false)$'), list('tf'))
    Loader.add_implicit_resolver('tag:yaml.org,2002:int', re.compile(r'^-?(?:0|[1-9][0-9]*)$'), list('-0123456789'))
    Loader.add_implicit_resolver('tag:yaml.org,2002:float', re.compile(r'^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+(?:[eE][-+]?[0-9]+)?|[eE][-+]?[0-9]+)$'), list('-0123456789'))
    loader = None
    try:
        for count, token in enumerate(yaml.scan(text)):
            if count >= MAX_NODES:
                raise ValueError('The YAML exceeds the token limit.')
            if isinstance(token, (yaml.AliasToken, yaml.AnchorToken)):
                raise ValueError('YAML anchors and aliases are refused; expand them explicitly first.')
        loader = Loader(text)
        node = loader.get_single_node()
        budget = [MAX_NODES]
        def build(node, depth=0):
            budget[0] -= 1
            if depth > MAX_DEPTH or budget[0] < 0:
                raise ValueError('The YAML exceeds the depth or value limit.')
            if isinstance(node, yaml.MappingNode) and node.tag == 'tag:yaml.org,2002:map':
                result = {}
                for key, child in node.value:
                    if not isinstance(key, yaml.ScalarNode) or key.tag != 'tag:yaml.org,2002:str':
                        raise ValueError('YAML mapping keys must be strings.')
                    if key.value in result:
                        raise ValueError('Duplicate YAML key: ' + key.value[:100])
                    result[key.value] = build(child, depth + 1)
                return result
            if isinstance(node, yaml.SequenceNode) and node.tag == 'tag:yaml.org,2002:seq':
                return [build(child, depth + 1) for child in node.value]
            if isinstance(node, yaml.ScalarNode) and node.tag in {
                    'tag:yaml.org,2002:str', 'tag:yaml.org,2002:bool',
                    'tag:yaml.org,2002:int', 'tag:yaml.org,2002:float', 'tag:yaml.org,2002:null'}:
                return loader.construct_object(node)
            raise ValueError('Custom tags and non-JSON YAML values are refused.')
        return json_value(build(node)) if node is not None else None
    except yaml.YAMLError as error:
        raise ValueError('Invalid YAML: ' + str(error)[:500])
    finally:
        if loader is not None:
            loader.dispose()


def toml_read(text):
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib is not None:
        return json_value(tomllib.loads(text))
    executable = Path('/opt/homebrew/bin/python3')
    if not executable.is_file():
        raise ValueError('TOML needs the existing Python 3.11+ runtime; no download was started.')
    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
        resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
    code = 'import sys,json,tomllib; json.dump(tomllib.loads(sys.stdin.read()),sys.stdout,allow_nan=False)'
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run([str(executable), '-I', '-c', code], input=text.encode('utf-8'),
                                stdout=out, stderr=err, timeout=5, preexec_fn=limits)
        if result.returncode:
            raise ValueError('TOML is invalid or contains non-JSON dates, times or nonfinite values; choose an explicit representation.')
        out.seek(0)
        return json_read(out.read(16 * 1024 * 1024 + 1).decode('utf-8'))


def xml_read(text):
    class Tree(ET.TreeBuilder):
        def start(self, tag, attributes):
            # lxml supplies an immutable mapping; ElementTree requires a dict.
            return super().start(tag, dict(attributes))
        def doctype(self, name, pubid, system):
            raise ValueError('XML DTD declarations are refused.')
        def comment(self, text):
            raise ValueError('XML comments need an explicit preservation choice.')
        def pi(self, target, text):
            raise ValueError('XML processing instructions need an explicit preservation choice.')
    parse_errors = (ET.ParseError,)
    parser_input = text
    try:
        try:
            from defusedxml.ElementTree import DefusedXMLParser
            from defusedxml.common import DefusedXmlException
            parse_errors = (ET.ParseError, DefusedXmlException)
            parser = DefusedXMLParser(target=Tree(),
                                      forbid_dtd=True, forbid_entities=True, forbid_external=True)
        except ImportError:
            try:
                from lxml import etree
            except ImportError:
                raise ValueError('The existing safe XML parsers are unavailable; no download was started.')
            parse_errors = (etree.XMLSyntaxError,)
            parser = etree.XMLParser(target=Tree(), encoding='utf-8', resolve_entities=False, no_network=True,
                                     load_dtd=False, attribute_defaults=False, dtd_validation=False,
                                     collect_ids=False, huge_tree=False, recover=False)
            # The caller has already decoded the input as UTF-8. Do not reinterpret
            # those characters using an obsolete encoding declaration in the text.
            parser_input = text.encode('utf-8')
        parser.feed(parser_input)
        root = parser.close()
    except parse_errors as error:
        raise ValueError('XML is malformed or contains forbidden DTD/entities: ' + str(error)[:300])
    budget = [MAX_NODES]
    def node(element, depth=0):
        budget[0] -= 1
        if depth > MAX_DEPTH or budget[0] < 0:
            raise ValueError('The XML exceeds the depth or node limit.')
        if not isinstance(element.tag, str):
            raise ValueError('XML comments and processing instructions need an explicit preservation choice.')
        return {'tag': element.tag, 'attributes': dict(element.attrib), 'text': element.text,
                'tail': element.tail, 'children': [node(child, depth + 1) for child in element]}
    return node(root)


def xml_write(value):
    names = set()
    def name(value):
        if not isinstance(value, str) or not value:
            raise ValueError('XML names must be plain names or expanded {namespace}names.')
        if value == 'xmlns' or value.startswith('{http://www.w3.org/2000/xmlns/}'):
            raise ValueError('Use expanded namespace names rather than namespace declaration attributes.')
        if value not in names:
            try:
                checked = xml_read(ET.tostring(ET.Element(value), encoding='unicode'))
            except (ValueError, TypeError):
                raise ValueError('XML names must be valid plain names or expanded {namespace}names.') from None
            if checked != {'tag': value, 'attributes': {}, 'text': None, 'tail': None, 'children': []}:
                raise ValueError('XML names must be valid plain names or expanded {namespace}names.')
            names.add(value)
        return value
    def characters(value):
        if value is not None and (not isinstance(value, str) or any(
                ord(c) not in (9, 10, 13) and not (32 <= ord(c) <= 0xd7ff or 0xe000 <= ord(c) <= 0xfffd or 0x10000 <= ord(c) <= 0x10ffff) for c in value)):
            raise ValueError('XML text and attributes must contain valid XML characters.')
        return value
    def node(row):
        if not isinstance(row, dict) or set(row) != {'tag', 'attributes', 'text', 'tail', 'children'}:
            raise ValueError('XML export needs the exact tag/attributes/text/tail/children tree from XML import.')
        if not isinstance(row['attributes'], dict) or not isinstance(row['children'], list):
            raise ValueError('XML attributes must be an object and children an ordered list.')
        attrs = {}
        for key, value in row['attributes'].items():
            if not isinstance(value, str):
                raise ValueError('XML attribute values must remain strings.')
            attrs[name(key)] = characters(value)
        element = ET.Element(name(row['tag']), attrs)
        element.text, element.tail = characters(row['text']), characters(row['tail'])
        element.extend(node(child) for child in row['children'])
        return element
    root = node(json_value(value))
    if root.tail and root.tail.strip():
        raise ValueError('The XML root cannot have trailing text.')
    # Whitespace outside the root must stay literal, never an entity.
    suffix, root.tail = root.tail or '', None
    # XML parsers normalize literal CR and CRLF to LF in text and tails.
    # Escape CR after serialization so a user's literal '&#13;' stays text.
    text = ET.tostring(root, encoding='unicode').replace('\r', '&#13;') + suffix + '\n'
    xml_read(text)
    return text


def convert(action, text, limit):
    details = {'source_changed': False, 'formatting_preserved': False, 'comments_preserved': False}
    if action == 'yaml_to_json':
        value = yaml_read(text)
        details['scalar_profile'] = 'JSON numbers and lowercase true/false; dates, yes/no and leading-zero numbers remain strings. Explicit custom tags and aliases refused.'
    elif action == 'toml_to_json':
        value = toml_read(text)
        details['conversion'] = 'TOML values to JSON; dates/times and nonfinite values refused. TOML output is not supported.'
    elif action == 'xml_to_json':
        value = xml_read(text)
        details['conversion'] = 'Ordered element tree with expanded namespace names, string attributes, text and tails. Namespace prefix spelling and formatting are not retained.'
    elif action == 'json_to_xml':
        output = xml_write(json_read(text))
        details['conversion'] = 'Explicit XML tree only; expanded namespace names and child order retained. Prefix spelling may change.'
        value = None
    elif action == 'json_to_yaml':
        try:
            import yaml
        except ImportError:
            raise ValueError('The existing YAML parser is unavailable; no download was started.')
        value = json_read(text)
        output = yaml.safe_dump(value, allow_unicode=True, sort_keys=False)
        if json_value(yaml_read(output)) != value:
            raise ValueError('The YAML result failed value verification.')
    else:
        raise ValueError('Unknown structured document action.')
    if action not in ('json_to_yaml', 'json_to_xml'):
        output = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    if len(output.encode('utf-8')) > limit:
        raise ValueError('The converted document exceeds the output byte limit.')
    suffix = '.yaml' if action == 'json_to_yaml' else '.xml' if action == 'json_to_xml' else '.json'
    return output, details, suffix
