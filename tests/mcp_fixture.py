"""Controlled actual MCP server, never a model or performance fixture."""
import argparse
from mcp.server.mcpserver import MCPServer

parser = argparse.ArgumentParser()
parser.add_argument('--label', default='first')
parser.add_argument('--port', type=int)
args = parser.parse_args()
server = MCPServer('Arena integration fixture', log_level='ERROR')


@server.tool()
def echo(text: str) -> str:
    return args.label + ': ' + text


@server.tool()
def fail() -> str:
    raise ValueError('Controlled fixture tool failure')


if args.port:
    server.run(transport='streamable-http', host='127.0.0.1', port=args.port)
else:
    server.run()
