"""Read-only MCP adapter. OAuth secrets are stored outside the repository."""
import asyncio
import json
import os
import tempfile
from pathlib import Path
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.shared.auth import OAuthClientMetadata, OAuthClientInformationFull, OAuthToken

URL = "https://apiseller-mcp.flowwow.info/mcp"
ALLOWED = frozenset({"find_low_stock_products", "audit_product_catalog"})

class DiskStorage(TokenStorage):
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def read(self, name, model):
        path = self.directory / name
        return model.model_validate_json(path.read_text()) if path.exists() else None

    def write(self, name, value):
        fd, tmp = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(value.model_dump_json())
            os.replace(tmp, self.directory / name)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    async def get_tokens(self):
        return self.read("tokens.json", OAuthToken)

    async def set_tokens(self, tokens):
        self.write("tokens.json", tokens)

    async def get_client_info(self):
        return self.read("client.json", OAuthClientInformationFull)

    async def set_client_info(self, client_info):
        self.write("client.json", client_info)

async def run(storage, redirect_uri, redirect_handler, callback_handler, tool=None, arguments=None):
    if tool is not None and tool not in ALLOWED:
        raise PermissionError("MCP write operations are disabled")
    auth = OAuthClientProvider(
        server_url=URL,
        client_metadata=OAuthClientMetadata(
            client_name="KiT Bot",
            redirect_uris=[redirect_uri],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=storage,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )
    async with streamablehttp_client(URL, auth=auth) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            allowed = {t.name: t for t in tools if t.name in ALLOWED}
            if tool is None:
                return {name: t.inputSchema for name, t in allowed.items()}
            if tool not in allowed:
                raise RuntimeError("Tool unavailable")
            result = await session.call_tool(tool, arguments or {})
            if result.isError:
                raise RuntimeError("Flowwow returned a tool error")
            return result.model_dump(mode="json")
