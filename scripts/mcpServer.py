'''
The MCP side of /mcp, which lets AI apps use TrackPulse. https://modelcontextprotocol.io/specification
Nothing is remembered between requests. The tools themselves are in mcpTools.py.
'''
import base64
import json
import threading
import time
from collections import defaultdict, deque

MODERN = '2026-07-28'
LEGACY = ('2025-11-25', '2025-06-18')  # these start with an initialize request
SERVER = {'name': 'trackpulse', 'title': 'TrackPulse', 'version': '1.1.0'}
MAX_BODY = 64 * 1024
HOUR = 60 * 60 * 1000

META = 'io.modelcontextprotocol/'
PARSE_ERROR, INVALID_REQUEST, NO_METHOD, BAD_PARAMS, BROKEN = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, BAD_VERSION = -32020, -32022


class McpError(Exception):
    '''Something wrong with the request itself, the message gets sent back'''

    def __init__(self, code, message, status=400, data=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.data = data


class ToolError(Exception):
    '''Something the AI can fix or tell the person about'''


class RateLimit:
    '''So many goes per minute for each user. Each worker counts its own.'''

    def __init__(self, most, seconds=60):
        self.most = most
        self.seconds = seconds
        self.used = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, user):
        now = time.monotonic()
        with self.lock:
            if len(self.used) > 5000:
                for other in [name for name, times in self.used.items() if not times or now - times[-1] > self.seconds]:
                    del self.used[other]
            times = self.used[user]
            while times and now - times[0] > self.seconds:
                times.popleft()
            if len(times) >= self.most:
                return False
            times.append(now)
            return True


def errorBody(code, message, requestID=None, data=None):
    error = {'code': code, 'message': message}
    if data is not None:
        error['data'] = data
    body = {'jsonrpc': '2.0', 'error': error}
    if requestID is not None:
        body['id'] = requestID
    return body


def checkValue(name, value, rules):
    '''Checks one argument against its part of the tool's inputSchema'''
    kind = rules['type']
    if kind == 'string':
        if not isinstance(value, str):
            raise ToolError(f'{name} has to be text')
        if len(value) > rules.get('maxLength', 100):
            raise ToolError(f"{name} is too long, the most is {rules.get('maxLength', 100)} characters")
        # nothing invisible, only notes can have more than one line
        if any((not char.isprintable()) and not (char == '\n' and name == 'notes') for char in value):
            raise ToolError(f"{name} has characters in it that can't be used")
        value = value.strip()
    elif kind == 'integer':
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ToolError(f'{name} has to be a whole number')
        if not rules['minimum'] <= value <= rules['maximum']:
            raise ToolError(f"{name} has to be from {rules['minimum']} to {rules['maximum']}")
    elif kind == 'boolean' and not isinstance(value, bool):
        raise ToolError(f'{name} has to be true or false')
    if 'enum' in rules and value not in rules['enum']:
        raise ToolError(f"{name} has to be one of: {', '.join(rules['enum'])}")
    return value


def checkArguments(schema, arguments):
    '''The arguments with blank ones left out, or a ToolError'''
    properties = schema['properties']
    unknown = [str(name)[:40] for name in arguments if name not in properties]
    if unknown:
        raise ToolError(f"There's no {', '.join(unknown[:5])}. This tool takes: {', '.join(properties) or 'nothing'}")
    checked = {}
    for name, value in arguments.items():
        if value is None:
            continue
        value = checkValue(name, value, properties[name])
        if value != '' or properties[name].get('minLength') == 0:  # some can be blanked out
            checked[name] = value
    missing = [name for name in schema.get('required', []) if name not in checked]
    if missing:
        raise ToolError(f"Missing {', '.join(missing)}")
    return checked


def _decodeHeader(value):
    '''Names that aren't plain letters get sent as =?base64?...?='''
    if value and value.startswith('=?base64?') and value.endswith('?='):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except ValueError:
            return None
    return value


