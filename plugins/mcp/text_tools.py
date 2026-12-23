"""Small stdio MCP extension example. No files, network or credentials."""
from mcp.server.mcpserver import MCPServer

server = MCPServer('Arena text tools', log_level='ERROR')


@server.tool()
def word_count(text: str) -> str:
    """Count whitespace-separated words in supplied text."""
    if len(text) > 100000:
        raise ValueError('Text exceeds 100000 characters')
    return str(len(text.split()))


if __name__ == '__main__':
    server.run()