def _checkModern(message, headers):
    '''The headers have to say the same thing as the body. Raises McpError if they don't.'''
    params = message['params']
    meta = params['_meta']
    version = meta[META + 'protocolVersion']
    if headers.get('MCP-Protocol-Version') != version:
        raise McpError(HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version doesn't match the body")
    if version != MODERN:
        raise McpError(BAD_VERSION, 'Unsupported protocol version', data={'supported': [MODERN, *LEGACY], 'requested': str(version)[:40]})
    if headers.get('Mcp-Method') != message['method']:
        raise McpError(HEADER_MISMATCH, "Header mismatch: Mcp-Method doesn't match the body")
    if message['method'] == 'tools/call' and (not params.get('name') or _decodeHeader(headers.get('Mcp-Name')) != params['name']):
        raise McpError(HEADER_MISMATCH, "Header mismatch: Mcp-Name doesn't match the body")
    if not isinstance(meta.get(META + 'clientCapabilities'), dict):
        raise McpError(BAD_PARAMS, f'Missing {META}clientCapabilities')


def _noConstants(name):
    raise ValueError(f'{name} is not JSON')


def _read(body):
    try:
        message = json.loads(body, parse_constant=_noConstants)
    except (ValueError, RecursionError):
        raise McpError(PARSE_ERROR, "Couldn't read that as JSON") from None
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
        raise McpError(INVALID_REQUEST, 'Send one JSON-RPC 2.0 request at a time')
    return message


def handle(body, headers, tools, user):
    '''
    body is the raw request, tools is a mcpTools.Tools and user is who the key belongs to.
    Returns (answer or None, http status).
    '''
    requestID = None
    try:
        message = _read(body)
        if 'id' in message:
            requestID = message['id']
            if not isinstance(requestID, (str, int)) or isinstance(requestID, bool) or len(str(requestID)) > 200:
                requestID = None
                raise McpError(INVALID_REQUEST, 'The id has to be text or a whole number')
        params = message.setdefault('params', {})
        if not isinstance(params, dict) or not isinstance(params.setdefault('_meta', {}), dict):
            raise McpError(BAD_PARAMS, 'params has to be an object')

        if 'id' not in message:
            return None, 202  # just letting us know something, no answer needed

        version = headers.get('MCP-Protocol-Version')
        modern = META + 'protocolVersion' in params['_meta']
        if modern:
            _checkModern(message, headers)
        elif version == MODERN:
            raise McpError(BAD_PARAMS, f'Missing {META}protocolVersion')
        elif version and version not in LEGACY and message['method'] != 'initialize':
            raise McpError(BAD_VERSION, 'Unsupported protocol version', data={'supported': [MODERN, *LEGACY], 'requested': version[:40]})

        result = _answer(message['method'], params, modern, tools, user)
        if modern:
            result = {'resultType': 'complete', **result, '_meta': {META + 'serverInfo': SERVER}}
        return {'jsonrpc': '2.0', 'id': requestID, 'result': result}, 200
    except McpError as error:
        return errorBody(error.code, str(error), requestID, error.data), error.status
    except Exception as error:
        # never send back what went wrong, it could have private details in it
        print(f'Error in /mcp: {type(error).__name__}: {error}')
        return errorBody(BROKEN, 'Something broke, try again', requestID), 500


def _answer(method, params, modern, tools, user):
    if method == 'initialize' and not modern:
        asked = params.get('protocolVersion')
        return {
            'protocolVersion': asked if asked in LEGACY else LEGACY[0],
            'capabilities': {'tools': {}},
            'serverInfo': SERVER,
            'instructions': tools.instructions,
        }
    if method == 'ping' and not modern:
        return {}
    if method == 'server/discover' and modern:
        return {
            'supportedVersions': [MODERN, *LEGACY],
            'capabilities': {'tools': {}},
            'instructions': tools.instructions,
            'ttlMs': HOUR,
            'cacheScope': 'private',
        }
    if method == 'tools/list':
        listed = {'tools': tools.listed()}
        return {**listed, 'ttlMs': HOUR, 'cacheScope': 'private'} if modern else listed
    if method == 'tools/call':
        name, arguments = params.get('name'), params.get('arguments')
        if not isinstance(name, str) or name not in tools.all:
            raise McpError(BAD_PARAMS, 'Unknown tool')
        if arguments is not None and not isinstance(arguments, dict):
            raise McpError(BAD_PARAMS, 'arguments has to be an object')
        try:
            found = tools.call(name, arguments or {}, user)
        except ToolError as error:
            return {'content': [{'type': 'text', 'text': str(error)}], 'isError': True}
        return {
            'content': [{'type': 'text', 'text': json.dumps(found, ensure_ascii=False)}],
            'structuredContent': found,
            'isError': False,
        }
    raise McpError(NO_METHOD, 'Method not found', 404 if modern else 200)
